"""What a second fresh review of issue 67 found in pull requests 105 and 106: the nearest case a fix does not cover, and
what a fix broke beside it. Each test states what must hold and is a strict expected failure until it does. Only the last
one calls a prover (SPARK, skipped where it is not installed); `CLEAN` stands for a proof that Dafny would have to give."""
import random

import pytest

import interp
import rl_reward
import spec_check
import spec_experiment
import surface
import tlib
import to_python
from verifiers import spark


def fails(reason):
    return pytest.mark.xfail(strict=True, raises=AssertionError, reason=reason)


def signals(source, entry, seed=1):
    return rl_reward.local_signals(1, "```t\n" + source + "```", entry, spec_seed=seed)


def tier(source, entry, seed=1):
    s = signals(source, entry, seed)
    assert s["tests"] == "pass", s                  # the problem's own examples do not show the fault
    return rl_reward.tier(s, rl_reward.CLEAN)


@pytest.fixture(scope="module")
def pool():
    return spec_experiment.pool("v5")


# ------------------------------------------------ which drawn inputs count (spec_check.shapes) --

SHORT_LISTS_ONLY = """t 1
task merge_sorted_list(a: seq, b: seq, c: seq) returns (r: seq)
  ensures r == (if len(a) <= 11 then sort(a + b + c) else mg(mg(a, b), c))
spec fun mg(x: seq, y: seq): seq
  decreases len(x) + len(y)
= if len(x) == 0 then y else if len(y) == 0 then x else if x[0] <= y[0] then [x[0]] + mg(x[1..len(x)], y) else [y[0]] + mg(x, y[1..len(y)])
{
  if len(a) <= 11 {
    r := sort(a + b + c);
  } else {
    r := mg(mg(a, b), c);
  }
}
"""


@fails("the statement says `sorted inputs`, so the problem's own unsorted examples are put in order")
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_a_program_wrong_on_unsorted_lists_fails_where_the_first_example_is_unsorted(pool, seed):
    # MBPP 108: all three lists of its first example are out of order, and its reference sorts them. This program sorts
    # only when the first list is short. It was paid 0.10 before pull request 106 and is paid 1.00 after it.
    first = [v for _k, v in pool[108]["points"][0]["args"]]
    if not all(v != sorted(v) for v in first):
        pytest.fail("the premise is gone: the first example is sorted")
    assert tier(SHORT_LISTS_ONLY, pool[108], seed) == "typed"


FIRST_IN_RANGE = """t 1
task find_Min(arr: seq, low: int, high: int) returns (r: int)
  requires 0 <= low and low <= high and high < len(arr)
  ensures r == arr[low]
{
  r := arr[low];
}
"""


@fails("a rotated draw is made only from an example that is itself out of order, and MBPP 225 has none")
def test_a_program_wrong_on_every_rotated_array_fails_where_the_statement_says_rotated(pool):
    # MBPP 225, "the minimum element in a sorted and rotated array": the first element is the minimum only when the array
    # is not rotated. The same program for 550 (the last element, for the maximum) fails its draws.
    assert tier(FIRST_IN_RANGE, pool[225]) == "typed"


# ------------------------------------------------------------ a contract that runs out of steps --

INC = {"fn": "inc", "rec": {"text": "Write a function to add one.", "code": "def inc(x):\n    return x + 1\n",
                            "test_list": ["assert inc(1) == 2", "assert inc(5) == 6", "assert inc(-3) == -2"]},
       "points": [{"args": [("int", v)], "expected": ("int", v + 1)} for v in (1, 5, -3)]}
SLOW = "spec fun slow(n: int): int\n  decreases n\n= if n <= 0 then 0 else slow(n - 1)\n"


def inc(*ensures):
    return ("t 1\ntask inc(x: int) returns (r: int)\n" + "".join(f"  ensures {e}\n" for e in ensures) + SLOW
            + "{\n  r := x + 1;\n}\n")


@fails("spec_ok reads exploit_unjudged as no exploit, so running out of steps raises 0.50 to 0.75")
def test_a_weak_contract_gains_nothing_by_running_out_of_steps():
    plain, slowly = (rl_reward.reward(signals(inc(e), INC), rl_reward.CLEAN) for e in
                     ("r == x + 1 or r == 0", "r == x + 1 or (r == 0 and slow(100000) >= 0)"))
    assert slowly <= plain


