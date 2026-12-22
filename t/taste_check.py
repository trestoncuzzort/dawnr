#!/usr/bin/env python3
"""The taste check: a model answers a six-item checklist about a finding, and plain code decides show, hold or unknown.

    CHECKLIST                                           the six items, their questions, vocabularies and sources
    decide(answers) -> (decision, item)                 the decision, by code, from the answers alone
    messages(card, examples, domain) -> list[dict]      the prompt
    check(card, examples, domain, recorder, decode) -> dict

The model never judges the proof (the card states it as a fact and the system message says it is fixed), never writes a
verdict, and can always answer unknown. An answer outside an item's vocabulary counts as unknown, and the result carries
no field a verdict could travel in. Abstaining when unsure follows selective prediction (Geifman and El-Yaniv 2017,
arXiv:1705.08500). The items come from maintainers' replies on pull requests, each item names its source.

Sources: https://github.com/PX4/PX4-Autopilot/pull/29134 , https://github.com/PX4/PX4-Autopilot/pull/29128 ,
https://github.com/PX4/PX4-Autopilot/pull/29661 , https://github.com/json-c/json-c/blob/master/linkhash.c ,
https://github.com/subsurface/subsurface/pull/5209 , https://web.stanford.edu/~engler/deviant-sosp-01.pdf ,
https://arxiv.org/abs/1705.08500
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from taste_record import first_json
from taste_retrieve import card_text

PX4_134 = "https://github.com/PX4/PX4-Autopilot/pull/29134"
PX4_128 = "https://github.com/PX4/PX4-Autopilot/pull/29128"
PX4_661 = "https://github.com/PX4/PX4-Autopilot/pull/29661"
JSONC_LINKHASH = "https://github.com/json-c/json-c/blob/master/linkhash.c"
SUBSURFACE_5209 = "https://github.com/subsurface/subsurface/pull/5209"
ENGLER_2001 = "https://web.stanford.edu/~engler/deviant-sosp-01.pdf"

SENDERS = ["person", "config_file", "device_file", "program", "network", "internal", "tests", "unknown"]
REAL_SENDERS = ("person", "config_file", "device_file", "network")
YES_NO = ["yes", "no", "unknown"]

CHECKLIST: list[dict] = [
    {"id": "C1", "question": "Who sends the input that triggers it?", "answers": SENDERS, "from": [PX4_134]},
    {"id": "C2", "question": "Does a real sender send that value? With yes, name one in the reason.",
     "answers": YES_NO, "from": [PX4_134]},
    {"id": "C3", "question": ("Is there an exact wrong result a user would see, not \"could be stricter\"? "
                              "Wrong results are a crash, a wrong value, a hang, an out-of-bounds access, or undefined behaviour."),
     "answers": YES_NO, "from": [PX4_128]},
    {"id": "C4", "question": ("Is it reachable only by breaking a documented rule, such as misconfiguration "
                              "or misuse of the API?"),
     "answers": YES_NO, "from": [PX4_661]},
    {"id": "C5", "question": "Is it documented or intended behaviour?", "answers": YES_NO, "from": [JSONC_LINKHASH]},
    {"id": "C6", "question": "Do the callers already rule the input out? The caller counting is given as text.",
     "answers": YES_NO, "from": [SUBSURFACE_5209, ENGLER_2001]},
]

SYSTEM = ("You judge whether a finding from a code checker is worth a maintainer's time. "
          "The proof result is fixed and is not yours to judge. Answer the checklist with one JSON object only.")

ANSWER_LINE = ('Answer with one JSON object: {"C1": ..., "C2": ..., "C3": ..., "C4": ..., "C5": ..., "C6": ..., '
               '"reason": "one sentence naming the item it rests on"}')

RETRY = "Answer with the JSON object only."

_VOCAB = {c["id"]: c["answers"] for c in CHECKLIST}
_IDS = [c["id"] for c in CHECKLIST]
_REASON_MAX = 300


def _answer(answers: dict, item: str) -> str:
    """The answer to one item, lower case; anything absent, not text or outside the item's vocabulary is "unknown"."""
    value = answers.get(item)
    if not isinstance(value, str):
        return "unknown"
    value = value.strip().lower()
    return value if value in _VOCAB[item] else "unknown"


