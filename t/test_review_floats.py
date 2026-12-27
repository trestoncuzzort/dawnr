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
import py_sandbox  # noqa: E402
import surface  # noqa: E402
import to_python  # noqa: E402
from test_c_machine import pair, run, translate  # noqa: E402

needs_sandbox = pytest.mark.skipif(not py_sandbox.available(), reason="no sandbox for translated Python here")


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


@needs_sandbox
@pytest.mark.parametrize("source", CHECKED.values(), ids=CHECKED)
def test_the_check_agrees_with_a_right_float32_hand_back(source):
    task = surface.parse(source)
    report = to_python.check(task, *to_python.translate(task))
    assert report["agrees"] and report["inputs"] > 0, report


@needs_sandbox
@pytest.mark.parametrize("source", CHECKED.values(), ids=CHECKED)
def test_the_check_notices_float32_operations_done_in_binary64(source, monkeypatch):
    monkeypatch.setattr(to_python._Writer, "_is32", lambda self, e: False)
    task = surface.parse(source)
    text, name = to_python.translate(task)
    assert "round_fraction(Fraction(" not in text.split("def _t_core")[1].split("def _t_r32")[0]
    report = to_python.check(task, text, name)
    assert not report["agrees"] and report.get("first", "").startswith("assert q("), report


@needs_sandbox
def test_the_check_notices_an_int_rounded_to_binary32():
    task = surface.parse("t 1\ntask q(s: seq, y: float32) returns (r: seq)\n  ensures true\n{\n  r := [a + 0 for a in s];\n}\n")
    text, name = to_python.translate(task)
    assert to_python.check(task, text, name)["agrees"]
    wrong = text.replace("_t_f(a + 0)", "int(__import__('ctypes').c_float(a + 0).value)")
    assert wrong != text and not to_python.check(task, wrong, name)["agrees"]


# to_python.check where the task's own `requires` keeps the usual inputs out: the inputs are drawn inside what it states.
def _pair(source, monkeypatch):
    """check's reports on the right hand-back and on the one with every float32 operation done in binary64."""
    task = surface.parse(source)
    assert check_wf.check_wf(task) == []
    right = to_python.check(task, *to_python.translate(task))
    with monkeypatch.context() as m:
        m.setattr(to_python._Writer, "_is32", lambda self, e: False)
        text, name = to_python.translate(task)
    return right, to_python.check(task, text, name)


BOUNDED = {
    "between-round-numbers": ("x: float32", "float32(100) <= x and x <= float32(200)", "x * x"),
    "below-zero": ("x: float32", "x <= float32(-50)", "x * x"),
    "one-value": ("x: float32", "x == float32(4.1)", "x * x"),
    "a-length": ("s: seq<float32>", "len(s) == 5", "s[3] * s[4]"),
    "a-length-and-a-range": ("s: seq<float32>", "len(s) == 8 and (forall i in [0, len(s)) . float32(2) <= s[i] and "
                             "s[i] <= float32(3))", "s[6] * s[7]"),
    "a-range-each": ("x: float32, y: float32, z: float32", "float32(2) <= x and x <= float32(3) and float32(10) <= y and "
                     "y <= float32(20) and float32(50) <= z and z <= float32(60)", "x * y + z"),
}


@needs_sandbox
@pytest.mark.parametrize("case", BOUNDED.values(), ids=BOUNDED)
def test_the_check_reads_the_rounding_inside_the_bounds_requires_states(case, monkeypatch):
    params, requires, body = case
    right, wrong = _pair(f"t 1\ntask q({params}) returns (r: float32)\n  requires {requires}\n  ensures true\n"
                         f"{{\n  r := {body};\n}}\n", monkeypatch)
    assert right["agrees"], right
    assert not wrong["agrees"] and wrong.get("first", "").startswith("assert q("), wrong


@needs_sandbox
def test_the_check_says_when_no_input_told_the_sizes_apart(monkeypatch):
    # x == 2 admits one input, whose square is exact at both sizes: nothing is known of the rounding, in either text
    for report in _pair("t 1\ntask q(x: float32) returns (r: float32)\n  requires x == float32(2)\n  ensures true\n"
                        "{\n  r := x * x;\n}\n", monkeypatch):
        assert not report["agrees"] and report["abstained"] and "no input told the sizes apart" in report["why"], report


@needs_sandbox
@pytest.mark.parametrize("task_parts", [("  requires x + x <= float32(9)\n", "", "x"),
                                        ("", "spec fun g(a: float32): float32 = a * a\n", "x")], ids=["requires", "ensures"])
