#!/usr/bin/env python3
"""A short card for one past pull request that fixed a bug: where it was, what input set it off, who sends that input, what went wrong.

    write_card(title, text, recorder, decode) -> {"where", "input", "sender", "wrong"}

The model answers one JSON object. A reply with no object, or one missing a field, is asked again once with a plain reminder. A second
miss gives "unknown" in all four fields. A sender outside domain_file.SENDERS becomes "unknown". Calls go through the recorder, so a
replay needs no model.
"""
from __future__ import annotations

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import domain_file
import taste_record as record

FIELDS = ("where", "input", "sender", "wrong")
SYSTEM = "You read one pull request that fixes a bug and fill four fields about the bug. Answer with one JSON object only."
RETRY = "Answer with the JSON object only."


def prompt(title: str, text: str) -> list[dict]:
    user = (
        f"Pull request title: {title}\n\nPull request text:\n{text}\n\n"
        "Fill these four fields about the bug it fixes:\n"
        '- "where": the function and file where the bug is.\n'
        '- "input": the value that triggers it.\n'
        f'- "sender": who supplies that value. It must be one of: {", ".join(domain_file.SENDERS)}, or "unknown".\n'
        '- "wrong": what goes wrong, in one sentence.'
    )
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


def card_from(reply: str) -> dict | None:
    found = record.first_json(reply)
    if found is None or any(name not in found for name in FIELDS):
        return None
    card = {}
    for name in FIELDS:
        value = found[name]
        text = "" if value is None else str(value).strip()
        card[name] = text or "unknown"
    if card["sender"] not in domain_file.SENDERS:
        card["sender"] = "unknown"
    return card


def write_card(title: str, text: str, recorder: record.Recorder, decode) -> dict:
    messages = prompt(title, text)
    card = card_from(recorder.ask(messages, decode))
    if card is None:
        retry = messages[:-1] + [{"role": "user", "content": messages[-1]["content"] + "\n\n" + RETRY}]
        card = card_from(recorder.ask(retry, decode))
    return card or {name: "unknown" for name in FIELDS}