def decide(answers: dict) -> tuple[str, str]:
    """(decision, item) from the answers. Hold, in this order: C3 no, C4 yes, C5 yes, C6 yes, program with C2 no (named C2).
    C6 yes yields when the answers say a real sender sends that value: when C2 is yes and C1 is a real sender or program,
    the model's reading of the callers' code does not hold the finding. That reading is weaker evidence than the rules' R1, a complete
    check under stated beliefs, which comes before R4 among the rules; the two layers differ here on purpose. Only the answers' labels
    are read: the code does not check that the reason names the sender, as C2 asks. C3 no, C4 yes and C5 yes never yield.
    Show: C3 yes, none of those five true (an unknown C4, C5 or C6 does not make its hold case true), and a real sender.
    Unknown otherwise, naming the first item that blocks a decision: C3, then C2 (program), then C1."""
    a = {item: _answer(answers, item) for item in _IDS}
    if a["C3"] == "no":
        return "hold", "C3"
    if a["C4"] == "yes":
        return "hold", "C4"
    if a["C5"] == "yes":
        return "hold", "C5"
    real_sender_sends_it = a["C2"] == "yes" and (a["C1"] in REAL_SENDERS or a["C1"] == "program")
    if a["C6"] == "yes" and not real_sender_sends_it:
        return "hold", "C6"
    if a["C1"] == "program" and a["C2"] == "no":
        return "hold", "C2"
    if a["C3"] != "yes":
        return "unknown", "C3"
    if a["C1"] in REAL_SENDERS:
        return "show", "C3"
    if a["C1"] == "program":
        return ("show", "C3") if a["C2"] == "yes" else ("unknown", "C2")
    return "unknown", "C1"


def _line(text: str) -> str:
    return " ".join(str(text).split())


def _example(row: dict) -> str:
    fields = [_line(part) for part in card_text(row).split("\n")]
    outcome = f"outcome: {row.get('label')} ({row.get('basis')})"
    return " | ".join([f for f in fields if f] + [outcome])


def messages(card: dict, examples: list[dict], domain: dict | None) -> list[dict]:
    parts = ["Checklist:"]
    for c in CHECKLIST:
        parts.append(f"{c['id']}: {c['question']} Answers: {', '.join(c['answers'])}.")
    parts.append("")
    if domain:
        parts.append("Domain file: " + json.dumps(domain, sort_keys=True, separators=(",", ":"), ensure_ascii=False))
    else:
        parts.append("No domain file.")
    parts.append("")
    parts.append("Past findings and their outcomes:")
    parts.extend(_example(e) for e in examples)
    parts.append("")
    parts.append("Finding:")
    for name in ("project", "title", "where", "input", "sender", "wrong", "evidence", "callers", "gate"):
        parts.append(f"{name}: {card.get(name) or ''}")
    if card.get("text"):
        parts.append("")
        parts.append("Pull request text:")
        parts.append(str(card["text"]))
    parts.append("")
    parts.append(ANSWER_LINE)
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": "\n".join(parts)}]


def check(card: dict, examples: list[dict], domain: dict | None, recorder, decode) -> dict:
    """Ask the model the checklist about one card, once more when the reply holds no JSON object, then decide by code."""
    prompt = messages(card, examples, domain)
    reply = first_json(recorder.ask(prompt, decode))
    if reply is None:
        reply = first_json(recorder.ask(prompt + [{"role": "user", "content": RETRY}], decode))
    nearest = [e.get("id") for e in examples]
    if reply is None:
        return {"decision": "unknown", "answers": {i: "unknown" for i in _IDS}, "reason": "", "item": "C3",
                "nearest": nearest, "model": recorder.model, "parsed": False}
    answers = {i: _answer(reply, i) for i in _IDS}
    reason = reply.get("reason")
    decision, item = decide(answers)
    return {"decision": decision, "answers": answers, "reason": reason[:_REASON_MAX] if isinstance(reason, str) else "",
            "item": item, "nearest": nearest, "model": recorder.model, "parsed": True}
