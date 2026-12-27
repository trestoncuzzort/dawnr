"""Controls for drafting a case from a signature, and for scanning a file."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import native_case as cases
import native_scaffold as scaffold

CBMC = os.environ.get("CBMC", "")
NATIVE_REASON = cases.native_run.unavailable()
real = pytest.mark.skipif(not CBMC or bool(NATIVE_REASON), reason=NATIVE_REASON or "set CBMC to run the drafts with the real tool")
needs_gcc = pytest.mark.skipif(bool(NATIVE_REASON), reason=NATIVE_REASON or "native execution is ready")

UNIT = """typedef unsigned long size_t;
typedef unsigned char u8;
typedef struct { int left; int right; } pair_t;
struct node { struct node *next; int value; };
enum color { RED, GREEN };
int prototype_only(int a);
static const int table[3] = {1, 2, 3};
static int unused_global = 5;
static int counter;
static int helper(int a)
{
    return a + table[0];
}
static int unused_helper(int a)
{
    return a * unused_global;
}
int top(int a)
{
    counter++;
    return helper(a);
}
struct node make(int a)
{
    struct node n = {0, a};
    return n;
}
"""


def test_top_level_items_end_where_c_says_they_do():
    items = scaffold.split_items(UNIT)
    assert items[0] == "typedef unsigned long size_t;"
    assert "typedef struct { int left; int right; } pair_t;" in items and "struct node { struct node *next; int value; };" in items
    assert "static const int table[3] = {1, 2, 3};" in items
    assert sum(item.endswith("}") for item in items) == 4
    tricky = 'static const char *s = "};{";\nint f(void)\n{\n\tchar c = \'}\'; /* }; */\n\treturn c;\n}\nint g(void);\n'
    assert scaffold.split_items(tricky) == ['static const char *s = "};{";', "int f(void)\n{\n\tchar c = '}'; /* }; */\n\treturn c;\n}", "int g(void);"]


def test_only_function_definitions_read_as_functions():
    unit = scaffold.analyse(UNIT)
    assert set(unit["functions"]) == {"helper", "unused_helper", "top", "make"}
    assert set(unit["globals"]) == {"table", "unused_global", "counter"}
    assert scaffold.function_parts("static int *f(int a, char *b) __attribute__((nonnull)) {\n return 0;\n}")[:3] == ("static int *", "f", "int a, char *b")
    assert not scaffold.is_function_head("struct node") and not scaffold.is_function_head("int x[] = (int[])") and not scaffold.is_function_head("typedef int (f)(void)")


ENUM = "enum { FIRST = 1, SECOND };\nint pick(int a)\n{\n\treturn a ? SECOND : 0;\n}\n"


@needs_gcc
def test_a_bare_type_with_an_initializer_is_a_type_and_not_a_global(tmp_path):
    unit = scaffold.analyse(ENUM)
    assert unit["globals"] == {} and unit["others"] == [0]
    assert "refused" not in scaffold.draft(unit, "pick", tmp_path / "case", "x.c")
    assert "enum { FIRST = 1, SECOND };" in cases.load(tmp_path / "case")["prelude"]


def test_a_table_of_an_unnamed_struct_type_is_still_a_global_by_its_name():
    unit = scaffold.analyse("static const struct { int key; int value; } table[] = { {1, 2} };\nint pick(void)\n{\n\treturn table[0].key;\n}\n")
    assert set(unit["globals"]) == {"table"} and unit["others"] == []


@pytest.mark.parametrize("item, names", [
    ("struct ops { int (*f)(int); } ops = { helper };", {"ops"}),
    ("union U { int i; float f; } u = { 1 };", {"u"}),
    ("struct S { int x; } one = {1}, two = {2};", {"one", "two"}),
    ("int first = 1, second = 2;", {"first", "second"}),
    ("enum { FIRST = 1, SECOND } mode = SECOND;", {"mode", "FIRST", "SECOND"}),  # its enumerators are names too
    ("static enum { OFF = 0, ON } state = OFF;", {"state", "OFF", "ON"}),
    ("static int (*table[])(int) = { helper };", {"table"}),
    ("void (*const hook)(void) = 0;", {"hook"}),
    ("__typeof__(*p) x = 1;", {"x"}),  # the parentheses are not a declarator's
    ("int x[sizeof(int (*)(int))] = {0};", {"x"}),
    ("int counter __attribute__((aligned(8))) = 0;", {"counter"}),  # an attribute with parentheses inside
    ('int *cursor __attribute__((section(".data"))) = &limit;', {"cursor"}),
])
def test_an_initialized_global_is_known_by_every_name_it_declares(item, names):
    unit = scaffold.analyse(item + "\n")
    assert set(unit["globals"]) == names and unit["others"] == []


@pytest.mark.parametrize("item", ["enum { FIRST = 1, SECOND } mode;", "struct S { int x; } s;", "typedef enum { A = 1, B } E;"])
def test_a_type_that_declares_nothing_initialized_stays_with_the_types(item):
    unit = scaffold.analyse(item + "\n")
    assert unit["globals"] == {} and unit["others"] == [0]


def test_a_tag_defined_with_an_initialized_global_is_known_by_the_tag():
    unit = scaffold.analyse("struct S { int x; } s = {1};\nstatic struct { int y; } t = {2};\n")
    assert unit["tags"] == {"S": 0} and set(unit["globals"]) == {"s", "t"}


HELPER = "static int helper(int a)\n{\n\treturn a;\n}\n"
OPS = HELPER + "struct ops { int (*f)(int); } ops = { helper };\n"


def draft_compiles(tmp_path, text, target):
    """Whether the draft of target compiles, with gcc -fsyntax-only, and its prelude."""
    root = tmp_path / "case"
    assert "refused" not in scaffold.draft(scaffold.analyse(text), target, root, "x.c")
    case = cases.load(root)
    _, _, parts = cases.build_unit(case, "original", root)
    (tmp_path / "syntax.i").write_text(parts["native_unit"])
    done = cases.native.run_process(["gcc", "-fsyntax-only", "-w", "syntax.i"], tmp_path, 60)
    return done["exit"] == 0, done["stderr"], case["prelude"]


@needs_gcc
@pytest.mark.parametrize("text, body", [
    (OPS, "return ops.f(a);"),                                                           # through the global's name
    (OPS, "return a + (int)sizeof(struct ops);"),                                        # through its tag
    ("static struct S { int x; } s = {1};\n", "return a + (int)sizeof(struct S);"),
    ("struct S { int x; } one = {1}, two = {2};\n", "return a + two.x;"),                  # through a later declarator
    ("int first = 1, second = 2;\n", "return a + second;"),
    ("enum { FIRST = 1, SECOND } mode = SECOND;\n", "return a ? (int)mode : 0;"),
    ("enum { FIRST = 1, SECOND } mode = SECOND;\n", "return a ? SECOND : 0;"),            # through an enumerator
    ("static enum { OFF = 0, ON } state = OFF;\n", "return a ? ON : 0;"),
    ("enum { FIRST = 1, SECOND } mode;\n", "return a ? SECOND : 0;"),
    (HELPER + "static int (*table[])(int) = { helper };\n", "return table[0](a);"),  # a table of function pointers
    ('const char *s = "a,b", *t = "c";\n', "return a + t[0];"),  # a comma in a literal is not a declarator's
    ("struct S { int x; } s = {1};\ntypedef struct S T;\n", "T v = {a};\n\treturn v.x;"),  # a tag through a typedef
    # through a kept type
    ("enum { N = 4 } mode = N;\nstruct box { int a[N]; };\n", "struct box b;\n\tb.a[0] = a;\n\treturn b.a[0];"),
    ("struct S { int x; } s = {1};\nstruct box { struct S inner; };\n", "struct box b;\n\tb.inner.x = a;\n\treturn b.inner.x;"),
    # An attribute holding a quoted argument in its own parentheses. visibility("default") compiles for ELF and Mach-O
    # alike, where section(".data") is refused on macOS ("mach-o section specifier requires a segment and section").
    ('static int limit = 5;\nint *cursor __attribute__((visibility("default"))) = &limit;\n', "return a + *cursor;"),
])
def test_a_draft_keeps_an_item_its_function_reaches_by_any_name_the_item_declares(tmp_path, text, body):
    compiled, errors, _ = draft_compiles(tmp_path, text + f"int pick(int a)\n{{\n\t{body}\n}}\n", "pick")
    assert compiled, errors


@needs_gcc
@pytest.mark.parametrize("table", ["struct ops { int (*f)(int); } ops = { helper };\n", "static int (*table[])(int) = { helper };\n",
                                   "static int (*hook)(int) __attribute__((aligned(8))) = helper;\n",
                                   # a pointer needs no definition
                                   "struct ops { int (*f)(int); } ops = { helper };\nstruct conn { struct ops *o; };\n"])
def test_a_draft_leaves_out_a_table_its_function_does_not_reach_and_what_the_table_names(tmp_path, table):
    compiled, errors, prelude = draft_compiles(tmp_path, HELPER + table + "int other(int a)\n{\n\treturn a + 1;\n}\n", "other")
    assert compiled, errors
    assert "helper" not in prelude


@real
@needs_gcc
def test_a_draft_that_calls_through_an_initialized_table_goes_through_the_gate(tmp_path):
    assert "refused" not in scaffold.draft(scaffold.analyse(OPS + "int pick(int a)\n{\n\treturn ops.f(a);\n}\n"), "pick", tmp_path / "case", "x.c")
    assert cases.check(tmp_path / "case", "original", tmp_path / "gate", cbmc=CBMC)["verdict"] == "complete"


@real
@needs_gcc
def test_a_draft_that_names_a_later_enumerator_goes_through_the_gate(tmp_path):
    assert "refused" not in scaffold.draft(scaffold.analyse(ENUM), "pick", tmp_path / "case", "x.c")
    assert cases.check(tmp_path / "case", "original", tmp_path / "gate", cbmc=CBMC)["verdict"] == "complete"


@needs_gcc
def test_a_draft_holds_what_the_target_reaches_and_nothing_else(tmp_path):
    unit = scaffold.analyse(UNIT)
    result = scaffold.draft(unit, "top", tmp_path / "case", "x.c")
    assert "refused" not in result
    case = cases.load(tmp_path / "case")
    assert "helper(int a)" in case["prelude"] and "unused_helper" not in case["prelude"]
    assert "table[3]" in case["prelude"] and "counter;" in case["prelude"] and "unused_global" not in case["prelude"]
    assert "pair_t" in case["prelude"] and "prototype_only" in case["prelude"]   # types and declarations stay
    unit_text, _, _ = cases.build_unit(case, "original", tmp_path / "case")
    assert "int top(int a)" in unit_text and "(void)top(a);" in unit_text


TYPES = scaffold.Types(scaffold.split_items(UNIT))


@pytest.mark.parametrize("parameters, expected, arguments", [
    ("int a, unsigned long b", [{"name": "a", "type": "int"}, {"name": "b", "type": "unsigned long"}], ["a", "b"]),
    ("const char *s", [{"name": "s", "type": "char", "string": {"max": 4}}], ["(char *)s"]),
    ("const u8 *buf, size_t len", [{"name": "buf", "type": "u8", "array": {"max": 4}}], ["(u8 *)buf", "(size_t)buf_len"]),
    ("const void *p, size_t n", [{"name": "p", "type": "unsigned char", "array": {"max": 4}}], ["(void *)p", "(size_t)p_len"]),
    ("int *out", [{"name": "out", "type": "int", "array": {"min": 1, "max": 1}}], ["(int *)out"]),
    ("char buf[], size_t size", [{"name": "buf", "type": "char", "array": {"max": 4}}], ["(char *)buf", "(size_t)buf_len"]),
    ("enum color c", [{"name": "c", "type": "enum color"}], ["c"]),
    ("_Bool flag", [{"name": "flag", "type": "unsigned char"}], ["(flag != 0)"]),
    ("void", [{"name": "dawnr_unused", "type": "int"}], []),
])
def test_a_parameter_becomes_an_input_by_its_type(parameters, expected, arguments):
    plan = scaffold.plan_inputs(parameters, TYPES, 4)
    assert plan["inputs"] == expected and plan["arguments"] == arguments


def test_two_pointers_share_the_length_that_follows_them():
    plan = scaffold.plan_inputs("const void *a, const void *b, size_t n", TYPES, 4)
    assert [item["name"] for item in plan["inputs"]] == ["a", "b"]
    assert plan["assumptions"] == ["    __CPROVER_assume(b_len == a_len);\n"]
    assert plan["arguments"] == ["(void *)a", "(void *)b", "(size_t)a_len"]


def test_a_guess_is_recorded_so_the_reader_can_doubt_it():
    assert "out points to one element" in scaffold.plan_inputs("int *out", TYPES, 4)["guesses"]
    assert "len is the length of buf" in scaffold.plan_inputs("u8 *buf, size_t len", TYPES, 4)["guesses"]


def test_a_pointer_named_as_the_end_of_the_one_before_it_makes_one_array():
    plan = scaffold.plan_inputs("const char *s, const char *se, char *d, char *de", TYPES, 4)
    assert plan["inputs"] == [{"name": "s", "type": "char", "array": {"max": 4}}, {"name": "d", "type": "char", "array": {"max": 4}}]
    assert plan["arguments"] == ["(char *)s", "(char *)(s + s_len)", "(char *)d", "(char *)(d + d_len)"]
    assert "se is the end of s" in plan["guesses"] and plan["assumptions"] == []


@pytest.mark.parametrize("first, second, expected", [
    ("s", "se", True), ("buf", "buf_end", True), ("begin", "end", True), ("src", "srclimit", True), ("p", "pe", True),
    ("dst", "src", False), ("s", "s2", False), ("first", "last", False), ("a", "b", False), ("data", "dataset", False),
])
def test_only_a_name_that_says_so_ends_a_pointer(first, second, expected):
    assert scaffold.is_end_of(first, second) is expected


def test_pointers_of_two_types_are_not_a_pair_however_they_are_named():
    plan = scaffold.plan_inputs("const char *s, const u8 *se", TYPES, 4)
    assert [item["name"] for item in plan["inputs"]] == ["s", "se"] and len(plan["arguments"]) == 2 and "(char *)(s + s_len)" not in plan["arguments"]


def test_a_length_named_after_one_pointer_is_that_pointers_alone():
    plan = scaffold.plan_inputs("char *dst, const char *src, size_t dst_size", TYPES, 4)
    assert plan["inputs"] == [{"name": "dst", "type": "char", "array": {"max": 4}}, {"name": "src", "type": "char", "string": {"max": 4}}]
    assert plan["arguments"] == ["(char *)dst", "(char *)src", "(size_t)dst_len"] and plan["assumptions"] == []


def test_beside_a_writable_pointer_a_const_char_pointer_is_a_string():
    plan = scaffold.plan_inputs("const char *source, u8 *out, size_t n", TYPES, 4)
    assert plan["inputs"] == [{"name": "source", "type": "char", "string": {"max": 4}}, {"name": "out", "type": "u8", "array": {"max": 4}}]
    assert plan["arguments"] == ["(char *)source", "(u8 *)out", "(size_t)out_len"]


def test_two_constant_strings_still_share_a_length():
    plan = scaffold.plan_inputs("const char *a, const char *b, size_t n", TYPES, 4)
    assert plan["assumptions"] == ["    __CPROVER_assume(b_len == a_len);\n"]


def test_a_length_is_found_past_another_scalar_and_not_past_another_pointer():
    plan = scaffold.plan_inputs("void *dst, u8 value, size_t len", TYPES, 4)
    assert plan["inputs"] == [{"name": "dst", "type": "unsigned char", "array": {"max": 4}}, {"name": "value", "type": "u8"}]
    assert plan["arguments"] == ["(void *)dst", "value", "(size_t)dst_len"]
    far = scaffold.plan_inputs("const char *a, int mode, u8 *b, size_t n", TYPES, 4)
    assert far["inputs"][0] == {"name": "a", "type": "char", "string": {"max": 4}} and far["inputs"][2] == {"name": "b", "type": "u8", "array": {"max": 4}}


def test_an_array_parameter_has_the_size_it_declares():
    plan = scaffold.plan_inputs("u8 digest[16], size_t n", TYPES, 4)
    assert plan["inputs"][0] == {"name": "digest", "type": "u8", "array": {"min": 16, "max": 16}} and plan["arguments"] == ["(u8 *)digest", "n"]
    assert "digest has the 16 elements it declares" in plan["guesses"]
    assert "declares an array" in scaffold.plan_inputs("u8 huge[4096]", TYPES, 4)["refused"]


def test_the_file_s_own_functions_come_from_the_line_markers_wherever_the_name_starts():
    expanded = ('# 0 "a.c"\n# 0 "<built-in>"\n#define X 1\n# 1 "a.c"\n# 1 "a.h" 1\nstatic int from_header(int a) { return a; }\n# 2 "a.c" 2\n'
                'int\nat_line_start(int a)\n{\n  return a;\n}\nstatic inline int beside(void) { return 1; }\nint declared_only(int a);\n')
    assert scaffold.own_functions(expanded) == {"at_line_start", "beside"}


@needs_gcc
def test_a_function_that_reaches_the_operating_system_is_not_drafted_to_be_run(tmp_path):
    source = "int kill(int, int);\nstatic int helper(int a)\n{\n\treturn kill(a, 9);\n}\nint f(int a)\n{\n\treturn helper(a);\n}\nint g(int a)\n{\n\treturn a;\n}\n"
    unit = scaffold.analyse(source)
    assert "operating system (kill)" in scaffold.draft(unit, "f", tmp_path / "f", "t.c")["refused"]
    assert "refused" not in scaffold.draft(unit, "g", tmp_path / "g", "t.c")
    assert "refused" not in scaffold.draft(unit, "f", tmp_path / "f-allowed", "t.c", allow_system=True)


@pytest.mark.parametrize("text, expected", [
    ("return s->close(s);", False), ("return s.read(s);", False), ("int read = 1; return read;", False), ("static int close_all(void);", False),
    ("return close(fd);", True), ("return close (fd);", True), ("x = (write)(1, p, n);", False),
])
def test_only_a_call_by_that_name_counts_as_reaching_the_system(text, expected):
    assert bool(scaffold.SYSTEM_CALL.search(text)) is expected


@needs_gcc
def test_a_function_that_defines_its_own_read_is_not_refused_for_it(tmp_path):
    unit = scaffold.analyse("static int read(int a)\n{\n\treturn a;\n}\nint f(int a)\n{\n\treturn read(a);\n}\n")
    assert "refused" not in scaffold.draft(unit, "f", tmp_path / "f", "t.c")


def test_a_scan_will_not_run_what_it_was_told_may_reach_the_system(tmp_path):
    with pytest.raises(SystemExit):
        scaffold.main([str(tmp_path / "a.c"), "--scan", "--allow-system", "--out", str(tmp_path / "out")])


def witness_of(status, access=None):
    return {"status": status, "detail": {"access": access}}


def test_a_memory_error_past_a_buffer_of_unknown_size_says_so():
    row = {"unsized_strings": ["dst"], "single_elements": []}
    assert "no size" in scaffold.doubt(row, [witness_of("memory_error", "WRITE")])
    assert scaffold.doubt(row, [witness_of("memory_error", "READ")]) is None, "a string says where it ends, so a read past the end is the function's own"
    assert "one element" in scaffold.doubt({"unsized_strings": [], "single_elements": ["out"]}, [witness_of("memory_error", "READ")])


def test_a_failure_with_no_guess_behind_it_carries_no_doubt():
    assert scaffold.doubt({"unsized_strings": [], "single_elements": []}, [witness_of("memory_error", "WRITE")]) is None
    assert scaffold.doubt({"unsized_strings": ["dst"], "single_elements": ["out"]}, [witness_of("undefined_behavior")]) is None
    sampled = {"unsized_strings": ["dst"], "single_elements": [], "sample": {"status": "sanitizer_report", "report": "ERROR: AddressSanitizer: heap-buffer-overflow", "access": "WRITE"}}
    assert "no size" in scaffold.doubt(sampled, [])


@pytest.mark.parametrize("report", ["t.c:1:1: runtime error: store to null pointer of type 'float'", "ERROR: AddressSanitizer: SEGV on unknown address 0x000000000000 (pc 0x1 bp 0x1 sp 0x1 T0)"])
def test_a_null_the_draft_did_not_pass_comes_from_state_it_did_not_set_up(report):
    row = {"unsized_strings": [], "single_elements": [], "sample": {"status": "sanitizer_report", "report": report}}
    assert "state it did not set up" in scaffold.doubt(row, [])


def test_the_project_s_own_assert_is_not_a_candidate():
    aborted = {"sample": {"status": "sanitizer_report", "report": "ERROR: AddressSanitizer: ABRT on unknown address 0xfffe (pc 0x1)"}}
    assert not scaffold.sampler_failed(aborted) and scaffold.doubt(aborted, []) is None
    assert scaffold.sampler_failed({"sample": {"status": "sanitizer_report", "report": "ERROR: AddressSanitizer: heap-buffer-overflow"}})
    assert not scaffold.sampler_failed({"sample": {"status": "no_failure"}}) and not scaffold.sampler_failed({})


@real
@needs_gcc
def test_a_failing_assert_is_counted_and_not_listed(tmp_path):
    source = tmp_path / "guarded.c"
    source.write_text("#include <assert.h>\nint guarded(int a)\n{\n    assert(a != 7);\n    return a;\n}\n")
    args = argparse.Namespace(include=[], define=[], compiler="gcc", machine="LP64", out=tmp_path / "scan", max_length=4, unwind=6, repository="test", revision="test", cbmc=CBMC, timeout=60,
                              memory_limit_mb=2048, solver="minisat2", jobs=2, sample=2000)
    report = scaffold.scan(source, args)
    assert report["candidates"] == [] and report["project_asserts"] == ["guarded"], json.dumps(report)[:600]


def test_asan_says_whether_it_read_or_wrote():
    report = "==1==ERROR: AddressSanitizer: heap-buffer-overflow on address 0x1\nWRITE of size 1 at 0x1 thread T0\n"
    assert cases.native.memory_access(report) == "WRITE" and cases.native.memory_access(report.replace("WRITE", "READ")) == "READ"
    assert cases.native.memory_access("t.c:1:1: runtime error: signed integer overflow\n") is None


@needs_gcc
def test_a_file_with_each_name_on_its_own_line_is_still_scanned(tmp_path):
    (tmp_path / "helper.h").write_text("static inline int from_header(int a) { return a; }\n")
    source = tmp_path / "gnu.c"
    source.write_text('#include "helper.h"\nint\nlisted(int a)\n{\n  return from_header(a);\n}\n')
    unit = scaffold.load_unit(source, [str(tmp_path)], [])
    assert unit["own"] == {"listed"} and {"listed", "from_header"} <= set(unit["functions"])


@pytest.mark.parametrize("parameters, reason", [
    ("int (*cb)(int)", "function pointer"), ("void **argv", "pointer to a pointer"), ("missing_t p", "aggregate by value"), ("struct missing *n", "pointer to an aggregate"),
    ("const char *fmt, ...", "variable arguments"), ("void *opaque", "void pointer with no length"), ("_Bool *flag", "pointer to a bool"), ("missing_t *p, size_t n", "pointer to an aggregate"),
    ("char ***argv", "pointer to a pointer"),
])
def test_what_a_draft_cannot_fill_in_is_refused_by_name(parameters, reason):
    assert reason in scaffold.plan_inputs(parameters, TYPES, 4)["refused"]


@needs_gcc
def test_a_model_is_linked_when_the_code_calls_it_and_not_when_the_file_defines_it(tmp_path):
    source = "unsigned long strspn(const char *, const char *);\nint f(const char *s)\n{\n\treturn (int)strspn(s, \"a\");\n}\n"
    result = scaffold.draft(scaffold.analyse(source), "f", tmp_path / "uses", "x.c")
    assert result["models"] == ["string"]
    own = "unsigned long strspn(const char *a, const char *b)\n{\n\treturn 0;\n}\nint f(const char *s)\n{\n\treturn (int)strspn(s, \"a\");\n}\n"
    assert scaffold.draft(scaffold.analyse(own), "f", tmp_path / "own", "x.c")["models"] == []


def scan_args(out, **changes):
    values = dict(include=[], define=[], compiler="gcc", machine="LP64", out=out, max_length=4, unwind=6, repository="example/synthetic", revision="synthetic", cbmc=CBMC,
                  timeout=60, memory_limit_mb=2048, solver="cadical", jobs=2, sample=2000, sample_length=200, project_root=None)
    values.update(changes)
    return argparse.Namespace(**values)


PLANTED = """#include <stddef.h>
/* Reads one past the end when n is the length of the buffer. */
int broken_sum(const unsigned char *p, size_t n)
{
    int total = 0;
    for (size_t i = 0; i <= n; ++i) { total += p[i]; }
    return total;
}
int sound_sum(const unsigned char *p, size_t n)
{
    int total = 0;
    for (size_t i = 0; i < n; ++i) { total += p[i]; }
    return total;
}
int broken_shift(int a)
{
    return 1 << a;
}
int takes_a_callback(int (*cb)(int))
{
    return cb(1);
}
int calls_outside(int a)
{
    extern int elsewhere(int);
    return elsewhere(a);
}
"""


@real
@needs_gcc
def test_a_scan_lists_the_planted_defects_and_not_the_sound_twin(tmp_path):
    source = tmp_path / "planted.c"
    source.write_text(PLANTED)
    report = scaffold.scan(source, scan_args(tmp_path / "scan"))
    assert report["functions"] == 5 and report["drafted"] == 4
    assert [row["function"] for row in report["refused"]] == ["takes_a_callback"]
    rows = {row["function"]: row for row in report["rows"]}
    assert rows["broken_sum"]["candidate"] and "memory_error" in rows["broken_sum"]["witness_statuses"]
    assert rows["broken_shift"]["candidate"] and "undefined_behavior" in rows["broken_shift"]["witness_statuses"]
    assert rows["sound_sum"]["verdict"] == "complete" and not rows["sound_sum"]["candidate"]
    assert rows["calls_outside"]["verdict"] == "incomplete" and not rows["calls_outside"]["candidate"]
    assert {row["function"] for row in report["candidates"]} == {"broken_sum", "broken_shift"}
    assert report["reminder"] == "a candidate is not a bug until someone has read it"


@real
@needs_gcc
def test_a_drafted_case_goes_through_the_gate_as_any_other(tmp_path):
    source = tmp_path / "planted.c"
    source.write_text(PLANTED)
    assert scaffold.main([str(source), "--function", "sound_sum", "--out", str(tmp_path / "case")]) == 0
    assert cases.check(tmp_path / "case", "original", tmp_path / "gate", cbmc=CBMC, solver="cadical")["verdict"] == "complete"


@needs_gcc
def test_a_function_the_file_does_not_define_is_refused(tmp_path, capsys):
    source = tmp_path / "planted.c"
    source.write_text(PLANTED)
    assert scaffold.main([str(source), "--function", "no_such_function", "--out", str(tmp_path / "case")]) == 2
    assert "not defined" in capsys.readouterr().out


def test_exactly_one_mode_is_asked_for(tmp_path):
    with pytest.raises(SystemExit):
        scaffold.main([str(tmp_path / "x.c"), "--out", str(tmp_path / "out")])
    with pytest.raises(SystemExit):
        scaffold.main([str(tmp_path / "x.c"), "--scan", "--function", "f", "--out", str(tmp_path / "out")])


def test_a_system_header_goes_back_to_being_an_include_and_a_project_header_stays_expanded():
    text = ('# 0 "x.c"\n# 0 "<built-in>"\n#define __STDC__ 1\n# 0 "<command-line>"\n#define _GNU_SOURCE 1\n#define OTHER 2\n# 1 "x.c"\n'
            '#define LOCAL 3\n# 1 "/usr/include/stdio.h" 1 3 4\n# 27 "/usr/include/stdio.h" 3 4\n# 1 "/usr/include/bits/types.h" 1 3 4\nextern int hidden;\n# 30 "/usr/include/stdio.h" 2 3 4\ntypedef int system_type;\n'
            '# 2 "x.c" 2\n# 1 "project.h" 1\ntypedef int project_type;\n# 3 "x.c" 2\n# 1 "/usr/include/stdio.h" 1 3 4\n# 4 "x.c" 2\n# 1 "/opt/odd/odd.h" 1 3\nextern int odd;\n# 5 "x.c" 2\nint f(void);\n')
    out = scaffold.strip_system_headers(text, ["/usr/include"]).splitlines()
    assert out == ["#define _GNU_SOURCE 1", "#include <stdio.h>", "typedef int project_type;", '#include "/opt/odd/odd.h"', "int f(void);"]


@needs_gcc
def test_a_real_file_keeps_its_includes_and_its_feature_macro(tmp_path):
    (tmp_path / "local.h").write_text("typedef int local_t;\n#define DOUBLE(x) ((x) * 2)\n")
    source = tmp_path / "x.c"
    source.write_text('#define _GNU_SOURCE\n#include <string.h>\n#include "local.h"\nlocal_t twice(local_t a)\n{\n\treturn DOUBLE(a);\n}\n')
    text = scaffold.preprocess(source, [], [])
    assert text.index("#define _GNU_SOURCE") < text.index("#include <string.h>")
    assert "typedef int local_t;" in text and "((a) * 2)" in text and "extern" not in text and "DOUBLE" not in text


@real
@needs_gcc
def test_a_draft_with_system_headers_compiles_natively_and_its_witness_replays(tmp_path):
    source = tmp_path / "x.c"
    source.write_text('#include <stdio.h>\n#include <stdlib.h>\n#include <string.h>\nint first(const char *s, size_t n)\n{\n\t(void)n;\n\treturn s[0] + (int)strlen("a");\n}\n')
    report = scaffold.scan(source, scan_args(tmp_path / "scan"))
    row = report["rows"][0]
    assert row["function"] == "first" and row["verdict"] == "counterexample" and row["candidate"]
    assert "memory_error" in row["witness_statuses"] and row["sample"]["status"] == "sanitizer_report"


OLD = """typedef unsigned char u8;
int kr(a, b) int a; int b; { return a / b; }
/* after it */
int next_one(int a) { return a + 1; }
static u8 *
two_lines(buf, n)
\tu8 *buf;
\tunsigned long n;
{
\tstruct { int x; } s = { 1 };
\treturn buf + n + s.x;
}
int (*pick(void))(int) { return 0; }
int (quiet)(int a) { return -a; }
struct s { int a; } one = { 1 };
int last(int a) { return kr(a, one.a); }
"""


def test_an_old_style_definition_is_one_item_and_takes_no_other_function_with_it():
    """`int kr(a, b) int a; int b; {` ended at its first `;`, and its body then ran on over every function up to the next
    top-level `;`: a scan of three functions said it had found none and refused none."""
    items = scaffold.split_items(OLD)
    assert [item.split("{")[0].strip() for item in items if item.endswith("}")] == [
        "int kr(a, b) int a;\nint b;", "/* after it */\nint next_one(int a)", "static u8 *\ntwo_lines(buf, n)\n\tu8 *buf;\nunsigned long n;",
        "int (*pick(void))(int)", "int (quiet)(int a)", "int last(int a)"]
    unit = scaffold.analyse(OLD)
    assert list(unit["functions"]) == ["kr", "next_one", "two_lines", "pick", "quiet", "last"] and set(unit["globals"]) == {"one"}
    assert unit["items"][unit["functions"]["kr"]] in [unit["items"][index] for index in scaffold.closure(unit, "last")]
    assert scaffold.old_style("int f(a, b) int a;").groups() == ("f", "a, b")
    for other in ("int f(int a) ;", "int f(void);", "int x = g(a) + 1;", "int f(a);", "struct s { int a; } one;"):
        assert scaffold.old_style(other) is None, other


@needs_gcc
def test_a_definition_a_draft_cannot_read_is_refused_by_name(tmp_path):
    unit = {**scaffold.analyse(OLD), "own": set(scaffold.analyse(OLD)["functions"])}
    for name in ("kr", "two_lines", "pick", "quiet"):
        assert scaffold.draft(unit, name, tmp_path / name, "old.c") == {"function": name, "refused": "the definition's shape was not understood"}
    assert "case" in scaffold.draft(unit, "next_one", tmp_path / "next_one", "old.c")
    assert scaffold.own_functions('# 1 "old.c"\n' + OLD) == unit["own"]


@real
@needs_gcc
def test_a_failure_the_replay_cannot_carry_is_named_in_the_scan(tmp_path):
    source = tmp_path / "wide.c"
    source.write_text("int wide(long double x) { int t[2] = {0}; if (x > 3.0L) return t[3]; return 0; }\nint kr(a, b) int a; int b; { return a / b; }\n")
    report = scaffold.scan(source, scan_args(tmp_path / "scan"))
    assert report["functions"] == 2 and [row["function"] for row in report["refused"]] == ["kr"]
    assert report["verdicts"] == {"counterexample": 1} and not report["candidates"] and report["not_replayed"] == ["wide"]


LONG = """#include <string.h>
int fill(const char *s)
{
    char buf[100];
    strcpy(buf, s);
    return buf[0];
}
int mode(const char *s)
{
    volatile char buf[4];
    buf[0] = 0;
    if (strcmp(s, "enable") == 0) {
        buf[5] = 1;
    }
    return buf[0];
}
int second(int a)
{
    static int calls;
    volatile int t[2] = {0, 0};
    ++calls;
    if (calls > 1) {
        return t[calls + 1];
    }
    return a;
}
"""

# A callee defined in another file of the project: --project-root finds its body, and the case links it.
def project(tmp_path, files: dict) -> Path:
    root = tmp_path / "proj"
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


HEADER = "int clamp(int a);\nint missing(int a);\n"
UTIL = '#include "util.h"\nstatic int limit(void)\n{\n\treturn 100;\n}\nint clamp(int a)\n{\n\treturn a < 0 ? 0 : a > limit() ? limit() : a;\n}\n'
MAIN = '#include "util.h"\nint pick(int a)\n{\n\treturn clamp(a) + 1;\n}\n'


def scan_project(tmp_path, files: dict, main: str = "main.c", **changes):
    root = project(tmp_path, files)
    return scaffold.scan(root / main, scan_args(tmp_path / "scan", include=[str(root)], project_root=root, **changes)), root


@real
@needs_gcc
def test_a_scan_with_default_options_reports_what_only_a_long_string_or_a_known_word_or_a_fresh_state_decides(tmp_path):
    source = tmp_path / "long.c"
    source.write_text(LONG)
    report = scaffold.scan(source, scan_args(tmp_path / "scan", sample=4000))
    rows = {row["function"]: row for row in report["rows"]}
    assert rows["fill"]["verdict"] == "complete" and rows["fill"]["candidate"]                       # no string of 4 reaches 100 bytes: the draw in the sampler does
    assert rows["mode"]["verdict"] == "complete" and rows["mode"]["candidate"]                       # nor "enable"
    assert not rows["second"]["candidate"] and rows["second"]["sample"]["status"] == "no_failure"   # one call cannot fail: a second call is a state the model never starts from
    assert {row["function"] for row in report["rows"]} == {"fill", "mode", "second"}
    assert all(row["gate_length"] == 4 and row["sample_length"] == 200 for row in report["rows"])
    assert (tmp_path / "scan" / "fill-long" / "case.json").exists() and (tmp_path / "scan" / "fill-long-sample" / "sample.json").exists()
    assert json.loads((tmp_path / "scan" / "fill" / "case.json").read_text())["inputs"][0]["string"]["max"] == 4
    assert json.loads((tmp_path / "scan" / "fill-long" / "case.json").read_text())["inputs"][0]["string"]["max"] == 200


@real
@needs_gcc
def test_a_callee_defined_in_another_file_gets_its_body_and_the_verdict_is_complete(tmp_path):
    files = {"util.h": HEADER, "util.c": UTIL, "main.c": MAIN}
    root = project(tmp_path, files)
    plain = scaffold.scan(root / "main.c", scan_args(tmp_path / "plain", include=[str(root)]))
    assert plain["rows"][0]["verdict"] == "incomplete" and "clamp" in plain["rows"][0]["reason"] and "linked" not in plain["rows"][0]
    assert "linked" not in json.loads((tmp_path / "plain" / "pick" / "case.json").read_text())
    report = scaffold.scan(root / "main.c", scan_args(tmp_path / "scan", include=[str(root)], project_root=root))
    row = report["rows"][0]
    assert row["verdict"] == "complete", row["reason"]
    assert row["linked"] == [{"path": "util.c", "functions": ["clamp"]}]
    assert row["link_dropped"] == [] and row["undefined"] == [] and row["sample"]["status"] == "no_failure"
    case = cases.load(tmp_path / "scan" / "pick")
    assert [item["path"] for item in case["linked"]] == ["util.c"] and "static int limit(void)" in (tmp_path / "scan" / "pick" / "linked_0.c").read_text()
    assert "int clamp(int a)" in (tmp_path / "scan" / "pick" / "linked_0.c").read_text() and "unused" not in (tmp_path / "scan" / "pick" / "linked_0.c").read_text()

# --- a function that takes a struct, a union or a pointer to one: the harness builds the object from scalars ---

AGG = """typedef unsigned long size_t;
typedef unsigned char u8;
enum color { RED, GREEN };
struct node { struct node *next; int value; };
typedef struct { int left; int right; } pair_t;
typedef struct tagged { int a; } tagged_t;
struct scalars { int id; unsigned flag : 3; _Bool ok; enum color c; double ratio; };
struct texts { char name[8]; char tiny[1]; char *text; };
struct arrays { int vals[3]; unsigned short big[100]; };
struct sized { u8 *data; size_t data_len; };
struct sized_first { size_t len; char *buf; };
struct shared { char *a; char *b; size_t n; };
struct ptrs { int *one; void *opaque; void *blob; size_t blob_size; char **pp; int (*cb)(int); };
struct nested {
    struct node *link;
    pair_t in;
    struct { int x; int y; } named;
    struct { int p; int q; };
    union { int i; float f; } u;
    union { long w; char c; };
};
struct constant { const int id; char *const name; const char *label; };
struct opaque;
struct has_opaque { struct opaque *o; int v; };
struct unknown_size { int a[LIMIT]; };
struct constant_size { int a[2 + 3]; int b[1 << 2]; };
struct two_arrays { int a[60]; int b[60]; int c[60]; int d[60]; int e[60]; };
struct ring { struct ring *next; struct ring *prev; int v; };
struct list { struct node *head; int count; };
struct self_by_name { int tag; struct self_by_name *next; };
"""
AGG_TYPES = scaffold.Types(scaffold.split_items(AGG))


def plan_of(parameters, body=""):
    return scaffold.plan_inputs(parameters, AGG_TYPES, 4, body)


def lines(*text):
    return "".join(f"    {line}\n" for line in text)


def heap(base, variable, first=False):
    """The lines that allocate a built object on the heap, zeroed, and say it exists."""
    return [*(["void *calloc(__SIZE_TYPE__, __SIZE_TYPE__);"] if first else []), f"{base} *dawnr_{variable} = calloc(1, sizeof *dawnr_{variable});", f"__CPROVER_assume(dawnr_{variable} != 0);"]


def test_scalar_members_are_assigned_from_inputs_of_their_own_type():
    plan = plan_of("struct scalars *s")
    assert plan["inputs"] == [{"name": "s_id", "type": "int"}, {"name": "s_flag", "type": "unsigned int"}, {"name": "s_ok", "type": "unsigned char"},
                              {"name": "s_c", "type": "enum color"}, {"name": "s_ratio", "type": "double"}]
    assert plan["setup"] == lines(*heap("struct scalars", "s", True), "dawnr_s->id = s_id;", "dawnr_s->flag = s_flag;", "dawnr_s->ok = (s_ok != 0);", "dawnr_s->c = s_c;", "dawnr_s->ratio = s_ratio;")
    assert plan["arguments"] == ["dawnr_s"] and plan["built"] == ["s"] and plan["assumptions"] == []


def test_an_aggregate_by_value_is_the_object_itself():
    plan = plan_of("pair_t p, int n")
    assert plan["setup"] == lines("pair_t dawnr_p = {0};", "dawnr_p.left = p_left;", "dawnr_p.right = p_right;")
    assert plan["arguments"] == ["dawnr_p", "n"] and [item["name"] for item in plan["inputs"]] == ["p_left", "p_right", "n"]
    assert plan_of("tagged_t t")["setup"] == lines("tagged_t dawnr_t = {0};", "dawnr_t.a = t_a;")
    assert plan_of("pair_t *p")["setup"] == lines(*heap("pair_t", "p", True), "dawnr_p->left = p_left;", "dawnr_p->right = p_right;")
    assert plan_of("struct tagged t")["arguments"] == ["dawnr_t"]


def test_a_char_array_member_takes_a_string_that_fits_and_the_rest_stays_zero():
    plan = plan_of("struct texts *t")
    assert plan["inputs"][0] == {"name": "t_name", "type": "char", "string": {"max": 4}}
    assert plan["setup"].startswith(lines(*heap("struct texts", "t", True), *(f"if (t_name_len > {index}) dawnr_t->name[{index}] = t_name_e{index};" for index in range(4))))
    assert not any(item["name"].startswith("t_tiny") for item in plan["inputs"]), "a one-element char array holds only its terminator"
    assert {"name": "t_text", "type": "char", "string": {"max": 4}} in plan["inputs"] and "dawnr_t->text = (char *)t_text;" in plan["setup"]
    short = scaffold.plan_inputs("struct texts *t", AGG_TYPES, 20)
    assert short["inputs"][0]["string"] == {"max": 7}, "min(N - 1, max_length)"


def test_a_scalar_array_member_is_copied_in_whole_and_a_large_one_is_left_zero():
    plan = plan_of("struct arrays *a")
    assert plan["inputs"] == [{"name": "a_vals", "type": "int", "array": {"min": 3, "max": 3}}]
    assert plan["setup"] == lines(*heap("struct arrays", "a", True), *(f"dawnr_a->vals[{index}] = a_vals_e{index};" for index in range(3)))
    assert any("a.big" in guess and "100" in guess and "zero" in guess for guess in plan["guesses"])


def test_a_pointer_member_takes_the_length_beside_it_before_or_after():
    after = plan_of("struct sized *s")
    assert after["inputs"] == [{"name": "s_data", "type": "u8", "array": {"max": 4}}]
    assert after["setup"] == lines(*heap("struct sized", "s", True), "dawnr_s->data = (u8 *)s_data;", "dawnr_s->data_len = (size_t)s_data_len;")
    assert any("s.data_len is the length of s.data" in guess for guess in after["guesses"])
    before = plan_of("struct sized_first *s")
    assert before["inputs"] == [{"name": "s_buf", "type": "char", "array": {"max": 4}}]
    assert before["setup"] == lines(*heap("struct sized_first", "s", True), "dawnr_s->len = (size_t)s_buf_len;", "dawnr_s->buf = (char *)s_buf;")


def test_two_pointer_members_share_the_length_they_are_given():
    plan = plan_of("struct shared *s")
    assert [item["name"] for item in plan["inputs"]] == ["s_a", "s_b"]
    assert plan["assumptions"] == ["    __CPROVER_assume(s_b_len == s_a_len);\n"]
    assert "dawnr_s->n = (size_t)s_a_len;" in plan["setup"]


def test_a_pointer_member_with_no_length_is_one_element_or_null_and_each_is_a_guess():
    plan = plan_of("struct ptrs *p")
    assert plan["inputs"][0] == {"name": "p_one", "type": "int", "array": {"min": 1, "max": 1}}
    assert {"name": "p_blob", "type": "unsigned char", "array": {"max": 4}} in plan["inputs"]
    assert "dawnr_p->one = (int *)p_one;" in plan["setup"] and "dawnr_p->blob = (void *)p_blob;" in plan["setup"] and "dawnr_p->blob_size = (size_t)p_blob_len;" in plan["setup"]
    assert "opaque" not in plan["setup"] and "pp" not in plan["setup"] and "cb" not in plan["setup"]
    for member in ("p.one points to one element", "p.opaque is NULL", "p.pp is NULL", "p.cb is NULL"):
        assert member in plan["guesses"], member


def test_a_struct_pointer_member_is_a_second_object_whose_own_struct_pointers_are_null():
    plan = plan_of("struct node *n")
    assert plan["setup"] == lines(*heap("struct node", "n", True), *heap("struct node", "n_next"), "dawnr_n_next->value = n_next_value;", "dawnr_n->next = dawnr_n_next;", "dawnr_n->value = n_value;")
    assert [item["name"] for item in plan["inputs"]] == ["n_next_value", "n_value"]
    assert "n.next.next is NULL" in plan["guesses"] and "n points to one object" in plan["guesses"]
    plan = plan_of("struct list *l")
    assert plan["setup"] == lines(*heap("struct list", "l", True), *heap("struct node", "l_head"), "dawnr_l_head->value = l_head_value;", "dawnr_l->head = dawnr_l_head;", "dawnr_l->count = l_count;")
    assert [item["name"] for item in plan["inputs"]] == ["l_head_value", "l_count"]
    assert "l.head.next is NULL" in plan["guesses"]


def test_a_struct_with_two_self_pointers_builds_one_object_for_each():
    plan = plan_of("struct ring *r")
    assert plan["setup"].count("= calloc(1,") == 3 and "dawnr_r->next = dawnr_r_next;" in plan["setup"] and "dawnr_r->prev = dawnr_r_prev;" in plan["setup"]
    assert "dawnr_r_next->next" not in plan["setup"] and "dawnr_r_prev->prev" not in plan["setup"] and "dawnr_r->v = r_v;" in plan["setup"]


def test_a_nested_struct_is_filled_member_by_member_and_an_anonymous_one_is_flattened():
    plan = plan_of("struct nested *n")
    names = [item["name"] for item in plan["inputs"]]
    assert names == ["n_link_value", "n_in_left", "n_in_right", "n_named_x", "n_named_y", "n_p", "n_q", "n_u_i", "n_w"]
    for text in ("dawnr_n->in.left = n_in_left;", "dawnr_n->named.y = n_named_y;", "dawnr_n->p = n_p;", "dawnr_n->u.i = n_u_i;", "dawnr_n->w = n_w;", "dawnr_n->link = dawnr_n_link;"):
        assert text in plan["setup"], text
    assert "n_u_f" not in names and "n_c" not in names, "a union fills its first member only"
    assert "n.u is a union: only its first member, i, is filled" in plan["guesses"]


def test_a_const_member_is_set_through_a_cast_and_a_pointer_to_const_is_set_as_is():
    plan = plan_of("struct constant *c")
    assert "*(int *)&dawnr_c->id = c_id;" in plan["setup"]
    assert "*(char **)&dawnr_c->name = (char *)c_name;" in plan["setup"]
    assert "dawnr_c->label = (char *)c_label;" in plan["setup"]


def test_a_pointer_to_a_pointer_is_a_slot_that_holds_what_one_pointer_would():
    plan = plan_of("struct tagged **pp")
    assert plan["setup"] == lines(*heap("struct tagged", "pp", True), "dawnr_pp->a = pp_a;", "struct tagged *dawnr_pp_slot = dawnr_pp;")
    assert plan["arguments"] == ["(void *)&dawnr_pp_slot"] and "pp points to one pointer" in plan["guesses"]
    argv = plan_of("char **argv, int argc")
    assert argv["inputs"][0] == {"name": "argv", "type": "char", "string": {"max": 4}}
    assert argv["setup"] == lines("char *dawnr_argv_slot = (char *)argv;") and argv["arguments"] == ["(void *)&dawnr_argv_slot", "argc"]
    ints = plan_of("int **q")
    assert ints["inputs"] == [{"name": "q", "type": "int", "array": {"min": 1, "max": 1}}] and ints["setup"] == lines("int *dawnr_q_slot = (int *)q;")
    assert "pointer to a pointer" in plan_of("void **v")["refused"] and "pointer to a pointer" in plan_of("char ***v")["refused"]


@pytest.mark.parametrize("body", ["struct tagged *n = ctx; return n->a;", "return ((struct tagged *)ctx)->a;", "const struct tagged *n = (const struct tagged *)ctx; return n->a;"])
def test_a_void_pointer_the_body_converts_to_a_struct_pointer_is_that_struct(body):
    plan = plan_of("void *ctx", body)
    assert plan["setup"] == lines(*heap("struct tagged", "ctx", True), "dawnr_ctx->a = ctx_a;") and plan["arguments"] == ["dawnr_ctx"]
    assert "ctx is a struct tagged: the body converts it" in plan["guesses"]


def test_a_void_pointer_converted_through_a_typedef_name_is_that_type():
    assert plan_of("void *ctx", "pair_t *v = ctx; return v->left;")["arguments"] == ["dawnr_ctx"]
    assert plan_of("void *ctx", "tagged_t *v = (tagged_t *)ctx; return v->a;")["arguments"] == ["dawnr_ctx"]
    assert plan_of("void *ctx", "char *s = ctx; return s[0];")["refused"].startswith("takes a void pointer with no length")
    assert plan_of("void *ctx", "return 0;")["refused"].startswith("takes a void pointer with no length")


@pytest.mark.parametrize("parameters, reason", [
    ("struct opaque *o", "no definition"), ("struct has_opaque *h", None), ("struct unknown_size *u", "not an integer"), ("struct two_arrays *t", "more than 256 input values"),
    ("pair_t *p, struct two_arrays *t", "more than 256 input values"), ("int (*cb)(int)", "function pointer"), ("const char *fmt, ...", "variable arguments"),
    ("size_t_unknown_t v", "no definition"),
])
def test_what_an_object_cannot_be_built_from_is_refused_by_name(parameters, reason):
    plan = plan_of(parameters)
    assert ("refused" not in plan) if reason is None else reason in plan["refused"], plan


def test_a_pointer_to_a_type_with_no_definition_is_null_inside_a_struct_and_refused_as_a_parameter():
    plan = plan_of("struct has_opaque *h")
    assert plan["setup"] == lines(*heap("struct has_opaque", "h", True), "dawnr_h->v = h_v;") and "h.o is NULL" in plan["guesses"]


def test_an_array_size_may_be_a_constant_expression_of_integers():
    plan = plan_of("struct constant_size *c")
    assert [item["name"] for item in plan["inputs"]] == ["c_a", "c_b"] and plan["inputs"][0]["array"] == {"min": 5, "max": 5}
    assert scaffold.array_size("2 + 3") == 5 and scaffold.array_size("(1 << 4) - 0x10 + 3u") == 3 and scaffold.array_size("7 / 2") == 3
    for text in ("N", "sizeof(int)", "1 / 0", "", "2 ** 3", "__import__('os')"):
        assert scaffold.array_size(text) is None, text


def test_an_input_name_never_meets_another_input_or_a_name_derived_from_one():
    types = scaffold.Types(scaffold.split_items("struct s { char *p; int len; int p_len; };\n"))
    plan = scaffold.plan_inputs("struct s *v, int v_p", types, 4)
    names = [item["name"] for item in plan["inputs"]]
    derived = [name for item in plan["inputs"] for name in ([item["name"] + "_len"] if "array" in item or "string" in item else [])]
    assert len(set(names + derived)) == len(names + derived)


def test_a_parameter_pointing_at_a_struct_is_one_object_whatever_follows_it():
    plan = plan_of("pair_t *n, size_t count")
    assert [item["name"] for item in plan["inputs"]] == ["n_left", "n_right", "count"] and plan["arguments"] == ["dawnr_n", "count"]


@needs_gcc
def test_what_a_draft_builds_is_returned_and_runs_before_the_call(tmp_path):
    unit = scaffold.analyse(AGG + "int get(struct node *n, int k)\n{\n\treturn n->value + k;\n}\n")
    result = scaffold.draft(unit, "get", tmp_path / "case", "x.c")
    assert result["built"] == ["n"] and "n.next.next is NULL" in result["guesses"]
    case = cases.load(tmp_path / "case")
    assert case["harness"].index("dawnr_n->value = n_value;") < case["harness"].index("(void)get(dawnr_n, k);")
    assert [item["name"] for item in case["inputs"]] == ["n_next_value", "n_value", "k"]
    assert scaffold.draft(unit, "get", tmp_path / "again", "x.c")["built"] == ["n"]
    assert scaffold.draft(scaffold.analyse("int f(int a)\n{\n\treturn a;\n}\n"), "f", tmp_path / "plain", "x.c")["built"] == []


@needs_gcc
def test_the_declared_assumptions_match_the_harness_when_pointer_members_share_a_length(tmp_path):
    unit = scaffold.analyse(AGG + "int both(struct shared *s)\n{\n\treturn s->a[0] + s->b[0];\n}\n")
    assert "refused" not in scaffold.draft(unit, "both", tmp_path / "case", "x.c")
    assert cases.load(tmp_path / "case")["assumptions"] == 2, "the one that equates the lengths and the one that says the object was allocated"


def test_a_failure_in_a_function_with_a_built_parameter_is_doubted_when_nothing_stronger_is_known():
    row = {"unsized_strings": [], "single_elements": [], "built": ["db", "ctx"]}
    assert scaffold.doubt(row, [witness_of("memory_error", "READ")]) == "a guess about what db, ctx holds"
    assert scaffold.doubt(row, [witness_of("undefined_behavior")]) is None, "only a memory failure"
    assert "one element" in scaffold.doubt({**row, "single_elements": ["out"]}, [witness_of("memory_error", "READ")])
    assert scaffold.doubt({"unsized_strings": [], "single_elements": []}, [witness_of("memory_error", "READ")]) is None


def test_a_typedef_of_a_struct_with_pointers_and_arrays_still_names_its_body():
    types = scaffold.Types(scaffold.split_items("typedef struct { char *name; int v[2]; } rec_t, *rec_p;\ntypedef struct S { int *a; } s_t;\ntypedef s_t s2_t;\n"))
    assert types.find_aggregate("rec_t")[0] == "struct" and types.find_aggregate("s_t")[1] == "S" and types.find_aggregate("s2_t")[0] == "struct"
    assert types.find_aggregate("struct S")[0] == "struct" and types.find_aggregate("struct missing") is None and types.find_aggregate("int") is None
    assert types.kind("rec_t") == "aggregate"


@needs_gcc
def test_a_struct_found_only_in_a_system_header_has_no_definition_to_build_from(tmp_path):
    source = tmp_path / "x.c"
    source.write_text("#include <stdio.h>\n#include <time.h>\nint year(struct tm *t)\n{\n\treturn t->tm_year;\n}\nint put(FILE *f)\n{\n\treturn f != 0;\n}\n")
    unit = scaffold.load_unit(source, [], [])
    assert "no definition" in scaffold.draft(unit, "year", tmp_path / "a", "x.c")["refused"]
    assert "no definition" in scaffold.draft(unit, "put", tmp_path / "b", "x.c")["refused"]


# The gate, end to end.
SEGMENTS = """#include <stddef.h>
struct vec { int *items; size_t len; };
/* writes one past the end: i <= len */
void clear_all(struct vec *v)
{
    for (size_t i = 0; i <= v->len; i++) v->items[i] = 0;
}
void clear_right(struct vec *v)
{
    for (size_t i = 0; i < v->len; i++) v->items[i] = 0;
}
struct node { struct node *next; int value; };
int total(struct node *p)
{
    int t = 0;
    for (struct node *n = p->next; n; n = n->next) t += n->value < 0;
    return t + (p->value < 0);
}
"""


@real
@needs_gcc
def test_a_struct_pointer_function_with_a_real_overrun_ends_with_a_native_witness(tmp_path):
    source = tmp_path / "vec.c"
    source.write_text(SEGMENTS)
    report = scaffold.scan(source, scan_args(tmp_path / "scan"))
    rows = {row["function"]: row for row in report["rows"]}
    assert report["drafted"] == 3 and rows["clear_all"]["verdict"] == "counterexample" and "memory_error" in rows["clear_all"]["witness_statuses"], json.dumps(rows["clear_all"])[:600]
    assert rows["clear_all"]["candidate"] and rows["clear_all"]["built"] == ["v"] and "a guess about what v holds" in rows["clear_all"]["doubt"]
    assert rows["clear_all"]["witness"]["v_items"]["length"] <= 4 and len(rows["clear_all"]["witness"]["v_items"]["elements"]) == rows["clear_all"]["witness"]["v_items"]["length"]


@real
@needs_gcc
def test_a_sample_length_of_zero_samples_the_short_draft_as_before(tmp_path):
    source = tmp_path / "long.c"
    source.write_text(LONG)
    report = scaffold.scan(source, scan_args(tmp_path / "scan", sample=4000, sample_length=0))
    rows = {row["function"]: row for row in report["rows"]}
    assert not rows["fill"]["candidate"] and not rows["mode"]["candidate"]
    assert all(row["sample_length"] == 4 for row in report["rows"]) and not (tmp_path / "scan" / "fill-long").exists()


def test_a_sample_length_beyond_what_a_case_can_hold_is_refused(tmp_path, capsys):
    for length in ("-1", str(cases.MAX_ELEMENTS + 1)):
        with pytest.raises(SystemExit):
            scaffold.main([str(tmp_path / "a.c"), "--scan", "--sample-length", length, "--out", str(tmp_path / "out")])
        assert f"--sample-length is from 0 to {cases.MAX_ELEMENTS}" in capsys.readouterr().err


@real
@needs_gcc
def test_a_real_fault_in_a_linked_callee_is_confirmed_natively_through_the_linked_file(tmp_path):
    util = '#include "util.h"\nint clamp(int a)\n{\n\tint table[4] = {0, 1, 2, 3};\n\treturn table[a & 7];\n}\n'
    report, _ = scan_project(tmp_path, {"util.h": HEADER, "util.c": util, "main.c": MAIN})
    row = report["rows"][0]
    assert row["verdict"] == "counterexample" and row["witness_statuses"] == ["undefined_behavior"] and row["candidate"], row
    assert [item["path"] for item in row["linked"]] == ["util.c"]


@real
@needs_gcc
def test_the_correct_twin_and_a_list_walk_over_built_objects_end_complete(tmp_path):
    source = tmp_path / "vec.c"
    source.write_text(SEGMENTS)
    report = scaffold.scan(source, scan_args(tmp_path / "scan"))
    rows = {row["function"]: row for row in report["rows"]}
    assert rows["clear_right"]["verdict"] == "complete" and not rows["clear_right"]["candidate"], json.dumps(rows["clear_right"])[:600]
    assert rows["total"]["verdict"] == "complete" and not rows["total"]["candidate"], json.dumps(rows["total"])[:600]


@real
@needs_gcc
def test_a_callee_that_stays_undefined_is_incomplete_and_the_other_paths_still_run(tmp_path):
    main = '#include "util.h"\nint pick(int a)\n{\n\treturn a % 4 == 1 ? missing(a) : a;\n}\n'
    report, _ = scan_project(tmp_path, {"util.h": HEADER, "util.c": UTIL, "main.c": main})
    row = report["rows"][0]
    assert row["verdict"] == "incomplete" and "missing" in row["reason"] and row["linked"] == [] and row["undefined"] == ["missing"]
    assert row["sample"]["status"] == "reached_no_body" and row["sample"]["reached_the_end"] > 0 and not row["candidate"]
    assert cases.load(tmp_path / "scan" / "pick")["linked"] == []


@real
@needs_gcc
def test_two_definitions_of_one_name_drop_the_linked_file_and_the_row_says_why(tmp_path):
    util = '#include "util.h"\nint shared(void)\n{\n\treturn 1;\n}\nint clamp(int a)\n{\n\treturn (a & 3) + shared();\n}\n'
    main = '#include "util.h"\nint shared(void)\n{\n\treturn 7;\n}\nint pick(int a)\n{\n\treturn clamp(a) + shared();\n}\n'
    report, _ = scan_project(tmp_path, {"util.h": HEADER + "int shared(void);\n", "util.c": util, "main.c": main})
    row = next(item for item in report["rows"] if item["function"] == "pick")
    assert row["linked"] == [] and row["undefined"] == ["clamp"] and row["verdict"] == "incomplete"
    assert len(row["link_dropped"]) == 1 and row["link_dropped"][0]["path"] == "util.c" and "shared" in row["link_dropped"][0]["why"]
    assert "multiple definition" in row["link_dropped"][0]["why"]


@real
@needs_gcc
def test_a_linked_file_that_needs_a_data_symbol_defined_elsewhere_is_left_out(tmp_path):
    util = '#include "util.h"\nextern int level;\nint clamp(int a)\n{\n\treturn a & level;\n}\n'
    report, _ = scan_project(tmp_path, {"util.h": HEADER, "util.c": util, "other.c": "int level = 3;\n", "main.c": MAIN})
    row = report["rows"][0]
    assert row["linked"] == [] and row["verdict"] == "incomplete"
    assert row["link_dropped"][0]["path"] == "util.c" and "level" in row["link_dropped"][0]["why"] and "data" in row["link_dropped"][0]["why"]


@needs_gcc
def test_a_linked_file_that_reaches_the_operating_system_is_left_out(tmp_path):
    util = '#include <unistd.h>\n#include "util.h"\nint clamp(int a)\n{\n\tunlink("x");\n\treturn a & 3;\n}\n'
    root = project(tmp_path, {"util.h": HEADER, "util.c": util, "main.c": MAIN})
    unit = scaffold.load_unit(root / "main.c", [str(root)], [])
    found = scaffold.draft(unit, "pick", tmp_path / "case", "main.c", project=scaffold.Project(root, root / "main.c", [str(root)], []))
    assert found["linked"] == [] and "operating system" in found["link_dropped"][0]["why"] and "unlink" in found["link_dropped"][0]["why"]


@needs_gcc
def test_a_linked_file_that_does_not_compile_is_left_out_and_so_is_one_that_does_not_preprocess(tmp_path):
    root = project(tmp_path, {"util.h": HEADER, "util.c": '#include "util.h"\nint clamp(int a)\n{\n\treturn a & unknown_name;\n}\n',
                              "alt.c": '#include "no_such_header.h"\nint clamp(int a)\n{\n\treturn a;\n}\n', "main.c": MAIN})
    unit = scaffold.load_unit(root / "main.c", [str(root)], [])
    found = scaffold.draft(unit, "pick", tmp_path / "case", "main.c", project=scaffold.Project(root, root / "main.c", [str(root)], []))
    assert found["linked"] == [] and found["undefined"] == ["clamp"]
    assert [item["path"] for item in found["link_dropped"]] == ["util.c"] and "does not compile" in found["link_dropped"][0]["why"]


@real
@needs_gcc
def test_a_callee_of_a_linked_callee_is_linked_to_depth_two_and_no_further(tmp_path):
    files = {"h.h": "int one(int);\nint two(int);\nint three(int);\n", "one.c": '#include "h.h"\nint one(int a)\n{\n\treturn two(a & 15);\n}\n',
             "two.c": '#include "h.h"\nint two(int a)\n{\n\treturn three(a) + 1;\n}\n', "three.c": '#include "h.h"\nint three(int a)\n{\n\treturn a;\n}\n',
             "main.c": '#include "h.h"\nint pick(int a)\n{\n\treturn one(a);\n}\n'}
    report, _ = scan_project(tmp_path, files)
    row = report["rows"][0]
    assert [item["path"] for item in row["linked"]] == ["one.c", "two.c"] and row["undefined"] == ["three"] and row["verdict"] == "incomplete"


@real
@needs_gcc
def test_a_callee_whose_own_callee_is_in_the_same_file_links_that_file_once(tmp_path):
    files = {"h.h": "int one(int);\nint two(int);\n", "one.c": '#include "h.h"\nint one(int a)\n{\n\treturn two(a & 15);\n}\nint two(int a)\n{\n\treturn a + 1;\n}\n',
             "main.c": '#include "h.h"\nint pick(int a)\n{\n\treturn one(a) + two(a & 3);\n}\n'}
    report, _ = scan_project(tmp_path, files)
    row = report["rows"][0]
    assert row["linked"] == [{"path": "one.c", "functions": ["one", "two"]}] and row["verdict"] == "complete", row["reason"]


@needs_gcc
def test_at_most_six_files_are_linked_and_the_rest_stay_undefined(tmp_path, monkeypatch):
    names = [f"f{index}" for index in range(8)]
    files = {"h.h": "".join(f"int {name}(int);\n" for name in names), "main.c": '#include "h.h"\nint pick(int a)\n{\n\treturn ' + " + ".join(f"{name}(a)" for name in names) + ';\n}\n'}
    files.update({f"{name}.c": f'#include "h.h"\nint {name}(int a)\n{{\n\treturn a;\n}}\n' for name in names})
    root = project(tmp_path, files)
    unit = scaffold.load_unit(root / "main.c", [str(root)], [])
    found = scaffold.draft(unit, "pick", tmp_path / "case", "main.c", project=scaffold.Project(root, root / "main.c", [str(root)], []))
    assert len(found["linked"]) == scaffold.MAX_LINKED == 6 and found["undefined"] == names[6:]


@needs_gcc
def test_the_files_searched_are_only_those_that_define_the_name_and_not_the_same_file_or_a_static(tmp_path, monkeypatch):
    files = {"h.h": HEADER, "main.c": MAIN, "caller.c": '#include "util.h"\nint other(int a)\n{\n\treturn clamp(a);\n}\n'.replace("util.h", "h.h"),
             "static.c": '#include "h.h"\nstatic int clamp(int a)\n{\n\treturn a;\n}\n', "tests/clamp_test.c": '#include "h.h"\nint clamp(int a)\n{\n\treturn 5;\n}\n',
             "real/util.c": UTIL.replace("util.h", "h.h")}
    root = project(tmp_path, files)
    loaded = []
    original = scaffold.load_unit
    monkeypatch.setattr(scaffold, "load_unit", lambda path, *rest, **more: loaded.append(Path(path).name) or original(path, *rest, **more))
    found = scaffold.Project(root, root / "main.c", [str(root)], [])
    assert found.candidates("clamp") == [root / "static.c", root / "real" / "util.c"]
    path, _ = found.definition("clamp")
    assert path == root / "real" / "util.c" and loaded == ["static.c", "util.c"]
    assert found.definition("no_such_function") is None


@needs_gcc
def test_a_linked_file_the_gate_refuses_is_left_out_with_the_gates_reason(tmp_path):
    """Its types stand in the trusted part, as in a draft's prelude; the text of its functions is judged as the function under test is."""
    util = '#include "util.h"\ntypedef enum { LOW, HIGH } level_t;\nstatic level_t level(int a)\n{\n\treturn a > 9 ? HIGH : LOW;\n}\nint clamp(int a)\n{\n\treturn level(a) == HIGH ? 9 : a;\n}\n'
    for index, (text, reason) in enumerate([(util, None), (util.replace("static level_t level", "__attribute__((constructor)) static level_t level"), "constructor"),
                                            (util.replace("typedef", 'int say(void) __asm__("dprintf");\ntypedef'), "asm")]):
        root = project(tmp_path / str(index), {"util.h": HEADER, "util.c": text, "main.c": MAIN})
        unit = scaffold.load_unit(root / "main.c", [str(root)], [])
        found = scaffold.draft(unit, "pick", tmp_path / f"case{index}", "main.c", project=scaffold.Project(root, root / "main.c", [str(root)], []))
        if reason is None:
            assert [item["path"] for item in found["linked"]] == ["util.c"], found
        else:
            assert found["linked"] == [] and "the gate refuses its text" in found["link_dropped"][0]["why"] and reason in found["link_dropped"][0]["why"], found


