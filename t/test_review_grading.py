"""Ways the grading path gave an answer more than it earned (issue 67). Each test failed before its fix.
No prover and no sandbox run here: a prover's cell and the second program are handed in."""
import json
import random
import types
from unittest.mock import patch

import pytest

import rl_reward
import spec_check
import spec_gate
import spec_scorecard
import surface
from test_rl_reward import ADD_ONE, ENTRY

SQUARE = {"fn": "sq", "rec": {"code": "def sq(x):\n    return x * x\n"},
          "points": [{"args": [("int", x)], "expected": ("int", x * x)} for x in (2, 10, 56)]}


def reply(ensures: str, body: str, fn: str = "sq") -> str:
    return (f"```t\nt 1\ntask mbpp_1__{fn}(x: int) returns (r: int)\n  requires x >= 0\n{ensures}\n"
            f"{{\n  {body}\n}}\n```")


def signals(text: str, entry: dict) -> dict:
    return rl_reward.local_signals(1, text, entry)


# ------------------------------------------------------------- the strength of a specification --

# True of every positive answer. A wrong one makes the interpreter walk the range, and it runs out of steps.
ACCEPTS_ANY_POSITIVE = "  ensures r == x + 1 or (r > 0 and (forall k in [0, 100000) . k >= 0))"


def test_wrong_answers_the_check_could_not_judge_are_not_counted_as_rejected():
    s = signals(reply(ACCEPTS_ANY_POSITIVE, "r := x + 1;", "inc"), ENTRY)
    assert s["spec"]["mutants_unjudged"] > s["spec"]["mutants_rejected"]
    assert not spec_check.pins_down(s["spec"])
    assert spec_check.admission(s["spec"]) == "spec-no-wrong-answer-judged"
    assert rl_reward.tier(s, rl_reward.CLEAN) == "proved-weak"


def test_the_larger_measurement_keeps_its_count_of_unjudged_wrong_answers():
    task = surface.parse(rl_reward.se.find_block(reply(ACCEPTS_ANY_POSITIVE, "r := x + 1;", "inc")))
    larger = spec_check.larger_inputs(task, ENTRY, 1, 20)
    assert larger["mutants_unjudged"] > 0 and larger["cross_unjudged"] > 0
    assert spec_check.larger_assessment(larger)[0] is not True


def test_a_few_unjudged_wrong_answers_do_not_undo_a_measured_rejection():
    counts = {"completeness": 1.0, "mutants_rejected": 90, "mutants_accepted": 0}
    assert spec_check.complete(dict(counts, mutants_unjudged=10)) is True
    assert spec_check.complete(dict(counts, mutants_unjudged=100)) is None


# --------------------------------------------------------------------------------- the reward --

def test_a_program_wrong_between_the_examples_fails_the_drawn_tests():
    # the draws were shaped like the first example only (x = 2, so 0..4); the examples reach 56
    s = signals(reply("  ensures x <= 4 ==> r == x * x",
                      "if x <= 4 or x == 10 or x == 56 { r := x * x; } else { r := 0; }"), SQUARE)
    assert s["tests"] == "pass"
    assert s["drawn"]["status"] == "fail"
    assert rl_reward.tier(s, rl_reward.CLEAN) == "typed"


def test_a_program_with_no_value_on_a_drawn_input_fails_the_drawn_tests():
    s = signals(reply("  ensures r == x + 1",
                      "if x == 1 { r := 2; } else { if x == 5 { r := 6; } else { r := x / 0; } }", "inc"), ENTRY)
    assert s["tests"] == "pass"
    assert (s["drawn"]["status"], s["drawn"]["witness"]["verdict"]) == ("fail", "undefined")
    assert rl_reward.tier(s) == "typed"


def test_a_requires_with_no_value_is_not_held_against_the_program():
    text = reply("  requires 10 / x > 0\n  ensures r == x + 1", "r := x + 1;", "inc")
    s = signals(text, ENTRY)
    assert s["drawn"]["status"] == "pass" and s["drawn"]["other"] > 0


