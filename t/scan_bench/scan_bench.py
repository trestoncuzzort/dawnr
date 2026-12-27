#!/usr/bin/env python3
"""The scan benchmark: one engine's whole-file scan over pinned commits of open-source C projects.

    python3 scan_bench.py matrix [PLAN...]
    python3 scan_bench.py run --engine DIR --label NAME --plan PLAN --part K --records DIR [--project-root]
    python3 scan_bench.py seal --records DIR --out DIR

`.github/workflows/scan-bench.yml` runs it. A plan (plans/NAME) is shell variables: the project, the commit, the
files, their include folders and macros, the step that writes the project's headers, and into how many jobs its files
are split (PARTS). The settings below are the benchmark: two engines are compared only under the same ones.

A candidate in these results may be a real defect that nobody has reported, so what this prints is public and holds
no result of a file or a function: `say` is the only way to the log, and it is given names from the plans, exit
codes, seconds and counts. Everything else goes to files under --records, which leave the machine only through `seal`.
"""
import argparse
import datetime
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import traceback

HERE = Path(__file__).resolve().parent
PLANS = HERE / "plans"
PUBLIC_KEY = HERE / "records-key.pub.pem"
TIMEOUT, SAMPLE = 30, 20000     # seconds for each stage of each function; native draws for each function
JOBS, CAP = 3, 7200             # functions checked at once; seconds after which one file's scan is stopped
LAST_START = 12600              # no file is started later than this into a job: with CAP it ends inside GitHub's six hours
DECIDED = ("complete", "counterexample")
FEWEST = 4                      # verdict counts over fewer files than this would be a file's own verdicts, so they are not printed
PAD = 1 << 20                   # sealed records are filled up to a multiple of this, so that their size says little


def say(text: str) -> None:
    print(text, flush=True)


def read_plan(name: str) -> dict:
    values = {"INCLUDES": "", "DEFINES": "", "PREPARE": "", "MACHINE": "LP64", "PARTS": "1"}
    for word in shlex.split((PLANS / name).read_text(encoding="utf-8")):
        key, _, value = word.partition("=")
        values[key] = value
    return values


def matrix(names: list) -> list:
    known = sorted(path.name for path in PLANS.iterdir())
    unknown = sorted(set(names) - set(known))
    if unknown:
        raise SystemExit("no such plan: " + " ".join(unknown))
    return [{"plan": name, "part": part} for name in known if not names or name in names for part in range(int(read_plan(name)["PARTS"]))]


def clean_environment() -> dict:
    """Without the runner's own variables: a project's build step has no use for the files that feed the job's page."""
    return {key: value for key, value in os.environ.items() if not key.startswith(("GITHUB_", "ACTIONS_", "RUNNER_"))}


def run_to_file(command: list, output: Path, cwd: Path, cap: float) -> int:
    """Run a command with both its streams in a file. 124 when the cap stopped it, as timeout(1) says it."""
    with output.open("ab") as stream:
        process = subprocess.Popen(command, cwd=cwd, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
                                   env=clean_environment(), start_new_session=True)
        try:
            return process.wait(timeout=cap)
        except subprocess.TimeoutExpired:
            stop(process, signal.SIGTERM)
            return 124
        finally:                                # also when the job itself is cancelled
            if process.poll() is None:
                stop(process, signal.SIGKILL)


def stop(process, sent) -> None:
    try:
        os.killpg(process.pid, sent)
        process.wait(timeout=30)
    except (ProcessLookupError, subprocess.TimeoutExpired):
        pass


def first_line(command: list) -> str:
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=60).stdout.split("\n")[0]
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def count(reports: list) -> dict:
    return {"functions": sum(report["functions"] for report in reports), "drafted": sum(report["drafted"] for report in reports),
            "decided": sum(report["verdicts"].get(verdict, 0) for report in reports for verdict in DECIDED),
            "candidates": sum(len(report["candidates"]) for report in reports)}


def counts_line(plan: str, part: int, parts: int, files: int, reports: list) -> str:
    counts = count(reports)
    line = f"{plan} part {part + 1} of {parts}: {len(reports)} of {files} files scanned, functions {counts['functions']}, drafted {counts['drafted']}"
    if len(reports) < FEWEST:
        return line + f" (decided and candidates are in the sealed records only: fewer than {FEWEST} files)"
    return line + f", decided {counts['decided']}, candidates {counts['candidates']}"


