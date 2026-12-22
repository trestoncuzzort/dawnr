"""t/c_machine.py: one test per translation rule and per refusal. Expected values are worked out from the C
standard for x86-64 Linux (LP64), and checked by running the translated task in t/interp.py. No compiler and no
prover is needed."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import c_machine  # noqa: E402
import interp  # noqa: E402

INT_MAX, INT_MIN = 2147483647, -2147483648
UINT_MAX = 4294967295
LONG_MAX, LONG_MIN = 9223372036854775807, -9223372036854775808
ULONG_MAX = 18446744073709551615
UNDEFINED = "undefined"


@pytest.fixture
def c(tmp_path):
    """translate(source) of the function `f` in a fresh file."""
    def go(source, function="f"):
        path = tmp_path / "f.c"
        path.write_text(source)
        return c_machine.translate(path, function)
    return go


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
    assert run(c("#include <stdint.h>\nunsigned long f(void) { return SIZE_MAX; }")) == ULONG_MAX


def test_the_targets_predefined_macros_pick_the_branch(c):
    out = c("""#if defined(__LP64__)
    #define A 1
    #else
    #define A 2
    #endif
    #ifdef __x86_64__
    #define B 10
    #else
    #define B 20
    #endif
    #ifdef __linux__
    int f(void) { return A + B; }
    #else
    int f(void) { return 0; }
    #endif
    """)
    assert run(out) == 11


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
    assert run(c("#include <stdbool.h>\nint f(bool b) { b++; return b; }"), 1) == 1
    assert run(c("int f(_Bool b) { b--; return b; }"), 0) == 1
    assert run(c("int f(_Bool b) { return b; }"), 2) == "outside requires"
    assert run(c("typedef int bool;\nint f(int x) { bool y = x; return y; }"), 5) == 5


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
    out = c("int f(int i32_add) { return i32_add + 1; }")
    assert run(out, 2) == 3


def test_a_later_prototype_does_not_hide_the_definition(c):
    with pytest.raises(c_machine.Refused) as got:
        c("int f(int x) { volatile int y = x; return y; }\nint f(int);")
    assert got.value.reason == "volatile"


def test_block_scopes_shadow(c):
    assert run(c("int f(int x) { int y = x; { int x = 7; y = y + x; } return y + x; }"), 1) == 9


def test_assigned_parameter_keeps_its_entry_value_in_the_contract(c):
    out = c(r"""/*@ requires 0 <= x <= 100; ensures \result == x + 2; */
    int f(int x) { x += 2; return x; }""")
    assert run(out, 5) == 7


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
      /*@ loop invariant 0 <= i <= 4; loop variant 4 - i; */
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
    assert any("separated" in n for n in one.notes)
    two = c("void f(int x, int *p, long *q) { *p = x; *q = *p; }")
    assert run(two, 4) == (4, 4)
    both = c("int f(int x, int *p) { *p = x; return 9; }")
    assert run(both, 4) == (9, 4)


def test_constant_globals_and_sizeof(c):
    out = c("""static const unsigned long t[] = {1, 2, 3, 4, 5};
    static const int K = -2147483647 - 1;
    int f(void) { return sizeof(t) / sizeof(*t) + sizeof(int) + sizeof t[0] + (K < 0) + sizeof(short); }""")
    assert run(out) == 5 + 4 + 8 + 1 + 2
    assert run(c("int f(void) { return sizeof(int) - 5 > 0; }")) == 1         # size_t is unsigned long


# ------------------------------------------------------------ contracts

def test_contract_is_read_over_mathematical_integers(c):
    out = c(r"""/*@ requires x + 1 > x;
      behavior neg: assumes x < 0; ensures \result == x / 2 && x % 2 <= 0;
      behavior pos: assumes x >= 0; ensures \old(x) / 2 == \result; */
    int f(int x) { return x / 2; }""")
    assert run(out, -7) == -3 and run(out, 7) == 3 and run(out, INT_MAX) == INT_MAX // 2


def test_contract_over_out_pointers_arrays_and_logic(c):
    out = c(r"""/*@ predicate small(integer v) = 0 <= v <= 10; */
    /*@ requires \valid_read(a + (0..n-1)) && \valid(p) && n == 2;
        requires \forall integer i; 0 <= i < n ==> small(a[i]);
        requires \exists integer i; 0 <= i < n && a[i] == 3;
        ensures *p == a[0] + a[1]; ensures \result == (int) 4294967296 + 1; */
    int f(const int *a, int n, int *p) { *p = a[0] + a[1]; return 1; }""")
    assert run(out, (3, 4), 2) == (1, 7)
    assert run(out, (4, 4), 2) == "outside requires"
    assert run(out, (3, 11), 2) == "outside requires"


def test_without_a_contract_only_definedness_is_stated(c):
    out = c("short f(short x) { return x; }")
    assert "ensures -32768 <= r and r <= 32767" in out.text
    assert any("definedness only" in n for n in out.notes)


def test_command_line(tmp_path, capsys):
    path = tmp_path / "f.c"
    path.write_text("int f(int x) { return x << 1; }")
    assert c_machine.main([str(path), "--function", "f"]) == 1
    assert capsys.readouterr().out == "refused: shift: x << 1 f.c:1\n"
    path.write_text("int f(int x) { return x + 1; }")
    assert c_machine.main([str(path), "--function", "f", "--sites"]) == 0
    assert '"method": "i32_add"' in capsys.readouterr().out


# ------------------------------------------------------------ refusals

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
    ("struct", "struct s { int a; }; int f(int x) { struct s y; return x; }"),
    ("union", "int f(int x) { union u { int a; } y; return x; }"),
    ("volatile", "int f(int x) { volatile int y = x; return y; }"),
    ("pointer-cast", "long f(int x) { return (long) (int *) x; }"),
    ("pointer", r"/*@ requires \valid(p); */ long f(int *p) { *p = 0; return (long) p; }"),
    ("pointer", "int f(const int *p) { return *p; }"),
    ("pointer", "int f(int x) { int *p; return x; }"),
    ("address-of", "int f(int x) { return &x != 0; }"),
    ("comma-expression", "int f(int x) { return (x, 1); }"),
    ("comma-expression", "int f(int x) { x = 1, x = 2; return x; }"),
    ("assignment-in-expression", "int f(int x) { int y = x++; return y; }"),
    ("assignment-in-expression", "int f(int x) { x = x++; return x; }"),
    ("assignment-in-expression", "int f(int x) { if (x = 1) return 1; return 0; }"),
    ("inline-assembly", 'int f(int x) { __asm__("nop"); return x; }'),
    ("local-array", "int f(int n) { int a[n]; return n; }"),
    ("break", "int f(int x) { /*@ loop variant x; */ while (x > 0) break; return x; }"),
    ("continue", "int f(int x) { /*@ loop variant x; */ while (x > 0) { x--; continue; } return x; }"),
    ("loop-variant-missing", "int f(int x) { while (x > 0) x--; return x; }"),
    ("uninitialized-read", "int f(int x) { int y; if (x) y = 1; return y; }"),
    ("uninitialized-read", "int f(int x) { int y = y + 1; return y; }"),
    ("uninitialized-read", "int f(int x) { int y; /*@ loop variant x; */ while (x > 0) { y = 1; x--; } return y; }"),
    ("out-pointer-not-written", "void f(int x, int *p) { if (x) *p = 1; }"),
    ("uninitialized-read", "void f(int x, int *p) { *p += x; }"),
    ("array-write", "void f(int *p) { p[1] = 0; }"),
    ("global", "int g; int f(int x) { return g + x; }"),
    ("global", "static int g = 1; int f(int x) { g = x; return x; }"),
    ("global", "const int g = 1; int f(int x) { return g + x; }"),
    ("static-local", "int f(int x) { static int y = 0; return y; }"),
    ("extern", "int f(int x) { extern int y; return x; }"),
    ("attribute", "int f(int x) { int y __attribute__((unused)) = x; return y; }"),
    ("result-count", "void f(int x) { }"),
    ("result-count", "int f(int *p, int *q) { *p = 0; *q = 0; return 0; }"),
    ("missing-return", "int f(int x) { if (x) return 1; }"),
    ("expression-statement", "int f(int x) { x + 1; return x; }"),
    ("string-literal", 'int f(int x) { return "a"[0]; }'),
    ("macro-function", "#define G(a) a\nint f(int x) { return G(x); }"),
    ("unknown-name", "int f(int x) { return y; }"),
    ("assert-annotation", "int f(int x) { //@ assert x > 0;\n return x; }"),
    ("contract-clause", "/*@ terminates \\true; */ int f(int x) { return x; }"),
    ("contract-old-out", r"/*@ ensures *p == \old(*p); */ void f(int *p) { *p = 0; }"),
    ("no-function", "int g(int x) { return x; }"),
    ("no-body", "int f(int x);"),
]


@pytest.mark.parametrize("reason,source", REFUSED, ids=[f"{r}-{i}" for i, (r, _) in enumerate(REFUSED)])
def test_refused_by_name(c, reason, source):
    with pytest.raises(c_machine.Refused) as got:
        c(source)
    assert got.value.reason == reason, str(got.value)
