"""Controls for the blind-marks test of the taste filter (t/taste_marks.py): fakes only. No network, no CBMC and no compiler: the runner, the sandbox call and the
engine's scan are replaced."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import native_scaffold as scaffold
import taste_fresh as fresh
import taste_marks as marks

REV = "a" * 40
REV2 = "b" * 40


class Done:
    def __init__(self, stdout="", returncode=0, stderr=""):
        self.stdout, self.returncode, self.stderr = stdout, returncode, stderr


class Runner:
    """A runner that records each call and answers by a handler: text, a Done, or an exception to raise."""

    def __init__(self, handler=lambda argv, cwd: ""):
        self.handler, self.calls = handler, []

    def __call__(self, argv, cwd=None, timeout=None, env=None):
        self.calls.append((list(argv), cwd))
        answer = self.handler(list(argv), cwd)
        if isinstance(answer, BaseException):
            raise answer
        return answer if isinstance(answer, Done) else Done(answer)

    def argvs(self):
        return [argv for argv, _ in self.calls]


def write_jsonl(path, rows):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def write_projects(tmp_path, projects):
    path = tmp_path / "projects.json"
    path.write_text(json.dumps([{"repo": repo, "revision": revision} for repo, revision in projects]), encoding="utf-8")
    return path


# ----- fetch -----

def test_fetch_makes_a_tree_at_the_revision_skips_one_already_there_and_logs_a_failure_as_a_row(tmp_path):
    projects = write_projects(tmp_path, [("o/good", REV), ("o/bad", REV2), ("o/there", REV)])
    work = tmp_path / "work"
    (work / "trees" / "o__there" / ".git").mkdir(parents=True)

    def handler(argv, cwd):
        if argv[:2] == ["git", "rev-parse"]:
            return Done(REV + "\n")
        if argv[:2] == ["git", "init"]:
            (Path(cwd) / ".git").mkdir(exist_ok=True)
        if argv[:2] == ["git", "fetch"] and argv[-1] == REV2:
            return Done("", 128, "warning: x\nfatal: couldn't find remote ref " + REV2)
        return Done("")
    runner = Runner(handler)
    counts = marks.run_fetch(projects, work, runner)
    assert counts == {"fetched": 1, "failed": 1, "skipped": 1}
    good = [argv for argv, cwd in runner.calls if cwd == work / "trees" / "o__good"]
    assert good == [["git", "init", "-q"], ["git", "remote", "add", "origin", "https://github.com/o/good.git"], ["git", "fetch", "-q", "--depth", "1", "origin", REV],
                    ["git", "checkout", "-q", "--detach", "FETCH_HEAD"]]
    rows = read_jsonl(work / "fetch.jsonl")
    assert [(row["repo"], row["status"]) for row in rows] == [("o/good", "fetched"), ("o/bad", "failed"), ("o/there", "skipped")]
    assert "fatal: couldn't find remote ref" in rows[1]["detail"] and set(rows[0]) == {"repo", "revision", "status", "detail"}
    assert not any(argv[:2] == ["git", "checkout"] for argv, cwd in runner.calls if cwd == work / "trees" / "o__bad")          # a failed fetch stops that project only


def test_fetch_takes_a_timeout_and_a_remote_left_by_an_earlier_try_as_that_projects_outcome(tmp_path):
    projects = write_projects(tmp_path, [("o/slow", REV), ("o/again", REV)])
    work = tmp_path / "work"

    def handler(argv, cwd):
        if argv[:2] == ["git", "fetch"] and cwd.name == "o__slow":
            return subprocess.TimeoutExpired(argv, 900)
        if argv[:3] == ["git", "remote", "add"] and cwd.name == "o__again":
            return Done("", 3, "error: remote origin already exists.")
        return Done("")
    runner = Runner(handler)
    assert marks.run_fetch(projects, work, runner) == {"failed": 1, "fetched": 1}
    assert any(argv[:3] == ["git", "remote", "set-url"] for argv, _ in runner.calls)
    assert "timeout" in read_jsonl(work / "fetch.jsonl")[0]["detail"]


def test_a_projects_file_with_a_bad_entry_is_refused_naming_it(tmp_path):
    for entry, words in (({"repo": "no-slash", "revision": REV}, "owner/name"), ({"repo": "o/r", "revision": "abc"}, "40-character"), ({"repo": "o/r"}, "40-character")):
        path = tmp_path / "p.json"
        path.write_text(json.dumps([entry]), encoding="utf-8")
        with pytest.raises(fresh.FreshError, match=words):
            marks.load_projects(path)
    path.write_text(json.dumps([{"repo": "o/r", "revision": REV}, {"repo": "o/r", "revision": REV2}]), encoding="utf-8")
    with pytest.raises(fresh.FreshError, match="twice"):
        marks.load_projects(path)
    assert marks.main(["fetch", "--projects", str(path), "--work", str(tmp_path / "w")]) == 2


# ----- pick -----

FILES = ["src/a.c", "src/b.c", "lib/c.c", "src/sub/d.c", "e.c", "src/f.c", "test/t.c", "src/tests/u.c", "src/Third_Party/v.c", "deps/w.c", "vendor/x.c", "contrib/y.c", "external/z.c",
         "src/example/q.c", "fuzz/r.c", "src/test.c", "src/contrib_util.c"]


def fetched_world(tmp_path, repos=("o/r",)):
    work = tmp_path / "work"
    projects = write_projects(tmp_path, [(repo, REV) for repo in repos])
    for repo in repos:
        (work / "trees" / marks.tree_name(repo)).mkdir(parents=True)
        fresh.append_jsonl(work / "fetch.jsonl", {"repo": repo, "revision": REV, "status": "fetched", "detail": REV})
    return projects, work


def listing(files):
    return "\0".join(files) + "\0"


def test_pick_is_deterministic_leaves_out_test_and_vendor_folders_and_orders_by_the_hash(tmp_path):
    projects, work = fetched_world(tmp_path)
    runner = Runner(lambda argv, cwd: Done(listing(FILES + ["README.md"])))
    rows, counts = marks.run_pick(projects, work, 100, 0, tmp_path / "all.jsonl", runner=runner)
    kept = {"src/a.c", "src/b.c", "lib/c.c", "src/sub/d.c", "e.c", "src/f.c", "src/test.c", "src/contrib_util.c"}          # a file named test.c or contrib_util.c stays: only folders count
    assert {row["file"] for row in rows} == kept and counts == [{"repo": "o/r", "available": 8, "picked": 8}]
    assert runner.argvs() == [["git", "ls-files", "-z", "--", "*.c"]]
    expected = sorted(kept, key=lambda path: (hashlib.sha256(f"taste-marks-1:o/r:{path}".encode()).hexdigest(), path))
    assert [row["file"] for row in rows] == expected and [row["position"] for row in rows] == list(range(8))
    assert rows[0] == {"repo": "o/r", "revision": REV, "file": expected[0], "position": 0}
    marks.run_pick(projects, work, 100, 0, tmp_path / "again.jsonl", runner=runner)
    assert (tmp_path / "all.jsonl").read_bytes() == (tmp_path / "again.jsonl").read_bytes()
    marks.run_pick(projects, work, 100, 0, tmp_path / "other.jsonl", seed="another seed", runner=runner)
    assert (tmp_path / "other.jsonl").read_bytes() != (tmp_path / "all.jsonl").read_bytes()


def test_pick_takes_positions_start_to_start_plus_k_and_skips_a_project_that_was_not_fetched(tmp_path):
    projects, work = fetched_world(tmp_path, ("o/r", "p/q"))
    fresh.write_jsonl(work / "fetch.jsonl", [{"repo": "o/r", "revision": REV, "status": "fetched", "detail": ""}, {"repo": "p/q", "revision": REV, "status": "failed", "detail": "x"}])
    runner = Runner(lambda argv, cwd: Done(listing(FILES)))
    everything, _ = marks.run_pick(projects, work, 100, 0, tmp_path / "all.jsonl", runner=runner)
    first, counts = marks.run_pick(projects, work, 3, 0, tmp_path / "first.jsonl", runner=runner)
    second, _ = marks.run_pick(projects, work, 3, 3, tmp_path / "second.jsonl", runner=runner)
    assert [row["file"] for row in first + second] == [row["file"] for row in everything[:6]] and [row["position"] for row in second] == [3, 4, 5]
    assert counts == [{"repo": "o/r", "available": 8, "picked": 3}, {"repo": "p/q", "available": 0, "picked": 0, "note": "not fetched"}]
    assert len(runner.calls) == 3 * 1          # one git call for the one fetched project, each time


def test_the_pick_command_prints_a_count_for_each_project(tmp_path, capsys):
    projects, work = fetched_world(tmp_path)
    runner = Runner(lambda argv, cwd: Done(listing(FILES)))
    assert marks.main(["pick", "--projects", str(projects), "--work", str(work), "--per-project", "2", "--out", str(tmp_path / "picked.jsonl")], runner=runner) == 0
    out = capsys.readouterr().out
    assert "o/r: 8 files available, 2 picked" in out and len(read_jsonl(tmp_path / "picked.jsonl")) == 2


# ----- the fake engine -----

def candidate(function="fill", **extra):
    return {"function": function, "case": f"/out/x/{function}", "verdict": "counterexample", "reason": "r", "failing": ["a[i] may be out of bounds", "second text", "third text"],
            "witness": {"n": "05", "buf": "0000"}, "witness_statuses": ["memory_error"], "sanitizer": "ERROR: AddressSanitizer: heap-buffer-overflow", "candidate": True,
            "doubt": None, "project_assert": False, "sample": {"status": "sanitizer_report", "first_inputs": ["12: n=5"], "report": "ERROR: AddressSanitizer: x"}, **extra}


def clean(function):
    return {**candidate(function), "verdict": "complete", "candidate": False, "witness": None, "sanitizer": None, "sample": {"status": "no_failure"}}


class Engine:
    """load_unit and scan replaced. `scans` is a list of answers, one for each file that preprocesses: an exception, or a list of rows (a row with candidate false is not a
    candidate) plus optional refusals as a tuple (rows, refused)."""

    def __init__(self, monkeypatch, loads=None, scans=None):
        self.loads, self.scans, self.load_calls, self.scan_calls = list(loads or []), list(scans or []), [], []
        monkeypatch.setattr(scaffold, "load_unit", self.load_unit)
        monkeypatch.setattr(scaffold, "scan", self.scan)

    def load_unit(self, source, includes, defines, compiler="gcc", machine="LP64", timeout=120):
        self.load_calls.append({"source": Path(source), "includes": list(includes), "defines": list(defines)})
        answer = self.loads.pop(0) if self.loads else "ok"
        if isinstance(answer, BaseException):
            raise answer
        return {"own": {"f"}, "functions": {"f": 0}}

    def scan(self, source, args):
        self.scan_calls.append({"source": Path(source), "args": args})
        answer = self.scans.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        rows, refused = answer if isinstance(answer, tuple) else (answer, [])
        args.out.mkdir(parents=True, exist_ok=False)
        for row in rows:
            for suffix in ("", "-gate", "-sample"):
                (args.out / (row["function"] + suffix)).mkdir()
                (args.out / (row["function"] + suffix) / "marker.txt").write_text(row["function"] + suffix, encoding="utf-8")
        report = {"format": "dawnr-native-scan", "source": Path(source).name, "repository": args.repository, "revision": args.revision, "functions": len(rows) + len(refused),
                  "drafted": len(rows), "refused": refused, "verdicts": {}, "candidates": [row for row in rows if row["candidate"]], "project_asserts": [], "rows": rows,
                  "reminder": "a candidate is not a bug until someone has read it"}
        (args.out / "scan.json").write_text(json.dumps(report), encoding="utf-8")
        return report


def make_tree(tmp_path, files=("src/a.c", "src/b.c"), repo="o/r", extra=()):
    tree = marks.tree_of(tmp_path / "work", repo)
    for file in files:
        (tree / file).parent.mkdir(parents=True, exist_ok=True)
        (tree / file).write_text(f"int fill(int n) {{ return n; }}\n/* {file} */\nint other(int n)\n{{\n return n;\n}}\n", encoding="utf-8")
    for name in extra:
        (tree / name).write_text("", encoding="utf-8")
    return tree


# ----- scan-project (inside the sandbox) -----

def test_scan_project_prepares_the_whole_file_scans_it_and_logs_each_outcome(tmp_path, monkeypatch):
    tree = make_tree(tmp_path, ("src/a.c", "src/b.c", "src/c.c"))
    engine = Engine(monkeypatch, loads=["ok", ValueError("fatal error: gone.h: No such file or directory\nmore"), ValueError("fatal error: gone.h: No such file or directory\nmore"), "ok"],
                    scans=[([candidate("fill"), clean("other")], [{"function": "g", "refused": "a parameter's type is not a plain name"}]), RuntimeError("cbmc died\nlater")])
    out = tmp_path / "out"
    counts = marks.scan_project(tree, "o/r", REV, ["src/a.c", "src/b.c", "src/c.c"], out, Runner())
    assert counts == {"scanned": 1, "does_not_preprocess": 1, "scan_error": 1}
    log = read_jsonl(out / "scan-log.jsonl")
    assert [entry["file"] for entry in log] == ["src/a.c", "src/b.c", "src/c.c"] and [entry["outcome"] for entry in log] == ["scanned", "does_not_preprocess", "scan_error"]
    assert (log[0]["step"], log[0]["functions"], log[0]["drafted"], log[0]["refused"], log[0]["candidates"]) == ("P0", 3, 2, 1, 1)
    assert log[1]["detail"] == "ValueError: fatal error: gone.h: No such file or directory" and log[1]["step"] is None
    assert log[2]["detail"] == "RuntimeError: cbmc died" and log[2]["step"] == "P0"
    assert set(log[0]) >= {"file", "outcome", "step", "includes", "defines", "seconds", "prepare_log", "detail"} and log[0]["prepare_log"][0]["step"] == "P0"
    assert (out / "src__a.c" / "scan.json").is_file() and (out / "src__a.c" / "fill-gate").is_dir()
    call = engine.scan_calls[0]
    args = call["args"]
    assert call["source"] == tree / "src" / "a.c" and args.out == out / "src__a.c"
    assert args.include == [str(tree / item) for item in log[0]["includes"]] and all(Path(item).is_absolute() for item in args.include)
    settings = fresh.SCAN_SETTINGS
    assert (args.define, args.compiler, args.machine, args.max_length, args.unwind, args.timeout, args.memory_limit_mb, args.solver, args.sample) == (
        [], settings["compiler"], settings["machine"], settings["max_length"], settings["unwind"], settings["timeout"], settings["memory_limit_mb"], settings["solver"], settings["sample"])
    assert (args.cbmc, args.jobs, args.repository, args.revision) == ("cbmc", 1, "o/r", REV)


def test_scan_project_keeps_includes_outside_the_tree_as_they_are_and_makes_the_scan_arguments_absolute(tmp_path, monkeypatch):
    tree = make_tree(tmp_path, ("src/a.c",))
    system = tmp_path / "usr" / "include"
    (system / "dir").mkdir(parents=True)
    (system / "dir" / "sys.h").write_text("", encoding="utf-8")
    (tree / "src" / "a.c").write_text('#include "sys.h"\nint fill(int n) { return n; }\n', encoding="utf-8")
    engine = Engine(monkeypatch, loads=[ValueError("the preprocessor failed")] * 2 + ["ok"], scans=[[candidate()]])

    def stderr_of(source, includes, defines):
        return f"{source}:1:10: fatal error: sys.h: No such file or directory" if not any(str(system / "dir") in item for item in includes) else ""
    real = fresh.prepare_unit
    monkeypatch.setattr(marks.fresh, "prepare_unit", lambda *a, **k: real(*a, roots=(str(system),), stderr_of=stderr_of, **k))
    out = tmp_path / "out"
    marks.scan_project(tree, "o/r", REV, ["src/a.c"], out, Runner())
    log = read_jsonl(out / "scan-log.jsonl")[0]
    assert log["outcome"] == "scanned" and (system / "dir").as_posix() in log["includes"]          # as the scan log has it: an absolute system folder stays absolute
    assert (system / "dir").as_posix() in [Path(item).as_posix() for item in engine.scan_calls[0]["args"].include]


def test_scan_project_run_again_removes_the_files_old_output_folder_first(tmp_path, monkeypatch):
    tree = make_tree(tmp_path, ("src/a.c",))
    Engine(monkeypatch, scans=[[candidate("fill")], [candidate("fill")]])
    out = tmp_path / "out"
    marks.scan_project(tree, "o/r", REV, ["src/a.c"], out, Runner())
    (out / "src__a.c" / "stale.txt").write_text("old", encoding="utf-8")
    assert marks.scan_project(tree, "o/r", REV, ["src/a.c"], out, Runner()) == {"scanned": 1}
    assert not (out / "src__a.c" / "stale.txt").exists() and len(read_jsonl(out / "scan-log.jsonl")) == 1          # the log is the last run's alone


def test_the_second_file_of_a_tree_reuses_the_cached_prepare(tmp_path, monkeypatch):
    tree = make_tree(tmp_path, ("src/a.c", "src/b.c"), extra=("configure", "Makefile"))
    Engine(monkeypatch, loads=[ValueError("first"), "ok", ValueError("first"), "ok"], scans=[[candidate()], [candidate()]])
    runner = Runner(lambda argv, cwd: Done("gcc -DFROM_MAKE -c src/b.c\n") if argv[0] == "make" else Done(""))
    out = tmp_path / "out"
    assert marks.scan_project(tree, "o/r", REV, ["src/a.c", "src/b.c"], out, runner) == {"scanned": 2}
    assert runner.argvs() == [["sh", "./configure"], ["make", "-n", "-B", "-k", "-w"]]          # configure and the dry run once, for two files
    log = read_jsonl(out / "scan-log.jsonl")
    assert [entry["step"] for entry in log] == ["P2", "P2"] and log[1]["defines"] == ["FROM_MAKE"] and log[1]["prepare_log"][1]["prepare"] == "exit 0"


def test_the_scan_project_command_reads_the_file_list(tmp_path, monkeypatch, capsys):
    tree = make_tree(tmp_path, ("src/a.c",))
    Engine(monkeypatch, scans=[[candidate()]])
    files = tmp_path / "files.json"
    files.write_text(json.dumps(["src/a.c"]), encoding="utf-8")
    assert marks.main(["scan-project", "--tree", str(tree), "--repo", "o/r", "--revision", REV, "--files", str(files), "--out", str(tmp_path / "out")], runner=Runner()) == 0
    assert json.loads(capsys.readouterr().out) == {"scanned": 1}


# ----- scan (outside the sandbox) -----

def write_picked(tmp_path, files_by_repo):
    rows = [{"repo": repo, "revision": REV, "file": file, "position": number} for repo, files in files_by_repo.items() for number, file in enumerate(files)]
    write_jsonl(tmp_path / "picked.jsonl", rows)
    return tmp_path / "picked.jsonl"


def test_scan_runs_one_sandbox_for_each_project_with_its_binds_and_logs_a_failed_exit(tmp_path):
    make_tree(tmp_path, repo="o/r")
    make_tree(tmp_path, repo="p/q")
    make_tree(tmp_path, repo="s/t")
    picked = write_picked(tmp_path, {"o/r": ["src/a.c", "src/b.c"], "p/q": ["src/a.c"], "s/t": ["src/a.c"], "u/missing": ["x.c"]})
    t_dir = tmp_path / "t"

    def handler(argv, cwd):
        if "p/q" in argv:
            return Done("", 3, "line1\nsandbox said no")
        return Done("", 0)
    runner = Runner(handler)
    out = tmp_path / "scans"
    result = marks.run_scan(picked, tmp_path / "work", out, jobs=2, seconds=900, t_dir=t_dir, runner=runner)
    assert result == {"done": 2, "failed": 2}
    by_repo = {argv[argv.index("--repo") + 1]: argv for argv in runner.argvs()}
    assert set(by_repo) == {"o/r", "p/q", "s/t"}
    argv = by_repo["o/r"]
    work = tmp_path / "work"
    assert argv[:2] == ["bash", fresh.posix(fresh.SANDBOX_SCRIPT)] and argv[argv.index("--seconds") + 1] == "900"
    separator = argv.index("--")
    assert argv[2:separator] == ["--ro", t_dir.as_posix(), "/dawnr/t", "--rw", (work / "trees" / "o__r").as_posix(), "/w/tree",
                                 "--ro", (out / "_files" / "o__r.json").as_posix(), "/w/files.json", "--rw", (out / "o__r").as_posix(), "/out", "--seconds", "900"]
    assert argv[separator + 1:] == ["python3", "-B", "/dawnr/t/taste_marks.py", "scan-project", "--tree", "/w/tree", "--repo", "o/r", "--revision", REV, "--files", "/w/files.json", "--out", "/out"]
    assert json.loads((out / "_files" / "o__r.json").read_text()) == ["src/a.c", "src/b.c"]
    runs = {row["repo"]: row for row in read_jsonl(out / "scan-runs.jsonl")}
    assert set(runs) == {"p/q", "u/missing"} and runs["p/q"]["exit"] == 3 and "sandbox said no" in runs["p/q"]["output_tail"] and "not there" in runs["u/missing"]["output_tail"]


def test_scan_logs_a_sandbox_that_timed_out(tmp_path):
    make_tree(tmp_path)
    picked = write_picked(tmp_path, {"o/r": ["src/a.c"]})
    out = tmp_path / "scans"
    assert marks.run_scan(picked, tmp_path / "work", out, runner=Runner(lambda argv, cwd: subprocess.TimeoutExpired(argv, 9))) == {"failed": 1}
    assert read_jsonl(out / "scan-runs.jsonl")[0]["exit"] == "timeout"


# ----- rows, seal, sheet, score -----

class World:
    """Two files of one project scanned with the fake engine; the rows made from them; each row's triage report in `run`."""

    def __init__(self, tmp_path, monkeypatch):
        self.tmp = tmp_path
        self.tree = make_tree(tmp_path, ("src/a.c", "src/b.c", "src/c.c"))
        self.work, self.scans = tmp_path / "work", tmp_path / "scans"
        self.engine = Engine(monkeypatch, loads=["ok", "ok", ValueError("no good"), ValueError("no good")],
                             scans=[([candidate("fill"), candidate("other", witness=None, sanitizer=None), clean("quiet")], [{"function": "g", "refused": "reaches the operating system (open)"}]),
                                    ([candidate("fill", failing=[])], [{"function": "h", "refused": "reaches the operating system (read)"}, {"function": "i", "refused": "no loop bound"}])])
        write_jsonl(tmp_path / "picked.jsonl", [{"repo": "o/r", "revision": REV, "file": file, "position": number} for number, file in enumerate(("src/a.c", "src/b.c", "src/c.c"))])
        self.picked, self.rows_file = tmp_path / "picked.jsonl", tmp_path / "rows.jsonl"
        marks.scan_project(self.tree, "o/r", REV, ["src/a.c", "src/b.c", "src/c.c"], self.scans / "o__r", Runner())
        fresh.write_json(self.scans / "_files" / "o__r.json", ["src/a.c", "src/b.c", "src/c.c"])
        self.counts = marks.run_rows(self.picked, self.work, self.scans, self.rows_file)
        self.rows = read_jsonl(self.rows_file)

    def report(self, row, decision, *, rule=None, overruled=None, used=True, parsed=True, model_error=None, extra=None):
        return {"model": {"used": used}, "rows": [{"function": row["function"], "decision": decision, "rule": rule, "overruled": overruled, "model_error": model_error,
                                                    "taste": {"parsed": parsed, "decision": decision} if used else None, "gate": {"outcome": "ok"}, **(extra or {})}]}

    def write_run(self, run, decisions):
        """decisions: {id: (decision, rule, overruled)}"""
        Path(run).mkdir(parents=True, exist_ok=True)
        for row in self.rows:
            decision, rule, overruled = decisions[row["id"]]
            (Path(run) / f"{fresh.slug(row['id'])}.json").write_text(json.dumps(self.report(row, decision, rule=rule, overruled=overruled)), encoding="utf-8")


