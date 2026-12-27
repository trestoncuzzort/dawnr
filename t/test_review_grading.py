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
