#!/usr/bin/env python3
"""test_floats.py: SPEC.md "Floats (v1)", IEEE-754 binary64, and "Floats (v1): binary32": the notation, the typing, the
interpreter's rounding and definedness, the twins, the hand-back, and the two lowerings' text and refusals. Standard
library only, no kernel runs."""
from __future__ import annotations

import math
import random
import sys
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import check_wf  # noqa: E402
import harness  # noqa: E402
import interp  # noqa: E402
import surface  # noqa: E402
import tasks_io  # noqa: E402
import tlib  # noqa: E402
import to_python  # noqa: E402

CHECKS = 0


def ok(cond, what):
    global CHECKS
    CHECKS += 1
    if not cond:
        print("FAIL:", what)
        sys.exit(1)


def task_of(params: str, ret: str, body: str, ensures: str = "true") -> dict:
    return surface.parse(f"t 1\ntask fl({params}) returns (r: {ret})\n  ensures {ensures}\n{{\n  {body}\n}}\n")


def ev(text: str, env: dict, params: str = "x: float, y: float", ret: str = "float"):
    t = task_of(params, ret, f"r := {text};")
    errs = check_wf.check_wf(t)
    ok(errs == [], f"{text} is well-typed: {errs}")
    # a value enters the interpreter at its declared size, as the ladders and the readers put it there
    decl = {p["name"]: p["type"] for p in t["params"]}
    env = {k: interp.as_declared(v, decl.get(k)) for k, v in env.items()}
    return interp.ev(t["body"][0]["assign"][1], env, {}, interp.St())


def test_notation_and_typing():
    t = tasks_io.load_task(str(HERE / "tasks" / "sat_scale.t"))
    ok(check_wf.check_wf(t) == [] and surface.parse(surface.print_task(t)) == t, "sat_scale: well-formed, round trip")
    ok(t["params"][0] == {"name": "x", "type": "float"}, "the float type")
    for body, rule in (("r := x + 1;", "arith-int"), ("r := sqrt(1);", "float-conv"),
                       ("r := float(true);", "float-conv")):
        errs = check_wf.check_wf(task_of("x: float", "float", body))
        ok(any(check_wf.RULES[rule] in e for e in errs), f"{body}: {rule}, {errs}")
    ok(check_wf.check_wf(task_of("x: float", "real", "r := real(x) * 2.0;")) == [], "real(f) is a real")


def test_rounding_and_definedness():
    ok(ev("x + y", {"x": 0.1, "y": 0.2}) == 0.1 + 0.2 != 0.3, "binary64 rounding, not exact arithmetic")
    ok(ev("float(0.1)", {}) == 0.1, "a real literal rounded to nearest")
    ok(ev("float(9007199254740993)", {}) == 9007199254740992.0, "an int rounded to nearest, ties to even")
    ok(ev("sqrt(x)", {"x": 2.0}) == math.sqrt(2.0), "a correctly rounded square root")
    ok(interp.ev(task_of("x: float", "real", "r := real(x);")["body"][0]["assign"][1], {"x": 0.1}, {}, interp.St())
       == Fraction(0.1), "real(f) is the double's exact value")
    for text, env in (("x * y", {"x": 1e308, "y": 10.0}), ("x / y", {"x": 1.0, "y": 0.0}),
                      ("sqrt(x)", {"x": -1.0, "y": 0.0}), ("x - y", {"x": -1e308, "y": 1e308})):
        try:
            ev(text, env)
            ok(False, f"{text} at {env} has no value")
        except interp.Undef:
            ok(True, f"{text} at {env} has no value")
    ok(ev("x", {"x": -0.0, "y": 0.0}) == 0.0, "-0.0 equals 0.0")


def test_twins_and_hand_back():
    t = tasks_io.load_task(str(HERE / "tasks" / "sat_scale.t"))
    tw, op, w = harness.twin_for(t)
    ok(tw is not None and w.get("_ens") is True and isinstance(w["_twin"], float), f"a twin with a float witness: {w}")
    src, fn = to_python.translate(t)
    ok("_t_f(x * k)" in src, "float arithmetic checked for finiteness")
    r = to_python.check(t, src, fn)
    ok(r["agrees"], f"the hand-back agrees with t: {r}")
    t2 = task_of("x: float, y: float", "float", "r := x * y;")
    src2, fn2 = to_python.translate(t2)
    ns: dict = {}
    exec(compile(src2, "<hand-back>", "exec"), ns)
    try:
        ns[fn2](1e308, 10.0)
        ok(False, "an overflow raises")
    except ArithmeticError:
        ok(True, "an overflow raises")


