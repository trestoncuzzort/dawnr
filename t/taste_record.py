#!/usr/bin/env python3
"""Every model call the taste filter makes, kept by hash so a published number can be recomputed with no model.

    Recorder(path, model, replay=False).ask(messages, decode, max_new=700) -> str
    first_json(text) -> dict | None

The key is the sha256 of the model id, a newline, and the messages as sorted-key JSON. The file is JSONL, one
{"key", "model", "messages", "reply"} line per new call, appended as the call finishes and read again on start.
In replay mode a key that is not on file raises LookupError and `decode` is never called. A line that cannot be read (a torn tail,
a corrupt line, a row that is not an object with a text key and reply) is skipped, never silently: `skipped` lists (line number,
reason), a warning names them on load, and the LookupError for a missing key says how many lines were skipped.

INVENTED: searched for a replay cache for chat calls in t/ (python_beside, spec_first): none keeps prompts and replies by hash.
"""
from __future__ import annotations

import hashlib
import json
import warnings
from pathlib import Path


def key_of(model: str, messages: list[dict]) -> str:
    return hashlib.sha256((model + "\n" + json.dumps(messages, sort_keys=True)).encode("utf-8")).hexdigest()


class Recorder:
    def __init__(self, path: Path, model: str, replay: bool = False):
        self.path = Path(path)
        self.model = model
        self.replay = replay
        self.replies: dict[str, str] = {}
        self.skipped: list[tuple[int, str]] = []      # (line number counted from 1, reason) for every line that could not be read
        self.fresh_line = False       # the file ends without a newline: the next row must start on a new line
        if self.path.exists():
            # split the bytes on b"\n" alone and decode each line on its own: str.splitlines() also cuts at U+2028, U+2029
            # and U+0085, which a prompt or reply may carry, and a crash may cut a multibyte character in the last line
            raw = self.path.read_bytes()
            self.fresh_line = bool(raw) and not raw.endswith(b"\n")
            for number, chunk in enumerate(raw.split(b"\n"), start=1):
                if not chunk.strip():
                    continue
                try:
                    row = json.loads(chunk.decode("utf-8"))
                    if not isinstance(row, dict):
                        raise ValueError("not a JSON object")
                    if not isinstance(row.get("key"), str) or not isinstance(row.get("reply"), str):
                        raise ValueError("key or reply is missing or is not text")
                except ValueError as error:            # json errors and UnicodeDecodeError are both ValueError
                    self.skipped.append((number, f"{type(error).__name__}: {error}"))
                    continue
                self.replies[row["key"]] = row["reply"]
            if self.skipped:
                warnings.warn(f"{self.path}: {self.skipped_text()}; those calls are asked again, "
                              "and a replay of one raises LookupError", stacklevel=2)

    def skipped_text(self) -> str:
        n = len(self.skipped)
        where = ", ".join(f"line {number} ({reason})" for number, reason in self.skipped[:5])
        return f"skipped {n} line{'' if n == 1 else 's'} that could not be read: {where}" + (", ..." if n > 5 else "")

    def ask(self, messages: list[dict], decode, max_new: int = 700) -> str:
        key = key_of(self.model, messages)
        if key in self.replies:
            return self.replies[key]
        if self.replay:
            note = f"; {self.skipped_text()}" if self.skipped else ""
            raise LookupError(f"no recorded reply for key {key} (model {self.model}){note}")
        reply = decode([messages], 0.0, 0, None, max_new)[0][0]
        if not isinstance(reply, str):
            raise TypeError(f"model {self.model} gave a reply of type {type(reply).__name__}, not text; nothing was recorded")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        row = {"key": key, "model": self.model, "messages": messages, "reply": reply}
        with self.path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(("\n" if self.fresh_line else "") + json.dumps(row, ensure_ascii=False) + "\n")
        self.fresh_line = False
        self.replies[key] = reply
        return reply


def first_json(text: str) -> dict | None:
    """The first top-level JSON object in a reply, with prose around it allowed."""
    decoder = json.JSONDecoder()
    start = text.find("{")
    while start != -1:
        try:
            value, _ = decoder.raw_decode(text, start)
        except ValueError:
            start = text.find("{", start + 1)
            continue
        if isinstance(value, dict):
            return value
        start = text.find("{", start + 1)
    return None
