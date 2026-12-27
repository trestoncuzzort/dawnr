"""t/c_machine.py: the translation rules and the refusals. Expected values are worked out from the C standard for
x86-64 Linux (LP64) and checked by running the translated task in t/interp.py. No compiler and no prover is needed:
a source without directives stands for both preprocessor outputs, and the cases that need the preprocessor use
pairs recorded from GCC 13.3. With a compiler (T_CC, gcc, cc, clang) the recorded pairs are also checked against
it."""
import json
import re
import sys
import tempfile
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import c_machine  # noqa: E402
import harness  # noqa: E402
import interp  # noqa: E402

INT_MAX, INT_MIN = 2147483647, -2147483648
UINT_MAX = 4294967295
LONG_MAX, LONG_MIN = 9223372036854775807, -9223372036854775808
ULONG_MAX = 18446744073709551615
UNDEFINED = "undefined"


def target(**changed):
    """The part of `-E -dD` output that names the target."""
    macros = {**c_machine.TARGET, **c_machine.FLOAT_TARGET, **changed}
    return '# 0 "<built-in>"\n' + "".join(f"#define {k} {v}\n" for k, v in macros.items())


def pair(source, **macros):
    """(plain, commented, sources) for a source that has no directive for the preprocessor to act on."""
    return source, target(**macros) + '# 1 "f.c"\n' + source, {"f.c": source}


def translate(plain, commented, sources, knows=lambda names: set(), enum_rule=None):
    """With no compiler at hand, `knows` answers which names it knows: none, unless a test says otherwise. `enum_rule`
    answers whether the compiler gives an enumeration the unsigned int rule: no answer unless a test gives one."""
    given = {"literals": lambda pairs: True}       # floating constants: the compiler agrees unless a test says not
    if enum_rule is not None:
        given["enum_rule"] = enum_rule
    return c_machine.translate_preprocessed(plain, commented, "f", sources, knows, **given)


@pytest.fixture
def c():
    def go(source, **macros):
        return translate(*pair(source, **macros))
    return go


def recorded(name):
    sources, plain, commented = RECORDED[name]
    return "".join(plain), target() + "".join(commented), sources


def refusal(*args):
    with pytest.raises(c_machine.Refused) as got:
        translate(*args)
    return got.value.reason


def run(out, *args):
    task = out.task
    funs = interp.funs_of(task, task["body"])
    ret = task["returns"][0]["name"]
    env = {p["name"]: v for p, v in zip(task["params"], args)}
    env[ret] = None
    for clause in task["requires"]:
        if not interp.ev(clause, env, funs, interp.St()):
            return "outside requires"
    try:
        interp.exec_body(task["body"], env, funs, interp.St())
    except interp.Undef:
        return UNDEFINED
    for clause in task["ensures"]:
        assert interp.ev(clause, env, funs, interp.St()), ("ensures", args, env[ret])
    r = env[ret]
    if isinstance(r, interp.Ctor):
        return tuple(r.args)
    return (r.a, r.b) if isinstance(r, interp.Pair) else r


def false_ensures(out, *args):
    with pytest.raises(AssertionError, match="ensures"):
        run(out, *args)


def kinds(out):
    return [(s["kind"], s["method"], s["expr"]) for s in out.sites]


# ------------------------------------------------------------ types of expressions

def test_narrow_operands_are_promoted_to_int(c):
    out = c("int f(unsigned short x, unsigned short y) { return x * y; }")
    assert run(out, 3, 4) == 12
    assert run(out, 65535, 65535) == UNDEFINED              # an int multiplication, not unsigned short
    assert run(c("int f(char x, char y) { return x + y; }"), 127, 127) == 254


def test_usual_arithmetic_conversions(c):
    assert run(c("int f(int x, unsigned u) { return x < u; }"), -1, 1) == 0       # x becomes UINT_MAX
    assert run(c("int f(long x, unsigned u) { return x < u; }"), -1, 1) == 1      # long holds every unsigned
    assert run(c("int f(int x, unsigned long u) { return x < u; }"), -1, 1) == 0
    assert run(c("long f(int x, unsigned u) { return x + u; }"), -2, 1) == UINT_MAX
    assert run(c("long f(int k, char a, unsigned b) { return k ? a : b; }"), 1, -1, 0) == UINT_MAX


def test_literal_types(c):
    assert run(c("long f(int x) { return x * 2147483648; }"), 2) == 4294967296    # decimal: long
    assert run(c("long f(int x) { return x * 0x80000000; }"), 2) == 0             # hex: unsigned int
    assert run(c("long f(int x) { return x + 4294967295u; }"), 2) == 1
    assert run(c("long f(int x) { return x + 5000000000u; }"), 1) == 5000000001   # unsigned long
    assert run(c("long f(int x) { return x * 1L; }"), INT_MIN) == INT_MIN
    assert run(c("int f(int x) { return x + 010; }"), 1) == 9


def test_type_specifiers_in_any_order(c):
    assert run(c("long unsigned int f(int x) { return x; }"), -1) == ULONG_MAX
    assert run(c("signed short f(short int unsigned x) { return x; }"), 65535) == -1


def test_a_typedef_keeps_its_width_and_sign(c):
    out = c("typedef unsigned char bool;\nint f(int x) { bool b = x; return b; }")
    assert run(out, 256) == 0 and run(out, 255) == 255
    assert run(c("typedef short bool;\nbool f(int x) { return x; }"), 65536) == 0
    assert run(c("typedef unsigned char bool; typedef bool flag;\nint f(void) { return sizeof(flag); }")) == 1
    assert run(c("typedef int bool;\nint f(int x) { bool y = x; return y; }"), 5) == 5
    assert run(c("typedef _Bool bool;\nint f(int x) { bool y = x; return y; }"), 5) == 1
    assert run(c("typedef const int ci;\nstatic ci k = 3;\nint f(ci x) { return x + k; }"), 1) == 4


def test_true_is_a_name_before_c23(c):
    assert run(c("int f(int true) { return true; }"), 7) == 7
    assert run(c("int f(void) { bool b = true; return b + false; }", __STDC_VERSION__="202311L")) == 1


def test_two_c_operators_that_acsl_reads_as_one(c):
    assert refusal(*pair("int f(int x) { /*@ loop variant x; */ while (x --> 0) ; return x; }")) \
        == "assignment-in-expression"


# ------------------------------------------------------------ obligations

def test_signed_add_must_fit(c):
    out = c("int f(int x, int y) { return x + y; }")
    assert run(out, INT_MAX - 1, 1) == INT_MAX
    assert run(out, INT_MAX, 1) == UNDEFINED
    assert run(out, INT_MIN, -1) == UNDEFINED
    assert kinds(out) == [("signed-overflow", "i32_add", "x + y")]


def test_signed_subtract_must_fit(c):
    out = c("int f(int x) { return (-x) - 1; }")
    assert run(out, INT_MAX) == INT_MIN
    assert run(c("int f(int x) { return x - 1; }"), INT_MIN) == UNDEFINED


def test_signed_multiply_must_fit(c):
    out = c("long f(long x, long y) { return x * y; }")
    assert run(out, LONG_MAX, 1) == LONG_MAX
    assert run(out, 4294967296, 4294967296) == UNDEFINED
    assert kinds(out) == [("signed-overflow", "i64_mul", "x * y")]


def test_signed_negation_must_fit(c):
    out = c("int f(int x) { return -x; }")
    assert run(out, 5) == -5
    assert run(out, INT_MIN) == UNDEFINED
    assert run(c("long f(long x) { return -x; }"), LONG_MIN) == UNDEFINED


def test_signed_division_truncates_and_must_be_defined(c):
    out = c("int f(int x, int y) { return x / y; }")
    assert [run(out, *a) for a in ((7, 2), (-7, 2), (7, -2), (-7, -2))] == [3, -3, -3, 3]
    assert run(out, 1, 0) == UNDEFINED
    assert run(out, INT_MIN, -1) == UNDEFINED
    assert kinds(out) == [("division", "i32_div", "x / y")]


def test_signed_remainder_follows_the_dividend_and_must_be_defined(c):
    out = c("int f(int x, int y) { return x % y; }")
    assert [run(out, *a) for a in ((7, 2), (-7, 2), (7, -2), (-7, -2))] == [1, -1, 1, -1]
    assert run(out, 1, 0) == UNDEFINED
    assert run(out, INT_MIN, -1) == UNDEFINED


def test_unsigned_arithmetic_wraps_without_an_obligation(c):
    out = c("unsigned f(unsigned x, unsigned y) { return x + y; }")
    assert run(out, UINT_MAX, 1) == 0 and out.sites == []
    assert run(c("unsigned f(unsigned x) { return x - 1; }"), 0) == UINT_MAX
    assert run(c("unsigned f(unsigned x) { return -x; }"), 1) == UINT_MAX
    assert run(c("unsigned long f(unsigned long x) { return x * x; }"), 4294967296) == 0


def test_unsigned_division_needs_a_nonzero_divisor(c):
    out = c("unsigned f(unsigned x, unsigned y) { return x / y + x % y; }")
    assert run(out, 7, 2) == 4
    assert run(out, 7, 0) == UNDEFINED
    assert kinds(out) == [("division", "u32_div", "x / y"), ("division", "u32_rem", "x % y")]


def test_array_read_must_be_in_bounds(c):
    out = c("static const int t[3] = {4, -5};\nint f(int i) { return t[i]; }")
    assert [run(out, i) for i in (0, 1, 2)] == [4, -5, 0]          # the rest of the initializer is zero
    assert run(out, 3) == UNDEFINED and run(out, -1) == UNDEFINED
    assert kinds(out) == [("index-bounds", "at", "t[i]")]


# ------------------------------------------------------------ conversions

def test_value_preserving_conversion_emits_nothing(c):
    out = c("long f(short x) { return (int) x; }")
    assert "%" not in out.text and run(out, -32768) == -32768


def test_conversion_to_unsigned_reduces(c):
    assert run(c("unsigned long f(int x) { return x; }"), -1) == ULONG_MAX
    assert run(c("int f(int x) { return (unsigned char) x; }"), -1) == 255


def test_conversion_to_narrower_signed_is_gcc_and_noted(c):
    out = c("int f(int x) { char y = x; return y; }")
    assert run(out, 200) == -56 and run(out, -129) == 127
    assert ("implementation-defined-conversion", "", "x") in kinds(out)
    assert any("implementation-defined" in n for n in out.notes)


def test_conversion_to_bool_tests_nonzero(c):
    out = c("_Bool f(long x) { return x; }")
    assert [run(out, x) for x in (0, 256, -1)] == [0, 1, 1]
    assert run(c("int f(_Bool b) { b--; return b; }"), 0) == 1
    assert run(c("int f(_Bool b) { return b; }"), 2) == "outside requires"


def test_compound_assignment_and_increment_convert_back(c):
    assert run(c("short f(short x) { x *= 1000; return x; }"), 100) == -31072
    assert run(c("signed char f(signed char x) { x++; return x; }"), 127) == -128
    assert run(c("int f(int x) { x++; return x; }"), INT_MAX) == UNDEFINED
    assert run(c("int f(int x) { --x; return x; }"), INT_MIN) == UNDEFINED
    assert run(c("unsigned f(int x) { unsigned y = 1; y -= x; return y; }"), 2) == UINT_MAX


# ------------------------------------------------------------ conditions

def test_comparisons_and_not_are_int(c):
    assert run(c("int f(int x) { return (x > 0) + !x + !!x; }"), 5) == 2
    assert run(c("int f(int x) { return !x; }"), 0) == 1


def test_and_checks_the_right_part_only_when_reached(c):
    out = c("int f(int x, int y) { return y != 0 && x / y > 0; }")
    assert run(out, 1, 0) == 0
    assert run(out, 4, 2) == 1
    assert run(out, INT_MIN, -1) == UNDEFINED


def test_or_checks_the_right_part_only_when_reached(c):
    out = c("int f(int x) { return x == 2147483647 || x + 1 > 0; }")
    assert run(out, INT_MAX) == 1 and run(out, -5) == 0
    assert run(c("int f(int x) { return x > 0 || x - 1 > 0; }"), INT_MIN) == UNDEFINED


def test_conditional_checks_only_the_taken_arm(c):
    out = c("int f(int k, int x) { return k ? x + 1 : x - 1; }")
    assert run(out, 0, INT_MAX) == INT_MAX - 1
    assert run(out, 1, INT_MIN) == INT_MIN + 1
    assert run(out, 1, INT_MAX) == UNDEFINED


# ------------------------------------------------------------ statements

def test_fresh_names_avoid_the_functions_names(c):
    out = c("int f(int i32_add_1, int r) { int len = i32_add_1 + r; int result = len + 1; return result; }")
    assert run(out, 2, 3) == 6
    assert run(c("int f(int i32_add) { return i32_add + 1; }"), 2) == 3


def test_block_scopes_shadow(c):
    assert run(c("int f(int x) { int y = x; { int x = 7; y = y + x; } return y + x; }"), 1) == 9


def test_assigned_parameter_keeps_its_entry_value_in_the_contract(c):
    out = c(r"""/*@ requires 0 <= x <= 100; ensures \result == x + 2; */
    int f(int x) { x += 2; return x; }""")
    assert run(out, 5) == 7
    assert run(out, 101) == "outside requires"


def test_loop_condition_is_checked_at_every_test(c):
    out = c("""int f(int x) { int k = 0;
      /*@ loop variant 3 - k; */ while (k < 3 && x + k > 0) k++;
      return k; }""")
    assert run(out, 1) == 3
    assert run(out, 0) == 0
    assert run(out, INT_MAX) == UNDEFINED                  # the second test overflows, not the first
    zero = c("int f(int x) { /*@ loop variant 0; */ while (x + 1 < 0) return 1; return 0; }")
    assert run(zero, INT_MAX) == UNDEFINED


def test_for_and_do_loops(c):
    out = c("""int f(int n) { int s = 0;
      /*@ loop invariant 0 <= i <= 4; loop assigns i, s; loop variant 4 - i; */
      for (int i = 0; i < 4; i++) s += n;
      return s; }""")
    assert run(out, 3) == 12 and run(out, INT_MAX) == UNDEFINED
    # the ranges of s and of the counter come first, then the user's invariant
    assert invariants(out)[:2] == ["invariant -2147483648 <= s and s <= 2147483647",
                                   "invariant -2147483648 <= i and i <= 2147483647"]
    assert len(invariants(out)) == 3 and "decreases 4 - i" in out.text
    out = c("int f(int n) { int s = 0; /*@ loop variant n - s; */ do s++; while (s < n); return s; }")
    assert run(out, 3) == 3 and run(out, -5) == 1             # the body runs once before the first test


def test_early_return_from_a_loop(c):
    out = c("""int f(int n) { int i;
      /*@ loop variant 10 - i; */
      for (i = 0; i < 10; i++) { if (i == n) return i * 2; }
      return -1; }""")
    assert run(out, 4) == 8 and run(out, 99) == -1
    assert run(c("int f(int x) { /*@ loop variant 1; */ for (;;) { return x; } }"), 6) == 6


def test_invariant_names_the_entry_value_with_at_pre(c):
    out = c(r"""int f(int x) {
      /*@ loop invariant x <= \at(x, Pre); loop variant x; */ while (x > 0) x--;
      return x; }""")
    assert "invariant x_1 <= x\n" in out.text


def test_local_assigned_on_every_path_is_accepted(c):
    assert run(c("int f(int x) { int y; if (x) y = 1; else y = 2; return y; }"), 0) == 2


# ------------------------------------------------------------ parameters and results

def test_integer_parameters_require_their_range(c):
    out = c("int f(short x) { return x; }")
    assert run(out, 32768) == "outside requires" and run(out, -32768) == -32768


def test_read_only_array_is_a_sequence_with_typed_elements(c):
    out = c(r"""/*@ requires \valid_read(a + (0..n-1)); */
    int f(const signed char *a, int n) { return n > 0 ? a[0] + *a : 0; }""")
    assert run(out, (100, 1), 2) == 200
    assert run(out, (), -3) == 0
    assert run(out, (200,), 1) == "outside requires"
    assert run(out, (1,), 2) == "outside requires"          # the sequence has n elements
    assert run(c(r"""/*@ requires \valid_read(a + (0..n-1)); */
    int f(const int *a, unsigned n) { return a[1]; }"""), (5,), 1) == UNDEFINED


def test_out_pointers_are_returned(c):
    one = c(r"""/*@ requires \valid(p); */ void f(int x, int *p) { *p = x; *p += 1; }""")
    assert run(one, 4) == 5
    two = c(r"""/*@ requires \valid(p) && \valid(q) && \separated(p, q); */
    void f(int x, int *p, long *q) { *p = x; *q = *p; }""")
    assert run(two, 4) == (4, 4)
    both = c(r"""/*@ requires \valid(p); */ int f(int x, int *p) { *p = x; return 9; }""")
    assert run(both, 4) == (9, 4)


def test_separation_from_an_array_is_required_and_read(c):
    out = c(r"""/*@ requires \valid(p) && n > 0 && \valid_read(a + (0..n-1)) && \separated(p, a + (0..n-1));
        ensures \result == \old(a[0]) && *p == 1; */
    int f(const int *a, int n, int *p) { *p = 1; return a[0]; }""")
    assert run(out, (5,), 1) == (5, 1)
    out = c(r"""/*@ requires \valid(p) && \valid_read(a + (0..n-1)) && \separated(a[0..n-1], p + (0..0)); */
    void f(const int *a, int n, int *p) { *p = n; }""")
    assert run(out, (), 0) == 0


def test_constant_globals_and_sizeof(c):
    out = c("""static const unsigned long t[] = {1, 2, 3, 4, 5};
    static const int K = -2147483647 - 1;
    int f(void) { return sizeof(t) / sizeof(*t) + sizeof(int) + sizeof t[0] + (K < 0) + sizeof(short); }""")
    assert run(out) == 5 + 4 + 8 + 1 + 2
    assert run(c("int f(void) { return sizeof(int) - 5 > 0; }")) == 1         # size_t is unsigned long


# ------------------------------------------------------------ contracts: attachment

def test_parameters_of_a_prototypes_contract_are_renamed_by_position(c):
    source = r"""/*@ requires b != 0; ensures \result == a / b; */
    long f(int a, int b);
    long f(int b, int a) { return (long) b / a; }"""
    assert run(c(source), 6, 3) == 2
    swapped = c(r"""/*@ requires 0 <= a <= 9 && 0 <= b <= 9; ensures \result == a - b; */
    int f(int a, int b);
    int f(int b, int a) { return a - b; }""")
    false_ensures(swapped, 5, 2)


def test_a_contract_after_the_definition_counts(c):
    out = c(r"""int f(int x) { return x; }
    /*@ ensures \result == x + 1; */ int f(int x);""")
    false_ensures(out, 5)


def test_a_contract_belongs_to_the_function_it_precedes(c):
    out = c(r"""/*@ requires 0 < x < 10; ensures \result == 0; */
    __attribute__((noinline)) int g(int x) { return 0; }
    int f(int x) { return x; }""")
    assert run(out, 50) == 50
    out = c(r"""/*@ requires x < 10; */ unknown_type g(int x) { return 0; }
    /*@ ensures \result == x; */ int f(int x) { return x; }""")
    assert run(out, 50) == 50


def test_a_logic_definition_between_contract_and_function(c):
    out = c(r"""/*@ requires x > 0; */
    /*@ predicate p(integer v) = v > 0; */
    /*@ ensures p(\result); */
    int f(int x) { return x; }""")
    assert run(out, 1) == 1 and run(out, 0) == "outside requires"


# ------------------------------------------------------------ contracts: meaning

def test_contract_is_read_over_mathematical_integers(c):
    out = c(r"""/*@ requires x + 1 > x;
      behavior neg: assumes x < 0; ensures \result == x / 2 && x % 2 <= 0;
      behavior pos: assumes x >= 0; ensures \old(x) / 2 == \result; */
    int f(int x) { return x / 2; }""")
    assert run(out, -7) == -3 and run(out, 7) == 3 and run(out, INT_MAX) == INT_MAX // 2


def test_a_literal_in_a_contract_is_a_mathematical_integer(c):
    source = """/*@ predicate big(integer v) = v == 5000000000u; */
    /*@ ensures big(\\result); */ long f(void) { return %s; }"""
    assert run(c(source % "5000000000")) == 5000000000
    false_ensures(c(source % "705032704"))                    # 5000000000 reduced to 32 bits
    assert run(c(r"/*@ ensures \result > 0u - 1; */ int f(void) { return 0; }")) == 0


def test_predicates_and_terms_convert_both_ways(c):
    assert run(c(r"/*@ ensures \result == (x > 0); */ int f(int x) { return x > 0; }"), 3) == 1
    out = c(r"/*@ ensures \result == (b ? 1 : 0); */ int f(_Bool b) { return b; }")
    assert run(out, 1) == 1 and run(out, 0) == 0


def test_contract_over_out_pointers_arrays_and_logic(c):
    out = c(r"""/*@ predicate small(integer v) = 0 <= v <= 10; */
    /*@ requires \valid_read(a + (0..n-1)) && \valid(p) && n == 2 && \separated(p, a + (0..n-1));
        requires \forall integer i; 0 <= i < n ==> small(a[i]);
        requires \exists integer i; 0 <= i < n && a[i] == 3;
        ensures *p == a[0] + a[1]; ensures \result == (int) 4294967296 + 1; */
    int f(const int *a, int n, int *p) { *p = a[0] + a[1]; return 1; }""")
    assert run(out, (3, 4), 2) == (1, 7)
    assert run(out, (4, 4), 2) == "outside requires"
    assert run(out, (3, 11), 2) == "outside requires"


def test_quantifier_bounds_are_inclusive_or_exclusive_as_written(c):
    body = r"""requires \valid_read(a + (0..n-1)) && n == 2; */ int f(const int *a, int n) { return 0; }"""
    upper = c(r"/*@ requires \forall integer i; 0 <= i <= 1 ==> a[i] == 0;" + body)
    assert run(upper, (0, 1), 2) == "outside requires"
    lower = c(r"/*@ requires \forall integer i; 0 < i < 2 ==> a[i] == 0;" + body)
    assert run(lower, (5, 0), 2) == 0 and run(lower, (5, 1), 2) == "outside requires"


def test_a_quantifier_binder_hides_a_parameter(c):
    out = c(r"/*@ requires \forall integer x; 0 <= x < 3 ==> x < 10; */ int f(int x) { return x; }")
    assert run(out, 100) == 100


def test_behavior_requires_hold_only_under_every_assume(c):
    out = c(r"""/*@ behavior small: assumes x > 0; assumes x < 3; requires x == 1; */
    int f(int x) { return x; }""")
    assert run(out, 1) == 1 and run(out, 5) == 5 and run(out, -1) == -1
    assert run(out, 2) == "outside requires"


def test_complete_and_disjoint_behaviors_are_obligations(c):
    behaviors = r"""/*@ behavior a: assumes x > 0; ensures \result == 1;
        behavior b: assumes x %s; ensures \result == 1; %s behaviors a, b; */ int f(int x) { return 1; }"""
    complete = c(behaviors % ("< 0", "complete"))
    assert run(complete, 1) == 1
    false_ensures(complete, 0)
    disjoint = c(behaviors % ("> 1", "disjoint"))
    assert run(disjoint, 1) == 1
    false_ensures(disjoint, 2)
    false_ensures(c(behaviors.replace(" a, b; */", "; */") % ("< 0", "complete")), 0)


def test_assigns_that_lists_what_is_written_is_accepted(c):
    out = c(r"/*@ requires \valid(p); assigns *p; ensures *p == 1; */ void f(int *p) { *p = 1; }")
    assert run(out) == 1


def test_without_a_contract_only_definedness_is_stated(c):
    out = c("short f(short x) { return x; }")
    assert "ensures -32768 <= r and r <= 32767" in out.text
    assert any("definedness only" in n for n in out.notes)


def test_a_contradictory_requires_is_refused_by_the_harness(c):
    out = c(r"/*@ requires x > 0 && x < 0; ensures \result == 7; */ int f(int x) { return x / 0; }")
    assert harness.twin_for(out.task)[1] == "no-input"


# ------------------------------------------------------------ preprocessing

def test_an_annotation_sees_the_macros_live_at_its_place():
    out = translate(*recorded("macros_at_their_place"))
    assert run(out, 7) == 7 and run(out, 10) == "outside requires"


def test_limits_come_from_the_real_headers():
    assert run(translate(*recorded("limits"))) == ULONG_MAX


def test_stdbool_and_stdint_come_from_the_real_headers():
    out = translate(*recorded("stdbool"))
    assert run(out, 1, 255) == 1                       # b stays 1, x wraps to 0
    assert run(out, 1, 256) == "outside requires"


def test_includes_and_conditionals_are_the_compilers():
    assert run(translate(*recorded("branches"))) == 11


@pytest.mark.parametrize("name,reason", [("directive_after_a_comment", "preprocessor-comments"),
                                         ("a_pragma_that_changes_meaning", "pragma"), ("push_macro", "pragma"),
                                         ("function_macro_in_a_contract", "macro-function")])
def test_what_preprocessing_refuses(name, reason):
    assert refusal(*recorded(name)) == reason


def test_the_target_must_be_the_declared_one():
    assert refusal(*pair("int f(void) { return 0; }", __SIZEOF_LONG__="4")) == "target"
    assert refusal(*pair("int f(void) { return 0; }", __CHAR_UNSIGNED__="1")) == "target"


def test_only_known_pragmas_pass(c):
    assert run(c("#pragma GCC diagnostic push\nint f(void) { return 0; }")) == 0
    assert refusal(*pair("#pragma pack(1)\nint f(void) { return 0; }")) == "pragma"


def test_a_comment_on_a_pragma_line_is_no_change_of_code():
    code = "int f(void) { return 7; }\n"
    plain = '#pragma GCC diagnostic ignored "-W//x"\n' + code
    commented = '#pragma GCC diagnostic ignored "-W//x" // include_next\n' + code
    assert run(translate(plain, target() + '# 1 "f.c"\n' + commented, {"f.c": commented})) == 7
    other = commented.replace("-W//x", "-W//y")            # a string keeps its text
    assert refusal(plain, target() + '# 1 "f.c"\n' + other, {"f.c": other}) == "preprocessor-comments"


def test_the_sources_are_searched_outside_comments_and_strings():
    check = c_machine.check_sources
    check({"f.c"}, {"f.c": '// push_macro\nconst char *s = "pop_macro"; /* _Pragma */'})
    for text in ('#pragma pop_\\\nmacro("N")', '_Pragma("x")', "#pragma push_macro(\"N\")"):
        with pytest.raises(c_machine.Refused, match="pragma"):
            check({"f.c"}, {"f.c": text})
    with pytest.raises(c_machine.Refused, match="no source text"):
        check({"f.c", "g.h"}, {"f.c": ""})


def test_system_header_annotations_are_ignored_and_the_target_may_not_be_there():
    plain, commented, sources = pair("int f(void) { return 0; }")
    system = '# 1 "/usr/include/x.h" 3 4\n/*@ { */\n# 1 "f.c"\n'
    assert run(translate(plain, system + commented, sources)) == 0
    inside = target() + '# 1 "/usr/include/x.h" 3 4\nint f(void) { return 0; }\n'
    assert refusal("int f(void) { return 0; }", inside, {}) == "system-header"


def test_options_that_change_the_language_are_refused(monkeypatch, tmp_path):
    path = tmp_path / "f.c"
    path.write_text("int f(void) { return 0; }")
    monkeypatch.setenv("T_CC", "gcc -funsigned-char")
    with pytest.raises(c_machine.Refused, match="compiler-option"):
        c_machine.preprocess(path)
    monkeypatch.setenv("T_CC", "gcc")
    for option in ("-fwrapv", "-ftrapv", "-m32", "-include"):
        with pytest.raises(c_machine.Refused, match="compiler-option"):
            c_machine.preprocess(path, options=[option])
    with pytest.raises(c_machine.Refused, match="pragma"):
        c_machine.preprocess(path, defines=["P=_Pragma"])


def test_no_compiler_is_refused(monkeypatch):
    monkeypatch.delenv("T_CC", raising=False)
    monkeypatch.setattr(c_machine.shutil, "which", lambda name: None)
    with pytest.raises(c_machine.Refused, match="no-compiler"):
        c_machine.compiler()


def test_std_reaches_every_preprocessor_run_and_is_written(monkeypatch, tmp_path):
    path = tmp_path / "f.c"
    path.write_text("int f(void) { return 0; }")
    seen = []

    def fake(command, **kw):
        seen.append(command)
        out = b"mycc 1.0\n" if "--version" in command else b""
        return c_machine.subprocess.CompletedProcess(command, 0, out, b"")
    monkeypatch.setenv("T_CC", "mycc -pipe")
    monkeypatch.setattr(c_machine.subprocess, "run", fake)
    about = c_machine.preprocess(path, std="c17")[3]
    assert about == "preprocessed by mycc 1.0 with -std=c17"
    runs = [x for x in seen if "-E" in x]
    assert len(runs) == 2 and all(x[:2] == ["mycc", "-pipe"] and "-std=c17" in x for x in runs)


def fake_compiler(monkeypatch, syntax_exit, syntax_stderr, seen):
    """A compiler that preprocesses to nothing and whose -fsyntax-only run has the given result."""
    def fake(command, **kw):
        seen.append(command)
        if "-fsyntax-only" in command:
            return c_machine.subprocess.CompletedProcess(command, syntax_exit, b"", syntax_stderr)
        out = b"mycc 1.0\n" if "--version" in command else b""
        return c_machine.subprocess.CompletedProcess(command, 0, out, b"")
    monkeypatch.setenv("T_CC", "mycc -pipe")
    monkeypatch.setattr(c_machine.subprocess, "run", fake)


