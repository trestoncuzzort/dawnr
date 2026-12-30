"""Controls for the case-driven native CBMC adapter; optional real-tool runs."""
import argparse
import ast
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import native_case as cases
import native_check as native
import native_fixture_check as fixture_check

PILOT = Path(__file__).resolve().parent / "native_fixtures" / "px4-wrap-bin"


def have_sanitizers() -> bool:
    """The shared readiness probe includes the compiler, sanitizers, sandbox and kernel ceilings."""
    return not native.native_run.unavailable()


NATIVE_REASON = native.native_run.unavailable()
needs_native = pytest.mark.skipif(bool(NATIVE_REASON), reason=NATIVE_REASON or "native execution is ready")


SOURCE = """/* a brace in a comment: { */
static const char *text = "}{";

int clamp_add(int a, int b)
{
	const char open = '{'; (void)open; // a '}' in a comment
	if (a > 0 && b > 2147483647 - a) { return 2147483647; }
	return a + b;
}

#define TWICE(x) \\
	((x) + \\
	 (x))

struct pair {
	int left;
	int right;
};

int count_to(int n)
{
	int i = 0;
	while (i < n) { ++i; }
	return i;
}
"""
FIXED = SOURCE.replace("\treturn a + b;\n", "\tif (a < 0 && b < -2147483647 - 1 - a) { return -2147483647 - 1; }\n\treturn a + b;\n")
HARNESS = """    long long sum = (long long)a + b;
    long long want = sum > 2147483647LL ? 2147483647LL : sum < -2147483648LL ? -2147483648LL : sum;
    int result = clamp_add(a, b);
    __CPROVER_assert(result == want, "clamp.saturates");
"""


def write_case(root: Path, **changes) -> Path:
    root.mkdir()
    (root / "original.c").write_bytes(SOURCE.encode())
    (root / "fixed.c").write_bytes(FIXED.encode())
    case = {"format": cases.FORMAT, "id": "synthetic-clamp-add", "repository": "example/synthetic", "path": "clamp.c", "machine": "LP64",
            "sources": {"original": {"file": "original.c", "sha256": native.digest(SOURCE), "revision": "synthetic",
                                     "definitions": [{"name": "clamp_add", "line": 4, "end_line": 9, "starts_with": "int clamp_add("}]},
                        "fixed": {"file": "fixed.c", "sha256": native.digest(FIXED), "revision": "synthetic",
                                  "definitions": [{"name": "clamp_add", "line": 4, "end_line": 10}]}},
            "inputs": [{"name": "a", "type": "int"}, {"name": "b", "type": "int"}],
            "harness": HARNESS, "assertions": ["clamp.saturates"], "assumptions": 0, "loops": 0}
    case.update(changes)
    (root / "case.json").write_text(json.dumps(case))
    return root


@pytest.mark.skipif(sys.platform != "linux" or shutil.which("gcc") is None, reason="needs GCC's precompiled headers")
def test_the_poisoned_identifiers_are_read_without_leaving_precompiled_headers_behind(tmp_path):
    """The job's folder holds 64 MiB and one precompiled header of a few system includes takes several, so none may stay."""
    (tmp_path / "policy.c").write_text("#include <stdio.h>\n#pragma GCC poison dawnr_forbidden\n")
    names = cases.gcc_poisoned_identifiers(tmp_path / "policy.c", "one", ["gcc", "-std=gnu11"], tmp_path, dict(os.environ, LC_ALL="C"))
    assert "dawnr_forbidden" in names
    assert sorted(path.name for path in tmp_path.iterdir()) == ["one-state.h", "policy.c"]


def test_braces_in_comments_and_literals_do_not_count():
    assert cases.balance(SOURCE.split("\n\n")[0] + "\n")[0] == 0
    depth, low, closed = cases.balance("int f(void) { return '}' + \"{{\"[0]; /* } */ }\n")
    assert (depth, low, len(closed)) == (0, 0, 1)
    with pytest.raises(ValueError, match="unterminated"):
        cases.balance("/* never closed {")


def test_one_whole_item_is_extracted_unchanged():
    lines = SOURCE.split("\n")
    assert cases.extract(SOURCE, {"name": "clamp_add", "line": 4, "end_line": 9}) == "\n".join(lines[3:9]) + "\n"
    assert cases.extract(SOURCE, {"name": "TWICE", "kind": "macro", "line": 11, "end_line": 13}).count("\n") == 3
    assert cases.extract(SOURCE, {"name": "pair", "kind": "declaration", "line": 15, "end_line": 18}).endswith("};\n")
    assert cases.extract(SOURCE, {"name": "clamp_add", "line": 4, "end_line": 10}).endswith("}\n\n")  # a trailing blank line


@pytest.mark.parametrize("entry", [
    {"name": "clamp_add", "line": 4, "end_line": 8},                               # cut before the closing brace
    {"name": "clamp_add", "line": 4, "end_line": 25},                              # runs into the following items
    {"name": "clamp_add", "line": 5, "end_line": 9, "starts_with": "int clamp_add("},  # does not start as declared
    {"name": "count_to", "line": 4, "end_line": 9},                                # names another function
    {"name": "TWICE", "kind": "macro", "line": 11, "end_line": 12},                # continuation cut short
    {"name": "TWICE", "kind": "macro", "line": 12, "end_line": 13},                # not a directive
    {"name": "pair", "kind": "declaration", "line": 15, "end_line": 17},           # cut before the semicolon
    {"name": "clamp_add", "kind": "class", "line": 4, "end_line": 9},              # unknown kind
    {"name": "clamp_add", "line": 0, "end_line": 9},                               # outside the file
    {"name": "clamp_add", "line": 4, "end_line": 9, "body": "int f(void) {}"},     # no replacement text
])
def test_a_range_that_is_not_one_declared_item_is_refused(entry):
    with pytest.raises(ValueError):
        cases.extract(SOURCE, entry)


@pytest.mark.parametrize("text", ['ok ? "OK" : "ERROR"', 'DIR"/x"'])
def test_a_string_that_ends_in_r_is_not_a_raw_string_literal(text):
    source = f"static const char *name(int ok)\n{{\n\treturn {text};\n}}\n"
    assert cases.extract(source, {"name": "name", "line": 1, "end_line": 4}) == source


@pytest.mark.parametrize("text", [
    '"R"',                                    # the string R
    'ok ? "R" : "(x)"',                       # R closes one string and a parenthesis opens the next
    'L"R"',                                   # a wide string R
    'BAR"(x)"',                               # an identifier ending in R, directly before a string
    'u8"R" "(x)"',
    "'R' + sizeof \"(x)\"",                   # a character constant R
    'name[0] == \'R\' ? "R" : "r"',
])
def test_the_string_r_and_names_ending_in_r_are_not_raw_string_literals(text):
    source = f"static const char *name(int ok)\n{{\n\treturn {text};\n}}\n"
    assert cases.extract(source, {"name": "name", "line": 1, "end_line": 4}) == source


@pytest.mark.parametrize("comment", ['/* R"(x)" */', '// R"(x)"', '/* "R"(x) */'])
def test_a_comment_holding_what_looks_like_a_raw_string_literal_is_not_one(comment):
    source = f"static const char *name(int ok)\n{{\n\t{comment}\n\treturn \"R\";\n}}\n"
    assert cases.extract(source, {"name": "name", "line": 1, "end_line": 5}) == source


@pytest.mark.parametrize("literal", ['R"(x)"', 'u8R"(x)"', 'uR"(x)"', 'UR"(x)"', 'LR"(x)"', '"a"R"(x)"', 'R"d(x)d"', 'R"0123456789abcdef()0123456789abcdef"',
                                     'R"(")"', 'R"()"'])
def test_a_raw_string_literal_is_refused_whatever_it_holds_and_wherever_it_starts(literal):
    source = f"static const char *name(void)\n{{\n\treturn {literal};\n}}\n"
    with pytest.raises(ValueError, match="raw string literals"):
        cases.extract(source, {"name": "name", "line": 1, "end_line": 4})


def test_a_raw_string_literal_in_a_macro_is_refused():
    with pytest.raises(ValueError, match="raw string literals"):
        cases.extract('#define NAME R"(x)"\n', {"name": "NAME", "kind": "macro", "line": 1, "end_line": 1})


def test_an_apostrophe_in_a_directive_does_not_hide_a_raw_string_literal_after_it():
    """A literal does not run over a line end, so the unpaired apostrophe of `#error don't` ends with its line."""
    source = "static const char *name(void)\n{\n#ifdef X\n#error don't\n#endif\n\treturn R\"(x)\";\n}\n"
    with pytest.raises(ValueError, match="raw string literals"):
        cases.extract(source, {"name": "name", "line": 1, "end_line": 7})


@pytest.mark.parametrize("literal", ['R"(x)"', 'u8R"(x)"', 'uR"(x)"', 'UR"(x)"', 'LR"(x)"', '"a"R"(x)"'])
def test_a_raw_string_literal_is_still_refused(literal):
    source = f"static const char *name(void)\n{{\n\treturn {literal};\n}}\n"
    with pytest.raises(ValueError, match="raw string literals"):
        cases.extract(source, {"name": "name", "line": 1, "end_line": 4})


def test_a_table_of_an_unnamed_struct_type_is_one_declaration():
    source = "static const struct {\n\tint key;\n\tint value;\n} table[] = {\n\t{1, 2},\n\t{3, 4},\n};\n"
    assert cases.extract(source, {"name": "table", "kind": "declaration", "line": 1, "end_line": 7}) == source


@pytest.mark.parametrize("source", [
    "int table = 1, other = 2;\n",                                         # one declaration of two objects
    'static const char *table = "};";\n',                                  # a semicolon in a literal
    "static const struct {\n\tenum { X = 1 } k;\n} table[] = { {X} };\n",  # semicolons inside the braces
    "static const int table[] = {\n#if A\n\t1,\n#else\n\t2,\n#endif\n};\n",
])
def test_one_declaration_is_accepted_whatever_its_braces_hold(source):
    assert cases.extract(source, {"name": "table", "kind": "declaration", "line": 1, "end_line": source.count("\n")}) == source


@pytest.mark.parametrize("source", [
    'static const char *table = "}{";\nint add(int a, int b)\n{\n\treturn a + b;\n}\nstruct pair {\n\tint left;\n};\n',
    "int table[] = {1};\nint other[] = {2};\n",
    "int table = 1;\nint other = 2;\n",
    "int table = 1;\nint other(void);\n",
    "struct table { int x; };\nint other = 1;\n",
])
def test_a_declaration_range_over_more_than_one_declaration_is_refused(source):
    with pytest.raises(ValueError, match="not exactly one declaration"):
        cases.extract(source, {"name": "table", "kind": "declaration", "line": 1, "end_line": source.count("\n")})


def function(declarations, head, body="{\n\treturn 0;\n}\n"):
    source = f"{declarations}{head}\n{body}"
    return source, {"name": "f", "line": 1,"end_line": source.count("\n")}


@pytest.mark.parametrize("declarations", [
    "int counter;\n",
    "int counter = 1;\n",
    "static int counter;\nstatic int other;\n",
    "int table[sizeof(int)];\n",
    "int (*hook)(int);\n",
    "int f(void);\n",                  # a prototype of the function itself
    "int g(a) int a; ;\n",             # an old-style declarator followed by a stray semicolon
    "struct pair { int x; };\n",
    "extern int counter /* ; */;\n",
])
def test_a_function_range_that_starts_with_a_declaration_without_braces_is_refused(declarations):
    source, entry = function(declarations, "int f(void)")
    with pytest.raises(ValueError, match="not exactly one function definition"):
        cases.extract(source, entry)


@pytest.mark.parametrize("head", [
    "int f(void)",
    "static inline int f(void)",
    "int *f(const char *s, int n)",
    "int (*f(int a))(int)",
    "__attribute__((unused)) int f(int a)",
    "int f(a)\nint a;",                                  # old style: the parameter declarations end in semicolons
    "int f(a, b)\nint a;\nchar *b;",
    "int f(a, b)\nint a, b;",
    "int f(a, cb)\nint a;\nint (*cb)();",
    "int f(a) /* ; */ int a; /* ; */",
    'int f(a) int a; /* ";" */',
])
def test_a_function_range_of_one_declarator_and_its_body_is_accepted(head):
    source, entry = function("", head)
    assert cases.extract(source, entry) == source


@pytest.mark.parametrize("head", [
    "int f(a)\nint a;\nint b;",           # declares nothing the list names
    "int f(void)\nint a;",                # a parameter list that names nothing has no declarations to follow it
    "int f(int a)\nint a;",               # a prototype-style list has none either
    "int f(a)\nint a;;",                  # a stray semicolon
])
def test_an_old_style_definition_is_accepted_only_where_its_declarations_declare_its_parameters(head):
    source, entry = function("", head)
    with pytest.raises(ValueError, match="not exactly one function definition"):
        cases.extract(source, entry)


def test_a_declaration_before_an_old_style_definition_is_refused():
    source, entry = function("int counter;\n", "int f(a)\nint a;")
    with pytest.raises(ValueError, match="not exactly one function definition"):
        cases.extract(source, entry)


def test_a_conditional_directive_inside_the_declarator_does_not_hide_a_declaration_before_it():
    kept = "#ifdef X\nint f(a) int a;\n#else\nint f(a) long a;\n#endif\n{\n\treturn 0;\n}\n"
    assert cases.extract(kept, {"name": "f", "line": 1, "end_line": kept.count("\n")}) == kept
    refused = "int counter;\n" + kept
    with pytest.raises(ValueError, match="not exactly one function definition"):
        cases.extract(refused, {"name": "f", "line": 1, "end_line": refused.count("\n")})


DIRECTIVES = ["#define X 1", "#undef X", "#include <stdio.h>", '#include "x.h"', "#pragma once", "#line 5", "#error stop", "#warning w", "# define X 1",
              "  #define X 1", "#", "#define A \\\n\t1", "#ident \"x\"", "#assert machine(x)", "#unknown"]


@pytest.mark.parametrize("directive", DIRECTIVES)
def test_a_directive_before_the_function_is_refused(directive):
    source, entry = function(directive + "\n", "int f(void)")
    with pytest.raises(ValueError, match="preprocessor directive outside"):
        cases.extract(source, entry)


@pytest.mark.parametrize("directive", DIRECTIVES)
@pytest.mark.parametrize("head", ["int f(void)", "int f(a)\nint a;"])
def test_a_directive_between_the_declarator_and_the_body_is_refused(directive, head):
    source, entry = function("", f"{head}\n{directive}")
    with pytest.raises(ValueError, match="preprocessor directive outside"):
        cases.extract(source, entry)


@pytest.mark.parametrize("directive", DIRECTIVES)
def test_a_directive_inside_the_body_is_the_functions_own_text(directive):
    body = f"{{\n{directive}\n\treturn 0;\n}}\n"
    source, entry = function("", "int f(void)", body)
    assert cases.extract(source, entry) == source


@pytest.mark.parametrize("prefix", ["/*\n#define X 1\n*/\n", "// #define X 1\n"])
def test_what_looks_like_a_directive_in_a_comment_is_not_one(prefix):
    source, entry = function(prefix, "int f(void)")
    assert cases.extract(source, entry) == source


def test_a_directive_in_a_conditional_before_the_function_is_refused_too():
    source, entry = function("#if X\n#define Y 1\n#endif\n", "int f(void)")
    with pytest.raises(ValueError, match="preprocessor directive outside"):
        cases.extract(source, entry)


