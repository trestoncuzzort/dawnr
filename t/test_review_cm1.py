"""Second review of t/c_machine.py, numbers and memory: C functions whose translation proved something C does not
give. Each test says what must hold; it failed before the change that repaired it. The contracts here are ones the
compiled function breaks, so the translation must refuse the function, or stop the contract from holding."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import c_machine  # noqa: E402
from test_c_machine import LIVE, mem_run, pair, run, translate  # noqa: E402


def refused_or(source, holds):
    """Whether the function is refused, or else `holds(translation)`."""
    try:
        out = translate(*pair(source))
    except c_machine.Refused:
        return True
    return holds(out)


TWO = "struct S { int a; };\n"
STORES = r"""/*@ requires \valid(p) && \valid(q); assigns p->a, q->b; ensures \result == 1; */
int f(struct S *p, TA *q) { struct S *r = p; r->a = 1; q->b = 2; return p->a; }"""


@pytest.mark.parametrize("declared", [
    "struct T { int b; }; typedef struct T __attribute__((may_alias)) TA;\n",
    "struct T { int b; }; typedef struct T TA __attribute__((__may_alias__));\n",
    "struct __attribute__((may_alias)) T { int b; }; typedef struct T TA;\n",
    "typedef struct { int b; } __attribute__((may_alias)) TA;\n",
    "struct T { int b; }; __attribute__((may_alias)) typedef struct T TA;\n",
    "struct T { int b; }; typedef struct T *TP, TA __attribute__((may_alias));\n",
])
def test_a_struct_that_may_alias_is_not_a_memory_of_its_own(declared):
    # gcc-13 and clang-18, -O0 and -O2: f(&s, (TA *)&s) is 2
    def two_memories(out):
        live = {x["name"]: LIVE for x in out.task["params"] if x["name"].endswith("_live")}
        return mem_run(out, p=1, q=1, **live) == (1, {1: 1}, {1: 2})
    assert refused_or(TWO + declared + STORES, lambda out: not two_memories(out))


NODE = "struct S { int a; struct S *n; }; typedef struct S *SP;\n"


@pytest.mark.parametrize("source", [
    # C11 6.7.3.1p4: undefined when p == q; gcc-13 and clang-18 return 1 at -O2
    r"/*@ requires \valid(p) && \valid(q) && p == q; assigns p->a, q->a; ensures \result == 2; */ "
    "int f(SP restrict p, SP restrict q) { p->a = 1; q->a = 2; return p->a; }",
    r"/*@ requires \valid(p) && \valid(q) && p == q; assigns p->a, q->a; ensures \result == 2; */ "
    "int f(restrict SP p, restrict SP q) { p->a = 1; q->a = 2; return p->a; }",
    r"/*@ requires \valid(p); assigns p->a; ensures \result == 2; */ "
    "int f(SP p) { SP restrict q = p; q->a = 1; p->a = 2; return q->a; }",
    "struct H { SP restrict x; SP restrict y; };\n"
    r"/*@ requires \valid_read(h) && \valid(h->x) && \valid(h->y) && h->x == h->y; assigns h->x->a, h->y->a; "
    r"ensures \result == 2; */ int f(struct H *h) { h->x->a = 1; h->y->a = 2; return h->x->a; }",
])
def test_restrict_on_a_typedef_name_of_a_pointer_is_refused(source):
    with pytest.raises(c_machine.Refused):
        translate(*pair(NODE + source))


@pytest.mark.parametrize("source", [
    # linked with a file that defines K as 4, f returns 4 (clang-18 at -O0 and -O2, gcc-13 at -O0)
    "extern const int (K) __attribute__((weak));\nconst int K = 3;\n",
    "void h(void) { extern const int K __attribute__((weak)); }\nconst int K = 3;\n",
])
def test_a_weak_constant_has_no_known_value(source):
    source += r"/*@ ensures \result == 3; */ int f(void) { return K; }"
    assert refused_or(source, lambda out: run(out) != 3)


@pytest.mark.parametrize("source", [
    # the weak symbol is the function, not the constant it reads
    "const int K = 3;\n__attribute__((weak)) int g(void) { return K; }\n",
    "__attribute__((weak)) int g(void);\nconst int K = 3;\n",
])
def test_a_weak_function_beside_a_constant_leaves_its_value(source):
    assert run(translate(*pair(source + r"/*@ ensures \result == 3; */ int f(void) { return K; }"))) == 3


def test_a_struct_that_holds_one_that_may_alias_is_not_a_memory_of_its_own():
    # f(&s, (struct T *)&s) is 2 with clang-18 at -O2, as at -O0; gcc-13 at -O2 returns 1
    source = TWO + """struct I { int b; } __attribute__((may_alias)); struct T { struct I i; }; typedef struct T TA;
""" + STORES.replace("q->b", "q->i.b")
    with pytest.raises(c_machine.Refused) as r:
        translate(*pair(source))
    assert "may_alias" in r.value.detail


def test_may_alias_on_a_struct_the_function_does_not_use_changes_nothing():
    source = TWO + "struct T { int b; }; typedef struct T TA; struct __attribute__((may_alias)) other { int c; };\n"
    out = translate(*pair(source + STORES))
    live = {x["name"]: LIVE for x in out.task["params"] if x["name"].endswith("_live")}
    assert mem_run(out, p=1, q=1, **live) == (1, {1: 1}, {1: 2})


@pytest.mark.parametrize("source", [
    "int f(struct S *__volatile p) { SP q = p; return q->a; }",
    "int f(SP p) { struct S *__volatile q = p; return q->a; }",
    "int f(SP __volatile p) { SP q = p; return q->a; }",
])
def test_a_volatile_pointer_is_refused_in_each_spelling(source):
    # each read of it is an access of its own, which may give another value (C11 6.7.3p7); `volatile` was refused
    with pytest.raises(c_machine.Refused):
        translate(*pair(NODE + r"/*@ requires \valid(p); */ " + source))


NARROWS = "implementation-defined: a conversion to a narrower signed type"


@pytest.mark.parametrize("source, noted", [
    ("static const signed char K = 200;\nint f(void) { return K; }", True),
    ("static const signed char K = 100;\nint f(void) { return K; }", False),
    ("static const unsigned char K = 300;\nint f(void) { return K; }", False),     # C defines this one (6.3.1.3p2)
    ("static const signed char K[2] = {1, 200};\nint f(void) { return K[1]; }", True),
    ("int f(int x) { switch (x) { case 4294967295u: return 1; default: return 0; } }", True),
    ("int f(int x) { switch (x) { case 7u: return 1; default: return 0; } }", False),
])
def test_a_narrowed_constant_has_the_note_of_the_conversion(source, noted):
    assert any(n.startswith(NARROWS) for n in translate(*pair(source)).notes) == noted


def test_the_note_says_that_two_struct_types_are_taken_to_be_apart():
    said = "objects of two struct types do not overlap"
    two = translate(*pair(TWO + "struct T { int b; }; typedef struct T TA;\n" + STORES))
    assert any(said in n for n in two.notes)
    one = translate(*pair(NODE + r"/*@ requires \valid(p); */ int f(SP p) { SP q = p; return q->a; }"))
    assert any(n.startswith("memory:") for n in one.notes) and not any(said in n for n in one.notes)