def test_the_types_of_a_file_come_back_from_the_confined_job_as_they_went():
    state = json.loads(json.dumps(AGG_TYPES.state()))
    back = scaffold.Types.restored(state)
    assert vars(back) == vars(AGG_TYPES)


def test_a_linked_file_puts_its_functions_and_objects_after_its_types():
    unit = scaffold.analyse(UNIT)
    text, prelude_end, _ = scaffold.file_text(unit, {"top"})
    head, body = "".join(text.splitlines(keepends=True)[:prelude_end]), "".join(text.splitlines(keepends=True)[prelude_end:])
    assert "struct node {" in head and "enum color" in head and "static int helper" not in head and "counter;" not in head
    assert body.startswith("static const int table[3]") and "int top(int a)" in body and "unused_helper" not in body


def test_a_type_with_no_plain_name_never_puts_its_text_in_the_harness():
    types = scaffold.Types(scaffold.split_items("typedef enum { ONE = sizeof(int) } *one_p;\nstruct holder { one_p link; };\n"))
    for parameters in ("one_p p", "one_p *p", "struct holder *h"):
        plan = scaffold.plan_inputs(parameters, types, 4)
        assert "refused" in plan or "ONE" not in plan["setup"] + "".join(plan["arguments"]) + json.dumps(plan["inputs"]), plan