def test_a_file_the_compiler_rejects_is_refused_with_its_first_error(monkeypatch, tmp_path):
    path = tmp_path / "f.c"
    path.write_text("int f(void) { return 0 }")
    seen = []
    fake_compiler(monkeypatch, 1, b"f.c:1:24: warning: a\nf.c:1:25: error: expected ';' before '}'\n"
                  b"f.c:1:26: error: more\n", seen)
    with pytest.raises(c_machine.Refused) as got:
        c_machine.translate(path, "f")
    assert got.value.reason == "does-not-compile"
    assert got.value.detail == "f.c:1:25: error: expected ';' before '}'"
    # the same wrapper and options as the other runs, after the two preprocessor runs (the version is not asked
    # for once the file is refused)
    runs = [x for x in seen if "-E" in x or "-fsyntax-only" in x]
    assert [("-fsyntax-only" if "-fsyntax-only" in x else "-E") for x in runs] == ["-E", "-E", "-fsyntax-only"]
    assert all(x[:2] == ["mycc", "-pipe"] for x in runs)


def test_warnings_do_not_refuse_a_file_the_compiler_accepts(monkeypatch, tmp_path):
    path = tmp_path / "f.c"
    path.write_text("int f(void) { return 0; }")
    fake_compiler(monkeypatch, 0, b"f.c:1:5: warning: something\n", [])
    assert c_machine.preprocess(path)[3] == "preprocessed by mycc 1.0 with the compiler's default -std"


def test_command_line(monkeypatch, tmp_path, capsys):
    source = {}
    monkeypatch.setattr(c_machine, "preprocess", lambda *a: (*pair(source["f.c"]), "preprocessed by a test"))
    source["f.c"] = "int f(int x) { return x << x; }"
    assert c_machine.main([str(tmp_path / "f.c"), "--function", "f"]) == 1
    assert capsys.readouterr().out == "refused: shift: x << x f.c:1\n"
    source["f.c"] = "int f(int x) { return x + 1; }"
    assert c_machine.main([str(tmp_path / "f.c"), "--function", "f", "--sites"]) == 0
    captured = capsys.readouterr()
    assert '"method": "i32_add"' in captured.out and "preprocessed by a test" in captured.err


def compiler_refusal():
    """Why the compiler here cannot be used, or None: there may be none, or one for another machine."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "f.c"
        path.write_text("int f(int x) { return x; }\n", newline="\n")
        try:
            c_machine.translate(path, "f")
        except c_machine.Refused as r:
            if r.reason in ("no-compiler", "target"):
                return r.reason
        return None


@pytest.mark.skipif(compiler_refusal() is not None, reason="no C compiler for x86-64 Linux")
@pytest.mark.parametrize("name", ["macros_at_their_place", "limits", "stdbool", "branches",
                                  "directive_after_a_comment", "a_pragma_that_changes_meaning", "push_macro",
                                  "function_macro_in_a_contract"])
def test_the_recorded_pairs_match_the_compiler(name, tmp_path):
    for file, text in RECORDED[name][0].items():
        (tmp_path / file).write_text(text, newline="\n")

    def outcome(f):
        try:
            return f().text
        except c_machine.Refused as r:
            return r.reason
    assert outcome(lambda: c_machine.translate(tmp_path / "f.c", "f")) == outcome(lambda: translate(*recorded(name)))


# ------------------------------------------------------------ refusals

VALID_P = r"/*@ requires \valid(p); */ "
ARRAY = r"requires \valid_read(a + (0..n-1)); "
REFUSED = [
    ("call", "int g(int); int f(int x) { return g(x); }"),
    ("recursion", "int f(int x) { return f(x); }"),
    ("goto", "int f(int x) { goto out; out: return x; }"),
    ("switch-fallthrough", "int f(int x) { int r = 0; switch (x) { case 1: r = 1; case 2: r = 2; break; } return r; }"),
    ("shift", "int f(int x, int n) { return x >> n; }"),
    ("shift", "int f(int x) { x <<= x; return x; }"),
    ("shift-count", "int f(int x) { return x << 32; }"),
    ("shift-count", "int f(long x) { return x >> -1; }"),
    ("shift-count", "int f(char x) { x <<= 32; return x; }"),
    ("bit-operation", "int f(int x, int y) { return x & y; }"),
    ("bit-operation", "int f(int x, unsigned y) { return x ^ y; }"),
    ("bit-operation", "int f(int x) { x |= x; return x; }"),
    ("bit-operation", "/*@ ensures \\result == (x & x); */ int f(int x) { return x; }"),
    ("shift", "/*@ requires (x << x) > 0; */ int f(int x) { return x; }"),
    ("float-may-be-nan", "double f(double x) { return x; }"),
    ("int-to-float", "int f(int x) { float y = x; return x; }"),
    ("int-to-float", "int f(int x) { return x + 1.5; }"),
    ("literal", "int f(int x) { return x + 1.5f16; }"),
    ("literal", "int f(int x) { return x + 1lul; }"),
    ("struct", "struct s { int a; }; int f(int x) { struct s y; return x; }"),
    ("union", "int f(int x) { union u { int a; } y; return x; }"),
    ("volatile", "int f(int x) { volatile int y = x; return y; }"),
    ("volatile", "typedef volatile int vi; int f(int x) { vi y = x; return y; }"),
    ("volatile", "static volatile const int g = 1; int f(void) { return g; }"),
    ("volatile", "int f(int x) { volatile int y = x; return y; }\nint f(int);"),
    ("atomic", "typedef _Atomic int ai; int f(ai x) { return x; }"),
    ("attribute", "typedef int q __attribute__((__mode__(__QI__))); int f(q x) { return x; }"),
    ("attribute", "int f(int x) { int y __attribute__((unused)) = x; return y; }"),
    ("enum-type", "enum e { A }; int f(enum e x) { return 0; }"),
    ("character-constant", "int f(int x) { return x + 'a'; }"),
    ("type-name-reused", "typedef int T; int f(int T) { return (T)-1; }"),
    ("type-name-reused", "typedef long T; int f(char T) { return sizeof(T); }"),
    ("pointer-cast", "long f(int x) { return (long) (int *) x; }"),
    ("pointer", VALID_P + "long f(int *p) { *p = 0; return (long) p; }"),
    ("pointer", "int f(const int *p) { return *p; }"),
    ("pointer", "int f(int x) { int *p; return x; }"),
    ("pointer", "void f(int *p) { *p = 1; }"),
    ("pointer", r"/*@ requires \valid(p + (0..n-1)); */ void f(int *p, int n) { *p = n; }"),
    ("pointer", "typedef int *ip; int f(const ip p, int x) { *p = x; return x; }"),
    ("address-of", "int f(int x) { return &x != 0; }"),
    ("comma-expression", "int f(int x) { return (x, 1); }"),
    ("comma-expression", "int f(int x) { x = 1, x = 2; return x; }"),
    ("assignment-in-expression", "int f(int x) { int y = x++; return y; }"),
    ("assignment-in-expression", "int f(int x) { x = x++; return x; }"),
    ("assignment-in-expression", "int f(int x) { if (x = 1) return 1; return 0; }"),
    ("inline-assembly", 'int f(int x) { __asm__("nop"); return x; }'),
    ("local-array", "int f(int n) { int a[n]; return n; }"),
    ("local-typedef", "int f(int x) { typedef int T; return x; }"),
    ("loop-variant-missing", "int f(int x) { while (x > 0) x--; return x; }"),
    ("infinite-loop", "int f(int x) { /*@ loop variant 1; */ for (;;) { x = 0; } }"),
    ("loop-annotation", "int f(int x) { /*@ loop variant x; */ if (x) x = 0; return x; }"),
    ("loop-assigns", r"""int f(int n) { int s = 0;
        /*@ loop assigns \nothing; loop variant n - s; */ while (s < n) s++; return s; }"""),
    ("uninitialized-read", "int f(int x) { int y; if (x) y = 1; return y; }"),
    ("uninitialized-read", "int f(int x) { int y = y + 1; return y; }"),
    ("uninitialized-read", "int f(int x) { int y; /*@ loop variant x; */ while (x > 0) { y = 1; x--; } return y; }"),
    ("uninitialized-read", VALID_P + "void f(int x, int *p) { *p += x; }"),
    ("out-pointer-not-written", VALID_P + "void f(int x, int *p) { if (x) *p = 1; }"),
    ("return-value", "void f(int *p) { return 1; }".replace("void f", VALID_P + "void f")),
    ("array-write", VALID_P + "void f(int *p) { p[1] = 0; }"),
    ("global", "int g[3]; int f(void) { return g[0]; }"),
    ("pointer", "int *g; int f(void) { return *g; }"),
    ("global", "struct s { int a; } *g; int f(void) { return g->a; }"),
    ("assigns-missing", "static int g = 1; int f(int x) { g = x; return x; }"),
    ("global-initializer", "static const int t[2000] = {1}; int f(void) { return t[0]; }"),
    ("global-initializer", "static const int g = 2147483647 + 1; int f(void) { return g; }"),
    ("static-local", "int f(int x) { static int y = 0; return y; }"),
    ("extern", "int f(int x) { extern int y; return x; }"),
    ("result-count", "void f(int x) { }"),
    ("result-count", r"/*@ requires \valid(p) && \valid(q) && \separated(p, q); */"
                     "int f(int *p, int *q) { *p = 0; *q = 0; return 0; }"),
    ("missing-return", "int f(int x) { if (x) return 1; }"),
    ("expression-statement", "int f(int x) { x + 1; return x; }"),
    ("string-literal", 'int f(int x) { return "a"[0]; }'),
    ("unknown-name", "int f(int x) { return y; }"),
    ("assert-annotation", "int f(int x) { //@ assert x > 0;\n return x; }"),
    ("variadic", "int f(int x, ...) { return x; }"),
    ("redefinition", "int f(void) { return 0; } int f(void) { return 1; }"),
    ("array-parameter", "int f(int a[]) { return 0; }"),
    ("declarator", "int (*f(int x))(int) { return 0; }"),
    ("no-function", "int g(int x) { return x; }"),
    ("no-body", "int f(int x);"),
    # declarations and contracts
    ("declaration-mismatch", "int f(const int a[], int n); int f(int n) { return n; }"),
    ("declaration-mismatch", "int f(int); long f(int x) { return x; }"),
    ("declaration-mismatch", r"/*@ ensures \result == 0; */ int f(); int f(int x) { return 0; }"),
    ("contract-count", r"""/*@ ensures \result == x + 1; */ int f(int x);
        /*@ requires x < 100; */ int f(int x) { return x; }"""),
    ("contract-placement", r"/*@ ensures \result == 1; */ static const int K = 1; int f(void) { return K; }"),
    ("contract-placement", r"/*@ ensures \result == 1; */ typedef int T; int f(void) { return 1; }"),
    ("contract-placement", r"/*@ ensures \result == 1; */ struct s; int f(void) { return 1; }"),
    ("contract-placement", r"int f(void) { return 1; } /*@ ensures \result == 1; */"),
    ("contract-placement", r"int f(void) /*@ ensures \result == 1; */ { return 1; }"),
    ("contract-placement", r"/*@ ensures \result == 1; */ int g(void), f(void); int f(void) { return 1; }"),
    ("contract-names", r"/*@ ensures \result == x; */ int f(int); int f(int x) { return x; }"),
    ("contract-clause", "/*@ terminates \\true; */ int f(int x) { return x; }"),
    ("contract-clause", r"/*@ complete behaviors a; */ int f(int x) { return x; }"),
    ("contract-old-out", r"/*@ requires \valid(p); ensures *p == \old(*p); */ void f(int *p) { *p = 0; }"),
    ("separation-missing", r"""/*@ requires \valid(p) && \valid_read(a + (0..n-1)) && n > 0; */
        int f(const int *a, int n, int *p) { *p = 1; return a[0]; }"""),
    ("separation-missing", r"""/*@ requires \valid(p) && \valid(q); */ void f(int *p, int *q) { *p = 0; *q = 1; }"""),
    ("separation-missing", r"""/*@ requires \valid(p) && \valid_read(a + (0..n-1)) && \separated(p, a); */
        int f(const int *a, int n, int *p) { *p = 1; return 0; }"""),
    ("separated-shape", r"/*@ requires \valid(p) && \separated(p, p); */ void f(int *p) { *p = 1; }"),
    ("separated-shape", r"/*@ requires \valid(p) && \separated(p, x); */ void f(int *p, int x) { *p = x; }"),
    ("valid-shape", r"/*@ requires \valid_read(a + (0..n-1)); requires \valid_read(a + (0..m-1)); */"
                    "int f(const int *a, int n, int m) { return 0; }"),
    ("valid-shape", r"/*@ requires \valid(x); */ int f(int x) { return x; }"),
    ("assigns", r"/*@ requires \valid(p); assigns \nothing; */ void f(int *p) { *p = 1; }"),
    ("assigns", r"""/*@ requires \valid(p); behavior a: assumes x > 0; assigns \nothing; */
        void f(int *p, int x) { *p = x; }"""),
    ("assigns", r"/*@ requires \valid(p); assigns *p, elsewhere; */ void f(int *p) { *p = 1; }"),
    ("quantifier", "/*@ " + ARRAY + r"ensures \forall integer i; 0 <= i <= i ==> i == 0; */"
                   "int f(const int *a, int n) { return 0; }"),
    ("quantifier", r"/*@ requires \forall integer i; 0 <= i && x < 3 ==> i == 0; */ int f(int x) { return x; }"),
    ("quantifier", r"/*@ requires \forall integer i; 0 <= x < 3 ==> i == 0; */ int f(int x) { return x; }"),
    ("quantifier", r"/*@ requires \forall integer i, j; 0 <= i < j ==> i == 0; */ int f(int x) { return x; }"),
    ("logic-label", r"/*@ ensures \at(x, Mid) == 0; */ int f(int x) { return x; }"),
    ("logic-function", r"/*@ predicate p(integer v) = v > y; */ /*@ ensures p(1); */ int f(int y) { return y; }"),
    ("logic-function", r"""/*@ predicate q(integer v) = v > 0; predicate p(integer v) = q(v); */
        /*@ ensures p(1); */ int f(void) { return 0; }"""),
    ("contract-result", r"/*@ requires \result > 0; */ int f(void) { return 0; }"),
]


@pytest.mark.parametrize("reason,source", REFUSED, ids=[f"{r}-{i}" for i, (r, _) in enumerate(REFUSED)])
def test_refused_by_name(reason, source):
    with pytest.raises(c_machine.Refused) as got:
        translate(*pair(source))
    assert got.value.reason == reason, str(got.value)


# ------------------------------------------------------------ enumerations

def ce(source, **macros):
    """A translation whose compiler gives enumerations the unsigned int rule (no negative constant: unsigned int; one:
    int), as GCC and Clang do."""
    return translate(*pair(source, **macros), enum_rule=lambda: True)


def test_enum_constants_take_the_values_c_gives_them():
    out = ce("enum { A, B = 5, C, D = -1, E, F = A + 10 }; int f(void) { return C * 100 + E * 10 + F; }")
    assert run(out) == 6 * 100 + 0 * 10 + 10


def test_enum_constant_is_an_int_before_c23():
    assert run(ce("enum { A = 1 }; int f(void) { return A - 2 < 0; }")) == 1


def test_enum_constant_in_a_contract_and_a_loop_annotation():
    out = ce(r"""enum { N = 3 }; /*@ ensures \result == N; */ int f(void) {
        int i = 0; /*@ loop invariant 0 <= i && i <= N; loop variant N - i; */ while (i < N) { i++; } return i; }""")
    assert run(out) == 3


def test_enum_constant_is_an_array_extent():
    out = ce(r"enum { N = 2 }; static const int t[N] = {7, 8}; /*@ requires 0 <= i < N; */ int f(int i) { return t[i]; }")
    assert run(out, 1) == 8


def test_enum_value_is_unsigned_int_when_no_constant_is_negative():
    out = ce("enum e { A, B }; int f(enum e x) { return x - 1 > 0; }")
    assert run(out, 0) == 1
    assert run(out, 2) == 1


def test_enum_parameter_takes_the_whole_range_of_its_type():
    out = ce("enum e { A }; int f(enum e x) { return x == x; }")
    assert run(out, 4294967295) == 1
    assert run(out, 4294967296) == "outside requires"
    assert run(out, -1) == "outside requires"


def test_enum_with_a_negative_constant_is_an_int():
    out = ce("enum e { N = -1, P = 1 }; int f(enum e x) { return x < 0; }")
    assert run(out, -1) == 1
    assert run(out, 2147483647) == 0
    assert run(out, -2147483648) == 1


def test_enum_typedef_local_and_cast_use_the_enum_type():
    out = ce("enum e { A, B }; typedef enum e T; int f(T x) { enum e y = (enum e)(x - 1); return y > 0; }")
    assert run(out, 0) == 1


def test_enum_type_without_the_compiler_answer_is_refused():
    assert refusal(*pair("enum e { A }; int f(enum e x) { return 0; }")) == "enum-type"


def test_enum_type_the_compiler_does_not_give_the_rule_is_refused():
    with pytest.raises(c_machine.Refused) as got:
        translate(*pair("enum e { A }; int f(enum e x) { return 0; }"), enum_rule=lambda: False)
    assert got.value.reason == "enum-type"


ENUM_REFUSED = [
    ("enum-scope", "int f(int x) { enum { A = 1 } e; return x; }"),
    ("enum-constant", "enum { A = 1 }; int f(int A) { return A; }"),
    ("enum-constant", "enum { A = 2147483647 + 1 }; int f(void) { return A; }"),
    ("enum-constant", "enum { A = 4294967295u }; int f(void) { return A; }"),
    ("enum-constant", "int g(void); enum { A = g() }; int f(void) { return A; }"),
    ("enum-constant", "enum { A }; enum { A }; int f(void) { return A; }"),
    ("enum-attribute", "enum __attribute__((packed)) e { A }; int f(enum e x) { return 0; }"),
    ("enum-fixed-type", "enum e : int { A }; int f(void) { return A; }"),
    ("enum-pointer", "enum e { A }; int f(enum e *p) { return 0; }"),
    ("enum-constant", "enum { A = 1 }; typedef int A; int f(void) { return A; }"),
    ("enum-constant", "enum { A = 1 }; static const int A = 2; int f(void) { return A; }"),
]


def test_enum_value_with_a_suffix_inside_an_expression_is_read():
    assert run(ce("enum { A = 2u + 1 }; int f(void) { return A - 4 < 0; }")) == 1


def test_enum_under_c23_is_refused_by_name():
    with pytest.raises(c_machine.Refused) as got:
        translate(*pair("enum { A = 1 }; int f(void) { return A; }", __STDC_VERSION__="202311L"), enum_rule=lambda: True)
    assert got.value.reason == "enum-c23"


def test_enum_bit_field_is_refused_by_name():
    src = ("enum e { A }; struct s { enum e x : 2; int y; }; "
           "/*@ requires \\valid_read(p); */ int f(struct s *p) { return p->x; }")
    with pytest.raises(c_machine.Refused) as got:
        translate(*pair(src), enum_rule=lambda: True)
    assert got.value.reason == "bit-field-type"


# An enumeration that cannot be taken is remembered with its reason. Its constants and tag are unusable where they are
# named, and nothing else in the file is refused for it.
ODD = "enum odd { OA = 4294967295u }; "
LAZY_REFUSED = [
    ("enum-constant", ODD + "int f(void) { return OA; }"),
    ("enum-constant", ODD + "int f(enum odd x) { return 0; }"),
    ("enum-constant", ODD + "\nstruct s { enum odd x; }; /*@ requires \\valid_read(p); */ int f(struct s *p) { return p->x; }"),
    ("enum-constant", ODD + "typedef enum odd T; int f(T x) { return 0; }"),
    ("enum-constant", ODD + "enum { N = OA + 1 }; int f(void) { return N; }"),
    ("enum-constant", ODD + "static const int t[OA] = {1}; int f(void) { return t[0]; }"),
    ("enum-constant", ODD + "static const int OA = 3; int f(void) { return OA; }"),
]


def test_an_unused_odd_enumeration_does_not_matter():
    assert run(ce(ODD + "int f(int x) { return x; }"), 3) == 3


@pytest.mark.parametrize("reason,source", LAZY_REFUSED, ids=[f"lazy-{i}" for i in range(len(LAZY_REFUSED))])
def test_odd_enumeration_refused_where_it_is_used(reason, source):
    with pytest.raises(c_machine.Refused) as got:
        translate(*pair(source), enum_rule=lambda: True)
    assert got.value.reason == reason, str(got.value)
    assert "f.c:1" in got.value.where, got.value.where

@pytest.mark.parametrize("reason,source", ENUM_REFUSED, ids=[f"{r}-{i}" for i, (r, _) in enumerate(ENUM_REFUSED)])
def test_enum_refused_by_name(reason, source):
    with pytest.raises(c_machine.Refused) as got:
        translate(*pair(source), enum_rule=lambda: True)
    assert got.value.reason == reason, str(got.value)


# ------------------------------------------------------------ break and continue

def test_break_leaves_its_loop_and_the_code_after_runs(c):
    out = c("int f(int x) { int r = 0; /*@ loop variant x; */ while (x > 0) { if (x == 3) break; x--; } "
            "r = x; return r; }")
    assert run(out, 10) == 3
    assert run(out, 2) == 0


def test_break_in_a_while_true_ends_the_loop(c):
    out = c("int f(int x) { /*@ loop variant x; */ while (1) { if (x == 0) break; x--; } return x; }")
    assert run(out, 4) == 0


def test_continue_runs_the_for_step_first(c):
    out = c("int f(int n) { int s = 0; /*@ loop invariant 0 <= i && i <= n && 0 <= s; loop assigns s, i; "
            "loop variant n - i; */ for (int i = 0; i < n; i++) { if (i % 2) continue; s += i; } return s; }")
    assert run(out, 5) == 0 + 2 + 4


def test_continue_in_a_while_checks_the_variant_at_its_place(c):
    out = c("int f(int x) { int s = 0; /*@ loop variant x; */ while (x > 0) { x--; if (x % 2) continue; s++; } "
            "return s; }")
    assert run(out, 5) == 3


def test_break_inside_an_inner_loop_belongs_to_the_inner_loop(c):
    out = c("int f(void) { int c = 0; /*@ loop variant 3 - i; loop invariant 0 <= i && i <= 3 && c == i; "
            "loop assigns c, i; */ for (int i = 0; i < 3; i++) { /*@ loop variant 3 - j; */ "
            "for (int j = 0; j < 3; j++) { if (j == 1) break; } c++; } return c; }")
    assert run(out) == 3


# ------------------------------------------------------------ switch

def test_switch_takes_the_list_of_its_label_and_default_otherwise(c):
    out = c("int f(int x) { int r = 0; switch (x) { case 1: r = 10; break; case 2: case 3: r = 20; break; "
            "default: r = 30; } return r; }")
    assert [run(out, v) for v in (1, 3, 7)] == [10, 20, 30]


def test_switch_without_a_match_or_default_runs_nothing(c):
    out = c("int f(int x) { int r = 5; switch (x) { case 1: r = 10; break; } return r; }")
    assert run(out, 2) == 5 and run(out, 1) == 10


def test_case_constants_are_converted_to_the_promoted_type(c):
    out = c("int f(unsigned int u) { switch (u) { case -1: return 1; default: return 0; } }")
    assert run(out, 4294967295) == 1 and run(out, 0) == 0


def test_continue_in_a_switch_belongs_to_the_loop(c):
    out = c("int f(int x) { int s = 0; /*@ loop variant x; */ while (x > 0) { x--; "
            "switch (x % 2) { case 0: continue; default: s++; break; } } return s; }")
    assert run(out, 5) == 2


def test_break_of_the_switch_leaves_only_the_switch(c):
    out = c("int f(int x) { int s = 0; /*@ loop variant x; */ while (x > 0) { x--; "
            "switch (x) { case 1: break; default: s++; } } return s; }")
    assert run(out, 3) == 2


SWITCH_REFUSED = [
    ("switch-duplicate-case", "int f(int x) { switch (x) { case 1: break; case 1: break; } return x; }"),
    ("switch-default", "int f(int x) { switch (x) { default: break; default: break; } return x; }"),
    ("switch-break-placement", "int f(int x) { int r = 0; switch (x) { case 1: if (r) break; r = 1; break; } return r; }"),
    ("switch-declaration", "int f(int x) { switch (x) { case 1: int y = 2; break; } return x; }"),
    ("case", "int f(int x) { int r = 0; switch (x) { case 1: if (x) { case 2: r = 1; } break; } return r; }"),
]


@pytest.mark.parametrize("reason,source", SWITCH_REFUSED, ids=[f"{r}-{i}" for i, (r, _) in enumerate(SWITCH_REFUSED)])
def test_switch_refused_by_name(reason, source):
    with pytest.raises(c_machine.Refused) as got:
        translate(*pair(source))
    assert got.value.reason == reason, str(got.value)


def test_continue_skipping_the_end_still_owes_the_test_obligation(c):
    # the test k + i overflows on the iteration after the continue; that test is owed before it runs
    out = c("int f(int k, int i, int n) { int s = 0; /*@ loop variant n - i; */ "
            "while (k + i <= n) { i++; if (i == 3) continue; s = i; } return s; }")
    assert run(out, 2147483645, 0, 2147483647) == UNDEFINED


def test_continue_in_a_for_still_owes_the_test_obligation(c):
    out = c("int f(int k, int n) { int s = 0; /*@ loop variant n - i; loop assigns s, i; */ "
            "for (int i = 0; k + i <= n; i++) { if (i == 3) continue; s = i; } return s; }")
    assert run(out, 2147483644, 2147483647) == UNDEFINED


def test_continue_in_a_switch_in_a_loop_still_owes_the_test_obligation(c):
    out = c("int f(int k, int i, int n) { int s = 0; /*@ loop variant n - i; */ "
            "while (k + i <= n) { i++; switch (i) { case 3: continue; default: s = i; } } return s; }")
    assert run(out, 2147483645, 0, 2147483647) == UNDEFINED


def test_continue_runs_the_step_in_the_scope_of_the_for(c):
    # the step `i += k` is the parameter k; the body's own k is not in scope there
    out = c("int f(int k) { int c = 0; /*@ loop variant 5 - i; loop assigns c, i; */ "
            "for (int i = 0; i < 5; i += k) { c++; int k = 1; if (i >= 0) continue; c = 100; } return c; }")
    assert run(out, 2) == 3


ENUM_AFTER_BRACE = [
    "enum e { A, B } __attribute__((packed)); int f(void) { return B; }",
    "enum e { A, B } __attribute__((packed)) v; int f(void) { return B; }",
    "enum e { A, B } __attribute__((packed)); typedef enum e T; int f(T x) { return 0; }",
    "enum e { A, B } __attribute__((packed)); int g(void); int f(void) { return B; }",
    "enum e { A, B } __attribute__((packed)); int f(enum e x) { return 0; }",
]


@pytest.mark.parametrize("source", ENUM_AFTER_BRACE, ids=[f"after-brace-{i}" for i in range(len(ENUM_AFTER_BRACE))])
def test_enum_attribute_after_the_brace_is_refused_by_name(source):
    with pytest.raises(c_machine.Refused) as got:
        translate(*pair(source), enum_rule=lambda: True)
    assert got.value.reason == "enum-attribute", str(got.value)


def test_enumerator_with_the_most_negative_int_is_an_int_in_a_conversion(c):
    # M + 0u is unsigned 2147483648, so it shifts to 1; a long M would shift to -1
    out = c("enum { M = -2147483647 - 1 }; int f(unsigned int u) { switch (u) { case (M + 0u) >> 31: return 1; "
            "default: return 0; } }")
    assert run(out, 1) == 1 and run(out, 0) == 0


BOOLEAN_NAMES = [
    "enum { true = 1 }; int f(void) { return true; }",
    "enum { false = 0 }; int f(void) { return false; }",
    "static const int true = 1; int f(void) { return true; }",
    r"enum { true, false }; /*@ ensures \result == true; */ int f(void) { return 1; }",
    r"static const int false = 1; /*@ ensures \result == false; */ int f(void) { return 0; }",
]


@pytest.mark.parametrize("source", BOOLEAN_NAMES, ids=[f"boolean-name-{i}" for i in range(len(BOOLEAN_NAMES))])
def test_true_and_false_as_constants_are_refused_before_c23(source):
    with pytest.raises(c_machine.Refused) as got:
        translate(*pair(source), enum_rule=lambda: True)
    assert got.value.reason == "enum-constant", str(got.value)


BREAK_REFUSED = [
    ("exit-outside-loop", "int f(int x) { break; return x; }"),
    ("do-while-exit", "int f(int x) { /*@ loop variant x; */ do { if (x == 0) break; x--; } while (x > 0); return x; }"),
]


@pytest.mark.parametrize("reason,source", BREAK_REFUSED, ids=[f"{r}-{i}" for i, (r, _) in enumerate(BREAK_REFUSED)])
def test_break_or_continue_refused_by_name(reason, source):
    with pytest.raises(c_machine.Refused) as got:
        translate(*pair(source))
    assert got.value.reason == reason, str(got.value)


# ------------------------------------------------------------ struct parameters

def names(out):
    return [p["name"] for p in out.task["params"]]


S = "struct S { int a; unsigned b; long c; };\n"


def test_a_suffixed_zero_is_a_number_not_a_null_pointer(c):
    assert run(c("int f(int a) { return 0u + a == 1; }"), 1) == 1
    assert run(c("long f(long a) { return a - 0ul < 0L; }"), 5) == 0


def test_a_field_read_by_pointer_is_a_parameter_with_its_range(c):
    out = c(S + r"""/*@ requires \valid_read(p); ensures \result == p->a; */
    int f(const struct S *p, int k) { return k ? p->a : p->b; }""")
    assert names(out) == ["p_a", "p_b", "k"]
    assert "p_a is p->a" in out.notes and any("holds a value of its type" in n for n in out.notes)
    assert run(out, -7, 1, 1) == -7
    assert run(out, 2147483648, 0, 1) == "outside requires"
    assert run(out, 0, 4294967296, 0) == "outside requires"


def test_a_struct_by_value_is_local_and_its_writes_are_not_results(c):
    out = c(S + r"""/*@ ensures \result == s.a + 1 && s.a <= 10; requires s.a <= 10; */
    int f(struct S s) { s.a += 1; return s.a; }""")
    assert names(out) == ["s_a"] and "s_a is s.a" in out.notes
    assert run(out, 3) == 4                  # in the ensures s.a is still the value passed in
    assert run(out, 11) == "outside requires"


def test_written_fields_are_results_in_declaration_order(c):
    head = S + r"/*@ requires \valid(p); assigns p->a, p->b, p->c; */ "
    one = c(S + r"/*@ requires \valid(p); assigns p->b; */ void f(struct S *p) { p->b = 5; }")
    assert run(one, 0) == 5
    two = c(head + "void f(struct S *p) { p->c = 3; p->a = 1; }")
    assert run(two, 0, 0) == (1, 3)
    three = c(head + "int f(struct S *p) { p->c = 3; p->b = 2; p->a = 1; return 9; }")
    assert run(three, 0, 0, 0) == (9, 1, 2, 3)
    assert "datatype Out = Out(ret: int, p_a: int, p_b: int, p_c: int)" in three.text


def test_a_field_written_on_some_paths_keeps_its_entry_value_on_the_others(c):
    out = c(S + r"""/*@ requires \valid(p); assigns p->a; ensures k == 0 ==> p->a == \old(p->a); */
    void f(struct S *p, int k) { if (k) p->a = 1; }""")
    assert names(out) == ["p_a", "k"]
    assert run(out, 42, 0) == 42 and run(out, 42, 1) == 1


B = """struct B { signed int s3 : 3; unsigned u3 : 3; int p3 : 3; unsigned one : 1; _Bool yes : 1;
    signed char c4 : 4; unsigned u32 : 32; unsigned : 2; unsigned w : (sizeof(int) * 8 - 27); };