def test_rows_make_a_folder_for_each_candidate_that_triage_reads_alone(tmp_path, monkeypatch):
    world = World(tmp_path, monkeypatch)
    assert world.counts == {"files_scanned": 2, "files_not_scanned": 1, "functions": 7, "drafted": 4, "refused": 3, "candidates": 3}
    ids = ["o/r#src/a.c@fill", "o/r#src/a.c@other", "o/r#src/b.c@fill"]
    assert [row["id"] for row in world.rows] == ids
    row = world.rows[0]
    assert set(row) == {"id", "repo", "revision", "file", "function", "project", "scan", "includes", "defines"}
    assert (row["repo"], row["revision"], row["file"], row["function"]) == ("o/r", REV, "src/a.c", "fill") and row["defines"] == []
    assert row["project"] == (tmp_path / "work" / "trees" / "o__r").as_posix() and row["scan"] == (tmp_path / "scans" / "rows" / "o__r__src__a.c@fill").as_posix()
    assert row["includes"] == read_jsonl(tmp_path / "scans" / "o__r" / "scan-log.jsonl")[0]["includes"] and ".." not in " ".join(row["includes"])
    folder = Path(row["scan"])
    assert sorted(item.name for item in folder.iterdir()) == ["fill", "fill-gate", "fill-sample", "scan.json"]
    assert (folder / "fill-gate" / "marker.txt").read_text() == "fill-gate"
    report = json.loads((folder / "scan.json").read_text())
    assert report["format"] == "dawnr-native-scan" and report["candidates"][0]["function"] == "fill" and report["drafted"] == 1 and report["functions"] == 1
    assert report == fresh.scan_report(report["rows"][0], "src/a.c", "o/r", REV)
    assert row["id"].replace("/", "__").replace("#", "__") == folder.name          # the folder is named by taste_fresh.slug
    # what dawnr triage reads: the scan loads, and the case is found beside it by the function's name
    import triage
    (found, data), = triage.load_scan(folder)
    assert found == folder and [item["function"] for item in data["candidates"]] == ["fill"] and triage.case_dir(found, data["candidates"][0]) == folder / "fill"
    # triage_command takes its fields as they are
    argv = fresh.triage_command(row, tmp_path / "t", tmp_path / "o")
    assert ["--ro", row["project"], "/p", "--ro", row["scan"], "/s"] == argv[argv.index(row["project"]) - 1:argv.index(row["project"]) + 5]
    assert "--source" in argv and argv[argv.index("--source") + 1] == "/p/src/a.c"