def test_a_project_root_that_is_not_a_directory_is_refused(tmp_path):
    with pytest.raises(SystemExit):
        scaffold.main([str(tmp_path / "x.c"), "--function", "f", "--project-root", str(tmp_path / "nowhere"), "--out", str(tmp_path / "out")])


@real
@needs_gcc
def test_a_by_value_struct_and_a_slot_go_through_the_gate(tmp_path):
    source = tmp_path / "byvalue.c"
    source.write_text("typedef struct { int lo; int hi; } range_t;\nstruct node { struct node *next; int value; };\n"
                      "int span(range_t r)\n{\n\treturn r.hi < r.lo ? 0 : 1;\n}\nint first(struct node **slot)\n{\n\treturn (*slot)->value;\n}\n")
    report = scaffold.scan(source, scan_args(tmp_path / "scan"))
    rows = {row["function"]: row for row in report["rows"]}
    assert rows["span"]["verdict"] == "complete" and rows["first"]["verdict"] == "complete", json.dumps(rows)[:800]


SCANBENCH = Path.home() / "src/dawnr-review/scanbench"
PLANS = Path.home() / "src/oss-campaign/lab/plans"


def plan_values(plan):
    script = f'REPO="" REF="" FILES="" INCLUDES="" DEFINES="" MACHINE="LP64"; . "{PLANS / plan}"; printf "%s\\n" "$FILES" "$INCLUDES" "$DEFINES" "$MACHINE"'
    done = cases.native.run_process(["bash", "-c", script], Path("/"), 30)
    files, includes, defines, machine = done["stdout"].split("\n")[:4]
    return files.split(), includes.split(), defines.split(), machine