"""


def test_bit_fields_have_their_width_and_sign(c):
    out = c(B + r"""/*@ requires \valid_read(b); */
    int f(const struct B *b) { return b->s3 + b->u3 + b->p3 + b->one + b->yes + b->c4 + b->w; }""")
    lows, highs = (-4, 0, -4, 0, 0, -8, 0), (3, 7, 3, 1, 1, 7, 31)       # plain `int : 3` is signed
    assert run(out, *lows) == -16 and run(out, *highs) == 53
    for i in range(7):
        for wrong in (lows[i] - 1, highs[i] + 1):
            assert run(out, *(highs[:i] + (wrong,) + highs[i + 1:])) == "outside requires"


def test_a_bit_field_store_reduces_to_its_width(c):
    head = B + r"/*@ requires \valid(b); assigns *b; */ void f(struct B *b, int x) "
    assert run(c(head + "{ b->s3 = x; }"), 0, 7) == -1
    assert run(c(head + "{ b->u3 = x; }"), 0, 9) == 1
    assert run(c(head + "{ b->one = x; }"), 0, 2) == 0          # an unsigned bit: modulo 2
    assert run(c(head + "{ b->yes = x; }"), 0, 2) == 1          # a _Bool bit: nonzero
    assert run(c(head + "{ b->c4 = x; }"), 0, 8) == -8
    assert run(c(head + "{ b->u3++; }"), 7, 0) == 0
    assert run(c(head + "{ b->yes--; }"), 0, 0) == 1


def test_a_narrow_bit_field_promotes_to_int(c):
    head = B + r"/*@ requires \valid_read(b); */ int f(const struct B *b) "
    assert run(c(head + "{ return b->u3 - 8 < 0; }"), 0) == 1
    assert run(c(head + "{ return b->u32 - 1 < 0; }"), 0) == 0   # as wide as unsigned int, so it stays unsigned


NESTED = """typedef struct node node_t;
struct in { short x; short y; };
struct node { int n; struct in first; union { int i; float g; } u; struct { char tag; struct { int deep; }; };
    struct in second; node_t *next; int table[4]; };
"""


def test_embedded_and_unnamed_structs_and_typedef_names(c):
    out = c(NESTED + r"""/*@ requires \valid_read(p); */
    int f(node_t *p) { return p->second.y + (*p).first.x + p->tag + p->deep; }""")
    assert names(out) == ["p_first_x", "p_tag", "p_deep", "p_second_y"]      # declaration order
    assert run(out, 1, 2, 3, 4) == 10


def test_a_tag_declared_later_and_a_packed_struct(c):
    out = c(r"""struct S; /*@ requires \valid_read(p); */ int f(struct S *p);
    struct __attribute__((__packed__)) S { int a; }; int f(struct S *p) { return p->a; }""")
    assert run(out, 8) == 8


P = "struct P { int *a; int *b; void (*cb)(int); struct P *next; };\n"


def test_a_member_that_cannot_be_read_does_not_hide_the_others(c):
    source = "struct S { int a; unknown_t u; __int128 w; int (*g[2])(int); int b; };\n" + R
    assert run(c(source + "int f(struct S *p) { return p->a + p->b; }"), 1, 2) == 3


def test_only_an_untagged_struct_spelled_in_place_lends_its_members(c):
    for member in ("T;", "struct U { signed char x; };", "struct V;"):
        out = c("typedef struct { signed char x; } T; struct V { signed char x; };\n"
                "struct S { %s int x; };\n" % member + R + "int f(struct S *p) { return p->x; }")
        assert run(out, 1000) == 1000, member          # x is the int, not a signed char


def test_a_const_unnamed_member_lends_const_fields(c):
    source = "struct S { const struct { struct { int x; }; }; int y; };\n"
    assert run(c(source + R + "int f(struct S *p) { return p->x; }"), 4) == 4
    assert refusal(*pair(source + W + "void f(struct S *p) { p->x = 1; }")) == "const-write"


def test_an_unread_struct_without_valid_is_one_object_to_separate(c):
    source = ("struct S { int x; };\n/*@ requires \\valid(p) && \\separated(p, q); assigns p->x; ensures p->x == 1; */\n"
              "void f(struct S *p, struct S *q) { p->x = 1; }")
    assert run(c(source), 0) == 1


def test_of_nested_labels_the_innermost_decides(c):
    # each inner term is the value now, at the end of the function: the claim `== \old(...)` is false there
    for inner in (r"\at(\at(p->x, Here), Pre)", r"\old(\at(p->x, Here))", r"\at(\at((*p).x, Here), Old)"):
        out = c("struct S { int x; };\n" + W + "/*@ ensures %s == \\old(p->x); */ void f(struct S *p) { p->x = 1; }" % inner)
        false_ensures(out, 7)
    out = c(r"""/*@ requires \valid(o); ensures \old(\at(*o, Here)) == 1; */ void f(int *o) { *o = 1; }""")
    assert run(out) == 1
    for inner, state in ((r"\at(\at(x, Here), Pre)", "x_1"), (r"\old(\at(x, Here))", "x_1"),
                         (r"\at(\at(x, Pre), Here)", "x")):
        out = c("int f(int x) { /*@ loop invariant %s <= 100; loop variant x; */ while (x > 0) x--; return x; }" % inner)
        assert "invariant %s <= 100\n" % state in out.text, inner
    out = c("struct S { int *a; };\n" + W + r"/*@ ensures \at(\at(p->a, Here), Pre) == \null; */ "
            "void f(struct S *p) { p->a = 0; }")
    assert run(out, 7) == 0


def test_assigns_from_is_refused_by_name():
    source = "struct S { int x; };\n/*@ requires \\valid(p); assigns p->x \\from p->x; */ void f(struct S *p) { p->x = 1; }"
    assert refusal(*pair(source)) == "assigns-from"


def test_a_pointer_field_ranges_over_all_64_bit_values(c):
    out = c("struct S { int *a; };\n" + R + "int f(struct S *p) { return p->a != 0; }")
    assert run(out, 4294967296) == 1 and run(out, ULONG_MAX) == 1
    assert run(out, ULONG_MAX + 1) == "outside requires"


def test_a_pointer_field_at_pre_is_its_entry_value(c):
    out = c("struct S { int *a; };\n" + W + r"/*@ ensures \at(p->a, Pre) == \null; */ void f(struct S *p) { p->a = 0; }")
    false_ensures(out, 7)


def test_a_field_named_like_a_local_gets_its_own_name(c):
    out = c("struct S { int a; };\n" + R + "int f(struct S *p) { int p_a = 1; return p->a + p_a; }")
    assert names(out) != ["p_a"] and run(out, 5) == 6


def test_a_field_only_a_behavior_names_is_an_input(c):
    out = c("struct S { int a; int b; };\n" + R + r"""/*@ behavior k: assumes p->b > 0; ensures \result == p->a; */
    int f(struct S *p) { return p->a; }""")
    assert names(out) == ["p_a", "p_b"]


def test_a_parenthesized_declarator_does_not_hide_the_other_members(c):
    source = "struct S { int (*x), y; int (*z); int w; };\n" + R
    assert run(c(source + "int f(struct S *p) { return p->w; }"), 5) == 5
    assert refusal(*pair(source + "int f(struct S *p) { return p->y; }")) == "declarator"


def test_a_parameter_name_in_a_skipped_member_is_not_a_member(c):
    for member in ("unknown_t (*fn)(int x, int y);", "unknown_t (*g[2])(int x);", "unknown_t h(int x, int y);"):
        out = c("struct S { %s int x; int y; };\n" % member + R + "int f(struct S *p) { return p->x + p->y; }")
        assert run(out, 1, 2) == 3, member


def test_an_attribute_of_a_struct_type_is_not_one_of_the_member(c):
    out = c("struct S { struct in { int x; } __attribute__((__aligned__(8))) m; };\n" + R
            + "int f(struct S *p) { return p->m.x; }")
    assert run(out, 4) == 4


def test_a_field_only_a_loop_annotation_names_is_an_input(c):
    out = c(S + r"""/*@ requires \valid_read(p); */ int f(struct S *p, int n) {
      /*@ loop invariant p->b == \at(p->b, Pre); loop variant n; */ while (n > 0) n--; return n; }""")
    assert names(out) == ["p_b", "n"]


def test_pointer_fields_are_copied_and_compared_with_null(c):
    out = c(P + r"""/*@ requires \valid(p); assigns *p;
        ensures p->b == \old(p->a); ensures p->a == \null; ensures p->next == 0; */
    int f(struct P *p) { int had = p->a != (void *) 0; p->b = p->a; p->a = 0; p->next = 0;
        if (p->cb) return had; return !p->b; }""")
    assert names(out) == ["p_a", "p_b", "p_cb", "p_next"]
    assert run(out, 5, 6, 0, 7) == (0, 0, 5, 0)
    assert run(out, 5, 6, 1, 7) == (1, 0, 5, 0)


def test_contract_terms_name_fields_at_entry_and_exit(c):
    out = c(S + r"""/*@ requires \valid(p) && p->a >= 0 && (*p).a < 100;
        assigns *p;
        behavior z: assumes p->a == 0; ensures p->a == 1;
        ensures p->a == \old(p->a) + 1 && p->b == \at(p->a, Pre) && (*p).c == 5; */
    void f(struct S *p) { p->b = p->a; p->a += 1; p->c = 5; }""")
    assert run(out, 0, 9, 9) == (1, 0, 5) and run(out, 4, 9, 9) == (5, 4, 5)
    assert run(out, 100, 0, 0) == "outside requires"


def test_a_field_only_the_contract_names_is_an_input_and_unchanged(c):
    out = c(S + r"""/*@ requires \valid(p); assigns p->a; ensures p->c == \old(p->c) && p->c == 3; requires p->c == 3; */
    void f(struct S *p) { p->a = 0; }""")
    assert names(out) == ["p_a", "p_c"]
    assert run(out, 7, 3) == 0


def test_loops_over_fields(c):
    out = c(S + r"""/*@ requires \valid(p) && 0 <= p->a <= 5; assigns p->a, p->b; ensures p->a == 0; */
    void f(struct S *p) {
      /*@ loop invariant 0 <= p->a <= \at(p->a, Pre); loop assigns p->a, p->b; loop variant p->a; */
      while (p->a > 0) { p->b++; p->a--; } }""")
    assert run(out, 3, 10) == (0, 13)
    assert "invariant 0 <= p_a_1 and p_a_1 <= p_a" in out.text
    inner = """struct T { struct { int x, y; } in; };\n/*@ requires \\valid(p); assigns %s; */
    void f(struct T *p) { /*@ loop assigns %s; loop variant 2 - p->in.x; */ while (p->in.x < 2) p->in.x++; }"""
    for listed in ("p->in", "*p", "p->in.x"):
        assert run(c(inner % (listed, listed)), 0) == 2


def test_names_differ_in_more_than_letter_case(c):
    out = c("struct S { int a; int A; };\n"
            r"/*@ requires \valid_read(P); */ int f(struct S *P, int p_A) { return P->a + P->A * 10 + p_A * 100; }")
    assert len({n.lower() for n in names(out)}) == 3
    assert run(out, 1, 2, 3) == 321


def test_a_struct_parameter_may_hide_its_typedef(c):
    out = c(r"""typedef struct q { int fill; } q;
    /*@ requires \valid(q); assigns q->fill; */ void f(q *q) { q->fill = 1; }""")
    assert run(out, 0) == 1


def test_sites_name_the_field(c):
    out = c(S + r"/*@ requires \valid_read(p); */ int f(struct S *p) { return p->a + 1; }")
    assert kinds(out) == [("signed-overflow", "i32_add", "p->a + 1")]


def test_out_pointers_beside_a_struct(c):
    out = c(S + r"""/*@ requires \valid_read(p) && \valid(o) && \separated(p, o); */
    void f(struct S *p, int *o) { *o = p->a; }""")
    assert run(out, 6) == 6


def test_a_struct_not_read_needs_nothing(c):
    assert run(c(S + "int f(struct S *p, int x) { return x; }"), 3) == 3


def test_unsigned_bit_fields_option_is_refused(monkeypatch, tmp_path):
    path = tmp_path / "f.c"
    path.write_text("int f(void) { return 0; }")
    monkeypatch.setenv("T_CC", "gcc -funsigned-bitfields")
    with pytest.raises(c_machine.Refused, match="compiler-option"):
        c_machine.preprocess(path)


R = r"/*@ requires \valid_read(p); */ "
W = r"/*@ requires \valid(p); assigns *p; */ "
M = """struct in { int x; };
struct M { int a; const int k; union { int i; float g; } u; union { int n; long m; }; int arr[4]; int flex[];
    volatile int v; _Atomic int at; float r; enum { E1 } e; struct in in; struct in *pin; int *q; char *z;
    long big : 3; int odd : 2 * N; struct later *l; struct later by; int b : 3; };