def test_rows_can_be_made_again_and_are_sorted_by_id(tmp_path, monkeypatch, capsys):
    world = World(tmp_path, monkeypatch)
    (Path(world.rows[0]["scan"]) / "stale.txt").write_text("x", encoding="utf-8")
    assert marks.main(["rows", "--picked", str(world.picked), "--work", str(world.work), "--scans", str(world.scans), "--out", str(tmp_path / "rows2.jsonl")]) == 0
    assert json.loads(capsys.readouterr().out)["candidates"] == 3
    assert (tmp_path / "rows2.jsonl").read_bytes() == world.rows_file.read_bytes() and not (Path(world.rows[0]["scan"]) / "stale.txt").exists()
    assert [row["id"] for row in world.rows] == sorted(row["id"] for row in world.rows)


def decisions_of(world, *entries):
    return {row["id"]: entry for row, entry in zip(world.rows, entries)}


def test_run5_is_the_decision_before_the_checklist(tmp_path, monkeypatch):
    world = World(tmp_path, monkeypatch)
    world.rows.append({**world.rows[0], "id": "o/r#x.c@r7", "function": "fill"})          # more rows than the fake scan made: one report of each kind
    kinds = {"o/r#src/a.c@fill": ("show", "R4", None),          # R4 showed it and the checklist agreed: shown in both
             "o/r#src/a.c@other": ("hold", None, "R4"),         # R4 showed it and the checklist held it: run 4 holds, run 5 shows
             "o/r#src/b.c@fill": ("hold", "R3", None),          # another rule held it: held in both
             "o/r#x.c@r7": ("show", "R7", None)}                # another rule showed it: shown in both
    run = tmp_path / "run4"
    run.mkdir()
    for row in world.rows:
        decision, rule, overruled = kinds[row["id"]]
        (run / f"{fresh.slug(row['id'])}.json").write_text(json.dumps(world.report(row, decision, rule=rule, overruled=overruled)), encoding="utf-8")
    sealed = marks.seal_rows(world.rows, run)
    got = {item["id"]: (item["run4"], item["run5"], item["rule"], item["overruled"], item["model_error"]) for item in sealed["rows"]}
    assert got == {"o/r#src/a.c@fill": ("show", "show", "R4", None, None), "o/r#src/a.c@other": ("hold", "show", None, "R4", None),
                   "o/r#src/b.c@fill": ("hold", "hold", "R3", None, None), "o/r#x.c@r7": ("show", "show", "R7", None, None)}
    for decision in ("unknown", "hold"):          # a row no rule decided keeps its run-4 decision whatever it is
        (run / f"{fresh.slug(world.rows[2]['id'])}.json").write_text(json.dumps(world.report(world.rows[2], decision, rule="R8")), encoding="utf-8")
        assert [item for item in marks.seal_rows(world.rows, run)["rows"] if item["id"] == world.rows[2]["id"]][0]["run5"] == decision