def test_spark():
    # Long_Float, the literals as their exact decimal values, the rest refused by name
    src = tlib.lower(tasks_io.load_task(str(HERE / "tasks" / "sat_scale.t")), "spark")
    ok("function F (X : Long_Float; K : Long_Float; Lim : Long_Float) return Long_Float" in src, "Long_Float")
    ok("Long_Float'(1.000E3)" in src and "Long_Float'(0.0E0)" in src, "exact literals")
    import lower_spark
    ok(lower_spark._float_lit(0.1) == "Long_Float'(1.000000000000000055511151231257827021181583404541015625E-1)",
       "0.1 as the double it is")
    for body in ("r := sqrt(x);", "r := float(n);"):
        try:
            tlib.lower(task_of("x: float, n: int", "float", body), "spark")
            ok(False, f"{body} refuses")
        except NotImplementedError as e:
            ok("not lowered yet" in str(e) and "Floats" in str(e), f"{body} refuses by name: {e}")


def test_framac():
    # C doubles; ACSL's arithmetic is exact, so a t float operation is the rounded cast
    src = tlib.lower(tasks_io.load_task(str(HERE / "tasks" / "sat_scale.t")), "framac")
    ok("double sat_scale_t(double x, double k, double lim)" in src and "requires \\is_finite(x);" in src,
       "double parameters, each finite")
    ok("((double)(x * k))" in src and "/*@ assert \\is_finite(((double)(x * k))); */" in src,
       "the rounding explicit in ACSL, finiteness asserted before the C operation")
    ok("1.000e3" in src, "a literal as its exact decimal value")
    cert = tlib.lower(tasks_io.load_task(str(HERE / "tasks" / "deadband.t")), "framac", twin_body=True)
    ok("double x = 1.0e0;" in cert, "a float witness declared exactly")


def test_kernels_refuse_by_name():
    t = tasks_io.load_task(str(HERE / "tasks" / "sat_scale.t"))
    for k in ("dafny", "verus", "lean", "rocq", "fstar"):
        try:
            tlib.lower(t, k)
            ok(False, f"{k} refuses")
        except NotImplementedError as e:
            ok("floats are not lowered yet" in str(e), f"{k} refuses by name: {e}")


# float32: IEEE-754 binary32, the same type in its own size. A float32 value is an interp.F32, a binary64 holding a
# binary32 value; every operation rounds its exact result once, to the size of its operands.
X01 = 0.100000001490116119384765625        # 0.1 as binary32
X02 = 0.20000000298023223876953125         # 0.2 as binary32
X03 = 0.300000011920928955078125           # 0.3 as binary32
MAX32 = (2 ** 24 - 1) * 2.0 ** 104         # the largest finite binary32
MIN32 = 2.0 ** -149                        # the smallest subnormal binary32
MIN_NORMAL32 = 2.0 ** -126
ONE_TIE = 1.0 + 2.0 ** -24                 # exactly halfway between 1 and 1 + 2^-23: rounds to even, 1
THREE_TIE = 1.0 + 3 * 2.0 ** -24           # halfway between 1 + 2^-23 (odd) and 1 + 2^-22 (even)


def f32_task(params: str, ret: str, body: str) -> dict:
    return task_of(params, ret, body)


def ev32(text: str, env: dict, params: str = "x: float32, y: float32", ret: str = "float32"):
    return ev(text, env, params, ret)


def undef(text: str, env: dict, params: str = "x: float32, y: float32", ret: str = "float32") -> bool:
    try:
        ev(text, env, params, ret)
    except interp.Undef:
        return True
    return False