"""
STRUCT_REFUSED = [
    # accesses the model cannot say
    ("address-of", R + "int f(struct M *p) { return &p->a != 0; }"),
    ("address-of", W + "void f(struct M *p) { p->q = &p->a; }"),
    ("array-field", R + "int f(struct M *p) { return p->arr[0]; }"),
    ("array-field", R + "int f(struct M *p) { return p->flex[0]; }"),
    ("array-field", W + "void f(struct M *p) { p->q = p->arr; }"),
    ("pointer", R + "int f(struct M *p) { return p[0].a; }"),
    ("pointer", R + "int f(struct M *p) { return p + 1 != 0; }"),
    # M holds a `struct in` by value, so no table of `struct in` may stand beside M's
    ("embedded-object", R + "int f(struct M *p) { return p->pin->x; }"),
    ("pointer-field-deref", R + "int f(struct M *p) { return *p->q; }"),
    ("pointer-field-deref", R + "int f(struct M *p) { return p->q[1]; }"),
    ("embedded-object", R + "int f(struct M *p) { return (*p->pin).x; }"),
    ("pointer-field-deref", W + "int f(struct M *p) { *p->q = 1; return 0; }"),
    ("pointer-comparison", R + "int f(struct M *p) { return p->q == p->q; }"),
    ("pointer-comparison", R + "int f(struct M *p) { return p->q < 0; }"),
    ("pointer-comparison", "/*@ requires \\valid_read(p); ensures p->q > \\null; */ int f(struct M *p) { return 0; }"),
    ("pointer-arithmetic", R + "int f(struct M *p) { return p->q + 1 != 0; }"),
    ("pointer-arithmetic", W + "void f(struct M *p) { p->q++; }"),
    ("pointer-cast", R + "long f(struct M *p) { return (long) p->q; }"),
    ("pointer-value", R + "int f(struct M *p) { _Bool b = p->q; return b; }"),
    ("pointer-value", R + "int f(struct M *p) { return -p->q; }"),
    ("pointer-value", W + "void f(struct M *p) { p->q = 1; }"),
    ("pointer-value", W + "void f(struct M *p, int c) { p->q = c ? p->q : 0; }"),
    ("pointer-value", r"/*@ requires \valid(p) && \valid_read(o) && \separated(p, o); assigns *p; */"
                      "void f(struct M *p, struct M *o) { p->pin = o; }"),
    ("pointer-type", W + "void f(struct M *p) { p->q = p->z; }"),
    ("pointer-type", "/*@ requires \\valid_read(p); ensures p->q == p->z; */ int f(struct M *p) { return 0; }"),
    ("union", "struct Z { union { int i; long l; } u; }; " + R + "int f(struct Z *p) { return p->u.i + p->u.l; }"),
    ("union", R + "int f(struct M *p) { return p->n + p->m; }"),
    ("union", R + "int f(struct M *p) { return p->u != 0; }"),
    ("union", "union U { int i; }; " + R + "int f(union U *p) { return p->i; }"),
    ("volatile", R + "int f(struct M *p) { return p->v; }"),
    ("atomic", R + "int f(struct M *p) { return p->at; }"),
    ("float-may-be-nan", R + "int f(struct M *p) { return p->r != 0; }"),
    ("enum-scope", R + "int f(struct M *p) { return p->e; }"),
    ("bit-field-type", R + "int f(struct M *p) { return p->big; }"),
    ("bit-field-width", R + "int f(struct M *p) { return p->odd; }"),
    ("whole-struct", R + "int f(struct M *p) { return p->in != 0; }"),
    ("whole-struct", W + "int f(struct M *p, struct M s) { *p = s; return 0; }"),
    ("whole-struct", "int f(struct M s, struct M t) { s = t; return 0; }"),
    ("whole-struct", "int f(struct M s) { return s + 1; }"),
    ("struct", "struct M f(struct M *p) { return *p; }"),
    ("struct", "int f(struct M *p) { struct M s; return 0; }"),
    ("struct", "int f(struct M *p) { return ((struct in *) p->q)->x; }"),
    ("incomplete-struct", R + "int f(struct M *p) { return p->by.x; }"),
    ("incomplete-struct", "struct N; " + R + "int f(struct N *p) { return p->x; }"),
    ("unknown-member", R + "int f(struct M *p) { return p->nothing; }"),
    ("prototype-struct", R + "int f(struct Z { char a; } *p) { return p->a; }"),
    ("redefined-tag", "struct Z { int a; }; union Z; " + R + "int f(struct Z *p) { return p->a; }"),
    # a tag first seen in a parameter list is that list's own type, not the one defined afterwards
    ("declaration-mismatch", "int f(struct Z *p); struct Z { int a; }; " + R + "int f(struct Z *p) { return p->a; }"),
    ("union", "union U { int i; }; int f(union U *p, int x) { return x; }"),
    ("c-type", "struct Z { unknown_t u; }; " + R + "int f(struct Z *p) { return p->u; }"),
    ("bit-field-width", "struct Z { char c : 9; }; " + R + "int f(struct Z *p) { return p->c; }"),
    ("array-field", "struct Z { struct in pins[2]; }; " + R + "int f(struct Z *p) { return p->pins[0].x; }"),
    # what an unnamed member says holds for every field it lends, however deep
    ("volatile", "struct Z { volatile struct { int x; }; }; " + R + "int f(struct Z *p) { return p->x; }"),
    ("volatile", "struct Z { struct { int x; } volatile; }; " + R + "int f(struct Z *p) { return p->x; }"),
    ("volatile", "struct Z { volatile struct { struct { int x; }; }; }; " + R + "int f(struct Z *p) { return p->x; }"),
    ("volatile", "struct Z { struct { volatile struct { int x; }; } in; }; " + R
                 + "int f(struct Z *p) { return p->in.x; }"),
    ("volatile", "struct Z { volatile struct { int x; }; }; int f(struct Z s) { return s.x; }"),
    ("atomic", "struct Z { _Atomic struct { int x; }; }; " + R + "int f(struct Z *p) { return p->x; }"),
    ("attribute", "struct Z { __attribute__((aligned(8))) struct { int x; }; }; " + R
                  + "int f(struct Z *p) { return p->x; }"),
    ("attribute", "struct Z { struct __attribute__((packed)) { int x; }; }; " + R + "int f(struct Z *p) { return p->x; }"),
    ("attribute", "struct Z { struct { int x; } __attribute__((packed)); }; " + R + "int f(struct Z *p) { return p->x; }"),
    ("duplicate-member", "struct Z { int x; struct { int x; }; }; " + R + "int f(struct Z *p) { return p->x; }"),
    ("duplicate-member", "struct Z { struct { int x; }; struct { struct { int x; }; }; int y; }; " + R
                         + "int f(struct Z *p) { return p->y; }"),
    ("volatile", "struct I { int x; }; struct Z { volatile struct I in; }; " + R + "int f(struct Z *p) { return p->in.x; }"),
    ("volatile", "typedef volatile struct in VI; struct Z { VI in; }; " + R + "int f(struct Z *p) { return p->in.x; }"),
    ("volatile", R + "int f(volatile struct M *p) { return p->a; }"),
    ("volatile", "typedef volatile struct { int x; } V; " + R + "int f(V *p) { return p->x; }"),
    # a contract's pointer field is only compared with null or another of its type
    ("pointer-value", R + "/*@ requires -p->q < 0; */ int f(struct M *p) { return 0; }"),
    ("pointer-value", W + "void f(struct M *p) { p->q = (int) 0; }"),
    # `->` on a struct, `.` on a pointer to one
    ("struct", "int f(struct M *p) { return p.a; }"),
    ("assigns", "struct Z { struct { int x, y; } in; }; " + "/*@ requires \\valid(p); assigns p->in.x; */"
                "void f(struct Z *p) { p->in.y = 1; }"),
    ("global", "struct G { int a; } *g; int f(struct M *p) { return g->a; }"),
    ("const-write", W + "void f(struct M *p) { p->k = 1; }"),
    ("const-write", W + "void f(const struct M *p) { p->a = 1; }"),
    # what the contract must say
    ("pointer", "int f(struct M *p) { return p->a; }"),
    ("pointer", R + "void f(struct M *p) { p->a = 1; }"),
    ("valid-shape", r"/*@ requires \valid_read(p + (0..n-1)); */ int f(struct M *p, int n) { return p->a; }"),
    ("separation-missing", r"/*@ requires \valid(p) && \valid_read(o); assigns p->a; */"
                           "void f(struct M *p, struct M *o) { p->a = o->a; }"),
    ("separation-missing", r"/*@ requires \valid(p) && \valid_read(a + (0..n-1)); assigns p->a; */"
                           "void f(struct M *p, const int *a, int n) { p->a = n; }"),
    ("separation-missing", r"/*@ requires \valid_read(p) && \valid(o); */ void f(struct M *p, int *o) { *o = p->a; }"),
    ("separation-missing", r"/*@ requires \valid(p) && \valid(o); assigns p->a; */"
                           "void f(struct M *p, int *o) { *o = 0; p->a = *o; }"),
    ("separated-shape", r"/*@ requires \valid(p) && \separated(p, p); assigns p->a; */"
                        "void f(struct M *p) { p->a = 1; }"),
    ("assigns-missing", r"/*@ requires \valid(p); */ void f(struct M *p) { p->a = 1; }"),
    ("assigns-missing", "/*@ requires \\valid(p); behavior b: assigns p->a; */ void f(struct M *p) { p->a = 1; }"),
    ("assigns", r"/*@ requires \valid(p); assigns p->b; */ void f(struct M *p, int c) { if (c) p->a = 1; }"),
    ("assigns", r"/*@ requires \valid(p); assigns \nothing; */ void f(struct M *p) { p->a = 1; }"),
    ("assigns", "/*@ requires \\valid(p); assigns p->a; behavior b: assumes c > 0; assigns \\nothing; */"
                "void f(struct M *p, int c) { p->a = 1; }"),
    ("assigns", r"/*@ requires \valid(p); assigns p; */ void f(struct M *p) { p->a = 1; }"),
    ("loop-assigns", W + "void f(struct M *p) { /*@ loop assigns p->b; loop variant 2 - p->a; */"
                         " while (p->a < 2) p->a++; }"),
]


@pytest.mark.parametrize("reason,source", STRUCT_REFUSED,
                         ids=[f"{r}-{i}" for i, (r, _) in enumerate(STRUCT_REFUSED)])
def test_refused_with_structs(reason, source):
    with pytest.raises(c_machine.Refused) as got:
        translate(*pair(M.replace("2 * N", "2 * x") + source))
    assert got.value.reason == reason, str(got.value)


@pytest.mark.skipif(compiler_refusal() is not None, reason="no C compiler for x86-64 Linux")
def test_a_file_the_real_compiler_rejects_is_refused(tmp_path):
    (tmp_path / "f.c").write_text("int f(int x) { return x +; }\n", newline="\n")
    with pytest.raises(c_machine.Refused) as got:
        c_machine.translate(tmp_path / "f.c", "f")
    assert got.value.reason == "does-not-compile" and "error" in got.value.detail


@pytest.mark.skipif(compiler_refusal() is not None, reason="no C compiler for x86-64 Linux")
def test_a_warning_from_the_real_compiler_does_not_refuse(tmp_path):
    (tmp_path / "f.c").write_text("#warning hello\nint f(int x) { return x; }\n", newline="\n")
    assert "task f" in c_machine.translate(tmp_path / "f.c", "f").text


@pytest.mark.skipif(compiler_refusal() is not None, reason="no C compiler for x86-64 Linux")
def test_a_function_passed_to_a_macro_expanded_call_still_translates(tmp_path):
    (tmp_path / "f.c").write_text("#define REG(x) apply((void *) (x))\nvoid apply(void *p);\n"
                                  "/*@ requires 0 <= x <= 100; ensures \\result == x + 1; */\n"
                                  "int f(int x) { return x + 1; }\nint g(void) { REG(f); return 0; }\n", newline="\n")
    assert "task f" in c_machine.translate(tmp_path / "f.c", "f").text


@pytest.mark.skipif(compiler_refusal() is not None, reason="no C compiler for x86-64 Linux")
def test_the_system_headers_of_an_ordinary_file_do_not_refuse_it(tmp_path):
    (tmp_path / "f.c").write_text("#include <stdlib.h>\n#include <stddef.h>\nvoid *my(size_t n);\n"
                                  "/*@ requires n < 100; ensures \\result == n + 1; */\n"
                                  "size_t f(size_t n) { return n + 1; }\n", newline="\n")
    assert "task f" in c_machine.translate(tmp_path / "f.c", "f").text


@pytest.mark.skipif(compiler_refusal() is not None, reason="no C compiler for x86-64 Linux")
def test_an_annotated_typedef_of_a_system_header_refuses_a_mention(tmp_path):
    sysdir = tmp_path / "sys"
    sysdir.mkdir()
    (sysdir / "h.h").write_text("typedef int F(int) __attribute__((noreturn));\n", newline="\n")
    (tmp_path / "f.c").write_text("#include <h.h>\nF f;\n" + FUNCTION + "\n", newline="\n")
    with pytest.raises(c_machine.Refused) as got:
        # options are not given the Windows-to-WSL path rewrite, so the directory is named relative to the file
        c_machine.translate(tmp_path / "f.c", "f", options=[f"-isystem{sysdir.name}"])
    assert got.value.reason == "declaration-mismatch"


# ------------------------------------------------------------ recorded preprocessor output
# (sources, `-E`, `-E -C -dD` without its predefined macros but those used), cut to the lines that matter

RECORDED = {
    "macros_at_their_place": (
        {"f.c": "#define N 10\n/*@ requires 0 <= x < N; ensures \\result == x; */\n"
                "int f(int x) { return x % N; }\n#undef N\n#define N 5\n"},
        ['# 1 "f.c"\n', "\n", "\n", "int f(int x) { return x % 10; }\n"],
        ['# 1 "f.c"\n', "#define N 10\n", "\n", '# 2 "f.c"\n', "/*@ requires 0 <= x < N; ensures \\result == x; */\n",
         "int f(int x) { return x % 10; }\n", "#undef N\n", "#define N 5\n"],
    ),
    "limits": (
        {"f.c": "#include <limits.h>\n#include <stdint.h>\n"
                "/*@ ensures \\result == SIZE_MAX && INT64_MAX > INT_MAX && INT_MIN < 0; */\n"
                "unsigned long f(void) { return SIZE_MAX; }\n"},
        ['# 3 "f.c" 2\n', "\n", "\n", '# 4 "f.c"\n', "unsigned long f(void) { return \n", '# 4 "f.c" 3 4\n',
         "                              (18446744073709551615UL)\n", '# 4 "f.c"\n',
         "                                      ; }\n"],
        ["#define __INT_MAX__ 0x7fffffff\n", "#define __INT64_C(c) c ## L\n",
         '# 96 "/usr/lib/gcc/x86_64-linux-gnu/13/include/limits.h" 3 4\n', "#undef INT_MIN\n",
         "#define INT_MIN (-INT_MAX - 1)\n", "#undef INT_MAX\n", "#define INT_MAX __INT_MAX__\n",
         '# 89 "/usr/include/stdint.h" 3 4\n', "#define __INT64_C(c) c ## L\n",
         "#define INT64_MAX (__INT64_C(9223372036854775807))\n", '# 210 "/usr/include/stdint.h" 3 4\n',
         "#define SIZE_MAX (18446744073709551615UL)\n", '# 3 "f.c" 2\n', "\n", '# 3 "f.c"\n',
         "/*@ ensures \\result == SIZE_MAX && INT64_MAX > INT_MAX && INT_MIN < 0; */\n",
         "unsigned long f(void) { return \n", '# 4 "f.c" 3 4\n',
         "                              (18446744073709551615UL)\n", '# 4 "f.c"\n',
         "                                      ; }\n"],
    ),
    "stdbool": (
        {"f.c": "#include <stdbool.h>\n#include <stdint.h>\n"
                "int f(bool b, uint8_t x) { b++; x++; return b + x; }\n"},
        ['# 31 "/usr/include/x86_64-linux-gnu/bits/types.h" 3 4\n', "typedef unsigned char __uint8_t;\n",
         "typedef __uint8_t __uint_least8_t;\n",
         '# 24 "/usr/include/x86_64-linux-gnu/bits/stdint-uintn.h" 3 4\n', "typedef __uint8_t uint8_t;\n",
         '# 3 "f.c" 2\n', "\n", '# 3 "f.c"\n', "int f(\n", '# 3 "f.c" 3 4\n', "     _Bool \n", '# 3 "f.c"\n',
         "          b, uint8_t x) { b++; x++; return b + x; }\n"],
        ['# 1 "/usr/lib/gcc/x86_64-linux-gnu/13/include/stdbool.h" 1 3 4\n', "#define bool _Bool\n",
         '# 29 "/usr/include/x86_64-linux-gnu/bits/types.h" 2 3 4\n', "typedef unsigned char __uint8_t;\n",
         "typedef __uint8_t __uint_least8_t;\n",
         '# 23 "/usr/include/x86_64-linux-gnu/bits/stdint-uintn.h" 2 3 4\n', "typedef __uint8_t uint8_t;\n",
         '# 3 "f.c" 2\n', "\n", '# 3 "f.c"\n', "int f(\n", '# 3 "f.c" 3 4\n', "     _Bool \n", '# 3 "f.c"\n',
         "          b, uint8_t x) { b++; x++; return b + x; }\n"],
    ),
    "branches": (
        {"f.c": '#include "cfg.h"\n#ifdef __INT_MAX__\n#define A 1\n#else\n#define A 2\n#endif\n'
                "#ifdef FAST /* default */\nint f(void) { return A + BIG; }\n#else\nint f(void) { return 0; }\n"
                "#endif\n",
         "cfg.h": "#define BIG 10\n#define FAST\n"},
        ['# 2 "f.c" 2\n', "\n", "\n", "\n", "\n", "\n", "\n", "int f(void) { return 1 + 10; }\n"],
        ['# 1 "cfg.h" 1\n', "#define BIG 10\n", "#define FAST \n", '# 2 "f.c" 2\n', "\n", "#define A 1\n", "\n",
         "\n", "\n", "\n", "\n", '# 8 "f.c"\n', "int f(void) { return 1 + 10; }\n"],
    ),
    "directive_after_a_comment": (
        {"f.c": "#define N 4\n#undef N\n/* limit */ #define N 5\nstatic const int z = 1;\n"
                "int f(void) { return N; }\n"},
        ['# 1 "f.c"\n', "\n", "\n", "\n", "static const int z = 1;\n", "int f(void) { return 5; }\n"],
        ['# 1 "f.c"\n', "#define N 4\n", "#undef N\n", "\n", '# 3 "f.c"\n', "/* limit */ #define N 5\n",
         "static const int z = 1;\n", "int f(void) { return N; }\n"],
    ),
    "a_pragma_that_changes_meaning": (
        {"f.c": '#pragma GCC optimize ("wrapv")\nint f(int x) { return x + 1; }\n'},
        ['# 1 "f.c"\n', '#pragma GCC optimize ("wrapv")\n', "int f(int x) { return x + 1; }\n"],
        ['# 1 "f.c"\n', '#pragma GCC optimize ("wrapv")\n', "\n", '# 2 "f.c"\n', "int f(int x) { return x + 1; }\n"],
    ),
    "push_macro": (
        {"f.c": '#define N 1\n#pragma push_macro("N")\n#undef N\n#define N 2\n#pragma pop_macro("N")\n'
                "/*@ ensures \\result == N; */\nint f(void) { return N; }\n"},
        ['# 1 "f.c"\n', "\n", "       \n", "\n", "\n", "       \n", "\n", "int f(void) { return 1; }\n"],
        ['# 1 "f.c"\n', "#define N 1\n", "       \n", "#undef N\n", "#define N 2\n", "       \n", '# 5 "f.c"\n',
         "#undef N\n", "\n", '# 6 "f.c"\n', "/*@ ensures \\result == N; */\n", "int f(void) { return 1; }\n"],
    ),
    "function_macro_in_a_contract": (
        {"f.c": "#define G(a) a\n/*@ requires G(x) > 0; */\nint f(int x) { return x; }\n"},
        ['# 1 "f.c"\n', "\n", "\n", "int f(int x) { return x; }\n"],
        ['# 1 "f.c"\n', "#define G(a) a\n", "\n", '# 2 "f.c"\n', "/*@ requires G(x) > 0; */\n",
         "int f(int x) { return x; }\n"],
    ),
}


# ------------------------------------------------------------ attributes of a function

# Attributes that change nothing the function computes, in the spellings C code uses.
ACCEPTED_ATTRIBUTES = ['visibility("default")', "unused", "used", "format(printf, 1, 2)", "noinline",
                       "always_inline", "cold", "hot", "deprecated", 'deprecated("old")', "warn_unused_result",
                       'no_sanitize("address")', "no_sanitize_address", "no_sanitize_undefined", "__noinline__",
                       '__visibility__("hidden")', "__format__(printf, 1, 2)", "unused, cold"]
# Attributes that can change what the function computes, a list with one such name or one unknown name, and
# `nonnull`, which is left out on purpose.
REFUSED_ATTRIBUTES = ["const", "__const__", "pure", "noreturn", "constructor", "destructor", 'alias("g")', "weak",
                      'ifunc("g")', "naked", "malloc", "alloc_size(1)", 'optimize("wrapv")', 'target("sse")',
                      "vector_size(16)", "mode(QI)", "packed", "aligned(8)", "cleanup(g)", 'section("x")',
                      "nonnull(1)", "__nonnull__(1)", "__nonnull", "returns_nonnull", "unknown_name",
                      "noinline, const", "unused, nonnull(1)", "cold junk"]


@pytest.mark.parametrize("attribute", ACCEPTED_ATTRIBUTES)
def test_a_function_attribute_that_changes_nothing_is_accepted(c, attribute):
    out = c(f"__attribute__(({attribute})) int f(int x) {{ return x + 1; }}")
    assert run(out, 41) == 42


def test_function_attributes_stand_in_any_declaration_position(c):
    assert run(c("static __attribute__((noinline)) int f(int x) { return x; }"), 3) == 3
    assert run(c("int __attribute__((cold)) f(int x) { return x; }"), 4) == 4
    assert run(c("int f(int x) __attribute__((unused)) { return x; }"), 5) == 5
    assert run(c("int f(int x) __attribute__((hot));\nint f(int x) { return x; }"), 6) == 6


@pytest.mark.parametrize("attribute", REFUSED_ATTRIBUTES)
def test_a_function_attribute_outside_the_list_is_refused(attribute):
    assert refusal(*pair(f"__attribute__(({attribute})) int f(int x) {{ return x; }}")) == "attribute"


def test_an_attribute_without_its_double_parentheses_is_refused():
    assert refusal(*pair("__attribute__(cold) int f(int x) { return x; }")) == "attribute"


def test_the_short_spelling_of_the_attribute_keyword_is_checked_too(c):
    assert run(c("__attribute((noinline)) int f(int x) { return x; }"), 1) == 1
    assert refusal(*pair("__attribute((const)) int f(int x) { return x; }")) == "attribute"


@pytest.mark.parametrize("source", [
    "int f(int x __attribute__((unused))) { return x; }",
    "int f(int x) { int y __attribute__((unused)) = x; return y; }",
    "typedef int q __attribute__((unused)); int f(q x) { return x; }",
    "static int g __attribute__((unused)) = 1; int f(int x) { return x + g; }",
    "struct S { int a __attribute__((unused)); }; " + R + "int f(struct S *p) { return p->a; }",
    "__attribute__((unused)) int f(int x) __attribute__((const)) { return x; }",
    "int f(int x) __attribute__((unused)) __attribute__((const)) { return x; }",
])
def test_an_attribute_on_anything_but_a_function_is_refused(source):
    assert refusal(*pair(source)) == "attribute"


def test_an_attribute_after_a_star_belongs_to_the_pointer_and_is_refused(c):
    assert refusal(*pair("int *__attribute__((unused)) f(int x) { return 0; }")) == "attribute"


def test_double_brackets_are_refused_by_name(c):
    assert refusal(*pair("[[nodiscard]] int f(int x) { return x; }")) == "attribute"
    assert refusal(*pair("int f(int x) { [[maybe_unused]] int y = x; return y; }")) == "attribute"


# ------------------------------------------------------------ pointer fields to const data

def invariants(out):
    return [line.strip() for line in out.text.splitlines() if line.strip().startswith("invariant")]


def test_a_pointer_to_const_data_field_can_be_stored(c):
    out = c("struct S { const char *a; };\n" + r"""/*@ requires \valid(p) && \valid_read(q) && \separated(p, q);
    assigns p->a; ensures p->a == q->a; */ void f(struct S *p, struct S *q) { p->a = q->a; }""")
    assert names(out) == ["p_a", "q_a"]
    assert run(out, 0, 5) == 5
    assert run(c("struct S { const char *a; };\n" + W + "void f(struct S *p) { p->a = 0; }"), 7) == 0


def test_a_pointer_to_const_data_in_an_embedded_struct_can_be_stored(c):
    out = c("struct S { struct { const char *a; }; };\n" + W + "void f(struct S *p) { p->a = 0; }")
    assert run(out, 7) == 0


CONST_POINTER_FIELD_STORES = [
    ("struct S { char *const b; };", "p->b = 0;"),
    ("struct S { const char *const c; };", "p->c = 0;"),
    ("typedef char *cp;\nstruct S { const cp b; };", "p->b = 0;"),
    ("struct S { struct { char *const b; }; };", "p->b = 0;"),
    ("struct S { struct { char *const b; } in; };", "p->in.b = 0;"),
    ("struct S { void (*const cb)(int); };", "p->cb = 0;"),
]


@pytest.mark.parametrize("struct,store", CONST_POINTER_FIELD_STORES,
                         ids=[f"const-{i}" for i in range(len(CONST_POINTER_FIELD_STORES))])
def test_a_const_pointer_field_cannot_be_stored(struct, store):
    assert refusal(*pair(struct + "\n" + W + "void f(struct S *p) { %s }" % store)) == "const-write"


def test_the_pointer_fields_of_a_const_struct_cannot_be_stored(c):
    struct = "struct S { const char *a; char *b; };\n"
    assert refusal(*pair(struct + W + "void f(const struct S *p) { p->a = 0; }")) == "const-write"
    assert refusal(*pair(struct + W + "void f(const struct S *p) { p->b = 0; }")) == "const-write"
    assert refusal(*pair(struct + "int f(const struct S s) { s.b = 0; return 0; }")) == "const-write"


def test_pointer_to_const_data_is_not_copied_into_a_pointer_to_data(c):
    source = "struct S { const char *a; char *b; };\n" + W + "void f(struct S *p) { p->b = p->a; }"
    assert refusal(*pair(source)) == "pointer-type"


# ------------------------------------------------------------ the declarations of one function agree

def translation_reason(source):
    try:
        translate(*pair(source))
    except c_machine.Refused as r:
        return r.reason
    return None


AGREE_CONTRACT = r"/*@ requires \valid(p); assigns *p; ensures *p == 1; */ "
STRUCT_CONTRACT = r"/*@ requires \valid(p); assigns p->x; ensures p->x == 1; */ "
DISAGREE = [
    # a pointer to const data is not a pointer to data, however the declarations are ordered
    ("const int", AGREE_CONTRACT + "void f(const int *p);", "void f(int *p) { *p = 1; }"),
    ("data int", AGREE_CONTRACT + "void f(int *p);", "void f(const int *p) { }"),
    ("const struct", "struct S { int x; };\n" + STRUCT_CONTRACT + "void f(const struct S *p);",
     "void f(struct S *p) { p->x = 1; }"),
    ("const at the inner level", "void f(int *const *p);", "void f(int **p) { }"),
    ("const at the third level", "void f(int *const **p);", "void f(int ***p) { }"),
    ("const through a typedef", "typedef const int ci;\n" + AGREE_CONTRACT + "void f(ci *p);",
     "void f(int *p) { *p = 1; }"),
]
AGREE = [
    # a parameter's own const is not part of its type; const data agrees with const data
    ("own const", AGREE_CONTRACT + "void f(int *const p);", "void f(int *p) { *p = 1; }"),
    ("const data", AGREE_CONTRACT + "void f(const int *p);", "void f(const int *p) { }"),
    ("const at the inner level", "void f(int *const *p);", "void f(int *const *q) { }"),
    ("const through a typedef", "typedef const int ci;\n" + AGREE_CONTRACT + "void f(ci *p);",
     "void f(const int *p) { }"),
    ("typedef of a const pointer", "typedef int *ip;\n" + AGREE_CONTRACT + "void f(const ip p);",
     "void f(int *p) { *p = 1; }"),
]


@pytest.mark.parametrize("name,decl,defn", DISAGREE, ids=[d[0] for d in DISAGREE])
def test_declarations_that_disagree_in_the_pointed_to_type_are_refused(name, decl, defn):
    assert translation_reason(decl + "\n" + defn) == "declaration-mismatch"       # prototype first
    assert translation_reason(defn + "\n" + decl) == "declaration-mismatch"       # prototype after


@pytest.mark.parametrize("name,decl,defn", AGREE, ids=[a[0] for a in AGREE])
def test_declarations_that_agree_are_not_refused_for_their_types(name, decl, defn):
    assert translation_reason(decl + "\n" + defn) != "declaration-mismatch"
    assert translation_reason(defn + "\n" + decl) != "declaration-mismatch"


def test_a_parameters_own_const_is_left_out_of_the_declarations(c):
    for source in (AGREE_CONTRACT + "void f(int *const p);\nvoid f(int *p) { *p = 1; }",
                   "void f(int *p) { *p = 1; }\n" + AGREE_CONTRACT + "void f(int *const p);"):
        assert run(c(source)) == 1


def test_pointers_to_functions_show_the_const_of_their_results(c):
    fields = "struct S { const int *(*a)(void); int *(*b)(void); const int *(*d)(void); };\n" + W
    assert refusal(*pair(fields + "void f(struct S *p) { p->b = p->a; }")) == "pointer-type"
    assert translation_reason(fields + "void f(struct S *p) { p->a = p->d; }") is None


# ------------------------------------------------------------ every mention of the function is accounted for

FUNCTION = r"/*@ requires 0 <= x <= 100; ensures \result == x + 1; */ int f(int x) { return x + 1; }"
UNACCOUNTED = [
    ("a function typedef", "typedef int F(int);\nF f __attribute__((noreturn));\n"),
    ("__typeof__", "__typeof__(int (int)) f __attribute__((noreturn));\n"),
    ("a declaration in a body", "void g(void) { int f(int) __attribute__((noreturn)); }\n"),
    ("_Noreturn on a typedef", "typedef int F(int);\n_Noreturn F f;\n"),
    ("double brackets", "typedef int F(int);\n[[noreturn]] F f;\n"),
    ("the attribute on the typedef", "typedef int F(int) __attribute__((noreturn)); F f;\n"),
    ("a typedef built from a typedef with an attribute",
     "typedef int F(int) __attribute__((noreturn));\ntypedef F G;\nG f;\n"),
    ("a chain whose first link comes last", "typedef F G;\ntypedef int F(int) __attribute__((noreturn));\nG f;\n"),
    ("typeof", "__typeof__(int (int)) f;\n"),
    ("a double bracket", "typedef int F(int);\n[[maybe_unused]] F f;\n"),
    ("a digraph double bracket", "typedef int F(int);\n<:<: maybe_unused :>:> F f;\n"),
    ("a noreturn declaration inside a statement expression",
     "void g(int a) { if (a) goto L; L: ; int b = ({ int f(int) __attribute__((noreturn)); 1; }); }\n"),
    ("a noreturn declaration after a case label",
     "void g(int a) { switch (a) { case 1: extern int f(int) __attribute__((noreturn)); } }\n"),
    ("a noreturn declaration after a label", "void g(void) { goto L; L: extern int f(int) __attribute__((noreturn)); }\n"),
]


def test_a_noreturn_declaration_in_a_nested_block_is_refused(c):
    # the reader refuses this function's own declarator first (a parenthesised parameter), which is refusal enough
    source = "void g(int (*h)(int), int f) { { extern int f(int) __attribute__((noreturn)); } }\n" + FUNCTION
    assert translation_reason(source) in ("declaration-mismatch", "declarator")
# The same declarations inside another function's body: a declaration there is no less a declaration.
UNACCOUNTED_IN_A_BODY = [
    ("a function typedef", "typedef int F(int);\nvoid g(void) { F f __attribute__((noreturn)); }\n"),
    ("__typeof__", "void g(void) { __typeof__(int (int)) f __attribute__((noreturn)); }\n"),
    ("_Noreturn on a typedef", "typedef int F(int);\nvoid g(void) { _Noreturn F f; }\n"),
    ("double brackets", "typedef int F(int);\nvoid g(void) { [[noreturn]] F f; }\n"),
    ("the attribute on the typedef", "void g(void) { typedef int F(int) __attribute__((noreturn)); F f; }\n"),
    ("typedef not first", "int typedef F(int) __attribute__((noreturn));\nvoid g(void) { extern F f; }\n"),
    ("typedef name in parentheses", "typedef int (F)(int) __attribute__((noreturn));\nvoid g(void) { extern F f; }\n"),
    ("second typedef name", "typedef int F(int) __attribute__((noreturn)), (G)(int);\nvoid g(void) { extern G f; }\n"),
    ("typedef after a braced type",
     "typedef enum { A } F(int) __attribute__((noreturn));\nvoid g(void) { extern F f; }\n"),
]


@pytest.mark.parametrize("name,decl", UNACCOUNTED_IN_A_BODY, ids=[u[0] for u in UNACCOUNTED_IN_A_BODY])
def test_a_declaration_of_the_name_inside_a_body_refuses_the_function(name, decl):
    assert translation_reason(decl + FUNCTION) == "declaration-mismatch"


# Uses of the name are not mentions the reader must read: taking the address, a table of addresses, an argument.
USES = [
    "int (*p)(int) = f;\n",
    "int (*p)(int) = &f;\n",
    "static int (*tbl[])(int) = { f };\n",
    "int g(void) { int (*p)(int) = &f; return p == f; }\n",
    "int g(void) { int (*p)(int); p = f; return 0; }\n",
    "void apply(void *p);\nint g(void) { apply((void *) f); return 0; }\n",
]


@pytest.mark.parametrize("use", USES, ids=[f"use-{i}" for i in range(len(USES))])
def test_a_use_of_the_name_still_translates(use):
    assert translation_reason(use + FUNCTION) is None


def test_a_declarator_list_whose_second_name_is_read_as_its_declaration_translates(c):
    # the initializer's `f` is a use; the second declarator is a function declaration, which the reader reads
    assert translation_reason("int g(void *);\nint a = g(f), f(int);\n" + FUNCTION) is None


def test_a_parenthesised_file_scope_declarator_of_the_name_is_refused_by_the_reader(c):
    assert refusal(*pair("typedef int T;\nT (f);\n" + FUNCTION)) == "declarator"


def test_the_reasons_of_the_function_itself_come_before_any_mention(c):
    # a declaration this reader cannot account for, and a function that is refused for its own reason
    source = "typedef int F(int);\nF f;\nint f(int x) { goto L; L: return x; }\n"
    assert refusal(*pair(source)) == "goto"


OK_MENTIONS = [
    # a struct member, a table of addresses, a call, a parenthesised call
    "struct Q { int f; } z; int w(struct Q *p) { p->f = 1; return p->f; }\n"
    "int (*tab[])(int) = { f, &f };\nint u(void) { return f(1) + (f)(2); }\n",
    "int u(void) { int s = 0; if (f(1)) s = f(2); while (f(3) > 9) s++; return s ? f(1) : f(2); }\n",
    "typedef int F(int);\nF f;\n",                                     # a plain typedef: a declaration adds nothing
    "typedef int F(int);\ntypedef F G;\nG f;\n",                        # a chain of plain typedefs
    "int f(int);\nint u(void) { int f(int); return f(1); }\n",         # a redeclaration adds nothing
    "__attribute__((noinline)) int h(int x) { return x; }\n",          # an attribute on another function
    "int k(void) { return f(1); }\n__attribute__((noinline)) int h(int x) { return x; }\n",  # a mention, and an
    # attribute in another item: the annotation must be in the same item as the mention
]


@pytest.mark.parametrize("extra", OK_MENTIONS, ids=[f"ok-{i}" for i in range(len(OK_MENTIONS))])
def test_a_mention_that_adds_no_annotation_is_accepted(extra):
    assert translation_reason(FUNCTION + "\n" + extra) is None


@pytest.mark.parametrize("name,decl", UNACCOUNTED, ids=[u[0] for u in UNACCOUNTED])
def test_a_mention_the_reader_does_not_account_for_refuses_the_function(name, decl):
    assert translation_reason(decl + FUNCTION) == "declaration-mismatch"


ORDINARY = [
    "int g(int y) { int z = f(y); return f(z) + 1; }",
    "static int h(int x) { return f(x) * 2; }",
    "struct S { int f; };\nint g(struct S *p) { return p->f; }",
    "struct S { int f; } s;\nint g(void) { s.f = 1; return s.f; }",
    "int g(int f) { return f; }",
    "int g(int y) { int f = y; return f; }",
    "int g(int y) { if (y) { int f = 2; return f; } return f(y); }",
    "int g(int y) { int f; f = y; return f; }",
    "int g(int y) { f: return f(y); }",
    "int g(int y) { return sizeof(f(y)); }",
]


@pytest.mark.parametrize("source", ORDINARY, ids=[f"ordinary-{i}" for i in range(len(ORDINARY))])
def test_ordinary_mentions_of_the_name_still_translate(source):
    assert translation_reason(FUNCTION + "\n" + source) is None


ASSEMBLY = [
    ("at file scope", 'asm(".set q, 1");\n'),
    ("in a body", 'int g(int x) { __asm__(""); return x; }\n'),
    ("as a label on a declaration", 'int g(int x) __asm__("f");\n'),
]


@pytest.mark.parametrize("name,decl", ASSEMBLY, ids=[a[0] for a in ASSEMBLY])
def test_assembly_anywhere_in_the_file_is_refused(name, decl):
    assert translation_reason(decl + FUNCTION) == "inline-assembly"


@pytest.mark.parametrize("source", [
    "int g(void), __attribute__((cold)) f(int x);\nint f(int x) { return x; }",     # after a comma
    "struct T { int a; };\nstruct __attribute__((cold)) T f(int x);\nint f(int x) { return x; }",  # after a tag
    "__attribute__((format(printf, 1, 2) const)) int f(int x) { return x; }",          # two items in one
    "__attribute__(cold) int f(int x) { return x; }",                                   # one pair of parentheses
    "__attribute__(a(b)) int f(int x) { return x; }",                                   # not two pairs around the list
])
def test_attribute_lists_that_are_not_one_plain_list_are_refused(source):
    assert refusal(*pair(source)) == "attribute"


def test_an_out_pointer_assigned_in_a_loop_keeps_its_range(c):
    out = c(r"""/*@ requires \valid(o); assigns *o; */
    void f(unsigned char *o, int n) { int i = 0; *o = 0;
      /*@ loop invariant i <= n; loop assigns i, *o; loop variant n - i; */
      while (i < n) { *o = *o + 1; i++; } }""")
    assert invariants(out)[0] == "invariant 0 <= o and o <= 255"


def test_a_variable_assigned_only_in_a_nested_loop_keeps_the_outer_loops_range(c):
    out = c(r"""int f(int n) { int k = 0; int i = 0;
      /*@ loop variant n - i; */
      while (i < n) { /*@ loop variant 3 - k; */ while (k < 3) k++; i++; }
      return k; }""")
    k = "invariant -2147483648 <= k and k <= 2147483647"
    assert invariants(out)[:2] == [k, "invariant -2147483648 <= i and i <= 2147483647"]


def test_const_pointer_parameter_with_valid_read_is_refused(c):
    source = r"""/*@ requires \valid_read(a + (0..n-1)); ensures \result == 0; */ int f(int *const a, int n) { return 0; }"""
    assert refusal(*pair(source)) == "pointer"


def test_a_const_struct_pointer_parameter_stays_writable(c):
    source = "struct S { int x; };\n" + r"""/*@ requires \valid(p); assigns p->x; ensures p->x == 1; */
    void f(struct S *const p) { p->x = 1; }"""
    assert run(c(source), 0) == 1


def test_const_below_the_first_pointer_level_refuses_a_copy(c):
    source = "struct S { int *const *e; int **g; };\n" + r"""/*@ requires \valid(p); assigns p->e; */
    void f(struct S *p) { p->e = p->g; }"""
    assert refusal(*pair(source)) == "pointer-type"


# the compiler's own checks, the file, and the options of the compiler command

def test_the_syntax_check_gets_the_arguments_of_the_other_runs(monkeypatch, tmp_path):
    path = tmp_path / "f.c"
    path.write_text("int f(void) { return 0; }")
    seen = []
    fake_compiler(monkeypatch, 0, b"", seen)
    c_machine.preprocess(path, includes=[tmp_path], defines=["X=1"], std="c17", options=["-DY"])
    runs = [x for x in seen if "-E" in x or "-fsyntax-only" in x]
    assert len(runs) == 3 and "-fsyntax-only" in runs[2]

    def arguments(command):
        return [w for w in command if w.startswith(("-I", "-D", "-std"))]
    assert arguments(runs[2]) == arguments(runs[0]) == arguments(runs[1]) and "-std=c17" in arguments(runs[2])


def test_a_precompiled_header_the_compiler_uses_is_refused(monkeypatch, tmp_path):
    path = tmp_path / "f.c"
    path.write_text("int f(void) { return 0; }")

    def fake(command, **kw):
        out = b'#pragma GCC pch_preprocess "pch.h.gch"\n' if "-E" in command else b""
        return c_machine.subprocess.CompletedProcess(command, 0, out, b"")
    monkeypatch.setenv("T_CC", "gcc")
    monkeypatch.setattr(c_machine.subprocess, "run", fake)
    with pytest.raises(c_machine.Refused) as got:
        c_machine.preprocess(path)
    assert got.value.reason == "precompiled-header"


def test_a_pch_pragma_in_the_preprocessor_output_is_refused_by_the_reader(c):
    assert refusal(*pair('#pragma GCC pch_preprocess "x.gch"\nint f(int x) { return x; }')) == "precompiled-header"


def test_the_pch_option_goes_to_gcc_only(monkeypatch, tmp_path):
    path = tmp_path / "f.c"
    path.write_text("int f(void) { return 0; }")
    for name, expected in (("gcc", True), ("mycc", False)):
        seen = []
        fake_compiler(monkeypatch, 0, b"", seen)
        monkeypatch.setenv("T_CC", name)
        c_machine.preprocess(path)
        assert all(("-fpch-preprocess" in x) == expected for x in seen if "-E" in x), name


def test_only_a_c_file_is_accepted(tmp_path):
    for name in ("f.h", "f.cpp", "f.cc"):
        (tmp_path / name).write_text("int f(void) { return 0; }")
        with pytest.raises(c_machine.Refused) as got:
            c_machine.translate(tmp_path / name, "f")
        assert got.value.reason == "not-c", name


@pytest.mark.parametrize("mode", ["-E", "-S", "-c", "-M", "-MM", "-x", "-xc", "-fsyntax-only"])
def test_a_mode_option_in_the_compiler_command_is_refused(monkeypatch, tmp_path, mode):
    path = tmp_path / "f.c"
    path.write_text("int f(void) { return 0; }")
    monkeypatch.setenv("T_CC", f"mycc {mode}")
    with pytest.raises(c_machine.Refused, match="compiler-option"):
        c_machine.preprocess(path)


def test_std_in_the_compiler_command_is_named_in_the_note(monkeypatch, tmp_path):
    path = tmp_path / "f.c"
    path.write_text("int f(void) { return 0; }")
    fake_compiler(monkeypatch, 0, b"", [])
    monkeypatch.setenv("T_CC", "mycc -std=c99")
    about = c_machine.preprocess(path)[3]
    assert about == "preprocessed by mycc 1.0 with -std=c99 from the compiler command"


def test_a_gch_beside_a_file_read_is_refused_by_the_check_itself(monkeypatch, tmp_path):
    (tmp_path / "h.h").write_text("typedef int T;\n")
    (tmp_path / "h.h.gch").mkdir()
    (tmp_path / "f.c").write_text('#include "h.h"\n')

    def fake(command, **kw):
        out = b"mycc 1.0\n" if "--version" in command else b'# 1 "h.h"\n' if "-C" in command else b""
        return c_machine.subprocess.CompletedProcess(command, 0, out, b"")
    monkeypatch.setenv("T_CC", "mycc")
    monkeypatch.setattr(c_machine.subprocess, "run", fake)
    with pytest.raises(c_machine.Refused) as got:
        c_machine.preprocess(tmp_path / "f.c")
    assert got.value.reason == "precompiled-header"


@pytest.mark.skipif(compiler_refusal() is not None, reason="no C compiler for x86-64 Linux")
def test_a_gch_beside_an_included_header_is_refused(tmp_path):
    (tmp_path / "h.h").write_text("typedef int T;\n")
    (tmp_path / "h.h.gch").mkdir()
    (tmp_path / "f.c").write_text('#include "h.h"\nint f(int x) { return x; }\n', newline="\n")
    with pytest.raises(c_machine.Refused) as got:
        c_machine.translate(tmp_path / "f.c", "f")
    assert got.value.reason == "precompiled-header"
    other = tmp_path / "other"
    other.mkdir()
    (other / "h.h").write_text("typedef int T;\n")
    (other / "f.c").write_text('#include "h.h"\nint f(int x) { return x; }\n', newline="\n")
    assert "task f" in c_machine.translate(other / "f.c", "f").text


# ------------------------------------------------------------ loops keep the range of what they assign

def test_a_loop_keeps_the_range_of_the_integer_it_assigns(c):
    out = c("int f(int n) { int i = 0; /*@ loop invariant i <= n; loop variant n - i; */ while (i < n) i++; "
            "return i; }")
    assert invariants(out) == ["invariant -2147483648 <= i and i <= 2147483647", "invariant i <= n"]


def test_ranges_come_before_the_users_invariants_and_cover_fields_parameters_and_bool(c):
    out = c("struct S { unsigned char b; };\n" + W + "unsigned char f(struct S *p, unsigned char k, _Bool z) {"
            " /*@ loop invariant k <= 255; loop assigns p->b, k, z; loop variant 255 - k; */"
            " while (k < 255) { k++; p->b++; z = !z; } return k; }")
    assert invariants(out) == ["invariant 0 <= k_1 and k_1 <= 255", "invariant 0 <= z_1 and z_1 <= 1",
                               "invariant 0 <= p_b_1 and p_b_1 <= 255", "invariant k_1 <= 255"]


def test_a_variable_assigned_before_it_is_assigned_gets_no_range(c):
    out = c("int f(int n) { int i; /*@ loop variant n; */ while (n > 0) { i = 1; return i; } return 0; }")
    assert invariants(out) == []


def test_a_variable_the_loop_does_not_assign_gets_no_range(c):
    out = c("int f(int n) { unsigned char zz = 3; /*@ loop variant n; */ while (n > 0) n--; return zz + n; }")
    assert invariants(out) == ["invariant -2147483648 <= n_1 and n_1 <= 2147483647"]


def test_a_pointer_field_the_loop_assigns_gets_no_range(c):
    out = c("struct S { int *a; };\n" + W + "void f(struct S *p, int k) { /*@ loop assigns p->a, k; loop variant k; */"
            " while (k > 0) { p->a = 0; k--; } }")
    assert invariants(out) == ["invariant -2147483648 <= k_1 and k_1 <= 2147483647"]


def test_a_loop_counter_declared_in_the_for_is_ranged(c):
    out = c("unsigned f(unsigned n) { unsigned s = 0; /*@ loop variant n - i; */"
            " for (unsigned i = 0; i < n; i++) s += i; return s; }")
    assert invariants(out) == ["invariant 0 <= s and s <= 4294967295", "invariant 0 <= i and i <= 4294967295"]


# ------------------------------------------------------------ a call that never returns ends its path

ABORT = "extern void abort(void) __attribute__((__nothrow__ , __leaf__)) __attribute__((__noreturn__));\n"
ASSERT_FAIL = ("extern void __assert_fail(const char *__assertion, const char *__file, unsigned int __line,"
               " const char *__function) __attribute__((__nothrow__ , __leaf__)) __attribute__((__noreturn__));\n")
SERVER_ASSERT = "void _serverAssert(const char *estr, const char *file, int line);\n"
SAFE = r"/*@ requires 0 <= x && x < 100; ensures \result == x + 1; */ "
LOOSE = r"/*@ ensures \result == x + 1; */ "


def test_builtin_unreachable_ends_a_branch(c):
    out = c(SAFE + "int f(int x) { if (x < 0) __builtin_unreachable(); return x + 1; }")
    assert run(out, 0) == 1 and run(out, 7) == 8
    assert kinds(out) == [("unreachable", "unreachable", "__builtin_unreachable(...)"),
                          ("signed-overflow", "i32_add", "x + 1")]
    loose = c(LOOSE + "int f(int x) { if (x < 0) __builtin_unreachable(); return x + 1; }")
    assert run(loose, 3) == 4 and run(loose, -1) == UNDEFINED


def test_builtin_trap_ends_a_branch(c):
    out = c(r"/*@ requires 0 <= x; ensures \result == x; */ int f(int x) { if (x < 0) __builtin_trap(); return x; }")
    assert run(out, 0) == 0 and run(out, 4) == 4
    loose = c(r"/*@ ensures \result == x; */ int f(int x) { if (x < 0) __builtin_trap(); return x; }")
    assert run(loose, -1) == UNDEFINED and run(loose, 0) == 0


def test_a_call_list_ending_in_unreachable_is_the_redis_shape(c):
    body = 'int f(int x) { if (x < 0) (_serverAssert("x >= 0", "f.c", 1),__builtin_unreachable()); return x + 1; }'
    out = c(SERVER_ASSERT + SAFE + body)
    assert run(out, 0) == 1 and run(out, 9) == 10
    loose = c(SERVER_ASSERT + LOOSE + body)
    assert run(loose, -1) == UNDEFINED and run(loose, 2) == 3


def test_an_assert_expansion_with_a_void_cast_is_an_if(c):
    body = ('int f(int x) { ((x >= 0) ? (void)0 : (_serverAssert("x >= 0", "f.c", 1),__builtin_unreachable()));'
            ' return x + 1; }')
    out = c(SERVER_ASSERT + SAFE + body)
    assert run(out, 0) == 1 and run(out, 99) == 100
    loose = c(SERVER_ASSERT + LOOSE + body)
    assert run(loose, -1) == UNDEFINED and run(loose, 5) == 6


def test_builtin_expect_around_the_assert_condition_is_its_first_argument(c):
    body = ('int f(int x) { ((__builtin_expect(!!(x >= 0), 1)) ? (void)0'
            ' : (_serverAssert("x >= 0", "f.c", 1),__builtin_unreachable())); return x + 1; }')
    out = c(SERVER_ASSERT + SAFE + body)
    assert run(out, 0) == 1
    loose = c(SERVER_ASSERT + LOOSE + body)
    assert run(loose, -1) == UNDEFINED and run(loose, 5) == 6


def test_an_assert_expansion_that_calls_assert_fail(c):
    body = ('int f(int x) { ((x >= 0) ? (void) (0) : __assert_fail ("x >= 0", "f.c", 1,'
            ' __extension__ __PRETTY_FUNCTION__)); return x + 1; }')
    out = c(ASSERT_FAIL + SAFE + body)
    assert run(out, 0) == 1
    loose = c(ASSERT_FAIL + LOOSE + body)
    assert run(loose, -1) == UNDEFINED and run(loose, 5) == 6


def test_an_assert_expansion_with_a_statement_expression(c):
    body = ('int f(int x) { ((void) sizeof ((x >= 0) ? 1 : 0), __extension__ ({ if (x >= 0) ; else'
            ' __assert_fail ("x >= 0", "f.c", 1, __extension__ __PRETTY_FUNCTION__); })); return x + 1; }')
    out = c(ASSERT_FAIL + SAFE + body)
    assert run(out, 0) == 1
    loose = c(ASSERT_FAIL + LOOSE + body)
    assert run(loose, -1) == UNDEFINED and run(loose, 5) == 6


def test_a_block_of_calls_ending_in_abort_is_a_path(c):
    body = 'int f(int x) { if (x < 0) { _serverAssert("x", "f.c", 1); abort(); } return x + 1; }'
    out = c(ABORT + SERVER_ASSERT + SAFE + body)
    assert run(out, 3) == 4
    loose = c(ABORT + SERVER_ASSERT + LOOSE + body)
    assert run(loose, -1) == UNDEFINED and run(loose, 3) == 4


def test_an_else_that_ends_in_abort_is_a_path(c):
    body = "int f(int x) { if (x >= 0) return x + 1; else abort(); }"
    out = c(ABORT + SAFE + body)
    assert run(out, 3) == 4 and run(out, 99) == 100
    loose = c(ABORT + LOOSE + body)
    assert run(loose, -1) == UNDEFINED and run(loose, 3) == 4


NORETURN_DECLARATIONS = [
    "_Noreturn void die(int code);",
    "__attribute__((noreturn)) void die(int code);",
    "__attribute((noreturn)) void die(int code);",
    "void die(int code) __attribute__((__noreturn__));",
    "[[noreturn]] void die(int code);",
]


@pytest.mark.parametrize("decl", NORETURN_DECLARATIONS, ids=[f"decl-{i}" for i in range(len(NORETURN_DECLARATIONS))])
def test_a_function_declared_noreturn_ends_its_path(decl):
    body = "int f(int x) { if (x < 0) die(x); return x + 1; }"
    out = translate(*pair(decl + "\n" + SAFE + body))
    assert run(out, 3) == 4
    loose = translate(*pair(decl + "\n" + LOOSE + body))
    assert run(loose, -1) == UNDEFINED and run(loose, 3) == 4


def test_one_declaration_that_says_noreturn_is_enough(c):
    # a wrong reading only adds an obligation that the path is impossible, so the call is accepted as one
    body = "int f(int x) { if (x < 0) die(x); return x + 1; }"
    out = translate(*pair("void die(int code);\n_Noreturn void die(int code);\n" + SAFE + body))
    assert run(out, 3) == 4
    loose = translate(*pair("void die(int code);\n_Noreturn void die(int code);\n" + LOOSE + body))
    assert run(loose, -1) == UNDEFINED and run(loose, 3) == 4


def test_a_variable_the_ending_path_does_not_set_is_not_needed_after_it(c):
    out = c(r"/*@ requires 0 <= x && x < 100; ensures \result == x; */ "
            "int f(int x) { int y; if (x < 0) __builtin_unreachable(); else y = x; return y; }")
    assert run(out, 9) == 9


def test_a_path_that_ends_falls_through_when_the_other_path_sets_the_same_variables(c):
    out = c(SAFE + "int f(int x) { int y = x; if (y < 0) { y = 0; __builtin_unreachable(); } else y = y + 1;"
            " return y; }")
    assert run(out, 4) == 5
    assert "return" not in json.dumps(out.task["body"])


def test_a_path_that_ends_returns_zeros_when_the_other_path_sets_fewer_variables(c):
    out = c(r"/*@ requires 0 <= x && x < 100; ensures \result == x; */ "
            "int f(int x) { int y = x; if (y < 0) { y = 1; __builtin_unreachable(); } return y; }")
    assert run(out, 4) == 4
    assert "return" in json.dumps(out.task["body"])


def test_a_path_that_ends_at_the_end_of_the_function_still_sets_the_result(c):
    out = c(r"/*@ requires 0 <= x && x < 100; ensures \result == x + 1; */ "
            "int f(int x) { if (x >= 0) return x + 1; __builtin_unreachable(); }")
    assert run(out, 5) == 6
    last = out.task["body"][-1]
    assert "assign" in last and last["assign"][0] == out.task["returns"][0]["name"]


def test_the_method_for_a_path_that_ends_is_named_unreachable(c):
    out = c(SAFE + "int f(int x) { if (x < 0) __builtin_unreachable(); return x + 1; }")
    assert "unreachable" in [m["name"] for m in out.task["methods"]]
    for word in ("assume", "admit", "axiom", "magic", "external"):
        assert word not in out.text


@pytest.mark.parametrize("body", [
    SAFE + "int f(int x) { if (x < 0) __builtin_unreachable(); return x + 1; }",
    SERVER_ASSERT + SAFE + 'int f(int x) { ((x >= 0) ? (void)0 : (_serverAssert("x", "f.c", 1),'
                           '__builtin_unreachable())); return x + 1; }',
    ASSERT_FAIL + SAFE + 'int f(int x) { ((x >= 0) ? (void) (0) : __assert_fail ("x", "f.c", 1,'
                         ' __extension__ __PRETTY_FUNCTION__)); return x + 1; }',
], ids=["builtin", "void-cast", "assert-fail"])
def test_twin_for_still_finds_a_twin_for_an_assert_with_a_contract(c, body):
    out = c(body)
    assert harness.twin_for(out.task)[0] is not None


NORETURN_REFUSED = [
    ("call", "int g(int); int f(int x) { if (x < 0) g(x); return x; }"),
    ("call", "void abort(void); int f(int x) { if (x < 0) abort(); return x; }"),
    ("call", "void panic(int c); int f(int x) { if (x < 0) panic(x); return x; }"),
    ("comma-expression", "void log_it(int v); int f(int x) { if (x < 0) (log_it(x++), __builtin_unreachable()); return x; }"),
    ("call", "_Noreturn void die(int c); int f(int x) { if (x < 0) die(x = 1); return x; }"),
    ("comma-expression", "int g(int); void log_it(int v); int f(int x) { ((g(x)) ? (void)0 : (log_it(1),"
             " __builtin_unreachable())); return x; }"),
    ("comma-expression", "int g(int); void log_it(int v); int f(int x) { ((__builtin_expect(!!g(x), 1)) ? (void)0 :"
             " (log_it(1), __builtin_unreachable())); return x; }"),
    ("call", "_Noreturn void die(int c); int f(int x) { if (die(x)) return 1; return 0; }"),
    ("call", "_Noreturn void die(int c); int f(int x) { int y = die(x); return y; }"),
    ("call", "_Noreturn void die(int c); int f(int x) { return die(x); }"),
    ("call", "_Noreturn void die(int c); int f(int x) { return x + die(x); }"),
    ("call", "_Noreturn void die(int c); int f(int x) { /*@ loop variant x; */ while (die(x)) x--; return x; }"),
    ("comma-expression", "_Noreturn void die(int c); int f(int x) { if (x < 0) (die(x), 0); return x; }"),
    ("noreturn", "_Noreturn int f(int x) { return x; }"),
    ("never-returns", "int f(int x) { __builtin_unreachable(); }"),
    ("never-returns", ABORT + "int f(int x) { if (x) abort(); else abort(); }"),
    ("never-returns", ABORT + "int f(int x) { abort(); }"),
]


@pytest.mark.parametrize("reason,source", NORETURN_REFUSED, ids=[f"{r}-{i}" for i, (r, _) in enumerate(NORETURN_REFUSED)])
def test_a_call_that_never_returns_is_refused_where_it_does_not_end_a_path(reason, source):
    assert translation_reason(source) == reason


# ------------------------------------------------------------ the reader follows C's order

NOTE = "void note(void);\n"
LOG = "void log_it(int v);\n"


@pytest.mark.parametrize("source", [
    NOTE + SAFE + "int f(int x) { ((x >= 0) ? (void)0 : note(), __builtin_unreachable()); return x + 1; }",
    ABORT + NOTE + SAFE + "int f(int x) { ((x >= 0) ? (void)0 : note(), abort()); return x + 1; }",
    ABORT + SAFE + "int f(int x) { ((x >= 0) ? (void)0 : abort(), __builtin_unreachable()); return x + 1; }",
], ids=["note-then-unreachable", "note-then-abort", "abort-then-unreachable"])
def test_a_conditional_before_the_last_operand_is_refused_not_read_as_its_arm(source):
    # the comma ends the conditional: the last call always runs, so the path is not only on the else arm
    assert translation_reason(source) is not None


@pytest.mark.parametrize("source", [
    ABORT + SAFE + "int f(int x) { ((void) sizeof (int[x++]), __extension__ ({ if (x >= 0) ; else abort(); })); return x; }",
    SAFE + "int f(int x) { ((void) sizeof (int[(__builtin_unreachable(), 5)]), __extension__ ({ if (x >= 0) ;"
           " else __builtin_unreachable(); })); return x; }",
    SAFE + "int f(int x) { ((void) sizeof (*(int(*)[x++])0), __extension__ ({ if (x >= 0) ; else"
           " __builtin_unreachable(); })); return x; }",
], ids=["vla-with-effect", "vla-with-unreachable", "cast-to-array"])
def test_a_sizeof_operand_other_than_the_two_assert_forms_is_refused(source):
    # sizeof evaluates a variable length array, so its operand may hold an effect or a path
    assert translation_reason(source) is not None


def test_a_redefined_builtin_expect_refuses_the_function():
    assert translation_reason(
        "static long __builtin_expect(long a, long b) { return 1; }\n" + SAFE
        + "int f(int x) { ((__builtin_expect(x >= 0, 1)) ? (void)0 : __builtin_unreachable()); return x; }"
    ) == "builtin-redefined"
    assert translation_reason(
        "long __builtin_expect(long, long);\n" + SAFE
        + "int f(int x) { ((__builtin_expect(x >= 0, 1)) ? (void)0 : __builtin_unreachable()); return x; }"
    ) == "builtin-redefined"
    assert translation_reason(
        SAFE + "int f(int x) { int __builtin_expect = 1; if (x < 0) __builtin_unreachable(); return x; }"
    ) == "builtin-redefined"


def test_a_second_argument_of_builtin_expect_that_is_not_a_constant_is_refused():
    assert translation_reason(
        SAFE + "int f(int x) { ((__builtin_expect(x >= 0, x++)) ? (void)0 : __builtin_unreachable()); return x; }"
    ) is not None


def test_the_condition_is_read_to_its_end(c):
    assert translation_reason(SAFE + "int f(int x) { ((x >= 0 1) ? (void)0 : __builtin_unreachable()); return x; }") \
        is not None


def test_a_semicolon_must_follow_the_closing_bracket():
    assert translation_reason(
        SAFE + "int f(int x) { ((x >= 0) ? (void)0 : __builtin_unreachable()) + 1; return x; }") is not None


@pytest.mark.parametrize("source", [
    SAFE + "void g(void); int f(int x) { ((x > 50) ? g() : __builtin_unreachable()); return x; }",
    SAFE + "int f(int x) { ((x >= 0) ? __builtin_unreachable() : (void)0); return x; }",
    SAFE + "int f(int x) { ((x >= 0) ? (void)0 : (void)0); return x; }",
], ids=["middle-arm-call", "middle-arm-path", "else-arm-not-a-path"])
def test_the_middle_arm_is_void_zero_and_the_else_arm_is_a_path(source):
    assert translation_reason(source) is not None


def test_the_last_call_of_a_sequence_must_never_return():
    assert translation_reason(
        NOTE + "void g(void);\n" + LOOSE + "int f(int x) { if (x < 0) (note(), g()); return x; }") is not None


def test_a_call_before_the_end_must_not_change_a_variable(c):
    assert translation_reason(LOG + SAFE + "int f(int x) { if (x < 0) (log_it(x++), __builtin_unreachable());"
                                            " return x; }") is not None
    out = c(LOG + SAFE + "int f(int x) { if (x < 0) (log_it(1), __builtin_unreachable()); return x + 1; }")
    assert run(out, 4) == 5


@pytest.mark.parametrize("statement", [
    "(bump(p), (x >= 0) ? (void)0 : __builtin_unreachable());",
    "(bump(p), __extension__ ({ if (x >= 0) ; else __builtin_unreachable(); }));",
    "((x >= 0) ? (void)0 : (bump(p), (x > 5) ? (void)0 : __builtin_unreachable()));",
], ids=["conditional", "statement-expression", "nested"])
def test_a_call_is_dropped_only_from_a_path_that_ends(statement):
    # when the condition holds, the call before it has run and may have changed *p
    source = ("void bump(int *p);\n/*@ requires \\valid(p) && 0 <= x <= 9; assigns *p; ensures *p == 1; */\n"
              "int f(int x, int *p) { *p = 1; " + statement + " return x; }")
    assert translation_reason(source) is not None


def test_an_operand_before_the_end_cannot_end_the_path():
    assert translation_reason(ABORT + SAFE + "int f(int x) { (abort(), __builtin_unreachable()); return x; }") \
        is not None


@pytest.mark.parametrize("body", [
    "((void) sizeof ((x >= 0) ? 1 : 0), __extension__ ({ if (x >= 0) g(); else __assert_fail (\"a\", \"b\", 1,"
    " __extension__ __PRETTY_FUNCTION__); }))",
    "((void) sizeof ((x >= 0) ? 1 : 0), __extension__ ({ if (x >= 0) ; else if (x < 5)"
    " __builtin_unreachable(); }))",
    "((void) sizeof ((x >= 0) ? 1 : 0), __extension__ ({ if (x >= 0) ; else __builtin_unreachable();"
    " if (x < 0) ; }))",
], ids=["then-not-empty", "else-does-not-end", "two-statements"])
def test_a_statement_expression_is_one_if_with_an_empty_then_and_an_ending_else(body):
    assert translation_reason(ASSERT_FAIL + "void g(void);\n" + SAFE + "int f(int x) { " + body + "; return x; }") \
        is not None


def test_a_sizeof_part_and_its_statement_expression_need_the_same_condition():
    body = ('int f(int x) { ((void) sizeof ((x >= 5) ? 1 : 0), __extension__ ({ if (x >= 0) ; else'
            ' __assert_fail ("x >= 0", "f.c", 1, __extension__ __PRETTY_FUNCTION__); })); return x; }')
    assert translation_reason(ASSERT_FAIL + SAFE + body) is not None


def test_a_void_zero_before_a_sizeof_part_is_not_an_assert(c):
    body = ('int f(int x) { ((void) sizeof ((x >= 0) ? 1 : 0), (void)0, __extension__ ({ if (x >= 0) ; else'
            ' __assert_fail ("x >= 0", "f.c", 1, __extension__ __PRETTY_FUNCTION__); })); return x; }')
    assert translation_reason(ASSERT_FAIL + SAFE + body) is not None


def test_assert_with_ndebug_is_a_statement_that_does_nothing(c):
    for stmt in ("((void) (0));", "(void)(0);", "((void)0);"):
        out = c(r"/*@ requires 0 <= x && x < 100; ensures \result == x; */ int f(int x) { " + stmt + " return x; }")
        assert run(out, 3) == 3


def test_an_annotation_inside_the_path_is_refused():
    assert translation_reason(SAFE + "int f(int x) { ((x >= 0) ? (void)0 : /*@ assert x >= 0; */"
                                     " __builtin_unreachable()); return x; }") is not None


def test_a_parameter_named_unreachable_does_not_take_the_method_name(c):
    out = c(r"/*@ requires 0 <= unreachable && unreachable < 100; ensures \result == unreachable; */"
            " int f(int unreachable) { if (unreachable < 0) __builtin_unreachable(); return unreachable; }")
    assert run(out, 3) == 3
    names = [m["name"] for m in out.task["methods"]]
    assert set(names).isdisjoint(p["name"] for p in out.task["params"])


def test_a_path_beside_a_branch_that_returns(c):
    out = c(r"/*@ requires 0 <= x && x < 100; */ int f(int x) { if (x == 5) return 1; if (x < 0) __builtin_unreachable(); return x; }")
    assert run(out, 5) == 1 and run(out, 7) == 7


def test_a_variable_set_on_one_side_of_a_nested_if(c):
    body = ("int f(int x) { int y; if (x < 50) { if (x < 0) __builtin_unreachable(); else y = 2; }"
            " else { y = 2; } return y; }")
    out = c(r"/*@ requires 0 <= x && x < 100; */ " + body)
    assert run(out, 10) == 2
    loose = c(r"/*@ requires -1 <= x && x < 100; */ " + body)
    assert run(loose, -1) == UNDEFINED and run(loose, 10) == 2


def test_the_gcc_form_of_the_assert_sizeof_part_is_accepted(c):
    body = ('int f(int x) { ((void) sizeof (__assert_single_arg (x >= 0)), __extension__ ({ if (x >= 0) ; else'
            ' __assert_fail ("x >= 0", "f.c", 1, __extension__ __PRETTY_FUNCTION__); })); return x + 1; }')
    out = c(ASSERT_FAIL + SAFE + body)
    assert run(out, 0) == 1
    loose = c(ASSERT_FAIL + LOOSE + body)
    assert run(loose, -1) == UNDEFINED and run(loose, 5) == 6


def test_a_condition_without_brackets_is_read_to_its_end(c):
    assert translation_reason(SAFE + "int f(int x) { (x >= 0 1 ? (void)0 : __builtin_unreachable()); return x; }") \
        is not None


def test_a_redefinition_that_is_only_a_use_at_file_scope_refuses_the_function():
    assert translation_reason(
        "static int y = __builtin_expect(1, 1);\n" + SAFE
        + "int f(int x) { ((__builtin_expect(x >= 0, 1)) ? (void)0 : __builtin_unreachable()); return x; }"
    ) == "builtin-redefined"


@pytest.mark.parametrize("then", ["x = 1;", "x++;"], ids=["assignment", "increment"])
def test_a_statement_expression_with_an_effect_in_its_then_branch_is_refused(then):
    body = ('int f(int x) { ((void) sizeof ((x >= 0) ? 1 : 0), __extension__ ({ if (x >= 0) ' + then
            + ' else __assert_fail ("x >= 0", "f.c", 1, __extension__ __PRETTY_FUNCTION__); })); return x; }')
    assert translation_reason(ASSERT_FAIL + SAFE + body) is not None


# ------------------------------------------------------------ calls of functions whose body is in the file

def declined(source):
    """(reason, detail, place) of the refusal."""
    with pytest.raises(c_machine.Refused) as got:
        translate(*pair(source))
    return got.value.reason, got.value.detail, got.value.where


def why(source):
    return declined(source)[:2]


def methods(out):
    return {m["name"]: m for m in out.task.get("methods", [])}


def of(method):
    """A method's parameter names, requires and ensures, as text."""
    return [p["name"] for p in method["params"]], len(method["requires"]), len(method["ensures"])