def test_a_float32_operation_the_body_never_does_does_not_withhold_the_hand_back(task_parts):
    requires, spec, body = task_parts
    task = surface.parse(f"t 1\ntask q(x: float32) returns (r: float32)\n{requires}  ensures true\n{spec}"
                         f"{{\n  r := {body};\n}}\n")
    assert to_python.check(task, *to_python.translate(task))["agrees"]


@needs_sandbox
def test_an_abstention_is_told_as_one_and_not_as_a_wrong_translation():
    import answer
    import prove
    task = surface.parse("t 1\ntask q(x: float32) returns (r: float32)\n  requires x == float32(2)\n  ensures true\n"
                         "{\n  r := x * x;\n}\n")
    for told in (prove.python_of(task, "q"), answer.python_of(task, {"fn": "q", "rec": {"test_list": []}})):
        assert told["source"] is None and "no input told the sizes apart" in told["why"], told


@needs_sandbox
def test_a_certificate_whose_python_is_abstained_on_is_undecided_and_not_failed(monkeypatch):
    # one made before check could abstain: it holds the Python, as `prove` then showed it
    import certificate
    import prove
    import spec_check

    def proved(tasks, jobs=2, **_kw):
        return {t["name"]: {k: "verified / refuted" for k in spec_check.KERNELS} for t in tasks}
    spec = ("t 1\ntask q(x: float32) returns (r: float32)\n  requires x == float32(2)\n  ensures r == x * x\n"
            "{\n  r := x * x;\n}\n")
    with monkeypatch.context() as m:
        m.setattr(to_python, "_sizes_not_told_apart", lambda *a: False)
        made = certificate.from_proof(prove.prove(prove.read_spec(spec), None, prover=proved))
        assert certificate.check(made, prover=proved)["verdict"] == certificate.REPRODUCED
    report = certificate.check(made, prover=proved)
    step = next(s for s in report["steps"] if s["what"] == "python")
    assert report["verdict"] == certificate.UNDECIDED and step["result"] == certificate.SKIPPED, report
    assert "no input told the sizes apart" in step["detail"]


# One constructor name in two datatypes, in a task with a float: a match arm reads the scrutinee's own.
TWO = "datatype A = P(v: int) | N\ndatatype B = P(w: seq) | M\n"


@pytest.mark.parametrize("body,want", [
    ("case A.P(n) { P(k) => case B.P(s) { P(j) => k * k + j[0], M => k }, N => 0 }", 13),
    ("(case A.P(n) { P(k) => k * k, N => 0 }) + (case B.P(s) { P(k) => k[0] + 1, M => 1 })", 14),
    ("case (if n > 0 then B.P(s) else B.M) { P(k) => k[0] + 1, M => 0 }", 5)], ids=["nested", "one-binder-name", "ite"])
def test_a_match_arm_reads_the_fields_of_the_scrutinees_own_datatype(body, want):
    source = TWO + f"t 1\ntask q(n: int, s: seq, x: float) returns (r: int)\n  ensures true\n{{\n  r := {body};\n}}\n"
    assert both(source, [3, [4], 0.5], [3, (4,), 0.5]) == (want, want)


# Each float32 operation the body reaches must be told apart on its own: the hand-back with that one alone in binary64.
def _float_task(params, requires, body, ret="float32", spec=""):
    task = surface.parse(f"t 1\ntask q({params}) returns (r: {ret})\n" + (f"  requires {requires}\n" if requires else "")
                         + f"  ensures true\n{spec}{{\n  {body}\n}}\n")
    assert check_wf.check_wf(task) == []
    return task


def _one_wide(task, monkeypatch):
    """[(operation, the hand-back with it alone in binary64)], by the writer's own type rule and not by `versions`."""
    real, out = to_python._Writer._is32, []
    for k in range(50):
        met = []

        def is32(self, e, k=k, met=met):
            if not real(self, e):
                return False
            met.append(e)
            return len(met) - 1 != k
        with monkeypatch.context() as m:
            m.setattr(to_python._Writer, "_is32", is32)
            text, _name = to_python.translate(task)
        if len(met) <= k:
            return out
        out.append((surface.pexpr(met[k]), text))
    raise AssertionError("more operations than expected")


