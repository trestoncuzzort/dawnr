#!/usr/bin/env python3
"""A blind-marks test of the taste filter (`dawnr triage`): fresh raw findings, sealed decisions, one person's marks, a score.

    taste_marks.py fetch        --projects FILE --work DIR
    taste_marks.py pick         --projects FILE --work DIR --per-project K [--start S] --out FILE [--seed TEXT]
    taste_marks.py scan         --picked FILE --work DIR --out DIR [--jobs 3] [--seconds 7200] [--dawnr T_DIR] [--resume]
    taste_marks.py scan-project --tree DIR --repo OWNER/NAME --revision SHA --files FILE --out DIR [--resume]       (runs inside the sandbox)
    taste_marks.py rows         --picked FILE --work DIR --scans DIR --out FILE
    taste_marks.py seal         --rows FILE --run DIR --head SHA --out FILE
    taste_marks.py sheet        --rows FILE --seed TEXT --sealed FILE --out DIR
    taste_marks.py score        (--sealed FILE --sha HEX --key FILE --marks FILE | --set SEALED SHA KEY MARKS ...) --out FILE
    taste_marks.py counts       --work DIR --scans DIR [--scans DIR ...]

The triage itself is not here: `taste_fresh.py triage-all` runs on the rows file `rows` writes, unchanged. The steps of the test:

1. `fetch` makes a tree of each project at a pinned revision (git, with network, no project code). `pick` takes K C files of each project in a fixed pseudo-random
   order, leaving out folders named like tests or vendored code. `scan` scans every function of each picked file in one sandbox for each project (the project's
   build steps, the compiler and the engine's whole-file scan all run inside it), and `scan-project` is what runs inside. `rows` turns every candidate of those scans
   into a row that `triage-all` reads, with its own scan folder.
2. `triage-all` runs the frozen filter on the rows. `seal` writes each row's decision to a file whose SHA-256 is published before any mark exists. It holds the
   decision of the run (the checklist's answer included), the decision before the checklist (run 5: a row R4 showed counts as shown, whatever the checklist said), the gate's
   outcome of each row, and a `triage` block (the frozen commit, the student model, model and domain files used). `seal` reads the run's run.json and refuses a run that did not use
   the model or the domain files, did not end, or has another git head than `--head`; it also refuses a report about another scan row than the row's own,
   and a report made without a domain file (`triage-all` goes on when a row has no file in the folder).
3. `sheet` writes the findings for one person to mark, shown and held together in a shuffled order and with nothing from triage on them: the project, file, function,
   a link, what failed, the input and the sanitizer's line, all taken from the raw scan. `key.json` is the only file that links a card's number to a row. `sheet` will
   not write over a marks.csv that holds a mark or a key.json that differs from the new key.
4. `score` joins the marks with the sealed decisions: `yes` is useful, `no` is not useful, `skip` and an empty mark are left out. It refuses when the sealed file is
   not the one whose SHA-256 was published. It reports each run, show everything and hold everything with the measures and the verdict of taste_fresh.py. An extended test is scored with `--set` for each
   set: every digest is checked, the sets must have no row in common and the same `triage` block, and a card is `SET:NUMBER`.
   `score` also counts the sealed decisions over every sealed row, marked or not (`sealed_decisions`). `counts` reads the files the commands wrote and gives the funnel of the test; every number of the test report comes from `counts` or `score`.

The measure is an "effective false positive", a finding developers "did not take positive action after seeing" (Sadowski et al. 2018, CACM 61(4):58-66,
https://6826.csail.mit.edu/2020/papers/google-analysis-cacm.pdf). The marks are blind: the person marking does not know which result belongs to which treatment
(Sigweni and Shepperd 2015, "Using blind analysis for software engineering experiments", EASE '15, https://doi.org/10.1145/2745802.2745832), and outcome assessors
are kept unaware of the assignment (Schulz and Grimes 2002, "Blinding in randomised trials: hiding who got what", The Lancet 359:696-700,
https://doi.org/10.1016/S0140-6736(02)07816-9). A cut chosen knowing its effect on the answer biases it, so the decisions are fixed before the marks (Klein and
Roodman 2005, "Blind analysis in nuclear and particle physics", https://doi.org/10.1146/annurev.nucl.55.090704.151521).

Everything that runs a project's code runs in bubblewrap, in WSL, through t/recipes/taste_sandbox.sh (see taste_fresh.py): configure, cmake, meson, make, the
compiler on the project's files and the engine's scan. Only git runs outside it. The sandbox of a project holds the t folder read only, that project's tree, its file
list read only and its own output folder, and no other project's files.

Where the engine writes its folders: `native_scaffold.scan` writes the case folder of each function at `OUT/<function>`, its gate at `OUT/<function>-gate` and its
sampler's at `OUT/<function>-sample`, beside `OUT/scan.json`. `scan-project` gives each file its own OUT, `<project folder>/<file path with / as __>`, and removes it
first when it is there (the engine refuses an existing folder), so a project can be scanned again. `rows` copies those three folders and a new scan.json (made by
taste_fresh.scan_report) into `SCANS/rows/<slug of the id>`, which is the layout of `scan_side` in taste_fresh.py, so that `dawnr triage` reads one finding alone.

INVENTED: the sheet's template and its field order, the row id `REPO#FILE@FUNCTION`, the vendor folder list (VENDOR_SEGMENTS), the sealed file's layout, the rule that a
marks file with a missing, repeated or unknown card number is refused, and the choice of `pick`'s order (SHA-256 of seed, repository and path, which needs no
random generator and gives the same files on every machine). Searched t/ for a script that does these: none (t/taste_fresh.py samples pull requests, not files).
"""
from __future__ import annotations

import argparse
import collections
import csv
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import taste_fresh as fresh
from taste_fresh import FreshError

VENDOR_SEGMENTS = {"third_party", "thirdparty", "third-party", "vendor", "vendored", "deps", "external", "extern", "contrib"}
DEFAULT_SEED = "taste-marks-1"
SCAN_SECONDS = 7200
SEALED_FORMAT = "taste-marks-sealed-2"
HEAD_PATTERN = re.compile(r"[0-9a-f]{7,40}")
GATE_UNFINISHED = ("gate_error", "unknown_at_bound")
QUESTION = "For each finding: would you act on it (send a fix or report it to the project)? Write yes, no or skip in marks.csv. Skip means you cannot tell."
MARK_LABELS = {"yes": fresh.USEFUL, "no": fresh.NOT_USEFUL}
SKIPPED, EMPTY = "skip", ""
REVISION = re.compile(r"[0-9a-f]{40}")
FETCHED = ("fetched", "skipped")
SANITIZER_WORDS = re.compile(r"Sanitizer|runtime error", re.I)
VALUE_WIDTH = 80
INPUT_WIDTH = 300
LOG_NAME, RUNS_NAME, FILES_FOLDER, ROWS_FOLDER = "scan-log.jsonl", "scan-runs.jsonl", "_files", "rows"