DOUBLE = r"""/*@ requires 0 <= x <= 1000; ensures \result == 2 * x; */
static int twice(int x) { return x + x; }
"""
PAIR = "struct S { int a; int b; };\n"
BUMP = PAIR +r"""/*@ requires \valid(q) && 0 <= by <= 10; assigns q->a; ensures q->a == \old(q->a) + by; */
static void bump(struct S *q, int by) { if (q->a < 100) q->a = q->a + by; else q->a = q->a + by; }
"""


def test_a_value_callee_is_a_method_proved_from_its_body(c):
    out = c(DOUBLE + "int f(int x) { int y = twice(x); return y + 1; }")
    assert run(out, 5) == 11
    assert of(methods(out)["twice_value"]) == (["x"], 2, 2)          # range and contract requires; range and ensures
    assert out.task["methods"][0]["name"] == "i32_add"               # the callee's operations come before it
    assert not any("assume" in n for n in out.notes)


def test_the_callee_is_proved_from_its_body_not_its_contract(c):
    out = c(r"""/*@ ensures \result == 7; */ static int g(int x) { return x; }
    int f(int x) { return g(x); }""")
    assert run(out, 3) == 3
    assert methods(out)["g_value"]["body"] == [{"assign": ["r", {"var": "x"}]}]


def test_the_caller_owes_the_callees_requires(c):
    out = c(DOUBLE + "int f(int x) {\n  return twice(x); }")
    assert run(out, 1000) == 2000
    assert run(out, 1001) == UNDEFINED
    assert [(s["kind"], s["method"], s["expr"], s["line"]) for s in out.sites if s["kind"] == "callee-requires"] \
        == [("callee-requires", "twice_value", "twice(...)", 4)]


def test_an_argument_is_converted_to_the_parameters_type(c):
    out = c(r"""/*@ ensures \result == x; */ static int g(signed char x) { return x; }
    int f(int y) { return g(y); }""")
    assert run(out, 200) == -56


def test_each_output_of_a_callee_is_a_method_and_all_read_the_values_before_the_call(c):
    out = c(PAIR + r"""/*@ requires \valid(q); assigns q->a, q->b;
      ensures q->a == \old(q->b); ensures q->b == \old(q->a); ensures \result == \old(q->a) - \old(q->b); */
    static long swap(struct S *q) { int t = q->a; long d = (long) q->a - q->b; q->a = q->b; q->b = t; return d; }
    /*@ requires \valid(p); assigns p->a, p->b; */
    long f(struct S *p) { p->a = 7; return swap(p); }""")
    assert run(out, 1, 2) == (5, 2, 7)          # the result, then a and b; old is the value just before the call
    assert sorted(m for m in methods(out) if m.startswith("swap")) == ["swap_q_a", "swap_q_b", "swap_value"]
    assert of(methods(out)["swap_q_a"])[0] == ["q_a", "q_b"]
    assert len(methods(out)["swap_q_a"]["ensures"]) == 2          # its range and the one clause about q->a


def test_a_clause_over_two_outputs_is_dropped_and_named(c):
    out = c(r"""/*@ requires \valid(o); assigns *o; ensures \result == *o + 1; ensures *o == 3; */
    static int g(int *o) { *o = 3; return 4; }
    /*@ requires \valid(p); assigns *p; */ int f(int *p) { return g(p); }""")
    assert run(out) == (4, 3)
    assert len(methods(out)["g_value"]["ensures"]) == 1 and len(methods(out)["g_o"]["ensures"]) == 2
    assert [n for n in out.notes if "dropped" in n] \
        == ["dropped at calls: `ensures \\result == (*o + 1)` of g is over two outputs"]


def test_a_place_written_through_a_callees_callee_is_written(c):
    out = c(BUMP + r"""/*@ requires \valid(r) && 0 <= n <= 10; assigns r->a; */
    static void mid(struct S *r, int n) { bump(r, n); bump(r, 1); }
    /*@ requires \valid(p); assigns p->a; ensures p->a == \old(p->a) + 3; */
    void f(struct S *p) { mid(p, 2); }""")
    assert run(out, 5) == 8
    assert "bump_q_a" in methods(out) and "mid_r_a" in methods(out)
    assert len(out.task["params"]) == 1


