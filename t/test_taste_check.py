#!/usr/bin/env python3
"""Tests for taste_check: the checklist a model answers, and the decision code makes from the answers.

No test calls a model or the network: `decode` is a fake and the Recorder writes under pytest's tmp_path.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest

import taste_check as tc
from taste_record import Recorder

GOOD = ('Here: {"C1": "person", "C2": "yes", "C3": "yes", "C4": "no", "C5": "no", "C6": "no", '
        '"reason": "a person types it"} thanks')

EVIDENCE = "CBMC found a counterexample and it was replayed natively."


def card(**over):
    base = {"id": "scan-1", "origin": "scan", "project": "libfoo", "date": "2026-12-10", "title": "overflow in parse_len",
            "where": "parse.c:parse_len", "input": "a length field", "sender": "a person typing a length",
            "wrong": "out-of-bounds read", "evidence": EVIDENCE, "callers": "2 callers, both pass a checked length",
            "gate": "survives", "text": ""}
    base.update(over)
    return base


def examples():
    return [
        {"id": "pr-1", "label": "useful", "basis": "merged", "created": "2026-11-01",
         "card": {"title": "fix header read", "where": "h.c", "input": "a header", "sender": "a file", "wrong": "crash"}},
        {"id": "pr-2", "label": "not useful", "basis": "input no real sender emits", "created": "2026-11-02",
         "card": {"title": "tighten enum", "where": "e.c", "input": "an enum", "sender": "nobody", "wrong": "none"}},
    ]


def fake(replies):
    """A decode that returns the given replies in order and counts its calls."""
    calls = []

    def decode(conversations, temperature, salt, _first, max_new):
        calls.append(conversations)
        return [(replies[min(len(calls) - 1, len(replies) - 1)], True, 0)]

    decode.calls = calls
    return decode


# ---- decide -----------------------------------------------------------------------------------------------------------

def test_checklist_shape():
    assert [c["id"] for c in tc.CHECKLIST] == ["C1", "C2", "C3", "C4", "C5", "C6"]
    for c in tc.CHECKLIST:
        assert set(c) == {"id", "question", "answers", "from"}
        assert c["question"] and c["answers"] and c["from"]
        assert all(u.startswith("https://") for u in c["from"])
    c1 = tc.CHECKLIST[0]
    assert c1["answers"] == ["person", "config_file", "device_file", "program", "network", "internal", "tests", "unknown"]
    assert tc.CHECKLIST[2]["answers"] == ["yes", "no", "unknown"]


@pytest.mark.parametrize("answers,expected", [
    ({"C3": "no"}, ("hold", "C3")),
    ({"C3": "yes", "C4": "yes"}, ("hold", "C4")),
    ({"C5": "yes"}, ("hold", "C5")),
    ({"C6": "yes"}, ("hold", "C6")),
    ({"C1": "program", "C2": "no", "C3": "yes"}, ("hold", "C2")),
    ({"C1": "person", "C3": "yes", "C4": "no", "C5": "no", "C6": "no"}, ("show", "C3")),
    ({"C1": "program", "C2": "yes", "C3": "yes", "C4": "no", "C5": "no", "C6": "no"}, ("show", "C3")),
    ({"C1": "internal", "C3": "yes", "C4": "no", "C5": "no", "C6": "unknown"}, ("unknown", "C1")),
    ({"C1": "person", "C3": "unknown", "C4": "no", "C5": "no", "C6": "no"}, ("unknown", "C3")),
    ({"C1": "person", "C3": "maybe", "C4": "no", "C5": "no", "C6": "no"}, ("unknown", "C3")),
    ({"C1": "person", "C3": "yes"}, ("show", "C3")),
    ({"C1": "network", "C3": "yes", "C4": "unknown", "C5": "maybe"}, ("show", "C3")),
    ({"C1": "person", "C3": "yes", "C4": "maybe", "C5": "no", "C6": "no"}, ("show", "C3")),
    ({"C1": "program", "C2": "unknown", "C3": "yes"}, ("unknown", "C2")),
    ({"C1": "program", "C3": "yes"}, ("unknown", "C2")),
    ({"C1": "unknown", "C3": "yes"}, ("unknown", "C1")),
    ({"C1": "person"}, ("unknown", "C3")),
    ({}, ("unknown", "C3")),
])
def test_decide_table(answers, expected):
    assert tc.decide(answers) == expected


@pytest.mark.parametrize("answers,expected", [
    # zephyr #123506 (training split): in-tree callers pass offset 0, other users of the public API can pass other values
    ({"C1": "program", "C2": "yes", "C3": "yes", "C4": "no", "C5": "no", "C6": "yes"}, ("show", "C3")),
    # keepalived #2783 (test split): the config file sends values above 127, the caller's UINT8_MAX check does not stop them
    ({"C1": "config_file", "C2": "yes", "C3": "yes", "C4": "no", "C5": "no", "C6": "yes"}, ("show", "C3")),
    # C6 holds when the answers do not say a real sender sends the value
    ({"C1": "config_file", "C2": "unknown", "C3": "yes", "C4": "no", "C5": "no", "C6": "yes"}, ("hold", "C6")),
    ({"C1": "internal", "C2": "yes", "C3": "yes", "C4": "no", "C5": "no", "C6": "yes"}, ("hold", "C6")),
    ({"C1": "person", "C2": "no", "C3": "yes", "C4": "no", "C5": "no", "C6": "yes"}, ("hold", "C6")),
    # only C6 yields to a real sender
    ({"C1": "config_file", "C2": "yes", "C3": "yes", "C4": "yes", "C5": "no", "C6": "no"}, ("hold", "C4")),
    ({"C1": "config_file", "C2": "yes", "C3": "yes", "C4": "no", "C5": "yes", "C6": "yes"}, ("hold", "C5")),
    ({"C1": "config_file", "C2": "yes", "C3": "no", "C4": "no", "C5": "no", "C6": "yes"}, ("hold", "C3")),
    # once C6 yields, an unknown C3 leaves the finding unknown (it used to be held on C6)
    ({"C1": "config_file", "C2": "yes", "C3": "unknown", "C4": "no", "C5": "no", "C6": "yes"}, ("unknown", "C3")),
])
def test_decide_a_real_sender_outranks_c6(answers, expected):
    assert tc.decide(answers) == expected


def test_decide_hold_order_and_ignores_case_and_spaces():
    assert tc.decide({"C3": "no", "C4": "yes", "C5": "yes", "C6": "yes"}) == ("hold", "C3")
    assert tc.decide({"C3": " YES ", "C4": "yes", "C5": "yes"}) == ("hold", "C4")
    assert tc.decide({"C3": "yes", "C5": "Yes", "C6": "yes"}) == ("hold", "C5")
    assert tc.decide({"C1": "Person", "C3": "Yes", "C4": "No", "C5": "No", "C6": "No"}) == ("show", "C3")


def test_decide_hold_beats_unknown_elsewhere():
    assert tc.decide({"C3": "unknown", "C6": "yes"}) == ("hold", "C6")


def test_decide_real_senders_and_blockers():
    clear = {"C3": "yes", "C4": "no", "C5": "no", "C6": "no"}
    for sender in ("person", "config_file", "device_file", "network"):
        assert tc.decide({**clear, "C1": sender}) == ("show", "C3")
    for sender in ("internal", "tests", "unknown", "maybe"):
        assert tc.decide({**clear, "C1": sender}) == ("unknown", "C1")
    assert tc.decide({**clear, "C1": "program"}) == ("unknown", "C2")
    assert tc.decide({**clear, "C1": "program", "C2": "unknown"}) == ("unknown", "C2")
    assert tc.decide({**clear}) == ("unknown", "C1")


def test_decide_non_text_answers_are_unknown():
    assert tc.decide({"C3": None, "C1": ["person"]}) == ("unknown", "C3")
    assert tc.decide({"C3": True}) == ("unknown", "C3")


# ---- messages ---------------------------------------------------------------------------------------------------------

def test_messages_content():
    msgs = tc.messages(card(), examples(), {"format": "dawnr-domain/1", "facts": []})
    assert [m["role"] for m in msgs] == ["system", "user"]
    assert "The proof result is fixed" in msgs[0]["content"]
    assert msgs[0]["content"] == ("You judge whether a finding from a code checker is worth a maintainer's time. "
                                  "The proof result is fixed and is not yours to judge. "
                                  "Answer the checklist with one JSON object only.")
    user = msgs[1]["content"]
    for c in tc.CHECKLIST:
        assert c["id"] in user and c["question"] in user
    for e in examples():
        assert f"outcome: {e['label']} ({e['basis']})" in user
        assert e["card"]["title"] in user
    assert EVIDENCE in user
    assert "libfoo" in user and "2 callers, both pass a checked length" in user and "survives" in user
    assert '{"facts":[],"format":"dawnr-domain/1"}' in user
    assert user.rstrip().endswith('"reason": "one sentence naming the item it rests on"}')
    assert 'Answer with one JSON object: {"C1": ..., "C2": ..., "C3": ..., "C4": ..., "C5": ..., "C6": ..., ' in user
    assert "\u2014" not in user and "\u2013" not in user


def test_messages_no_domain_and_order():
    user = tc.messages(card(), examples(), None)[1]["content"]
    assert "No domain file." in user
    positions = [user.index(s) for s in ("C1", "No domain file.", "outcome: useful", "overflow in parse_len", EVIDENCE,
                                          "Answer with one JSON object")]
    assert positions == sorted(positions)


def test_messages_pull_request_text_only_when_present():
    without = tc.messages(card(), [], None)[1]["content"]
    assert "Pull request text:" not in without
    with_text = tc.messages(card(origin="pr", text="The first body text."), [], None)[1]["content"]
    assert "Pull request text:\nThe first body text." in with_text
    assert with_text.index(EVIDENCE) < with_text.index("Pull request text:")


def test_messages_example_is_one_line():
    ex = [{"id": "x", "label": "useful", "basis": "merged",
           "card": {"title": "t", "where": "w", "input": "i\nsecond line", "sender": "s", "wrong": "wr"}}]
    user = tc.messages(card(), ex, None)[1]["content"]
    lines = [ln for ln in user.splitlines() if "outcome: useful (merged)" in ln]
    assert len(lines) == 1 and "second line" in lines[0] and "t" in lines[0]


# ---- check ------------------------------------------------------------------------------------------------------------

def test_check_show(tmp_path):
    rec = Recorder(tmp_path / "r.jsonl", "fake-model")
    dec = fake([GOOD])
    out = tc.check(card(), examples(), None, rec, dec)
    assert set(out) == {"decision", "answers", "reason", "item", "nearest", "model", "parsed"}
    assert out["decision"] == "show" and out["item"] == "C3" and out["parsed"] is True
    assert out["answers"] == {"C1": "person", "C2": "yes", "C3": "yes", "C4": "no", "C5": "no", "C6": "no"}
    assert out["reason"] == "a person types it"
    assert out["nearest"] == ["pr-1", "pr-2"] and out["model"] == "fake-model"
    assert len(dec.calls) == 1


def test_check_garbage_twice_is_unknown_and_retried_once(tmp_path):
    rec = Recorder(tmp_path / "r.jsonl", "fake-model")
    dec = fake(["no idea", "still none"])
    out = tc.check(card(), examples(), None, rec, dec)
    assert len(dec.calls) == 2
    first, second = dec.calls[0][0], dec.calls[1][0]
    assert second[:len(first)] == first and second[-1] == {"role": "user", "content": "Answer with the JSON object only."}
    assert out["decision"] == "unknown" and out["parsed"] is False and out["item"] == "C3" and out["reason"] == ""
    assert out["answers"] == {c["id"]: "unknown" for c in tc.CHECKLIST}
    assert set(out) == {"decision", "answers", "reason", "item", "nearest", "model", "parsed"}
    lines = (tmp_path / "r.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2                                   # the retry is recorded too


def test_check_retry_can_succeed(tmp_path):
    rec = Recorder(tmp_path / "r.jsonl", "m")
    out = tc.check(card(), [], None, rec, fake(["words", GOOD]))
    assert out["decision"] == "show" and out["parsed"] is True and out["nearest"] == []


def test_check_out_of_vocabulary_and_prose(tmp_path):
    reply = 'ok {"C1": "person", "C2": "maybe", "C3": "yes", "C4": "no", "C5": "no", "C6": "no", "reason": "x"}'
    out = tc.check(card(), [], None, Recorder(tmp_path / "r.jsonl", "m"), fake([reply]))
    assert out["answers"]["C2"] == "unknown" and out["decision"] == "show" and out["parsed"] is True


def test_check_cannot_return_a_verdict(tmp_path):
    reply = json.dumps({"C1": "person", "C2": "yes", "C3": "yes", "C4": "no", "C5": "no", "C6": "no", "reason": "r",
                        "verdict": "SAFE", "receipt": "x", "witness": "y", "decision": "hold"})
    out = tc.check(card(), [], None, Recorder(tmp_path / "r.jsonl", "m"), fake([reply]))
    assert set(out) == {"decision", "answers", "reason", "item", "nearest", "model", "parsed"}
    assert set(out["answers"]) == {"C1", "C2", "C3", "C4", "C5", "C6"}
    assert out["decision"] == "show"


def test_check_reason_is_text_and_cut(tmp_path):
    long = json.dumps({"C3": "no", "reason": "x" * 400})
    out = tc.check(card(), [], None, Recorder(tmp_path / "a.jsonl", "m"), fake([long]))
    assert out["reason"] == "x" * 300 and out["decision"] == "hold" and out["item"] == "C3"
    odd = json.dumps({"C3": "no", "reason": ["list"]})
    out = tc.check(card(), [], None, Recorder(tmp_path / "b.jsonl", "m"), fake([odd]))
    assert out["reason"] == ""


def test_check_replays_from_recorder(tmp_path):
    path = tmp_path / "r.jsonl"
    tc.check(card(), examples(), None, Recorder(path, "m"), fake([GOOD]))
    dec = fake(["unused"])
    out = tc.check(card(), examples(), None, Recorder(path, "m", replay=True), dec)
    assert out["decision"] == "show" and dec.calls == []
