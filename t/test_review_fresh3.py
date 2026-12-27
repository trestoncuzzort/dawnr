"""What a third fresh review of issue 67 found in pull requests 110 and 112: the nearest case a fix does not cover, and
what a fix broke beside it. Each test states what must hold and is a strict expected failure until it does. None calls a
prover. `CLEAN` stands for a proof; asked by hand, Dafny gave one (`verified / refuted`) for WRONG_PAST_TEN. For the tasks of
two clauses it proved the program and did not refute the twin, so those tests ask the check of the contract, not the tier."""
import re

import pytest

import certificate
import interp
import prove
import rl_reward
import spec_check
import surface
import to_python


def fails(reason):
    return pytest.mark.xfail(strict=True, raises=AssertionError, reason=reason)


# ------------------------------------------------------------ a contract that runs out of steps --

INC = {"fn": "inc", "rec": {"text": "Write a function to add one.", "code": "def inc(x):\n    return x + 1\n",
                            "test_list": ["assert inc(1) == 2", "assert inc(5) == 6", "assert inc(-3) == -2"]},
       "points": [{"args": [("int", v)], "expected": ("int", v + 1)} for v in (1, 5, -3)]}
FUNS = "".join(f"spec fun {f}(n: int): int\n  decreases n\n= if n <= 0 then 0 else {f}(n - 1)\n" for f in ("slow", "steps", "more"))
RUNS_OUT = "slow(100000) == slow(100000)"                   # ends at Python's recursion limit, after about 4,000 steps
DEAR = "steps(400) == steps(400) and more(400) == more(400)"  # true, for more than the 3,000 steps left after that
TEN = "if x <= 10 {\n    r := x + 1;\n  } else {\n    r := 0;\n  }"
SAYS_TEN = "r == (if x <= 10 then x + 1 else 0)"


def inc(*ensures, body="r := x + 1;"):
    return ("t 1\ntask inc(x: int) returns (r: int)\n" + "".join(f"  ensures {e}\n" for e in ensures) + FUNS
            + "{\n  " + body + "\n}\n")


def tier(source, seed=1):
    s = rl_reward.local_signals(1, "```t\n" + source + "```", INC, spec_seed=seed)
    assert s["tests"] == "pass", s
    return rl_reward.tier(s, rl_reward.CLEAN)


WRONG_PAST_TEN = inc(f"(x <= 10 or {RUNS_OUT}) and {SAYS_TEN}", body=TEN)


@fails("larger inputs nobody could judge are not held against a contract while they are under half")
def test_a_program_wrong_on_every_larger_input_is_not_paid_in_full_because_its_contract_runs_out_there():
    # the same contract without the recursion is false at the solution's answer for 11, and gets `tests`
    if tier(inc(SAYS_TEN, body=TEN)) != "tests":
        pytest.fail("the premise is gone: the plain contract is not found false")
    assert tier(WRONG_PAST_TEN) != "proved"


def orders(first, last, body="r := x + 1;"):
    return [surface.parse(inc(*ensures, body=body)) for ensures in ((first, last), (last, first))]


@fails("a false clause of more than 3,000 steps is not judged after one that ended at the recursion limit")
def test_the_order_of_the_clauses_does_not_decide_whether_a_disagreement_is_found():
    dear_last, dear_first = (spec_check.larger_inputs(t, INC, 1, 10)["status"] for t in
                             orders(f"x <= 10 or {RUNS_OUT}", f"{DEAR} and {SAYS_TEN}", TEN))
    if dear_first != "disagrees":
        pytest.fail("the premise is gone: the false clause is not found where it stands first")
    assert dear_last == "disagrees"


@fails("the clauses after one that ran out share half of the steps it took, 3,000 here, and had a budget each before")
def test_the_order_of_the_clauses_does_not_leave_a_lazy_program_unjudged():
    # `exploit_unjudged` refuses the contract at the gate and, since reward version 11, costs it the reward of its proof
    dear_last, dear_first = (spec_check.exploit(t, INC) for t in orders(f"r == x + 1 or {RUNS_OUT}", f"{DEAR} and r == x + 1"))
    if "exploit_unjudged" in dear_first or dear_first["exploited_by"]:
        pytest.fail("the premise is gone: the contract is not admitted in the other order")
    assert "exploit_unjudged" not in dear_last


def holds_before_110(task, env, funs):
    """`spec_check.holds` at 7069c02d: a budget for each clause after one that ran out."""
    st, unjudged = interp.St(memo=True), False
    for clause in task.get("ensures", []):
        try:
            if interp.ev(clause, env, funs, st) is not True:
                return False
        except (interp.Undef, ZeroDivisionError):
            return False
        except Exception:                                       # noqa: BLE001
            st, unjudged = interp.St(memo=True), True
    return None if unjudged else True