@pytest.mark.parametrize("directives", [
    "#ifdef X\nint f(a) int a;\n#else\nint f(a) long a;\n#endif\n",    # a branch of the declarator
    "int f(\n#if X\nint a\n#else\nlong a\n#endif\n)\n",                # a branch of the parameter list
    "#if X\nstatic\n#endif\nint f(void)\n",
])
def test_conditional_directives_around_the_parts_of_a_declarator_stay_accepted(directives):
    source = directives + "{\n\treturn 0;\n}\n"
    assert cases.extract(source, {"name": "f", "line": 1, "end_line": source.count("\n")}) == source


@pytest.mark.parametrize("source", [
    "#if 0\nint f(void)\n{\n\treturn 0;\n}\n#endif\n",      # the range ends on #endif, so it is not one function
    "#ifdef X\nint f(void)\n{\n\treturn 0;\n}\n",           # a conditional that is never closed
    "#endif\nint f(void)\n{\n\treturn 0;\n}\n",             # one that was never opened
    "#if X\n#else\n#else\nint f(void)\n{\n\treturn 0;\n}\n#endif\n#endif\n",
])
def test_a_range_may_not_open_or_close_a_conditional_it_does_not_hold(source):
    with pytest.raises(ValueError):
        cases.extract(source, {"name": "f", "line": 1, "end_line": source.count("\n")})


@pytest.mark.parametrize("directive", DIRECTIVES)
def test_a_directive_outside_the_one_declaration_is_refused(directive):
    for source in (f"{directive}\nint table = 1;\n", f"int table =\n{directive}\n1;\n", f"int table = 1\n{directive}\n;\n"):
        with pytest.raises(ValueError, match="preprocessor directive outside"):
            cases.extract(source, {"name": "table", "kind": "declaration", "line": 1, "end_line": source.count("\n")})


@pytest.mark.parametrize("directive", DIRECTIVES)
def test_a_directive_inside_the_braces_of_a_declaration_is_its_own_text(directive):
    source = f"static const struct {{\n{directive}\n\tint key;\n}} table[] = {{ {{1}} }};\n"
    assert cases.extract(source, {"name": "table", "kind": "declaration", "line": 1, "end_line": source.count("\n")}) == source


@pytest.mark.parametrize("source", [
    "int table =\n#if A\n1\n#else\n2\n#endif\n;\n",
    "int table\n#if A\n= 1\n#else\n= 2\n#endif\n;\n",
])
def test_conditional_directives_inside_one_declaration_stay_accepted(source):
    assert cases.extract(source, {"name": "table", "kind": "declaration", "line": 1, "end_line": source.count("\n")}) == source


@pytest.mark.parametrize("source", [
    "#if A\nint table = 1;\n",
    "#endif\nint table = 1;\n",
])
def test_a_declaration_range_may_not_open_or_close_a_conditional_it_does_not_hold(source):
    with pytest.raises(ValueError):
        cases.extract(source, {"name": "table", "kind": "declaration", "line": 1, "end_line": source.count("\n")})


def two_bodies(first_head="int f(int a)", between="", second_head="int f(long a)", inside_first="", inside_second=""):
    return (f"#ifdef X\n{first_head}\n{{\n{inside_first}\treturn a;\n}}\n{between}#else\n{second_head}\n{{\n{inside_second}\treturn 0;\n}}\n#endif\n")


@pytest.mark.parametrize("directive", DIRECTIVES)
@pytest.mark.parametrize("place", ["first_head", "between", "second_head"])
def test_a_directive_outside_every_alternative_body_is_refused(directive, place):
    """The braces of each body count on their own: a directive is part of the function only inside one of them."""
    fields = {"first_head": dict(first_head=f"int f(int a)\n{directive}"), "between": dict(between=f"{directive}\n"),
              "second_head": dict(second_head=f"int f(long a)\n{directive}")}[place]
    with pytest.raises(ValueError, match="preprocessor directive outside"):
        cases.check_directives("f", "function", two_bodies(**fields))


@pytest.mark.parametrize("directive", DIRECTIVES)
@pytest.mark.parametrize("place", ["inside_first", "inside_second"])
def test_a_directive_inside_either_alternative_body_is_accepted(directive, place):
    cases.check_directives("f", "function", two_bodies(**{place: f"{directive}\n"}))


@pytest.mark.parametrize("ending", ["#endif\n", ""])
def test_a_range_of_alternative_bodies_is_refused_as_not_one_function(ending):
    source = two_bodies(second_head="int f(long a)\n#define Y 1")
    source = source[:-len("#endif\n")] + ending
    with pytest.raises(ValueError, match="preprocessor directive outside"):
        cases.extract(source, {"name": "f", "line": 1, "end_line": source.count("\n")})
    clean = two_bodies()[:-len("#endif\n")] + ending
    with pytest.raises(ValueError):
        cases.extract(clean, {"name": "f", "line": 1, "end_line": clean.count("\n")})


@needs_native
def test_no_source_byte_can_change_under_the_pinned_identity(tmp_path):
    root = write_case(tmp_path / "case")
    cases.build_unit(cases.load(root), "original", root)
    (root / "original.c").write_bytes(SOURCE.replace("2147483647 - a", "2147483646 - a").encode())
    with pytest.raises(ValueError, match="source mismatch"):
        cases.build_unit(cases.load(root), "original", root)


@pytest.mark.parametrize("changes", [
    {"format": "dawnr-native-cbmc-v1"}, {"machine": "ILP64"}, {"checks": ["--no-standard-checks"]}, {"note": "unknown key"},
    {"inputs": []}, {"inputs": [{"name": "a", "type": "int"}, {"name": "a", "type": "int"}]},
    {"inputs": [{"name": "a", "type": "int *"}, {"name": "b", "type": "int"}]},
    {"assumptions": 1}, {"assertions": ["native.machine"]}, {"loops": -1},
    {"harness": HARNESS + "    a = 0;\n"}, {"harness": HARNESS + "    b++;\n"}, {"harness": HARNESS + "    a <<= 1;\n"},
    {"sources": {"fixed": {}}},
])
def test_an_incomplete_or_unsupported_description_is_refused(tmp_path, changes):
    with pytest.raises(ValueError):
        cases.load(write_case(tmp_path / "case", **changes))


def test_comparisons_with_an_input_are_not_assignments(tmp_path):
    harness = "    __CPROVER_assume(a <= b && a >= -5 && a != 3 && b == 7);\n" + HARNESS
    assert cases.load(write_case(tmp_path / "case", harness=harness, assumptions=1))["assumptions"] == 1


def test_a_case_may_set_the_object_bits_of_cbmc(tmp_path):
    assert cases.load(write_case(tmp_path / "case", object_bits=12))["object_bits"] == 12


# CBMC 6.11.0 takes 1 up to one less than the pointer width:
# "object-bits must be positive and less than the pointer width (32)".
@pytest.mark.parametrize("machine, bits", [("LP64", 1), ("LP64", 63), ("ILP32", 1), ("ILP32", 31)])
def test_object_bits_cbmc_takes_are_taken(tmp_path, machine, bits):
    assert cases.load(write_case(tmp_path / "case", machine=machine, object_bits=bits))["object_bits"] == bits


@pytest.mark.parametrize("machine, bits", [("LP64", "x"), ("LP64", "12"), ("LP64", True), ("LP64", 3.7), ("LP64", None), ("LP64", -1), ("LP64", 0),
                                           ("LP64", 64), ("ILP32", 32)])
def test_object_bits_cbmc_would_refuse_or_read_otherwise_are_refused_at_load(tmp_path, machine, bits):
    with pytest.raises(ValueError, match="object_bits is an integer from 1 to"):
        cases.load(write_case(tmp_path / "case", machine=machine, object_bits=bits))


@needs_native
def test_the_unit_carries_machine_inputs_harness_and_end_marker(tmp_path):
    root = write_case(tmp_path / "case")
    case = cases.load(root)
    unit, scope, parts = cases.build_unit(case, "original", root)
    assert "int clamp_add(int a, int b)\n{\n" in unit and "static const char *text" not in unit
    assert "void harness(int dawnr_input_a, int dawnr_input_b) {\n" in unit
    assert 'sizeof(long) == 8 && sizeof(void *) == 8, "native.machine");\n    int a = dawnr_input_a;\n    int b = dawnr_input_b;\n' in unit
    assert HARNESS + cases.END + "}\n" in unit
    assert scope["expected_assertions"] == ["native.machine", "clamp.saturates"] and scope["expected_assumptions"] == 1
    assert scope["source"]["definitions"] == [{"name": "clamp_add", "kind": "function", "lines": [4, 9], "sha256": native.digest(cases.extract(SOURCE, case["sources"]["original"]["definitions"][0]))}]
    assert scope["candidate_sha256"] == native.digest(parts["definitions"])
    assert scope["checker_preprocessed_sha256"] == native.digest(parts["checker_unit"])
    assert scope["native_preprocessed_sha256"] == native.digest(parts["native_unit"])
    fixed, fixed_scope, _ = cases.build_unit(case, "fixed", root)
    vacuous, vacuous_scope, _ = cases.build_unit(case, "vacuous", root)
    assert "__CPROVER_assume(0 != 0);" in vacuous and "__CPROVER_assume(0 != 0);" not in fixed
    assert vacuous_scope["expected_assumptions"] == 2 and fixed_scope["source"]["sha256"] == native.digest(FIXED)
    assert len({scope["unit_sha256"], fixed_scope["unit_sha256"], vacuous_scope["unit_sha256"]}) == 3


def step(name, bits, function="harness", kind="variable"):
    return {"stepType": "assignment", "assignmentType": kind, "lhs": name, "sourceLocation": {"function": function},
            "value": {"binary": bits, "name": "integer", "width": len(bits)}}


def test_a_witness_is_the_value_the_harness_drew_not_a_callee_copy():
    inputs = [{"name": "a", "type": "int"}, {"name": "b", "type": "int"}]
    trace = [step("a", "0" * 32), step("a", "1" + "0" * 31), step("b", "0" * 32), step("b", "1" * 32),
             step("a", "0" * 31 + "1", function="clamp_add"), step("b", "0" * 32, kind="actual-parameter")]
    result = {"properties": [{"property": "clamp_add.overflow.1", "status": "FAILURE", "trace": trace},
                             {"property": "harness.assertion.2", "status": "FAILURE", "trace": trace},
                             {"property": "harness.assertion.3", "status": "FAILURE", "trace": trace[:2]},
                             {"property": "count_to.unwind.0", "status": "FAILURE", "trace": trace},
                             {"property": "harness.assertion.1", "status": "SUCCESS"}]}
    assert cases.witnesses(result, inputs) == [{"property": "clamp_add.overflow.1",
                                                "inputs": {"a": {"width": 32, "hex": "80000000"}, "b": {"width": 32, "hex": "ffffffff"}}}]


@pytest.mark.skipif(not have_sanitizers(), reason="needs the Linux native sandbox and a compiler with sanitizers")
def test_native_replay_distinguishes_undefined_behavior_from_a_passing_run(tmp_path):
    root = write_case(tmp_path / "case")
    case = cases.load(root)
    _, _, parts = cases.build_unit(case, "original", root)
    word = lambda value: {"width": 32, "hex": format(value & 0xFFFFFFFF, "x")}
    found = [{"property": "p", "inputs": {"a": word(-2**31), "b": word(-1)}}, {"property": "q", "inputs": {"a": word(1), "b": word(1)}},
             {"property": "r", "inputs": {"a": {"width": 64, "hex": "1"}, "b": word(1)}}]
    out = tmp_path / "out"
    out.mkdir()
    report = cases.replay(case, parts, found, out, "gcc", 60)
    assert report["compile"]["exit"] == 0
    assert [witness["status"] for witness in report["witnesses"]] == ["undefined_behavior", "not_reproduced", "unconfirmed"]
    assert "signed integer overflow" in report["witnesses"][0]["detail"]["sanitizer"]
    _, _, fixed = cases.build_unit(case, "fixed", root)
    (tmp_path / "again").mkdir()
    assert cases.replay(case, fixed, found[:1], tmp_path / "again", "gcc", 60)["witnesses"][0]["status"] == "not_reproduced"


@needs_native
def test_missing_tool_writes_an_explicit_nonresult_and_keeps_the_unit(tmp_path):
    receipt = cases.check(write_case(tmp_path / "case"), "original", tmp_path / "out", cbmc="definitely-absent-cbmc")
    assert receipt["verdict"] == "absent" and (tmp_path / "out" / "unit.c").exists() and cases.confirmed(receipt) == 0
    with pytest.raises(OSError):
        cases.check(tmp_path / "case", "original", tmp_path / "out", cbmc="definitely-absent-cbmc")


CBMC = os.environ.get("CBMC", "")
real = pytest.mark.skipif(not CBMC or bool(NATIVE_REASON), reason=NATIVE_REASON or "set CBMC to run the native cases")
ILP32_REASON = native.native_run.unavailable(machine="ILP32")
real_ilp32 = pytest.mark.skipif(not CBMC or bool(ILP32_REASON), reason=ILP32_REASON or "set CBMC to run the ILP32 native cases")


@real_ilp32
def test_the_pilot_verdicts_and_witnesses_through_the_case_adapter(tmp_path):
    summary = cases.suite(PILOT, tmp_path / "suite", cbmc=CBMC)
    assert summary["ok"] and [(row["variant"], row["verdict"]) for row in summary["rows"]] == [
        ("original", "counterexample"), ("fixed", "complete"), ("vacuous", "vacuous")]
    receipt = json.loads((tmp_path / "suite" / "original" / "receipt.json").read_text())
    replayed = receipt["native_replay"]["witnesses"]
    assert replayed and all(witness["inputs"]["bin_count"]["hex"] == "48" for witness in replayed)
    assert {witness["status"] for witness in replayed} == {"undefined_behavior"}
    assert any("signed integer overflow" in witness["detail"]["sanitizer"] for witness in replayed)
    assert "workingDirectory" not in (tmp_path / "suite" / "original" / "receipt.json").read_text()


@pytest.mark.skipif(bool(ILP32_REASON), reason=ILP32_REASON or "ILP32 native execution is ready")
def test_the_pilot_replay_confirms_the_negative_remainder_witness(tmp_path):
    case = cases.load(PILOT)
    _, _, parts = cases.build_unit(case, "original", PILOT)
    out = tmp_path / "replay"
    out.mkdir()
    witness = {"property": "native.range", "inputs": {
        "bin": {"width": 32, "hex": "ffffffb7"}, "bin_count": {"width": 32, "hex": "48"},
    }}
    replayed = cases.replay(case, parts, [witness], out, "gcc", 60)["witnesses"]
    assert replayed[0]["status"] == "undefined_behavior"
    assert "native.range" in replayed[0]["detail"]["assertions"]


@real
def test_a_case_without_assumptions_is_gated_by_the_end_marker(tmp_path):
    summary = cases.suite(write_case(tmp_path / "case"), tmp_path / "suite", cbmc=CBMC)
    assert summary["ok"] and [row["verdict"] for row in summary["rows"]] == ["counterexample", "complete", "vacuous"]
    assert summary["rows"][0]["confirmed_witnesses"] >= 1


@real
def test_a_harness_that_cannot_reach_its_end_is_not_complete(tmp_path):
    harness = "    if (a == a) { return; }\n    __CPROVER_assert(clamp_add(a, b) == 0, \"clamp.saturates\");\n"
    receipt = cases.check(write_case(tmp_path / "case", harness=harness), "fixed", tmp_path / "out", cbmc=CBMC)
    assert receipt["verdict"] == "vacuous"


@real
def test_a_call_without_a_body_is_not_complete(tmp_path):
    harness = "    int helper(int);\n    __CPROVER_assert(clamp_add(a, b) <= 2147483647 && helper(a) == helper(a), \"clamp.saturates\");\n"
    receipt = cases.check(write_case(tmp_path / "case", harness=harness), "fixed", tmp_path / "out", cbmc=CBMC)
    assert receipt["verdict"] != "complete" and cases.confirmed(receipt) == 0