def test_float32_notation_and_typing():
    t = f32_task("x: float32", "float32", "r := x;")
    ok(check_wf.check_wf(t) == [] and surface.parse(surface.print_task(t)) == t, "float32: well-formed, round trip")
    ok(t["params"][0] == {"name": "x", "type": "float32"}, "the float32 type")
    for params, ret, body, rule in (
            ("x: float32", "float32", "r := x + 1;", "arith-int"),
            ("x: float32", "float32", "r := sqrt(1);", "float-conv"),
            ("x: float32", "float32", "r := float32(true);", "float-conv"),
            ("x: float32", "float32", "r := float32(x);", "float-conv"),
            ("x: float", "float", "r := float(x);", "float-conv"),
            ("x: float32, y: float", "float32", "r := x + y;", "arith-int"),
            ("x: float32, y: float", "bool", "r := x < y;", "cmp-int"),
            ("x: float32, y: float", "float32", "r := min(x, y);", "lib-types"),
            ("x: float32, y: float", "bool", "r := x == y;", "eq-types"),
            ("x: float32", "real", "r := real(x) + x;", "arith-int")):
        errs = check_wf.check_wf(f32_task(params, ret, body))
        ok(any(check_wf.RULES[rule] in e for e in errs), f"{body} ({params}): {rule}, {errs}")
    for params, ret, body in (
            ("x: float32, y: float", "float32", "r := float32(y) + x;"),
            ("x: float32", "float", "r := float(x);"),
            ("x: float32, y: float", "float", "r := float(x) + y;"),
            ("x: float32, y: float32", "bool", "r := x < y;"),
            ("x: float32, y: float32", "float32", "r := min(x, y) + abs(x) * -y;"),
            ("x: float32", "real", "r := real(x) * 2.0;"),
            ("x: float32, n: int", "float32", "r := float32(n) + x;")):
        errs = check_wf.check_wf(f32_task(params, ret, body))
        ok(errs == [], f"{body} is well-typed: {errs}")


