"""The second review of the floats: each test states what is right and fails on the code it was written against.

A test passes when the wrong answer is gone, by the right value or by a refusal."""
from __future__ import annotations

import sys
from fractions import Fraction
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import c_machine  # noqa: E402
import check_wf  # noqa: E402
import interp  # noqa: E402
import surface  # noqa: E402
import to_python  # noqa: E402
from test_c_machine import pair, run, translate  # noqa: E402


def f32(v):
    return interp.round_fraction(Fraction(v), "float32")


TENTHS = (f32(Fraction(1, 10)), f32(Fraction(2, 10)), f32(Fraction(7, 10)))


def both(source, python_args, t_args):
    """(the hand-back's value, t's value) for one call; the first is None when the hand-back refuses the task."""
    task = surface.parse(source)
    assert check_wf.check_wf(task) == []
    ret = task["returns"][0]["name"]
    env = {p["name"]: v for p, v in zip(task["params"], t_args)}
    env[ret] = None
    interp.exec_body(task["body"], env, interp.funs_of(task, task["body"]), interp.St())
    try:
        text, name = to_python.translate(task)
    except to_python.Unsupported:
        return None, env[ret]
    space: dict = {}
    exec(compile(text, "<hand-back>", "exec"), space)
    return space[name](*python_args), env[ret]


def agrees(source, python_args, t_args):
    got, want = both(source, python_args, t_args)
    assert got is None or (tuple(got) == want if isinstance(want, tuple) else got == want), (got, want)


ELEMENTS = {
    "fold": ("t 1\ntask q(s: seq<float32>) returns (r: float)\n  ensures true\n"
             "{\n  r := float(fold((a, x) => a + x, float32(0), s));\n}\n", [list(TENTHS)], [TENTHS]),
    "comprehension": ("t 1\ntask q(s: seq<float32>) returns (r: seq<float>)\n  ensures true\n"
                      "{\n  r := [float(x * x) for x in s];\n}\n", [list(TENTHS)], [TENTHS]),
    "map": ("t 1\ntask q(m: map<int, float32>) returns (r: float)\n  requires 1 in m\n  ensures true\n"
            "{\n  r := float(m[1] * m[1]);\n}\n", [{1: TENTHS[2]}], [interp.MapV.of([(1, TENTHS[2])])]),
}


@pytest.mark.xfail(strict=True, reason="the hand-back computes on float32 elements in binary64 when no name is float32")
@pytest.mark.parametrize("case", ELEMENTS.values(), ids=ELEMENTS)
def test_an_operation_on_float32_elements_rounds_to_binary32(case):
    agrees(*case)


@pytest.mark.parametrize("params", ["s: seq<float32>", "s: seq<float32>, y: float32"], ids=["no-name", "a-float32-name"])
def test_the_square_root_of_a_float32_element_rounds_to_binary32(params):
    source = f"t 1\ntask q({params}) returns (r: seq<float32>)\n  ensures true\n{{\n  r := [sqrt(x) for x in s];\n}}\n"
    more = [TENTHS[0]] if "y" in params else []
    agrees(source, [list(TENTHS), *more], [TENTHS, *more])


SCOPES = {
    "int-as-float32": ("seq", "float32", "a + 0", (16777217,)),
    "float-as-float32": ("seq<float>", "float32", "a * a", (0.1,)),
    "float32-as-float": ("seq<float32>", "float", "a * a", TENTHS),
}


@pytest.mark.xfail(strict=True, reason="the hand-back types a comprehension's variable by a spec function's parameter")
@pytest.mark.parametrize("case", SCOPES.values(), ids=SCOPES)
def test_a_bound_variable_does_not_take_the_type_of_another_scope(case):
    seq, other, body, value = case
    agrees(f"t 1\ntask q(s: {seq}) returns (r: {seq})\n  ensures true\nspec fun g(a: {other}): {other} = a\n"
           f"{{\n  r := [{body} for a in s];\n}}\n", [list(value)], [value])