def test_a_place_written_on_some_paths_is_an_output_on_all(c):
    out = c(PAIR + r"""/*@ requires \valid(q); assigns q->b; */
    static void g(struct S *q, int k) { if (k) q->b = k; }
    /*@ requires \valid(p); assigns p->b; */ void f(struct S *p, int k) { g(p, k); }""")
    assert run(out, 9, 4) == 4 and run(out, 9, 0) == 9


def test_a_void_callee_writes_an_out_pointer(c):
    out = c(r"""/*@ requires \valid(o); assigns *o; ensures *o == x; */
    static void set(int *o, int x) { *o = x; }
    /*@ requires \valid(q); assigns *q; */ void f(int *q, int x) { set(q, x); }""")
    assert run(out, 3) == 3
    assert list(methods(out)) == ["set_o"]


def test_a_callees_read_only_array(c):
    out = c(r"""/*@ requires \valid_read(a + (0..n-1)) && n > 0; */
    static int head(const int *a, int n) { return a[0]; }
    /*@ requires \valid_read(b + (0..m-1)) && m > 0; */ int f(const int *b, int m) { return head(b, m); }""")
    assert run(out, (4, 5), 2) == 4
    head = r"""/*@ requires \valid_read(a + (0..n-1)) && n > 0; */ static int head(const int *a, int n) { return a[0]; }
    """
    assert why(head + r"/*@ requires \valid_read(b + (0..m-1)) && m > 1; */ int f(const int *b, int m)"
               " { return head(b, m - 1); }")[0] == "validity"
    assert why(head + r"/*@ requires \valid_read(b + (0..m-1)) && m > 0; */ int f(const int *b, int m)"
               " { m = 5; return head(b, m); }")[0] == "validity"
    assert why(head.replace("int n)", "unsigned char n)")
               + r"/*@ requires \valid_read(b + (0..m-1)) && m > 0; */ int f(const int *b, int m)"
               " { return head(b, m); }")[0] == "validity"


def test_methods_needed_twice_are_made_once(c):
    out = c(DOUBLE + "int f(int x) { int y = twice(x); int z = twice(x); return y - z; }")
    assert run(out, 5) == 0
    assert [m["name"] for m in out.task["methods"]].count("twice_value") == 1
    assert len([s for s in out.sites if s["kind"] == "callee-requires"]) == 2


def test_names_of_methods_avoid_c_names_and_forbidden_words(c):
    out = c(r"""/*@ ensures \result == x; */ static int admit_axiom(int x) { return x; }
    /*@ ensures \result == x; */ static int g(int x) { return x; }
    int f(int g_value) { return admit_axiom(g_value) + g(g_value); }""")
    assert run(out, 4) == 8
    names_ = [m["name"] for m in out.task["methods"]]
    assert "call" in names_ and "g_value_1" in names_
    assert not any(w in out.text.casefold() for w in ("assume", "admit", "axiom", "magic", "external"))


@pytest.mark.parametrize("body", [
    "return g(x);", "int y = g(x); return y;", "int y = 0; y = g(x); return y;", "g(x); return x;",
    "(void) g(x); return x;", "return (long) g(x);", "int y = (short) g(x); return y;"])
def test_a_callee_that_writes_may_stand_alone_or_be_a_whole_right_side(c, body):
    c(r"""/*@ requires \valid(o); assigns *o; */ static int g(int *o) { *o = 1; return 2; }
    """ + r"/*@ requires \valid(p); assigns *p; */ int f(int *p, int x) { " + body.replace("g(x)", "g(p)") + " }")


@pytest.mark.parametrize("body", [
    "return g(p) + 1;", "return -g(p);", "int y = 1; y += g(p); return y;", "if (g(p)) return 1; return 0;",
    "return h(g(p));", "return x ? g(p) : 0;"])
def test_a_callee_that_writes_may_not_stand_inside_an_expression(body):
    assert why(r"""/*@ requires \valid(o); assigns *o; */ static int g(int *o) { *o = 1; return 2; }
    /*@ ensures \result == v; */ static int h(int v) { return v; }
    """ + r"/*@ requires \valid(p); assigns *p; */ int f(int *p, int x) { " + body + " }")[0] == "call-position"


@pytest.mark.parametrize("body", [
    "return twice(x) + 1;", "return -twice(x) * twice(x);", "int y = 1; y += twice(x); return y;",
    "if (twice(x)) return 1; return 0;", "return twice(twice(x));", "return twice(x) && x;",
    "return twice(x) ? 1 : 2;", "return t[twice(x) % 2];"])
def test_a_callee_that_writes_nothing_may_stand_where_it_is_always_evaluated(c, body):
    c("static const int t[2] = {1, 2};\n" + DOUBLE + "/*@ requires 0 <= x <= 4; */ int f(int x) { " + body + " }")


@pytest.mark.parametrize("body", [
    "return x && twice(x);", "return x || twice(x);", "return x ? twice(x) : 0;", "return x ? 0 : twice(x);",
    "/*@ loop variant x; */ while (twice(x) > 0) x--; return x;",
    "/*@ loop variant x; */ for (; x > twice(0); ) x--; return x;",
    "/*@ loop variant x; */ do x--; while (twice(0) < x); return x;"])
def test_a_callee_may_not_stand_where_it_is_not_always_evaluated_or_in_a_loop_condition(body):
    assert why(DOUBLE + "int f(int x) { " + body + " }")[0] == "call-position"


def test_the_callee_is_not_hidden_by_a_local_or_parameter():
    assert why(DOUBLE + "int f(int x) { int twice = 1; return twice(x); }")[0] == "call"
    assert why(DOUBLE + "int f(int twice) { return twice(1); }")[0] == "call"


def test_the_callee_is_declared_before_the_call(c):
    late = r"""int f(int x) { return g(x); }
    /*@ ensures \result == x; */ static int g(int x) { return x; }"""
    assert why(late) == ("call", "g is not declared with its parameters before the call")
    assert why("static int g();\n" + late)[0] == "call"
    assert run(c("static int g(int x);\n" + late), 4) == 4


def test_the_call_gives_each_parameter_one_argument():
    assert why(DOUBLE + "int f(int x) { return twice(x, x); }")[0] == "call"


def test_a_variadic_callee_is_refused():
    assert why("/*@ ensures 1; */ static int g(int x, ...) { return x; }\nint f(int x) { return g(x); }") \
        [1].startswith("g: variadic")


@pytest.mark.parametrize("callee", [
    "static int g(int x) { return x ? f(x - 1) : 0; }", "static int g(int x) { return g(x); }",
    "static int h(int x);\n/*@ ensures 1; */ static int g(int x) { return h(x); }\n"
    "static int h(int x) { return g(x); }"])
def test_recursion_through_any_chain_is_refused(callee):
    reason, detail = why("int f(int x);\n/*@ ensures 1; */ " + callee + "\nint f(int x) { return g(x); }")
    assert reason == "callee" and "recursion" in detail


def test_a_callee_without_a_contract_is_refused():
    assert why("static int g(int x) { return x; } int f(int x) { return g(x); }") == ("callee-contract", "g")
    reason, detail = why("static int h(int x) { return x; }\n/*@ ensures 1; */ static int g(int x) { return h(x); }\n"
                         "int f(int x) { return g(x); }")
    assert reason == "callee" and detail.startswith("g: callee-contract: h")


def test_a_callee_is_refused_for_its_own_reason_at_its_own_place():
    reason, detail, place = declined("/*@ ensures 1; */\nstatic int g(int x) {\n  return x << x; }\n"
                                     "int f(int x) { return g(x); }")
    assert reason == "callee" and detail.startswith("g: shift: ") and place == "f.c:3"


@pytest.mark.parametrize("head, note", [("static", False), ("static inline", False), ("static __inline__", False),
                                        ("", True), ("extern", True)])
def test_a_body_that_surely_runs_is_accepted(c, head, note):
    out = c(f"/*@ ensures 1; */ {head} int g(int x) {{ return x; }}\nint f(int x) {{ return g(x); }}")
    assert any("external linkage" in n for n in out.notes) == note


def test_a_callee_from_a_system_header_is_refused():
    source = ('# 1 "sys.h" 1 3\n/*@ ensures 1; */\nstatic int g(int x) { return x; }\n# 2 "f.c" 2\n'
              "int f(int x) { return g(x); }\n")
    plain, commented, sources = pair(source)
    with pytest.raises(c_machine.Refused) as got:
        translate(plain, commented, {**sources, "sys.h": ""})
    assert got.value.reason == "callee" and got.value.detail.startswith("g: system-header")


def test_static_on_the_prototype_covers_the_definition(c):
    out = c("static int g(int);\n/*@ ensures 1; */ inline int g(int x) { return x; }\nint f(int x) { return g(x); }")
    assert not any("external linkage" in n for n in out.notes)


@pytest.mark.parametrize("head", [
    "inline", "extern inline", "__inline", "__inline__",
    "extern __inline__ __attribute__((__gnu_inline__))", "static inline __attribute__((gnu_inline))",
    "__attribute__((weak))", '__attribute__((alias("h")))'])
def test_a_body_that_may_not_be_the_one_that_runs_is_refused(head):
    assert why(f"/*@ ensures 1; */ {head} int g(int x) {{ return x; }}\nint f(int x) {{ return g(x); }}")[0] == "callee"


def test_an_inline_prototype_makes_an_external_body_refused():
    assert why("inline int g(int);\n/*@ ensures 1; */ int g(int x) { return x; }\nint f(int x) { return g(x); }")[0] \
        == "callee"


def external(name):
    return f"/*@ ensures 1; */ int {name}(int x) {{ return x; }}\nint f(int x) {{ return {name}(x); }}"


def refused_under(source, knows):
    with pytest.raises(c_machine.Refused) as got:
        translate(*pair(source), knows=knows)
    return got.value.reason, got.value.detail


def internal(name):
    return external(name).replace("*/ int", "*/ static int")


@pytest.mark.parametrize("source", [external, internal], ids=["external", "static"])
def test_a_function_the_compiler_knows_is_refused_static_or_not(source):
    reason, detail = refused_under(source("g"), lambda names: {"g"})
    assert reason == "callee" and detail.startswith("g: builtin-name: the compiler knows g")


@pytest.mark.parametrize("source", [external, internal], ids=["external", "static"])
@pytest.mark.parametrize("knows", [None, lambda names: None], ids=["no-compiler", "no-answer"])
def test_a_callee_is_refused_when_the_compiler_cannot_be_asked(knows, source):
    assert refused_under(source("g"), knows)[1].startswith("g: builtin-name: the compiler cannot be asked")


@pytest.mark.parametrize("source", [external, internal], ids=["external", "static"])
@pytest.mark.parametrize("name", ["fputs", "puts", "memrchr", "isascii", "toascii", "strnlen", "strlcpy", "atoi",
                                  "atol", "atoll", "__helper", "_Helper"])
def test_a_name_the_compiler_replaces_without_saying_so_is_refused(name, source):
    assert why(source(name))[1].startswith(f"{name}: builtin-name")


def test_the_compiler_is_asked_once_about_every_callee():
    asked = []

    def knows(names):
        asked.append(set(names))
        return set()
    source = ("/*@ ensures 1; */ int g(int x) { return x; }\n/*@ ensures 1; */ int h(int x) { return g(x); }\n"
              "int f(int x) { return h(x) + g(x); }")
    translate(*pair(source), knows=knows)
    assert asked == [{"g", "h"}]
    translate(*pair(source.replace("*/ int", "*/ static int")), knows=knows)
    assert asked == [{"g", "h"}] * 2


# ------------------------------------------------------------ what a declaration says, read as a declaration

LENGTH = r"""/*@ requires \valid_read(a+(0..n-1)) && n > 0; ensures \result == 7; */
"""
READS = r"""/*@ requires \valid_read(p+(0..n-1)) && n > 0; ensures \result == 7; */
int f(const char *p, int n) { return g(p, n); }"""


@pytest.mark.parametrize("prototype, definition", [
    ("int g(const char a[static 1], int n);", "int g(const char *a, int n)"),
    ("int g(const char a[const static 4], int n);", "static int g(const char *a, int n)"),
    ("int g(const char [static 4], int);", "int g(const char *a, int n)"),
    ("inline int g(const char a[static 1], int n);", "inline int g(const char *a, int n)"),
    ("typedef int F(const char a[static 4], int n); F g;", "int g(const char *a, int n)"),
    ("int x, g(const char a[static 4], int n);", "static int g(const char *a, int n)")])
def test_a_callees_promise_of_at_least_n_elements_is_refused(prototype, definition):
    source = prototype + "\n" + LENGTH + definition + " { return 7; }\n" + READS
    reason, detail = why(source)
    assert reason == "callee" and ("array-static" in detail or "declaration-mismatch" in detail), detail


@pytest.mark.parametrize("prototype", [
    "int f(const char p[static 4], int n);", "typedef int F(const char a[static 4], int n); F f;"])
def test_the_functions_own_promise_of_at_least_n_elements_is_refused(prototype):
    source = prototype + "\n" + r"""/*@ requires \valid_read(p+(0..n-1)) && n > 0; */
    int f(const char *p, int n) { return 7; }"""
    assert why(source)[0] in ("array-static", "declaration-mismatch")


def test_static_in_a_parameters_brackets_is_not_static_linkage():
    source = ("int g(const char a[static 1], int n);\n" + LENGTH + "int g(const char *a, int n) { return 7; }\n"
              + READS)
    assert why(source)[0] == "callee"
    inline = LENGTH + "inline int g(const char *a, int n) { return 7; }\n" + READS
    assert why("int g(const char a[static 1], int n);\n" + inline)[0] == "callee"
    assert why(inline)[1].startswith("g: inline")


@pytest.mark.parametrize("theirs, mine", [
    ("long long", "long"), ("long", "long long"), ("char", "signed char"), ("signed char", "char"),
    ("unsigned char", "char"), ("unsigned long long", "unsigned long")])
def test_a_pointer_argument_points_to_the_same_c_type_by_name(theirs, mine):
    out = (r"/*@ requires \valid(o); assigns *o; */ " + f"static void g({theirs} *o) {{ *o = 1; }}\n"
           + r"/*@ requires \valid(p); assigns *p; */ " + f"void f({mine} *p) {{ g(p); }}")
    assert why(out)[0] == "argument"
    array = (r"/*@ requires \valid_read(a+(0..n-1)) && n > 0; */ " + f"static int g(const {theirs} *a, int n) "
             "{ return 1; }\n" + r"/*@ requires \valid_read(b+(0..m-1)) && m > 0; */ "
             + f"int f(const {mine} *b, int m) {{ return g(b, m); }}")
    assert why(array)[0] == "argument"


@pytest.mark.parametrize("theirs, mine", [
    ("long", "signed long int"), ("unsigned", "unsigned int"), ("int", "signed"), ("Word", "unsigned long")])
def test_two_spellings_of_one_c_type_are_one_type(c, theirs, mine):
    c("typedef long unsigned int Word;\n" + r"/*@ requires \valid(o); assigns *o; */ "
      + f"static void g({theirs} *o) {{ *o = 1; }}\n" + r"/*@ requires \valid(p); assigns *p; */ "
      + f"void f({mine} *p) {{ g(p); }}")


@pytest.mark.parametrize("theirs, mine, reason", [
    ("long *", "long long *", "pointer-type"), ("char *", "signed char *", "pointer-type"),
    ("enum A *", "enum B *", "enum-pointer"), ("int *", "enum A *", "enum-pointer"),
    ("enum { X } *", "enum { Y } *", "enum-scope")])
def test_a_pointer_field_is_copied_only_to_the_same_c_type(theirs, mine, reason):
    source = ("enum A { A0 }; enum B { B0 };\n" + f"struct S {{ {theirs}a; {mine}b; }};\n"
              + r"/*@ requires \valid(p); assigns p->a; */ void f(struct S *p) { p->a = p->b; }")
    assert why(source)[0] == reason


@pytest.mark.parametrize("mask, value", [("D", 16), ("(A | B)", 3), ("~B", -3)])
def test_an_enum_constant_is_a_constant_operand_of_a_bit_operation(c, mask, value):
    source = "enum { A = 1, B = 2, D = 1 << 4 }; " + r"/*@ ensures \result == (x & %s); */ int f(int x) { return x & %s; }"
    text = c(source % (mask, mask)).text
    assert text == c(source % (value, value)).text


BEHAVIORS = r"""/*@ requires 0 <= x <= 9;
    behavior low: assumes x < 5; ensures \result == 0;
    behavior high: assumes x >= 5; ensures \result == 1;
    complete behaviors; disjoint behaviors; */
"""


def test_complete_and_disjoint_behaviors_of_a_callee_are_carried(c):
    out = c(BEHAVIORS + "static int g(int x) { return x >= 5; }\nint f(int x) { return g(x > 9 ? 9 : x < 0 ? 0 : x); }")
    own = c(BEHAVIORS + "int f(int x) { return x >= 5; }")
    method = methods(out)["g_value"]
    assert len(own.task["ensures"]) == 4 and len(method["ensures"]) == 5       # its range, then the same four
    assert [e["op"] for e in method["ensures"][1:]] == [e["op"] for e in own.task["ensures"]] \
        == ["implies", "implies", "or", "not"]


@pytest.mark.parametrize("callee_first", [False, True], ids=["operation-first", "callee-first"])
def test_a_method_never_takes_the_name_of_an_operations_method(c, callee_first):
    others = r"""/*@ requires 0 <= x <= 9; ensures \result == x + 1; */ static int h(int x) { return x + 1; }
    /*@ requires \valid(add) && 0 <= x <= 9; assigns *add; ensures *add == 3; */
    static void i32(int *add, int x) { *add = 3; }
    """
    body = "i32(p, x); y = x + 1;" if callee_first else "y = x + 1; i32(p, x);"
    out = c(others + r"/*@ requires \valid(p) && 0 <= x <= 9; assigns *p; ensures *p == 3; */ "
            "int f(int *p, int x) { int y; " + body + " return y; }")
    assert run(out, 4) == (5, 3)
    names_ = [m["name"] for m in out.task["methods"]]
    # one is the operation's; the callee's has another number
    assert "i32_add" in names_ and len([n for n in names_ if n.startswith("i32_add_")]) == 1
    assert len(set(names_)) == len(names_)


@pytest.mark.parametrize("answered, expected", [(2, {"abs"}), (1, None)], ids=["all", "one-missing"])
def test_the_question_asks_both_spellings_and_wants_every_answer(monkeypatch, answered, expected):
    def compiled(words, input, **kw):
        asks = re.findall(r'#if (.*)\n"(\w+)" 1', input.decode())
        out = [f'"{n}" {int(n == "abs" and "__has_builtin(abs)" in c and "__has_builtin(__builtin_abs)" in c)}'
               for c, n in asks]
        return SimpleNamespace(returncode=0, stdout="\n".join(out[:answered]).encode())
    monkeypatch.setenv("T_CC", "a-compiler")
    monkeypatch.setattr(c_machine.subprocess, "run", compiled)
    assert c_machine.known_names({"abs", "mine"}) == expected


@pytest.mark.skipif(compiler_refusal() is not None, reason="no C compiler for x86-64 Linux")
def test_the_compiler_says_which_names_it_knows(monkeypatch, tmp_path):
    assert c_machine.known_names({"abs", "memcpy", "printf", "mine"}) == {"abs", "memcpy", "printf"}
    path = tmp_path / "f.c"
    path.write_text(external("abs"), newline="\n")
    with pytest.raises(c_machine.Refused, match="the compiler knows abs"):
        c_machine.translate(path, "f")
    path.write_text(external("mine"), newline="\n")
    c_machine.translate(path, "f")
    monkeypatch.setenv("T_CC", "no-such-compiler")
    assert c_machine.known_names({"abs"}) is None


def test_a_callee_declared_again_with_an_annotation_is_refused():
    reason, detail = why("/*@ ensures 1; */ static int g(int x) { return x; }\nint f(int x) { return g(x); }\n"
                         "static int (*table[1])(int) __attribute__((unused)) = {g};")
    assert reason == "callee" and detail.startswith("g: declaration-mismatch")


@pytest.mark.parametrize("argument", ["&p->a", "&x", "(T *) p", "0", "p + 1"])
def test_a_pointer_argument_is_the_callers_own_parameter_whole(argument):
    source = PAIR + "typedef struct S T;\n" + r"""/*@ requires \valid_read(q); */
    static int g(const T *q) { return q->a; }
    /*@ requires \valid_read(p); */ int f(const T *p, int x) { return g(ARG); }"""
    assert why(source.replace("ARG", argument))[0] == "argument"


def test_a_local_that_hides_a_parameter_is_not_passed_as_it():
    assert why(r"""/*@ requires \valid(o); assigns *o; */ static void g(int *o) { *o = 1; }
    /*@ requires \valid(p); assigns *p; */ void f(int *p) { *p = 0; { int p = 0; g(p); } }""")[0] == "argument"


def test_a_method_leaves_a_name_the_c_uses_later_to_the_c(c):
    out = c(r"""/*@ ensures 1; */ static int g(int x) { return x; }
    int f(int x) { int y = g(x); int g_value = y; return g_value; }""")
    assert [m["name"] for m in out.task["methods"]] == ["g_value_1"]
    assert "var g_value: int" in out.text


def test_a_pointer_argument_keeps_its_type():
    other = PAIR +"struct T { int a; int b; };\n" + r"""/*@ requires \valid_read(q); */
    static int g(const struct T *q) { return q->a; }
    /*@ requires \valid_read(p); */ int f(const struct S *p) { return g(p); }"""
    assert why(other)[0] == "argument"
    wide = r"""/*@ requires \valid(o); assigns *o; */ static void g(long *o) { *o = 1; }
    /*@ requires \valid(p); assigns *p; */ void f(int *p) { g(p); }"""
    assert why(wide)[0] == "argument"


def test_a_by_value_struct_is_not_passed():
    assert why(PAIR + "/*@ ensures 1; */ static int g(struct S s) { return s.a; }\n"
               "int f(struct S s) { return g(s); }")[0] == "argument"


def test_a_callee_does_not_write_through_a_const_parameter_of_the_caller():
    assert why(PAIR + r"""/*@ requires \valid(q); assigns q->a; */ static void g(struct S *q) { q->a = 1; }
    /*@ requires \valid(p); assigns p->a; */ void f(const struct S *p) { g(p); }""")[0] == "const-write"


def test_one_object_is_not_passed_twice_to_a_callee_that_writes_it(c):
    head = PAIR + r"""/*@ requires \valid(q) && \valid_read(r) && \separated(q, r); assigns q->a; */
    static void g(struct S *q, const struct S *r) { q->a = r->b; }
    /*@ requires \valid_read(q) && \valid_read(r); */
    static int h(const struct S *q, const struct S *r) { return q->a + r->b; }
    """
    out = c(head + r"/*@ requires \valid_read(p); */ int f(const struct S *p) { return h(p, p); }")
    assert run(out, 2, 3) == 5
    assert why(head + r"/*@ requires \valid(p); assigns p->a; */ void f(struct S *p) { g(p, p); }")[0] \
        == "aliased-argument"


@pytest.mark.parametrize("argument", ["p->b", "p->a + 1", "(*p).b"])
def test_a_field_of_an_object_the_callee_writes_is_not_passed(argument):
    assert why(PAIR + r"""/*@ requires \valid(q); assigns q->a; */ static void g(struct S *q, int v) { q->a = v; }
    /*@ requires \valid(p); assigns p->a; */ void f(struct S *p) { g(p, """ + argument + "); }")[0] \
        == "aliased-argument"


def test_the_callees_validity_follows_from_the_callers(c):
    g = PAIR +r"""/*@ requires \valid(q); */ static int g(struct S *q) { return q->a; }
    """
    assert why(g + r"/*@ requires \valid_read(p); */ int f(struct S *p) { return g(p); }")[0] == "validity"
    assert why(g + "int f(struct S *p) { return g(p); }")[0] in ("validity", "pointer")
    assert run(c(g + r"/*@ requires \valid(p); */ int f(struct S *p) { return g(p); }"), 4) == 4


def test_the_callees_separation_follows_from_the_callers():
    source = PAIR + r"""/*@ requires \valid_read(q) && \valid_read(r) && \separated(q, r); */
    static int g(const struct S *q, const struct S *r) { return q->a + r->a; }
    /*@ requires \valid_read(p) && \valid_read(o) SEP; */
    int f(const struct S *p, const struct S *o) { return g(p, o); }"""
    assert why(source.replace("SEP", ""))[0] == "separation-missing"
    translate(*pair(source.replace("SEP", r"&& \separated(o, p)")))


def test_an_object_a_callee_writes_is_one_the_caller_writes():
    source = PAIR + r"""/*@ requires \valid(q); assigns q->a; */ static void g(struct S *q) { q->a = 1; }
    /*@ requires \valid(p) && \valid_read(o); assigns p->a; */
    int f(struct S *p, const struct S *o) { g(p); return o->a; }"""
    assert why(source)[0] == "separation-missing"
    assert why(source.replace(r"assigns p->a; */", r"*/").replace(r"&& \valid_read(o);",
                                                                  r"&& \valid_read(o) && \separated(p, o);")) \
        [0] == "assigns-missing"


def test_a_callee_writes_only_what_its_assigns_lists():
    assert why(PAIR + r"""/*@ requires \valid(q); assigns q->a; */ static void g(struct S *q) { q->a = 1; q->b = 2; }
    /*@ requires \valid(p); assigns p->a, p->b; */ void f(struct S *p) { g(p); }""")[1] \
        .startswith("g: assigns: q->b")


def test_the_callers_assigns_covers_what_a_callee_writes():
    assert why(BUMP + r"/*@ requires \valid(p); assigns p->b; */ void f(struct S *p) { bump(p, 1); }")[0] == "assigns"
    assert why(BUMP + r"""/*@ requires \valid(p); assigns p->a; */ void f(struct S *p) {
      /*@ loop assigns i; loop variant 3 - i; */ for (int i = 0; i < 3; i++) bump(p, 1); }""")[0] == "loop-assigns"


def test_a_call_assigns_definitely_and_a_loop_keeps_the_range(c):
    out = c(r"""/*@ requires \valid(o); assigns *o; */ static void set(int *o, int v) { *o = v; }
    /*@ requires \valid(p); assigns *p; */ void f(int *p, int n) {
      set(p, 0);
      /*@ loop invariant 0 <= i <= 3; loop variant 3 - i; */ for (int i = 0; i < 3; i++) set(p, n); }""")
    assert run(out, 8) == 8
    assert "invariant -2147483648 <= p and p <= 2147483647" in invariants(out)


# ------------------------------------------------------------ shifts and bit operations

INTS = {"signed char": (True, 8), "unsigned char": (False, 8), "short": (True, 16), "unsigned short": (False, 16),
        "int": (True, 32), "unsigned": (False, 32), "long": (True, 64), "unsigned long": (False, 64)}


def wrap(v, signed, bits):
    half = 1 << (bits - 1) if signed else 0
    return (v + half) % (1 << bits) - half


def edges(signed, bits):
    top = 1 << (bits - 1)
    raw = (-top, -1, 0, 1, 5, top - 1, top, top + 1, (1 << bits) - 1, 0x5A5A5A5A5A5A5A5A)
    return sorted({wrap(v, signed, bits) for v in raw})


# (text, value) of constants, with the C type each has
MASKS = [("0", 0), ("1", 1), ("-1", -1), ("0x80", 0x80), ("-6", -6), ("0x7fffffff", 0x7fffffff),
         ("0x80000000", 0x80000000), ("0x55555555u", 0x55555555), ("(1<<19)", 1 << 19), ("~(1<<3)", ~8),
         ("0x8000000000000001ull", 0x8000000000000001), ("~0xFFul", (1 << 64) - 256)]


def mask_type(text):
    """(signed, bits) of the constant, as C types it on this target."""
    if "ul" in text:
        return False, 64
    if text.endswith("u") or text == "0x80000000":
        return False, 32
    return True, 32


@pytest.mark.parametrize("name", INTS)
@pytest.mark.parametrize("o", ["&", "|", "^"])
def test_a_constant_mask_has_cs_value_for_every_type(c, name, o):
    signed, bits = INTS[name]
    for text, k in MASKS:
        ks, kb = mask_type(text)
        # the usual arithmetic conversions, after the promotion of a narrow operand to int
        xs, xb = (True, 32) if bits < 32 else (signed, bits)
        ts, tb = (xs, max(xb, kb)) if xs == ks else ((xs, xb) if (not xs and xb >= kb) or (xs and xb > kb)
                                                     else (ks, kb))
        forms = [c(f"long f({name} x) {{ return x {o} {text}; }}"), c(f"long f({name} x) {{ return {text} {o} x; }}")]
        stored = c(f"{name} f({name} x) {{ x {o}= {text}; return x; }}")
        for x in edges(signed, bits):
            a, b = wrap(x, ts, tb), wrap(k, ts, tb)
            value = wrap({"&": a & b, "|": a | b, "^": a ^ b}[o], ts, tb)
            for out in forms:
                assert run(out, x) == wrap(value, True, 64), (name, o, text, x)
            assert run(stored, x) == wrap(value, signed, bits), (name, o, text, x)


