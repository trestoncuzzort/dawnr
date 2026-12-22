"""Controls for the domain file: who sends each input, what the project assumes, what it intends."""
import copy
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import domain_file as domain

GOOD = {"format": "dawnr-domain/1", "project": "obgm/libcoap", "revision": "dbe1ca0", "public_headers": ["include/coap3"],
        "senders": [{"entry": "coap_pdu_parse", "input": "data", "sender": "network", "trusted": False, "source": "https://datatracker.ietf.org/doc/html/rfc7252"}],
        "assume": [{"function": "f", "line": "n >= 1", "why": "callers check", "source": "src/a.c:10"}],
        "intended": [{"function": "hashlittle", "what": "reads whole words", "source": "linkhash.c:300"}]}


def write(tmp_path, data, name="domain.json"):
    """Save a domain file the way Windows does: a byte-order mark and CRLF line ends."""
    path = tmp_path / name
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps(data, indent=1).replace("\n", "\r\n").encode("utf-8"))
    return path


def test_a_good_file_loads_with_its_facts(tmp_path):
    d = domain.load_domain(write(tmp_path, GOOD))
    assert d["public_headers"] == ["include/coap3"]
    assert domain.senders_for(d, "coap_pdu_parse", "data")[0]["sender"] == "network"
    assert domain.senders_for(d, "coap_pdu_parse", "other") == []
    assert domain.intended_for(d, "hashlittle")["what"] == "reads whole words"
    assert domain.intended_for(d, "nothing") is None
    assert domain.assume_for(d, "f")[0]["line"] == "n >= 1"
    assert domain.assume_for(d, "g") == []


def test_no_file_means_include_is_public_and_nothing_else():
    d = domain.load_domain(None)
    assert d["public_headers"] == ["include"] and d["senders"] == d["assume"] == d["intended"] == []


@pytest.mark.parametrize("change, word", [
    (lambda g: g["senders"][0].update(sender="robot"), "sender"),
    (lambda g: g["senders"][0].update(sender="person", trusted=True, real="data[0] < 5"), "real"),
    (lambda g: g["senders"][0].update(real="data[0] < 5"), "real"),
    (lambda g: g["assume"][0].pop("source"), "source"),
    (lambda g: g["assume"][0].update(line="n >= 1; abort()"), "line"),
    (lambda g: g["assume"][0].update(line="__CPROVER_assume(0)"), "line"),
    (lambda g: g["assume"][0].update(line="(n >= 1"), "line"),
    (lambda g: g["assume"][0].update(line="{ n = 1; }"), "line"),
    (lambda g: g.update(extra=1), "extra"),
    (lambda g: g.update(format="dawnr-domain/2"), "format"),
])
def test_a_bad_fact_is_refused_by_name(tmp_path, change, word):
    bad = copy.deepcopy(GOOD)
    change(bad)
    with pytest.raises(ValueError, match=word):
        domain.load_domain(write(tmp_path, bad))


def test_a_trusted_program_may_say_what_real_senders_send(tmp_path):
    good = copy.deepcopy(GOOD)
    good["senders"][0].update(sender="program", trusted=True, real="msg_id < 512")
    d = domain.load_domain(write(tmp_path, good))
    assert domain.senders_for(d, "coap_pdu_parse", "data")[0]["real"] == "msg_id < 512"


def test_a_note_is_kept(tmp_path):
    good = dict(GOOD, note="written after the outcomes were known")
    assert domain.load_domain(write(tmp_path, good))["note"] == "written after the outcomes were known"


def test_public_means_not_static_and_declared_under_a_public_header(tmp_path):
    (tmp_path / "include").mkdir()
    (tmp_path / "src").mkdir()
    (tmp_path / "include" / "api.h").write_text("/* old_fn(int) is gone */\nint api_fn (int a);\n", encoding="utf-8")
    (tmp_path / "src" / "internal.h").write_text("int helper(int a);\n", encoding="utf-8")
    d = domain.load_domain(None)
    assert domain.is_public("api_fn", tmp_path, d, static=False)
    assert not domain.is_public("api_fn", tmp_path, d, static=True)
    assert not domain.is_public("helper", tmp_path, d, static=False)
    assert not domain.is_public("old_fn", tmp_path, d, static=False)
    assert not domain.is_public("pi_fn", tmp_path, d, static=False)


@pytest.mark.parametrize("listed", [["src/api"], []])
def test_include_stays_public_when_the_file_lists_other_directories(tmp_path, listed):
    (tmp_path / "include").mkdir()
    (tmp_path / "src" / "api").mkdir(parents=True)
    (tmp_path / "include" / "api.h").write_text("int api_fn(int a);\n", encoding="utf-8")
    (tmp_path / "src" / "api" / "more.h").write_text("int more_fn(int a);\n", encoding="utf-8")
    d = domain.load_domain(write(tmp_path, dict(GOOD, public_headers=listed)))
    assert d["public_headers"] == listed
    assert domain.is_public("api_fn", tmp_path, d, static=False)
    assert domain.is_public("more_fn", tmp_path, d, static=False) == bool(listed)