@fails("the replay compares the recorded share with one that the new step rule can no longer measure")
def test_a_certificate_made_before_the_step_rule_changed_does_not_fail(monkeypatch):
    def proved(tasks, jobs=2, **_kw):
        return {t["name"]: {k: "verified / refuted" for k in spec_check.KERNELS} for t in tasks}
    spec, measure = inc(f"r == x + 1 or {RUNS_OUT}", f"{DEAR} and r == x + 1"), prove.pins_down
    monkeypatch.setattr(prove, "pins_down", lambda task: measure(task, 3))          # 3 inputs in place of 60, for the time
    with monkeypatch.context() as m:
        m.setattr(spec_check, "holds", holds_before_110)
        made = certificate.from_proof(prove.prove(prove.read_spec(spec), None, prover=proved))
        if certificate.check(made, prover=proved)["verdict"] != certificate.REPRODUCED:
            pytest.fail("the premise is gone: the certificate was not reproduced when it was made")
    report = certificate.check(made, prover=proved)
    assert report["verdict"] != certificate.FAILED, [s for s in report["steps"] if s["result"] == certificate.BAD]


# ------------------------------------------------------------------------- the Python hand-back --

ROUNDED = re.compile(r"_t_r32\(Fraction\((\w+)\) ([*+-]) Fraction\((\w+)\)\)")


def one_wide(task, which):
    """The hand-back with the body's float32 operation number `which` done in binary64 and the rest as proved."""
    text, name = to_python.translate(task)
    start = text.index("def _t_core")
    end = text.index("\n\n", start)
    found = list(ROUNDED.finditer(text, start, end))[which]
    return text[:found.start()] + "({} {} {})".format(*found.groups()) + text[found.end():], name


def answers(text, name, *args):
    space: dict = {}
    exec(text, space)                                           # noqa: S102 (the hand-back is ours)
    return space[name](*args)


def float_task(params, requires, body, ensures="true", spec=""):
    return surface.parse(f"t 1\ntask q({params}) returns (r: float32)\n" + (f"  requires {requires}\n" if requires else "")
                         + f"  ensures {ensures}\n{spec}{{\n  r := {body};\n}}\n")


@fails("the second run does the rounding of `requires` in binary64 too, and its refusals are read as the body's difference")
def test_the_rounding_of_requires_does_not_stand_for_the_bodys():
    # x == 2 alone is abstained on: 2 * 2 is exact at both sizes. The added clause is true at 2 and says nothing of the body
    alone, more = (float_task("x: float32", r, "x * x") for r in
                   ("x == float32(2)", "x + float32(0.1) == float32(2.1) and x == float32(2)"))
    if not to_python.check(alone, *to_python.translate(alone)).get("abstained"):
        pytest.fail("the premise is gone: x == 2 alone is not abstained on")
    assert not to_python.check(more, *one_wide(more, 0))["agrees"]


@fails("a body that calls any function is charged with the operations of every function")
def test_a_function_only_ensures_calls_does_not_withhold_the_hand_back():
    task = float_task("x: float32", "", "h(x)", "g(r) == g(x)",
                      "spec fun h(a: float32): float32 = a\nspec fun g(a: float32): float32 = a * a\n")
    assert to_python.check(task, *to_python.translate(task))["agrees"]


@pytest.mark.parametrize("params, requires, body, which, at", [
    ("x: float32", "abs(x) <= float32(0.5)", "x * x - x", 0, (-0.3656357526779175,)),
    ("x: float32, y: float32", "float32(2) <= x and x <= float32(3)", "(if y > float32(0) then x * x else y * y)", 1,
     (2.5, -6.001816272735596))], ids=["the-inner-of-two", "the-other-branch"])
@fails("only a version with every float32 operation in binary64 is tried")
def test_the_check_does_not_agree_where_one_operation_of_several_is_rounded_wrongly(params, requires, body, which, at):
    task = float_task(params, requires, body)
    wrong, name = one_wide(task, which)
    if answers(wrong, name, *at) == answers(*to_python.translate(task), *at):
        pytest.fail("the premise is gone: the two versions answer alike")
    assert not to_python.check(task, wrong, name)["agrees"]


@fails("a result whose parts are a list and a tuple at one depth is refused, also where the function passes it through")
def test_a_pair_of_a_sequence_and_a_pair_is_handed_back_as_before():
    # 5615d35c: translated until then, and `check` agreed on 24 inputs
    task = surface.parse("t 1\ntask q(x: ((int, int), seq)) returns (r: (seq, (int, int)))\n  ensures true\n"
                         "{\n  r := (x.1, x.0);\n}\n")
    try:
        text, name = to_python.translate(task)
    except to_python.Unsupported as why:
        raise AssertionError(f"refused: {why}") from None
    assert answers(text, name, ((1, 2), [3])) == ([3], (1, 2)) and to_python.check(task, text, name)["agrees"]