@pytest.mark.parametrize("name", INTS)
def test_complement_and_shifts_have_cs_value_for_every_type(c, name):
    signed, bits = INTS[name]
    s, b = (True, 32) if bits < 32 else (signed, bits)
    out = c(f"long f({name} x) {{ return ~x; }}")
    for x in edges(signed, bits):
        assert run(out, x) == wrap(wrap(~x, s, b), True, 64), x
    for n in (0, 1, 7, b - 1):
        right, left = c(f"long f({name} x) {{ return x >> {n}; }}"), c(f"long f({name} x) {{ return x << {n}; }}")
        for x in edges(signed, bits):
            assert run(right, x) == wrap(x >> n, True, 64), (x, n)
            if s and not (0 <= x and x << n < 1 << (b - 1)):
                assert run(left, x) == UNDEFINED, (x, n)          # ISO C 6.5.7: negative, or not representable
            else:
                assert run(left, x) == wrap(wrap(x << n, s, b), True, 64), (x, n)


def test_a_shift_has_the_type_of_its_left_operand(c):
    assert run(c("long f(int x) { return x >> 1ul; }"), -3) == -2
    assert run(c("long f(unsigned x) { return x << 4l; }"), UINT_MAX) == UINT_MAX - 15
    assert run(c("long f(long x) { return x << 40; }"), 1) == 1 << 40
    assert kinds(c("int f(int x) { return x << 1; }")) == [("signed-shift", "i32_shl", "x << 1")]
    out = c("int f(int x) { return x >> 1; }")
    assert any(n.startswith("implementation-defined: a right shift") for n in out.notes)
    assert run(c("int f(unsigned char x) { x <<= 7; return x; }"), 3) == 128


def test_flags_in_a_condition_and_a_contract(c):
    head = "static const unsigned long DIRTY = (1ULL<<43);\n"
    out = c(head + r"""/*@ ensures \result == 1 <==> (x & (1ULL<<43)) != 0; ensures \result == 0 || \result == 1; */
        int f(unsigned long x) { if (x & DIRTY) return 1; return 0; }""")
    assert run(out, 1 << 43) == 1 and run(out, ULONG_MAX) == 1 and run(out, (1 << 43) - 1) == 0
    out = c(r"""/*@ ensures \result <==> (x & -8) == -8; */ int f(int x) { return (x & -8) == -8; }""")
    assert [run(out, x) for x in (INT_MIN, -9, -8, -1, 0, INT_MAX)] == [0, 0, 1, 1, 0, 0]


def test_a_contract_reads_bit_operators_over_unbounded_integers(c):
    out = c(r"""/*@ ensures \result == ~x; */ int f(int x) { return -1 - x; }""")
    assert run(out, INT_MIN) == INT_MAX
    false_ensures(c(r"""/*@ ensures \result == ~x; */ unsigned f(unsigned x) { return ~x; }"""), 0)
    out = c(r"""/*@ requires 0 <= x < 100; ensures \result == (x << 3) + (x >> 1) + (x | 6) - (x ^ 3); */
        int f(int x) { return x * 8 + x / 2 + (x | 6) - (x ^ 3); }""")
    assert [run(out, x) for x in (0, 1, 99)] == [3, 8 + 0 + 7 - 2, 8 * 99 + 49 + (99 | 6) - (99 ^ 3)]


def test_a_masked_expression_is_computed_once(c):
    out = c("int f(int x) { return ((((x + 1) | 1) | 2) | 4) | 8; }")
    assert run(out, 16) == 31 and len(out.text) < 2000


# ------------------------------------------------------------ file-scope variables

def test_a_global_read_is_an_input_with_its_range(c):
    out = c(r"short g; int f(int x) { return g + x; }")
    assert names(out) == ["x", "g"] and run(out, 1, -32768) == -32767
    assert run(out, 1, 40000) == "outside requires"
    assert any(n == "g is the file-scope g" for n in out.notes)
    assert run(c("extern unsigned g; unsigned f(void) { return g + 1; }"), UINT_MAX) == 0
    assert run(c("const int g = 7; int f(int x) { return g + x; }"), 1) == 8           # the constant itself


def test_a_global_written_is_a_result_that_assigns_lists(c):
    out = c(r"""static int g; /*@ requires g < 100; assigns g; ensures g == \old(g) + 1 && \result == \old(g); */
        int f(void) { int old = g; g++; return old; }""")
    assert run(out, -5) == (-5, -4) and run(out, INT_MIN) == (INT_MIN, INT_MIN + 1)
    out = c(r"int g; /*@ assigns g; ensures g == (on != 0); */ void f(int on) { g = on != 0; }")
    assert run(out, 3, 99) == 1
    out = c(r"unsigned g; /*@ assigns g; */ void f(void) { g |= 4; g &= ~1; g <<= 1; }")
    assert run(out, 1) == 8 and run(out, UINT_MAX) == UINT_MAX - 3
    for head in ("", r"/*@ assigns \nothing; */ "):
        assert refusal(*pair("int g; " + head + "void f(void) { g = 1; }")) \
            == ("assigns-missing" if not head else "assigns")


def test_a_field_of_a_global_struct(c):
    out = c(r"""static struct { int active; unsigned char step; } ldb = {0};
        int f(void) { return ldb.active && ldb.step; }""")
    assert names(out) == ["ldb_active", "ldb_step"] and run(out, -1, 255) == 1 and run(out, 1, 0) == 0
    out = c(r"""struct S { int a; struct { int b; } in; }; extern struct S server;
        /*@ requires server.in.b < 10; assigns server.in.b; ensures server.in.b == \old(server.in.b) + 1; */
        void f(void) { server.in.b += 1; }""")
    assert run(out, 9) == 10


def test_a_global_in_a_loop_keeps_its_range(c):
    out = c(r"""int g; /*@ requires 0 <= n <= 3; assigns g; */ void f(int n) { g = 0;
        /*@ loop invariant 0 <= i <= n; loop invariant g == i; loop assigns i, g; loop variant n - i; */
        for (int i = 0; i < n; i++) g++; }""")
    assert run(out, 3, -7) == 3
    assert "invariant -2147483648 <= g_1 and g_1 <= 2147483647" in invariants(out)


def test_a_pointer_parameter_is_apart_from_a_global_when_either_is_written(c):
    head = "struct S { int a; }; struct S s; int g; "
    for source in (r"/*@ requires \valid(p); assigns *p; */ int f(int *p) { *p = 1; return g; }",
                   r"/*@ requires \valid_read(p); assigns g; */ int f(const struct S *p) { g = 1; return p->a; }",
                   r"/*@ requires \valid(p); assigns p->a; */ int f(struct S *p) { p->a = 1; return s.a; }",
                   r"/*@ requires \valid_read(p + (0..n-1)); assigns g; */ int f(const int *p, int n) "
                   r"{ g = 1; return n; }",
                   r"/*@ requires \valid(p); requires g > 0; assigns *p; */ void f(int *p) { *p = 0; }"):
        assert refusal(*pair(head + source)) == "separation-missing", source
    out = c(head + r"""/*@ requires \valid(p) && \separated(p, &g); assigns *p, g; ensures *p == 1 && g == 2; */
        void f(int *p) { *p = 1; g = 2; }""")
    assert run(out, 9) == (1, 2)
    c(head + r"""/*@ requires \valid_read(p); */ int f(const struct S *p) { return p->a + s.a + g; }""")


@pytest.mark.parametrize("reason,source", [
    ("volatile", "volatile int g; int f(void) { return g; }"),
    ("volatile", "extern volatile int g; int g; int f(void) { return g; }"),
    ("atomic", "_Atomic int g; int f(void) { return g; }"),
    ("thread", "__thread int g; int f(void) { return g; }"),
    ("attribute", "int g __attribute__((weak)); int f(void) { return g; }"),
    ("attribute", 'int g; extern int h __attribute__((alias("g"))); int f(void) { return g; }'),
    ("incomplete-struct", "extern struct T g; int f(void) { return g.a; }"),
    ("hidden-global", "int g; int f(void) { int x = g; { int g = 1; return g + x; } }"),
    ("hidden-global", r"int g; /*@ requires g > 0; */ int f(void) { int g = 1; return g; }"),
    ("hidden-global", "int g; static int h(void); /*@ ensures 1; */ static int h(void) { return g; }\n"
                      "int f(void) { int g = 1; return h() + g; }"),
    ("static-local", "int f(void) { static int g; return g; }"),
    ("address-of", "int g; int f(void) { return &g != 0; }"),
    ("const-write", "const int g; void f(void) { g = 1; }"),
    ("float-may-be-nan", "double g; int f(void) { return g != 0; }"),
])
def test_refused_with_globals(reason, source):
    assert refusal(*pair(source)) == reason


READ = r"int g; /*@ ensures \result == g; */ static int get(void) { return g; }" "\n"
STEP = r"""int g; /*@ requires g < 1000; assigns g; ensures g == \old(g) + 1; */ static void step(void) { g++; }
"""


def test_a_callees_reads_are_inputs_at_that_moment(c):
    out = c(READ + r"/*@ assigns g; */ int f(void) { int a; int b; a = get(); g = 5; b = get(); return a - b; }")
    assert run(out, 8) == (3, 5)


def test_a_callees_writes_come_back_and_the_callers_assigns_covers_them(c):
    out = c(STEP + r"""/*@ requires g < 10; assigns g; ensures g == \old(g) + 2; */
        static void twice(void) { step(); step(); }
        /*@ requires g == 0; assigns g; ensures g == 2; */ void f(void) { twice(); }""")
    assert run(out, 0) == 2
    assert why(STEP + "void f(void) { step(); }")[0] == "assigns-missing"
    assert why(STEP + r"/*@ assigns \nothing; */ void f(void) { step(); }")[0] == "assigns"
    assert why(STEP + r"/*@ assigns g; */ int f(void) { return g + (step(), 1); }")[0] == "comma-expression"
    assert why(READ.replace("return g", "g = 1; return g").replace("ensures", "assigns g; ensures")
               + r"/*@ assigns g; */ int f(void) { return g + get(); }")[0] == "call-position"
    assert why(STEP + r"/*@ requires \valid(p); assigns *p, g; */ void f(int *p) { *p = 0; step(); }")[0] \
        == "separation-missing"


def test_a_callee_with_a_pointer_and_a_global_needs_them_apart():
    head = r"""int g; /*@ requires \valid(p) && \separated(p, &g); assigns *p; ensures *p == g; */
    static void copy(int *p) { *p = g; }
    """
    assert why(head + r"/*@ requires \valid(q); assigns *q; */ void f(int *q) { copy(q); }")[0] \
        == "separation-missing"
    out = translate(*pair(head + r"""/*@ requires \valid(q) && \separated(q, &g); assigns *q; */
        void f(int *q) { copy(q); }"""))
    assert run(out, 4) == 4


# ------------------------------------------------------------ unions

UNION = "struct R { union { struct { int on; int n; } file; long raw; } io; union { int a; unsigned b; }; };\n"


def test_one_member_of_a_union_is_a_field(c):
    out = c(UNION + r"""/*@ requires \valid(r); assigns r->io.file.on; ensures r->io.file.on == v; */
        void f(struct R *r, int v) { r->io.file.on = v; }""")
    assert run(out, 0, -1) == -1
    out = c(UNION + r"/*@ requires \valid_read(r); */ int f(const struct R *r) { return r->io.file.n + r->a; }")
    assert run(out, 1, 2) == 3
    assert run(c("struct U { union { int i; long l; } u; } g; int f(void) { return g.u.i; }"), INT_MIN) == INT_MIN


@pytest.mark.parametrize("body", [
    "return r->io.file.on + r->io.raw;",
    "return r->a + r->b;",
    "r->a = 1; return r->b;",
    "return r->io.file.on + get(r);",
])
def test_two_members_of_one_union_are_refused(body):
    source = UNION + r"""/*@ requires \valid_read(r); */ static int get(const struct R *r) { return r->io.raw; }
        /*@ requires \valid(r); assigns r->a; */ int f(struct R *r) { """ + body + " }"
    assert why(source)[0] == "union"


def test_a_contract_that_names_another_member_is_refused():
    assert why(UNION + r"""/*@ requires \valid_read(r) && r->b > 0; */
        int f(const struct R *r) { return r->a; }""")[0] == "union"
    assert why("union U { int i; long l; }; union U g; int f(void) { return g.i; }")[0] == "union"


BOOLS = "struct B { union { _Bool a; _Bool bit : 1; unsigned char b; struct { struct { _Bool deep; } in; }; } u; " \
        "union { _Bool anon; int n; }; _Bool plain; };\n"


@pytest.mark.parametrize("source", [
    r"/*@ requires \valid_read(p); */ int f(const struct B *p) { return p->u.a; }",
    r"/*@ requires \valid_read(p); */ int f(const struct B *p) { return p->u.bit; }",
    r"/*@ requires \valid_read(p); */ int f(const struct B *p) { return p->u.in.deep; }",
    r"/*@ requires \valid_read(p); */ int f(const struct B *p) { return p->anon; }",
    "int f(struct B s) { return s.u.a; }",
    "struct B g; int f(void) { return g.u.a; }",
    r"/*@ requires \valid_read(p) && p->u.a == 0; */ int f(const struct B *p) { return 0; }",
    r"/*@ requires \valid_read(p); */ static int get(const struct B *p) { return p->anon; }" "\n"
    r"/*@ requires \valid_read(p); */ int f(const struct B *p) { return get(p); }",
    "struct B g; /*@ ensures 1; */ static int get(void) { return g.u.a; }\nint f(void) { return get(); }",
])
def test_a_bool_in_a_union_may_hold_any_byte_and_is_refused(source):
    assert "union-bool" in ": ".join(why(BOOLS + source))


def test_a_bool_outside_a_union_is_still_read(c):
    out = c(BOOLS + r"/*@ requires \valid_read(p); */ int f(const struct B *p) { return p->plain + p->u.b; }")
    assert run(out, 2, 1) == 3


@pytest.mark.parametrize("source", [
    "extern long zone; int f(void) { return zone != 0; }",
    "extern long zone; int f(void) { zone = 1; return 0; }",
    "struct z { int a; }; extern struct z zone; int f(void) { return zone.a; }",
    "extern long zone; /*@ ensures 1; */ static int get(void) { return zone != 0; }\nint f(void) { return get(); }",
])
def test_a_global_of_a_system_header_is_refused(source):
    head, _, rest = source.partition(" int f(") if "get" not in source else source.partition(" /*@")
    rest = (" int f(" if "get" not in source else " /*@") + rest
    assert "system-header" in ": ".join(why('# 1 "sys.h" 1 3\n' + head + '\n# 2 "f.c" 2\n' + rest))


@pytest.mark.parametrize("term", ["x == 1 & 1", "x & x == 1", "1 | (x > 0)", r"\true ^ 1", "~(x == 0)",
                                  "(x != 0) << 1", "1 >> (x < 0)", "!x & 1", "(x ? x > 1 : x > 2) & 1"])
def test_a_truth_value_is_no_operand_of_a_bit_operator(term):
    source = "/*@ ensures (" + term + ") == 0; */ int f(int x) { return 0; }"
    assert why(source)[0] == "contract-expression"


# ------------------------------------------------------------ floats

@pytest.fixture
def fc(c):
    return c


def fwhy(source, **macros):
    with pytest.raises(c_machine.Refused) as got:
        translate(*pair(source, **macros))
    return got.value.reason


def F(v):
    """v as a binary32 value."""
    return interp.round_fraction(Fraction(v), "float32")

R1 = r"-1000.0 <= x <= 1000.0"


def near(a, b):
    return a == b and type(a) is type(b)


def test_double_and_float_are_t_types(fc):
    out = fc("/*@ requires \\is_finite(x) && \\is_finite(y); */ double f(double x, float y) { return x + y; }")
    assert [p["type"] for p in out.task["params"]] == ["float", "float32"]
    assert run(out, 0.1, F(0.1)) == 0.1 + float(F(0.1))
    assert run(out, 1e308, F(0.0)) == 1e308
    assert any("round to nearest" in n for n in out.notes)


def test_a_float_operation_rounds_once_in_its_size(fc):
    out = fc("/*@ requires \\is_finite(x); */ float f(float x) { return x + 0.1f - 1.5f * x / 3.0f; }")
    x = F(16777216.0)
    r32 = lambda v: interp.round_fraction(v, "float32")     # noqa: E731
    want = r32(Fraction(r32(Fraction(x) + Fraction(F(0.1)))) - Fraction(r32(Fraction(r32(Fraction(3, 2) * Fraction(x))) / 3)))
    assert near(run(out, x), want)
    out = fc("float f(void) { return 0.1f + 0.2f; }")
    assert near(run(out), r32(Fraction(F(0.1)) + Fraction(r32(Fraction("0.2")))))
    assert run(fc("double f(void) { return 0.1 + 0.2; }")) == 0.30000000000000004


def test_a_result_that_is_not_finite_and_a_zero_divisor_are_undefined(fc):
    out = fc("/*@ requires \\is_finite(x) && \\is_finite(y); */ double f(double x, double y) { return x / y; }")
    assert run(out, 1.0, 0.0) == UNDEFINED and run(out, 1e308, 1e-300) == UNDEFINED
    out = fc("/*@ requires \\is_finite(x); */ float f(double x) { return x; }")
    assert near(run(out, 0.1), F(interp.round_fraction(Fraction(0.1), "float32"))) and run(out, 1e308) == UNDEFINED
    assert ("float-finite", "", "x") in kinds(out)


def test_conversions_between_the_sizes_are_written(fc):
    out = fc("/*@ requires \\is_finite(x); */ double f(float x) { double y = x; return y * 0.1; }")
    assert run(out, F(3.0)) == 3.0 * 0.1
    out = fc("/*@ requires \\is_finite(x); */ int f(float x) { return x < 0.1; }")
    assert run(out, F(0.1)) == 0               # binary32 0.1 is above binary64 0.1
    out = fc("/*@ requires \\is_finite(x); */ int f(float x) { return x > 0.1; }")
    assert run(out, F(0.1)) == 1


def test_a_float_in_a_condition_is_compared_with_zero(fc):
    out = fc("/*@ requires \\is_finite(x); */ int f(double x) { if (x) return 1; return !x ? 2 : x && 3; }")
    assert [run(out, v) for v in (1.0, -0.0, 0.0, -1e-300)] == [1, 2, 2, 1]
    out = fc("/*@ requires \\is_finite(x); */ double f(double x) { return x > 0.0 ? x : -x; }")
    assert run(out, -2.5) == 2.5
    out = fc("/*@ requires \\is_finite(x); */ double f(double x) { x += 1; x *= 2.0f; x -= -3; x /= 4; return x; }")
    assert run(out, 1.0) == 1.75


@pytest.mark.parametrize("text, value", [
    ("1.5", 1.5), (".5", 0.5), ("2.", 2.0), ("1e3", 1000.0), ("25e-2", 0.25), ("0x1.8p3", 12.0), ("0X.8P1", 1.0),
    ("0x1p-3", 0.125), ("0.1", 0.1), ("-0.75", -0.75)])
def test_floating_constants(fc, text, value):
    assert run(fc(f"double f(void) {{ return {text}; }}")) == value
    assert run(fc(f"float f(void) {{ return {text}f; }}")) == interp.round_fraction(Fraction(value) if value != 0.1
                                                                                  else Fraction("0.1"), "float32")


def test_a_constant_the_compiler_reads_otherwise_is_refused():
    source = "double f(void) { return 0.1; }"
    with pytest.raises(c_machine.Refused) as got:
        c_machine.translate_preprocessed(*pair(source)[:2], "f", pair(source)[2], lambda n: set(),
                                         literals=lambda pairs: False)
    assert got.value.reason == "literal"


def test_an_integer_constant_is_rounded(fc):
    assert run(fc("float f(void) { return 16777217; }")) == 16777216.0
    assert run(fc("double f(void) { double x = -(1 << 3); return x + 2; }")) == -6.0
    assert run(fc("static const double K = 2.5; static const float M = -3; double f(void) { return K * M; }")) == -7.5


@pytest.mark.parametrize("init, value", [("-1u", 4294967295.0), ("-0x80000000", 2147483648.0),
                                         ("-(1u << 31)", 2147483648.0), ("+-1", -1.0), ("- -2.5", 2.5)])
def test_a_sign_belongs_to_the_integer_it_stands_before(fc, init, value):
    """C negates in the integer's own type and converts the result."""
    assert run(fc(f"static const double K = {init}; double f(void) {{ return K; }}")) == value


def test_a_negation_that_overflows_starts_no_float(fc):
    with pytest.raises(c_machine.Refused):
        fc("static const double K = -(-2147483647 - 1); double f(void) { return K; }")


@pytest.mark.parametrize("reason, source", [
    ("int-to-float", "double f(int x) { return x; }"),
    ("int-to-float", "double f(int x) { return (double) x; }"),
    ("int-to-float", "/*@ requires \\is_finite(x); */ double f(double x, int n) { return x * n; }"),
    ("float-to-int", "/*@ requires \\is_finite(x); */ int f(double x) { return x; }"),
    ("float-to-int", "/*@ requires \\is_finite(x); */ int f(double x) { return (int) x; }"),
    ("float-to-int", "/*@ requires \\is_finite(x); */ int f(double x) { _Bool b = x; return b; }"),
    ("float-increment", "double f(void) { double x = 1.0; x++; return x; }"),
    ("float-remainder", "double f(void) { double x = 1.0; x %= 2; return x; }"),
    ("float-bit-operation", "double f(void) { double x = 1.0; return x & 1; }"),
    ("float-bit-operation", "double f(void) { double x = 1.0; return ~x; }"),
    ("float-switch", "int f(void) { double x = 1.0; switch (x) { case 1: return 1; } return 0; }"),
    ("long-double", "int f(void) { return 1.0L > 0; }"),
    ("long-double", "long double f(void) { return 1; }"),
    ("complex", "double _Complex g; double _Complex f(void) { return g; }"),
    ("float-type", "int f(void) { _Float16 x = 0; return 0; }"),
    ("float-type", "int f(void) { _Decimal64 x = 0; return 0; }"),
    ("literal", "double f(void) { return 1e400; }"),
    ("float-array", "/*@ requires \\valid_read(a + (0..n-1)); */ int f(const double *a, int n) { return n; }"),
    ("float-array", "static const double t[2] = {1.0, 2.0}; double f(void) { return t[0]; }"),
    ("local-array", "int f(void) { double a[2]; return 0; }"),
    ("union-float", "struct S { union { double d; long l; } u; }; "
                    "/*@ requires \\valid_read(p); */ int f(const struct S *p) { return p->u.d > 0; }"),
    ("call", "double sin(double); /*@ requires \\is_finite(x); */ double f(double x) { return sin(x); }"),
])
def test_refused_floats(reason, source):
    assert fwhy(source) == reason


@pytest.mark.parametrize("macros", [
    {"__FLT_EVAL_METHOD__": "2"}, {"__FMA__": "1"}, {"__FP_FAST_FMA": "1"}, {"__FP_FAST_FMAF": "1"},
    {"__FAST_MATH__": "1"}, {"__FINITE_MATH_ONLY__": "1"}, {"__DBL_MANT_DIG__": "64"}, {"__FLT_MANT_DIG__": "53"}])
def test_floats_are_refused_under_another_build(macros):
    assert fwhy("double f(void) { return 1.0; }", **macros) == "float-environment"
    translate(*pair("int f(int x) { return x; }", **macros))


@pytest.mark.parametrize("line", ["#pragma STDC FP_CONTRACT ON", "#pragma STDC FP_CONTRACT DEFAULT",
                                  "#pragma STDC FENV_ACCESS ON", "#pragma STDC CX_LIMITED_RANGE ON",
                                  "#pragma STDC FENV_ROUND FE_UPWARD",
                                  "int fesetround(int);", "extern int fegetround(void);"])
def test_floats_are_refused_beside_another_environment(line):
    assert fwhy(line + "\ndouble f(void) { return 1.0; }") == "float-environment"
    if line.startswith("#"):
        translate(*pair(line + "\nint f(int x) { return x; }"))


@pytest.mark.parametrize("requires", [
    "", "x == x", "x >= 0.0", "x <= 1.0", "x != 0.0", "-1.0 <= y <= 1.0", "x >= 0.0 || x <= 1.0",
    r"x >= -1.0 && x <= y && \is_finite(y)", r"\is_finite((float) x)"])
def test_a_float_from_outside_must_be_shown_finite(requires):
    head = f"/*@ requires {requires}; */ " if requires else ""
    y = ", double y" if "y" in requires else ""
    assert fwhy(head + f"int f(double x{y}) {{ return x > 0; }}") in ("float-may-be-nan", "real-arithmetic")


@pytest.mark.parametrize("requires", [
    r"\is_finite(x)", "-1.0 <= x <= 1.0", "x >= -1 && x < 2", "1.0 > x && x > -(1 << 4)", "x == 0.5",
    "0.0 <= x && 1.0 >= x"])
def test_ways_to_show_a_float_finite(fc, requires):
    assert run(fc(f"/*@ requires {requires}; */ int f(double x) {{ return x > 0; }}"), 0.5) == 1


def test_fields_globals_and_pointer_outputs_are_shown_finite(fc):
    body = "struct S { double d; float e; }; float g; /*@ requires \\valid(p) && \\valid(o) && \\separated(p, o) && " \
           "\\separated(p, &g) && \\separated(o, &g); REQ assigns p->d, *o, g; */ " \
           "void f(struct S *p, double *o) { *o = p->d + g; p->d = 2.0; g = p->e; }"
    finite = r"requires \is_finite(p->d) && \is_finite(p->e) && \is_finite(g);"
    assert fwhy(body.replace("REQ", finite)) == "float-results"
    one = "struct S { double d; float e; }; float g; /*@ requires \\valid(p) && \\separated(p, &g); REQ assigns g; */ " \
          "double f(struct S *p) { g = p->e; return p->d; }"
    both = r"requires \is_finite(p->d) && \is_finite(p->e) && \is_finite(g);"
    assert run(fc(one.replace("REQ", both)), 1.5, F(2.0), F(0.5)) == (1.5, 2.0)
    for missing in ("p->d", "p->e", "g"):
        short = both.replace(rf"\is_finite({missing})", r"1 == 1")
        assert fwhy(one.replace("REQ", short)) == "float-may-be-nan"


def test_a_called_function_takes_and_gives_floats(fc):
    out = fc(r"""/*@ requires 0.0 <= x <= 10.0; ensures \result == (double)(x * 2.0); */
        static double twice(double x) { return x * 2.0; }
        /*@ requires 0.0f <= y <= 4.0f; */ double f(float y) { double r = twice(y); return r; }""")
    assert run(out, F(1.5)) == 3.0
    assert methods(out)["twice_value"]["returns"][0]["type"] == "float"
    assert any("round to nearest" in n for n in out.notes)


def test_names_in_nested_scopes_keep_their_own_size(fc):
    out = fc("double f(void) { double x = 0.1; { float x = 0.1f; x += x; } int y = 1; { double y = x; x = y + x; } "
             "return x; }")
    assert run(out) == 0.2


def test_a_contract_compares_floats(fc):
    head = r"""/*@ requires -8.0 <= x <= 8.0; requires -8.0f <= y <= 8.0f;
        ensures \result == (double)(x + x); ensures \result >= -16.0 && \result <= 16; ensures x == \old(x);
        ensures (float)(y * 0.5f) <= y || y < 0.0; ensures x <= 8 <==> \true; */
        double f(double x, float y) { return x + x; }"""
    assert run(fc(head), 1.5, F(2.0)) == 3.0
    false_ensures(fc(r"/*@ requires x == 0.5; ensures \result == x; */ double f(double x) { return x + x; }"), 0.5)


@pytest.mark.parametrize("reason, clause", [
    ("real-arithmetic", r"\result == x + x"),
    ("real-arithmetic", r"\result - x == 0"),
    ("real-arithmetic", r"-\result <= 0"),
    ("real-arithmetic", r"\result == (double)(x + x + x)"),
    ("real-arithmetic", r"\result == (float)(x + x)"),
    ("real-arithmetic", r"\result == (double)(y + y)"),
    ("real-arithmetic", r"0.5 < 1.5"),
    ("real-arithmetic", r"\result"),
    ("real-arithmetic", r"\result > 0 && x"),
    ("real-arithmetic", r"!x"),
    ("real-arithmetic", r"\is_finite((double)(x * x))"),
    ("inexact-constant", r"\result >= 0.1"),
    ("inexact-constant", r"y <= 0.1f"),
    ("inexact-constant", r"y <= 16777217"),
    ("inexact-constant", r"\result == (double)(x + 0.1)"),
    ("int-to-float", r"\result >= n"),
    ("int-to-float", r"\result == (double) n"),
    ("float-to-int", r"(int) x == 0"),
    ("float-to-int", r"(integer) x == 0"),
    ("acsl-builtin", r"!\is_NaN(x)"),
    ("acsl-builtin", r"\is_infinite(x)"),
    ("acsl-builtin", r"\round_error(x) == 0"),
    ("acsl-builtin", r"\exact(x) == 0"),
])
def test_refused_in_a_contract_with_floats(reason, clause):
    source = "/*@ requires -8.0 <= x <= 8.0 && -8.0f <= y <= 8.0f; ensures " + clause + \
             "; */ double f(double x, float y, int n) { return x; }"
    assert fwhy(source) == reason


def test_loop_annotations_compare_floats_and_give_no_ranges(fc):
    out = fc(r"""/*@ requires 0.0 <= step <= 1.0; ensures 0.0 <= \result; */
        double f(double step) { double s = 0.0;
        /*@ loop invariant 0 <= i <= 3; loop invariant 0.0 <= s; loop assigns s, i; loop variant 3 - i; */
        for (int i = 0; i < 3; i++) s += step; return s; }""")
    assert run(out, 0.5) == 1.5
    assert not any("s" == w for w in re.findall(r"-?\d+ <= (\w+)", " ".join(invariants(out))))
    loop = "/*@ requires 0.0 <= s <= 1.0; */ int f(double s) { /*@ loop invariant INV; loop variant VAR; */ " \
           "while (s > 2.0) s = 0.0; return 0; }"
    assert fwhy(loop.replace("INV", "s + s >= 0").replace("VAR", "0")) == "real-arithmetic"
    assert fwhy(loop.replace("INV", "s >= 0").replace("VAR", "s")) == "real-arithmetic"