def test_seal_refuses_a_missing_failed_or_unchecked_row_and_writes_a_reproducible_file(tmp_path, monkeypatch, capsys):
    world = World(tmp_path, monkeypatch)
    run = tmp_path / "run4"
    world.write_run(run, decisions_of(world, ("show", "R4", None), ("hold", None, "R4"), ("hold", "R3", None)))
    out = tmp_path / "sealed.json"
    digest = marks.run_seal(world.rows_file, run, out)
    assert digest == hashlib.sha256(out.read_bytes()).hexdigest() and b"\r" not in out.read_bytes() and out.read_bytes().endswith(b"}\n")
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data == {"format": "taste-marks-sealed-1", "rows": data["rows"]} and [item["id"] for item in data["rows"]] == sorted(item["id"] for item in data["rows"])
    assert set(data["rows"][0]) == {"id", "run4", "run5", "rule", "overruled", "model_error"} and not re.search(r"20\d\d-\d\d-\d\d|T\d\d:\d\d", out.read_text())          # no time stamps
    assert marks.run_seal(world.rows_file, run, tmp_path / "again.json") == digest
    assert marks.main(["seal", "--rows", str(world.rows_file), "--run", str(run), "--out", str(tmp_path / "x.json")]) == 0
    assert capsys.readouterr().out.strip() == digest
    (run / f"{fresh.slug(world.rows[0]['id'])}.json").unlink()
    (run / f"{fresh.slug(world.rows[1]['id'])}.error.txt").write_text("exit 2", encoding="utf-8")
    (run / f"{fresh.slug(world.rows[2]['id'])}.json").write_text(json.dumps(world.report(world.rows[2], "show", rule="R4", parsed=False)), encoding="utf-8")          # the model gave no JSON
    with pytest.raises(fresh.ScoreRefused) as caught:
        marks.run_seal(world.rows_file, run, tmp_path / "bad.json")
    assert {why for _, _, why in caught.value.problems} == {"report missing", "error.txt", "model reply held no JSON"} and not (tmp_path / "bad.json").exists()
    assert marks.main(["seal", "--rows", str(world.rows_file), "--run", str(run), "--out", str(tmp_path / "bad.json")]) == 1
    assert "report missing" in capsys.readouterr().err
    # a failed row and a model_error are refused too
    world.write_run(run, decisions_of(world, ("show", "R4", None), ("hold", None, "R4"), ("hold", "R3", None)))
    (run / f"{fresh.slug(world.rows[1]['id'])}.error.txt").unlink()
    (run / f"{fresh.slug(world.rows[0]['id'])}.json").write_text(json.dumps(world.report(world.rows[0], "unknown", rule=None, extra={"reason": "triage failed on this row: x"})), encoding="utf-8")
    (run / f"{fresh.slug(world.rows[1]['id'])}.json").write_text(json.dumps(world.report(world.rows[1], "show", rule="R4", model_error="OSError: down")), encoding="utf-8")
    with pytest.raises(fresh.ScoreRefused) as caught:
        marks.run_seal(world.rows_file, run, tmp_path / "bad.json")
    assert {why for _, _, why in caught.value.problems} == {"triage failed on the row", "model_error"}