@needs_gcc
@pytest.mark.skipif(not (SCANBENCH / "src/cronie-1").is_dir(), reason="the scan benchmark's clones are not here")
@pytest.mark.parametrize("plan, count", [("cronie-1", 3), ("json-c-1", 3), ("libcoap-1", 3), ("rsync-1", 2)])
def test_every_case_drafted_from_real_files_loads_and_compiles(tmp_path, plan, count):
    """The gate may refuse a function's own text for a name or a type it uses. Any other refusal means that the draft cut the text wrong, and
    whatever the gate takes has to compile as it gives it to the compiler."""
    if not (SCANBENCH / "src" / plan).is_dir():
        pytest.skip("the clone is not here")
    patterns, includes, defines, machine = plan_values(plan)
    clone, root = (SCANBENCH / "src" / plan).resolve(), tmp_path / "clone"
    # A tree that autotools prepared has links into /usr/share, and the confined job takes no tree with a link that leaves it.
    shutil.copytree(clone, root, symlinks=True, ignore=lambda folder, names: [name for name in names if name == ".git" or (
        (Path(folder) / name).is_symlink() and not (Path(folder) / name).resolve().is_relative_to(clone))])
    paths = [path for pattern in patterns for path in sorted(root.glob(pattern))][:count]
    built, refused = 0, []
    for path in paths:
        unit = scaffold.load_unit(path, [str(root / item) for item in includes], defines, "gcc", machine)
        for name in [name for name in unit["functions"] if name in unit["own"]]:
            case_root = tmp_path / f"{path.stem}-{name}"
            result = scaffold.draft(unit, name, case_root, path.name, machine)
            if "refused" in result:
                continue
            case = cases.load(case_root)
            if result["built"]:
                try:
                    _, _, parts = cases.build_unit(case, "original", case_root)
                except ValueError as error:
                    assert str(error).startswith(("candidate uses ", "candidate takes the type ")), f"{path.name}:{name}: {error}"
                    refused.append(name)
                    continue
                built += 1
                (case_root / "syntax.i").write_text(parts["native_unit"])
                done = cases.native_run.tool(["gcc", "-fsyntax-only", "-w", "-std=gnu11", "syntax.i"], case_root, 120)
                assert done["exit"] == 0, f"{path.name}:{name}: {done['stderr'][:600]}"
    assert built or not paths, refused