def test_float32_rounding_and_definedness():
    # one rounding of the exact result, to binary32: 0.1 + 0.2 is 0.3 here, which binary64 never gives
    v = ev32("x + y", {"x": X01, "y": X02})
    ok(v == X03 and type(v) is interp.F32, f"0.1f + 0.2f is 0.3f, a float32: {v!r}")
    ok(ev32("x + y == float32(0.3)", {"x": X01, "y": X02}, ret="bool") is True, "0.1f + 0.2f == 0.3f")
    ok(ev("x + y", {"x": 0.1, "y": 0.2}, ret="float") != 0.3, "binary64 0.1 + 0.2 is not 0.3")
    ok(ev32("float32(16777216) + float32(1)", {}) == 16777216.0, "2^24 + 1 stays 2^24")
    ok(ev32("float32(16777217)", {}) == 16777216.0, "an int tie rounds to even, down")
    ok(ev32("float32(16777219)", {}) == 16777220.0, "an int tie rounds to even, up")
    ok(ev32("float32(x)", {"x": 16777217.0}, params="x: float", ret="float32") == 16777216.0,
       "float32 of a float rounds once")
    ok(ev32("float32(x)", {"x": 0.1}, params="x: float", ret="float32") == X01, "float32 of 0.1 double")
    # ties at a value with a real literal: 1 + 2^-24 is halfway; 1 + 3 * 2^-24 is halfway between odd and even
    ok(ev32("float32(1.000000059604644775390625)", {}) == ONE_TIE - 2.0 ** -24,
       "a real tie rounds to 1")
    ok(ev32("float32(1.0000001788139343261718750)", {}) == 1.0 + 2.0 ** -22, "a real tie rounds to even, up")
    # overflow: the largest finite value is defined, the step above it, and a tie at it, are not
    ok(ev32("x * y", {"x": MAX32, "y": 1.0}) == MAX32, "the largest finite binary32 times 1")
    ok(ev32("x + y", {"x": MAX32, "y": 2.0 ** 102}) == MAX32, "a sum below the half step rounds down to the max")
    ok(undef("x + y", {"x": MAX32, "y": 2.0 ** 103}), "a sum at the half step rounds to the step above: undefined")
    ok(undef("x * y", {"x": MAX32, "y": 2.0}), "an overflowing product is undefined")
    ok(undef("x + y", {"x": MAX32, "y": MAX32}), "an overflowing sum is undefined")
    ok(undef("float32(x)", {"x": 2 ** 128}, params="x: int", ret="float32"),
       "float32 of 2^128 is undefined")
    ok(undef("float32(x)", {"x": 1e39}, params="x: float", ret="float32"),
       "float32 of a double past the largest finite is undefined")
    ok(undef("x / y", {"x": 1.0, "y": 0.0}), "a float32 division by zero is undefined")
    ok(undef("sqrt(x)", {"x": -1.0}, params="x: float32", ret="float32"), "sqrt of a negative float32 is undefined")
    # subnormals: the quantum is 2^-149 and the tie at 2^-150 goes to 0
    ok(ev32("x * y", {"x": MIN32, "y": 0.5}) == 0.0, "half the smallest subnormal rounds to 0 (tie, even)")
    ok(ev32("x * y", {"x": MIN32, "y": 1.5}) == 2 * MIN32, "1.5 subnormal units rounds to 2 (tie, even)")
    ok(ev32("x * y", {"x": MIN32, "y": 2.0}) == 2 * MIN32, "an exact subnormal product")
    ok(ev32("x / y", {"x": MIN_NORMAL32, "y": 2.0}) == 2.0 ** -127, "a subnormal quotient, exact")
    v = ev32("x / y", {"x": MIN32, "y": 3.0})
    ok(v == 0.0, f"the smallest subnormal divided by 3 is under half a step: {v!r}")
    # sqrt is correctly rounded in binary32; the result is a float32
    v = ev32("sqrt(x)", {"x": 2.0}, params="x: float32")
    ok(v == 1.41421353816986083984375 and type(v) is interp.F32, f"sqrt(2) in binary32: {v!r}")
    ok(ev32("sqrt(x)", {"x": 0.25}, params="x: float32") == 0.5, "an exact square root")
    # a float32 is float(f) exactly; real(f) is its exact value
    v = ev("float(x)", {"x": X01}, params="x: float32", ret="float")
    ok(v == X01 and type(v) is float, "float(f) of a float32 is exact, a float")
    ok(interp.ev(f32_task("x: float32", "real", "r := real(x);")["body"][0]["assign"][1],
                 {"x": interp.F32(X01)}, {}, interp.St()) == Fraction(X01), "real(f) of a float32 is its exact value")
    ok(ev32("-x", {"x": X01}, params="x: float32") == -X01 and type(ev32("-x", {"x": X01}, params="x: float32"))
       is interp.F32, "negation of a float32 is a float32")
    ok(ev32("abs(x)", {"x": -X01}, params="x: float32") == X01, "abs of a float32 is a float32")
    ok(ev32("min(x, y)", {"x": X01, "y": X02}) == X01 and ev32("max(x, y)", {"x": X01, "y": X02}) == X02,
       "min and max of float32")
    ok(ev32("x < y", {"x": X01, "y": X02}, ret="bool") is True, "float32 comparisons")
    ok(ev32("x == y", {"x": 0.0, "y": -0.0}, ret="bool") is True, "-0.0 equals 0.0 in float32 too")


def test_float32_double_rounding():
    # A real literal is rounded once from its exact value. Through binary64 first, 1 + 2^-24 + 2^-60 is the tie
    # 1 + 2^-24 and rounds to 1; rounded once it is above the tie and rounds to 1 + 2^-23.
    exact = Fraction(1) + Fraction(1, 2 ** 24) + Fraction(1, 2 ** 60)
    node = {"op": "float32", "args": [{"rat": [exact.numerator, exact.denominator]}]}
    one = interp.ev(node, {}, {}, interp.St())
    two = interp.round_fraction(Fraction(interp.round_fraction(exact, "float")), "float32")
    ok(one == 1.0 + 2.0 ** -23 and two == 1.0, f"a real rounds once, not through binary64: {one!r} vs {two!r}")
    # The four operations on binary32 operands: the exact result rounded to binary64 and then to binary32 gives the
    # same answer as one rounding to binary32, because 53 >= 2 * 24 + 2 (Figueroa's bound). Checked on a sample.
    rnd = random.Random(7)

    def b32():
        m = rnd.randrange(2 ** 23, 2 ** 24)
        return Fraction(m) * Fraction(2) ** rnd.randrange(-75, 75)

    def rounded(q, fmt):
        try:
            return interp.round_fraction(q, fmt)
        except OverflowError:
            return "overflow"                    # undefined either way; the two paths must agree on it
    for _ in range(3000):
        p, q = b32(), b32()
        for name, r in (("+", p + q), ("-", p - q), ("*", p * q), ("/", p / q)):
            direct = rounded(r, "float32")
            two_step = rounded(Fraction(rounded(r, "float")), "float32") if rounded(r, "float") != "overflow" \
                else "overflow"
            ok(direct == two_step, f"{p} {name} {q}: one rounding {direct!r} vs two {two_step!r}")