@real
def test_an_insufficient_unwinding_bound_is_incomplete(tmp_path):
    entry = {"name": "count_to", "line": 20, "end_line": 25}
    sources = {label: {"file": label + ".c", "sha256": native.digest(SOURCE if label == "original" else FIXED), "revision": "synthetic",
                       "definitions": [{**entry, "line": entry["line"] + (label == "fixed"), "end_line": entry["end_line"] + (label == "fixed")}]}
               for label in ("original", "fixed")}
    harness = "    __CPROVER_assume(a >= 0 && a <= 3);\n    (void)b;\n    __CPROVER_assert(count_to(a) == a, \"count.result\");\n"
    root = write_case(tmp_path / "case", sources=sources, harness=harness, assertions=["count.result"], assumptions=1, loops=1)
    assert cases.check(root, "fixed", tmp_path / "short", cbmc=CBMC, unwind=1)["verdict"] == "incomplete"
    assert cases.check(root, "fixed", tmp_path / "enough", cbmc=CBMC, unwind=4)["verdict"] == "complete"
    # When every execution needs more than the bound, the end of the harness is out of reach instead.
    always = write_case(tmp_path / "always", sources=sources, harness=harness.replace("a >= 0", "a >= 1"),
                        assertions=["count.result"], assumptions=1, loops=1)
    assert cases.check(always, "fixed", tmp_path / "none", cbmc=CBMC, unwind=1)["verdict"] == "vacuous"
    summary = cases.suite(always, tmp_path / "suite", cbmc=CBMC)
    assert [(row["unwind"], row["verdict"], row["ok"]) for row in summary["rows"]][-1] == (1, "vacuous", True)


def ranges(source, *names):
    """Line ranges of whole functions: first line with the name, up to the next line that is only a brace."""
    lines, found = source.split("\n"), []
    for name in names:
        first = next(i for i, line in enumerate(lines, 1) if re.match(rf"\w[\w \*]*\b{name}\(", line))
        found.append({"name": name, "line": first, "end_line": next(i for i, line in enumerate(lines, 1) if i > first and line == "}")})
    return found


def custom_case(root, original, fixed, names, **fields):
    root.mkdir()
    (root / "original.c").write_bytes(original.encode())
    (root / "fixed.c").write_bytes(fixed.encode())
    case = {"format": cases.FORMAT, "id": root.name, "repository": "example/synthetic", "path": "x.c", "machine": "LP64",
            "sources": {"original": {"file": "original.c", "sha256": native.digest(original), "revision": "synthetic", "definitions": ranges(original, *names)},
                        "fixed": {"file": "fixed.c", "sha256": native.digest(fixed), "revision": "synthetic", "definitions": ranges(fixed, *names)}},
            "inputs": [{"name": "a", "type": "int"}], "harness": "    (void)a;\n", "assertions": [], "assumptions": 0, "loops": 0}
    case.update(fields)
    (root / "case.json").write_text(json.dumps(case))
    return root


ARRAY = {"name": "s", "type": "unsigned char", "array": {"min": 1, "max": 3}}
TEXT = {"name": "t", "type": "char", "string": {"max": 2}}


@needs_native
def test_an_array_input_is_a_heap_object_built_from_scalar_draws(tmp_path):
    root = write_case(tmp_path / "case", inputs=[ARRAY, TEXT, {"name": "a", "type": "int"}], harness="    (void)s; (void)t; (void)a;\n")
    case = cases.load(root)
    assert [item["name"] for item in cases.scalars(case)] == ["s_len", "s_e0", "s_e1", "s_e2", "t_len", "t_e0", "t_e1", "a"]
    unit, scope, parts = cases.build_unit(case, "fixed", root)
    assert "dawnr_allocate" in unit and "unsigned int dawnr_input_s_len" in unit
    assert "__CPROVER_assume(s_len >= 1 && s_len <= 3);" in unit and "__CPROVER_assume(t_len <= 2);" in unit
    assert "s = (unsigned char *)dawnr_allocate(s_len * sizeof(unsigned char));" in unit
    assert "t = (char *)dawnr_allocate((t_len + 1) * sizeof(char));" in unit
    # The first element is below the minimum length and so is always written; the others only when in range.
    assert "\n    s[0] = s_e0;\n    if (s_len > 1) s[1] = s_e1;\n" in unit and "\n    t[t_len] = 0;\n" in unit
    assert "__CPROVER_assume((t_len <= 0 || t_e0 != 0) && (t_len <= 1 || t_e1 != 0));" in unit
    # The end marker, plus: array range and non-null; string range, exact length and non-null.
    assert scope["expected_assumptions"] == 1 + 2 + 3
    native_text = cases.replay_unit(case, parts)
    assert "dawnr_allocate" in native_text and "argc != " + str(2 + 2 * 8) in native_text
    assert "malloc(__SIZE_TYPE__)" not in native_text


@needs_native
def test_a_case_without_array_inputs_keeps_its_unit_free_of_the_allocator(tmp_path):
    root = write_case(tmp_path / "case")
    unit, _, parts = cases.build_unit(cases.load(root), "original", root)
    assert "malloc" not in unit and parts["setup"] == ""


@pytest.mark.parametrize("item", [
    {"name": "s", "type": "char", "array": {"min": 1}}, {"name": "s", "type": "char", "array": {"min": 4, "max": 3}},
    {"name": "s", "type": "char", "array": {"max": 257}}, {"name": "s", "type": "char", "array": {"max": True}},
    {"name": "s", "type": "char", "array": 3}, {"name": "s", "type": "char", "array": {"max": 3, "step": 1}},
    {"name": "s", "type": "char", "array": {"max": 3}, "string": {"max": 3}}, {"name": "s", "type": "char *", "array": {"max": 3}},
])
def test_a_bad_array_shape_is_refused(tmp_path, item):
    with pytest.raises(ValueError):
        cases.load(write_case(tmp_path / "case", inputs=[item], harness="    (void)s;\n"))


@pytest.mark.parametrize("inputs", [[ARRAY, {"name": "s_len", "type": "int"}], [ARRAY, {"name": "s_e1", "type": "int"}], [ARRAY, {"name": "s", "type": "int"}]])
def test_a_generated_name_that_collides_is_refused(tmp_path, inputs):
    with pytest.raises(ValueError):
        cases.load(write_case(tmp_path / "case", inputs=inputs, harness="    (void)s;\n"))


@pytest.mark.parametrize("line", ["    s_len = 0;\n", "    s_e0++;\n", "    s = 0;\n"])
def test_the_harness_may_not_assign_to_a_generated_draw(tmp_path, line):
    with pytest.raises(ValueError, match="assigns to input"):
        cases.load(write_case(tmp_path / "case", inputs=[ARRAY], harness=line))


@pytest.mark.parametrize("line", ["    object.a = 1;\n", "    object->a = 1;\n", "    p->a += 2;\n", "    o.a++;\n", "    ++o.a;\n"])
def test_a_member_named_like_an_input_is_not_the_input(tmp_path, line):
    assert cases.load(write_case(tmp_path / "case", harness=line + HARNESS))


@pytest.mark.parametrize("line", ["    a = 1;\n", "    a += 1;\n", "    a++;\n", "    --a;\n", "    a <<= 2;\n"])
def test_the_input_itself_is_still_refused(tmp_path, line):
    with pytest.raises(ValueError, match="assigns to input"):
        cases.load(write_case(tmp_path / "case", harness=line + HARNESS))


@pytest.mark.parametrize("field, text", [("prelude", '#line 1 "<builtin-library-malloc>"\n__CPROVER_assume(0);\n'), ("prelude", '# 1 "<builtin-library-malloc>"\n'),
                                         ("harness", '  #  line 9 "x.c"\n')])
@needs_native
def test_a_line_directive_cannot_move_an_assumption_out_of_the_count(tmp_path, field, text):
    root = write_case(tmp_path / "case", **{field: text + (HARNESS if field == "harness" else "")})
    with pytest.raises(ValueError, match="line directives"):
        cases.build_unit(cases.load(root), "fixed", root)


def test_unwindset_names_are_checked(tmp_path):
    assert cases.load(write_case(tmp_path / "good", unwindset={"f.0": 3, "depth": 5}))["unwindset"]["depth"] == 5
    for bad in ({"f.0;rm": 3}, {"f.0": 0}, {"f.0": "3"}, ["f.0"]):
        shutil.rmtree(tmp_path / "bad", ignore_errors=True)
        with pytest.raises(ValueError):
            cases.load(write_case(tmp_path / "bad", unwindset=bad))


def test_an_array_witness_reads_as_the_elements_in_range(tmp_path):
    case = cases.load(write_case(tmp_path / "case", inputs=[ARRAY], harness="    (void)s;\n"))
    word = lambda value: {"width": 8, "hex": format(value, "x")}
    witness = {"inputs": {"s_len": {"width": 32, "hex": "2"}, "s_e0": word(0xe2), "s_e1": word(0x80), "s_e2": word(0x41)}}
    assert cases.array_views(case, witness) == {"s": {"length": 2, "elements": ["e2", "80"]}}


RECURSIVE = "int depth(int n)\n{\n\treturn n <= 0 ? 0 : 1 + depth(n - 1);\n}\n"
DEPTH = dict(inputs=[{"name": "n", "type": "int"}], assertions=["depth.value"], assumptions=1, loops=1,
             harness='    __CPROVER_assume(n >= 0 && n <= 3);\n    __CPROVER_assert(depth(n) == n, "depth.value");\n')


@real
def test_a_recursion_bound_on_correct_code_is_incomplete_and_not_a_defect(tmp_path):
    root = custom_case(tmp_path / "case", RECURSIVE, RECURSIVE, ["depth"], **DEPTH)
    short = cases.check(root, "fixed", tmp_path / "short", cbmc=CBMC, unwind=1)
    assert short["verdict"] == "incomplete" and "native_replay" not in short and cases.confirmed(short) == 0
    assert cases.check(root, "fixed", tmp_path / "enough", cbmc=CBMC, unwind=5)["verdict"] == "complete"


@real
def test_a_callee_without_a_body_is_incomplete_through_the_gate(tmp_path):
    source = "int outer(int a)\n{\n\tint helper(int);\n\treturn helper(a);\n}\n"
    root = custom_case(tmp_path / "case", source, source, ["outer"], assertions=["outer.ran"],
                       harness='    int r = outer(a);\n    (void)r;\n    __CPROVER_assert(1 == 1, "outer.ran");\n')
    receipt = cases.check(root, "fixed", tmp_path / "out", cbmc=CBMC)
    assert receipt["verdict"] == "incomplete" and "helper" in receipt["reason"] and "native_replay" not in receipt


DUP = "char *dup_bytes(const char *p, unsigned n)\n{\n\tchar *out = malloc(n);\n\tif (!out) { return 0; }\n\tmemcpy(out, p, n);\n\tout[n] = 0;\n\treturn out;\n}\n"
DUP_CASE = dict(prelude="#include <stdlib.h>\n#include <string.h>\n", inputs=[{"name": "s", "type": "char", "array": {"min": 1, "max": 3}}], assertions=["dup.terminated"],
                harness='    char *copy = dup_bytes(s, s_len);\n    if (copy) {\n        __CPROVER_assert(copy[s_len] == 0, "dup.terminated");\n        free(copy);\n    }\n    free(s);\n')


@real
def test_a_function_that_allocates_gets_a_real_verdict_both_ways(tmp_path):
    root = custom_case(tmp_path / "case", DUP, DUP.replace("malloc(n)", "malloc(n + 1)"), ["dup_bytes"], **DUP_CASE)
    summary = cases.suite(root, tmp_path / "suite", cbmc=CBMC)
    assert summary["ok"] and [row["verdict"] for row in summary["rows"]] == ["counterexample", "complete", "vacuous"]
    receipt = json.loads((tmp_path / "suite" / "original" / "receipt.json").read_text())
    replayed = receipt["native_replay"]["witnesses"]
    assert replayed and {witness["status"] for witness in replayed} == {"memory_error"}
    assert "heap-buffer-overflow" in replayed[0]["detail"]["sanitizer"] and replayed[0]["arrays"]["s"]["length"] >= 1
    assert receipt["library_assumption_goals"] and all(goal["sourceLocation"]["file"].startswith("<builtin-library-") for goal in receipt["library_assumption_goals"])


LEN = "unsigned my_len(const char *s)\n{\n\tunsigned n = 0;\n\twhile (s[n] != 0) { n += 2; }\n\treturn n;\n}\n"
LEN_CASE = dict(inputs=[{"name": "t", "type": "char", "string": {"max": 3}}], assertions=["len.exact"], loops=1, unwind=5,
                harness='    __CPROVER_assert(my_len(t) == t_len, "len.exact");\n')


@real
def test_a_read_past_the_terminator_leaves_the_string_object(tmp_path):
    root = custom_case(tmp_path / "case", LEN, LEN.replace("n += 2", "++n"), ["my_len"], **LEN_CASE)
    summary = cases.suite(root, tmp_path / "suite", cbmc=CBMC)
    assert summary["ok"] and [row["verdict"] for row in summary["rows"]] == ["counterexample", "complete", "vacuous", "incomplete"]
    replayed = json.loads((tmp_path / "suite" / "original" / "receipt.json").read_text())["native_replay"]["witnesses"]
    assert "memory_error" in {witness["status"] for witness in replayed}


LEAK = "int *keep(int a)\n{\n\tint *p = malloc(sizeof *p);\n\tif (p) { *p = a; }\n\treturn p;\n}\n"
LEAK_CASE = dict(prelude="#include <stdlib.h>\n", assertions=["keep.ran"], harness='    int *p = keep(a);\n    (void)p;\n    __CPROVER_assert(1 == 1, "keep.ran");\n')


@real
def test_a_leak_is_a_finding_only_when_the_case_asks_for_it(tmp_path):
    silent = custom_case(tmp_path / "silent", LEAK, LEAK, ["keep"], **LEAK_CASE)
    assert cases.check(silent, "fixed", tmp_path / "silent-out", cbmc=CBMC)["verdict"] == "complete"
    asked = custom_case(tmp_path / "asked", LEAK, LEAK, ["keep"], checks=["--memory-leak-check"], **LEAK_CASE)
    receipt = cases.check(asked, "fixed", tmp_path / "asked-out", cbmc=CBMC)
    assert receipt["verdict"] == "counterexample"
    witness = receipt["native_replay"]["witnesses"][0]
    if native.native_run.py_sandbox.backend() == "landlock" and witness["status"] == "sandbox_error":
        assert "LeakSanitizer could not inspect" in witness["detail"]["reason"]
        assert cases.confirmed(receipt) == 0
    else:
        assert {row["status"] for row in receipt["native_replay"]["witnesses"]} == {"memory_error"}
        assert "LeakSanitizer" in witness["detail"]["sanitizer"]


BIG = "unsigned long churn(unsigned n, unsigned char b)\n{\n\tunsigned long h = 0;\n\tfor (unsigned i = 0; i < n; ++i) { h = h * 31 + b * b; }\n\treturn h;\n}\n"


@real
def test_a_model_past_the_memory_ceiling_is_a_named_nonresult(tmp_path):
    root = custom_case(tmp_path / "case", BIG, BIG, ["churn"], inputs=[{"name": "n", "type": "unsigned int"}, {"name": "b", "type": "unsigned char"}],
                       assumptions=1, loops=1, assertions=["churn.ran"],
                       harness='    __CPROVER_assume(n <= 400);\n    __CPROVER_assert(churn(n, b) != 0x123456789UL, "churn.ran");\n')
    receipt = cases.check(root, "fixed", tmp_path / "out", cbmc=CBMC, unwind=401, memory_limit_mb=200)
    assert receipt["verdict"] == "out_of_memory" and cases.confirmed(receipt) == 0 and receipt["memory_limit_mb"] == 200


