"""t/run_record.py: the record a measured run writes about itself. What a run must say, so that a number can be traced
back to the code and the inputs that made it, is the list of Sandve et al. (PLoS Comput Biol 9(4): e1003285, rules 1, 3
and 4): the name and version of the program, the exact parameters and inputs, the exact versions of what it used. These
tests check the record's keys, its digests, its exit and that it holds no path of this machine."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import run_record                                               # noqa: E402

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="no git here")
KEYS = {"command", "code commit", "code tree clean", "python", "uid", "started", "finished", "exit", "sha256"}


def written(out: Path) -> dict:
    return json.loads((out / "run.json").read_text(encoding="utf-8"))


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-C", str(repo), *args],
                          capture_output=True, text=True, check=True)
    return done.stdout.strip()


def clone(path: Path) -> Path:
    path.mkdir()
    git(path, "init", "-q")
    (path / "a.txt").write_text("a\n", encoding="utf-8")
    git(path, "add", "a.txt")
    git(path, "commit", "-q", "-m", "first")
    return path


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from strings(k)
            yield from strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from strings(v)


def test_the_record_holds_the_keys_and_what_the_caller_adds(tmp_path):
    with run_record.Record(tmp_path / "out", ["tool.py", "folder"], tmp_path, {"edition": "2021", "jobs": 4}):
        pass
    r = written(tmp_path / "out")
    assert KEYS | {"edition", "jobs"} <= set(r)
    assert r["command"] == ["tool.py", "folder"] and r["edition"] == "2021" and r["jobs"] == 4
    assert r["exit"] == 0 and r["sha256"] == {}
    assert r["python"] == sys.version.split()[0]
    assert r["uid"] == (os.getuid() if hasattr(os, "getuid") else None)


def test_the_times_are_utc_iso_and_in_order(tmp_path):
    with run_record.Record(tmp_path / "out", ["x"], tmp_path, {}):
        pass
    r = written(tmp_path / "out")
    stamp = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
    assert stamp.match(r["started"]) and stamp.match(r["finished"]) and r["started"] <= r["finished"]


def test_the_sha256_of_every_other_file_written_inside_the_block_by_its_relative_path(tmp_path):
    out = tmp_path / "out"
    with run_record.Record(out, ["x"], tmp_path, {}):
        (out / "census.json").write_bytes(b"{}\n")
        (out / "lifted" / "sub__a.rs").mkdir(parents=True)
        (out / "lifted" / "sub__a.rs" / "f.dfy").write_bytes(b"method f()\n")
    r = written(out)
    assert r["sha256"] == {"census.json": hashlib.sha256(b"{}\n").hexdigest(),
                           "lifted/sub__a.rs/f.dfy": hashlib.sha256(b"method f()\n").hexdigest()}


def test_run_json_is_not_in_its_own_digests_when_it_is_written_again(tmp_path):
    out = tmp_path / "out"
    for _ in range(2):
        with run_record.Record(out, ["x"], tmp_path, {}):
            (out / "a.txt").write_bytes(b"a")
    assert list(written(out)["sha256"]) == ["a.txt"]


def test_a_block_that_raises_exits_1_and_the_exception_goes_on(tmp_path):
    out = tmp_path / "out"
    with pytest.raises(ValueError, match="boom"):
        with run_record.Record(out, ["x"], tmp_path, {}):
            (out / "partial.json").write_bytes(b"[")
            raise ValueError("boom")
    r = written(out)
    assert r["exit"] == 1 and "partial.json" in r["sha256"]


def test_the_record_holds_no_absolute_path_this_module_could_have_added(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    out = tmp_path / "out"
    monkeypatch.chdir(tmp_path)
    with run_record.Record(out, ["tool.py", "folder", "--out", "out"], repo, {"jobs": 1}):
        (out / "a.txt").write_bytes(b"a")
    raw = (out / "run.json").read_text(encoding="utf-8")
    for place in (out, repo, Path.home(), Path.cwd(), tmp_path):
        for text in {str(place), place.as_posix()}:
            assert text not in raw and text.replace("\\", "\\\\") not in raw, text
    for s in strings(json.loads(raw)):
        assert not Path(s).is_absolute() and not s.startswith("/") and not re.match(r"^[A-Za-z]:[\\/]", s), s


def test_a_folder_that_is_no_clone_gives_no_commit_and_no_clean_flag(tmp_path):
    folder = tmp_path / "plain"
    folder.mkdir()
    with run_record.Record(tmp_path / "out", ["x"], folder, {}):
        pass
    r = written(tmp_path / "out")
    assert r["code commit"] is None and r["code tree clean"] is None
    assert run_record.commit_of(folder) is None


def test_git_missing_gives_none_not_an_error(tmp_path, monkeypatch):
    def no_git(*args, **kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr(run_record.subprocess, "run", no_git)
    with run_record.Record(tmp_path / "out", ["x"], tmp_path, {}):
        pass
    r = written(tmp_path / "out")
    assert r["code commit"] is None and r["code tree clean"] is None


@needs_git
def test_the_commit_and_whether_the_tree_was_clean_when_the_run_began(tmp_path):
    repo = clone(tmp_path / "repo")
    head = git(repo, "rev-parse", "HEAD")
    with run_record.Record(tmp_path / "clean", ["x"], repo, {}):
        (repo / "new.txt").write_text("made by the run\n", encoding="utf-8")   # the run's own files do not count
    r = written(tmp_path / "clean")
    assert r["code commit"] == head and r["code tree clean"] is True
    with run_record.Record(tmp_path / "dirty", ["x"], repo, {}):       # new.txt is untracked now
        pass
    assert written(tmp_path / "dirty")["code tree clean"] is False
    assert run_record.commit_of(repo) == head


@needs_git
def test_an_output_folder_inside_the_clone_does_not_make_the_tree_dirty(tmp_path):
    repo = clone(tmp_path / "repo")
    with run_record.Record(repo / "evidence" / "run-1", ["x"], repo, {}):
        (repo / "evidence" / "run-1" / "census.json").write_bytes(b"{}")
    assert written(repo / "evidence" / "run-1")["code tree clean"] is True


def test_the_callers_keys_cannot_replace_the_records_own(tmp_path):
    with run_record.Record(tmp_path / "out", ["x"], tmp_path, {"exit": 99, "jobs": 2}):
        pass
    r = written(tmp_path / "out")
    assert r["exit"] == 0 and r["jobs"] == 2


def test_the_file_has_unix_line_ends_and_ends_with_one(tmp_path):
    with run_record.Record(tmp_path / "out", ["x"], tmp_path, {}):
        pass
    raw = (tmp_path / "out" / "run.json").read_bytes()
    assert b"\r" not in raw and raw.endswith(b"\n")