def test_behaviors_compare_floats(fc):
    source = r"""/*@ requires -8.0 <= x <= 8.0; behavior neg: assumes x < 0.0; ensures \result == 0.0;
        behavior pos: assumes x >= 0.0; ensures \result == x; */
        double f(double x) { return x < 0.0 ? 0.0 : x; }"""
    assert run(fc(source), -2.0) == 0.0
    assert fwhy(source.replace(r"assumes x < 0.0", r"assumes x + 1.0 < 1.0")) == "real-arithmetic"


def test_a_function_without_floats_asks_nothing_of_the_build(c):
    source = "int f(int x, int y) { return x < y ? -x : y / 2; }"
    out = c(source, __FMA__="1", __FLT_EVAL_METHOD__="2")
    assert out.text == c(source).text and not any("floating" in n for n in out.notes)


def test_three_results_with_a_float_are_refused():
    source = "struct S { double a; int b; }; /*@ requires \\valid(p) && \\is_finite(p->a); assigns p->a, p->b; */ " \
             "int f(struct S *p) { p->a = 1.0; p->b = 2; return 0; }"
    assert why(source)[0] == "float-results"


def test_two_results_may_hold_floats(c):
    out = c(r"""/*@ requires \valid(o) && \is_finite(x); assigns *o; */
        int f(double x, double *o) { *o = x * 2.0; return x > 0.0; }""")
    assert run(out, 1.5) == (1, 3.0)


# ------------------------------------------------------------ memory: pointers to structs

NODE = "struct node { int val; struct node *next; unsigned char tag; _Bool on; };\n"


def mem_run(out, **given):
    """A run of a task over tables: a table is given as {ref: entry} and a ref as its number, 0 for null. The result,
    then each table the task modifies, as it is at the end."""
    task = out.task
    env = {}
    for p in task["params"]:
        v = given.get(p["name"], {})
        if p["type"] == "table":
            v = interp.Table.of(0, {interp.Ref(k): x for k, x in v.items()})
        elif p["type"] == {"table": "ref"}:
            v = interp.Table.of(interp.NULL, {interp.Ref(k): interp.Ref(x) for k, x in v.items()})
        elif p["type"] == "ref":
            v = interp.Ref(given[p["name"]])
        env[p["name"]] = v
    funs = interp.funs_of(task, task["body"])
    ret = task["returns"][0]["name"]
    env[ret] = None
    env[interp.OLD_KEY] = {n: env[n] for n in interp.heap_arrays(task)}
    try:
        for clause in task["requires"]:
            if not interp.ev(clause, env, funs, interp.St()):
                return "outside requires"
        interp.exec_body(task["body"], env, funs, interp.St())
        for clause in task["ensures"]:
            if not interp.ev(clause, env, funs, interp.St()):
                return "ensures fails"
    except interp.Undef:
        return UNDEFINED
    after = [{k.n: (v.n if isinstance(v, interp.Ref) else v) for k, v in env[m].items}
             for m in task.get("modifies", [])]
    value = env[ret].n if isinstance(env[ret], interp.Ref) else env[ret]
    return (value, *after) if after else value


LIVE = {1: 1, 2: 1, 3: 1}


def test_a_field_is_a_table_and_a_pointer_field_a_table_of_refs(c):
    out = c(NODE + r"/*@ requires \valid_read(p); */ int f(const struct node *p) { return p->next->val; }")
    assert [(q["name"], q["type"]) for q in out.task["params"]] == [
        ("p", "ref"), ("node_live", "table"), ("node_next", {"table": "ref"}), ("node_val", "table")]
    assert mem_run(out, p=1, node_next={1: 2}, node_val={2: 7}, node_live=LIVE) == 7
    assert mem_run(out, p=1, node_next={1: 0}, node_val={}, node_live=LIVE) == "outside requires" \
        or mem_run(out, p=1, node_next={1: 0}, node_live=LIVE) == UNDEFINED


def test_a_null_or_dead_object_is_not_dereferenced(c):
    out = c(NODE + "int f(struct node *p) { return p->next->val; }")
    assert mem_run(out, p=0, node_live=LIVE) == UNDEFINED
    assert mem_run(out, p=1, node_next={1: 2}, node_live={1: 1}) == UNDEFINED          # the second is dead
    assert mem_run(out, p=1, node_next={1: 2}, node_live={2: 1}) == UNDEFINED          # the first is
    assert mem_run(out, p=1, node_next={1: 2}, node_live={1: 2, 2: 2}) == 0            # read-only is readable
    assert [s["kind"] for s in out.sites if s["kind"] == "dead-object"] == ["dead-object"] * 2


def test_a_store_needs_a_writable_object(c):
    out = c(NODE + r"/*@ assigns p->next->val; */ void f(struct node *p) { p->next->val = 5; }")
    assert mem_run(out, p=1, node_next={1: 2}, node_live=LIVE) == (0, {2: 5})
    assert mem_run(out, p=1, node_next={1: 2}, node_live={1: 1, 2: 2}) == UNDEFINED


def test_valid_and_valid_read_in_a_contract(c):
    head = NODE + r"/*@ requires \valid(p) && \valid_read(p->next); assigns p->val; */ "
    out = c(head + "void f(struct node *p) { p->val = p->next->val; }")
    assert mem_run(out, p=1, node_next={1: 2}, node_val={2: 9}, node_live={1: 1, 2: 2}) == (0, {1: 9, 2: 9})
    assert mem_run(out, p=1, node_next={1: 2}, node_live={1: 2, 2: 1}) == "outside requires"
    assert mem_run(out, p=1, node_next={1: 2}, node_live={1: 1}) == "outside requires"
    assert mem_run(out, p=1, node_next={1: 0}, node_live=LIVE) == "outside requires"


def test_two_pointers_may_be_one_object(c):
    out = c(NODE + r"""/*@ requires \valid(a) && \valid(b); assigns a->val, b->val; ensures a->val == 1; */
        void f(struct node *a, struct node *b) { a->val = 1; b->val = 2; if (a == b) a = 0; }""")
    assert mem_run(out, a=1, b=2, node_live=LIVE)[1] == {1: 1, 2: 2}
    assert mem_run(out, a=1, b=1, node_live=LIVE) == "ensures fails"


def test_separated_pointers_are_two_objects(c):
    out = c(NODE + r"""/*@ requires \valid(a) && \valid(b) && \separated(a, b); assigns a->val, b->val;
        ensures a->val == 1 && a != b; */
        void f(struct node *a, struct node *b) { a->val = 1; b->val = 2; if (a == b) a = 0; }""")
    assert mem_run(out, a=1, b=1, node_live=LIVE) == "outside requires"


def test_assigns_is_what_may_change(c):
    head = NODE + r"/*@ requires \valid(p) && \valid(q); assigns p->val; */ "
    out = c(head + "void f(struct node *p, struct node *q) { if (p != NULL) q->val = 1; }"
            .replace("NULL", "0"))
    assert out.task["modifies"] == ["node_val"]
    assert mem_run(out, p=1, q=2, node_live=LIVE) == "ensures fails"
    assert mem_run(out, p=1, q=1, node_live=LIVE) == (0, {1: 1})
    # the address is the one at entry, so a store after the pointer moved is outside it
    out = c(NODE + r"""/*@ requires \valid(p) && \valid(p->next); assigns p->next->val, p->next; */
        void f(struct node *p) { struct node *n = p->next; p->next = 0; n->val = 3; }""")
    assert mem_run(out, p=1, node_next={1: 2}, node_live=LIVE) == (0, {}, {2: 3})


@pytest.mark.parametrize("reason, clauses", [
    ("assigns-missing", ""),
    ("assigns", r"assigns \nothing;"),
    ("assigns", "assigns p->next;"),
    ("assigns", "assigns p->val; behavior b: assumes p == q; assigns q->next;"),
])
def test_a_table_written_is_covered_by_every_assigns(reason, clauses):
    source = NODE + r"/*@ requires \valid(p); " + clauses + " */ " \
        "void f(struct node *p, struct node *q) { if (p == q) p->val = 1; }"
    assert why(source)[0] == reason


def test_a_behavior_assumes_the_state_at_entry(c):
    out = c(NODE + r"""/*@ requires \valid(p); assigns p->val;
        behavior zero: assumes p->val == 0; ensures p->val == 2; */
        void f(struct node *p) { if (p == p) p->val = p->val + 1; }""")
    assert mem_run(out, p=1, node_live=LIVE) == "ensures fails"            # entry 0, exit 1
    assert mem_run(out, p=1, node_val={1: 5}, node_live=LIVE) == (0, {1: 6})


def test_an_entry_is_read_and_stored_as_a_value_of_its_type(c):
    out = c(NODE + r"""/*@ requires \valid(p); assigns p->tag, p->on, p->val; ensures 0 <= p->tag <= 255; */
        void f(struct node *p, int v) { p->tag = v; p->on = v; p->val = p->next == p; }""")
    assert mem_run(out, p=1, v=257, node_live=LIVE)[1:] == ({1: 1}, {1: 1}, {})
    out = c(NODE + r"/*@ requires \valid(p); */ int f(struct node *p) { struct node *q = p; return q->tag + q->on; }")
    assert mem_run(out, p=1, node_tag={1: 300}, node_on={1: 8}, node_live=LIVE) == 45     # as C would hold them


def test_pointers_are_compared_held_and_returned(c):
    out = c(NODE + r"""/*@ ensures p == \null ==> \result == \null; ensures p != \null ==> \result == p->next; */
        struct node *f(struct node *p) { if (!p) return NULL_; struct node *n = (*p).next; return n ? n : NULL_; }"""
            .replace("NULL_", "((void *)0)"))
    assert out.task["returns"][0]["type"] == "ref"
    assert mem_run(out, p=0, node_live=LIVE) == 0
    assert mem_run(out, p=1, node_next={1: 2}, node_live=LIVE) == 2
    assert mem_run(out, p=1, node_next={1: 0}, node_live=LIVE) == 0


def test_a_loop_follows_a_list_and_keeps_the_frame(c):
    out = c(NODE + r"""/*@ requires 0 <= n <= 3; assigns p->val; */
        void f(struct node *p, int n) { struct node *q = p;
        /*@ loop invariant 0 <= i <= n; loop assigns i, q, p->val; loop variant n - i; */
        for (int i = 0; i < n && q; i++) { p->val = i; q = q->next; } }""")
    assert mem_run(out, p=1, n=3, node_next={1: 2, 2: 1}, node_live=LIVE) == (0, {1: 2})
    loop = next(s["while"] for s in out.task["body"] if "while" in s)
    assert {"unchanged": {"table": "node_val", "except": [{"var": "p"}]}} in loop["invariants"]


def test_a_compound_store_reads_then_writes(c):
    out = c(NODE + r"/*@ assigns p->next->val; */ void f(struct node *p) { p->next->val += p->val; p->next->val++; }")
    assert mem_run(out, p=1, node_next={1: 1}, node_val={1: 3}, node_live=LIVE) == (0, {1: 7})
    assert mem_run(out, p=1, node_next={1: 2}, node_val={1: 3, 2: 2147483647}, node_live=LIVE) == UNDEFINED


def test_a_callee_that_reads_takes_the_tables(c):
    out = c(NODE + r"""/*@ requires \valid_read(n); ensures \result == n->val; */
        static int value(const struct node *n) { return n->val; }
        /*@ requires \valid_read(p) && \valid_read(p->next); ensures \result == p->next->val; */
        int f(const struct node *p) { return value(p->next); }""")
    assert mem_run(out, p=1, node_next={1: 2}, node_val={2: 4}, node_live=LIVE) == 4
    method = methods(out)["value_value"]
    assert [q["name"] for q in method["params"]] == ["n", "node_live", "node_val"]
    assert mem_run(out, p=1, node_next={1: 2}, node_live={1: 1}) == "outside requires"


def test_a_pointer_used_as_today_keeps_todays_translation(c):
    source = "struct S { int a; int *q; };\n/*@ requires \\valid(p); assigns p->a; */ " \
             "void f(struct S *p) { if (p->q == 0) p->a = 1; }"
    out = c(source)
    assert [q["name"] for q in out.task["params"]] == ["p_a", "p_q"] and "modifies" not in out.task
    # nothing is followed: the refusal stays today's
    assert why(source.replace("p->a = 1", "p[1].a = 1"))[0] == "pointer"
    assert why(NODE + "int f(struct node *a, struct node *b) { return a->val + b->val; }")[0] == "pointer"


@pytest.mark.parametrize("reason, source", [
    ("embedded-object", "struct in { int x; struct in *n; }; struct out { struct in m; struct out *o; };\n"
                        "int f(struct out *p, struct in *q) { return p->o->m.x + q->n->x; }"),
    ("embedded-object", "struct in { int x; struct in *n; }; struct out { struct in m[2]; struct out *o; int k; };\n"
                        "int f(struct out *p, struct in *q) { return p->o->k + q->n->x; }"),
    ("embedded-unknown", "struct in { int x; struct in *n; }; typedef struct in two[2];\n"
                         "struct out { two m; struct out *o; int k; };\n"
                         "int f(struct out *p, struct in *q) { return p->o->k + q->n->x; }"),
    ("union", "struct in { int x; struct in *n; }; struct out { int k; struct out *o; };\n"
              "union both { struct in i; struct out o; };\n"
              "int f(struct out *p, struct in *q) { return p->o->k + q->n->x; }"),
    ("union", "struct s { union { int i; long l; } u; struct s *n; }; int f(struct s *p) { return p->n->u.i; }"),
    ("scalar-pointer", NODE + "int f(struct node *p, int *o) { return p->next->val; }"),
    ("global-with-memory", NODE + "struct node g; int f(struct node *p) { return p->next->val + g.val; }"),
    ("global-with-memory", NODE + "int k; int f(struct node *p) { return p->next->val + k; }"),
    ("global-with-memory", NODE + "struct node *head; int f(struct node *p) { return p->next == head; }"),
    ("pointer-cast", NODE + "struct w { struct node *n; }; int f(struct node *p) "
                     "{ return p->next == (struct node *) (struct w *) p; }"),
    ("pointer-type", NODE + "struct w { struct w *n; }; int f(struct node *p, struct w *q) "
                     "{ return p->next == q->n; }"),
    ("array-field", NODE + "int f(struct node *p) { return p->next[1].val; }"),           # today's refusal stands
    ("pointer-arithmetic", NODE + "int f(struct node *p) { struct node *q = p->next; q++; return 0; }"),
    ("pointer-comparison", NODE + "int f(struct node *p) { return p->next < p; }"),
    ("pointer-to-pointer", NODE + "int f(struct node *p, struct node **o) { return p->next == p; }"),
    ("by-value-struct", NODE + "int f(struct node *p, struct node s) { return p->next == p; }"),
    ("pointer-field-deref", NODE + "int f(struct node *p) { *p->next = *p; return 0; }"),
    ("whole-struct", NODE + "int f(struct node *p) { struct node *q = p->next; *q = *p; return 0; }"),
    ("table-field", "struct s { double d; struct s *n; }; int f(struct s *p) { return p->n->d > 0; }"),
    ("table-field", "struct s { int a[2]; struct s *n; }; int f(struct s *p) { return p->n->a != 0; }"),
    ("table-field", "struct s { int b : 3; struct s *n; }; int f(struct s *p) { return p->n->b; }"),
    ("table-field", "struct s { void (*g)(void); struct s *n; }; int f(struct s *p) { return p->n->g != 0; }"),
    ("const-write", NODE + "void f(const struct node *p) { p->next->val = 1; p->val = 1; }"),
    ("callee-writes", NODE + r"""/*@ assigns n->val; */ static void set(struct node *n) { n->val = 1; }
                     /*@ assigns p->next->val; */ void f(struct node *p) { set(p->next); }"""),
    ("call", "void free(void *); " + NODE + "void f(struct node *p) { struct node *n = p->next; free(n); }"),
])
def test_refused_in_memory(reason, source):
    got = why(source)
    assert got[0] == reason or got[0] == "callee" and reason in got[1], got


# ------------------------------------------------ the memory form: restrict, overlap, labels, separation

PAIR_AB = "struct A { int x; struct A *n; }; struct B { int y; struct B *n; };\n"
READS_PQ = r"/*@ requires \valid_read(p) && \valid_read(q); ensures \result == 0; */ "
READS_P = r"/*@ requires \valid_read(p); ensures \result == 0; */ "


@pytest.mark.parametrize("source", [
    NODE + r"/*@ requires \valid_read(p); ensures \result == 0; */ int f(struct node *restrict p) { return p->next == p; }",
    NODE + r"/*@ requires \valid_read(p); ensures \result == 0; */ int f(struct node *__restrict p) { return p->next == p; }",
    NODE + r"/*@ requires \valid_read(p); ensures \result == 0; */ int f(struct node *__restrict__ p) { return p->next == p; }",
    NODE + r"/*@ requires \valid_read(p); ensures \result == 0; */ int f(struct node *const restrict p) { return p->next == p; }",
    NODE + r"/*@ requires \valid_read(p); ensures \result == 0; */ int f(struct node *p) { struct node *restrict q = p; return q->val - q->val; }",
    "struct s { int v; struct s *restrict n; };\n" + r"/*@ requires \valid_read(p); ensures \result == 0; */ int f(struct s *p) { return p->n->v - p->n->v; }",
    "typedef struct node *restrict rnode;\n" + NODE + r"/*@ requires \valid_read(p); ensures \result == 0; */ int f(rnode p) { return p->next == p; }",
])
def test_a_restrict_pointer_is_refused_in_the_memory_form(source):
    assert why(source)[0] == "restrict"


def test_a_restrict_pointer_of_a_callee_is_refused(c):
    source = NODE + r"""/*@ requires \valid_read(n); ensures \result == n->val; */
        static int value(struct node *restrict n) { return n->val; }
        /*@ requires \valid_read(p); ensures \result == p->val; */
        int f(struct node *p) { return value(p) + (p->next == p); }"""
    got = why(source)
    assert got[0] == "restrict" or got[0] == "callee" and "restrict" in got[1], got


def test_a_cast_to_a_restrict_pointer_and_a_restrict_return_type_have_no_effect(c):
    assert c(NODE + r"/*@ requires \valid_read(p); ensures \result == p->val; */ "
                    r"int f(struct node *p) { struct node *q = (struct node *restrict) p; return q->val; }").task
    assert c(NODE + r"/*@ requires \valid_read(p); ensures \result == p->next; */ "
                    r"struct node *restrict f(struct node *p) { return p->next; }").task


@pytest.mark.parametrize("reason, source", [
    # (a) a member declaration that names nothing is an unknown member of its record
    ("embedded-unknown", "struct W { int (v); struct W *n; int k; };\n" + PAIR_AB + READS_PQ +
     "int f(struct A *p, struct B *q, struct W *w) { struct A *z = p; return z->x + q->y + w->n->k; }"),
    # (b) a by-value struct that is only declared is an unknown member
    ("embedded-unknown", "struct H; struct Z { struct H h; struct Z *n; int k; };\n" + PAIR_AB + READS_PQ +
     "int f(struct A *p, struct B *q, struct Z *z) { struct A *y = p; return y->x + q->y + z->n->k; }"),
    # (c) an unknown member of a union is refused with two types that have tables, and no known member holds one
    ("union", "struct H; union U { struct H h; int i; };\n" + PAIR_AB + READS_PQ +
     "int f(struct A *p, struct B *q) { struct A *z = p; return z->x + q->y; }"),
    # (c) one type with tables held by a known member, with an unknown member
    ("union", "struct H; union U { struct A a; struct H h; };\n" + PAIR_AB + READS_P +
     "int f(struct A *p) { struct A *z = p; return z->x; }"),
    # (d) one type with tables held by two members, at different places
    ("union", PAIR_AB + "union U { struct A a; struct { int pad; struct A b; } c; };\n" + READS_P +
     "int f(struct A *p) { struct A *z = p; return z->x; }"),
    ("union", PAIR_AB + "union U { struct A a; struct A b[2]; };\n" + READS_P +
     "int f(struct A *p) { struct A *z = p; return z->x; }"),
    # (e) and one type may meet itself in a union body that is not read
    ("union", PAIR_AB + "union [[deprecated]] U { struct A a; struct { int pad; struct A b; } c; };\n" + READS_P +
     "int f(struct A *p) { struct A *z = p; return z->x; }"),
    # (d) one type with tables held twice inside one member
    ("union", "struct W { struct A x; struct A y; }; union U { struct W w; int i; };\n" + PAIR_AB + READS_P +
     "int f(struct A *p) { struct A *z = p; return z->x; }"),
    # (e) a union body that is not a read record
    ("union", "union [[deprecated]] U { struct A a; struct B b; };\n" + PAIR_AB + READS_PQ +
     "int f(struct A *p, struct B *q) { struct A *z = p; return z->x + q->y; }"),
    ("union", PAIR_AB + "int g(void) { union U { struct A a; struct B b; } u; return sizeof u; }\n" + READS_PQ +
     "int f(struct A *p, struct B *q) { struct A *z = p; return z->x + q->y; }"),
    ("union", "void h(union V { struct A a; } *v);\n" + PAIR_AB + READS_PQ +
     "int f(struct A *p, struct B *q) { struct A *z = p; return z->x + q->y; }"),
])
def test_an_overlap_that_is_not_read_is_refused(reason, source):
    assert why(source)[0] == reason


def test_a_union_read_in_full_with_one_table_type_or_no_table_type_is_accepted(c):
    assert c("union V { struct A a; int i; long l; };\n" + PAIR_AB + READS_P +
             "int f(struct A *p) { return p->x; }").task
    assert c("union sig { int i; long l; void *p; };\n" + PAIR_AB + READS_PQ +
             "int f(struct A *p, struct B *q) { return p->x + q->y; }").task


def test_two_members_of_a_union_at_its_first_byte_are_one_place(c):
    assert c(PAIR_AB + "union U { struct A a; struct A b; };\n" + READS_P +
             "int f(struct A *p) { struct A *z = p; return z->x - z->x; }").task


def test_a_restrict_local_named_cast_is_refused():
    assert why(NODE + r"/*@ requires \valid_read(p); ensures \result == 0; */ "
                      "int f(struct node *p) { struct node *restrict cast = p; return cast->val - cast->val; }")[0] \
        == "restrict"


def test_a_scalar_union_in_another_function_holds_no_struct_and_is_accepted(c):
    source = PAIR_AB + "int g(long v) { union { unsigned long u; long i; } conv; conv.i = v; return conv.u != 0; }\n" \
        + READS_PQ + "int f(struct A *p, struct B *q) { struct A *z = p; return z->x + q->y; }"
    assert c(source).task


@pytest.mark.parametrize("clause", [
    r"ensures \at(\at(p->next, Here)->val, Pre) == 0;",
    r"ensures \at(\at(p->next, Here)->val, Pre) == \old(p->val);",
])
def test_an_address_read_now_under_a_label_at_entry_is_refused(clause):
    source = NODE + r"/*@ requires \valid(p) && \valid(q) && p->next == p; assigns p->next; " + clause + \
        " */ void f(struct node *p, struct node *q) { p->next = q; }"
    assert why(source)[0] == "label"


def test_a_loop_invariant_under_a_label_at_entry_is_refused():
    source = NODE + r"""/*@ requires \valid(p); assigns p->val; */
        void f(struct node *p, int n) { struct node *z = p; /*@ loop invariant \at(\at(p->next, Here)->val, Pre) == 0;
        loop assigns p->val; loop variant n - i; */ for (int i = 0; i < n; i++) { p->val = 1; } }"""
    assert why(source)[0] == "label"


def test_an_old_term_through_a_pointer_is_accepted(c):
    out = c(NODE + r"""/*@ requires \valid(p) && \valid_read(p->next); assigns p->val;
        ensures p->val == \old(p->next->val); */ void f(struct node *p) { p->val = p->next->val; }""")
    assert out.task


@pytest.mark.parametrize("source", [
    NODE + r"/*@ ensures \separated(p, (struct node *)0); */ int f(struct node *p) { return p == p; }",
    PAIR_AB + r"/*@ requires \valid(p) && \valid(q) && \separated(p, q); assigns p->x; ensures \separated(p, q); */ "
              r"void f(struct A *p, struct B *q) { struct A *z = p; z->x = 1; }",
    PAIR_AB + r"/*@ requires \valid(p) && \valid(q) && \separated(p, q); assigns p->x; ensures !\separated(p, q); */ "
              r"void f(struct A *p, struct B *q) { struct A *z = p; z->x = 1; }",
    PAIR_AB + r"/*@ requires \valid(p) && \valid(q) && \separated(p, q); assigns p->x; "
              r"ensures \separated(p, q) || p == p; */ void f(struct A *p, struct B *q) { struct A *z = p; z->x = 1; }",
    PAIR_AB + r"/*@ requires \valid(p) && \valid(q) && \separated(p, q); assigns p->x; "
              r"behavior b: assumes \separated(p, q); ensures p->x == 1; */ "
              r"void f(struct A *p, struct B *q) { struct A *z = p; z->x = 1; }",
])
def test_a_separation_of_different_types_or_null_outside_requires_is_refused(source):
    assert why(source)[0] == "separated"


def test_a_separation_as_a_requires_conjunct_is_an_assumption(c):
    assert c(PAIR_AB + r"/*@ requires \valid(p) && \valid(q) && \separated(p, q); assigns p->x; "
                       r"ensures p->x == 1; */ void f(struct A *p, struct B *q) { struct A *z = p; z->x = 1; }").task
    assert c(NODE + r"/*@ requires \valid(p) && \valid(q) && \separated(p, q); assigns p->val; "
                    r"ensures \separated(p, q); */ void f(struct node *p, struct node *q) "
                    r"{ if (p->next == q) p->val = 1; }").task


# ------------------------------------------------------------ the reason shown for a pointer function

CLIENT = "struct client { int id; }; struct S { struct client *client; int n; };\n"


def test_the_memory_form_refusal_is_shown_when_the_function_follows_a_pointer(c):
    # today's form stops at the valid-shape of p->client; the memory form takes it and stops at the loop
    source = CLIENT + r"""/*@ requires \valid_read(p) && \valid_read(p->client); */
    int f(struct S *p) { int s = 0; while (s < p->n) s++; return p->client->id; }"""
    assert refusal(*pair(source)) == "loop-variant-missing"


# ------------------------------------------------------------ sizeof of a pointer

SIZED = "struct n { int v; unsigned long u; struct n *x; };\n"


def test_sizeof_a_pointer_type_is_eight(c):
    out = c(SIZED + "unsigned long f(struct n *p, int x) { return sizeof(struct n *) + (p == p) + x; }")
    assert mem_run(out, p=1, x=3) == 12


def test_sizeof_a_pointer_local_and_parameter_is_eight(c):
    out = c(SIZED + "unsigned long f(struct n *p, int x) { struct n *q = p; "
            "return sizeof q + sizeof p + (p == q) + x; }")
    assert mem_run(out, p=1, x=3) == 20


# ------------------------------------------------------------ a pointer as a truth value in a contract

TRUTH = "struct n { int v; }; struct S { struct n *c; int k; };\n"


def truth_run(out, c, k):
    """A run over the tables of TRUTH: the pointer is ref 1, its field c is `c` (0 for null), its field k is `k`."""
    return mem_run(out, p=1, S_live=LIVE, S_c={1: c}, S_k={1: k})


def test_a_pointer_as_the_test_of_a_conditional_in_ensures_is_not_null(c):
    out = c(TRUTH + R + r"""/*@ ensures \result == (p->c ? 1 : 0); */ int f(struct S *p) { return p->c != 0; }""")
    assert truth_run(out, 0, 5) == 0 and truth_run(out, 2, 5) == 1


def test_a_pointer_on_the_left_of_an_implication_in_requires_is_not_null(c):
    out = c(TRUTH + R + r"""/*@ requires p->c ==> p->k > 0; */ int f(struct S *p) { return p->k; }""")
    assert truth_run(out, 0, 0) == 0 and truth_run(out, 2, 1) == 1
    assert truth_run(out, 2, 0) == "outside requires"


def test_a_pointer_with_and_in_ensures_is_not_null(c):
    out = c(TRUTH + R + r"""/*@ ensures \result == (p->c && p->k > 0); */
    int f(struct S *p) { return p->c != 0 && p->k > 0; }""")
    assert truth_run(out, 0, 5) == 0 and truth_run(out, 2, 5) == 1 and truth_run(out, 2, 0) == 0


def test_a_pointer_with_or_in_ensures_is_not_null(c):
    out = c(TRUTH + R + r"""/*@ ensures \result == (p->c || p->k > 0); */
    int f(struct S *p) { return p->c != 0 || p->k > 0; }""")
    assert truth_run(out, 0, 0) == 0 and truth_run(out, 0, 2) == 1 and truth_run(out, 2, 0) == 1


def test_a_pointer_with_iff_in_ensures_is_not_null(c):
    out = c(TRUTH + R + r"""/*@ ensures \result == (p->c <==> p->k > 0); */
    int f(struct S *p) { return (p->c != 0) == (p->k > 0); }""")
    assert truth_run(out, 0, 0) == 1 and truth_run(out, 0, 1) == 0


def test_a_pointer_as_a_whole_requires_clause_is_not_null(c):
    out = c(TRUTH + R + r"""/*@ requires p->c; */ int f(struct S *p) { return p->k; }""")
    assert truth_run(out, 0, 1) == "outside requires" and truth_run(out, 2, 1) == 1


def test_a_pointer_as_a_whole_ensures_clause_is_not_null(c):
    out = c(TRUTH + R + r"""/*@ ensures p->c; */ int f(struct S *p) { return p->k; }""")
    assert truth_run(out, 0, 1) == "ensures fails" and truth_run(out, 2, 1) == 1