TRIAGE_WORDS = ["decision", "rule", "reason", "callers always pass", "public 3", "domain.json", "senders", "student model said", "R4", "R3", "hold", "unknown", "taste", "overruled"]


def test_the_sheet_holds_nothing_from_triage(tmp_path, monkeypatch):
    world = World(tmp_path, monkeypatch)
    run = tmp_path / "run4"
    world.write_run(run, decisions_of(world, ("show", "R4", None), ("hold", None, "R4"), ("hold", "R3", None)))
    for row in world.rows:          # triage reports full of words that must not reach the sheet
        path = run / f"{fresh.slug(row['id'])}.json"
        report = json.loads(path.read_text())
        report["rows"][0].update(reason="the callers always pass 3 so held", count={"parameters": {"n": {"counts": {"public 3": 1}}}}, senders=["domain.json"], sources=["domain.json"],
                                 taste={"parsed": True, "decision": "hold", "answer": "the student model said hold"})
        path.write_text(json.dumps(report), encoding="utf-8")
    out = tmp_path / "sheet"
    assert marks.run_sheet(world.rows_file, "seed one", out) == {"cards": 3}
    text = (out / "sheet.md").read_text(encoding="utf-8") + (out / "marks.csv").read_text(encoding="utf-8")
    for word in TRIAGE_WORDS:
        assert word.lower() not in text.lower(), word
    for row in world.rows:          # and no row id, so the key is the only link between a card and a row
        assert row["id"] not in text
    assert set(re.findall(r"^- ([A-Za-z ]+):", text, re.M)) == {"Project", "File", "Function", "Link", "What failed", "Input", "Sanitizer"}


def test_the_sheet_template_order_and_key(tmp_path, monkeypatch):
    world = World(tmp_path, monkeypatch)
    out = tmp_path / "sheet"
    marks.run_sheet(world.rows_file, "seed one", out)
    text = (out / "sheet.md").read_text(encoding="utf-8")
    assert text.startswith("# Findings to mark\n\nFor each finding: would you act on it (send a fix or report it to the project)? Write yes, no or skip in marks.csv. Skip means you cannot tell.\n\n## 1\n")
    expected = sorted((row["id"] for row in world.rows), key=lambda identity: hashlib.sha256(f"seed one:{identity}".encode()).hexdigest())
    assert json.loads((out / "key.json").read_text()) == {str(number): identity for number, identity in enumerate(expected, 1)}
    assert (out / "marks.csv").read_text(encoding="utf-8") == "number,mark\n1,\n2,\n3,\n" and b"\r" not in (out / "sheet.md").read_bytes()
    cards = {int(match.group(1)): match.group(0) for match in re.finditer(r"## (\d+)\n.*?(?=\n## |\Z)", text, re.S)}
    first = cards[expected.index("o/r#src/a.c@fill") + 1]
    assert first == ("## %d\n\n- Project: o/r\n- File: src/a.c\n- Function: fill\n- Link: https://github.com/o/r/blob/%s/src/a.c#L1\n"
                     "- What failed: a[i] may be out of bounds; second text\n- Input: buf=0000, n=05\n- Sanitizer: ERROR: AddressSanitizer: heap-buffer-overflow\n") % (expected.index("o/r#src/a.c@fill") + 1, REV)
    other = cards[expected.index("o/r#src/a.c@other") + 1]
    assert "#L3" in other and "- Input: 12: n=5" in other and "- Sanitizer: ERROR: AddressSanitizer: x" in other          # no witness: the sampler's first draw; the line of the definition
    last = cards[expected.index("o/r#src/b.c@fill") + 1]
    assert "- What failed: none recorded" in last
    marks.run_sheet(world.rows_file, "seed one", tmp_path / "again")
    assert (tmp_path / "again" / "sheet.md").read_bytes() == (out / "sheet.md").read_bytes()
    marks.run_sheet(world.rows_file, "seed two", tmp_path / "other")
    assert (tmp_path / "other" / "key.json").read_bytes() != (out / "key.json").read_bytes()


def test_the_definition_line_skips_declarations_and_indented_calls(tmp_path):
    (tmp_path / "x.c").write_text("static int fill(int n);\nint main(void)\n{\n    fill(3);\n}\n\nstatic int\nfill (int n)\n{\n return n;\n}\n", encoding="utf-8")
    assert marks.definition_line(tmp_path, "x.c", "fill") == 8
    assert marks.definition_line(tmp_path, "x.c", "absent") is None and marks.definition_line(tmp_path, "nofile.c", "fill") is None
    (tmp_path / "y.c").write_text("int fill_more(int n) { return 0; }\n", encoding="utf-8")
    assert marks.definition_line(tmp_path, "y.c", "fill") is None          # a longer name is not the function


def sealed_and_key(tmp_path, entries):
    """entries: [(run4, run5)] for cards 1..n; returns the sealed file, its sha, and the key."""
    sealed = tmp_path / "sealed.json"
    rows = [{"id": f"o/r#f.c@fn{number}", "run4": run4, "run5": run5, "rule": None, "overruled": None, "model_error": None} for number, (run4, run5) in enumerate(entries, 1)]
    fresh.write_json(sealed, {"format": marks.SEALED_FORMAT, "rows": rows})
    key = tmp_path / "key.json"
    fresh.write_json(key, {str(number): row["id"] for number, row in enumerate(rows, 1)})
    return sealed, marks.sha256_of(sealed), key


