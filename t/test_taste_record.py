"""Controls for the recorder: every model call is kept by hash and a replay never calls a model."""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import taste_record as record

MESSAGES = [{"role": "user", "content": "hello"}]


def fake(reply: str, calls: list):
    def decode(conversations, temperature, salt, _first, max_new):
        calls.append((conversations, temperature, salt, max_new))
        return [(reply, True, 0) for _ in conversations]
    return decode


def test_same_question_twice_calls_decode_once(tmp_path):
    calls = []
    rec = record.Recorder(tmp_path / "sub" / "calls.jsonl", "m1")
    assert rec.ask(MESSAGES, fake("r", calls)) == "r"
    assert rec.ask(MESSAGES, fake("other", calls)) == "r"
    assert len(calls) == 1
    assert calls[0][1:] == (0.0, 0, 700)


def test_line_shape_and_key(tmp_path):
    import hashlib
    path = tmp_path / "calls.jsonl"
    record.Recorder(path, "m1").ask(MESSAGES, fake("r", []), max_new=50)
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
    key = hashlib.sha256(("m1" + "\n" + json.dumps(MESSAGES, sort_keys=True)).encode("utf-8")).hexdigest()
    assert rows == [{"key": key, "model": "m1", "messages": MESSAGES, "reply": "r"}]


def test_replay_never_calls_decode_and_missing_key_raises(tmp_path):
    path = tmp_path / "calls.jsonl"
    record.Recorder(path, "m1").ask(MESSAGES, fake("caf\u00e9", []))
    calls = []
    rep = record.Recorder(path, "m1", replay=True)
    assert rep.ask(MESSAGES, fake("x", calls)) == "caf\u00e9"
    assert calls == []
    with pytest.raises(LookupError):
        rep.ask([{"role": "user", "content": "new"}], fake("x", calls))
    with pytest.raises(LookupError):
        record.Recorder(path, "m2", replay=True).ask(MESSAGES, fake("x", calls))
    assert calls == []


def test_new_recorder_reads_existing_lines(tmp_path):
    path = tmp_path / "calls.jsonl"
    record.Recorder(path, "m1").ask(MESSAGES, fake("r", []))
    calls = []
    assert record.Recorder(path, "m1").ask(MESSAGES, fake("x", calls)) == "r"
    assert calls == []
    assert len(path.read_text(encoding="utf-8").splitlines()) == 1


def test_first_json():
    assert record.first_json('Sure: {"a": 1} ok') == {"a": 1}
    assert record.first_json("no") is None
    assert record.first_json('x {"a": {"b": 2}} {"c": 3}') == {"a": {"b": 2}}
    assert record.first_json("{broken} then {\"ok\": true}") == {"ok": True}
    assert record.first_json("[1, 2]") is None
