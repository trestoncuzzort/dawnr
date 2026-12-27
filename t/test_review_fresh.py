"""What a fresh review of the two fix waves of issue 67 (pull requests 102 and 104) found: the nearest case each fix does
not cover, and what a fix broke beside it. Each test states what must hold and is a strict expected failure until it
does. No prover runs here; where a prover's answer was measured, the test's comment says it."""
import json
import re

import pytest

import c_machine
import funnel
import prove
import rl_reward
import spec_check
import spec_gate
import surface
import tlib
from test_c_machine import pair, translate
from test_review_cm2 import COUNTS
from test_review_grading import (ACCEPTS_ANY_POSITIVE, CUBE, CUBE_TABLE, INC, Second, answer_set, reply, run_main,
                                 signals)
from test_rl_reward import ENTRY

typed_values = rl_reward.typed_values


def fails(reason):
    return pytest.mark.xfail(strict=True, raises=AssertionError, reason=reason)


# --------------------------------------------- a contract that runs out of steps on a wrong answer --

ZERO_TOO = "  ensures r == x + 1 or r == 0"
ZERO_TOO_SLOWLY = ("  ensures r == x + 1 or (r == 0 and slow(100000) >= 0)\n"
                   "spec fun slow(n: int): int\n  decreases n\n= if n <= 0 then 0 else slow(n - 1)")


def test_a_contract_the_constant_zero_satisfies_is_exploited():
    s = signals(reply(ZERO_TOO, "r := x + 1;", "inc"), ENTRY)
    assert s["exploit"] == "constant zero" and rl_reward.tier(s, rl_reward.CLEAN) == "tests"


@fails("spec_check.exploit reads a lazy program it had no steps to judge as one the contract rejects")
def test_a_lazy_program_that_could_not_be_judged_is_not_read_as_rejected():
    # the same contract at a cost; Dafny 4 reads `verified / refuted` for it, so the answer is paid 1.00
    s = signals(reply(ZERO_TOO_SLOWLY, "r := x + 1;", "inc"), ENTRY)
    assert rl_reward.tier(s, rl_reward.CLEAN) != "proved"


@fails("prove.pins_down counts a wrong result it had no steps to judge as rejected")
def test_prove_does_not_count_an_unjudged_wrong_result_as_rejected():
    task = surface.parse(rl_reward.se.find_block(reply(ACCEPTS_ANY_POSITIVE, "r := x + 1;", "inc")))
    said = prove.pins_down(task)                # true of every positive result; said to reject 632 of 632
    assert said["completeness"] is None or said["completeness"] < prove.WEAK


@fails("complete() is None for two reasons now, and this reader of it knows one")
def test_no_wrong_answer_judged_is_not_said_where_some_were():
    # debug_rows.spec_message tells the model "No wrong answer could be judged against it" on this
    judged = {"status": "agrees", "completeness": 1.0, "mutants_rejected": 90, "mutants_accepted": 0,
              "mutants_unjudged": 100}
    assert not spec_check.no_wrong_answer_judged(judged)


# ------------------------------------------------------- a second program that has no answer --

TABLE = {i: i ** 3 for i in range(11)}


def hangs(x):
    if x in TABLE:
        return TABLE[x]
    raise spec_check.Timeout                     # what spec_gate.python_oracle raises for a call that does not end


@fails("only a second program that raises is counted: one that returns None, or does not end, is not")
@pytest.mark.parametrize("program", [TABLE.get, hangs], ids=["returns None", "does not end"])
def test_a_table_program_with_no_answer_does_not_pass_the_gate(program):
    # `def cube(x): return T.get(x)`, or `if x in T: return T[x]`, passes in the real sandbox too
    v = spec_gate.judge(CUBE_TABLE, CUBE, "", subject=Second(program))
    assert not v["passes"], v["larger"]


# ------------------------------------------------------------ a right program on the new draws --