def test_an_atomic_member_and_a_name_in_parentheses_are_read_as_what_they_declare():
    types = scaffold.Types(scaffold.split_items("typedef unsigned char bitstr_t;\nstruct s { _Atomic(char *) mount; _Atomic int refs; bitstr_t (minute)[(((((59 - 0 + 1)) - 1)) >> 3) + 1]; };\n"))
    plan = scaffold.plan_inputs("struct s *p", types, 4)
    assert plan["inputs"] == [{"name": "p_mount", "type": "char", "string": {"max": 4}}, {"name": "p_refs", "type": "int"}, {"name": "p_minute", "type": "bitstr_t", "string": {"max": 4}}]
    assert "dawnr_p->mount = (char *)p_mount;" in plan["setup"] and "dawnr_p->refs = p_refs;" in plan["setup"] and "if (p_minute_len > 3) dawnr_p->minute[3] = p_minute_e3;" in plan["setup"]


def test_an_array_size_may_name_an_enumerator():
    types = scaffold.Types(scaffold.split_items("enum { FIRST, SECOND = 5, THIRD };\nenum layers { LAST = THIRD + 1 };\nstruct t { int a[THIRD]; int b[FIRST + 2]; int c[LAST]; int d[UNKNOWN]; };\nstruct u { int a[THIRD]; int b[LAST]; };\n"))
    assert types.constants == {"FIRST": 0, "SECOND": 5, "THIRD": 6, "LAST": 7}
    assert scaffold.plan_inputs("struct t *p", types, 4)["refused"].startswith("an array size that is not an integer (p.d[UNKNOWN])")
    plan = scaffold.plan_inputs("struct u *p", types, 4)
    assert [item["array"] for item in plan["inputs"]] == [{"min": 6, "max": 6}, {"min": 7, "max": 7}]


