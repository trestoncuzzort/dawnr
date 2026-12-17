"""Controls for the taste rules: named rules from the pull request record decide show or hold before any model is asked."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import domain_file
import taste_rules as rules

SOURCE = "src/a.c:10"


def assumption(kind: str = "callers", line: str = "n >= 1", source: str = SOURCE, parameter: str = "n") -> dict:
    return {"line": line, "source": source, "kind": kind, "parameter": parameter}


def sender(kind: str = "person", trusted: bool = True, **more) -> dict:
    return {"entry": "f", "input": "n", "sender": kind, "trusted": trusted, "source": "docs/f.md", **more}


def row(**changes) -> dict:
    base = {"gate": {"outcome": "no_assumption", "assumptions": []}, "count": {"public": False, "parameters": {}},
            "doubt": None, "senders": [], "intended": None}
    base.update(changes)
    return base


def gate(outcome: str, *assumptions: dict) -> dict:
    return {"outcome": outcome, "assumptions": list(assumptions)}


def test_the_rules_are_named_r1_to_r8_with_a_sentence_and_a_source():
    assert [r["id"] for r in rules.RULES] == ["R1", "R2", "R3", "R4", "R5", "R6", "R7", "R8"]
    for rule in rules.RULES:
        assert rule["sentence"].strip()
        assert rule["sources"]
        assert "\u2014" not in rule["sentence"]


def test_a_neutral_row_fires_no_rule_in_the_order_and_r8_holds_it():
    found = rules.decide(row())
    assert (found["decision"], found["rule"], found["also"]) == ("hold", "R8", [])


def test_r1_holds_a_row_the_domain_held_and_cites_the_source():
    found = rules.decide(row(gate=gate("held_by_domain", assumption())))
    assert (found["decision"], found["rule"], found["also"]) == ("hold", "R1", [])
    assert SOURCE in found["reason"]
    assert "n >= 1" in found["reason"]
    assert SOURCE in found["sources"]
    assert "https://github.com/subsurface/subsurface/pull/5209" in found["sources"]


def test_r1_lists_every_assumption_line_with_its_source():
    found = rules.decide(row(gate=gate("held_by_domain", assumption(), assumption(line="m < 9", source="src/b.c:4", parameter="m"))))
    for text in ("n >= 1", "m < 9", SOURCE, "src/b.c:4"):
        assert text in found["reason"]


def test_r5_is_the_reason_r1_gives_for_a_real_sender_assumption():
    found = rules.decide(row(gate=gate("held_by_domain", assumption(kind="real", line="mode < 4", source="docs/p.md"))))
    assert (found["decision"], found["rule"]) == ("hold", "R1")
    assert found["reason"].startswith("R5 peer-out-of-range:")
    assert "docs/p.md" in found["reason"]
    assert "https://github.com/PX4/PX4-Autopilot/pull/29134" in found["sources"]
    assert "R5" not in found["also"]


def test_r2_is_a_note_and_r8_holds_with_the_sites_that_do_not_guard_the_input():
    count = {"public": False, "parameters": {"n": {"deviant": ["src/a.c:9"], "belief": None, "senders": [], "note": ""}}}
    found = rules.decide(row(count=count))
    assert (found["decision"], found["rule"], found["also"]) == ("hold", "R8", ["R2"])
    assert "n at src/a.c:9" in found["reason"]
    assert "These call sites do not guard the input, so check who sends their values: n at src/a.c:9." in found["reason"]
    assert rules.PULSE_X in found["sources"] and rules.ENGLER in found["sources"]
    assert found["reason"].endswith(f" Rule from: {rules.PULSE_X}, {rules.ENGLER}.")


def test_r2_needs_a_deviant_site_and_without_one_r8_has_no_note():
    count = {"public": False, "parameters": {"n": {"deviant": [], "belief": None, "senders": [], "note": ""}}}
    found = rules.decide(row(count=count))
    assert (found["rule"], found["also"], found["sources"]) == ("R8", [], [rules.PULSE_X])
    assert "do not guard" not in found["reason"]


def test_r8_holds_a_row_no_rule_decided_and_names_the_inputs_given():
    found = rules.decide(row(inputs=["n", "buf"]))
    assert (found["decision"], found["rule"], found["also"]) == ("hold", "R8", [])
    assert "values of buf, n," in found["reason"] and "name who sends buf, n in the domain file" in found["reason"]
    assert found["sources"] == [rules.PULSE_X]
    assert found["reason"].endswith(f" Rule from: {rules.PULSE_X}.")


def test_r8_says_its_inputs_when_none_are_given():
    for one in (row(), row(inputs=[])):
        found = rules.decide(one)
        assert "values of its inputs," in found["reason"] and "name who sends its inputs in the domain file" in found["reason"]


def test_r2_alone_never_decides_and_r2_beside_r4_or_r1_is_only_listed():
    count = {"public": False, "parameters": {"n": {"deviant": ["src/a.c:9"]}}}
    shown = rules.decide(row(count=count, senders=[sender("person")]))
    assert (shown["decision"], shown["rule"]) == ("show", "R4") and "R2" in shown["also"]
    held = rules.decide(row(count=count, gate=gate("held_by_domain", assumption())))
    assert (held["decision"], held["rule"]) == ("hold", "R1") and "R2" in held["also"]


def test_r3_holds_a_draft_guess_nothing_supports():
    found = rules.decide(row(doubt="the buffer length is a guess"))
    assert (found["decision"], found["rule"]) == ("hold", "R3")
    assert "the buffer length is a guess" in found["reason"]
    assert "t/native_scaffold.py" in found["sources"]


def test_r3_does_not_hold_a_row_whose_caller_count_failed():
    failed = {"public": False, "parameters": {}, "error": "OSError: the project could not be read", "limits": ["the caller count failed for f"]}
    found = rules.decide(row(doubt="a guess", count=failed))
    assert (found["decision"], found["rule"]) == ("hold", "R8")


def test_r3_still_holds_when_the_count_succeeded_and_found_nothing():
    found = rules.decide(row(doubt="a guess", count={"public": False, "parameters": {}, "limits": []}))
    assert (found["decision"], found["rule"]) == ("hold", "R3")


def test_r3_does_not_fire_when_the_candidate_survived_the_domain():
    assert rules.decide(row(doubt="a guess", gate=gate("survives", assumption())))["rule"] == "R8"


def test_r4_shows_a_person_a_file_and_a_device():
    for kind in sorted(domain_file.REAL_SENDERS):
        found = rules.decide(row(senders=[sender(kind)]))
        assert (found["decision"], found["rule"]) == ("show", "R4"), kind
        assert "docs/f.md" in found["reason"]


def test_r4_shows_an_untrusted_network_sender():
    found = rules.decide(row(senders=[sender("network", trusted=False)]))
    assert (found["decision"], found["rule"]) == ("show", "R4")


def test_r4_shows_an_untrusted_program_sender():
    found = rules.decide(row(senders=[sender("program", trusted=False)]))
    assert (found["decision"], found["rule"]) == ("show", "R4")


def test_a_trusted_program_or_network_sender_alone_fires_no_deciding_rule():
    for senders in ([sender("program", trusted=True)], [sender("network", trusted=True)], [sender("internal", trusted=True), sender("tests", trusted=False)]):
        assert rules.decide(row(senders=senders))["rule"] == "R8"


def test_r6_holds_what_the_project_says_is_intended():
    intended = {"function": "hashlittle", "what": "reads whole words", "source": "linkhash.c:300"}
    found = rules.decide(row(intended=intended))
    assert (found["decision"], found["rule"]) == ("hold", "R6")
    assert "reads whole words" in found["reason"]
    assert "linkhash.c:300" in found["reason"]
    assert "linkhash.c:300" in found["sources"]


def test_r7_shows_a_domain_file_error():
    found = rules.decide(row(gate=gate("vacuous_domain", assumption())))
    assert (found["decision"], found["rule"]) == ("show", "R7")
    assert "domain file" in found["reason"]


def test_show_wins_r4_over_r1():
    found = rules.decide(row(gate=gate("held_by_domain", assumption()), senders=[sender("person")]))
    assert (found["decision"], found["rule"], found["also"]) == ("show", "R4", ["R1"])


def test_r7_beats_r4():
    found = rules.decide(row(gate=gate("vacuous_domain", assumption()), senders=[sender("person")]))
    assert (found["decision"], found["rule"]) == ("show", "R7")
    assert found["also"] == ["R4"]


def test_r7_stays_first_when_every_other_rule_and_the_note_fire():
    count = {"public": False, "parameters": {"n": {"deviant": ["src/a.c:9"]}}}
    intended = {"function": "f", "what": "on purpose", "source": "f.c:1"}
    found = rules.decide(row(count=count, senders=[sender("person")], intended=intended, doubt="a guess", gate=gate("vacuous_domain", assumption())))
    assert (found["decision"], found["rule"], found["also"]) == ("show", "R7", ["R4", "R6", "R2"])


def test_r3_holds_and_carries_r2():
    count = {"public": False, "parameters": {"n": {"deviant": ["src/a.c:9"], "belief": None, "senders": [], "note": ""}}}
    found = rules.decide(row(count=count, doubt="a guess"))
    assert (found["decision"], found["rule"], found["also"]) == ("hold", "R3", ["R2"])


def test_also_lists_every_other_rule_in_order():
    count = {"public": False, "parameters": {"n": {"deviant": ["src/a.c:9"]}}}
    intended = {"function": "f", "what": "on purpose", "source": "f.c:1"}
    found = rules.decide(row(count=count, senders=[sender("person")], intended=intended, gate=gate("held_by_domain", assumption())))
    assert (found["rule"], found["also"]) == ("R4", ["R1", "R6", "R2"])


def test_every_reason_is_plain_and_free_of_em_dashes():
    intended = {"function": "f", "what": "on purpose", "source": "f.c:1"}
    rows = [row(gate=gate("held_by_domain", assumption())), row(gate=gate("vacuous_domain")), row(doubt="a guess"),
            row(senders=[sender("person")]), row(intended=intended), row(), row(inputs=["n"], count={"parameters": {"n": {"deviant": ["a.c:1"]}}})]
    for one in rows:
        found = rules.decide(one)
        assert "\u2014" not in found["reason"]
        assert found["sources"]
