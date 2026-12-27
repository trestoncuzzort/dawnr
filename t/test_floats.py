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
    ok(lower_spark._float_lit(0.1) == "T_F64 (Long_Float'(1.000000000000000055511151231257827021181583404541015625E-1))",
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
    ok(lower_spark._float_lit(X01, "float32") == "T_F32 (Float'(1.00000001490116119384765625E-1))",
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


def test_framac_no_cast_stands_on_a_literal():
    """Frama-C takes a cast written directly on a literal as the literal's own value, with no rounding, so a
    conversion of a literal, or of such a conversion, is worked out by t."""
    for text, value in (("float32(float(16777217)) != float32(16777216)", "1.6777216e7"),
                        ("float32(float(0.1)) != float32(0.1)", "1.00000001490116119384765625e-1"),
                        ("float32(float(float32(float(16777217)))) != float32(16777216)", "1.6777216e7")):
        for t in (surface.parse(f"t 1\ntask f(x: int) returns (r: bool)\n  ensures {text}\n{{\n  r := true;\n}}\n"),
                  task_of("x: int", "bool", f"r := {text};")):
            src = tlib.lower(t, "framac")
            ok(value in src and "(float)" not in src and "(double)" not in src, f"{text}: folded, no cast: {src}")
    try:
        tlib.lower(task_of("x: int", "bool", "r := float32(float(1" + "0" * 39 + ")) > float32(0);"), "framac")
        ok(False, "a conversion of a literal past the largest binary32 refuses")
    except NotImplementedError as e:
        ok("largest finite" in str(e), f"a conversion of a literal past the largest binary32 refuses: {e}")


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


# Class 1: SPARK computes a static expression exactly, so every float literal is written as a call to a function
# that is not static, and only the call is written. The two sizes each have one.
def test_spark_every_float_literal_is_a_call_to_a_non_static_function():
    import re
    t = task_of("", "bool", "var a: float32 := float32(16777216); r := a + float32(1) != float32(16777216);")
    ok(check_wf.check_wf(t) == [], "the static-expression task is well-typed")
    src = tlib.lower(t, "spark")
    ok("function T_F32 (T_Arg : Float) return Float is (T_Arg);" in src, "the binary32 call is declared when used")
    lits = [m.start() for m in re.finditer(r"Float'\(", src)]
    ok(lits and all(src[:i].endswith("T_F32 (") for i in lits), "every binary32 literal is written inside T_F32")
    t = task_of("", "float", "var a: float := float(16777216); r := a + float(1);")
    src = tlib.lower(t, "spark")
    ok("function T_F64 (T_Arg : Long_Float) return Long_Float is (T_Arg);" in src, "the binary64 call is declared when used")
    lits = [m.start() for m in re.finditer(r"Long_Float'\(", src)]
    ok(lits and all(src[:i].endswith("T_F64 (") for i in lits), "every binary64 literal is written inside T_F64")


def test_spark_an_overflowing_literal_expression_refuses_by_name():
    t = f32_task("", "float32", "r := float32(10000000000000000000000000000000000000000) * float32(2);")
    try:
        tlib.lower(t, "spark")
        ok(False, "an overflowing literal expression refuses")
    except NotImplementedError as e:
        ok("float32" in str(e), f"an overflowing literal expression refuses by name: {e}")


# Class 2: the Frama-C type of a node is its float size when it has one, and a node whose type cannot be known with a
# float inside it refuses by name rather than being typed int or bool.
def test_frama_c_types_arithmetic_over_floats_by_its_operands():
    import lower_framac as lf
    env = {"x": "float32", "y": "float32", "z": "float32"}
    node = {"op": "*", "args": [{"op": "+", "args": [{"var": "x"}, {"var": "y"}]}, {"var": "z"}]}
    ok(lf.typ(node, env, {}) == "float32", "(x + y) * z is float32")
    ok(lf.typ({"op": "+", "args": [{"var": "x"}, {"var": "y"}]}, env, {}) == "float32", "x + y is float32")
    src = tlib.lower(f32_task("x: float32, y: float32, z: float32", "float32", "r := (x + y) * z;"), "framac")
    ok(src.count("((float)(") >= 2, "both roundings of (x + y) * z are written in the Frama-C text")


def test_frama_c_an_untyped_node_over_a_float_refuses_by_name():
    import lower_framac as lf
    env = {"x": "float32"}
    try:
        lf.typ({"op": "unknown_node", "args": [{"var": "x"}]}, env, {})
        ok(False, "a node of unknown type over a float refuses")
    except NotImplementedError as e:
        ok("float" in str(e), f"a node of unknown type over a float refuses by name: {e}")


def test_frama_c_a_spec_function_float_parameter_keeps_its_c_type():
    t = surface.parse("t 1\ntask fl(x: float32) returns (r: int)\n  ensures r == g(x)\n"
                      "spec fun g(x: float32): int = if x == x then 1 else 0\n{\n  r := g(x);\n}\n")
    src = tlib.lower(t, "framac")
    ok("(float x)" in src and "(integer x)" not in src, "a float32 parameter of a spec function is a C float")
    ok("int g_c(float x)" in src, "the executable form of the spec function takes the same C float")


def test_hand_back_sees_through_index_and_tuple_projection():
    t = f32_task("x: float32, y: float32", "float32", "r := [x, y][0] + (y, x).0;")
    src, fn = to_python.translate(t)
    ns: dict = {}
    exec(compile(src, "<hand-back>", "exec"), ns)
    got = ns[fn](16777216.0, 1.0)
    ok(got == 16777216.0, f"[x, y][0] + (y, x).0 at 2^24 and 1 is 2^24 as a binary32: {got!r}")


def test_hand_back_gives_a_self_call_the_size_of_the_result():
    t = surface.parse("t 1\ntask g(n: int) returns (r: float32)\n  requires n >= 0\n  ensures true\n  decreases n\n{\n"
                      "  if n <= 1 { if n == 0 { r := float32(1); } else { r := float32(16777216); } }\n"
                      "  else { r := g(n - 1) + g(n - 2); }\n}\n")
    src, fn = to_python.translate(t)
    ns: dict = {}
    exec(compile(src, "<hand-back>", "exec"), ns)
    ok(ns[fn](2) == 16777216.0, "2^24 + 1 of two self calls is 2^24 as a binary32")


# Class 3: a sequence with a float element is refused by name in both kernels.
def test_float_elements_in_sequences_refuse_by_name_in_both_kernels():
    t = f32_task("x: float32", "float32", "r := [x][0];")
    ok(check_wf.check_wf(t) == [], "a sequence of floats is well-typed")
    for kernel in ("spark", "framac"):
        try:
            tlib.lower(t, kernel)
            ok(False, f"a float element refuses in {kernel}")
        except NotImplementedError as e:
            ok("float" in str(e), f"a float element refuses in {kernel} by name: {e}")


# Class 4: a name the lowering writes must be reserved, so that a task's own name can never take it. The identifiers of
# the Ada text that the task does not declare must be Ada keywords or reserved names.
ADA_KEYWORDS = {
    "abort", "abs", "abstract", "accept", "access", "aliased", "all", "and", "array", "at", "begin", "body", "case",
    "constant", "declare", "delay", "delta", "digits", "do", "else", "elsif", "end", "entry", "exception", "exit", "for",
    "function", "generic", "goto", "if", "in", "interface", "is", "limited", "loop", "mod", "new", "not", "null", "of",
    "or", "others", "out", "overriding", "package", "parallel", "pragma", "private", "procedure", "protected", "raise",
    "range", "record", "rem", "renames", "requeue", "return", "reverse", "select", "separate", "some", "subtype", "synchronized",
    "tagged", "task", "terminate", "then", "type", "until", "use", "when", "while", "with", "xor", "true", "false",
    "pre", "post", "ghost", "assert", "contract_cases", "initial_condition", "loop_invariant", "loop_variant",
    "subprogram_variant", "with", "is", "return"}


# The lowering's own names that stay unreserved, each with its reason. Reserving one renames a user identifier of that
# spelling in a committed task, and the result is a changed text with no gain in a name the lowering can take.
NOT_RESERVED = {
    "next": "the lowering writes Next for an iterator; ring_push.t has a return named next, and reserving Next would "
            "rename it (a changed text in a task with no float)",
}

# SPARK's aspect and pragma words, which the lowering writes as words of its own language, not as names.
SPARK_WORDS = {
    "annotate", "gnatprove", "unhide_info", "expression_function_body", "global", "depends", "import", "export",
    "assume", "loop_invariant", "loop_variant", "subprogram_variant", "predicate", "spark_mode", "decreases",
    "refined_post", "relaxed_initialization", "proof_in", "ada_2022", "aspect", "contract_cases", "initial_condition"}


def _bare_identifiers(src: str) -> set:
    """The identifiers an Ada text uses bare: not part of a qualified name, not an attribute, not a digit's exponent,
    and not inside a comment or a string."""
    import re
    body = re.sub(r"--[^\n]*", " ", src)
    body = re.sub(r'"[^"\n]*"', '""', body)
    out = set()
    for m in re.finditer(r"[A-Za-z][A-Za-z0-9_]*", body):
        before = body[m.start() - 1] if m.start() > 0 else " "
        after = body[m.end()] if m.end() < len(body) else " "
        if before in "0123456789._'" or after == ".":
            continue
        out.add(m.group())
    return out


def _defined_names(src: str) -> set:
    """The names the text declares itself: a function, type, subtype, package, constant or generic name, a parameter,
    component or constant name before a colon, and a bound variable of a quantifier."""
    import re
    out = set(re.findall(r"\b(?:function|procedure|type|subtype|package|constant|generic)\s+([A-Za-z][A-Za-z0-9_]*)",
                         src, re.I))
    for group in re.findall(r"((?:[A-Za-z][A-Za-z0-9_]*\s*,\s*)*[A-Za-z][A-Za-z0-9_]*)\s*:(?!=)", src):
        out |= {n.strip() for n in group.split(",")}
    out |= set(re.findall(r"\bfor\s+(?:all\s+|some\s+)?([A-Za-z][A-Za-z0-9_]*)\s+(?:in|of)\b", src, re.I))
    # the formal a named association sets, as in Iterable with First => R_First: a name of the library's own formals
    out |= set(re.findall(r"([A-Za-z][A-Za-z0-9_]*)\s*=>", src))
    return {n.lower() for n in out}


def task_declared_names(node, out: set) -> set:
    """Every name the task itself declares: a parameter, a return, a local, a function, a constructor or a field."""
    if isinstance(node, dict):
        for k in ("name", "dtype", "ctor", "fun"):
            if isinstance(node.get(k), str):
                out.add(node[k].lower())
        for v in node.values():
            task_declared_names(v, out)
    elif isinstance(node, list):
        for v in node:
            task_declared_names(v, out)
    return out


def test_identifiers_the_lowering_writes_are_reserved_or_keywords():
    """Over every task under t/tasks: each identifier the SPARK text uses bare, that the text does not define and the
    task does not declare, is an Ada or SPARK word or a reserved name, so no task's own name can take it."""
    import lower_spark as ls
    import names as t_names
    reserved = ({r.lower() for r in ls.RESERVED} | {k.lower() for k in t_names.KEYWORDS["spark"]}
                | ADA_KEYWORDS | SPARK_WORDS)
    unexplained: dict = {}
    checked = refused = 0
    for path in sorted((HERE / "tasks").rglob("*.t")):
        task = tasks_io.load_task(str(path))
        try:
            src = tlib.lower(task, "spark")
        except (NotImplementedError, ValueError):
            refused += 1          # a task with no SPARK text: nothing for the sweep to read
            continue
        checked += 1
        task_names = task_declared_names(task, set())
        for d in task.get("datatypes", []) or []:          # a constructor's name as the lowering spells it
            for c in d.get("ctors", []) or []:
                task_names.add(f"dt_{d['name']}_{c['name']}".lower())
        task_names |= {"t_" + n for n in task_names} | {"dt_" + n for n in task_names}   # the lowering's prefixes
        defined = _defined_names(src)
        for word in _bare_identifiers(src):
            w = word.lower()
            if w in reserved or w in defined or w in task_names or w in NOT_RESERVED:
                continue
            unexplained.setdefault(word, path.name)
    print(f"sweep: {checked} tasks lowered in SPARK, {refused} refused by name, of {checked + refused}")
    ok(checked > 0, "the sweep read at least one lowering")
    ok(not unexplained, f"Ada identifiers the task does not declare, not reserved: {unexplained}")


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"{name}: ok")
    print(f"{CHECKS} checks")