SQUARE = "spec fun g(a: float32): float32 = a * a\n"
EACH = {                                                        # task, operations, whether the right one is shown
    "called-twice": (("x: float32", "", "r := g(x) + g(x + float32(0.3));", "float32", SQUARE), 3, True),
    "called-by-requires-too": (("x: float32", "g(x) <= float32(50)", "r := g(x);", "float32", SQUARE), 1, True),
    "comprehension": (("s: seq<float32>", "", "r := [a * a - a for a in s];", "seq<float32>"), 2, True),
    "lambda": (("s: seq<float32>", "", "r := fold((a, x) => a + x * x, float32(0), s);"), 2, True),
    "one-branch-each": (("x: float32, y: float32", "float32(2) <= x and x <= float32(3)",
                         "if y > float32(0) { r := x * x; } else { r := y * y; }"), 2, True),
    "comparison": (("x: float32, y: float32", "", "r := x * y > float32(1);", "bool"), 1, True),
    "root": (("x: float32", "", "r := sqrt(x * x);"), 2, True),
    "comparison-at-one-edge": (("x: float32", "x > float32(0)", "r := x * x > float32(5);", "bool"), 1, True),
    "function-shared-with-requires": (("x: float32", "x == float32(0.3) and g(x) == float32(0.0900000035762786865234375)",
                                       "r := max(g(x), float32(5));", "float32", SQUARE), 1, False),
    "halving": (("x: float32", "", "r := x / float32(2);"), 1, True),       # exact but for the subnormals
    "exact-in-one-branch": (("x: float32", "", "if x > float32(2.5) { r := x * x; } else { r := x + x; }"), 2, False),
    "loop-that-never-runs": (("x: float32, n: int", "n <= 0", "r := x; var i: int := 0; while i < n invariant 0 <= i "
                              "decreases n - i { r := r * x; i := i + 1; }"), 1, False),
}


@needs_sandbox
@pytest.mark.parametrize("parts,operations,shown", EACH.values(), ids=EACH)
def test_no_hand_back_with_one_operation_in_binary64_is_agreed_to(parts, operations, shown, monkeypatch):
    task = _float_task(*parts)
    right = to_python.check(task, *to_python.translate(task))
    assert right["agrees"] is shown and (shown or right["abstained"]), right
    wrong = _one_wide(task, monkeypatch)
    assert len(wrong) == operations
    for words, text in wrong:
        assert not to_python.check(task, text, "q")["agrees"], words


@needs_sandbox
def test_the_abstention_names_the_operation():
    task = _float_task("x: float32", "", "r := g(x) + float32(0.3);", spec="spec fun g(a: float32): float32 = a * float32(2)\n")
    why = to_python.check(task, *to_python.translate(task))["why"]
    assert why.endswith("give the same answers with `a * float32(2)` in `g` done in binary64"), why


@needs_sandbox
def test_a_cast_is_an_operation_and_an_exact_constant_is_none():
    def versions(*parts):
        out = []
        to_python.translate(_float_task(*parts), versions=out)
        return [words for _k, words in out]
    assert versions("y: float", "", "r := float32(y);") == ["`float32(y)`"]
    assert versions("x: float32", "", "r := x * float32(2);") == ["`x * float32(2)`"]
    assert versions("x: float32", "", "r := x * float32(-3);") == ["`x * float32(-3)`"]
    assert versions("x: float32", "", "r := x * float32(0.1);") == ["`float32(0.1)`", "`x * float32(0.1)`"]
    dropped = _float_task("y: float", "", "r := float(float32(y));", "float")
    text, name = to_python.translate(dropped)
    assert to_python.check(dropped, text, name)["agrees"] and "_t_r32(y)" in text
    assert not to_python.check(dropped, text.replace("_t_r32(y)", "y"), name)["agrees"]


@needs_sandbox
def test_past_a_number_of_operations_nothing_is_agreed(monkeypatch):
    task = _float_task("x: float32", "", "r := x * x * x;")
    assert to_python.check(task, *to_python.translate(task))["agrees"]
    monkeypatch.setattr(to_python, "MAX_VERSIONS", 1)
    report = to_python.check(task, *to_python.translate(task))
    assert not report["agrees"] and report["abstained"] and "it has 2 float32 operations" in report["why"], report


@needs_sandbox
def test_a_version_that_fails_with_every_operation_as_proved_tells_nothing(monkeypatch):
    # the switched text is deeper by a call at each operation: a comparison it cannot run at all is not a difference
    monkeypatch.setattr(to_python, "_ONE", to_python._ONE.replace("    if k in _t_wide:\n", "    raise ArithmeticError\n    if k in _t_wide:\n", 1))
    task = _float_task("x: float32", "", "r := x * x;")
    report = to_python.check(task, *to_python.translate(task))
    assert not report["agrees"] and report["abstained"], report


def test_the_drawn_inputs_are_admitted_different_and_the_same_every_time():
    task = _float_task("x: float32, s: seq<float32>, n: int", "x > float32(2) and len(s) <= n", "r := x * x;")
    names = [(p["name"], p["type"]) for p in task["params"]]
    first, again = (list(to_python._drawn_inputs(task, names)) for _ in range(2))
    assert first == again and len({repr(e) for e in first}) == len(first) > 100
    assert all(isinstance(e["x"], interp.F32) and e["x"] > 2 and len(e["s"]) <= e["n"] for e in first)
    assert max(e["x"] for e in first) > 1e30