def test_a_typedef_of_a_pointer_is_a_pointer_in_a_parameter_and_in_a_member():
    types = scaffold.Types(scaffold.split_items("typedef struct tagged { int a; } tagged_t, *tagged_p;\ntypedef struct S { int v; } *s_p;\ntypedef const char *cstr_t;\ntypedef int vec_t[3];\nstruct holder { tagged_p link; cstr_t name; vec_t vec; };\n"))
    assert scaffold.plan_inputs("tagged_p t", types, 4)["setup"] == lines(*heap("struct tagged", "t", True), "dawnr_t->a = t_a;")
    plan = scaffold.plan_inputs("s_p s, cstr_t text", types, 4)
    assert plan["arguments"] == ["dawnr_s", "(char *)text"] and plan["inputs"][0] == {"name": "s_v", "type": "int"}
    holder = scaffold.plan_inputs("struct holder *h", types, 4)
    assert "dawnr_h->link = dawnr_h_link;" in holder["setup"] and "dawnr_h->name = (char *)h_name;" in holder["setup"]
    assert "h.vec is left zero" in holder["guesses"], "an array typedef is not a pointer"


def test_a_sampler_failure_with_no_reset_carries_a_doubt():
    row = {"sample": {"status": "sanitizer_report", "report": "AddressSanitizer: heap-buffer-overflow", "access": "READ", "reset_bytes": 0}, "witness_statuses": []}
    assert "write the program's state back" in scaffold.doubt(row, [])
    row["sample"]["reset_bytes"] = 4096
    assert scaffold.doubt(row, []) is None