TWO = ("int sum(const unsigned char *p, unsigned n)\n{\n\tint t = 0;\n\tfor (unsigned i = 0; i < n; ++i) { t += p[i]; }\n\treturn t;\n}\n"
       "int count(unsigned n)\n{\n\tunsigned c = 0;\n\twhile (c < n) { ++c; }\n\treturn (int)c;\n}\n")
TWO_CASE = dict(inputs=[{"name": "n", "type": "unsigned int"}, {"name": "m", "type": "unsigned int"}, {"name": "b", "type": "unsigned char"}],
                assertions=["two.sum", "two.count"], assumptions=1, loops=2,
                harness=('    __CPROVER_assume(n <= 3 && m <= 20);\n    unsigned char buf[3] = {b, b, b};\n'
                         '    __CPROVER_assert(sum(buf, n) >= 0, "two.sum");\n    __CPROVER_assert(count(m) == (int)m, "two.count");\n'))


@real
def test_find_bounds_raises_only_the_loop_that_needs_it(tmp_path):
    root = custom_case(tmp_path / "case", TWO, TWO, ["sum", "count"], **TWO_CASE)
    found = cases.find_bounds(root, tmp_path / "bounds", cbmc=CBMC)
    # K counts the checks of the loop condition, one more than the iterations (CBMC manual).
    assert found["found"] and found["unwindset"] == {"count.0": 21, "sum.0": 4} and found["loops"] == 2 and found["other_failures"] == []
    # The proposal has to pass the gate, and a bound one lower must not.
    tuned = custom_case(tmp_path / "tuned", TWO, TWO, ["sum", "count"], **TWO_CASE, unwind=found["unwind"], unwindset=found["unwindset"])
    assert cases.check(tuned, "fixed", tmp_path / "tuned-out", cbmc=CBMC)["verdict"] == "complete"
    lower = custom_case(tmp_path / "lower", TWO, TWO, ["sum", "count"], **TWO_CASE, unwind=2, unwindset={"count.0": 20, "sum.0": 4})
    assert cases.check(lower, "fixed", tmp_path / "lower-out", cbmc=CBMC)["verdict"] == "incomplete"
    # The short-unwind control ignores the per-loop bounds, so the suite still exercises it.
    assert cases.suite(tuned, tmp_path / "suite", cbmc=CBMC)["rows"][-1]["unwind"] == 1


@real
def test_find_bounds_handles_recursion_by_function_name(tmp_path):
    root = custom_case(tmp_path / "case", RECURSIVE, RECURSIVE, ["depth"], **DEPTH)
    found = cases.find_bounds(root, tmp_path / "bounds", cbmc=CBMC)
    assert found["found"] and set(found["unwindset"]) == {"depth"}
    tuned = custom_case(tmp_path / "tuned", RECURSIVE, RECURSIVE, ["depth"], **DEPTH, unwind=found["unwind"], unwindset=found["unwindset"])
    assert cases.check(tuned, "fixed", tmp_path / "tuned-out", cbmc=CBMC)["verdict"] == "complete"


@real
def test_find_bounds_says_so_when_it_cannot_finish(tmp_path):
    root = custom_case(tmp_path / "case", TWO, TWO, ["sum", "count"], **TWO_CASE)
    capped = cases.find_bounds(root, tmp_path / "capped", cbmc=CBMC, ceiling=8)
    assert not capped["found"] and "count.0" in capped["reason"] and "ceiling" in capped["reason"]
    source = "int outer(int a)\n{\n\tint helper(int);\n\treturn helper(a);\n}\n"
    missing = custom_case(tmp_path / "missing", source, source, ["outer"], assertions=["outer.ran"],
                          harness='    (void)outer(a);\n    __CPROVER_assert(1 == 1, "outer.ran");\n')
    result = cases.find_bounds(missing, tmp_path / "missing-out", cbmc=CBMC)
    assert not result["found"] and "helper" in result["reason"]
    absent = cases.find_bounds(missing, tmp_path / "absent-out", cbmc="definitely-absent-cbmc")
    assert not absent["found"] and absent["attempts"] == [] and "absent" in absent["reason"]


STOPPING = {
    "abort": ("#include <stdlib.h>\n", "abort();", {"stopped_early"}),
    "exit": ("#include <stdlib.h>\n", "exit(1);", {"stopped_early"}),
    "exit_zero": ("#include <stdlib.h>\n", "exit(0);", {"stopped_early"}),
    "exit_three": ("#include <stdlib.h>\n", "exit(3);", {"stopped_early"}),
    "_Exit": ("#include <stdlib.h>\n", "_Exit(1);", {"stopped_early"}),
    "_exit": ("#include <unistd.h>\n", "_exit(1);", {"stopped_early"}),
    "quick_exit": ("#include <stdlib.h>\n", "quick_exit(1);", {"stopped_early"}),
    "pthread_exit": ("#include <pthread.h>\n", "pthread_exit(0);", {"stopped_early"}),
    "thrd_exit": ("#include <threads.h>\n", "thrd_exit(1);", {"stopped_early"}),
    "__builtin_unreachable": ("", "__builtin_unreachable();", {"undefined_behavior"}),
    "__builtin_trap": ("", "__builtin_trap();", {"stopped_early"}),
    "__builtin_abort": ("", "__builtin_abort();", {"stopped_early"}),
}
CHECKED = "int checked(int a)\n{\n\tif (a == 0) { %s }\n\treturn 1;\n}\n"
RETURNS = dict(assertions=["checked.returns"], harness='    __CPROVER_assert(checked(a) == 1, "checked.returns");\n', unwind=3)


@real
@pytest.mark.parametrize("name", sorted(STOPPING))
def test_a_function_that_stops_on_some_input_is_not_proved_on_it(tmp_path, name):
    prelude, stop, statuses = STOPPING[name]
    source = CHECKED % stop
    root = custom_case(tmp_path / "case", source, source, ["checked"], prelude=prelude, **RETURNS)
    receipt = cases.check(root, "fixed", tmp_path / "out", cbmc=CBMC)
    assert receipt["verdict"] == "counterexample"
    failing = {row["description"] for row in receipt["properties"] if row["status"] == "FAILURE"}
    assert any(text.startswith("native.stop.") for text in failing)
    replayed = receipt["native_replay"]["witnesses"]
    assert replayed and {witness["status"] for witness in replayed} == statuses
    assert all(witness["inputs"]["a"]["hex"] == "0" for witness in replayed) and cases.confirmed(receipt) == len(replayed)


@real
@pytest.mark.parametrize("stop", ["while (1) ;", "while (a == 0) ;", "here: goto here;", "for (;;) ;", "do ; while (a == 0);"])
def test_a_hang_on_some_input_is_not_proved_on_it(tmp_path, stop):
    source = CHECKED % stop
    root = custom_case(tmp_path / "case", source, source, ["checked"], **RETURNS)
    receipt = cases.check(root, "fixed", tmp_path / "out", cbmc=CBMC)
    assert receipt["verdict"] == "incomplete" and any(".unwind." in row["property"] and row["status"] == "FAILURE" for row in receipt["properties"])
    found = cases.find_bounds(root, tmp_path / "bounds", cbmc=CBMC, ceiling=6)
    assert not found["found"] and "ceiling" in found["reason"]


@real
def test_the_control_that_returns_is_still_complete(tmp_path):
    source = CHECKED % "return 1;"
    root = custom_case(tmp_path / "case", source, source, ["checked"], **RETURNS)
    receipt = cases.check(root, "fixed", tmp_path / "out", cbmc=CBMC)
    assert receipt["verdict"] == "complete" and cases.own_properties(receipt["properties"]) != receipt["properties"]
    assert all(row["status"] == "SUCCESS" for row in receipt["properties"])


@real
def test_a_stop_a_case_allows_acts_as_before_and_the_receipt_says_so(tmp_path):
    source = CHECKED % "exit(1);"
    root = custom_case(tmp_path / "case", source, source, ["checked"], prelude="#include <stdlib.h>\n", allowed_stops=["exit"], **RETURNS)
    receipt = cases.check(root, "fixed", tmp_path / "out", cbmc=CBMC)
    assert receipt["verdict"] == "complete" and receipt["scope"]["allowed_stops"] == ["exit"]
    assert "void exit(" not in (tmp_path / "out" / "stops.c").read_text() and "void abort(" in (tmp_path / "out" / "stops.c").read_text()


def test_only_a_known_stop_can_be_allowed(tmp_path):
    with pytest.raises(ValueError, match="allowed_stops"):
        cases.load(write_case(tmp_path / "case", allowed_stops=["free"]))
    shutil.rmtree(tmp_path / "case")
    with pytest.raises(ValueError, match="allowed_stops"):
        cases.load(write_case(tmp_path / "case", allowed_stops="exit"))


@real
def test_a_project_s_own_definition_wins_over_the_stop(tmp_path):
    source = CHECKED % "abort();"
    root = custom_case(tmp_path / "case", source, source, ["checked"], prelude="void abort(void) { }\n", **RETURNS)
    assert cases.check(root, "fixed", tmp_path / "out", cbmc=CBMC)["verdict"] == "complete"


@real
def test_a_stop_on_every_input_is_vacuous_not_proved(tmp_path):
    source = "int checked(int a)\n{\n\t(void)a;\n\tabort();\n}\n"
    root = custom_case(tmp_path / "case", source, source, ["checked"], prelude="#include <stdlib.h>\n", **RETURNS)
    assert cases.check(root, "fixed", tmp_path / "out", cbmc=CBMC)["verdict"] == "vacuous"


@real
def test_longjmp_is_a_limit_of_the_model(tmp_path):
    source = CHECKED % "longjmp(env, 1);"
    root = custom_case(tmp_path / "case", source, source, ["checked"], prelude="#include <setjmp.h>\nstatic jmp_buf env;\n", **RETURNS)
    receipt = cases.check(root, "fixed", tmp_path / "out", cbmc=CBMC)
    assert receipt["verdict"] == "incomplete" and "native_replay" not in receipt


@real
def test_a_stop_is_not_counted_with_the_properties_of_the_unit(tmp_path):
    root = write_case(tmp_path / "case")
    summary = cases.suite(root, tmp_path / "suite", cbmc=CBMC)
    receipt = json.loads((tmp_path / "suite" / "fixed" / "receipt.json").read_text())
    assert summary["rows"][1]["properties"] == len(cases.own_properties(receipt["properties"])) < len(receipt["properties"])
    unit = (tmp_path / "suite" / "fixed" / "unit.c").read_text()
    assert native.digest(unit) == summary["rows"][1]["unit_sha256"] and "native.stop" not in unit


@pytest.mark.skipif(not have_sanitizers(), reason="needs the Linux native sandbox and a compiler with sanitizers")
@needs_native
def test_a_function_that_exits_with_the_assumption_code_is_not_an_assumption(tmp_path):
    source = CHECKED % "exit(3);"
    root = custom_case(tmp_path / "case", source, source, ["checked"], prelude="#include <stdlib.h>\n", **RETURNS)
    case = cases.load(root)
    _, _, parts = cases.build_unit(case, "fixed", root)
    (tmp_path / "out").mkdir()
    word = {"width": 32, "hex": "0"}
    report = cases.replay(case, parts, [{"property": "p", "inputs": {"a": word}}], tmp_path / "out", "gcc", 60)
    assert report["witnesses"][0]["status"] == "stopped_early" and report["witnesses"][0]["detail"]["exit"] == 3


@needs_native
def test_an_unknown_solver_is_refused_since_cbmc_would_quietly_use_its_default(tmp_path):
    root = write_case(tmp_path / "case")
    with pytest.raises(ValueError, match="solver"):
        cases.check(root, "fixed", tmp_path / "out", cbmc="definitely-absent-cbmc", solver="glucose")
    with pytest.raises(ValueError, match="solver"):
        cases.find_bounds(root, tmp_path / "bounds", cbmc="definitely-absent-cbmc", solver="glucose")
    with pytest.raises(SystemExit):
        cases.main([str(root), "--out", str(tmp_path / "cli"), "--solver", "glucose"])


@real
@pytest.mark.parametrize("solver", cases.SOLVERS)
def test_each_solver_in_the_pinned_build_gives_the_same_verdicts_and_says_which_it_was(tmp_path, solver):
    summary = cases.suite(write_case(tmp_path / "case"), tmp_path / "suite", cbmc=CBMC, solver=solver)
    assert summary["ok"] and summary["solver"] == solver and [row["verdict"] for row in summary["rows"]] == ["counterexample", "complete", "vacuous"]
    receipt = json.loads((tmp_path / "suite" / "fixed" / "receipt.json").read_text())
    assert receipt["solver"] == solver and solver in receipt["stages"]["checking"]["arguments"]
    # CBMC names a solver it does not have, and goes on with its default: this is what the refusal above guards against.
    assert "not available" not in (tmp_path / "suite" / "fixed" / "checking.stdout").read_text()


CADICAL, LRAT_CHECK = os.environ.get("CADICAL", ""), os.environ.get("LRAT_CHECK", "")
certifying = pytest.mark.skipif(not (CBMC and CADICAL and LRAT_CHECK) or bool(NATIVE_REASON),
                               reason=NATIVE_REASON or "set CBMC, CADICAL and LRAT_CHECK; see t/build_certify_tools.sh")
posix = pytest.mark.skipif(os.name != "posix" or bool(NATIVE_REASON),
                           reason=NATIVE_REASON or "the stand-in tools are shell scripts")


def tool(path, body):
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)
    return str(path)


def fake_tools(tmp_path, solver_exit=20, checker='echo "c VERIFIED"\nexit 0\n', export_exit=0):
    """A checker, solver and model checker that say exactly what a test needs."""
    tmp_path.mkdir(exist_ok=True)
    cbmc = tool(tmp_path / "fake-cbmc", f'while [ "$1" != "--outfile" ]; do shift; done\nprintf "p cnf 2 3\\n1 0\\n" > "$2"\nexit {export_exit}\n')
    solver = tool(tmp_path / "fake-solver", f'[ "$1" = "--version" ] && {{ echo 9.9.9; exit 0; }}\nprintf "3 0 1 2 0\\n" > "$5"\nexit {solver_exit}\n')
    return cbmc, solver, tool(tmp_path / "fake-checker", checker)


@posix
def test_a_certificate_needs_the_exact_line_and_exit_zero(tmp_path):
    verdicts = {'echo "c VERIFIED"\nexit 0\n': "verified",
                'echo "c NOT VERIFIED"\nexit 0\n': "not_verified",         # the word is in the failure message
                'echo "c VERIFIED"\nexit 1\n': "not_verified",
                'exit 0\n': "not_verified",                                # lrat-check has error paths that exit 0
                'echo "c ERROR: comment longer than 1024"\nexit 0\n': "not_verified",
                'echo "note: c VERIFIED"\nexit 0\n': "not_verified",
                'kill -SEGV $$\n': "not_verified"}                         # it crashes on some malformed proofs
    for index, (checker, status) in enumerate(verdicts.items()):
        out = tmp_path / f"out{index}"
        out.mkdir()
        cbmc, solver, proof_checker = fake_tools(tmp_path / f"tools{index}", checker=checker)
        report = cases.certify(cbmc, ["unit.c"], out, solver, proof_checker, 30, 1024)
        assert report["status"] == status, checker


@posix
def test_a_formula_with_a_solution_refutes_the_checking_stage(tmp_path):
    cbmc, solver, checker = fake_tools(tmp_path / "tools", solver_exit=10)
    report = cases.certify(cbmc, ["unit.c"], tmp_path, solver, checker, 30, 1024)
    assert report["status"] == "refuted" and "check" not in report


