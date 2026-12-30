"""What the fixes of the fresh review of issue 67 rest on beside its own cases (test_review_fresh.py): where a draw may be
held against an answer, and that a rule made for one reader does not change another. No prover and no sandbox run here."""
import random
from unittest.mock import patch

import pytest

import coverage_corpus
import prove
import relabel
import rl_reward
import spec_check
import spec_gate
import surface
from test_review_fresh import CUBE_TABLE, MAXIMUM, NAME, ROTATED, TABLE, ZERO_TOO_SLOWLY, entry_of, task_of
from test_review_grading import ACCEPTS_ANY_POSITIVE, CUBE, INC, Second, answer_set, reply, run_main, signals
from test_rl_reward import ENTRY

STATED = "Write a python function to find the maximum element in a sorted and rotated array."


def with_statement(entry, text, points=None):
    return dict(entry, rec=dict(entry["rec"], text=text), points=points or entry["points"])


# ------------------------------------------------------------------- what a draw may be held against --

@pytest.mark.parametrize("order", [(0, 1, 2), (1, 0, 2), (1, 2, 0)])
def test_a_right_program_passes_in_whatever_order_the_examples_come(order):
    entry = with_statement(ROTATED, STATED, [ROTATED["points"][i] for i in order])
    s = signals(MAXIMUM, entry)
    assert s["drawn"]["status"] == "pass" and s["spec"]["status"] == "agrees", (s["drawn"], s["spec"])


def test_a_program_wrong_only_on_a_rotated_array_still_fails():
    # right on the three examples and on every sorted array: the last element, unless the first is 3
    wrong = MAXIMUM.replace("  r := s[lo];\n", "  if s[0] == 3 { r := s[lo]; } else { r := s[hi]; }\n") \
                   .replace("var i: int := lo + 1;", "var i: int := lo + 1;\n  if s[0] != 3 { i := hi + 1; }")
    s = signals(wrong, with_statement(ROTATED, STATED))
    assert s["tests"] == "pass" and s["drawn"]["status"] == "fail"


@pytest.mark.parametrize("text, sorted_input", [
    ("Write a function to find the index of the last occurrence of a given number in a sorted array.", True),
    ("Write a function to find kth element from the given two sorted arrays.", True),
    ("Write a function to merge multiple sorted inputs into a single sorted iterator.", True),
    ("Write a function to find the number of rotations in a circularly sorted array.", True),
    ("Write a python function to count the number of rotations required to generate a sorted array.", False),
    ("Write a function to check whether a specified list is sorted or not.", False),
    ("Write a function to check if the given array represents min heap or not.", False),
    ("Given an array and an integer k, return a sorted list of length k with the maximum k numbers.", False)])
def test_which_statements_say_the_input_is_sorted(text, sorted_input):
    points = [{"args": [("seq", s)], "expected": ("int", 0)} for s in ([1, 2, 3], [2, 5, 1])]
    shapes = spec_check.shapes({"rec": {"text": text}, "points": points})
    assert (shapes != [[[1, 2, 3]], [[2, 5, 1]]]) == sorted_input
    assert points[1]["args"][0][1] == [2, 5, 1]                 # the example itself is not changed


def test_a_right_program_is_relabelled_onto_a_problem_whose_input_is_sorted():
    # relabel makes its own draws; it refused all 26 stored answers to MBPP 195, 316 and 733
    entry = with_statement(ROTATED, STATED)
    task = surface.parse(rl_reward.se.find_block(MAXIMUM))
    said = relabel.execute_against_reference(task, entry, 550, 50, 1, spec_check.task_sha256(task))
    assert said["status"] == "exec-ok", said


SORTED_IN = "Write a function to find the largest element in a sorted array."
ROTATED_IN = "Write a function to find the largest element in a sorted and rotated array."


def shaped(text, *examples):
    points = [{"args": [("seq", list(s))], "expected": ("int", 0)} for s in examples]
    return [s[0] for s in spec_check.shapes({"rec": {"text": text}, "points": points})]


def test_the_first_example_decides_whether_a_sorted_input_is_kept_sorted():
    # the statement of MBPP 108 says "sorted" and its first example is not: the unsorted draws count there
    assert shaped(SORTED_IN, [3, 1, 2], [1, 2, 3]) == [[3, 1, 2], [1, 2, 3]]
    assert shaped(SORTED_IN, [1, 2, 3], [3, 1, 2]) == [[1, 2, 3], [1, 2, 3]]
    assert shaped(SORTED_IN, [7], [3, 1, 2], [1, 2, 3]) == [[7], [3, 1, 2], [1, 2, 3]]       # [7] shows no order


@pytest.mark.parametrize("examples, rotated", [
    (([1, 2, 3], [4, 6, 8], [2, 3, 5]), [False, True, False]),       # all in order (MBPP 225): some draws of each kind
    (([1, 2, 3],), [False, True]),                                  # one example: also drawn from as a rotation
    (([3, 4, 1], [5, 1, 2]), [True, True]),                         # none in order, but each a rotation
    (([3, 4, 1],), [True, True]),
    (([1, 2, 3], [3, 4, 5, 2, 1]), [False, True]),                  # MBPP 550
    (([3, 1, 2, 0], [5, 1, 4, 2]), [False, False])])                # not what the statement says: left as they are