def write_marks(tmp_path, lines):
    path = tmp_path / "marks.csv"
    path.write_text("number,mark\n" + "".join(f"{line}\n" for line in lines), encoding="utf-8")
    return path


def test_score_counts_the_marks_and_scores_each_run_with_the_baselines(tmp_path, capsys):
    entries = [("show", "show"), ("show", "show"), ("hold", "show"), ("hold", "hold"), ("show", "show"), ("hold", "hold"), ("hold", "hold"), ("show", "show")]
    sealed, sha, key = sealed_and_key(tmp_path, entries)
    path = write_marks(tmp_path, ["1,yes", "2,no", "3, YES ", "4,no", "5,skip", "6,", "7,no", "8,yes"])
    summary = marks.run_score(sealed, sha, key, path)
    assert summary["counts"] == {"cards": 8, "useful": 3, "not_useful": 3, "skipped": 1, "empty": 1, "marked": 6}
    run4, run5 = summary["runs"]["run4"], summary["runs"]["run5"]
    assert (run4["n"], run4["shown"], run4["useful_shown"], run4["not_useful_shown"], run4["not_useful_held"]) == (6, 3, 2, 1, 2)
    assert (run5["shown"], run5["held"], run5["useful_shown"], run5["not_useful_held"]) == (4, 2, 3, 2)          # card 3 is shown by run 5
    assert run4["unused_among_shown"] == pytest.approx(1 / 3) and run5["sensitivity"] == 1.0 and run4["verdict"] == "too_few" and "checks" in run4
    assert summary["baselines"]["show_all"]["unused_among_shown"] == 0.5 and summary["baselines"]["hide_all"]["specificity"] == 1.0
    assert summary["sealed_sha256"] == sha
    code = marks.main(["score", "--sealed", str(sealed), "--sha", sha.upper(), "--key", str(key), "--marks", str(path), "--out", str(tmp_path / "score.json")])
    assert code == 0 and json.loads((tmp_path / "score.json").read_text())["counts"]["marked"] == 6
    out = capsys.readouterr().out
    assert "run4" in out and "run5" in out and "show_all" in out and "hide_all" in out and '"skipped": 1' in out


def test_score_refuses_a_sealed_file_that_is_not_the_published_one(tmp_path, capsys):
    sealed, sha, key = sealed_and_key(tmp_path, [("show", "show"), ("hold", "hold")])
    path = write_marks(tmp_path, ["1,yes", "2,no"])
    sealed.write_text(sealed.read_text().replace('"hold"', '"show"'), encoding="utf-8")          # changed after the digest was published
    with pytest.raises(fresh.FreshError, match="not the sealed file"):
        marks.run_score(sealed, sha, key, path)
    assert marks.main(["score", "--sealed", str(sealed), "--sha", sha, "--key", str(key), "--marks", str(path), "--out", str(tmp_path / "s.json")]) == 2
    assert "SHA-256" in capsys.readouterr().err and not (tmp_path / "s.json").exists()


@pytest.mark.parametrize("lines,words", [(["1,maybe", "2,no"], "'1,maybe' is not yes, no or skip"), (["1,yes", "1,no", "2,no"], "card 1 is marked twice"), (["1,yes", "2,no", "3,yes"], "not in the key"),
                                          (["1,yes"], "no line for card 2"), (["1,yes,extra", "2,no"], "more than two columns"), (["1,y", "2,no"], "is not yes, no or skip")])
def test_marks_that_cannot_be_read_are_refused_with_the_line(tmp_path, lines, words):
    sealed, sha, key = sealed_and_key(tmp_path, [("show", "show"), ("hold", "hold")])
    with pytest.raises(fresh.FreshError, match=re.escape(words)):
        marks.run_score(sealed, sha, key, write_marks(tmp_path, lines))


def test_a_marks_file_with_the_wrong_header_or_a_key_that_differs_from_the_sealed_rows_is_refused(tmp_path):
    sealed, sha, key = sealed_and_key(tmp_path, [("show", "show"), ("hold", "hold")])
    bad = tmp_path / "bad.csv"
    bad.write_text("n,m\n1,yes\n2,no\n", encoding="utf-8")
    with pytest.raises(fresh.FreshError, match="header"):
        marks.run_score(sealed, sha, key, bad)
    fresh.write_json(key, {"1": "o/r#f.c@fn1"})
    with pytest.raises(fresh.FreshError, match="do not hold the same rows"):
        marks.run_score(sealed, sha, key, write_marks(tmp_path, ["1,yes"]))


def test_marks_with_only_skips_score_nothing_and_do_not_crash(tmp_path):
    sealed, sha, key = sealed_and_key(tmp_path, [("show", "show"), ("hold", "hold")])
    summary = marks.run_score(sealed, sha, key, write_marks(tmp_path, ["1,skip", "2,"]))
    assert summary["counts"]["marked"] == 0 and summary["runs"]["run4"]["verdict"] == "too_few" and "run4" in marks.score_table(summary)


# ----- counts -----

def test_counts_gives_the_funnel_from_the_files_the_commands_wrote(tmp_path, monkeypatch):
    world = World(tmp_path, monkeypatch)
    fresh.append_jsonl(world.work / "fetch.jsonl", {"repo": "o/r", "revision": REV, "status": "fetched", "detail": REV})
    fresh.append_jsonl(world.work / "fetch.jsonl", {"repo": "p/q", "revision": REV, "status": "failed", "detail": "x"})
    fresh.append_jsonl(world.scans / "scan-runs.jsonl", {"repo": "p/q", "exit": 3})
    expected = {"projects_fetched": 1, "projects_fetch_failed": 1, "files_picked": 3, "files_preprocessed": 2, "files_does_not_preprocess": 1, "files_scan_error": 0, "files_scanned": 2,
                "functions": 7, "drafted": 4, "refused": 3, "refused_by_reason": {"reaches the operating system": 2, "no loop bound": 1}, "candidates": 3, "scan_json_missing": 0,
                "sandbox_runs_failed": 1}
    assert marks.run_counts(world.work, world.scans) == expected
    assert world.counts["refused"] == 3 and world.counts["candidates"] == 3 and world.counts["functions"] == 7          # rows and counts agree


# ----- fix round 1 -----

def test_score_reports_the_sealed_decisions_over_every_sealed_row_marked_or_not(tmp_path, capsys):
    entries = [("show", "show"), ("hold", "show"), ("hold", "hold"), ("unknown", "unknown"), ("show", "show"), ("hold", "show")]
    sealed, sha, key = sealed_and_key(tmp_path, entries)
    path = write_marks(tmp_path, ["1,yes", "2,skip", "3,no", "4,", "5,skip", "6,"])          # three of the six rows are skipped, two are empty
    summary = marks.run_score(sealed, sha, key, path)
    assert summary["counts"]["marked"] == 2
    assert summary["sealed_decisions"] == {"n": 6, "run4_show": 2, "run4_unknown": 1, "run4_hold": 3, "run5_show": 4, "run5_unknown": 1, "run5_hold": 1, "checklist_held_after_r4": 2}
    assert marks.main(["score", "--sealed", str(sealed), "--sha", sha, "--key", str(key), "--marks", str(path), "--out", str(tmp_path / "s.json")]) == 0
    out = capsys.readouterr().out
    assert '"checklist_held_after_r4": 2' in out and '"n": 6' in out
    assert json.loads((tmp_path / "s.json").read_text())["sealed_decisions"]["run5_show"] == 4