ROTATED = {"fn": "find_Max", "rec": {"code": """def find_Max(arr, low, high):
    if high < low:
        return arr[0]
    if high == low:
        return arr[low]
    mid = low + (high - low) // 2
    if mid < high and arr[mid + 1] < arr[mid]:
        return arr[mid]
    if mid > low and arr[mid] < arr[mid - 1]:
        return arr[mid - 1]
    if arr[low] > arr[mid]:
        return find_Max(arr, low, mid - 1)
    return find_Max(arr, mid + 1, high)
"""}, "points": [{"args": [("seq", s), ("int", 0), ("int", len(s) - 1)], "expected": ("int", max(s))}
                 for s in ([2, 3, 5, 6, 9], [3, 4, 5, 2, 1], [1, 2, 3])]}
MAXIMUM = """```t
t 1
task mbpp_550__find_Max(s: seq, lo: int, hi: int) returns (r: int)
  requires 0 <= lo and lo <= hi and hi < len(s)
  ensures forall i in [lo, hi + 1) . r >= s[i]
  ensures exists i in [lo, hi + 1) . r == s[i]
{
  r := s[lo];
  var i: int := lo + 1;
  while i <= hi
    invariant lo < i and i <= hi + 1
    invariant forall j in [lo, i) . r >= s[j]
    invariant exists j in [lo, i) . r == s[j]
    decreases hi + 1 - i
  {
    if s[i] > r { r := s[i]; }
    i := i + 1;
  }
}
```"""


@fails("the draws shaped like the later examples leave the problem's domain, where the reference is wrong")
def test_a_right_program_is_not_failed_by_the_draws_shaped_like_later_examples():
    # MBPP 550, the maximum of a sorted and rotated array: the first example is sorted and its draws stay sorted, the
    # second is rotated and its draws are in no order, where the reference's binary search is wrong. 0.50 became 0.10
    s = signals(MAXIMUM, ROTATED)
    assert s["tests"] == "pass"
    witness = s["drawn"].get("witness")
    if witness:
        array, low, high = witness["args"]
        assert witness["expected"] == max(array[low:high + 1]), witness          # the reference is what is wrong
    assert s["drawn"]["status"] == "pass"


# --------------------------------------------------------------------------- stored witnesses --

def task_of(params, ensures, result):
    return surface.parse(f"t 1\ntask mbpp_1__f({params}) returns (r: int)\n  ensures {ensures}\n{{\n  r := {result};\n}}\n")


def entry_of(code, values, answer):
    return {"fn": "f", "rec": {"code": code}, "points": typed_values.settle(
        [{"args": [(typed_values.PENDING, v)], "expected": ("int", answer(v)),
          "raw": {"args": [v], "expected": answer(v)}} for v in values])}


NAME = "arm/mbpp_1__f"


@fails("the verdict that a counterexample cannot be replayed holds no counterexample, so the next run forgets it")
def test_a_counterexample_that_cannot_be_replayed_is_not_forgotten_one_run_later(tmp_path):
    answer_set(tmp_path, task_of("m: map<int, int>", "r == card(m)", "card(m)"))
    first = entry_of("def f(m):\n    return len(m) + 1\n", [{1: 2}], lambda m: len(m) + 1)
    other = entry_of("def f(m):\n    return len(m)\n", [{1: 2}], len)
    said = [run_main(tmp_path, {1: e})["results"][NAME]["status"] for e in (first, other, other)]
    assert said[:2] == ["disagrees", "an earlier counterexample cannot be replayed"], said
    if said[2] == "agrees":
        raise AssertionError(said)