def run(args) -> int:
    started = time.monotonic()
    plan = read_plan(args.plan)
    parts = int(plan["PARTS"])
    files = plan["FILES"].split()[args.part::parts]
    notes = args.records / "jobs" / f"{args.plan}-{args.part}"
    results = args.records / args.plan
    notes.mkdir(parents=True)
    results.mkdir()
    cbmc = os.environ.get("CBMC", "cbmc")
    engine = args.engine.resolve()
    revision = first_line(["git", "-C", str(engine), "rev-parse", "HEAD"])
    (notes / "engine-revision.txt").write_text(revision + "\n")
    (notes / "settings.txt").write_text("".join(f"{key}={value}\n" for key, value in {
        "engine": revision, "label": args.label, "plan": args.plan, "part": f"{args.part + 1} of {parts}", "project": f"{plan['REPO']} {plan['REF']}",
        "project_root": "yes" if args.project_root else "no", "jobs": JOBS, "cap": CAP, "timeout": TIMEOUT, "sample": SAMPLE,
        "started": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"), "processors": os.cpu_count(),
        "image": f"{os.environ.get('ImageOS', 'unknown')} {os.environ.get('ImageVersion', '')}".strip(),
        "gcc": first_line(["gcc", "--version"]), "cbmc": first_line([cbmc, "--version"]), "python": sys.version.split()[0]}.items()))
    say(f"engine {revision}, label {args.label}, jobs {JOBS}, cap {CAP} s, timeout {TIMEOUT} s, sample {SAMPLE}, project root {'yes' if args.project_root else 'no'}")

    with tempfile.TemporaryDirectory(prefix="scan-bench-") as directory:
        work = Path(directory)
        source = work / args.plan
        for step, command, cwd in (
                ("clone", ["git", "clone", "--quiet", "--filter=blob:none", f"https://github.com/{plan['REPO']}.git", str(source)], work),
                ("checkout", ["git", "-C", str(source), "checkout", "--quiet", plan["REF"]], work),
                ("prepare", ["bash", "-c", plan["PREPARE"] or "true"], source)):
            status = run_to_file(command, notes / f"{step}.txt", cwd, 1800)
            say(f"{args.plan} {step} exit {status}")
            if status:
                return 1
        options = [option for folder in plan["INCLUDES"].split() for option in ("-I", str(source / folder))]
        options += [option for macro in plan["DEFINES"].split() for option in ("-D", macro)]
        options += ["--project-root", str(source)] if args.project_root else []
        reports, late = [], 0
        for name in files:
            if not (source / name).is_file():
                say(f"{args.plan} {name} is not in the project at this commit")
                continue
            if time.monotonic() - started > LAST_START:
                late += 1
                say(f"{args.plan} {name} not started: the job's time is used up")
                continue
            tag = "scan-" + name.replace("/", "_").replace(".", "_")
            begun = time.monotonic()
            # The tool logs of one file can take gigabytes, so each file has a folder that goes when its scan is done.
            with tempfile.TemporaryDirectory(prefix="scan-", dir=work, ignore_cleanup_errors=True) as scratch:
                out = Path(scratch) / "out"
                status = run_to_file([sys.executable, str(engine / "native_scaffold.py"), str(source / name), "--scan", "--out", str(out), *options,
                                      "--machine", plan["MACHINE"], "--repository", plan["REPO"], "--revision", plan["REF"], "--cbmc", cbmc,
                                      "--timeout", str(TIMEOUT), "--sample", str(SAMPLE), "--jobs", str(JOBS)], results / f"{tag}.txt", work, CAP)
                if (out / "scan.json").is_file():
                    (results / tag).mkdir()
                    shutil.copyfile(out / "scan.json", results / tag / "scan.json")
                    reports.append(json.loads((results / tag / "scan.json").read_text(encoding="utf-8")))
            say(f"{args.plan} {name} exit {status} {round(time.monotonic() - begun)} s")
    say(counts_line(args.plan, args.part, parts, len(files), reports))
    return 1 if late else 0


def seal(args) -> int:
    """records.enc is a padded tar.gz under a key of its own; key.enc is that key under the public key beside this file."""
    args.out.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix="seal-") as directory:
        plain, key = Path(directory) / "records.tar.gz", Path(directory) / "key"
        with tarfile.open(plain, "w:gz") as archive:
            archive.add(args.records, arcname=".")
        with plain.open("ab") as stream:
            stream.write(bytes(-stream.tell() % PAD))     # gzip readers skip zeros after the end
        # Digits, not raw bytes: openssl takes the first line of a password file, so a raw key ends at its first newline byte.
        key.write_text(os.urandom(32).hex() + "\n")
        for command in (["openssl", "enc", "-aes-256-ctr", "-pbkdf2", "-pass", f"file:{key}", "-in", str(plain), "-out", str(args.out / "records.enc")],
                        ["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", str(args.key), "-pkeyopt", "rsa_padding_mode:oaep", "-in", str(key),
                         "-out", str(args.out / "key.enc")]):
            if subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
                raise RuntimeError("openssl failed")
    say("the records are sealed")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("matrix")
    one.add_argument("plans", nargs="*")
    one = commands.add_parser("run")
    one.add_argument("--engine", type=Path, required=True, help="the folder that holds native_scaffold.py")
    one.add_argument("--label", required=True)
    one.add_argument("--plan", required=True)
    one.add_argument("--part", type=int, required=True)
    one.add_argument("--records", type=Path, required=True)
    one.add_argument("--project-root", action="store_true", help="pass --project-root, which engines before 2026-12-27 do not know")
    one = commands.add_parser("seal")
    one.add_argument("--records", type=Path, required=True)
    one.add_argument("--out", type=Path, required=True)
    one.add_argument("--key", type=Path, default=PUBLIC_KEY)
    args = parser.parse_args(argv)
    if args.command == "matrix":
        print(json.dumps(matrix(args.plans)))
        return 0
    try:
        return run(args) if args.command == "run" else seal(args)
    except (Exception, KeyboardInterrupt) as error:     # its text or its traceback could quote a scan: the log gets the kind, the records get the rest
        say(f"{args.command} stopped by {type(error).__name__}")
        if args.command == "run" and (notes := args.records / "jobs" / f"{args.plan}-{args.part}").is_dir():
            (notes / "error.txt").write_text(traceback.format_exc(), encoding="utf-8")
        return 1


if __name__ == "__main__":
    sys.exit(main())