def test_the_sheet_will_not_write_over_marks_or_a_different_key(tmp_path, monkeypatch):
    world = World(tmp_path, monkeypatch)
    out = tmp_path / "sheet"
    marks.run_sheet(world.rows_file, "seed one", out)
    assert marks.run_sheet(world.rows_file, "seed one", out) == {"cards": 3}          # the same sheet again: nothing is lost
    (out / "marks.csv").write_text("number,mark\n1,yes\n2,\n3,\n", encoding="utf-8")
    before = (out / "sheet.md").read_bytes()
    with pytest.raises(fresh.FreshError, match="marks.csv already holds marks"):
        marks.run_sheet(world.rows_file, "seed one", out)
    assert (out / "marks.csv").read_text(encoding="utf-8") == "number,mark\n1,yes\n2,\n3,\n" and (out / "sheet.md").read_bytes() == before
    assert marks.main(["sheet", "--rows", str(world.rows_file), "--seed", "seed one", "--out", str(out)]) == 2
    (out / "marks.csv").write_text("number,mark\n1,\n2,\n3,\n", encoding="utf-8")
    with pytest.raises(fresh.FreshError, match="key.json is not the key"):
        marks.run_sheet(world.rows_file, "another seed", out)          # a different seed is a different order: the key would change


def test_the_sheet_and_the_key_are_byte_identical_whatever_the_triage_reports_say(tmp_path, monkeypatch):
    import inspect
    world = World(tmp_path, monkeypatch)
    assert list(inspect.signature(marks.run_sheet).parameters) == ["rows_file", "seed", "out"]          # no run folder to read
    outputs = []
    for number, decisions in enumerate((decisions_of(world, ("show", "R4", None), ("hold", None, "R4"), ("hold", "R3", None)),
                                        decisions_of(world, ("hold", "R8", None), ("show", "R7", None), ("unknown", None, None)))):
        run = tmp_path / f"run{number}"
        world.write_run(run, decisions)
        marks.run_sheet(world.rows_file, "seed one", tmp_path / f"sheet{number}")
        outputs.append([(tmp_path / f"sheet{number}" / name).read_bytes() for name in ("sheet.md", "marks.csv", "key.json")])
    assert outputs[0] == outputs[1]


def test_main_runs_scan_sheet_and_counts_with_fakes(tmp_path, monkeypatch, capsys):
    world = World(tmp_path, monkeypatch)
    make_tree(tmp_path, repo="p/q")
    picked = write_picked(tmp_path / "other", {"p/q": ["src/a.c"]})
    runner = Runner(lambda argv, cwd: Done("", 0))
    assert marks.main(["scan", "--picked", str(picked), "--work", str(world.work), "--out", str(tmp_path / "scans2"), "--jobs", "2", "--seconds", "60", "--dawnr", str(tmp_path / "t"),
                       "--resume"], runner=runner) == 0
    assert json.loads(capsys.readouterr().out) == {"done": 1} and runner.argvs()[0][-1] == "--resume"
    assert marks.main(["sheet", "--rows", str(world.rows_file), "--seed", "s", "--out", str(tmp_path / "sheet")]) == 0
    assert json.loads(capsys.readouterr().out) == {"cards": 3}
    assert marks.main(["counts", "--work", str(world.work), "--scans", str(world.scans)]) == 0
    assert json.loads(capsys.readouterr().out)["candidates"] == 3


def test_a_marks_file_saved_by_a_spreadsheet_is_read_and_one_with_semicolons_is_refused(tmp_path):
    sealed, sha, key = sealed_and_key(tmp_path, [("show", "show"), ("hold", "hold")])
    path = tmp_path / "marks.csv"
    path.write_bytes(b"\xef\xbb\xbfnumber,mark\r\n1,Yes\r\n2,\r\n")          # a BOM and CRLF line ends
    assert marks.run_score(sealed, sha, key, path)["counts"] == {"cards": 2, "useful": 1, "not_useful": 0, "skipped": 0, "empty": 1, "marked": 1}
    path.write_text("number;mark\n1;yes\n2;no\n", encoding="utf-8")
    with pytest.raises(fresh.FreshError, match="line 1: the header must be exactly number,mark"):
        marks.run_score(sealed, sha, key, path)
    path.write_text("number,mark\n1;yes\n2,no\n", encoding="utf-8")
    with pytest.raises(fresh.FreshError, match=re.escape("line 2: '1;yes' names a card that is not in the key")):
        marks.run_score(sealed, sha, key, path)


def test_counts_has_the_files_of_a_project_with_no_tree_and_agrees_with_rows_when_a_scan_json_is_gone(tmp_path, monkeypatch):
    world = World(tmp_path, monkeypatch)
    write_jsonl(tmp_path / "picked2.jsonl", [{"repo": "o/r", "revision": REV, "file": "src/a.c", "position": 0}, {"repo": "n/t", "revision": REV, "file": "x.c", "position": 0},
                                              {"repo": "n/t", "revision": REV, "file": "y.c", "position": 1}])
    assert marks.run_scan(tmp_path / "picked2.jsonl", world.work, world.scans, runner=Runner(lambda argv, cwd: Done("", 0))) == {"done": 1, "failed": 1}
    assert marks.run_counts(world.work, world.scans)["files_picked"] == 3          # the project with no tree counts its files too (one for o/r, two for n/t)
    (world.scans / "o__r" / "src__b.c" / "scan.json").unlink()
    after = marks.run_rows(world.picked, world.work, world.scans, tmp_path / "rows3.jsonl")
    counted = marks.run_counts(world.work, world.scans)
    assert counted["files_scanned"] == after["files_scanned"] == 1 and counted["scan_json_missing"] == 1 and counted["files_preprocessed"] == 2


def test_a_run_that_cannot_start_is_a_scan_runs_line_and_the_other_projects_go_on(tmp_path):
    make_tree(tmp_path, repo="o/r")
    make_tree(tmp_path, repo="p/q")
    picked = write_picked(tmp_path, {"o/r": ["src/a.c"], "p/q": ["src/a.c"]})

    def handler(argv, cwd):
        return FileNotFoundError("bash") if "o/r" in argv else Done("", 0)
    out = tmp_path / "scans"
    assert marks.run_scan(picked, tmp_path / "work", out, jobs=1, runner=Runner(handler)) == {"failed": 1, "done": 1}
    line = read_jsonl(out / "scan-runs.jsonl")[0]
    assert line["repo"] == "o/r" and line["exit"] == "error" and "FileNotFoundError" in line["output_tail"]


def test_two_ids_that_make_one_folder_are_refused_naming_both(tmp_path, monkeypatch):
    tree = make_tree(tmp_path, ("a/b.c", "a__b.c"))
    Engine(monkeypatch, scans=[[candidate("fill")], [candidate("fill")]])
    marks.scan_project(tree, "o/r", REV, ["a/b.c", "a__b.c"], tmp_path / "scans" / "o__r")
    write_jsonl(tmp_path / "picked.jsonl", [{"repo": "o/r", "revision": REV, "file": "a/b.c", "position": 0}, {"repo": "o/r", "revision": REV, "file": "a__b.c", "position": 1}])
    with pytest.raises(fresh.FreshError) as caught:
        marks.run_rows(tmp_path / "picked.jsonl", tmp_path / "work", tmp_path / "scans", tmp_path / "rows.jsonl")
    assert "o/r#a/b.c@fill" in str(caught.value) and "o/r#a__b.c@fill" in str(caught.value)