def test_which_examples_of_a_rotated_input_are_drawn_from_as_rotations(examples, rotated):
    assert [isinstance(s, spec_check.Rotated) for s in shaped(ROTATED_IN, *examples)] == rotated


def test_a_rotated_draw_is_as_long_as_it_was_drawn_and_its_elements_are_distinct():
    # dropping equal elements left the drawn bounds outside the array, and right contracts short of evidence
    like = spec_check.Rotated([1, 2, 3])
    for seed in range(50):
        v = spec_check._ordered([2, 2, 5, 1, 2, 5], like, random.Random(seed))
        assert len(v) == 6 == len(set(v)) and spec_check._in_order(v, True)


# --------------------------------------------------------------- a wrong answer nobody could judge --

RUNS_OUT = "slow(100000) >= 0"


def adds_one(*ensures):
    return surface.parse("t 1\ntask inc(x: int) returns (r: int)\n" + "".join(f"  ensures {e}\n" for e in ensures)
                         + "spec fun slow(n: int): int\n  decreases n\n= if n <= 0 then 0 else slow(n - 1)\n{\n  r := x + 1;\n}\n")


def judged(task, r):
    return spec_check.holds(task, {"x": 1, "r": r}, spec_check.interp.funs_of(task, task["body"]))


@pytest.mark.parametrize("before, after", [(1, 0), (0, 1), (2, 0), (2, 2), (40, 0)])
def test_a_false_clause_is_found_wherever_it_stands_among_clauses_that_run_out(before, after):
    out = f"r == x + 1 or {RUNS_OUT}"
    task = adds_one(*[out] * before, "r == x + 1", *[out] * after)
    assert judged(task, 7) is False and judged(task, 2) is True


def test_a_deep_recursion_in_every_clause_costs_at_most_two_step_budgets(monkeypatch):
    # It ends at Python's recursion limit after a few thousand steps. Until reward version 12 twelve such clauses had to
    # cost less than twice one. No rule that treats the clauses alike can do that and still judge a clause of 2,406 steps,
    # which a stored answer has: the clauses after the first got what was left, so their order decided the verdict.
    steps, tick = [0], spec_check.interp.St.tick

    def counting(self):
        steps[0] += 1
        tick(self)
    monkeypatch.setattr(spec_check.interp.St, "tick", counting)
    cost = {}
    for n in (1, 2, 12, 40):
        steps[0] = 0
        assert judged(adds_one(*[f"r == x + 1 or {RUNS_OUT}"] * n), 7) is None
        cost[n] = steps[0]
    assert max(cost.values()) <= spec_check.CONTRACT_BUDGETS * spec_check.interp.MAX_STEPS, cost


def test_a_clause_without_a_value_does_not_hide_a_false_one_from_another_inputs_answer():
    for ensures in (("r == x + 1 or 1 / 0 == 1", "r == x + 1"), ("r == x + 1", "r == x + 1 or 1 / 0 == 1")):
        assert spec_check.check_task(adds_one(*ensures), ENTRY, 20, random.Random(1))["cross_completeness"] == 1.0
    alone = spec_check.check_task(adds_one("r == x + 1 or 1 / 0 == 1"), ENTRY, 20, random.Random(1))
    assert "cross_completeness" not in alone and "cross_unjudged" not in alone            # not counted, as before


@pytest.mark.parametrize("ensures, at", [((f"x != 7 or {RUNS_OUT}", "x != 7 and r == x + 1"), 1),
                                         (("x != 7 and r == x + 1", f"x != 7 or {RUNS_OUT}"), 0)])
def test_a_clause_that_runs_out_does_not_hide_one_false_of_the_solutions_own_answer(ensures, at):
    r = spec_check.check_task(adds_one(*ensures), ENTRY, 50, random.Random(1))
    assert (r["status"], r.get("ensures"), r.get("args")) == ("disagrees", at, [7])


def test_an_answer_the_reference_gives_and_no_clause_can_judge_is_still_only_unjudged():
    r = spec_check.check_task(adds_one(f"x != 7 or {RUNS_OUT}"), ENTRY, 50, random.Random(1))
    assert r["status"] == "agrees" and r["unjudged_draws"] > 0


def test_an_unjudged_lazy_program_does_not_hide_a_disagreement_on_larger_inputs():
    # the ordinary draws stop at 4; the larger measurement must still run, or 0.50 would become 0.75
    text = reply(ZERO_TOO_SLOWLY.replace("r == x + 1 or", "(x <= 4 and r == x + 1) or (x > 4 and r == 1) or"),
                 "if x <= 4 { r := x + 1; } else { r := 1; }", "inc")
    s = signals(text, dict(ENTRY, points=ENTRY["points"][:1]))
    assert s["spec"]["exploit_unjudged"] == "constant zero"
    assert s["spec"]["larger"]["status"] == "disagrees"
    assert rl_reward.tier(s, rl_reward.CLEAN) == "tests"


