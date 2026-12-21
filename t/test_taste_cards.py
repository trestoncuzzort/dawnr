"""Controls for the card writer: four fields from a pull request, a retry on garbage, and a closed sender list."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import taste_cards as cards
import taste_record as record

GOOD = '{"where": "parse() in a.c", "input": "len = 0", "sender": "network", "wrong": "reads past the end"}'


def scripted(replies: list, calls: list):
    def decode(conversations, temperature, salt, _first, max_new):
        calls.append(conversations[0])
        return [(replies[len(calls) - 1], True, 0)]
    return decode


def rec(tmp_path):
    return record.Recorder(tmp_path / "calls.jsonl", "m")


def test_good_answer_gives_four_fields(tmp_path):
    calls = []
    card = cards.write_card("Fix overflow", "text of the PR", rec(tmp_path), scripted([GOOD], calls))
    assert card == {"where": "parse() in a.c", "input": "len = 0", "sender": "network", "wrong": "reads past the end"}
    system, user = calls[0]
    assert system["role"] == "system"
    assert system["content"] == "You read one pull request that fixes a bug and fill four fields about the bug. Answer with one JSON object only."
    assert "Fix overflow" in user["content"] and "text of the PR" in user["content"]
    assert "unknown" in user["content"]
    for sender in ("person", "config_file", "device_file", "program", "network", "internal", "tests"):
        assert sender in user["content"]


def test_garbage_then_good_uses_second_with_retry_line(tmp_path):
    calls = []
    card = cards.write_card("t", "x", rec(tmp_path), scripted(["I cannot say", GOOD], calls))
    assert card["where"] == "parse() in a.c"
    assert len(calls) == 2
    assert calls[1][-1]["content"].endswith("Answer with the JSON object only.")
    assert "Answer with the JSON object only." not in calls[0][-1]["content"]


def test_garbage_twice_is_all_unknown(tmp_path):
    calls = []
    card = cards.write_card("t", "x", rec(tmp_path), scripted(["no", "still no"], calls))
    assert card == {"where": "unknown", "input": "unknown", "sender": "unknown", "wrong": "unknown"}
    assert len(calls) == 2


def test_json_missing_a_field_counts_as_garbage(tmp_path):
    calls = []
    card = cards.write_card("t", "x", rec(tmp_path), scripted(['{"where": "f"}', GOOD], calls))
    assert card["input"] == "len = 0"


def test_sender_outside_the_list_is_unknown(tmp_path):
    reply = GOOD.replace("network", "a ground station")
    card = cards.write_card("t", "x", rec(tmp_path), scripted([reply], []))
    assert card["sender"] == "unknown"
    assert card["where"] == "parse() in a.c"


def test_non_string_fields_become_text(tmp_path):
    reply = '{"where": "f", "input": 0, "sender": "tests", "wrong": null}'
    card = cards.write_card("t", "x", rec(tmp_path), scripted([reply], []))
    assert card == {"where": "f", "input": "0", "sender": "tests", "wrong": "unknown"}