def test_rows_copy_a_link_as_a_link_and_never_follow_it(tmp_path, monkeypatch):
    tree = make_tree(tmp_path, ("src/a.c",))
    Engine(monkeypatch, scans=[[candidate("fill")]])
    scans = tmp_path / "scans"
    marks.scan_project(tree, "o/r", REV, ["src/a.c"], scans / "o__r")
    secret = tmp_path / "secret.txt"
    secret.write_text("host file", encoding="utf-8")
    try:
        (scans / "o__r" / "src__a.c" / "fill" / "link.txt").symlink_to(secret)
    except OSError:
        pytest.skip("this account cannot make symbolic links")
    write_jsonl(tmp_path / "picked.jsonl", [{"repo": "o/r", "revision": REV, "file": "src/a.c", "position": 0}])
    marks.run_rows(tmp_path / "picked.jsonl", tmp_path / "work", scans, tmp_path / "rows.jsonl")
    copied = scans / "rows" / "o__r__src__a.c@fill" / "fill" / "link.txt"
    assert copied.is_symlink()


@pytest.mark.parametrize("source,expected", [
    ("#define fill(x) ((x) + 1)\nint fill(int n)\n{\n return n;\n}\n", 2),                      # a macro of the same name
    ("// fill (the old way)\nint fill(int n) { return n; }\n", 2),                              # a comment line
    ("/* fill (a, b) does it\n * fill (c) too */\nint fill(int n) { return n; }\n", 3),         # a block comment
    ("int fill(int a,\n         int b);\nint fill(int a, int b)\n{\n return a;\n}\n", 3),     # a prototype over two lines
    ("int fill(int a,\n         int b)\n{\n return a;\n}\n", 1),                               # a definition over two lines
    ("int x = fill(3);\nint fill(int n) { return n; }\n", 2),                                  # a call at the top level
])
def test_the_definition_line_skips_macros_comments_prototypes_and_calls(tmp_path, source, expected):
    (tmp_path / "x.c").write_text(source, encoding="utf-8")
    assert marks.definition_line(tmp_path, "x.c", "fill") == expected


def test_resume_leaves_a_scanned_file_alone_keeps_its_log_line_and_scans_the_rest(tmp_path, monkeypatch):
    tree = make_tree(tmp_path, ("src/a.c", "src/b.c", "src/c.c"))
    engine = Engine(monkeypatch, loads=["ok", "ok", RuntimeError("never used"), RuntimeError("never used")], scans=[[candidate()], RuntimeError("cbmc died")])
    out = tmp_path / "out"
    marks.scan_project(tree, "o/r", REV, ["src/a.c", "src/b.c"], out)          # a is scanned, b is a scan_error
    assert [entry["outcome"] for entry in read_jsonl(out / "scan-log.jsonl")] == ["scanned", "scan_error"]
    engine.loads, engine.scans = ["ok", "ok"], [[candidate()], [candidate()]]
    assert marks.scan_project(tree, "o/r", REV, ["src/a.c", "src/b.c", "src/c.c"], out, resume=True) == {"skipped": 1, "scanned": 2}
    log = read_jsonl(out / "scan-log.jsonl")
    assert [(entry["file"], entry["outcome"]) for entry in log] == [("src/a.c", "scanned"), ("src/b.c", "scan_error"), ("src/b.c", "scanned"), ("src/c.c", "scanned")]
    assert marks.latest_log(out)["src/b.c"]["outcome"] == "scanned" and len(engine.scan_calls) == 4          # a was not scanned a second time
    (out / "src__a.c" / "scan.json").unlink()          # a scanned file whose scan.json is gone is scanned again
    engine.loads, engine.scans = ["ok"], [[candidate()]]
    assert marks.scan_project(tree, "o/r", REV, ["src/a.c"], out, resume=True) == {"scanned": 1}
    # without resume everything is scanned again and the log starts empty
    engine.loads, engine.scans = ["ok", "ok", "ok"], [[candidate()]] * 3
    assert marks.scan_project(tree, "o/r", REV, ["src/a.c", "src/b.c", "src/c.c"], out) == {"scanned": 3} and len(read_jsonl(out / "scan-log.jsonl")) == 3


def test_the_scan_command_passes_resume_into_the_sandbox_only_when_asked(tmp_path):
    make_tree(tmp_path)
    picked = write_picked(tmp_path, {"o/r": ["src/a.c"]})
    for resume in (False, True):
        runner = Runner(lambda argv, cwd: Done("", 0))
        marks.run_scan(picked, tmp_path / "work", tmp_path / f"scans{resume}", runner=runner, resume=resume)
        assert ("--resume" in runner.argvs()[0]) is resume and runner.argvs()[0].index("scan-project") < len(runner.argvs()[0])


# ----- fix round 3 -----

def test_resume_ignores_a_cut_off_last_log_line_and_a_cut_line_anywhere_else_is_refused(tmp_path, monkeypatch, capsys):
    tree = make_tree(tmp_path, ("src/a.c", "src/b.c"))
    engine = Engine(monkeypatch, scans=[[candidate()]])
    out = tmp_path / "out"
    marks.scan_project(tree, "o/r", REV, ["src/a.c"], out)
    log = out / "scan-log.jsonl"
    log.write_text(log.read_text(encoding="utf-8") + '{"file": "src/b.c", "outcome": "scan', encoding="utf-8")          # a sandbox stopped in the middle of an append
    with pytest.raises(fresh.FreshError, match="line 2 is not JSON"):
        marks.latest_log(out)          # without resume a bad line is still refused
    engine.scans = [[candidate()]]
    assert marks.scan_project(tree, "o/r", REV, ["src/a.c", "src/b.c"], out, resume=True) == {"ignored_cut_log_line": 1, "skipped": 1, "scanned": 1}
    assert "cut off and is ignored" in capsys.readouterr().err
    lines = read_jsonl(out / "scan-log.jsonl")          # the half line is gone, so the new line was not written onto its end
    assert [(entry["file"], entry["outcome"]) for entry in lines] == [("src/a.c", "scanned"), ("src/b.c", "scanned")]
    log.write_text('{"file": "src/a.c", "outcome": "sc\n' + json.dumps({"file": "src/b.c", "outcome": "scanned"}) + "\n", encoding="utf-8")
    with pytest.raises(fresh.FreshError, match="line 1 is not JSON"):
        marks.scan_project(tree, "o/r", REV, ["src/a.c"], out, resume=True)          # a bad line that is not the last one is refused, resume or not


@pytest.mark.parametrize("header", ["number;mark", "number\tmark", "Number,Mark", "number, mark", ""])
def test_sheet_and_score_refuse_a_marks_file_whose_first_line_is_not_exactly_number_comma_mark(tmp_path, monkeypatch, header):
    world = World(tmp_path, monkeypatch)
    out = tmp_path / "sheet"
    marks.run_sheet(world.rows_file, "seed one", out)
    sep = ";" if ";" in header else "\t" if "\t" in header else ","
    (out / "marks.csv").write_text(f"{header}\n1{sep}yes\n2{sep}\n3{sep}\n", encoding="utf-8")
    before = (out / "marks.csv").read_bytes()
    with pytest.raises(fresh.FreshError, match="marks.csv line 1: the header must be exactly number,mark"):
        marks.run_sheet(world.rows_file, "seed one", out)          # refused before anything is written over it
    assert (out / "marks.csv").read_bytes() == before
    sealed, sha, key = sealed_and_key(tmp_path, [("show", "show"), ("hold", "hold"), ("hold", "hold")])
    with pytest.raises(fresh.FreshError, match="line 1: the header must be exactly number,mark"):
        marks.run_score(sealed, sha, key, out / "marks.csv")
