#!/usr/bin/env python3
"""Every model call the taste filter makes, kept by hash so a published number can be recomputed with no model.

    Recorder(path, model, replay=False).ask(messages, decode, max_new=700) -> str
    first_json(text) -> dict | None

The key is the sha256 of the model id, a newline, and the messages as sorted-key JSON. The file is JSONL, one
{"key", "model", "messages", "reply"} line per new call, appended as the call finishes and read again on start.
In replay mode a key that is not on file raises LookupError and `decode` is never called.

INVENTED: searched for a replay cache for chat calls in t/ (python_beside, spec_first): none keeps prompts and replies by hash.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path


def key_of(model: str, messages: list[dict]) -> str:
    return hashlib.sha256((model + "\n" + json.dumps(messages, sort_keys=True)).encode("utf-8")).hexdigest()


class Recorder:
    def __init__(self, path: Path, model: str, replay: bool = False):
        self.path = Path(path)
        self.model = model
        self.replay = replay
        self.replies: dict[str, str] = {}
        self.fresh_line = False       # the file ends without a newline: the next row must start on a new line
        if self.path.exists():
            # split on "\n" alone: str.splitlines() also cuts at U+2028, U+2029, U+0085 and others, which a prompt or reply may carry
            text = self.path.read_bytes().decode("utf-8")
            lines = text.split("\n")
            for line in lines:
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                    self.replies[row["key"]] = row["reply"]
                except (ValueError, KeyError, TypeError):
                    # a line cut short by a crash (a torn fragment stays on its own line once the next row is appended):
                    # that call is simply asked again, and a replay of it raises LookupError
                    continue
            self.fresh_line = bool(lines[-1].strip())

    def ask(self, messages: list[dict], decode, max_new: int = 700) -> str:
        key = key_of(self.model, messages)
        if key in self.replies:
            return self.replies[key]
        if self.replay:
            raise LookupError(f"no recorded reply for key {key} (model {self.model})")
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