def test_the_gate_names_a_lazy_program_it_could_not_judge():
    task = surface.parse(rl_reward.se.find_block(reply(ZERO_TOO_SLOWLY, "r := x + 1;", "inc")))
    v = spec_gate.judge(task, ENTRY, "", subject=Second(lambda x: x + 1))
    assert not v["passes"] and "could not be judged" in v["why"]


def test_a_clause_that_rejects_settles_a_wrong_answer_beside_one_that_runs_out():
    task = surface.parse("t 1\ntask f(x: int) returns (r: int)\n  ensures slow(100000) >= 0\n  ensures r == x\n"
                         "spec fun slow(n: int): int\n  decreases n\n= if n <= 0 then 0 else slow(n - 1)\n{\n  r := x;\n}\n")
    funs = spec_check.interp.funs_of(task, task["body"])
    assert spec_check.holds(task, {"x": 1, "r": 2}, funs) is False
    assert spec_check.holds(task, {"x": 1, "r": 1}, funs) is None


def test_prove_says_why_the_strength_of_a_specification_is_not_given():
    task = surface.parse(rl_reward.se.find_block(reply(ACCEPTS_ANY_POSITIVE, "r := x + 1;", "inc")))
    said = prove.pins_down(task)
    assert said["completeness"] is None and said["unjudged"] > said["mutants"] and "ran out of steps" in said["why"]
    assert "unjudged" not in prove.pins_down(INC)


# --------------------------------------------------------------------------------- the second program --

def test_verify_still_only_counts_what_the_persons_function_does_not_answer():
    v = spec_gate.judge(CUBE_TABLE, CUBE, "", subject=Second(TABLE.get), truth=True)
    assert v["passes"], v["why"]
    assert v["larger"]["oracle_refused_admitted"] > v["larger"]["draws"]


def test_an_input_the_requires_excludes_is_not_counted_against_a_program_without_an_answer():
    task = surface.parse("t 1\ntask cube(x: int) returns (r: int)\n  requires x >= 0 and x % 2 == 0\n  ensures r == x * x * x\n"
                         "{\n  r := x * x * x;\n}\n")
    entry = dict(CUBE, points=[{"args": [("int", x)], "expected": ("int", x ** 3)} for x in (4, 2, 6)])
    r = spec_check.check_task(task, entry, 50, random.Random(1), oracle=lambda x: x ** 3 if x % 2 == 0 else None)
    assert r["skipped"]["reference result has no t value"] > 0 and "oracle_refused_admitted" not in r


# ----------------------------------------------------------------------------------- saved verdicts --

def test_a_counterexample_that_cannot_be_replayed_outlives_a_run_that_could_not_check(tmp_path):
    answer_set(tmp_path, task_of("m: map<int, int>", "r == card(m)", "card(m)"))
    first = entry_of("def f(m):\n    return len(m) + 1\n", [{1: 2}], lambda m: len(m) + 1)
    other = entry_of("def f(m):\n    return len(m)\n", [{1: 2}], len)
    said = [run_main(tmp_path, pool)["results"][NAME]["status"] for pool in ({1: first}, {1: other}, {}, {1: other})]
    assert said == ["disagrees"] + [spec_check.NOT_REPLAYED] * 3


def test_a_replay_that_compared_nothing_does_not_clear_the_counterexample(tmp_path):
    answer_set(tmp_path, INC)
    code = "def f(x):\n    return x + 1 + (x not in (1, 5))\n"
    first = dict(ENTRY, fn="f", rec={"code": code})
    found = run_main(tmp_path, {1: first})["results"][f"arm/{INC['name']}"]
    assert found["status"] == "disagrees"
    at = found["args"][0]
    silent = dict(first, rec={"code": f"def f(x):\n    return None if x == {at} else x + 1\n"})
    with patch.object(spec_check, "draw", lambda kind, rnd, like=None, strings=False: like):      # its draws miss it
        again = run_main(tmp_path, {1: silent})["results"][f"arm/{INC['name']}"]
    assert again["status"] == spec_check.NOT_REPLAYED


def test_arguments_json_keeps_are_saved_once():
    found = {"status": "disagrees", "args": [[1, 2], 3]}
    assert spec_check.save_arguments(found, dict(found)) == found
    kept = spec_check.save_arguments({"status": "disagrees", "args": [(1, 2)]}, {"status": "disagrees", "args": [(1, 2)]})
    assert spec_check.saved_arguments(kept, {}) == [(1, 2)]


def test_a_flaked_cell_is_named_as_what_stopped_the_answer():
    assert coverage_corpus.short("verified / refuted (FLAKED)") == "flaked"
    assert coverage_corpus.short("timeout / refuted") == "timeout"
