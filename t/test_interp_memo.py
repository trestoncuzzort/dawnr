"""t/test_interp_memo.py: St(memo=True), the interpreter remembering what a spec function gave.

    python3 -m pytest t/test_interp_memo.py

A spec function has no state, so the same arguments give the same value, and remembering it can only turn "ran out of
steps" into an answer. It must never change an answer, and it is off unless asked for: the recorded results were made
without it."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import interp
import surface

FIB = """t 1
gate recursion
task f(n: int) returns (r: int)
  requires n >= 0
  ensures r == fib(n)
spec fun fib(n: int): int
  decreases n
= if n <= 1 then 1 else fib(n - 1) + fib(n - 2)
{
}
"""


def value(source: str, expr: str, memo: bool, env: dict | None = None, **kw):
    """(the value of an expression over the task's spec functions, the steps it took)."""
    task, st = surface.parse(source), interp.St(memo=memo, **kw)
    return interp.ev(surface.parse_expr(expr), dict(env or {}), interp.funs_of(task, []), st), st.n


def test_a_spec_function_that_repeats_its_calls_gets_an_answer():
    with pytest.raises(interp.Budget):
        value(FIB, "fib(20)", memo=False)
    got, steps = value(FIB, "fib(20)", memo=True)
    assert got == 10946 and steps < 1000
    assert value(FIB, "fib(60)", memo=True)[0] == 2504730781961


def test_it_is_off_unless_asked_for_and_then_takes_the_steps_it_always_took():
    task = surface.parse(FIB)
    st = interp.St()
    assert interp.ev(surface.parse_expr("fib(10)"), {}, interp.funs_of(task, []), st) == 89
    assert st.n == value(FIB, "fib(10)", memo=False)[1] > value(FIB, "fib(10)", memo=True)[1]


def test_small_values_are_the_same_either_way():
    for n in range(16):
        assert value(FIB, f"fib({n})", memo=True)[0] == value(FIB, f"fib({n})", memo=False)[0]


TWO = """t 1
gate recursion
task f(s: seq, n: int) returns (r: int)
  ensures r == 0
spec fun g(s: seq, n: int): int
  decreases n
= if n <= 0 then 0 else s[n - 1] + g(s, n - 1)
spec fun h(s: seq, n: int): int
  decreases n
= if n <= 0 then 1 else s[n - 1] * h(s, n - 1)
spec fun b(x: bool): int
= if x then 5 else 7
spec fun i(x: int): int
= x + 10
{
}
"""


def test_the_function_and_every_argument_are_told_apart():
    env = {"s": (2, 3, 4), "u": (2, 3, 5)}
    expr = "g(s, 3) * 1000000 + g(u, 3) * 10000 + h(s, 3) * 100 + g(s, 2)"
    assert value(TWO, expr, memo=True, env=env)[0] == value(TWO, expr, memo=False, env=env)[0] == 9102405


def test_true_is_not_one():
    """True == 1 in Python and they hash alike; a spec function of each must not answer for the other."""
    assert value(TWO, "b(true) * 100 + i(1)", memo=True)[0] == 511


def test_no_value_is_no_value_every_time():
    """An undefined call is not remembered as anything."""
    for _ in range(2):
        with pytest.raises(interp.Undef):
            value(TWO, "g(s, 4)", memo=True, env={"s": (1,)})


def test_a_function_that_never_ends_still_gets_no_answer():
    endless = FIB.replace("if n <= 1 then 1 else fib(n - 1) + fib(n - 2)", "fib(n + 1)")
    with pytest.raises((interp.Budget, RecursionError)):
        value(endless, "fib(0)", memo=True)


def test_checking_the_measures_looks_at_every_call():
    """harness.real_witness wants the call that breaks a `decreases`; a remembered answer would hide it."""
    broken = FIB.replace("fib(n - 1) + fib(n - 2)", "fib(n - 1) + fib(n)")
    with pytest.raises(interp.MeasureViolation):
        value(broken, "fib(3)", memo=True, check_measures=True)
    assert value(FIB, "fib(10)", memo=True, check_measures=True)[1] == value(FIB, "fib(10)", memo=False, check_measures=True)[1]