@posix
@pytest.mark.parametrize("solver_exit", [0, 1, 134])
def test_a_solver_that_does_not_answer_is_no_certificate(tmp_path, solver_exit):
    cbmc, solver, checker = fake_tools(tmp_path / "tools", solver_exit=solver_exit)
    assert cases.certify(cbmc, ["unit.c"], tmp_path, solver, checker, 30, 1024)["status"] == "solver_failed"


@posix
def test_a_formula_that_cannot_be_exported_is_no_certificate(tmp_path):
    cbmc, solver, checker = fake_tools(tmp_path / "tools", export_exit=6)
    assert cases.certify(cbmc, ["unit.c"], tmp_path, solver, checker, 30, 1024)["status"] == "export_failed"


def test_a_missing_tool_is_no_certificate(tmp_path):
    assert cases.certify("cbmc", ["unit.c"], tmp_path, "definitely-absent-solver", "definitely-absent-checker", 30, 1024)["status"] == "absent"


@posix
def test_a_verified_certificate_keeps_its_hashes_and_drops_its_files_unless_asked(tmp_path):
    cbmc, solver, checker = fake_tools(tmp_path / "tools")
    (tmp_path / "gone").mkdir()
    report = cases.certify(cbmc, ["unit.c"], tmp_path / "gone", solver, checker, 30, 1024)
    assert report["status"] == "verified" and len(report["proof_sha256"]) == 64 and (report["variables"], report["clauses"]) == (2, 3)
    assert not (tmp_path / "gone" / "proof.lrat").exists() and not (tmp_path / "gone" / "formula.cnf").exists()
    (tmp_path / "kept").mkdir()
    assert cases.certify(cbmc, ["unit.c"], tmp_path / "kept", solver, checker, 30, 1024, keep_proof=True)["status"] == "verified"
    assert (tmp_path / "kept" / "proof.lrat").exists() and (tmp_path / "kept" / "formula.cnf").exists()
    (tmp_path / "failed").mkdir()
    _, _, refusing = fake_tools(tmp_path / "tools2", checker="exit 1\n")
    assert cases.certify(cbmc, ["unit.c"], tmp_path / "failed", solver, refusing, 30, 1024)["status"] == "not_verified"
    assert (tmp_path / "failed" / "proof.lrat").exists()  # kept to read


def test_the_cli_refuses_half_of_the_certificate_tools(tmp_path):
    with pytest.raises(SystemExit):
        cases.main([str(tmp_path), "--out", str(tmp_path / "out"), "--cadical", "cadical"])


@certifying
def test_a_complete_verdict_gets_a_checked_proof(tmp_path):
    root = write_case(tmp_path / "case")
    summary = cases.suite(root, tmp_path / "suite", cbmc=CBMC, certify_with=(CADICAL, LRAT_CHECK))
    assert summary["ok"] and [row["verdict"] for row in summary["rows"]] == ["counterexample", "complete", "vacuous"]
    assert summary["rows"][1]["certificate"]["status"] == "verified" and "certificate" not in summary["rows"][0]
    receipt = json.loads((tmp_path / "suite" / "fixed" / "receipt.json").read_text())
    assert receipt["certificate"]["tools"]["solver"]["version"] and len(receipt["certificate"]["tools"]["checker"]["binary_sha256"]) == 64


def export_and_solve(tmp_path, root, variant, unwind=None, tools=None):
    """The formula of a variant, and what the solver says about it, written to a kept directory.
    The command is the gate's, with the same model options and linked models, so that what is exported is what
    check() certifies."""
    cbmc, solver, checker = tools or (CBMC, CADICAL, LRAT_CHECK)
    out = tmp_path / f"{root.name}-{variant}-{unwind}"
    case = cases.load(root)
    unit, _, parts = cases.build_unit(case, variant, root)
    out.mkdir()
    (out / "unit.c").write_text(unit)
    stops, defines = parts["stops"]
    (out / cases.STOP_FILE).write_text(stops)
    linked, _ = cases.link_models(case, out)
    # As the gate does: an explicit bound applies to every loop, and the case's own per-loop bounds stay out of it.
    bounds = case.get("unwindset", {}) if unwind is None else {}
    model = cases.model_options(case, unwind or case.get("unwind", 4), bounds)
    args = ["unit.c", *linked, cases.STOP_FILE, *defines, *model, *cases.CHECKS, *case.get("checks", []), "--unwinding-assertions"]
    return cases.certify(cbmc, args, out, solver, checker, 120, 4096, keep_proof=True), out


@posix
def test_the_helper_of_the_certificate_tests_gives_cbmc_what_the_gate_gives_it(tmp_path):
    """The formula of a case is built through model_options and the models link, so object_bits and models are in it."""
    _, solver, checker = fake_tools(tmp_path / "tools")
    root = write_case(tmp_path / "case", object_bits=12, models=["string"], checks=["--nan-check"])
    report, out = export_and_solve(tmp_path, root, "fixed", 3, tools=(logging_cbmc(tmp_path / "fake-cbmc"), solver, checker))
    call = report["export"]["arguments"]
    assert call[call.index("--object-bits") + 1] == "12" and call[call.index("--unwind") + 1] == "3"
    assert "model_string.c" in call and (out / "model_string.c").exists() and "--nan-check" in call
    assert call[call.index("--dimacs"):call.index("--dimacs") + 3] == ["--dimacs", "--outfile", "formula.cnf"]


@certifying
def test_past_256_addressed_objects_the_certificate_of_a_case_takes_its_object_bits_too(tmp_path):
    raised = custom_case(tmp_path / "raised", MANY, MANY, ["fill"], object_bits=10, **MANY_FIELDS)
    assert cases.check(raised, "fixed", tmp_path / "gate", cbmc=CBMC, certify_with=(CADICAL, LRAT_CHECK))["certificate"]["status"] == "verified"
    assert export_and_solve(tmp_path, raised, "fixed")[0]["status"] == "verified"


@certifying
def test_the_helper_exports_the_formula_the_gate_certifies_when_a_model_is_linked(tmp_path):
    fields = dict(prelude="#include <string.h>\n", models=["string"], assertions=["count.bound"], inputs=[{"name": "t", "type": "char", "string": {"max": 3}}],
                  harness='    __CPROVER_assert(leading(t) <= t_len, "count.bound");\n', unwind=6)
    root = custom_case(tmp_path / "linked", COUNT, COUNT, ["leading"], **fields)
    gate = cases.check(root, "fixed", tmp_path / "gate", cbmc=CBMC, certify_with=(CADICAL, LRAT_CHECK))["certificate"]
    report, out = export_and_solve(tmp_path, root, "fixed")
    assert gate["status"] == report["status"] == "verified" and (out / "model_string.c").exists()
    assert (gate["variables"], gate["clauses"]) == (report["variables"], report["clauses"])


@certifying
def test_the_exported_formula_carries_the_failing_property_and_the_bound(tmp_path):
    assert export_and_solve(tmp_path, write_case(tmp_path / "case"), "original")[0]["status"] == "refuted"
    assert export_and_solve(tmp_path, write_case(tmp_path / "case2"), "fixed")[0]["status"] == "verified"
    root = custom_case(tmp_path / "loop", TWO, TWO, ["sum", "count"], **TWO_CASE)
    assert export_and_solve(tmp_path, root, "fixed", 2)[0]["status"] == "refuted"     # the unwinding assertions are in it
    assert export_and_solve(tmp_path, root, "fixed", 21)[0]["status"] == "verified"
    source = CHECKED % "abort();"
    stopping = custom_case(tmp_path / "stop", source, source, ["checked"], prelude="#include <stdlib.h>\n", **RETURNS)
    assert export_and_solve(tmp_path, stopping, "fixed")[0]["status"] == "refuted"     # so are the stops


@certifying
def test_a_contradiction_has_a_proof_so_a_certificate_cannot_replace_the_coverage_stage(tmp_path):
    """A symbolic contradiction leaves a formula with no solution, and its proof checks. A certificate says nothing
    about whether anything could be reached, so the gate only certifies what has already passed coverage."""
    source = "int same(int a)\n{\n\treturn a;\n}\n"
    fields = dict(assumptions=1, assertions=["same.big"], harness='    __CPROVER_assume(a > 5 && a < 3);\n    __CPROVER_assert(same(a) == 100, "same.big");\n')
    root = custom_case(tmp_path / "case", source, source, ["same"], **fields)
    assert export_and_solve(tmp_path, root, "fixed")[0]["status"] == "verified"
    receipt = cases.check(root, "fixed", tmp_path / "out", cbmc=CBMC, certify_with=(CADICAL, LRAT_CHECK))
    assert receipt["verdict"] == "vacuous" and "certificate" not in receipt


@certifying
def test_when_cbmc_decides_everything_there_is_no_formula_and_no_false_alarm(tmp_path):
    """Every property folds away, so CBMC writes `p cnf 0 0`. That has a solution and must not read as refuted."""
    source = "int same(int a)\n{\n\treturn a;\n}\n"
    root = custom_case(tmp_path / "case", source, source, ["same"], assertions=["same.folded"], harness='    (void)same(a);\n    __CPROVER_assert(1 == 1, "same.folded");\n')
    receipt = cases.check(root, "fixed", tmp_path / "out", cbmc=CBMC, certify_with=(CADICAL, LRAT_CHECK))
    assert receipt["verdict"] == "complete" and receipt["certificate"]["status"] == "no_formula"
    assert (receipt["certificate"]["variables"], receipt["certificate"]["clauses"]) == (0, 0) and "proof_sha256" not in receipt["certificate"]