def test_float32_twins_and_hand_back():
    lad = interp.ladders(f32_task("x: float32, y: float32", "float32", "r := x * y;"))
    vals = lad["float32"]
    for v in (X01, 16777216.0, MAX32, MIN32):
        ok(v in vals, f"the float32 ladder holds {v!r}")
    ok(all(interp.round_fraction(Fraction(v), "float32") == v for v in vals), "every ladder value is a binary32")
    t2 = f32_task("x: float32, y: float32", "float32", "r := x * y;")
    src2, fn2 = to_python.translate(t2)
    ns: dict = {}
    exec(compile(src2, "<hand-back>", "exec"), ns)
    got = ns[fn2](X01, X02)
    want = interp.round_fraction(Fraction(X01) * Fraction(X02), "float32")
    ok(got == want, f"the hand-back rounds the product to binary32: {got!r} vs {want!r}")
    try:
        ns[fn2](MAX32, 2.0)
        ok(False, "a float32 overflow raises in the hand-back")
    except ArithmeticError:
        ok(True, "a float32 overflow raises in the hand-back")


def test_float32_spark():
    src = tlib.lower(f32_task("x: float32, k: float32", "float32", "r := x * k;"), "spark")
    ok("Float" in src and "Long_Float" not in src, "the 32-bit Float, not Long_Float")
    import lower_spark
    ok(lower_spark._float_lit(X01, "float32") == "Float'(1.00000001490116119384765625E-1)",
       f"0.1f as its exact decimal: {lower_spark._float_lit(X01, 'float32')}")
    for params, ret, body in (("x: float32", "float32", "r := sqrt(x);"),
                              ("x: float32, n: int", "float32", "r := float32(n);"),
                              ("x: float32, n: int", "float", "r := float(n);"),
                              ("x: float32", "real", "r := real(x);")):
        try:
            tlib.lower(f32_task(params, ret, body), "spark")
            ok(False, f"{body} refuses")
        except NotImplementedError as e:
            ok("not lowered yet" in str(e) and "Floats" in str(e), f"{body} refuses by name: {e}")


def test_float32_framac():
    src = tlib.lower(f32_task("x: float32, k: float32", "float32", "r := x * k;"), "framac")
    ok("float fl_t(float x, float k)" in src, "C float parameters, one size down from double")
    ok("double" not in src, "no double in a float32 task")
    ok("((float)(x * k))" in src, "the binary32 rounding written in the ACSL specification")
    ok("requires \\is_finite(x);" in src, "each float32 parameter finite")
    ok(lower_framac_float_lit_ok(), "a binary32 literal as its exact decimal value")
    try:
        tlib.lower(f32_task("x: float32, n: int", "float32", "r := float32(n);"), "framac")
        ok(False, "a float32 of a non-literal refuses")
    except NotImplementedError as e:
        ok("not lowered yet" in str(e), f"a float32 of a non-literal refuses by name: {e}")


def lower_framac_float_lit_ok() -> bool:
    import lower_framac
    return lower_framac.float_lit(X01, "float32").startswith("1.0000000149")


def test_float32_kernels_refuse_by_name():
    t = f32_task("x: float32", "float32", "r := x;")
    for k in ("dafny", "verus", "lean", "rocq", "fstar"):
        try:
            tlib.lower(t, k)
            ok(False, f"{k} refuses float32")
        except NotImplementedError as e:
            ok("floats are not lowered yet" in str(e), f"{k} refuses float32 by name: {e}")