@fails("spec_check.holds judges the mutants; the other inputs' answers are still judged by the first clause alone")
def test_another_inputs_answer_is_rejected_by_a_later_clause_too():
    task = surface.parse(inc("r == x + 1 or slow(100000) >= 0", "r == x + 1"))
    r = spec_check.check_task(task, INC, 8, random.Random(1))
    if r["completeness"] != 1.0:
        pytest.fail(f"the premise is gone: the mutants are judged by the second clause: {r}")
    assert not r.get("cross_unjudged") and r.get("cross_completeness") == 1.0


@fails("spec_check.holds gives every clause a step budget of its own")
def test_judging_one_result_costs_one_step_budget(monkeypatch):
    # through local_signals on this machine: 14.9, 25.9 and 38.5 s for 1, 2 and 3 such clauses; before, 14.1 to 14.6 s
    used, real = [], interp.St
    monkeypatch.setattr(interp, "St", lambda *a, **kw: used.append(real(*a, **kw)) or used[-1])
    task = surface.parse(inc(*["r == x + 1 or slow(100000) >= 0"] * 6))
    monkeypatch.setattr(interp, "MAX_DEPTH", 10 ** 9)
    monkeypatch.setattr(interp, "MAX_STEPS", 400)
    assert spec_check.holds(task, {"x": 1, "r": 7}, interp.funs_of(task, task["body"])) is None
    assert sum(st.n for st in used) <= 2 * 400


# ------------------------------------------------------------------------- the Python hand-back --

@fails("a match arm takes its fields from the first datatype with a constructor of that name")
def test_two_datatypes_may_share_a_constructor_name_in_a_task_with_a_float():
    # check_wf asks for distinct names within one datatype only. Translated before pull request 105, refused after it.
    source = ("datatype A = P(v: int) | N\ndatatype B = P(w: seq) | M\nt 1\n"
              "task q(s: seq, x: float) returns (r: int)\n  ensures true\n"
              "{\n  r := case B.P(s) { P(k) => len(k) + k[0], M => 0 };\n}\n")
    try:
        text, name = to_python.translate(surface.parse(source))
    except to_python.Unsupported as why:
        raise AssertionError(f"refused: {why}") from None
    space: dict = {}
    exec(text, space)
    assert space[name]([4, 5], 0.5) == 6


@fails("_rounding_inputs are a few tenths, whatever the `requires` admits")
def test_the_check_does_not_agree_with_the_wrong_rounding_where_requires_excludes_the_tenths(monkeypatch):
    task = surface.parse("t 1\ntask q(x: float32) returns (r: float32)\n  requires float32(2) <= x and x <= float32(3)\n"
                         "  ensures true\n{\n  r := x * x;\n}\n")
    monkeypatch.setattr(to_python._Writer, "_is32", lambda self, e: False)
    text, name = to_python.translate(task)                      # every operation done in binary64
    assert not to_python.check(task, text, name)["agrees"]


# ------------------------------------------------------------------------------------- SPARK --

@pytest.mark.skipif(not spark.GNATPROVE, reason="gnatprove is not installed")
@fails("a counterexample in a function with no contract is set aside even when the task admits every input")
def test_spark_refutes_a_contract_with_no_value_at_an_input_the_task_admits(tmp_path):
    # No `requires`, so x = 1e30 is an input, and x * x has no finite binary32 value there. One gnatprove run judged by
    # both rules: `refuted` before pull request 105, `unproved` after it, for "an input the task need not pass".
    task = surface.parse("t 1\ntask f(x: float32) returns (r: int)\n  ensures g(x) == g(x)\n"
                         "spec fun g(a: float32): float32 = a * a\n{\n  r := 0;\n}\n")
    huge = {"x": interp.round_fraction(10 ** 30, "float32"), "r": 0}
    with pytest.raises(interp.Undef):
        interp.ev(task["ensures"][0], huge, interp.funs_of(task, task["body"]), interp.St())
    path = tmp_path / "f.ads"
    path.write_text(tlib.lower(task, "spark"))
    assert spark.verify(path).outcome == spark.Outcome.REFUTED