@certifying
@pytest.mark.parametrize("damage", ["flipped", "hint", "truncated", "empty", "other"])
def test_a_damaged_proof_is_refused_by_the_real_checker(tmp_path, damage):
    report, out = export_and_solve(tmp_path, write_case(tmp_path / "case"), "fixed")
    assert report["status"] == "verified"
    assert cases.check_proof(LRAT_CHECK, "formula.cnf", "proof.lrat", out, 60)["accepted"]
    lines = (out / "proof.lrat").read_text().splitlines()
    additions = [index for index, line in enumerate(lines) if " d " not in line and len(line.split()) > 4]
    middle = additions[len(additions) // 2]
    fields = lines[middle].split()
    if damage == "flipped":
        fields[1] = str(-int(fields[1]))
        lines[middle] = " ".join(fields)
    elif damage == "hint":
        fields[fields.index("0") + 1] = "999999999"
        lines[middle] = " ".join(fields)
    elif damage == "truncated":
        lines = lines[:len(lines) // 2]
    elif damage == "empty":
        lines = []
    elif damage == "other":
        other, other_out = export_and_solve(tmp_path, custom_case(tmp_path / "loop", TWO, TWO, ["sum", "count"], **TWO_CASE), "fixed", 21)
        assert other["status"] == "verified"
        lines = (other_out / "proof.lrat").read_text().splitlines()
    (out / "bad.lrat").write_text("\n".join(lines) + "\n")
    assert not cases.check_proof(LRAT_CHECK, "formula.cnf", "bad.lrat", out, 60)["accepted"]


@needs_native
def test_the_case_gate_describes_itself_in_the_receipt_when_tools_are_absent(tmp_path):
    receipt = cases.check(write_case(tmp_path / "case"), "fixed", tmp_path / "out", cbmc="definitely-absent-cbmc", certify_with=("a", "b"))
    assert receipt["verdict"] == "absent" and "certificate" not in receipt


@pytest.mark.parametrize("models", [["nothing"], ["string", "string"], ["ctype", "ctype_strict"], "string"])
def test_a_bad_list_of_models_is_refused(tmp_path, models):
    with pytest.raises(ValueError, match="models"):
        cases.load(write_case(tmp_path / "case", models=models))


def test_the_guide_names_every_key_a_case_may_hold_and_every_list_the_gate_keeps_apart():
    """t/NATIVE-CASES.md is what a case is written from, and what a receipt is read with."""
    guide = (Path(cases.__file__).parent / "NATIVE-CASES.md").read_text()

    def function(module, name):
        return next(node for node in ast.walk(ast.parse(Path(module.__file__).read_text())) if isinstance(node, ast.FunctionDef) and node.name == name)
    keys = set()
    for node in ast.walk(function(cases, "load")):
        if isinstance(node, ast.Assign) and [getattr(target, "id", None) for target in node.targets] in (["required"], ["optional"]):
            keys |= ast.literal_eval(node.value)
    # What the gate lists beside the harness's own assumption goals, in a receipt: detail["..."] = ...
    lists = {node.targets[0].slice.value for node in ast.walk(function(native, "interpret")) if isinstance(node, ast.Assign)
             and isinstance(node.targets[0], ast.Subscript) and getattr(node.targets[0].value, "id", None) == "detail"}
    assert {"format", "models", "object_bits"} <= keys and "library_assumption_goals" in lists
    missing = sorted(name for name in keys | lists if f"`{name}`" not in guide)
    assert not missing, missing


def test_each_model_file_is_present_and_written_without_assumptions_or_intrinsics():
    for name in cases.MODELS:
        text = (cases.MODELS_DIRECTORY / f"{name}.c").read_text()
        assert "__CPROVER" not in text.split("*/", 1)[1], name   # they have to compile natively, to be compared with the C library


def test_the_ctype_tables_are_what_the_generator_writes(tmp_path):
    """Generated files must not drift from their generator. The generator writes beside itself, so run a copy."""
    shutil.copy(cases.MODELS_DIRECTORY / "make_ctype.py", tmp_path / "make_ctype.py")
    done = subprocess.run([sys.executable, str(tmp_path / "make_ctype.py")], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    for name in ("ctype.c", "ctype_strict.c"):
        assert (tmp_path / name).read_bytes() == (cases.MODELS_DIRECTORY / name).read_bytes()


@pytest.mark.skipif(not sys.platform.startswith("linux") or shutil.which("gcc") is None, reason="the comparison is with glibc")
def test_the_models_agree_with_the_c_library_on_a_small_domain(tmp_path):
    """The full domain is in t/PREDICT-2026-11-05-native-models.md. This is the same program with short strings."""
    done = subprocess.run([sys.executable, str(cases.MODELS_DIRECTORY / "cross_check.py"), "--out", str(tmp_path / "out"), "--string-length", "3", "--set-length", "2",
                           "--number-length", "2", "--sanitized-number-length", "1"], capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stdout[-1500:] + done.stderr[-500:]
    report = json.loads((tmp_path / "out" / "cross-check.json").read_text())
    assert report["runs"]["plain"]["counts"]["different"] == 0 and report["runs"]["plain"]["counts"]["compared"] > 10000
    assert report["runs"]["sanitized"]["counts"]["different"] == 0


PARSE = "long parse(const char *s)\n{\n\tchar *end;\n\tlong v = strtol(s, &end, 2);\n\treturn end == s ? -1 : v;\n}\n"
PARSE_FIELDS = dict(prelude="#include <stdlib.h>\n", inputs=[{"name": "c", "type": "char"}], assertions=["parse.binary"],
                    harness='    (void)c;\n    __CPROVER_assert(parse("12") == 1 && parse("+") == -1, "parse.binary");\n', unwind=6)


@real
def test_the_stdlib_model_gives_the_right_answer_where_the_cbmc_model_does_not(tmp_path):
    """In base 2, "12" is 1 and the number ends at the 2. CBMC 6.11.0's model takes the 2 as a digit and gives 4."""
    alone = custom_case(tmp_path / "alone", PARSE, PARSE, ["parse"], **PARSE_FIELDS)
    wrong = cases.check(alone, "fixed", tmp_path / "alone-out", cbmc=CBMC)
    assert wrong["verdict"] == "counterexample"
    assert {witness["status"] for witness in wrong["native_replay"]["witnesses"]} == {"not_reproduced"}  # the real strtol disagrees with the model
    linked = custom_case(tmp_path / "linked", PARSE, PARSE, ["parse"], models=["stdlib"], **PARSE_FIELDS)
    right = cases.check(linked, "fixed", tmp_path / "linked-out", cbmc=CBMC)
    assert right["verdict"] == "complete" and set(right["models"]) == {"stdlib"}
    assert (tmp_path / "linked-out" / "model_stdlib.c").exists() and "model_stdlib.c" in right["stages"]["coverage"]["arguments"]


DIGIT = "int digit(int c)\n{\n\treturn isdigit(c) != 0;\n}\n"
DIGIT_FIELDS = dict(prelude="#include <ctype.h>\n", inputs=[{"name": "c", "type": "unsigned char"}], assertions=["digit.exact"], unwind=2,
                    harness='    __CPROVER_assert(digit(c) == (c >= 48 && c <= 57), "digit.exact");\n')


@real
def test_the_ctype_macros_of_glibc_run_with_the_model_and_stop_without_it(tmp_path):
    alone = custom_case(tmp_path / "alone", DIGIT, DIGIT, ["digit"], **DIGIT_FIELDS)
    receipt = cases.check(alone, "fixed", tmp_path / "alone-out", cbmc=CBMC)
    assert receipt["verdict"] == "incomplete" and "__ctype_b_loc" in receipt["reason"]
    linked = custom_case(tmp_path / "linked", DIGIT, DIGIT, ["digit"], models=["ctype"], **DIGIT_FIELDS)
    assert cases.check(linked, "fixed", tmp_path / "linked-out", cbmc=CBMC)["verdict"] == "complete"


@real
def test_a_negative_char_is_undefined_by_c_and_only_the_strict_table_says_so(tmp_path):
    """isdigit of a negative char other than EOF is undefined by C11 7.4, and glibc tolerates it."""
    harness = '    __CPROVER_assert(digit((char)c) == (c >= 48 && c <= 57), "digit.exact");\n'
    fields = {**DIGIT_FIELDS, "harness": harness}
    tolerant = custom_case(tmp_path / "tolerant", DIGIT, DIGIT, ["digit"], models=["ctype"], **fields)
    assert cases.check(tolerant, "fixed", tmp_path / "tolerant-out", cbmc=CBMC)["verdict"] == "complete"
    strict = custom_case(tmp_path / "strict", DIGIT, DIGIT, ["digit"], models=["ctype_strict"], **fields)
    receipt = cases.check(strict, "fixed", tmp_path / "strict-out", cbmc=CBMC)
    assert receipt["verdict"] == "counterexample"
    assert {witness["status"] for witness in receipt["native_replay"]["witnesses"]} == {"not_reproduced"}  # by design: glibc tolerates it
    casted = dict(fields, harness='    __CPROVER_assert(digit((unsigned char)(char)c) == (c >= 48 && c <= 57), "digit.exact");\n')
    fixed = custom_case(tmp_path / "fixed", DIGIT, DIGIT, ["digit"], models=["ctype_strict"], **casted)
    assert cases.check(fixed, "fixed", tmp_path / "fixed-out", cbmc=CBMC)["verdict"] == "complete"


COUNT = "unsigned leading(const char *s)\n{\n\treturn (unsigned)strspn(s, \"ab\");\n}\n"


@real
def test_a_string_model_reads_one_byte_at_a_time_so_it_finds_a_missing_terminator(tmp_path):
    fields = dict(prelude="#include <string.h>\n", models=["string"], assertions=["count.bound"], unwind=6)
    sound = custom_case(tmp_path / "sound", COUNT, COUNT, ["leading"], inputs=[{"name": "t", "type": "char", "string": {"max": 3}}],
                        harness='    __CPROVER_assert(leading(t) <= t_len, "count.bound");\n', **fields)
    assert cases.check(sound, "fixed", tmp_path / "sound-out", cbmc=CBMC)["verdict"] == "complete"
    # The same bytes in an array with no terminator: strspn runs off the end of the object.
    broken = custom_case(tmp_path / "broken", COUNT, COUNT, ["leading"], inputs=[{"name": "t", "type": "char", "array": {"min": 1, "max": 3}}],
                         harness='    __CPROVER_assert(leading(t) <= t_len, "count.bound");\n', **fields)
    receipt = cases.check(broken, "fixed", tmp_path / "broken-out", cbmc=CBMC)
    assert receipt["verdict"] == "counterexample"
    assert "memory_error" in {witness["status"] for witness in receipt["native_replay"]["witnesses"]}


@certifying
def test_a_verdict_that_rests_on_a_model_can_still_be_certified(tmp_path):
    linked = custom_case(tmp_path / "linked", PARSE, PARSE, ["parse"], models=["stdlib"], **PARSE_FIELDS)
    receipt = cases.check(linked, "fixed", tmp_path / "out", cbmc=CBMC, certify_with=(CADICAL, LRAT_CHECK))
    assert receipt["verdict"] == "complete" and receipt["certificate"]["status"] in ("verified", "no_formula")


@real
def test_find_bounds_sees_the_loops_inside_a_model(tmp_path):
    fields = dict(prelude="#include <string.h>\n", models=["string"], assertions=["count.bound"], inputs=[{"name": "t", "type": "char", "string": {"max": 3}}],
                  harness='    __CPROVER_assert(leading(t) <= t_len, "count.bound");\n')
    found = cases.find_bounds(custom_case(tmp_path / "case", COUNT, COUNT, ["leading"], **fields), tmp_path / "bounds", cbmc=CBMC)
    assert found["found"] and any(key.startswith(("strspn", "dawnr_in_set")) for key in found["unwindset"])


FIRST = "int first(const char *s, unsigned n)\n{\n\t(void)n;\n\treturn s[0];\n}\n"
EMPTY_FIELDS = dict(inputs=[{"name": "s", "type": "char", "array": {"max": 2}}], assertions=["first.ran"], harness='    (void)first(s, s_len);\n    __CPROVER_assert(1 == 1, "first.ran");\n')


@real
def test_a_read_from_an_empty_input_fails_natively_as_it_does_in_the_model(tmp_path):
    """ASan gives malloc(0) one readable byte, so this read passed natively until that byte was poisoned."""
    root = custom_case(tmp_path / "case", FIRST, FIRST, ["first"], **EMPTY_FIELDS)
    receipt = cases.check(root, "fixed", tmp_path / "out", cbmc=CBMC)
    assert receipt["verdict"] == "counterexample"
    replayed = receipt["native_replay"]["witnesses"]
    assert replayed and all(witness["arrays"]["s"]["length"] == 0 for witness in replayed)
    assert {witness["status"] for witness in replayed} == {"memory_error"} and "use-after-poison" in replayed[0]["detail"]["sanitizer"]


@pytest.mark.skipif(not have_sanitizers(), reason="needs the Linux native sandbox and a compiler with sanitizers")
def test_an_empty_input_can_still_be_freed_and_the_code_under_check_keeps_the_real_malloc(tmp_path):
    source = "char *copy(const char *s, unsigned n)\n{\n\tchar *out = malloc(n + 1);\n\tif (out) { memcpy(out, s, n); out[n] = 0; }\n\treturn out;\n}\n"
    fields = dict(prelude="#include <stdlib.h>\n#include <string.h>\n", inputs=[{"name": "s", "type": "char", "array": {"max": 2}}], assertions=["copy.ran"],
                  harness='    char *c = copy(s, s_len);\n    free(c);\n    free(s);\n    __CPROVER_assert(1 == 1, "copy.ran");\n')
    root = custom_case(tmp_path / "case", source, source, ["copy"], **fields)
    case = cases.load(root)
    _, _, parts = cases.build_unit(case, "fixed", root)
    (tmp_path / "out").mkdir()
    bits = {"s_len": {"width": 32, "hex": "0"}, "s_e0": {"width": 8, "hex": "61"}, "s_e1": {"width": 8, "hex": "62"}}
    report = cases.replay(case, parts, [{"property": "p", "inputs": bits}], tmp_path / "out", "gcc", 60)
    assert report["compile"]["exit"] == 0 and report["witnesses"][0]["status"] == "not_reproduced"   # free of an empty input is no report


@posix
def test_the_object_bits_of_a_case_reach_every_cbmc_stage(tmp_path):
    cbmc = tool(tmp_path / "fake-cbmc", '[ "$1" = "--version" ] && { echo "6.11.0 (cbmc-6.11.0)"; exit 0; }\necho "[]"\n')
    receipt = cases.check(write_case(tmp_path / "case", object_bits=12), "fixed", tmp_path / "out", cbmc=cbmc)
    for stage in ("inventory", "coverage", "checking"):
        arguments = receipt["stages"][stage]["arguments"]
        assert arguments[arguments.index("--object-bits") + 1] == "12", stage
    plain = cases.check(write_case(tmp_path / "plain"), "fixed", tmp_path / "plain-out", cbmc=cbmc)
    assert all("--object-bits" not in stage["arguments"] for stage in plain["stages"].values())


def logging_cbmc(path):
    """A stand-in cbmc that writes a formula when asked for one."""
    return tool(path, '[ "$1" = "--version" ] && { echo "6.11.0 (cbmc-6.11.0)"; exit 0; }\n'
                      'while [ $# -gt 1 ]; do [ "$1" = "--outfile" ] && printf "p cnf 2 3\\n1 0\\n" > "$2"; shift; done\necho "[]"\n')


RUNS = ["the gate", "the bounds search", "the fixture check's model size", "the fixture check's formula of the original"]


def commands_of(tmp_path, run, **fields):
    """The commands a stand-in cbmc gets from one run over a case: the gate's stages, the bounds search, or one of the
    fixture check's own."""
    cbmc = logging_cbmc(tmp_path / "fake-cbmc")
    _, solver, checker = fake_tools(tmp_path / "tools")
    root, out = write_case(tmp_path / "case", **fields), tmp_path / "out"
    if run == "the gate":
        receipt = cases.check(root, "fixed", out, cbmc=cbmc)
        return [stage["arguments"] for stage in receipt["stages"].values()]
    elif run == "the bounds search":
        summary = cases.find_bounds(root, out, cbmc=cbmc)
        return [attempt["arguments"] for attempt in summary["attempts"]]
    elif run == "the fixture check's model size":
        result = fixture_check.model_size(root, out, cbmc, 4, {}, 30, 1024, "minisat2")
        return [result["arguments"]]
    else:
        result = fixture_check.original_formula(root, out, argparse.Namespace(cbmc=cbmc, cadical=solver, lrat_check=checker, timeout=30, memory_limit_mb=1024))
        return [result["arguments"]]


@posix
@pytest.mark.parametrize("run", RUNS)
def test_every_cbmc_command_of_a_case_has_its_object_bits(tmp_path, run):
    calls = commands_of(tmp_path, run, object_bits=12)
    assert calls and all(call[call.index("--object-bits") + 1] == "12" if "--object-bits" in call else False for call in calls), calls


@posix
@pytest.mark.parametrize("run", RUNS)
def test_every_cbmc_command_of_a_case_links_its_models(tmp_path, run):
    calls = commands_of(tmp_path, run, models=["string"])
    assert calls and all("model_string.c" in call for call in calls), calls


FLAT = ("int fill(void)\n{\n\tint total = 0;\n" + "\t{ int *p = malloc(sizeof *p); if (!p) { return -1; } *p = 1; total += *p; free(p); }\n" * 300
        + "\treturn total;\n}\n")
FLAT_FIELDS = dict(prelude="#include <stdlib.h>\n", assertions=["fill.counted"],
                   harness='    (void)a;\n    int got = fill();\n    __CPROVER_assert(got == 300 || got == -1, "fill.counted");\n')


@real
def test_past_256_addressed_objects_the_bounds_search_and_the_model_size_take_the_object_bits_too(tmp_path):
    """300 allocations and no loop: the search has nothing to raise, and stops on the object limit unless the case
    raises it."""
    default = custom_case(tmp_path / "default", FLAT, FLAT, ["fill"], **FLAT_FIELDS)
    assert cases.find_bounds(default, tmp_path / "default-bounds", cbmc=CBMC)["reason"] == "stopped: exit 6"
    assert fixture_check.model_size(default, tmp_path / "default-size", CBMC, 2, {}, 120, 4096, "minisat2")["exit"] == 6
    raised = custom_case(tmp_path / "raised", FLAT, FLAT, ["fill"], object_bits=10, **FLAT_FIELDS)
    assert cases.find_bounds(raised, tmp_path / "raised-bounds", cbmc=CBMC)["found"]
    assert fixture_check.model_size(raised, tmp_path / "raised-size", CBMC, 2, {}, 120, 4096, "minisat2")["exit"] == 0


MANY = ("int fill(unsigned n)\n{\n\tint total = 0;\n\tfor (unsigned i = 0; i < n; ++i) {\n\t\tint *p = malloc(sizeof *p);\n"
        "\t\tif (!p) { return -1; }\n\t\t*p = 1;\n\t\ttotal += *p;\n\t\tfree(p);\n\t}\n\treturn total;\n}\n")
MANY_FIELDS = dict(prelude="#include <stdlib.h>\n", assertions=["fill.counted"], unwind=301,
                   harness='    (void)a;\n    int got = fill(300);\n    __CPROVER_assert(got == 300 || got == -1, "fill.counted");\n')


@real
def test_past_256_addressed_objects_a_case_asks_for_more_object_bits(tmp_path):
    """CBMC 6.11.0 gives 8 bits of a pointer to the object by default, so a 257th object is a tool error."""
    default = custom_case(tmp_path / "default", MANY, MANY, ["fill"], **MANY_FIELDS)
    receipt = cases.check(default, "fixed", tmp_path / "default-out", cbmc=CBMC)
    assert receipt["verdict"] == "tool_error" and "too many addressed objects" in receipt["reason"]
    raised = custom_case(tmp_path / "raised", MANY, MANY, ["fill"], object_bits=10, **MANY_FIELDS)
    assert cases.check(raised, "fixed", tmp_path / "raised-out", cbmc=CBMC)["verdict"] == "complete"


TWICE = "static int twice(int a)\n{\n\treturn a * 2;\n}\n"
THRICE = "static int thrice(int a)\n{\n\treturn a * 3;\n}\n"
# A call through a pointer that may hold either of two functions, and one through a pointer only one function can be in.
# Each original gets one function wrong.
THROUGH_POINTERS = {
    "several targets": ("", TWICE + THRICE + "int apply(int a, int which)\n{\n\tint (*op)(int) = which ? twice : thrice;\n\treturn op(a);\n}\n",
                        ["twice", "thrice", "apply"], "a * 3", "a * 4", "apply(a, w) == (w ? a * 2 : a * 3)"),
    "one target": ("struct ops { int (*op)(int); };\n", TWICE + "int apply(int a, int which)\n{\n\tstruct ops table = { twice };\n\t(void)which;\n\treturn table.op(a);\n}\n",
                   ["twice", "apply"], "a * 2", "a * 3", "apply(a, w) == a * 2"),
}


@real
@pytest.mark.parametrize("label", list(THROUGH_POINTERS))
def test_a_call_through_a_function_pointer_gets_the_controls_of_any_case(tmp_path, label):
    prelude, fixed, names, right, wrong, claim = THROUGH_POINTERS[label]
    root = custom_case(tmp_path / "case", fixed.replace(right, wrong), fixed, names, prelude=prelude, assumptions=1, assertions=["apply.result"],
                       inputs=[{"name": "a", "type": "int"}, {"name": "w", "type": "int"}],
                       harness=f'    __CPROVER_assume(a >= -1000 && a <= 1000);\n    __CPROVER_assert({claim}, "apply.result");\n')
    summary = cases.suite(root, tmp_path / "suite", cbmc=CBMC)
    assert summary["ok"] and [row["verdict"] for row in summary["rows"]] == ["counterexample", "complete", "vacuous"], summary["rows"]
    receipt = json.loads((tmp_path / "suite" / "fixed" / "receipt.json").read_text())
    assert len(receipt["function_pointer_assumption_goals"]) == 2 and len(receipt["assumption_goals"]) == 2 * 2


PUT = "void put_u32(unsigned char *tab, unsigned val)\n{\n\tmemcpy(tab, &val, sizeof(val));\n}\n"


@real
def test_a_memcpy_expanded_in_place_gets_the_controls_of_any_case(tmp_path):
    """The original copies one byte too few."""
    root = custom_case(tmp_path / "case", PUT.replace("sizeof(val)", "sizeof(val) - 1"), PUT, ["put_u32"], prelude="#include <string.h>\n",
                       inputs=[{"name": "a", "type": "unsigned int"}], assertions=["put.bytes"],
                       harness='    unsigned char tab[4] = {0};\n    put_u32(tab, a);\n    __CPROVER_assert(tab[3] == (unsigned char)(a >> 24), "put.bytes");\n')
    summary = cases.suite(root, tmp_path / "suite", cbmc=CBMC)
    assert summary["ok"] and [row["verdict"] for row in summary["rows"]] == ["counterexample", "complete", "vacuous"], summary["rows"]
    receipt = json.loads((tmp_path / "suite" / "fixed" / "receipt.json").read_text())
    assert len(receipt["coverage_goals_that_are_not_assumptions"]) == 3 and len(receipt["assumption_goals"]) == 2


# A callee defined in another file of the project: `linked` names project files that are compiled as units of their own beside unit.c.
CALLER = "int twice_plus(int a)\n{\n\treturn twice(a) + 1;\n}\n"
CALLEE = "int twice(int a)\n{\n\treturn a < 0 ? 0 : a > 1000 ? 2000 : a * 2;\n}\n"
FAULTY_CALLEE = "int twice(int a)\n{\n\tint table[4] = {0, 1, 2, 3};\n\treturn table[a & 7];\n}\n"
LINKED_HARNESS = '    __CPROVER_assume(a >= 0 && a < 1000);\n    __CPROVER_assert(twice_plus(a) == 2 * a + 1, "twice.value");\n'


def linked_case(root: Path, callees: dict | None = None, **changes) -> Path:
    """A caller whose callee `twice` is declared in the prelude and defined, when asked, in a file linked beside the unit."""
    root.mkdir()
    (root / "original.c").write_bytes(CALLER.encode())
    entries = []
    for index, (path, text) in enumerate((callees or {}).items()):
        (root / f"linked_{index}.c").write_bytes(text.encode())
        entries.append({"file": f"linked_{index}.c", "sha256": native.digest(text), "path": path})
    case = {"format": cases.FORMAT, "id": "synthetic-linked", "repository": "example/synthetic", "path": "caller.c", "machine": "LP64",
            "sources": {"original": {"file": "original.c", "sha256": native.digest(CALLER), "revision": "synthetic", "definitions": [{"name": "twice_plus", "line": 1, "end_line": 4}]}},
            "prelude": "int twice(int);\n", "inputs": [{"name": "a", "type": "int"}], "harness": LINKED_HARNESS, "assertions": ["twice.value"], "assumptions": 1, "loops": 0}
    if callees is not None:
        case["linked"] = entries
    case.update(changes)
    (root / "case.json").write_text(json.dumps(case))
    return root


@real
def test_a_callee_in_a_linked_file_has_its_body_and_the_verdict_is_complete(tmp_path):
    without = cases.check(linked_case(tmp_path / "without"), "original", tmp_path / "without-out", cbmc=CBMC)
    assert without["verdict"] == "incomplete" and "twice" in without["reason"]
    root = linked_case(tmp_path / "with", {"src/twice.c": CALLEE})
    receipt = cases.check(root, "original", tmp_path / "with-out", cbmc=CBMC)
    assert receipt["verdict"] == "complete", receipt["reason"]
    assert receipt["linked"] == [{"file": "linked_0.c", "sha256": native.digest(CALLEE), "path": "src/twice.c"}]
    for stage in ("inventory", "coverage", "checking"):
        arguments = receipt["stages"][stage]["arguments"]
        assert arguments[:2] == ["unit.i", "linked_0.i"], (stage, arguments)
    assert (tmp_path / "with-out" / "linked_0.c").read_text() == CALLEE


@real
def test_a_fault_in_a_linked_callee_is_a_witness_the_native_replay_confirms_through_the_linked_file(tmp_path):
    root = linked_case(tmp_path / "case", {"src/twice.c": FAULTY_CALLEE})
    receipt = cases.check(root, "original", tmp_path / "out", cbmc=CBMC)
    assert receipt["verdict"] == "counterexample", receipt["reason"]
    statuses = {witness["status"] for witness in receipt["native_replay"]["witnesses"]}
    # UBSan reports the index before AddressSanitizer reports the object; a witness that stays in range fails the harness's own assertion.
    assert "undefined_behavior" in statuses and statuses <= {"undefined_behavior", "assertion_failed"} and cases.confirmed(receipt) > 0
    assert receipt["native_replay"]["compile"]["arguments"][-4:-1] == ["replay.i", "linked_0.native.i", "-o"]


@pytest.mark.parametrize("entries", [
    {"file": "linked_0.c"}, "linked_0.c", [{"file": "linked_0.c", "sha256": "0" * 64}], [{"file": "linked_0.c", "sha256": "0" * 64, "path": "a.c", "extra": 1}],
    [{"file": "../linked_0.c", "sha256": "0" * 64, "path": "a.c"}], [{"file": "unit.c", "sha256": "0" * 64, "path": "a.c"}], [{"file": "model_string.c", "sha256": "0" * 64, "path": "a.c"}],
    [{"file": "linked_0.c", "sha256": "0" * 64, "path": 7}], [{"file": "linked_0.c", "sha256": "0" * 64, "path": "a.c", "prelude_end": -1}],
    [{"file": "linked_0.c", "sha256": "0" * 64, "path": "a.c", "prelude_end": True}],
])
def test_a_malformed_list_of_linked_files_is_refused(tmp_path, entries):
    root = linked_case(tmp_path / "case", {"a.c": CALLEE}, linked=entries)
    with pytest.raises(ValueError, match="linked"):
        cases.load(root)


def test_two_linked_entries_may_not_name_one_file(tmp_path):
    root = linked_case(tmp_path / "case", {"a.c": CALLEE})
    case = json.loads((root / "case.json").read_text())
    case["linked"] = case["linked"] * 2
    (root / "case.json").write_text(json.dumps(case))
    with pytest.raises(ValueError, match="linked"):
        cases.load(root)


def test_load_refuses_a_linked_file_that_is_not_the_pinned_one(tmp_path):
    root = linked_case(tmp_path / "case", {"src/twice.c": CALLEE})
    assert cases.load(root)["linked"][0]["path"] == "src/twice.c"
    (root / "linked_0.c").write_bytes((CALLEE + "/* changed */\n").encode())
    with pytest.raises(ValueError, match="source mismatch: linked_0.c"):
        cases.load(root)
    (root / "linked_0.c").unlink()
    with pytest.raises(OSError):
        cases.load(root)


@needs_native
def test_a_case_with_no_linked_field_builds_what_it_always_built(tmp_path):
    root = linked_case(tmp_path / "case")
    case = cases.load(root)
    _, _, parts = cases.build_unit(case, "original", root)
    text = cases.replay_unit(case, parts)
    assert "dawnr_no_body" not in text and "no body" not in text
    assert "linked" not in parts and cases.link_project(parts, tmp_path) == ([], [])
    assert "linked" not in cases.check(root, "original", tmp_path / "out", cbmc="no-such-cbmc")


@real
def test_the_bounds_search_and_the_certificate_export_get_the_linked_files_too(tmp_path, monkeypatch):
    root = linked_case(tmp_path / "case", {"src/twice.c": CALLEE})
    bounds = cases.find_bounds(root, tmp_path / "bounds", cbmc=CBMC)
    assert bounds["found"], bounds["reason"]
    assert (tmp_path / "bounds" / "linked_0.c").exists()
    seen = []
    monkeypatch.setattr(cases, "certify", lambda executable, args, *rest: seen.append(args) or {"status": "verified"})
    receipt = cases.check(root, "original", tmp_path / "out", cbmc=CBMC, certify_with=("solver", "checker"))
    assert receipt["verdict"] == "complete" and seen[0][:2] == ["unit.i", "linked_0.i"]


@needs_native
@pytest.mark.parametrize("text, prelude_end, reason", [
    # a linked file could once define its own `abort`; now it may define no name the gate relies on, as the extracted text may not
    ("void abort(void)\n{\n}\n" + CALLEE, 0, "a name the gate relies on: abort"),
    ("int dprintf(int file, const char *format, ...)\n{\n\treturn 0;\n}\n" + CALLEE, 0, "a name the gate relies on: dprintf"),
    ("int dprintf;\n" + CALLEE, 0, "an object with a name the gate relies on: dprintf"),
    ("int dawnr_failed;\n" + CALLEE, 0, "a name of the gate's own"), ("int dawnr_failed;\n" + CALLEE, 1, "a name that is not allowed"),
    ("int harness(void)\n{\n\treturn 0;\n}\n" + CALLEE, 0, "called harness"), ("int main(void)\n{\n\treturn 0;\n}\n" + CALLEE, 0, "main"),
    ("int twice_plus(int a)\n{\n\treturn a;\n}\n" + CALLEE, 0, "defines twice_plus, which the unit defines too"),
    (CALLEE.replace("return a", "__CPROVER_assume(a == 0); return a"), 0, "reserved checker namespace"),
    ("#define CAT(a, b) a##b\n" + CALLEE.replace("return a", "CAT(__CPRO, VER_assume)(a == 0); return a"), 0, "reserved checker identifier"),
    ("int say(void) __asm__(\"dprintf\");\n" + CALLEE, 1, "a name that is not allowed: __asm__"), ("int say(void) __asm__(\"dprintf\");\n" + CALLEE, 0, "assembler"),
    ("static void first(void) __attribute__((constructor));\n" + CALLEE, 1, "constructor"), ("#pragma weak twice = dprintf\n" + CALLEE, 1, "pragma"),
    # GCC runs this operator and writes nothing for it, and the lines after it would pass for a system header's
    ("_Pragma(\"GCC system_header\")\nint say(void) __asm__(\"dprintf\");\n" + CALLEE, 2, "pragma GCC system_header"),
    ("#define HIDE _Pragma(\"GCC system_header\")\nHIDE\nint say(void) __asm__(\"dprintf\");\n" + CALLEE, 3, "pragma GCC system_header"),
    ("#include <string.h>\n" + CALLEE, 0, "include"), (CALLEE, 4, "its trusted part defines a function: twice"), (CALLEE, 99, "past its last line"),
    (CALLEE.replace("{\n", "{\n#ifdef __SANITIZE_ADDRESS__\n\ta = 0;\n#endif\n", 1), 0, "behaves differently"),
])
def test_a_linked_file_shares_nothing_with_the_gate(tmp_path, text, prelude_end, reason):
    entry = {"file": "linked_0.c", "sha256": native.digest(text), "path": "src/twice.c", "prelude_end": prelude_end}
    root = linked_case(tmp_path / "case", {"src/twice.c": text}, linked=[entry])
    with pytest.raises(ValueError, match="linked file src/twice.c.*" + re.escape(reason)):
        cases.build_unit(cases.load(root), "original", root)


@needs_native
def test_the_trusted_part_of_a_linked_file_may_pack_its_types_with_the_operator(tmp_path):
    text = "_Pragma(\"pack(push, 1)\")\ntypedef struct { char c; int i; } packed_t;\n_Pragma(\"pack(pop)\")\n" + CALLEE
    entry = {"file": "linked_0.c", "sha256": native.digest(text), "path": "src/twice.c", "prelude_end": 3}
    root = linked_case(tmp_path / "case", {"src/twice.c": text}, linked=[entry])
    _, _, parts = cases.build_unit(cases.load(root), "original", root)
    assert "#pragma pack(push, 1)" in parts["linked"][0]["checker"]


@needs_native
def test_the_checker_and_the_compiler_get_a_linked_file_as_gcc_wrote_it(tmp_path):
    text = "#include <string.h>\ntypedef enum { LOW, HIGH } level_t;\nstatic int own(level_t level)\n{\n\tif (level > 7) { __builtin_unreachable(); }\n\treturn level == HIGH;\n}\n" + CALLEE
    entry = {"file": "linked_0.c", "sha256": native.digest(text), "path": "src/twice.c", "prelude_end": 2}
    root = linked_case(tmp_path / "case", {"src/twice.c": text}, linked=[entry])
    case = cases.load(root)
    _, scope, parts = cases.build_unit(case, "original", root)
    linked = parts["linked"][0]
    assert linked["defines"] == ["twice"] and linked["source"] == text
    assert "dawnr_stop__builtin_unreachable()" in linked["checker"] and "dawnr_stop__builtin_unreachable()" in linked["native"]
    assert scope["linked_preprocessed"] == [{"file": "linked_0.c", "checker_sha256": native.digest(linked["checker"]), "native_sha256": native.digest(linked["native"])}]
    names, identities = cases.link_project(parts, tmp_path)
    assert names == ["linked_0.i"] and (tmp_path / "linked_0.i").read_text() == linked["checker"] and (tmp_path / "linked_0.native.i").read_text() == linked["native"]
    assert identities == [{"file": "linked_0.c", "sha256": native.digest(text), "path": "src/twice.c"}]


STUBBED = "int twice_plus(int a)\n{\n\treturn a == 1 ? missing(a) : a;\n}\n"
STUBBED_HARNESS = '    (void)twice_plus(a);\n    __CPROVER_assert(1 == 1, "stub.ran");\n'


def stubbed_case(root: Path, **changes) -> Path:
    root = linked_case(root, {}, **{"prelude": "int missing(int);\n", "harness": STUBBED_HARNESS, "assertions": ["stub.ran"], "assumptions": 0, **changes})
    (root / "original.c").write_bytes(STUBBED.encode())
    case = json.loads((root / "case.json").read_text())
    case["sources"]["original"]["sha256"] = native.digest(STUBBED)
    (root / "case.json").write_text(json.dumps(case))
    return root


@real
@pytest.mark.skipif(not have_sanitizers(), reason="needs a native compiler with sanitizers")
def test_a_callee_with_no_body_anywhere_is_incomplete_and_the_native_replay_says_no_body(tmp_path):
    root = stubbed_case(tmp_path / "case")
    receipt = cases.check(root, "original", tmp_path / "out", cbmc=CBMC)
    assert receipt["verdict"] == "incomplete" and "missing" in receipt["reason"] and receipt["linked"] == []
    case = cases.load(root)
    _, _, parts = cases.build_unit(case, "original", root)
    out = tmp_path / "replay"
    out.mkdir()
    witness = lambda value: {"property": "x", "inputs": {"a": {"width": 32, "hex": value}}}
    report = cases.replay(case, parts, [witness("0"), witness("1")], out, "gcc", 60)
    assert [item["status"] for item in report["witnesses"]] == ["not_reproduced", "no_body"], report
    assert report["witnesses"][1]["detail"]["no_body"] == "missing" and report["stubbed"] == ["missing"]
    assert cases.confirmed({"native_replay": report}) == 0
    assert "native: no body: missing\n" in (out / "replay-1.stdout").read_text()
    assert report["witnesses"][1]["process"]["exit"] == cases.NO_BODY_EXIT
    assert (out / "nobody.c").exists() and report["stubs_sha256"] == native.digest((out / "nobody.c").read_text())


@pytest.mark.skipif(not have_sanitizers(), reason="needs a native compiler with sanitizers")
def test_with_no_linked_field_a_callee_with_no_body_still_does_not_link_natively(tmp_path):
    root = stubbed_case(tmp_path / "case")
    case = json.loads((root / "case.json").read_text())
    del case["linked"]
    (root / "case.json").write_text(json.dumps(case))
    case = cases.load(root)
    _, _, parts = cases.build_unit(case, "original", root)
    out = tmp_path / "replay"
    out.mkdir()
    report = cases.replay(case, parts, [{"property": "x", "inputs": {"a": {"width": 32, "hex": "1"}}}], out, "gcc", 60)
    assert report["compile"]["exit"] != 0 and report["witnesses"] == [] and "stubbed" not in report and not (out / "nobody.c").exists()


@pytest.mark.skipif(not have_sanitizers(), reason="needs a native compiler with sanitizers")
def test_an_undefined_data_symbol_is_not_stubbed(tmp_path):
    """A stub for `limit` would be code where the program reads an int: the link is left to fail."""
    root = stubbed_case(tmp_path / "case", prelude="int missing(int);\nextern int limit;\n")
    text = STUBBED.replace("return a == 1 ? missing(a) : a;", "return a == 1 ? missing(a) + limit : a;")
    (root / "original.c").write_bytes(text.encode())
    case = json.loads((root / "case.json").read_text())
    case["sources"]["original"]["sha256"] = native.digest(text)
    (root / "case.json").write_text(json.dumps(case))
    case = cases.load(root)
    _, _, parts = cases.build_unit(case, "original", root)
    out = tmp_path / "replay"
    out.mkdir()
    report = cases.replay(case, parts, [{"property": "x", "inputs": {"a": {"width": 32, "hex": "1"}}}], out, "gcc", 60)
    assert report["compile"]["exit"] != 0 and report["witnesses"] == [] and report["undefined_data"] == ["limit"]


@pytest.mark.parametrize("stderr, found", [
    ("/usr/bin/ld: /tmp/cc.o: in function `main':\nreplay.c:(.text+0x1a): undefined reference to `missing'\n"
     "/usr/bin/ld: replay.c:(.text+0x2b): undefined reference to `limit'\n/usr/bin/ld: replay.c:(.text+0x3c): undefined reference to `missing'\ncollect2: error: ld returned 1 exit status\n",
     ["limit", "missing"]),
    ("replay.c:3:1: error: unknown type name 'foo'\n", []),
])
def test_the_undefined_names_come_from_the_linkers_own_lines(stderr, found):
    assert cases.undefined_references(stderr) == found


@pytest.mark.parametrize("text, name, kind", [
    ("int missing(int);\nint f(int a)\n{\n    return missing(a);\n}\n", "missing", "function"),
    ("static int f(int a)\n{\n    return missing(a);\n}\nextern int missing();\n", "missing", "function"),
    ("extern long limit;\nint f(void)\n{\n    return (int)limit;\n}\n", "limit", "data"),
    ("extern int (*hook)(int);\nint f(int a)\n{\n    return hook(a);\n}\n", "hook", "data"),
    # a function pointer through a typedef is a variable, and it is called as a function is
    ("typedef void *(*alloc_t)(unsigned long);\nextern alloc_t allocate;\nvoid *f(void)\n{\n    return allocate(8);\n}\n", "allocate", "data"),
    ("extern int first, second;\nint f(void)\n{\n    return first + second;\n}\n", "second", "data"),
    ("extern int table[4];\nint f(void)\n{\n    return table[1];\n}\n", "table", "data"),
    # nothing declares it as a function: it is not given a stub
    ("int f(int a)\n{\n    return unknown(a);\n}\n", "unknown", "data"),
    ("int f(int a)\n{\n    return table.missing(a);\n}\n", "missing", "data"),
])
def test_an_undefined_name_is_a_function_only_when_the_text_declares_it_as_one(text, name, kind):
    functions, data = cases.split_undefined([name], text)
    assert (functions, data) == (([name], []) if kind == "function" else ([], [name]))


def test_a_prototype_written_over_two_lines_is_a_function_and_not_data():
    assert cases.split_undefined(["foo"], "int\nfoo (int x);\nint use(int a){return foo(a);}\n") == (["foo"], [])


def test_undefined_names_are_read_from_three_linkers():
    text = "ld.lld: error: undefined symbol: foo\n>>> referenced by a.c\nmold: error: undefined symbol: bar\na.c:(.text+0x5): undefined reference to `baz'\n"
    assert cases.undefined_references(text) == ["bar", "baz", "foo"]


# A case whose outer() calls inner() in a linked file. `prepare` starts no confined job of its own: GCC reads and compiles the text
# written here and nothing runs. It wants the GCC and the nm of the machine the job runs on, so its tests carry the same mark.
OUTER = "int outer(int a)\n{\n\treturn inner(a);\n}\n"
DECLARED = "int inner(int);\n"
SOUND = "int inner(int a)\n{\n\treturn a;\n}\n"
ABORTS = "int inner(int a)\n{\n\tif (a == 3) { abort(); }\n\treturn a;\n}\n"
RAN = '    (void)outer(a);\n    __CPROVER_assert(1 == 1, "outer.ran");\n'
STATIC_ABORT = (DECLARED + "static void abort(void) { }\n", "extern void abort(void);\n" + ABORTS, 1, RAN)


def outer_case(root, prelude, linked, prelude_end, harness):
    root.mkdir()
    (root / "source").write_text(OUTER)
    (root / "linked_0.c").write_text(linked)
    case = {"format": cases.FORMAT, "id": "outer-linked", "repository": "example/synthetic", "path": "outer.c", "machine": "LP64",
            "sources": {"original": {"file": "source", "sha256": native.digest(OUTER), "revision": "synthetic", "definitions": [{"name": "outer", "line": 1, "end_line": 4}]}},
            "prelude": prelude, "inputs": [{"name": "a", "type": "int"}], "harness": harness, "assertions": ["outer.ran"], "assumptions": 0, "loops": 0,
            "linked": [{"file": "linked_0.c", "sha256": native.digest(linked), "path": "src/inner.c", "prelude_end": prelude_end}]}
    (root / "case.json").write_text(json.dumps(case))
    return root


def prepare(root):
    return cases.prepared_unit(cases.load(root), "original", root, None)


def never_complete(root, out):
    """The gate refuses the case, or gives it another verdict than `complete`."""
    try:
        receipt = cases.check(root, "original", out, cbmc=CBMC)
    except ValueError:
        return
    assert receipt["verdict"] != "complete"


@needs_native
def test_a_plain_linked_file_is_prepared_and_every_stop_is_guarded(tmp_path):
    _, _, parts = prepare(outer_case(tmp_path / "case", DECLARED, SOUND, 0, RAN))
    assert parts["linked"][0]["defines"] == ["inner"] and "void abort(" in parts["stops"][0]


@needs_native
def test_a_static_stop_of_the_unit_leaves_the_linked_files_guarded(tmp_path):
    """A static abort is the unit's alone. Without the gate's, a linked file's abort was the checker's own, which ends the path with no failure."""
    _, _, parts = prepare(outer_case(tmp_path / "case", *STATIC_ABORT))
    assert "native.stop.abort" in parts["stops"][0]


@real
def test_a_linked_callee_that_aborts_is_no_complete_case_beside_a_static_abort(tmp_path):
    receipt = cases.check(outer_case(tmp_path / "case", *STATIC_ABORT), "original", tmp_path / "out", cbmc=CBMC)
    assert receipt["verdict"] == "counterexample"


TRUSTED = {
    "checker_only": ("#ifdef __CPROVER__\nvoid abort(void) { }\n#else\nvoid abort(void);\n#endif\n" + ABORTS, 5),
    "system_header_pragma": ("#pragma GCC system_header\nvoid abort(void) { }\n" + ABORTS, 2),
    "system_header_marker": ('# 1 "prelude.h" 3\nvoid abort(void) { }\n' + ABORTS, 2),
    # a real header is a file GCC did read, so its name alone does not give the line away
    "real_header_marker": ('#include <string.h>\n# 1 "/usr/include/string.h" 3\nvoid abort(void) { }\n' + ABORTS, 3),
    "real_header_static": ('#include <string.h>\n# 1 "/usr/include/string.h" 3\nstatic void abort(void) { }\n' + ABORTS, 3),
    "line_directive": ('#include <string.h>\n#line 1 "/usr/include/string.h"\nvoid abort(void) { }\n' + ABORTS, 3),
}


@needs_native
@pytest.mark.parametrize("name", TRUSTED)
def test_the_trusted_part_of_a_linked_file_defines_no_function_however_it_is_written(tmp_path, name):
    text, end = TRUSTED[name]
    with pytest.raises(ValueError, match="linked file src/inner.c"):
        prepare(outer_case(tmp_path / "case", DECLARED, text, end, RAN))


@real
@pytest.mark.parametrize("name", TRUSTED)
def test_a_trusted_part_that_replaces_a_stop_is_never_complete(tmp_path, name):
    never_complete(outer_case(tmp_path / "case", DECLARED, *TRUSTED[name], RAN), tmp_path / "out")


NOT_C = (DECLARED, "int inner(int a)\n{\n\tswitch (a) { case 1: return 1; case 1: return 2; }\n\treturn a;\n}\n", 0, RAN)


@needs_native
def test_a_linked_file_gcc_does_not_compile_is_refused(tmp_path):
    """The checker takes a duplicate case, and a complete case is never compiled natively afterwards."""
    with pytest.raises(ValueError, match="linked file src/inner.c: GCC does not compile it"):
        prepare(outer_case(tmp_path / "case", *NOT_C))


@real
def test_a_case_with_a_linked_file_gcc_does_not_compile_is_never_complete(tmp_path):
    never_complete(outer_case(tmp_path / "case", *NOT_C), tmp_path / "out")


OBJECTS = {"parentheses": ("int (dprintf);\n" + SOUND, 0), "function_pointer": ("int (*dprintf)(int, const char *, ...);\n" + SOUND, 0),
           "trusted_function_pointer": ("int (*dprintf)(int, const char *, ...);\n" + SOUND, 1), "harness": ("int (harness);\n" + SOUND, 0)}


@needs_native
@pytest.mark.parametrize("name", OBJECTS)
def test_a_linked_file_declares_no_object_with_a_name_the_wrappers_call(tmp_path, name):
    text, end = OBJECTS[name]
    with pytest.raises(ValueError, match="linked file src/inner.c: it defines a name the gate relies on"):
        prepare(outer_case(tmp_path / "case", DECLARED, text, end, RAN))


@needs_native
def test_a_sound_function_is_not_a_confirmed_memory_error(tmp_path):
    """The replay called the linked file's object as its dprintf, and the crash read as a confirmed witness."""
    root = outer_case(tmp_path / "case", DECLARED, *OBJECTS["function_pointer"], RAN)
    case = cases.load(root)
    try:
        _, _, parts = cases.build_unit(case, "original", root)
    except ValueError:
        return   # refused, which is right
    out = tmp_path / "replay"
    out.mkdir()
    report = cases.replay(case, parts, [{"property": "x", "inputs": {"a": {"width": 32, "hex": "0"}}}], out, "gcc", 60)
    assert cases.confirmed({"native_replay": report}) == 0, report["witnesses"]


SAME = '    __CPROVER_assert(outer(a) == %s, "outer.ran");\n'
TWICE = {
    "initialized_object": (DECLARED + "int limit = 1;\n", "int limit = 2;\nint inner(int a)\n{\n\treturn limit;\n}\n", 0, SAME % "limit"),
    "tentative_object": (DECLARED + "int limit;\n", "int limit = 2;\nint inner(int a)\n{\n\treturn limit;\n}\n", 0, SAME % "2"),
    "static_array_parameter": (DECLARED + "int size(int a[static 1]) { return 1; }\n", "int size(int a[static 1])\n{\n\treturn 2;\n}\nint inner(int a)\n{\n\treturn size(&a);\n}\n", 0, SAME % "size(&a)"),
    "extern_inline": (DECLARED + "extern inline int size(int a) { return 1; }\n", "extern inline int size(int a)\n{\n\treturn 2;\n}\nint inner(int a)\n{\n\treturn size(a);\n}\n", 0, SAME % "size(a)"),
    # an inline body with no external definition: the linker has none, and the checker gave one file's body to the other
    "inline_in_both": (DECLARED + "inline int size(int a) { return 1; }\n", "inline int size(int a)\n{\n\treturn 2;\n}\nint inner(int a)\n{\n\treturn size(a);\n}\n", 0, SAME % "size(a)"),
    "inline_in_the_unit": (DECLARED + "inline int size(int a) { return 1; }\n", "int size(int);\nint inner(int a)\n{\n\treturn size(a);\n}\n", 0, SAME % "1"),
}
# Names the linker keeps apart, or joins as C does.
APART = {
    "static_functions": (DECLARED + "static int size(int a) { return 1; }\n", "static int size(int a)\n{\n\treturn 2;\n}\nint inner(int a)\n{\n\treturn size(a);\n}\n", 0, SAME % "2"),
    "static_objects": (DECLARED + "static int limit = 1;\n", "static int limit = 2;\nint inner(int a)\n{\n\treturn limit;\n}\n", 0, SAME % "2"),
    "a_declared_object": (DECLARED + "extern int limit;\n", "int limit = 2;\nint inner(int a)\n{\n\treturn limit;\n}\n", 0, SAME % "limit"),
}


@needs_native
@pytest.mark.parametrize("name", TWICE)
def test_no_name_the_linker_and_the_checker_would_read_apart_reaches_the_checker(tmp_path, name):
    with pytest.raises(ValueError, match="linked file src/inner.c (defines|calls) (limit|size), which the unit"):
        prepare(outer_case(tmp_path / "case", *TWICE[name]))


@needs_native
@pytest.mark.parametrize("name", APART)
def test_a_name_each_file_keeps_to_itself_is_no_double_definition(tmp_path, name):
    _, _, parts = prepare(outer_case(tmp_path / "case", *APART[name]))
    assert parts["linked"][0]["defines"] == ["inner"] and "names" not in parts["linked"][0]


@real
@pytest.mark.parametrize("name", TWICE)
def test_a_case_whose_files_define_a_name_twice_is_never_complete(tmp_path, name):
    never_complete(outer_case(tmp_path / "case", *TWICE[name]), tmp_path / "out")


@real
@pytest.mark.parametrize("name", APART)
def test_a_case_whose_files_keep_their_names_apart_is_complete(tmp_path, name):
    receipt = cases.check(outer_case(tmp_path / "case", *APART[name]), "original", tmp_path / "out", cbmc=CBMC)
    assert receipt["verdict"] == "complete", receipt["reason"]


def test_a_fixture_whose_fix_fails_natively_has_no_verdict():
    rows = [{"variant": "original", "verdict": "counterexample"}, {"variant": "fixed", "verdict": "complete"}, {"variant": "vacuous", "verdict": "vacuous"}, {"variant": "fixed", "verdict": "incomplete"}]
    entry = {"case": "one", "ok": True, "rows": [dict(row) for row in rows]}
    fixture_check.settle(entry, {"status": "no_failure", "draws": 10})
    assert entry["ok"] and entry["rows"] == rows and "disagreement" not in entry and entry["sample"]["draws"] == 10
    fixture_check.settle(entry, {"status": "not_compiled"})
    assert entry["rows"] == rows and "disagreement" not in entry
    fixture_check.settle(entry, {"status": "failed_assertions", "failed_properties": ["one.value"]})
    assert [row["verdict"] for row in entry["rows"]] == ["counterexample", "disagreement", "vacuous", "incomplete"]
    assert entry["rows"][1]["checker_verdict"] == "complete" and "one.value" in entry["disagreement"] and not entry["ok"]