def test_a_body_linked_from_one_of_two_files_that_define_the_name_carries_a_doubt():
    row = {"link_ambiguous": {"uv__strdup": ["src/win/util.c"]}, "sample": {"status": "sanitizer_report", "report": "AddressSanitizer: heap-buffer-overflow", "access": "READ", "reset_bytes": 4096}}
    text = scaffold.doubt(row, [])
    assert text and "uv__strdup is also defined in src/win/util.c" in text


@needs_gcc
def test_a_project_names_the_other_files_that_define_a_linked_function(tmp_path):
    files = {"util.h": "int clamp(int a);\n", "a/util.c": '#include "util.h"\nint clamp(int a)\n{\n\treturn a < 0 ? 0 : a;\n}\n', "b/util.c": '#include "util.h"\nint clamp(int a)\n{\n\treturn a;\n}\n',
             "main.c": '#include "util.h"\nint pick(int a)\n{\n\treturn clamp(a) + 1;\n}\n'}
    root = project(tmp_path, files)
    proj = scaffold.Project(root, root / "main.c", [str(root)], [], "gcc", "LP64")
    found = proj.definition("clamp")
    assert found is not None
    chosen = proj.relative(found[0])
    assert chosen in ("a/util.c", "b/util.c")
    assert proj.also == {"clamp": [({"a/util.c", "b/util.c"} - {chosen}).pop()]}


@real
@needs_gcc
def test_a_scan_row_names_the_other_file_that_defines_a_linked_callee(tmp_path):
    files = {"plat.h": "int plat_len(const char *s);\n",
             "main.c": '#include "plat.h"\nint use(const char *s)\n{\n\tchar buf[8];\n\tint n = plat_len(s);\n\tbuf[n] = 0;\n\treturn buf[0];\n}\n',
             "win/p.c": '#include <string.h>\n#include "../plat.h"\nint plat_len(const char *s)\n{\n\treturn (int)strlen(s);\n}\n',
             "posix/p.c": '#include "../plat.h"\nint plat_len(const char *s)\n{\n\t(void)s;\n\treturn 3;\n}\n'}
    root = project(tmp_path, files)
    report = scaffold.scan(root / "main.c", scan_args(tmp_path / "out", include=[str(root)], project_root=root))
    row = next(row for row in report["rows"] if row["function"] == "use")
    assert list(row["link_ambiguous"]) == ["plat_len"] and len(row["link_ambiguous"]["plat_len"]) == 1


@real
@needs_gcc
def test_a_word_inside_the_function_under_test_is_kept_when_the_file_has_more_than_64_literals(tmp_path):
    messages = ", ".join(f'"message number {i}"' for i in range(70))
    source = tmp_path / "g.c"
    source.write_text('#include <string.h>\nstatic const char *msgs[] = {' + messages + '};\nint mode(const char *s)\n{\n\tvolatile char buf[4];\n\tbuf[0] = 0;\n\tif (strcmp(s, "enable") == 0)\n\t\tbuf[5] = 1;\n\treturn buf[0] + (int)strlen(msgs[s[0] & 7]);\n}\n')
    report = scaffold.scan(source, scan_args(tmp_path / "out"))
    assert [row["function"] for row in report["candidates"]] == ["mode"]


@needs_gcc
def test_a_compile_that_times_out_refuses_one_function_and_not_the_scan(tmp_path, monkeypatch):
    source = tmp_path / "a.c"
    source.write_text("int one(int a)\n{\n\treturn a + 1;\n}\n")
    def hang(*args, **kwargs):
        raise subprocess.TimeoutExpired("gcc", 1)
    monkeypatch.setattr(scaffold, "draft", hang)
    report = scaffold.scan(source, scan_args(tmp_path / "out"))
    assert report["drafted"] == 0 and "could not draft: TimeoutExpired" in report["refused"][0]["refused"]


@needs_gcc
def test_a_function_that_calls_nothing_costs_no_trial_compile(tmp_path, monkeypatch):
    root = project(tmp_path, {"main.c": "int one(int a)\n{\n\treturn a + 1;\n}\n"})
    def never(*args, **kwargs):
        raise AssertionError("compiled")
    monkeypatch.setattr(scaffold, "compile_trial", never)
    report = scaffold.scan(root / "main.c", scan_args(tmp_path / "out", include=[str(root)], project_root=root, sample=0))
    assert report["drafted"] == 1


def test_a_memory_failure_with_an_empty_array_in_the_witness_carries_a_doubt():
    row = {"witness": {"str": {"length": 1, "elements": ["30"]}, "val": {"length": 0}},
           "sample": {"status": "sanitizer_report", "report": "AddressSanitizer: use-after-poison", "access": "WRITE", "reset_bytes": 4096}}
    text = scaffold.doubt(row, [])
    assert text and "val" in text and "empty" in text


