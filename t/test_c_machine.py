"""t/c_machine.py: the translation rules and the refusals. Expected values are worked out from the C standard for
x86-64 Linux (LP64) and checked by running the translated task in t/interp.py. No compiler and no prover is needed:
a source without directives stands for both preprocessor outputs, and the cases that need the preprocessor use
pairs recorded from GCC 13.3. With a compiler (T_CC, gcc, cc, clang) the recorded pairs are also checked against
it."""
import sys
import tempfile
from pathlib import Path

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
    macros = {**c_machine.TARGET, **changed}
    return '# 0 "<built-in>"\n' + "".join(f"#define {k} {v}\n" for k, v in macros.items())


def pair(source, **macros):
    """(plain, commented, sources) for a source that has no directive for the preprocessor to act on."""
    return source, target(**macros) + '# 1 "f.c"\n' + source, {"f.c": source}


def translate(plain, commented, sources):
    return c_machine.translate_preprocessed(plain, commented, "f", sources)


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
    assert out.text.count("invariant") == 1 and "decreases 4 - i" in out.text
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


def test_command_line(monkeypatch, tmp_path, capsys):
    source = {}
    monkeypatch.setattr(c_machine, "preprocess", lambda *a: (*pair(source["f.c"]), "preprocessed by a test"))
    source["f.c"] = "int f(int x) { return x << 1; }"
    assert c_machine.main([str(tmp_path / "f.c"), "--function", "f"]) == 1
    assert capsys.readouterr().out == "refused: shift: x << 1 f.c:1\n"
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
    ("switch", "int f(int x) { switch (x) { default: return x; } }"),
    ("shift", "int f(int x) { return x >> 1; }"),
    ("shift", "int f(int x) { x <<= 1; return x; }"),
    ("bit-operation", "int f(int x) { return x & 1; }"),
    ("bit-operation", "int f(int x) { return ~x; }"),
    ("bit-operation", "int f(int x) { x |= 1; return x; }"),
    ("float", "double f(double x) { return x; }"),
    ("float", "int f(int x) { float y = x; return x; }"),
    ("literal", "int f(int x) { return x + 1.5; }"),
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
    ("enum-constant", "enum { A = 1, B }; int f(void) { return B; }"),
    ("enum", "enum e { A }; int f(enum e x) { return 0; }"),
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
    ("break", "int f(int x) { /*@ loop variant x; */ while (x > 0) break; return x; }"),
    ("continue", "int f(int x) { /*@ loop variant x; */ while (x > 0) { x--; continue; } return x; }"),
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
    ("global", "int g; int f(int x) { return g + x; }"),
    ("global", "static int g = 1; int f(int x) { g = x; return x; }"),
    ("global", "const int g = 1; int f(int x) { return g + x; }"),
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
