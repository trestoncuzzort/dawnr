"""journal.py: every change the agent makes to a file, and the bytes it replaced, so each change can be undone.

Before a file is overwritten or edited, its old bytes are kept in the agent's
state directory under their SHA-256 (content-addressed, so an unchanged file
kept twice costs nothing), and one line is appended to journal.jsonl: the
change's id, the root and path, what was done, the hash before and after.
Undo restores the bytes a change replaced, or removes a file the change
created, and only when the file is still exactly what that change left
(its hash after): an undo never clobbers a later change, the agent's or the
person's. The undo itself is journaled, so it can be undone too.

The journal is the person's record, not the model's: it lives in the state
directory, which the agent protects from its own writes, and each line is one
JSON object with every non-ASCII character escaped (the harness audit log's
rule: a raw U+2028 must not split a record for a line-based reader).
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from pathlib import Path

from .statelock import state_lock


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class JournalError(ValueError):
    pass


class Journal:
    def __init__(self, state_dir: str | Path):
        self.dir = Path(state_dir)
        self.backups = self.dir / "backups"
        self.path = self.dir / "journal.jsonl"

    def ensure(self) -> None:
        self.backups.mkdir(parents=True, exist_ok=True, mode=0o700)

    def keep(self, data: bytes) -> str:
        """Store bytes under their hash (once); return the hash. A backup already there is used only when it still
        holds those bytes: one damaged since it was kept (cut short by a full disk, a bad copy of the state folder)
        was trusted, and the change keeping the same bytes again could then not be undone (the locallm review of
        2026-12-16, finding H-13). A damaged one is written again."""
        self.ensure()
        digest = sha256(data)
        final = self.backups / digest
        if self._holds(final, data):
            return digest
        # Take the state lock, then check again whether the backup exists:
        # - an existing backup is whole, because it was moved into place in one step;
        # - it must not be replaced by another copy of itself while another session may be reading it, since
        #   Windows refuses to replace a file that is open. A damaged one is replaced all the same: no session can
        #   restore from it, and if it is open the replace fails and the change is not made.
        with state_lock(self.dir):
            if self._holds(final, data):
                return digest
            tmp = self.backups / f".{digest}.{uuid.uuid4().hex[:8]}.tmp"
            with open(tmp, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, final)
        return digest

    @staticmethod
    def _holds(path: Path, data: bytes) -> bool:
        try:
            if path.stat().st_size != len(data):
                return False
            return path.read_bytes() == data
        except OSError:
            return False

    def backup(self, digest: str) -> bytes:
        if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise JournalError(f"not a backup id: {digest!r}")
        try:
            data = (self.backups / digest).read_bytes()
        except OSError as e:
            raise JournalError(f"backup {digest[:12]} is missing: {e.strerror}") from None
        if sha256(data) != digest:
            raise JournalError(f"backup {digest[:12]} does not match its hash; not restored")
        return data

    def record(self, **entry) -> str:
        """Append one row. A last row cut short (the process stopped while writing it) has no line end, and a row
        written after it shared its line and could not be read: the change was made and said to be undoable, and no
        undo could find it (the locallm review of 2026-12-16, finding H-13). Such a line is ended first; it stays
        unreadable, as it was."""
        self.ensure()
        change = "c-" + uuid.uuid4().hex[:10]
        row = {"id": change, "time": round(time.time(), 3), **entry}
        line = (json.dumps(row, ensure_ascii=True, sort_keys=True) + "\n").encode("ascii")
        with state_lock(self.dir):
            with open(self.path, "a+b") as f:
                end = f.seek(0, os.SEEK_END)
                if end:
                    f.seek(end - 1)
                    if f.read(1) != b"\n":
                        line = b"\n" + line
                f.write(line)                                   # appended at the end whatever was read (mode a)
        return change

    def entries(self) -> list[dict]:
        try:
            text = self.path.read_text(encoding="utf-8")
        except OSError:
            return []
        out = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and isinstance(row.get("id"), str):
                out.append(row)
        return out

    def find(self, change: str) -> dict | None:
        for row in self.entries():
            if row["id"] == change:
                return row
        return None
