"""Controls for finding a function's call sites and the arguments each passes."""
import os
from pathlib import Path
import shutil
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import caller_count as callers

needs_gcc = pytest.mark.skipif(shutil.which("gcc") is None or os.name != "posix", reason="needs a native compiler")

LIB_H = "int f(const unsigned char *buf, unsigned long n);\n"
LIB_C = """#include "lib.h"
/* f(comment, 1) */
static int (*fp)(const unsigned char *, unsigned long) = f;
int f(const unsigned char *buf, unsigned long n)
{
    return buf[0] + (int)n;
}
int use_a(void)
{
    unsigned char k[16];
    return f(k, sizeof(k));
}
int use_b(const unsigned char *p, unsigned long m)
{
    if (m == 0) return -1;
    return f(p, m);
}
"""
OTHER_C = """#include "missing_generated.h"
int use_c(void)
{
    return f((const unsigned char *)"ab", 2);
}
"""


def put(path, text):
    """Written with LF whatever the platform, so that a line is the same line everywhere."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def project(tmp_path):
    put(tmp_path / "src" / "lib.h", LIB_H)
    put(tmp_path / "src" / "lib.c", LIB_C)
    put(tmp_path / "src" / "other.c", OTHER_C)
    return tmp_path


def line_of(text, needle):
    return next(number for number, line in enumerate(text.splitlines(), 1) if needle in line)


def sites(tmp_path):
    return callers.call_sites(project(tmp_path), "f", [str(tmp_path / "src")], [])


def test_every_call_is_found_with_its_caller_and_arguments(tmp_path):
    found = {site["caller"]: site for site in sites(tmp_path)}
    assert set(found) == {"use_a", "use_b", "use_c"}
    assert found["use_b"]["arguments"] == ["p", "m"]
    assert found["use_b"]["caller_parameters"] == ["p", "m"]
    assert found["use_a"]["caller_parameters"] == []
    assert found["use_a"]["arguments"] == ["k", "sizeof(k)"]
    assert (found["use_a"]["file"], found["use_a"]["line"]) == ("src/lib.c", line_of(LIB_C, "return f(k"))
    assert (found["use_b"]["file"], found["use_b"]["line"]) == ("src/lib.c", line_of(LIB_C, "return f(p"))
    assert (found["use_c"]["file"], found["use_c"]["line"]) == ("src/other.c", line_of(OTHER_C, "return f("))
    assert "if (m == 0)" in found["use_b"]["body"] and found["use_b"]["body"].startswith("{")


def test_the_definition_a_declaration_a_comment_and_a_function_pointer_are_not_calls(tmp_path):
    assert len(sites(tmp_path)) == 3


def test_a_file_that_does_not_preprocess_is_read_as_text(tmp_path):
    found = {site["caller"]: site for site in sites(tmp_path)}
    assert found["use_c"]["expanded"] is False
    assert found["use_c"]["arguments"] == ['(const unsigned char *)"ab"', "2"]
    assert "unsigned char" in found["use_c"]["byte_types"]


def test_parameter_names_keep_order_and_skip_types():
    assert callers.parameter_names("const char *s, size_t n, int a[4], void (*cb)(int)") == ["s", "n", "a", "cb"]
    assert callers.parameter_names("void") == []
    assert callers.parameter_names("") == []
    assert callers.parameter_names("const unsigned char *, unsigned long, ...") == []


def test_a_parameter_named_like_its_tag_keeps_its_name_and_an_unnamed_tagged_one_has_none():
    assert callers.parameter_names("struct foo *foo, enum e e") == ["foo", "e"]
    assert callers.parameter_names("struct device *device, enum mode mode, int x") == ["device", "mode", "x"]
    assert callers.parameter_names("struct foo *foo, int n") == ["foo", "n"]
    assert callers.parameter_names("struct foo *, enum e") == []
    assert callers.parameter_names("struct foo *, enum e, int n") == ["n"]


def test_a_string_or_a_character_holding_a_comma_or_a_parenthesis_is_one_argument(tmp_path):
    put(tmp_path / "a.c", 'int g(void)\n{\n    return f("a,b)", \',\', h(1, 2), /* f(x) */ (int[]){3, 4}[0]);\n}\n')
    found = callers.call_sites(tmp_path, "f", [], [])
    assert len(found) == 1
    assert found[0]["arguments"] == ['"a,b)"', "','", "h(1, 2)", "(int[]){3, 4}[0]"]


def test_a_member_with_the_same_name_and_a_call_outside_a_function_are_not_sites(tmp_path):
    put(tmp_path / "a.c", "int x = f(1);\nint g(struct s *p)\n{\n    return p->f(1) + p.f(2);\n}\n")
    put(tmp_path / ".git" / "hooks" / "c.c", "int h(void) { return f(3); }\n")
    assert callers.call_sites(tmp_path, "f", [], []) == []


@needs_gcc
def test_a_file_that_preprocesses_is_marked_expanded(tmp_path):
    found = {site["caller"]: site for site in sites(tmp_path)}
    assert found["use_a"]["expanded"] is True
    assert "unsigned char" in found["use_a"]["byte_types"]
    assert found["use_b"]["line"] == line_of(LIB_C, "return f(p")
    assert found["use_c"]["expanded"] is False


@needs_gcc
def test_lines_follow_the_original_file_through_macros_and_headers(tmp_path):
    put(tmp_path / "w.h", "typedef unsigned char u8;\n#define CALL(x) f((x), 4)\nstatic inline int unrelated(void) { return f(0, 0); }\n")
    put(tmp_path / "a.c", '#include "w.h"\n\n\nint g(u8 *p)\n{\n    u8 q;\n    return CALL(p) + f(&q, 1);\n}\n')
    found = callers.call_sites(tmp_path, "f", [], [])
    assert [(site["line"], site["arguments"]) for site in found] == [(7, ["(p)", "4"]), (7, ["&q", "1"])]
    assert "u8" in found[0]["byte_types"]