def test_a_specification_false_at_a_larger_answer_is_a_counterexample():
    first = dict(SQUARE, points=SQUARE["points"][:1])
    s = signals(reply("  ensures x <= 4 ==> r == x * x\n  ensures x > 4 ==> r == 0",
                      "if x <= 4 { r := x * x; } else { r := 0; }"), first)
    assert s["spec"]["status"] == "agrees" and s["spec"]["larger"]["status"] == "disagrees"
    assert rl_reward.tier(s, rl_reward.CLEAN) == "tests"
    assert not rl_reward.needs_proof(s)


def test_an_answer_the_prover_never_graded_is_asked_again(tmp_path):
    path, asked = tmp_path / "rewards.jsonl", []

    def prover(cell):
        def prove(tasks, **_kw):
            asked.append(cell)
            return {name: cell for name in tasks}
        return prove
    score = lambda cell: rl_reward.score_many([(1, ADD_ONE)], {1: ENTRY}, rl_reward.RewardCache(path),
                                              prove_fn=prover(cell))[0]["tier"]
    assert score("missing") == "tests"
    assert score(rl_reward.CLEAN) == "proved"
    assert score("refuted / refuted") == "proved"             # a real cell is still asked for once
    assert asked == ["missing", rl_reward.CLEAN]


def test_a_prover_run_that_wrote_no_table_is_an_error_and_not_a_grade():
    crashed = types.SimpleNamespace(returncode=1, stdout="", stderr="Traceback: no such module")
    with patch.object(rl_reward.subprocess, "run", return_value=crashed), pytest.raises(RuntimeError, match="no table"):
        rl_reward.prove({"t": {"name": "t"}}, host="local")


# ----------------------------------------------------------------------------------- the gate --

CUBE = {"fn": "cube", "rec": {"test_list": ["assert cube(3) == 27"]},
        "points": [{"args": [("int", x)], "expected": ("int", x ** 3)} for x in (3, 2, 5)]}
CUBE_TABLE = surface.parse("t 1\ntask cube(x: int) returns (r: int)\n  requires x >= 0\n"
                           + "".join(f"  ensures x == {i} ==> r == {i ** 3}\n" for i in range(11))
                           + "{\n  r := x * x * x;\n}\n")
CUBE_FULL = surface.parse("t 1\ntask cube(x: int) returns (r: int)\n  requires x >= 0\n  ensures r == x * x * x\n"
                          "{\n  r := x * x * x;\n}\n")


class Second:
    """The model's own second program, called here and not in the sandbox (spec_gate.judge's `subject`)."""
    language = "Python"

    class LoadError(Exception):
        pass

    def __init__(self, fn):
        self.fn = fn

    def run_examples(self, _asserts):
        return {"all_pass": True}

    def session(self, _entry):
        import contextlib
        return contextlib.nullcontext(), self.fn


def test_a_table_specification_beside_a_table_program_does_not_pass_the_gate():
    # the table raises on every input above 10, the requires admits them all, and nothing counted them
    table = {i: i ** 3 for i in range(11)}
    v = spec_gate.judge(CUBE_TABLE, CUBE, "", subject=Second(lambda x: table[x]))
    assert not v["passes"]
    assert v["why"] == "the Python refuses most of the inputs the requires admits"
    # the saved record says it to every reader that asks for admission again
    saved = json.loads(json.dumps(spec_gate.export_result(v)))
    assert spec_check.admission(saved["agreement"]) == "spec-oracle-refuses-domain"


def test_a_program_that_refuses_a_few_admitted_inputs_still_passes_the_gate():
    def cube(x):
        if x == 7:
            raise ValueError
        return x ** 3
    v = spec_gate.judge(CUBE_FULL, CUBE, "", subject=Second(cube))
    assert v["passes"], v["why"]
