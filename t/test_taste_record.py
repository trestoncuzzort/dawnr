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


def test_line_separator_characters_survive_a_reload(tmp_path):
    odd = "a\u2028b\u2029c\u0085d\x0be\x0cf\x1cg"
    messages = [{"role": "user", "content": "q " + odd}]
    path = tmp_path / "calls.jsonl"
    record.Recorder(path, "m1").ask(messages, fake("r " + odd, []))
    assert len(path.read_bytes().split(b"\n")) == 2
    calls = []
    assert record.Recorder(path, "m1", replay=True).ask(messages, fake("x", calls)) == "r " + odd
    assert calls == []


def test_append_after_a_file_with_no_final_newline(tmp_path):
    path = tmp_path / "calls.jsonl"
    record.Recorder(path, "m1").ask(MESSAGES, fake("first", []))
    path.write_bytes(path.read_bytes().rstrip(b"\n"))
    second = [{"role": "user", "content": "two"}]
    record.Recorder(path, "m1").ask(second, fake("second", []))
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
    assert [r["reply"] for r in rows] == ["first", "second"]
    rep = record.Recorder(path, "m1", replay=True)
    assert rep.ask(MESSAGES, fake("x", [])) == "first"
    assert rep.ask(second, fake("x", [])) == "second"


def test_a_torn_last_line_is_skipped_and_the_next_row_starts_clean(tmp_path):
    path = tmp_path / "calls.jsonl"
    record.Recorder(path, "m1").ask(MESSAGES, fake("first", []))
    with path.open("ab") as handle:
        handle.write(b'{"key": "abc", "mod')
    second = [{"role": "user", "content": "two"}]
    with pytest.warns(UserWarning, match="skipped 1 line"):
        rec = record.Recorder(path, "m1")
    assert rec.ask(MESSAGES, fake("x", [])) == "first"
    rec.ask(second, fake("second", []))
    with pytest.warns(UserWarning, match="skipped 1 line"):
        assert record.Recorder(path, "m1", replay=True).ask(second, fake("x", [])) == "second"


def test_a_reply_that_is_not_text_raises_before_anything_is_written(tmp_path):
    path = tmp_path / "calls.jsonl"
    rec = record.Recorder(path, "model-x")
    for bad in (None, 5, b"bytes"):
        with pytest.raises(TypeError, match="model-x"):
            rec.ask(MESSAGES, fake(bad, []))
    assert not path.exists()
    assert rec.ask(MESSAGES, fake("ok", [])) == "ok"


def test_a_torn_tail_that_cuts_a_multibyte_character_loses_only_that_line(tmp_path):
    path = tmp_path / "calls.jsonl"
    record.Recorder(path, "m1").ask(MESSAGES, fake("first \u00e9", []))
    with path.open("ab") as handle:
        handle.write('{"key": "abc", "reply": "caf\u00e9"'.encode("utf-8")[:-2])   # cuts the two-byte character in half
    with pytest.warns(UserWarning, match="skipped 1 line") as seen:
        rep = record.Recorder(path, "m1", replay=True)
    assert len(seen) == 1
    assert rep.ask(MESSAGES, fake("x", [])) == "first \u00e9"
    assert len(rep.skipped) == 1
    assert rep.skipped[0][0] == 2


def test_a_corrupt_middle_line_is_recorded_warned_and_named_in_the_lookup_error(tmp_path):
    path = tmp_path / "calls.jsonl"
    other = [{"role": "user", "content": "other"}]
    third = [{"role": "user", "content": "third"}]
    rec = record.Recorder(path, "m1")
    rec.ask(MESSAGES, fake("one", []))
    rec.ask(other, fake("two", []))
    rec.ask(third, fake("three", []))
    lines = path.read_text(encoding="utf-8").split("\n")
    lines[1] = lines[1][:20] + "#garbage#"
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    with pytest.warns(UserWarning, match="skipped 1 line.*line 2") as seen:
        rep = record.Recorder(path, "m1", replay=True)
    assert len(seen) == 1
    assert [number for number, _ in rep.skipped] == [2]
    assert rep.skipped[0][1]
    assert rep.ask(MESSAGES, fake("x", [])) == "one"
    assert rep.ask(third, fake("x", [])) == "three"
    with pytest.raises(LookupError, match="skipped 1 line"):
        rep.ask(other, fake("x", []))


def test_a_clean_file_has_nothing_skipped_and_no_warning(tmp_path):
    import warnings
    path = tmp_path / "calls.jsonl"
    record.Recorder(path, "m1").ask(MESSAGES, fake("one", []))
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        rep = record.Recorder(path, "m1")
    assert rep.skipped == []


def test_rows_that_are_not_objects_or_have_a_reply_that_is_not_text_are_skipped_loudly(tmp_path):
    path = tmp_path / "calls.jsonl"
    key = record.key_of("m1", MESSAGES)
    path.write_text("[1, 2]\n" + json.dumps({"key": key, "model": "m1", "messages": MESSAGES, "reply": 5}) + "\n",
                    encoding="utf-8", newline="\n")
    with pytest.warns(UserWarning, match="skipped 2 lines"):
        rep = record.Recorder(path, "m1", replay=True)
    assert [number for number, _ in rep.skipped] == [1, 2]
    with pytest.raises(LookupError, match="skipped 2 lines"):
        rep.ask(MESSAGES, fake("x", []))
