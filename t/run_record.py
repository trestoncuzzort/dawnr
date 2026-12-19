"""t/run_record.py -- the record a measured run writes about itself, as `OUT/run.json`.

    with run_record.Record(Path("out"), sys.argv, Path(".."), {"edition": "2021"}):
        ...                                         # the run writes its files into out/

A number is worth what can be traced from it. Sandve et al., "Ten Simple Rules for Reproducible Computational
Research" (PLoS Comput Biol 9(4): e1003285): "If the step is performed by a computer program, the critical details
include the name and version of the program, as well as the exact parameters and inputs that were used." (rule 1);
"As a minimum, you should note the exact names and versions of the main programs you use." (rule 3); and the scripts
are kept in a version control system (rule 4). So the record holds: the command as it was given, the commit of the code
and whether its tree was clean when the run began, what the caller adds (the collection's commit, the compiler's
version, the options), the Python version, the user id, when it began and ended (UTC), how it ended, and the sha256 of
every other file in the folder, so a later copy of a file can be checked against the run that wrote it.

The module adds no path of this machine: not the folder, not the clone, not the home or the current folder. Paths in
the command are written as given, so the caller passes relative ones. A key the caller adds cannot replace one of the
record's own."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

NAME = "run.json"


def _git(repo: Path, *args: str) -> str | None:
    """What `git -C repo ARGS` printed, or None when git is missing, `repo` is no clone or the command failed."""
    try:
        done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def commit_of(repo: Path) -> str | None:
    """`git rev-parse HEAD` in `repo`; None when there is no answer."""
    return _git(Path(repo), "rev-parse", "HEAD") or None


def clean_tree(repo: Path) -> bool | None:
    """Whether `git status --porcelain` in `repo` is empty; None when git gives no answer."""
    said = _git(repo, "status", "--porcelain")
    return None if said is None else said == ""


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def digests(out: Path) -> dict:
    """{path relative to `out` with forward slashes: sha256} of every file under `out` but the record itself."""
    found = {}
    for path in sorted(out.rglob("*")):
        if path.is_file() and path.relative_to(out).as_posix() != NAME:
            found[path.relative_to(out).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return found


class Record:
    """A context manager that writes `out/run.json` when the block ends, by a return or by an exception (which goes
    on). The commit and the tree's state are read when the block begins: they say what code the run started from, and
    the files the run writes into a folder inside the clone do not change them."""

    def __init__(self, out: Path, command: list, repo: Path, also: dict):
        self.out, self.command, self.repo, self.also = Path(out), [str(c) for c in command], Path(repo), dict(also)
        self.began = self.commit = self.clean = None

    def __enter__(self) -> "Record":
        self.commit, self.clean = commit_of(self.repo), clean_tree(self.repo)
        self.began = _now()
        self.out.mkdir(parents=True, exist_ok=True)
        return self

    def __exit__(self, kind, error, trace) -> bool:
        record = {"command": self.command, "code commit": self.commit, "code tree clean": self.clean,
                  "python": sys.version.split()[0], "uid": os.getuid() if hasattr(os, "getuid") else None,
                  "started": self.began, "finished": _now(), "exit": 0 if kind is None else 1,
                  "sha256": digests(self.out)}
        for key, value in self.also.items():
            record.setdefault(key, value)
        (self.out / NAME).write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8", newline="\n")
        return False