# A decimal literal under float or float32 is a rounded constant, not a real number, so the Frama-C real abstention
# lets it through there, and only there.
def test_frama_c_lowers_a_decimal_under_a_float_and_still_refuses_a_real():
    src = tlib.lower(task_of("x: float", "float", "r := float(0.5);"), "framac")
    ok("5.0e-1" in src, f"float(0.5) lowers to its exact double: {src[-200:]}")
    src = tlib.lower(f32_task("x: float32", "float32", "r := float32(0.1);"), "framac")
    ok("1.00000001490116119384765625e-1" in src, "float32(0.1) lowers to its exact binary32 value")
    try:
        tlib.lower(task_of("x: real", "real", "r := x * 0.5;"), "framac")
        ok(False, "a real task still refuses")
    except NotImplementedError as e:
        ok("not lowered yet" in str(e) and "real" in str(e), f"a real task refuses by name: {e}")


# Conversions between the sizes: float(f) of a float32 is exact and owes nothing; float32(d) of a float rounds once and
# owes a finite result. Both kernels, both as code and as a specification.
def test_conversions_between_the_sizes_lower_in_both_kernels():
    src = tlib.lower(f32_task("x: float32", "float", "r := float(x);"), "spark")
    ok("Long_Float (X)" in src, f"SPARK float(f) is a Long_Float conversion: {src[-160:]}")
    src = tlib.lower(task_of("d: float", "float32", "r := float32(d);"), "spark")
    ok("Float (D)" in src, f"SPARK float32(d) is a Float conversion: {src[-160:]}")
    src = tlib.lower(f32_task("x: float32", "float", "r := float(x);"), "framac")
    ok("((double)(x))" in src, "Frama-C float(f) is the exact cast to double")
    src = tlib.lower(task_of("d: float", "float32", "r := float32(d);"), "framac")
    ok("((float)(d))" in src and "\\is_finite(((float)(d)))" in src,
       "Frama-C float32(d) is one rounding, its finiteness asserted")


# The interpreter raises, naming the mismatch, when a float32 operation meets a binary64 value or the reverse.
def test_mixing_the_sizes_at_run_time_is_a_fault_of_the_caller():
    node = {"op": "+", "args": [{"var": "x"}, {"var": "y"}]}
    for env in ({"x": interp.F32(0.5), "y": 0.25}, {"x": 0.5, "y": interp.F32(0.25)}):
        try:
            interp.ev(node, dict(env), {}, interp.St())
            ok(False, f"a mixed-size sum raises: {env}")
        except interp.FloatSize as e:
            ok("float32" in str(e) and "binary64" in str(e), f"the mixed-size sum names both sizes: {e}")
        except interp.Undef:
            ok(False, "a mixed-size sum is a caller fault, not an undefined operation")
    for op in ("min", "max"):
        try:
            interp.ev({"op": op, "args": [{"var": "x"}, {"var": "y"}]},
                      {"x": interp.F32(0.5), "y": 0.25}, {}, interp.St())
            ok(False, f"a mixed-size {op} raises")
        except interp.FloatSize:
            ok(True, f"a mixed-size {op} raises")
    try:
        interp.ev({"op": "<", "args": [{"var": "x"}, {"var": "y"}]}, {"x": interp.F32(0.5), "y": 0.25}, {}, interp.St())
        ok(False, "a mixed-size comparison raises")
    except interp.FloatSize:
        ok(True, "a mixed-size comparison raises")


# The Frama-C verifier gives a float program the float budget, by its C type and not by a word in a name or comment.
def test_the_frama_c_budget_follows_the_c_float_type():
    from verifiers import framac as fc
    ok(fc.budget_for_text("double x;\n") == fc.FLOAT_STEPS, "a double program gets the float budget")
    ok(fc.budget_for_text("float x;\n") == fc.FLOAT_STEPS, "a float program gets the float budget")
    ok(fc.budget_for_text("float r = ((float)(x * k));\n") == fc.FLOAT_STEPS, "a float cast gets the float budget")
    ok(fc.budget_for_text("int float_count;\n") == fc.DEFAULT_STEPS, "float in a name does not count")
    ok(fc.budget_for_text("int x; // float\n") == fc.DEFAULT_STEPS, "float in a comment does not count")
    ok(fc.budget_for_text("/* float */ int x;\n") == fc.DEFAULT_STEPS, "float in a block comment does not count")
    ok(fc.budget_for_text("const char *s = \"float\";\n") == fc.DEFAULT_STEPS, "float in a string does not count")
    ok(fc.budget_for_text("int x;\n") == fc.DEFAULT_STEPS, "an int program keeps the default budget")


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"{name}: ok")
    print(f"{CHECKS} checks")