@fails("JSON gives a tuple back as a list; it is not named as omitted, and the reference refuses the list")
def test_a_counterexample_with_a_tuple_is_replayed_as_a_tuple(tmp_path):
    answer_set(tmp_path, task_of("p: (int, int)", "r == p.0 + p.1", "p.0 + p.1"))
    values = [(100, 200), (30, 7)]
    code = "def f(p):\n    return (p + (0,))[0] + p[1] + (%s)\n"
    first = run_main(tmp_path, {1: entry_of(code % "p[0] not in (100, 30)", values, sum)})["results"][NAME]
    assert first["status"] == "disagrees"
    witness = tuple(first["args"][0])
    # another reference, false at that same input; the new draws do not meet it
    again = run_main(tmp_path, {1: entry_of(code % f"p == {witness}", values, sum)}, "--seed", "2")["results"][NAME]
    assert again["status"] != "agrees", (witness, again)


@fails("funnel.py, yield.py, constrained_compare.py, coverage_corpus.py and multiplier.py still take the prefix")
def test_a_proof_the_prover_did_not_repeat_is_not_counted_clean_elsewhere(tmp_path):
    folder = answer_set(tmp_path, INC, cell="verified / refuted (FLAKED)")
    (folder / "extract.json").write_text(json.dumps({"1": {"name": INC["name"], "stage": "task"}}))
    assert funnel.funnel(folder)["clean"] == 0


# -------------------------------------------------------------------------- the C translator --

BODY = "{ return s[0] == 113 ? 100 : 200; }"
KEEP = "\nunsigned long (*volatile keep)(const char *) = strlen;"
OWN = {
    "parentheses": f"static unsigned long (strlen)(const char *s) {BODY}",
    "typeof": f"static __typeof__(sizeof 0) strlen(const char *s) {BODY}",
    "old style": f"static unsigned long strlen(s) const char *s; {BODY}",
    "alias": f"static unsigned long own(const char *s) {BODY}\n"
             'static unsigned long strlen(const char *s) __attribute__((alias("own")));',
}


@fails("has_body knows only the definitions the reader read, and these are skipped")
@pytest.mark.parametrize("spelling", OWN)
def test_the_files_own_strlen_is_seen_in_each_spelling(spelling):
    # gcc 13.3 -O2: f("abc", 4) is 201 with the first, the second and the last; the translation says 3
    try:
        translate(*pair(COUNTS.replace("STRLEN", OWN[spelling] + KEEP)))
    except c_machine.Refused as r:
        assert r.reason == "builtin-name", r
        return
    raise AssertionError("translated")


# ------------------------------------------------------------------------------ the t_ names --

@fails("like_invented looks for `t_` as it is spelled, and Ada reads T_K and t_k as one name")
def test_a_variable_named_like_a_name_of_the_spark_lowering_in_capitals_is_renamed():
    # gnatprove: `verified` with the variable named c, `timeout` with T_K; the contract is true
    task = surface.parse("""t 1
task f(s: seq, T_K: int) returns (r: seq)
  requires 0 <= T_K and T_K <= 9 and len(s) <= 9
  requires forall i in [0, len(s)) . 0 <= s[i] and s[i] <= 9
  ensures len(r) == len(s)
  ensures forall i in [0, len(s)) . r[i] == s[i] + T_K
{
  r := [x + T_K for x in s];
}
""")
    assert not tlib.check_task(task)
    text = tlib.lower(task, "spark")
    assert "for all T_K in" in text
    assert not re.search(r"(?i)\bt_k : Big_Integer", text)      # a parameter the binder above hides


@fails("like_invented leaves `t_` before a reserved word alone, since no lowering may make it; Lean's makes t_sort")
def test_a_variable_named_like_leans_sort_is_renamed():
    # `sort` is reserved for Lean, so t_sort is kept: Lean says "Function expected at t_sort" for this true contract
    task = surface.parse("t 1\ntask f(t_sort: seq) returns (r: seq)\n  ensures r == sort(t_sort)\n"
                         "{\n  r := sort(t_sort);\n}\n")
    assert not tlib.check_task(task)
    text = tlib.lower(task, "lean")
    assert "def t_sort : List Int" in text
    assert "(t_sort t_sort)" not in text
