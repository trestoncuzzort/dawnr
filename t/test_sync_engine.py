"""t/sync_engine.sh on two small repositories: what it takes from the engine and what it refuses to overwrite."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent / "sync_engine.sh"
pytestmark = pytest.mark.skipif(os.name != "posix" or not shutil.which("git") or not shutil.which("bash"),
                                reason="needs a POSIX shell and git")


def git(repo, *args):
    who = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    return subprocess.run(["git", "-C", str(repo), *who, *args], check=True, capture_output=True, text=True).stdout.strip()


def commit(repo, files, gone=()):
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    for name in gone:
        (repo / name).unlink()
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "x")
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repos(tmp_path):
    """An engine whose later commits add a file, change it and drop another; and a dawnr pinned to the first one."""
    upstream, engine, dawnr = tmp_path / "upstream", tmp_path / "engine", tmp_path / "dawnr"
    upstream.mkdir()
    git(upstream, "init", "-q", "-b", "main")
    first = commit(upstream, {"t/core.py": "one\n", "t/old.py": "old\n", "t/requirements.txt": "engine\n"})
    commit(upstream, {"t/new.py": "new, first version\n"})
    commit(upstream, {"t/new.py": "new, second version\n", "t/core.py": "two\n"}, gone=["t/old.py"])
    subprocess.run(["git", "clone", "-q", str(upstream), str(engine)], check=True)
    dawnr.mkdir()
    git(dawnr, "init", "-q", "-b", "main")
    commit(dawnr, {"t/core.py": "one\n", "t/old.py": "old\n", "t/requirements.txt": "dawnr\n", "t/mine.py": "mine\n",
                   "t/ENGINE.md": f"Pinned commit: `{first}` (t-proof-engine, 2026-10-10)\n",
                   "t/sync_engine.sh": SCRIPT.read_text()})
    return engine, dawnr


def sync(engine, dawnr, **env):
    return subprocess.run(["bash", str(dawnr / "t/sync_engine.sh"), str(engine)], capture_output=True, text=True,
                          env={**os.environ, **env})


def test_it_takes_changes_and_additions_and_keeps_what_is_dawnrs(repos):
    engine, dawnr = repos
    run = sync(engine, dawnr)
    assert run.returncode == 0, run.stderr
    read = {p.name: p.read_text() for p in (dawnr / "t").iterdir()}
    assert (read["core.py"], read["new.py"]) == ("two\n", "new, second version\n")
    assert read["old.py"] == "old\n" and "dawnr's now (no longer in the engine): t/old.py" in run.stdout
    assert (read["mine.py"], read["requirements.txt"]) == ("mine\n", "dawnr\n")
    assert git(engine, "rev-parse", "origin/main") in read["ENGINE.md"]


def test_drop_names_the_one_dropped_file_to_delete(repos):
    engine, dawnr = repos
    run = sync(engine, dawnr, DROP="t/old.py t/mine.py")
    assert run.returncode == 0, run.stderr
    assert not (dawnr / "t/old.py").exists()
    assert (dawnr / "t/mine.py").exists()  # never the engine's, so DROP does not reach it


def test_a_file_imported_from_an_earlier_engine_commit_is_updated(repos):
    engine, dawnr = repos
    commit(dawnr, {"t/new.py": "new, first version\n"})
    run = sync(engine, dawnr)
    assert run.returncode == 0, run.stderr
    assert (dawnr / "t/new.py").read_text() == "new, second version\n"


def test_a_file_of_dawnrs_own_is_refused_and_nothing_is_written(repos):
    engine, dawnr = repos
    commit(dawnr, {"t/new.py": "dawnr's own\n"})
    run = sync(engine, dawnr)
    assert run.returncode == 1 and "t/new.py" in run.stderr
    assert git(dawnr, "status", "--short") == ""


def test_take_names_the_one_file_to_overwrite(repos):
    engine, dawnr = repos
    commit(dawnr, {"t/new.py": "imported, then changed here\n"})
    assert sync(engine, dawnr, TAKE="t/other.py").returncode == 1
    assert sync(engine, dawnr, TAKE="t/new.py").returncode == 0
    assert (dawnr / "t/new.py").read_text() == "new, second version\n"
