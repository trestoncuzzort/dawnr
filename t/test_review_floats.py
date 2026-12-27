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
    exec(compile(text, "<hand-back>", "exec", dont_inherit=True), space)      # without this file's __future__ import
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


@pytest.mark.parametrize("case", SCOPES.values(), ids=SCOPES)
def test_a_bound_variable_does_not_take_the_type_of_another_scope(case):
    seq, other, body, value = case
    agrees(f"t 1\ntask q(s: {seq}) returns (r: {seq})\n  ensures true\nspec fun g(a: {other}): {other} = a\n"
           f"{{\n  r := [{body} for a in s];\n}}\n", [list(value)], [value])


def test_a_task_that_only_passes_a_float32_through_still_checks_its_argument():
    source = "t 1\ntask q(x: float32) returns (r: float32)\n  ensures true\n{\n  r := x;\n}\n"
    assert both(source, [TENTHS[0]], [TENTHS[0]]) == (TENTHS[0], TENTHS[0])
    with pytest.raises(TypeError, match="binary32"):
        both(source, [0.1], [TENTHS[0]])


def test_a_float32_result_with_no_float32_operation_loads():
    source = "t 1\ntask q(n: int) returns (r: float32)\n  ensures true\n{\n  r := float32(0.7);\n}\n"
    assert both(source, [1], [1]) == (TENTHS[2], TENTHS[2])


# Shapes whose element or local type is read through another construct: each has a value, not a refusal.
TYPED = {
    "nested-sequence": ("t 1\ntask q(s: seq<seq<float32>>) returns (r: seq<float32>)\n  ensures true\n"
                        "{\n  r := [fold((a, x) => a + x, float32(0), row) for row in s];\n}\n", [[TENTHS]], [(TENTHS,)]),
    "set-quantifier": ("t 1\ntask q(s: seq<float32>) returns (r: bool)\n  ensures true\n"
                       "{\n  r := forall x in toset(s) . float(x * x) == float(float32(0.7) * float32(0.7));\n}\n",
                       [[TENTHS[2]]], [(TENTHS[2],)]),
    "root-of-a-map-value": ("t 1\ntask q(m: map<int, float32>) returns (r: float32)\n  requires 1 in m\n  ensures true\n"
                            "{\n  r := sqrt(m[1]);\n}\n", [{1: TENTHS[0]}], [interp.MapV.of([(1, TENTHS[0])])]),
    "pair-of-both-sizes": ("t 1\ntask q(s: seq<(float32, float)>) returns (r: seq<(float32, float)>)\n  ensures true\n"
                           "{\n  r := [(p.0 * p.0, p.1 * p.1) for p in s];\n}\n",
                           [((TENTHS[0], 0.1),)], [(interp.Pair(TENTHS[0], 0.1),)]),
    "one-name-in-two-branches": ("t 1\ntask q(x: float32, y: float) returns (r: float)\n  ensures true\n"
                                 "{\n  if y > float(1) { var a: float32 := x; r := float(a * a); }\n"
                                 "  else { var a: float := y; r := a * a; }\n}\n", [TENTHS[0], 0.1], [TENTHS[0], 0.1]),
    "a-field-beside-a-float32": ("datatype D = Some(k: int) | Nothing\nt 1\n"
                                 "task q(n: int, x: float32) returns (r: int)\n  ensures true\n"
                                 "{\n  r := case D.Some(n) { Some(k) => k * 3, Nothing => 0 };\n}\n",
                                 [16777217, TENTHS[0]], [16777217, TENTHS[0]]),
}


@pytest.mark.parametrize("case", TYPED.values(), ids=TYPED)
def test_a_type_read_through_another_construct_gives_the_value(case):
    got, want = both(*case)
    plain = lambda v: (v.a, v.b) if isinstance(v, interp.Pair) else tuple(map(plain, v)) if isinstance(v, (tuple, list)) else v
    assert got is not None and plain(got) == plain(want)


# to_python.check, the hand-back's own comparison with t, on the same tasks.
CHECKED = {**{k: ELEMENTS[k][0] for k in ELEMENTS}, "nested-sequence": TYPED["nested-sequence"][0],
           "root-of-a-map-value": TYPED["root-of-a-map-value"][0],
           "float32-result": "t 1\ntask q(x: float32) returns (r: float32)\n  ensures true\n{\n  r := -x * abs(-x);\n}\n"}


@pytest.mark.parametrize("source", CHECKED.values(), ids=CHECKED)
def test_the_check_agrees_with_a_right_float32_hand_back(source):
    task = surface.parse(source)
    report = to_python.check(task, *to_python.translate(task))
    assert report["agrees"] and report["inputs"] > 0, report


@pytest.mark.parametrize("source", CHECKED.values(), ids=CHECKED)
def test_the_check_notices_float32_operations_done_in_binary64(source, monkeypatch):
    monkeypatch.setattr(to_python._Writer, "_is32", lambda self, e: False)
    task = surface.parse(source)
    text, name = to_python.translate(task)
    assert "round_fraction(Fraction(" not in text.split("def _t_core")[1].split("def _t_r32")[0]
    report = to_python.check(task, text, name)
    assert not report["agrees"] and report.get("first", "").startswith("assert q("), report


def test_the_check_notices_an_int_rounded_to_binary32():
    task = surface.parse("t 1\ntask q(s: seq, y: float32) returns (r: seq)\n  ensures true\n{\n  r := [a + 0 for a in s];\n}\n")
    text, name = to_python.translate(task)
    assert to_python.check(task, text, name)["agrees"]
    wrong = text.replace("_t_f(a + 0)", "int(__import__('ctypes').c_float(a + 0).value)")
    assert wrong != text and not to_python.check(task, wrong, name)["agrees"]