# ----- small helpers -----

def tree_name(repo: str) -> str:
    """`owner/name` as the folder name `owner__name`."""
    return repo.replace("/", "__")


def file_slug(file: str) -> str:
    """A file path with `/` as `__`: the folder a file's scan is written to."""
    return file.replace("/", "__")


def row_id(repo: str, file: str, function: str) -> str:
    return f"{repo}#{file}@{function}"


def sha256_of(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def git_failure(done) -> str:
    """The line of git's message that says what failed: the last that holds `fatal:` or `error:`, else the first line."""
    lines = [line.strip() for line in f"{done.stderr or ''}\n{done.stdout or ''}".splitlines() if line.strip()]
    for line in reversed(lines):
        if "fatal:" in line or "error:" in line:
            return line[:300]
    return lines[0][:300] if lines else ""


def load_projects(path: Path) -> list[dict]:
    """The projects file: a JSON list of {"repo": "owner/name", "revision": a 40-hex sha}. Refuses anything else, naming the entry."""
    data = fresh.read_json(path)
    if not isinstance(data, list):
        raise FreshError(f"{path} is not a JSON list of projects")
    projects, seen = [], set()
    for number, item in enumerate(data, 1):
        repo, revision = (item.get("repo"), item.get("revision")) if isinstance(item, dict) else (None, None)
        if not isinstance(repo, str) or not fresh.REPOSITORY.fullmatch(repo) or repo.count("/") != 1:
            raise FreshError(f"{path} entry {number}: repo {repo!r} is not owner/name")
        if not isinstance(revision, str) or not REVISION.fullmatch(revision):
            raise FreshError(f"{path} entry {number} ({repo}): revision {revision!r} is not a 40-character hex sha")
        if repo in seen:
            raise FreshError(f"{path} entry {number}: {repo} is listed twice")
        seen.add(repo)
        projects.append({"repo": repo, "revision": revision})
    return projects


def tree_of(work: Path, repo: str) -> Path:
    return Path(work) / "trees" / tree_name(repo)


def latest_fetches(work: Path) -> dict[tuple[str, str], dict]:
    """The last row of `fetch.jsonl` for each (repo, revision)."""
    return {(row["repo"], row["revision"]): row for row in fresh.read_jsonl(Path(work) / "fetch.jsonl")}


# ----- fetch -----

def fetch_one(project: dict, work: Path, runner) -> tuple[str, str]:
    """One project's tree at its revision: (`fetched`, `skipped` or `failed`, a detail). A tree already at the revision is skipped."""
    repo, revision = project["repo"], project["revision"]
    tree = tree_of(work, repo)
    url = f"https://github.com/{repo}.git"
    if (tree / ".git").exists():
        try:
            done = runner(["git", "rev-parse", "HEAD"], cwd=tree, timeout=fresh.GIT_SECONDS)
            if done.returncode == 0 and (done.stdout or "").strip() == revision:
                return "skipped", f"already at {revision}"
        except (OSError, subprocess.SubprocessError):
            pass
    tree.mkdir(parents=True, exist_ok=True)
    plan = [(["git", "init", "-q"], fresh.GIT_SECONDS), (["git", "remote", "add", "origin", url], fresh.GIT_SECONDS),
            (["git", "fetch", "-q", "--depth", "1", "origin", revision], fresh.FETCH_SECONDS), (["git", "checkout", "-q", "--detach", "FETCH_HEAD"], fresh.GIT_SECONDS)]
    try:
        for argv, seconds in plan:
            done = runner(argv, cwd=tree, timeout=seconds)
            if done.returncode != 0 and argv[1:3] == ["remote", "add"]:
                done = runner(["git", "remote", "set-url", "origin", url], cwd=tree, timeout=seconds)          # a tree left by an earlier try has the remote already
            if done.returncode != 0:
                return "failed", f"git {argv[1]}: {git_failure(done)}"
    except subprocess.TimeoutExpired as error:
        return "failed", f"timeout: {' '.join(map(str, error.cmd))[:120]}"
    except OSError as error:
        return "failed", f"{type(error).__name__}: {error}"
    return "fetched", revision


def run_fetch(projects_file: Path, work: Path, runner=fresh.run_command) -> dict:
    counts: dict[str, int] = {}
    for project in load_projects(projects_file):
        status, detail = fetch_one(project, work, runner)
        fresh.append_jsonl(Path(work) / "fetch.jsonl", {"repo": project["repo"], "revision": project["revision"], "status": status, "detail": detail})
        counts[status] = counts.get(status, 0) + 1
    return counts


# ----- pick -----

def excluded_path(path: str) -> bool:
    """A path with a folder named like a test, an example or vendored code (the file's own name is not looked at)."""
    folders = path.lower().split("/")[:-1]
    return any(segment in fresh.TEST_SEGMENTS or segment in VENDOR_SEGMENTS for segment in folders)


def order_key(seed: str, repo: str, path: str) -> tuple[str, str]:
    return hashlib.sha256(f"{seed}:{repo}:{path}".encode("utf-8")).hexdigest(), path


def run_pick(projects_file: Path, work: Path, per_project: int, start: int, out: Path, seed: str = DEFAULT_SEED, runner=fresh.run_command) -> tuple[list[dict], list[dict]]:
    """The rows written to OUT, and for each project how many files were available and how many were picked."""
    if per_project < 0 or start < 0:
        raise FreshError("--per-project and --start cannot be negative")
    fetched = latest_fetches(work)
    rows, counts = [], []
    for project in load_projects(projects_file):
        repo, revision = project["repo"], project["revision"]
        tree = tree_of(work, repo)
        got = fetched.get((repo, revision))
        if got is None or got["status"] not in FETCHED or not tree.is_dir():
            counts.append({"repo": repo, "available": 0, "picked": 0, "note": "not fetched"})
            continue
        done = runner(["git", "ls-files", "-z", "--", "*.c"], cwd=tree, timeout=fresh.GIT_SECONDS)
        if done.returncode != 0:
            raise FreshError(f"{repo}: git ls-files failed: {git_failure(done)}")
        paths = sorted({item for item in (done.stdout or "").split("\0") if item.endswith(".c") and not excluded_path(item)})
        ordered = sorted(paths, key=lambda path: order_key(seed, repo, path))
        chosen = ordered[start:start + per_project]
        refuse_slug_collision(repo, chosen)
        rows += [{"repo": repo, "revision": revision, "file": path, "position": start + offset} for offset, path in enumerate(chosen)]
        counts.append({"repo": repo, "available": len(paths), "picked": len(chosen)})
    fresh.write_jsonl(out, rows)
    return rows, counts


# ----- scan (outside the sandbox) -----

def scan_command(tree: Path, files_json: Path, project_out: Path, repo: str, revision: str, t_dir: Path, seconds: int, resume: bool = False) -> list[str]:
    """One project's sandbox: the t folder read only, its tree read-write, its file list read only and its own output folder."""
    absolute = [fresh.posix(os.path.abspath(path)) for path in (t_dir, tree, files_json, project_out)]          # bubblewrap wants absolute sources
    binds = [("ro", absolute[0], "/dawnr/t"), ("rw", absolute[1], "/w/tree"), ("ro", absolute[2], "/w/files.json"), ("rw", absolute[3], "/out")]
    command = ["python3", "-B", "/dawnr/t/taste_marks.py", "scan-project", "--tree", "/w/tree", "--repo", repo, "--revision", revision, "--files", "/w/files.json", "--out", "/out", *(["--resume"] if resume else [])]
    return fresh.sandbox_command(binds, command, seconds=seconds)


def refuse_slug_collision(repo: str, files: list[str]) -> None:
    """Two picked files of one project whose paths make one folder name (`a/b.c` and `a__b.c`) would share a scan folder, and the second would remove the first's."""
    seen: dict[str, str] = {}
    for file in files:
        name = file_slug(file)
        if name in seen and seen[name] != file:
            raise FreshError(f"{repo}: {seen[name]} and {file} would both be scanned into the folder {name}")
        seen[name] = file


def picked_by_project(picked_file: Path) -> list[tuple[str, str, list[str]]]:
    """(repo, revision, files in pick order) for each project in the picked file, in the order of its first row."""
    found: dict[str, tuple[str, list[str]]] = {}
    for row in fresh.read_jsonl(picked_file):
        revision, files = found.setdefault(row["repo"], (row["revision"], []))
        if revision != row["revision"]:
            raise FreshError(f"{picked_file}: {row['repo']} has two revisions, {revision} and {row['revision']}")
        if row["file"] not in files:
            files.append(row["file"])
    for repo, (revision, files) in found.items():
        refuse_slug_collision(repo, files)
    return [(repo, revision, files) for repo, (revision, files) in found.items()]


def run_scan(picked_file: Path, work: Path, out: Path, jobs: int = 3, seconds: int = SCAN_SECONDS, t_dir: Path = HERE, runner=fresh.run_command, resume: bool = False) -> dict:
    """One sandbox for each project, JOBS of them at a time. A sandbox that exits with anything but 0, ends by the time limit, or cannot be started is a line in
    `OUT/scan-runs.jsonl` with the tail of its output; it does not stop the other projects. RESUME is passed on to `scan-project`."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    lock = threading.Lock()

    def log_run(repo: str, revision: str, code, output: str) -> None:
        with lock:
            fresh.append_jsonl(out / RUNS_NAME, {"repo": repo, "revision": revision, "exit": code, "output_tail": fresh.tail(output, 30, 3000)})

    def one(item: tuple[str, str, list[str]]) -> str:
        repo, revision, files = item
        try:
            tree, project_out = tree_of(work, repo), out / tree_name(repo)
            files_json = out / FILES_FOLDER / f"{tree_name(repo)}.json"
            fresh.write_json(files_json, files)          # before the tree check, so that `counts` has every picked file
            if not tree.is_dir():
                log_run(repo, revision, "no tree", f"{tree} is not there; run fetch first")
                return "failed"
            project_out.mkdir(parents=True, exist_ok=True)
            done = runner(scan_command(tree, files_json, project_out, repo, revision, t_dir, seconds, resume), timeout=seconds + 120)
        except subprocess.TimeoutExpired:
            log_run(repo, revision, "timeout", "")
            return "failed"
        except OSError as error:
            log_run(repo, revision, "error", f"{type(error).__name__}: {error}")
            return "failed"
        if done.returncode != 0:
            log_run(repo, revision, done.returncode, (done.stdout or "") + "\n" + (done.stderr or ""))
            return "failed"
        return "done"
    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        results = list(pool.map(one, picked_by_project(picked_file)))
    return {outcome: results.count(outcome) for outcome in sorted(set(results))}


# ----- scan-project (runs inside the sandbox) -----

def scan_namespace(includes: list[str], defines: list[str], out: Path, repo: str, revision: str) -> SimpleNamespace:
    """The arguments `native_scaffold.main` builds, for a whole-file scan of one file."""
    settings = fresh.SCAN_SETTINGS
    return SimpleNamespace(include=includes, define=defines, compiler=settings["compiler"], machine=settings["machine"], max_length=settings["max_length"],
                           unwind=settings["unwind"], timeout=settings["timeout"], memory_limit_mb=settings["memory_limit_mb"], solver=settings["solver"],
                           sample=settings["sample"], cbmc="cbmc", jobs=1, repository=repo, revision=revision, out=Path(out))


def scan_file(tree: Path, file: str, repo: str, revision: str, out: Path, runner, cache: dict) -> dict:
    """One file: prepare it (the whole file, no function), then the engine's whole-file scan. The line for `scan-log.jsonl`."""
    import native_scaffold as scaffold
    entry = {"file": file, "outcome": None, "detail": "", "step": None, "includes": [], "defines": [], "seconds": {}, "prepare_log": [], "functions": 0, "drafted": 0,
             "refused": 0, "candidates": 0}
    started = time.monotonic()
    try:
        unit, step, includes, defines = fresh.prepare_unit(tree, file, None, runner, entry["prepare_log"], cache=cache)
    except Exception as error:      # noqa: BLE001  a file that cannot be prepared is that file's outcome
        entry.update(outcome="does_not_preprocess", detail=fresh.decisive_line(str(error) if isinstance(error, fresh.Unprepared) else f"{type(error).__name__}: {error}"))
        entry["seconds"]["prepare"] = round(time.monotonic() - started, 1)
        return entry
    entry.update(step=step, includes=includes, defines=defines)
    entry["seconds"]["prepare"] = round(time.monotonic() - started, 1)
    folder = Path(out) / file_slug(file)
    shutil.rmtree(folder, ignore_errors=True)          # the engine refuses an existing folder
    absolute = [item if os.path.isabs(item) else str(Path(tree) / item) for item in includes]
    started = time.monotonic()
    try:
        report = scaffold.scan(Path(tree) / file, scan_namespace(absolute, defines, folder, repo, revision))
    except Exception as error:      # noqa: BLE001  a scan that raises is that file's outcome
        entry.update(outcome="scan_error", detail=fresh.decisive_line(f"{type(error).__name__}: {error}"))
    else:
        entry.update(outcome="scanned", functions=int(report.get("functions") or 0), drafted=int(report.get("drafted") or 0), refused=len(report.get("refused") or []),
                     candidates=len(report.get("candidates") or []))
    entry["seconds"]["scan"] = round(time.monotonic() - started, 1)
    return entry


def scan_project(tree: Path, repo: str, revision: str, files: list[str], out: Path, runner=fresh.run_command, resume: bool = False) -> dict:
    """Every file in order. Each file's line goes to `OUT/scan-log.jsonl` as the file ends. The log starts empty, since every file is scanned again, unless RESUME: then a
    file whose last log line says `scanned` and whose scan.json is there is left as it is (counted as `skipped`), and the earlier log lines stay."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    log = out / LOG_NAME
    earlier: dict[str, dict] = {}
    counts: dict[str, int] = {}
    if resume:
        entries, cut = read_log(log, tolerate_cut_line=True)
        if cut:          # the half line goes, or the next line would be written onto its end
            fresh.write_jsonl(log, entries)
            counts["ignored_cut_log_line"] = 1
            print(f"taste_marks: the last line of {log} was cut off and is ignored", file=sys.stderr)
        earlier = {entry["file"]: entry for entry in entries}
    else:
        log.write_text("", encoding="utf-8")
    cache: dict = {}
    for file in files:
        if earlier.get(file, {}).get("outcome") == "scanned" and (out / file_slug(file) / "scan.json").is_file():
            counts["skipped"] = counts.get("skipped", 0) + 1
            continue
        entry = scan_file(Path(tree), file, repo, revision, out, runner, cache)
        fresh.append_jsonl(log, entry)
        counts[entry["outcome"]] = counts.get(entry["outcome"], 0) + 1
    return counts


# ----- rows -----

def read_log(path: Path, tolerate_cut_line: bool = False) -> tuple[list[dict], bool]:
    """The lines of a `scan-log.jsonl` and whether its last line was cut off. A line that is not JSON is refused with its number, except, with TOLERATE_CUT_LINE, the last
    one: a sandbox stopped in the middle of an append leaves half a line there."""
    path = Path(path)
    lines = [line for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()] if path.is_file() else []
    entries = []
    for number, line in enumerate(lines, 1):
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError as error:
            if tolerate_cut_line and number == len(lines):
                return entries, True
            more = "; if the last line was cut off by a sandbox that stopped, `scan --resume` repairs it" if number == len(lines) else ""
            raise FreshError(f"{path} line {number} is not JSON: {error}{more}") from error
    return entries, False


def latest_log(project_out: Path) -> dict[str, dict]:
    """The last `scan-log.jsonl` line of each file of one project's scan."""
    return {entry["file"]: entry for entry in read_log(Path(project_out) / LOG_NAME)[0]}


def run_rows(picked_file: Path, work: Path, scans: Path, out: Path) -> dict:
    """One row, with its own scan folder, for each candidate of every scanned file."""
    scans = Path(scans)
    folders = scans / ROWS_FOLDER
    shutil.rmtree(folders, ignore_errors=True)          # derived from the scans: made again each time
    counts = collections.Counter()
    rows, seen = [], {}          # seen: the folder name of each row id
    for repo, revision, files in picked_by_project(picked_file):
        project_out = scans / tree_name(repo)
        logged = latest_log(project_out)
        for file in files:
            entry = logged.get(file)
            if entry is None or entry.get("outcome") != "scanned":
                counts["files_not_scanned"] += 1
                continue
            report = fresh.read_result(project_out / file_slug(file) / "scan.json")
            if report is None:
                counts["files_not_scanned"] += 1
                continue
            counts["files_scanned"] += 1
            counts["functions"] += int(report.get("functions") or 0)
            counts["drafted"] += int(report.get("drafted") or 0)
            counts["refused"] += len(report.get("refused") or [])
            for candidate in report.get("candidates") or []:
                identity = row_id(repo, file, candidate["function"])
                if identity in seen.values():
                    continue
                name = fresh.slug(identity)
                if name in seen:
                    raise FreshError(f"{seen[name]} and {identity} would both be written to the folder {name}")
                seen[name] = identity
                folder = folders / name
                folder.mkdir(parents=True)
                for name in (candidate["function"], f"{candidate['function']}-gate", f"{candidate['function']}-sample"):
                    source = project_out / file_slug(file) / name
                    if source.is_dir():
                        shutil.copytree(source, folder / name, symlinks=True)          # a link written inside the sandbox is copied as a link, never followed
                fresh.write_json(folder / "scan.json", fresh.scan_report(candidate, file, repo, revision))
                rows.append({"id": identity, "repo": repo, "revision": revision, "file": file, "function": candidate["function"],
                             "project": fresh.posix(os.path.abspath(tree_of(work, repo))), "scan": fresh.posix(os.path.abspath(folder)),
                             "includes": entry.get("includes") or [], "defines": entry.get("defines") or []})
                counts["candidates"] += 1
    rows.sort(key=lambda row: row["id"])
    fresh.write_jsonl(out, rows)
    return {name: counts[name] for name in ("files_scanned", "files_not_scanned", "functions", "drafted", "refused", "candidates")}


# ----- seal -----

def candidate_of(row: dict) -> dict:
    """The row's own candidate, as `scan.json` in its scan folder holds it (the row triage was given)."""
    report = fresh.read_json(Path(row["scan"]) / "scan.json")
    found = [item for item in report.get("candidates") or [] if item.get("function") == row["function"]]
    if len(found) != 1:
        raise FreshError(f"{row['id']}: {len(found)} candidates for the function in {row['scan']}/scan.json")
    return found[0]


def check_run(run: Path, head: str) -> dict:
    """What `run.json` says of the run to seal, as the `triage` block of the sealed file. Refuses a run that did not use the model, the domain files, or the frozen
    commit, and a run that did not end. HEAD is the frozen commit (7 to 40 hex characters); it matches the run's `git_head` as a prefix either way."""
    head = (head or "").strip().lower()
    if not HEAD_PATTERN.fullmatch(head):
        raise FreshError(f"--head {head!r} is not 7 to 40 hex characters")
    data = fresh.read_result(Path(run) / "run.json")
    if data is None:
        raise FreshError(f"{Path(run) / 'run.json'} is missing or is not a JSON object: seal only a folder that triage-all wrote")
    options = data.get("options") if isinstance(data.get("options"), dict) else {}
    found = str(data.get("git_head") or "").lower()
    problems = []
    if not options.get("model"):
        problems.append("the run did not use the model")
    if not options.get("domains"):
        problems.append("the run did not use domain files")
    if not options.get("student_name"):
        problems.append("the run names no student model")
    if not data.get("ended"):
        problems.append("the run did not end (ended is not set)")
    if not HEAD_PATTERN.fullmatch(found) or not (found.startswith(head) or head.startswith(found)):
        problems.append(f"the run's git_head {data.get('git_head')!r} is not the frozen head {head}")
    if problems:
        raise FreshError(f"{Path(run) / 'run.json'}: " + "; ".join(problems))
    return {"git_head": data["git_head"], "student_name": options["student_name"], "model": True, "domains": True}


def seal_rows(rows: list[dict], run: Path, head: str) -> dict:
    """The sealed content: the run's `triage` block (frozen head, student model, model and domain files used), and for each row its run-4 decision (the decision of the
    run, the checklist's answer included), its run-5 decision (before the checklist), the gate's outcome and what the run says of it. A row with no report, a failed row,
    an unchecked one, a report made without the model, without a domain file or about another scan row than the row's own makes this refuse (taste_fresh.read_run and more)."""
    if not rows:
        raise FreshError("the rows file holds no rows")
    triage = check_run(run, head)
    labelled = [{**row, "label": fresh.USEFUL, "stratum": "marks"} for row in rows]          # read_run wants a label and a stratum; neither is used here
    scored, problems = fresh.read_run("run4", Path(run), labelled)
    if problems:
        raise fresh.ScoreRefused(problems)
    sealed = []
    for item, row in zip(scored, rows):
        report = fresh.read_json(Path(run) / f"{fresh.slug(row['id'])}.json")
        entry = next(entry for entry in report["rows"] if entry.get("function") == row["function"])
        if not item["model_used"]:
            problems.append(("run4", row["id"], "the report says the model was not used"))
        if not (report.get("domain") or {}).get("path"):          # triage-all goes on without a file that is not in its folder
            problems.append(("run4", row["id"], "the report was made without a domain file for the row"))
        if entry.get("scan") != candidate_of(row):
            problems.append(("run4", row["id"], "the report's scan row is not the candidate in the row's scan folder (rows were made again after triage?)"))
        shown_by_r4 = item["rule"] == "R4" or item["overruled"] == "R4"
        sealed.append({"id": row["id"], "run4": item["decision"], "run5": "show" if shown_by_r4 else item["decision"], "rule": item["rule"], "overruled": item["overruled"],
                       "model_error": entry.get("model_error"), "gate": (entry.get("gate") or {}).get("outcome")})
    if problems:
        raise fresh.ScoreRefused(problems)
    return {"format": SEALED_FORMAT, "triage": triage, "rows": sorted(sealed, key=lambda item: item["id"])}


def run_seal(rows_file: Path, run: Path, out: Path, head: str) -> str:
    fresh.write_json(out, seal_rows(fresh.read_jsonl(rows_file), run, head))
    return sha256_of(out)


# ----- sheet -----

def definition_line(tree: Path, file: str, function: str) -> int | None:
    """The line where FUNCTION is defined in FILE of the tree: the first that starts in column 0 (not a `#`, `//`, `/*` or `*` line), holds `FUNCTION (` (the name may
    start the line) and is followed by a `{` before any `;` (a declaration or a call has a `;` first)."""
    try:
        text = (Path(tree) / file).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    pattern = re.compile(r"^(?=\S).*\b" + re.escape(function) + r"\s*\(")          # a line that starts in column 0; the name may be its first word
    offset = 0
    for number, raw in enumerate(text.split("\n"), 1):          # GitHub numbers lines by LF only: a form feed or a Unicode line separator is not a line end
        line = raw.rstrip("\r")
        found = None if line.startswith(("#", "//", "/*", "*")) else pattern.match(line)
        if found:
            after = re.search(r"[{;]", text[offset + found.end():])
            if after and after.group(0) == "{":
                return number
        offset += len(raw) + 1
    return None


def shorten(text, width: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= width else text[:width] + "..."


def input_text(scan_row: dict) -> str:
    """The witness as name=value pairs, else the sampler's first draw."""
    witness = scan_row.get("witness")
    if isinstance(witness, dict) and witness:
        pairs = []
        for name in sorted(witness):
            value = witness[name]
            pairs.append(f"{name}={shorten(value if isinstance(value, str) else json.dumps(value, sort_keys=True), VALUE_WIDTH)}")
        return shorten(", ".join(pairs), INPUT_WIDTH)
    draws = (scan_row.get("sample") or {}).get("first_inputs")
    if isinstance(draws, list) and draws:
        return shorten(draws[0], INPUT_WIDTH)
    return "none recorded"


def sanitizer_text(scan_row: dict) -> str | None:
    """The sanitizer's line: the one the witness gave, else the first line of the sampler's report that names a sanitizer or a runtime error."""
    line = scan_row.get("sanitizer")
    if isinstance(line, str) and line.strip():
        return shorten(line, INPUT_WIDTH)
    report = (scan_row.get("sample") or {}).get("report")
    for text in str(report or "").splitlines():
        if SANITIZER_WORDS.search(text):
            return shorten(text, INPUT_WIDTH)
    return None


def code_span(text) -> str:
    """TEXT as a Markdown code span, so that `*p`, `a->b` or `_x_` is shown as it is; the fence is longer than any run of backticks inside."""
    text = str(text) or "none recorded"
    fence = "`" * (max((len(run) for run in re.findall(r"`+", text)), default=0) + 1)
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{fence}{pad}{text}{pad}{fence}"


def card(number: int, row: dict, scan_row: dict) -> str:
    """One card, from one fixed template. Only facts of the raw scan: nothing a triage report holds."""
    link = f"https://github.com/{row['repo']}/blob/{row['revision']}/{row['file']}"
    line = definition_line(Path(row["project"]), row["file"], row["function"])
    failing = [str(item) for item in (scan_row.get("failing") or [])[:2]]
    lines = [f"## {number}", "", f"- Project: {code_span(row['repo'])}", f"- File: {code_span(row['file'])}", f"- Function: {code_span(row['function'])}",
             f"- Link: {link}{f'#L{line}' if line else ''}", f"- What failed: {'; '.join(code_span(item) for item in failing) if failing else 'none recorded'}",
             f"- Input: {code_span(input_text(scan_row))}"]
    sanitizer = sanitizer_text(scan_row)
    if sanitizer:
        lines.append(f"- Sanitizer: {code_span(sanitizer)}")
    return "\n".join(lines) + "\n"


def scan_row_of(row: dict) -> dict:
    report = fresh.read_json(Path(row["scan"]) / "scan.json")
    found = [item for item in report.get("rows") or [] if item.get("function") == row["function"]]
    if len(found) != 1:
        raise FreshError(f"{row['id']}: {len(found)} rows for the function in {row['scan']}/scan.json")
    return found[0]


def refuse_to_overwrite(out: Path, key: dict[str, str]) -> None:
    """A marks.csv with any mark in it, or a key.json that is not the new key, is not written over: marks cannot be made again."""
    marked = Path(out) / "marks.csv"
    if marked.is_file():
        lines = marked.read_text(encoding="utf-8-sig").splitlines()
        check_header(marked, lines)          # a file saved with other separators is not read for marks, so it is not written over either
        for line in lines[1:]:
            if line.partition(",")[2].strip():
                raise FreshError(f"{marked} already holds marks; the sheet will not write over them (use a new --out)")
    keyed = Path(out) / "key.json"
    if keyed.is_file() and fresh.read_result(keyed) != key:
        raise FreshError(f"{keyed} is not the key of these rows and seed; the sheet will not write over it (use a new --out)")


def run_sheet(rows_file: Path, seed: str, out: Path, sealed_file: Path) -> dict:
    """Writes the sheet. SEALED_FILE must be there and hold the ids of exactly these rows (only the ids are read, never a decision), so that the order of the steps
    (the decisions are sealed, then the sheet) is held by the code."""
    rows = sorted(fresh.read_jsonl(rows_file), key=lambda row: hashlib.sha256(f"{seed}:{row['id']}".encode("utf-8")).hexdigest())
    sealed_ids = {item["id"] for item in fresh.read_json(sealed_file)["rows"]}
    if sealed_ids != {row["id"] for row in rows}:
        different = sorted(sealed_ids ^ {row["id"] for row in rows})
        raise FreshError(f"{sealed_file} and {rows_file} do not hold the same rows: {', '.join(different[:5])}")
    out = Path(out)
    key = {str(number): row["id"] for number, row in enumerate(rows, 1)}
    refuse_to_overwrite(out, key)
    out.mkdir(parents=True, exist_ok=True)
    cards = [card(number, row, scan_row_of(row)) for number, row in enumerate(rows, 1)]
    (out / "sheet.md").write_text("# Findings to mark\n\n" + QUESTION + "\n\n" + "\n".join(cards), encoding="utf-8", newline="\n")
    (out / "marks.csv").write_text("number,mark\n" + "".join(f"{number},\n" for number in range(1, len(rows) + 1)), encoding="utf-8", newline="\n")
    fresh.write_json(out / "key.json", key)
    return {"cards": len(rows)}


# ----- score -----

MARKS_HEADER = "number,mark"


def check_header(path: Path, lines: list[str]) -> None:
    """Refuses a marks file whose first line, after a BOM and its line end, is not exactly `number,mark`."""
    if not lines or lines[0] != MARKS_HEADER:
        raise FreshError(f"{path} line 1: the header must be exactly {MARKS_HEADER}, not {(lines[0] if lines else '')!r}")


def read_marks(path: Path, key: dict[str, str]) -> dict[str, str]:
    """The mark of each card number in KEY: `useful`, `not_useful`, `skip` or `` (empty). Refuses the line it cannot read, a number not in KEY, a number twice and a number
    with no line."""
    text = Path(path).read_text(encoding="utf-8-sig")
    check_header(path, text.splitlines())
    rows = list(csv.reader(text.splitlines()))
    marks: dict[str, str] = {}
    for line, cells in enumerate(rows[1:], 2):
        if not any(cell.strip() for cell in cells):
            continue
        shown = ",".join(cells)
        if len(cells) > 2:
            raise FreshError(f"{path} line {line}: {shown!r} has more than two columns")
        number, mark = cells[0].strip(), (cells[1].strip().lower() if len(cells) == 2 else "")
        if number not in key:
            raise FreshError(f"{path} line {line}: {shown!r} names a card that is not in the key")
        if number in marks:
            raise FreshError(f"{path} line {line}: card {number} is marked twice")
        if mark in MARK_LABELS:
            marks[number] = MARK_LABELS[mark]
        elif mark in (SKIPPED, EMPTY):
            marks[number] = mark
        else:
            raise FreshError(f"{path} line {line}: {shown!r} is not yes, no or skip")
    missing = sorted(set(key) - set(marks), key=int)
    if missing:
        raise FreshError(f"{path} has no line for card {', '.join(missing[:10])}")
    return marks


def share(count: int, of: int) -> float | None:
    return count / of if of else None


def run_score(sealed_file: Path, sha: str, key_file: Path, marks_file: Path) -> dict:
    """One set: `run_score_sets` with a single set."""
    return run_score_sets([(sealed_file, sha, key_file, marks_file)])


def run_score_sets(sets: list[tuple[Path, str, Path, Path]]) -> dict:
    """The marks of one or more sets (a set is a sealed file, its published digest, its key and its marks), scored together. Every digest is checked first; the sets
    must have been sealed from the same filter and must have no row id in common. A card is named `SET:NUMBER`, the set counted from 1."""
    loaded = []
    for index, (sealed_file, sha, key_file, marks_file) in enumerate(sets, 1):
        actual = sha256_of(sealed_file)
        if actual != sha.strip().lower():
            raise FreshError(f"set {index}: {sealed_file} has SHA-256 {actual}, not {sha.strip().lower()}; it is not the sealed file")
        loaded.append((index, actual, sealed_file, key_file, marks_file, fresh.read_json(sealed_file)))
    owner: dict[str, int] = {}
    for index, _, sealed_file, _, _, data in loaded:
        for item in data["rows"]:
            if item["id"] in owner:
                raise FreshError(f"{item['id']} is in sets {owner[item['id']]} and {index}: the sets must not share a row")
            owner[item["id"]] = index
        if data.get("triage") != loaded[0][5].get("triage"):
            raise FreshError(f"set {index}: {sealed_file} was sealed from another run than set 1 (its triage block differs)")
    counts = {"cards": 0, "useful": 0, "not_useful": 0, "skipped": 0, "empty": 0}
    labelled: dict[str, list[tuple[str, str]]] = {"run4": [], "run5": []}
    cards, every, listed = {}, [], []
    for index, actual, sealed_file, key_file, marks_file, data in loaded:
        sealed = {item["id"]: item for item in data["rows"]}
        key = fresh.read_json(key_file)
        if set(key.values()) != set(sealed):
            different = sorted(set(key.values()) ^ set(sealed))
            raise FreshError(f"set {index}: {key_file} and {sealed_file} do not hold the same rows: {', '.join(different[:5])}")
        marks = read_marks(marks_file, key)
        counts["cards"] += len(key)
        listed.append({"set": index, "sealed_sha256": actual, "cards": len(key)})
        every += list(sealed.values())
        for number, mark in marks.items():
            item = sealed[key[number]]
            cards[f"{index}:{number}"] = {"mark": mark or "empty", "run4": item["run4"], "run5": item["run5"]}
            if mark == SKIPPED:
                counts["skipped"] += 1
            elif mark == EMPTY:
                counts["empty"] += 1
            else:
                counts[mark] += 1
                for name in labelled:
                    labelled[name].append((mark, item[name]))
    counts["marked"] = counts["useful"] + counts["not_useful"]
    runs = {}
    for name, pairs in labelled.items():
        measures = fresh.metrics(pairs)
        runs[name] = {**measures, **fresh.verdict_of(measures)}
    decisions = {"n": len(every), **{f"run4_{name}": sum(1 for item in every if item["run4"] == name) for name in ("show", "unknown", "hold")},
                 **{f"run5_{name}": sum(1 for item in every if item["run5"] == name) for name in ("show", "unknown", "hold")},
                 "checklist_held_after_r4": sum(1 for item in every if item["run5"] == "show" and item["run4"] == "hold"),
                 "gate_errors": sum(1 for item in every if item.get("gate") in GATE_UNFINISHED)}
    shares = {"useful_of_marked": share(counts["useful"], counts["marked"]), "skipped_or_empty_of_cards": share(counts["skipped"] + counts["empty"], counts["cards"]),
              "run4_shown_of_sealed": share(decisions["run4_show"] + decisions["run4_unknown"], decisions["n"])}
    return {"sets": listed, "counts": counts, "shares": shares, "sealed_decisions": decisions, "runs": runs, "baselines": fresh.baselines(counts["useful"], counts["not_useful"]),
            "cards": cards}


def score_table(summary: dict) -> str:
    head = ("name", "n", "useful", "not_useful", "shown", "held", "unused_shown [95% Wilson]", "sens [95%]", "spec [95%]", "verdict")
    lines = [head]
    for name, run in [*summary["runs"].items(), *summary["baselines"].items()]:
        lines.append((name, fresh.fmt(run["n"]), fresh.fmt(run["useful"]), fresh.fmt(run["not_useful"]), fresh.fmt(run["shown"]), fresh.fmt(run["held"]),
                      fresh.fmt_ci(run["unused_among_shown"], run.get("unused_among_shown_ci")), fresh.fmt_ci(run["sensitivity"], run.get("sensitivity_ci")),
                      fresh.fmt_ci(run["specificity"], run.get("specificity_ci")), fresh.verdict_text(run)))
    widths = [max(len(str(line[index])) for line in lines) for index in range(len(head))]
    text = "\n".join("  ".join(str(cell).ljust(widths[index]) for index, cell in enumerate(line)) for line in lines) + "\n"
    return (text + "sets: " + json.dumps(summary["sets"], sort_keys=True) + "\n" + "counts: " + json.dumps(summary["counts"], sort_keys=True) + "\n"
            + "shares: " + json.dumps(summary["shares"], sort_keys=True) + "\n"
            + "sealed decisions, every sealed row (marked or not), with the rows whose gate did not finish: " + json.dumps(summary["sealed_decisions"], sort_keys=True) + "\n")


# ----- counts -----

def run_counts(work: Path, scans: Path | list[Path]) -> dict:
    """The funnel of the test from the files the commands wrote. SCANS is one scans folder or a list of them (the sets of an extended test); the numbers are summed."""
    roots = [Path(item) for item in (scans if isinstance(scans, (list, tuple)) else [scans])]
    fetches = collections.Counter(row["status"] for row in latest_fetches(work).values())
    outcomes, refusals = collections.Counter(), collections.Counter()
    totals = collections.Counter()
    picked = failed_runs = logged = 0
    for root in roots:
        for path in sorted((root / FILES_FOLDER).glob("*.json")) if (root / FILES_FOLDER).is_dir() else []:
            picked += len(fresh.read_json(path))
        for project_out in sorted(path for path in root.iterdir() if path.is_dir() and (path / LOG_NAME).is_file()):
            for file, entry in latest_log(project_out).items():
                logged += 1
                outcomes[entry["outcome"]] += 1
                if entry["outcome"] != "scanned":
                    continue
                report = fresh.read_result(project_out / file_slug(file) / "scan.json")
                if report is None:
                    totals["scan_json_missing"] += 1          # `rows` does not count such a file as scanned either
                    continue
                totals["files_scanned"] += 1
                totals["functions"] += int(report.get("functions") or 0)
                totals["drafted"] += int(report.get("drafted") or 0)
                totals["candidates"] += len(report.get("candidates") or [])
                for item in report.get("refused") or []:
                    refusals[str(item.get("refused") if isinstance(item, dict) else item).split("(")[0].strip()] += 1
        failed_runs += len(fresh.read_jsonl(root / RUNS_NAME))
    preprocessed = outcomes["scanned"] + outcomes["scan_error"]
    return {"projects_fetched": fetches["fetched"] + fetches["skipped"], "projects_fetch_failed": fetches["failed"], "files_picked": picked,
            "files_not_reached": picked - logged, "files_preprocessed": preprocessed, "files_does_not_preprocess": outcomes["does_not_preprocess"],
            "files_scan_error": outcomes["scan_error"], "files_scanned": totals["files_scanned"], "functions": totals["functions"], "drafted": totals["drafted"],
            "refused": sum(refusals.values()), "refused_by_reason": dict(refusals.most_common()), "candidates": totals["candidates"],
            "scan_json_missing": totals["scan_json_missing"], "sandbox_runs_failed": failed_runs,
            "shares": {"files_preprocessed_of_picked": share(preprocessed, picked), "drafted_of_functions": share(totals["drafted"], totals["functions"])}}


# ----- command line -----

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    item = sub.add_parser("fetch", help="make each project's tree at its revision (git, network, no project code)")
    item.add_argument("--projects", type=Path, required=True)
    item.add_argument("--work", type=Path, required=True)
    item = sub.add_parser("pick", help="pick K C files of each fetched project, in a fixed pseudo-random order")
    item.add_argument("--projects", type=Path, required=True)
    item.add_argument("--work", type=Path, required=True)
    item.add_argument("--per-project", type=int, required=True)
    item.add_argument("--start", type=int, default=0)
    item.add_argument("--out", type=Path, required=True)
    item.add_argument("--seed", default=DEFAULT_SEED)
    item = sub.add_parser("scan", help="scan each project's picked files in its own sandbox (WSL)")
    item.add_argument("--picked", type=Path, required=True)
    item.add_argument("--work", type=Path, required=True)
    item.add_argument("--out", type=Path, required=True)
    item.add_argument("--jobs", type=int, default=3)
    item.add_argument("--seconds", type=int, default=SCAN_SECONDS)
    item.add_argument("--dawnr", type=Path, default=HERE, help="the t/ folder bound read only into each sandbox")
    item.add_argument("--resume", action="store_true", help="in each sandbox, leave a file alone whose scan finished (see scan-project)")
    item = sub.add_parser("scan-project", help="inside the sandbox: prepare and scan each file of one project")
    item.add_argument("--tree", type=Path, required=True)
    item.add_argument("--repo", required=True)
    item.add_argument("--revision", required=True)
    item.add_argument("--files", type=Path, required=True)
    item.add_argument("--out", type=Path, required=True)
    item.add_argument("--resume", action="store_true", help="skip a file whose log line says scanned and whose scan.json is there; keep the earlier log lines")
    item = sub.add_parser("rows", help="one row, with its own scan folder, for each candidate of the scans")
    item.add_argument("--picked", type=Path, required=True)
    item.add_argument("--work", type=Path, required=True)
    item.add_argument("--scans", type=Path, required=True)
    item.add_argument("--out", type=Path, required=True)
    item = sub.add_parser("seal", help="write each row's run-4 and run-5 decisions, and print the file's SHA-256")
    item.add_argument("--rows", type=Path, required=True)
    item.add_argument("--run", type=Path, required=True, help="the folder triage-all wrote for the run 4 filter (with the model and the domain files, and ended)")
    item.add_argument("--head", required=True, help="the frozen filter's git commit, 7 to 40 hex characters; the run's git_head must match it as a prefix")
    item.add_argument("--out", type=Path, required=True)
    item = sub.add_parser("sheet", help="write the findings to mark (sheet.md), marks.csv and key.json")
    item.add_argument("--rows", type=Path, required=True)
    item.add_argument("--seed", required=True)
    item.add_argument("--sealed", type=Path, required=True, help="the sealed file of these rows (its ids must be the rows' ids; no decision is read)")
    item.add_argument("--out", type=Path, required=True)
    item = sub.add_parser("score", help="join the marks with the sealed decisions and score them (one set, or several with --set)")
    item.add_argument("--set", nargs=4, action="append", default=[], metavar=("SEALED", "SHA", "KEY", "MARKS"), help="one set; repeat it for an extended test")
    item.add_argument("--sealed", type=Path, default=None, help="the one-set form, with --sha, --key and --marks")
    item.add_argument("--sha", default=None)
    item.add_argument("--key", type=Path, default=None)
    item.add_argument("--marks", type=Path, default=None)
    item.add_argument("--out", type=Path, required=True)
    item = sub.add_parser("counts", help="the funnel of the test, from the files the commands wrote")
    item.add_argument("--work", type=Path, required=True)
    item.add_argument("--scans", type=Path, action="append", required=True, help="a scans folder; repeat it for each set of an extended test")
    return parser


def main(argv=None, runner=fresh.run_command) -> int:
    args = build_parser().parse_args(argv)

    def say(data) -> None:
        sys.stdout.write(json.dumps(data, sort_keys=True) + "\n")

    try:
        if args.command == "fetch":
            say(run_fetch(args.projects, args.work, runner))
        elif args.command == "pick":
            rows, counts = run_pick(args.projects, args.work, args.per_project, args.start, args.out, args.seed, runner)
            for item in counts:
                sys.stdout.write(f"{item['repo']}: {item['available']} files available, {item['picked']} picked{', ' + item['note'] if item.get('note') else ''}\n")
            say({"picked": len(rows)})
        elif args.command == "scan":
            say(run_scan(args.picked, args.work, args.out, args.jobs, args.seconds, args.dawnr, runner, args.resume))
        elif args.command == "scan-project":
            say(scan_project(args.tree, args.repo, args.revision, fresh.read_json(args.files), args.out, runner, args.resume))
        elif args.command == "rows":
            say(run_rows(args.picked, args.work, args.scans, args.out))
        elif args.command == "seal":
            sys.stdout.write(run_seal(args.rows, args.run, args.out, args.head) + "\n")
        elif args.command == "sheet":
            say(run_sheet(args.rows, args.seed, args.out, args.sealed))
        elif args.command == "score":
            one = [args.sealed, args.sha, args.key, args.marks]
            if args.set and any(item is not None for item in one):
                raise FreshError("give --set (repeated) or --sealed, --sha, --key and --marks, not both")
            if not args.set and any(item is None for item in one):
                raise FreshError("give --set SEALED SHA KEY MARKS (repeated for several sets) or all of --sealed, --sha, --key and --marks")
            summary = run_score_sets([(Path(a), b, Path(c), Path(d)) for a, b, c, d in args.set] if args.set else [tuple(one)])
            fresh.write_json(args.out, summary)
            sys.stdout.write(score_table(summary))
        elif args.command == "counts":
            sys.stdout.write(json.dumps(run_counts(args.work, args.scans), indent=1, sort_keys=True) + "\n")
    except fresh.ScoreRefused as error:
        print("seal refused: these rows cannot be sealed; fix or rerun them and seal again", file=sys.stderr)
        for run, pr_id, why in error.problems:
            print(f"  {run}\t{pr_id}\t{why}", file=sys.stderr)
        return 1
    except (FreshError, OSError, LookupError, ValueError, subprocess.SubprocessError) as error:
        print(f"taste_marks: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