def test_a_sampler_error_is_the_result_of_one_function_and_not_the_end_of_the_scan(tmp_path, monkeypatch):
    receipt = {"verdict": "complete", "reason": "every property holds", "scope": {"candidate_sha256": "a"}}
    monkeypatch.setattr(cases, "check", lambda *args: receipt)
    def broken(*args, **kwargs):
        raise json.JSONDecodeError("Expecting value", '{"UID": ', 8)
    monkeypatch.setattr(scaffold.sampler, "sample", broken)
    row = scaffold.scan_one({"function": "f", "case": str(tmp_path / "f")}, scan_args(tmp_path / "out"))
    assert row["verdict"] == "complete" and not row["candidate"] and row["sample"]["status"] == "sampler_error" and "Expecting value" in row["sample"]["reason"]


def test_a_long_draft_that_holds_another_text_than_the_gate_checked_is_no_result(tmp_path, monkeypatch):
    monkeypatch.setattr(cases, "check", lambda *args: {"verdict": "complete", "reason": "", "scope": {"candidate_sha256": "a"}})
    seen = []
    def sampled(root, *args, checked=None, **kwargs):
        seen.append(checked)
        return {"status": "no_failure", "candidate_sha256": "b" if root.name.endswith("-long") else "a"}
    monkeypatch.setattr(scaffold.sampler, "sample", sampled)
    entry = {"function": "f", "case": str(tmp_path / "f")}
    assert scaffold.scan_one(entry, scan_args(tmp_path / "out"))["sample"]["status"] == "no_failure"
    assert scaffold.scan_one({**entry, "sample_case": str(tmp_path / "f-long")}, scan_args(tmp_path / "out"))["sample"]["status"] == "sampler_error"
    assert seen == [tmp_path / "f-gate", None], "the short draft reuses the bytes the gate froze"


@pytest.mark.parametrize("message, passes", [("candidate defines a function that is not one of the case's items: two", False), ("candidate does not end at the end of a declaration", False),
                                             ("candidate uses a name that is not allowed: x", True), ("candidate takes the type of y", True)])
def test_the_real_files_test_fails_when_a_draft_cuts_the_text_wrong(tmp_path, monkeypatch, message, passes):
    clones = tmp_path / "bench"
    (clones / "src/plan").mkdir(parents=True)
    (clones / "src/plan/a.c").write_text("")
    monkeypatch.setitem(globals(), "SCANBENCH", clones)
    monkeypatch.setitem(globals(), "plan_values", lambda plan: (["*.c"], [], [], "LP64"))
    monkeypatch.setattr(scaffold, "load_unit", lambda *args: {"functions": {"one": 0, "two": 1}, "own": {"one", "two"}})

    def draft(unit, name, root, *rest):
        root.mkdir()
        return {"function": name, "built": ["p"]}

    def build(case, variant, root):
        if root.name.endswith("-one"):
            raise ValueError(message)
        return "", {}, {"native_unit": ""}
    monkeypatch.setattr(scaffold, "draft", draft)
    monkeypatch.setattr(cases, "load", lambda root: {})
    monkeypatch.setattr(cases, "build_unit", build)
    monkeypatch.setattr(cases.native_run, "tool", lambda *args, **kwargs: {"exit": 0, "stderr": ""})
    if passes:
        test_every_case_drafted_from_real_files_loads_and_compiles(tmp_path, "plan", 1)
    else:
        with pytest.raises(AssertionError, match="candidate"):
            test_every_case_drafted_from_real_files_loads_and_compiles(tmp_path, "plan", 1)


# The four forms of issue 79: ordinary C where CBMC and GCC differ, and a harness that states CBMC's answer. Each: the source, its items as
# (name, line, kind), the prelude and the harness.
SPLIT_FORMS = {
    "evaluation_order": ("static int g;\nstatic int s(void) { g = 1; return 0; }\nint f(int x) { g = 0; return 100 - (g * 100 + s()) + x * 0; }\n",
                         [("g", 1, "declaration"), ("s", 2, "function"), ("f", 3, "function")], "", "f(x) == 0"),
    "library_model": ('int f(int x) { return (int)strtol("12", 0, 2) + x * 0; }\n', [("f", 1, "function")], "#include <stdlib.h>\n", "f(x) == 4"),
    "prelude_enum": ("int f(int x) { mode m = (mode)x; return m < 0; }\n", [("f", 1, "function")], "typedef enum { OFF, ON } mode;\n", "f(x) == (x < 0)"),
    "never_returns": ("int f(int x) { if (x == 7) { sleep(1000000); } return 0; }\n", [("f", 1, "function")], "#include <unistd.h>\n", "f(x) == 0"),
}


def split_case(root, form):
    source, items, prelude, claim = SPLIT_FORMS[form]
    root.mkdir()
    (root / "original.c").write_bytes(source.encode())
    entry = {"file": "original.c", "sha256": cases.native.digest(source), "revision": "synthetic", "definitions": [{"name": name, "line": line, "end_line": line, "kind": kind} for name, line, kind in items]}
    case = {"format": cases.FORMAT, "id": form, "repository": "example/synthetic", "path": "x.c", "machine": "LP64", "sources": {"original": entry}, "inputs": [{"name": "x", "type": "int"}],
            "prelude": prelude, "harness": f'    __CPROVER_assert({claim}, "f.value");\n', "assertions": ["f.value"], "assumptions": 0, "loops": 0}
    (root / "case.json").write_text(json.dumps(case))
    return root


@real
@pytest.mark.parametrize("form, status", [("evaluation_order", "failed_assertions"), ("library_model", "failed_assertions"), ("never_returns", "timeout")])
def test_a_complete_that_the_native_run_contradicts_is_a_disagreement_and_no_verdict(tmp_path, form, status):
    row = scaffold.scan_one({"function": "f", "case": str(split_case(tmp_path / "case", form))}, scan_args(tmp_path / "out", timeout=8))
    assert row["checker_verdict"] == "complete" and row["sample"]["status"] == status, json.dumps(row)[:600]
    assert row["verdict"] == "disagreement" and row["reason"] and "succeeded" in row["checker_reason"]


def test_only_the_unit_that_was_checked_can_contradict_its_receipt(tmp_path, monkeypatch):
    monkeypatch.setattr(cases, "check", lambda *args: {"verdict": "complete", "reason": "ok", "scope": {"candidate_sha256": "a", "unit_sha256": "short"}})
    results = {"f-long": {"status": "sanitizer_report", "report": "AddressSanitizer: heap-buffer-overflow", "candidate_sha256": "a", "unit_sha256": "long"}}
    monkeypatch.setattr(scaffold.sampler, "sample", lambda root, *args, **kwargs: results[root.name])
    entry = {"function": "f", "case": str(tmp_path / "f"), "sample_case": str(tmp_path / "f-long")}
    results["f"] = {"status": "no_failure", "candidate_sha256": "a", "unit_sha256": "short"}
    row = scaffold.scan_one(entry, scan_args(tmp_path / "out"))
    assert row["verdict"] == "complete" and row["candidate"] and row["sample_short"]["status"] == "no_failure"    # it fails past the bound the receipt states
    results["f"] = {**results["f-long"], "unit_sha256": "short"}
    row = scaffold.scan_one(entry, scan_args(tmp_path / "out"))
    assert row["verdict"] == "disagreement" and row["checker_verdict"] == "complete" and row["candidate"] and row["sample"]["status"] == "sanitizer_report"
    del results["f"]                                                                                              # the same unit under both names: no second run
    results["f-long"]["unit_sha256"] = "short"
    assert scaffold.scan_one(entry, scan_args(tmp_path / "out"))["verdict"] == "disagreement"


@pytest.mark.parametrize("verdict", ["counterexample", "incomplete", "timeout", "vacuous"])
def test_a_receipt_that_is_not_complete_keeps_its_word(tmp_path, monkeypatch, verdict):
    monkeypatch.setattr(cases, "check", lambda *args: {"verdict": verdict, "reason": "", "scope": {"candidate_sha256": "a"}})
    monkeypatch.setattr(scaffold.sampler, "sample", lambda *args, **kwargs: {"status": "failed_assertions", "candidate_sha256": "a"})
    row = scaffold.scan_one({"function": "f", "case": str(tmp_path / "f")}, scan_args(tmp_path / "out"))
    assert row["verdict"] == verdict and "checker_verdict" not in row


def test_a_scan_counts_a_disagreement_apart_from_complete(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(scaffold, "load_unit", lambda *args: {"functions": {"f": 0, "g": 1}, "own": {"f", "g"}})
    monkeypatch.setattr(scaffold, "draft", lambda unit, name, root, *rest, **named: {"function": name, "case": str(root)})
    monkeypatch.setattr(scaffold, "scan_one", lambda entry, args: {**entry, "candidate": False, "verdict": "disagreement" if entry["function"] == "g" else "complete"})
    (tmp_path / "a.c").write_text("")
    assert scaffold.main([str(tmp_path / "a.c"), "--scan", "--out", str(tmp_path / "out"), "--sample-length", "0"]) == 0
    report, said = json.loads((tmp_path / "out" / "scan.json").read_text()), json.loads(capsys.readouterr().out)
    assert report["verdicts"] == {"complete": 1, "disagreement": 1} == said["verdicts"] and report["disagreements"] == ["g"] == said["disagreements"]


@real
def test_the_enum_form_of_the_prelude_is_computed_as_gcc_computes_it(tmp_path):
    """The fourth form no longer splits the tools: the claim CBMC used to prove is a counterexample, and what GCC computes is complete."""
    wrong = scaffold.scan_one({"function": "f", "case": str(split_case(tmp_path / "wrong", "prelude_enum"))}, scan_args(tmp_path / "out"))
    assert wrong["verdict"] == "counterexample" and wrong["sample"]["status"] == "failed_assertions" and "assertion_failed" in wrong["witness_statuses"]
    root = split_case(tmp_path / "right", "prelude_enum")
    case = json.loads((root / "case.json").read_text())
    (root / "case.json").write_text(json.dumps({**case, "harness": case["harness"].replace("(x < 0)", "0")}))
    right = scaffold.scan_one({"function": "f", "case": str(root)}, scan_args(tmp_path / "out"))
    assert right["verdict"] == "complete" and right["sample"]["status"] == "no_failure"


@real
def test_an_enum_written_out_in_one_linked_file_is_written_out_in_the_other(tmp_path):
    """Only util.c reads the sign. CBMC stops with a conversion error when `shared` holds an enum in one file and an unsigned int in the other."""
    header = "enum level { LOW, MID, HIGH };\nstruct state { enum level at; int n; };\nextern struct state shared;\nint below(enum level v);\n"
    files = {"util.h": header, "util.c": '#include "util.h"\nstruct state shared;\nint below(enum level v)\n{\n\tshared.at = v;\n\treturn v < HIGH;\n}\n',
             "main.c": '#include "util.h"\nint pick(int a)\n{\n\tint r = below((enum level)a);\n\treturn r + (shared.at == MID);\n}\n'}
    report, _ = scan_project(tmp_path, files, sample_length=0)
    row = report["rows"][0]
    assert row["verdict"] == "complete" and row["sample"]["status"] == "no_failure" and row["linked"][0]["path"] == "util.c", json.dumps(row)[:600]
    gate = tmp_path / "scan" / "pick-gate"
    assert "unsigned int at" in (gate / "unit.i").read_text() and "unsigned int at" in (gate / "linked_0.i").read_text() and "enum level at" in (gate / "linked_0.native.i").read_text()
