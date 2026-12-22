"""Controls for finding a function's call sites and the arguments each passes."""
import os
from pathlib import Path
import shutil
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import caller_count as callers
import domain_file
import native_run

NATIVE_REASON = native_run.unavailable()
needs_gcc = pytest.mark.skipif(bool(NATIVE_REASON), reason=NATIVE_REASON or "native execution is ready")

LIB_H = "int f(const unsigned char *buf, unsigned long n);\n"
LIB_C = """#include "lib.h"
/* f(comment, 1) */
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
    put(tmp_path / "src" / "ptr.c", "static int (*fp)(const unsigned char *, unsigned long) = f;\n")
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


# What a call passes, and the beliefs the callers share.

BYTES = ("char", "unsigned char", "signed char")


def site(body, arguments, caller_parameters=(), byte_types=BYTES):
    return {"file": "src/a.c", "line": 3, "caller": "c", "caller_parameters": list(caller_parameters), "arguments": arguments, "body": body,
            "expanded": True, "byte_types": list(byte_types)}


def kind_of(body, arguments, position, caller_parameters=()):
    return callers.classify(site(body, arguments, caller_parameters), position)


def bound_of(body):
    got = kind_of(body, ["p", "m"], 1, ["p", "m"])
    assert got["kind"] == "bounded", got
    return got["constraint"]["op"], got["constraint"]["value"]


def test_integer_constants_in_every_spelling():
    for text, value in (("16", 16), ("0x10u", 16), ("'A'", 65), ("010", 8), ("16UL", 16), ("(16)", 16), ("'\\n'", 10), ("'\\x41'", 65), ("-1", -1),
                        ("(unsigned long)16", 16)):
        got = kind_of("{ return f(k, %s); }" % text, ["k", text], 1)
        assert got["kind"] == "constant", text
        assert got["constraint"]["op"] == "==" and got["constraint"]["value"] == value, text
    assert kind_of("{ return f(k, 08); }", ["k", "08"], 1)["kind"] == "other"


def test_a_string_is_a_string_even_behind_a_cast():
    got = kind_of('{ return f("~1", \'/\'); }', ['"~1"', "'/'"], 0)
    assert got["kind"] == "string"
    assert got["constraint"]["op"] == "string" and got["constraint"]["value"] == "~1"
    assert kind_of("{ }", ['(const unsigned char *)"ab"', "2"], 0)["constraint"]["value"] == "ab"


def test_sizeof_of_a_local_byte_array_is_its_length_and_of_anything_else_is_unknown():
    for argument in ("sizeof(k)", "sizeof k", "sizeof ( k )"):
        got = kind_of("{ unsigned char k[16]; return f(k, %s); }" % argument, ["k", argument], 1)
        assert got["kind"] == "sizeof" and got["constraint"]["op"] == "==" and got["constraint"]["value"] == 16, argument
    got = kind_of("{ struct s v; return f(&v, sizeof(v)); }", ["&v", "sizeof(v)"], 1)
    assert got["kind"] == "sizeof" and got["constraint"] is None
    got = kind_of("{ int k[16]; return f(k, sizeof(k)); }", ["k", "sizeof(k)"], 1)
    assert got["kind"] == "sizeof" and got["constraint"] is None
    got = kind_of("{ unsigned char k[16]; return f(k, sizeof(k)); }", ["k", "sizeof(k)"], 1)
    assert got["constraint"]["value"] == 16
    got = callers.classify(site("{ uint8_t k[8]; return f(k, sizeof(k)); }", ["k", "sizeof(k)"], byte_types=(*BYTES, "uint8_t")), 1)
    assert got["constraint"]["value"] == 8
    got = kind_of("{ unsigned char k[4][4]; return f(k, sizeof(k)); }", ["k", "sizeof(k)"], 1)
    assert got["constraint"] is None


def test_a_value_a_named_function_returned_is_from_that_function():
    got = kind_of("{ size_t n = g(src); char *d = malloc(n); return f(src, d, n); }", ["src", "d", "n"], 2)
    assert got["kind"] == "from_call"
    assert got["constraint"]["op"] == "from_call" and got["constraint"]["value"] == "g"
    got = kind_of("{ size_t n = g(src) + 1; return f(src, n); }", ["src", "n"], 1)
    assert got["kind"] == "other"
    got = kind_of("{ size_t n; n = g(src); n += 2; return f(src, n); }", ["src", "n"], 1)
    assert got["kind"] == "other"


def test_an_early_exit_before_the_call_bounds_what_is_passed_on_the_safe_side():
    assert bound_of("{ if (m == 0) return -1; return f(p, m); }") == ("!=", 0)
    assert bound_of("{ if (!m) return -1; return f(p, m); }") == ("!=", 0)
    assert bound_of("{ if (m < 1) return -1; return f(p, m); }") == (">=", 1)
    assert bound_of("{ if (m > 64) goto out; f(p, m); out: return 0; }") == ("<=", 64)
    assert bound_of("{ if (64 < m) { err = 1; return -1; } return f(p, m); }") == ("<=", 64)
    assert bound_of("{ if (m == 0 || p == NULL) return -1; return f(p, m); }") == ("!=", 0)


def test_the_exit_must_be_a_guard_that_reaches_the_call_with_the_variable_unchanged():
    # The variable changes after the guard: no bound, and the parameter is no longer the caller's own, so the kind is `other`.
    for body in ("{ if (m == 0) return; m = m - 1; f(p, m); }",
                 "{ if (m == 0) return; m++; f(p, m); }",
                 "{ if (m == 0) return; g(&m); f(p, m); }",
                 "{ if (m == 0) { m = 1; } f(p, m); }",
                 "{ if (m == 0) return; else m = 3; f(p, m); }"):
        got = kind_of(body, ["p", "m"], 1, ["p", "m"])
        assert got["kind"] == "other" and got["constraint"] is None, body
    # The exit is not a guard of the call.
    for body in ("{ if (m == 0 && p) return; f(p, m); }",
                 "{ if (x) { if (m == 0) return; } f(p, m); }"):
        got = kind_of(body, ["p", "m"], 1, ["p", "m"])
        assert got["kind"] == "passthrough" and got["constraint"] is None, body


def test_an_enclosing_condition_bounds_what_is_passed():
    assert bound_of("{ if (m > 0) { return f(p, m); } return 0; }") == (">", 0)
    assert bound_of("{ while (m > 0) { f(p, m); m--; } }") == (">", 0)
    assert bound_of("{ if (m > 0 && p != NULL) return f(p, m); return 0; }") == (">", 0)
    assert bound_of("{ for (i = 0; m < 9; i++) { f(p, m); } }") == ("<", 9)
    got = kind_of("{ if (m > 0 || x) { return f(p, m); } }", ["p", "m"], 1, ["p", "m"])
    assert got["kind"] == "passthrough"
    got = kind_of("{ if (m > 0) { m = 0; return f(p, m); } }", ["p", "m"], 1, ["p", "m"])
    assert got["kind"] == "other" and got["constraint"] is None
    got = kind_of("{ if (m > 0) { g(); } return f(p, m); }", ["p", "m"], 1, ["p", "m"])
    assert got["kind"] == "passthrough"


def test_a_bound_is_only_taken_from_a_literal_and_for_the_variable_that_is_passed():
    got = kind_of("{ if (m > MAX) return -1; return f(p, m); }", ["p", "m"], 1, ["p", "m"])
    assert got["kind"] == "passthrough"
    got = kind_of("{ if (m == 0) return -1; return f(p, m + 1); }", ["p", "m + 1"], 1, ["p", "m"])
    assert got["kind"] == "other"


def test_a_caller_parameter_passed_straight_on_is_a_passthrough_and_a_computed_value_is_other():
    got = kind_of("{ return f(p, m); }", ["p", "m"], 1, ["p", "m"])
    assert got["kind"] == "passthrough" and got["constraint"] is None and got["detail"] == "parameter m of c"
    got = kind_of("{ int x = y * 2; return f(p, x); }", ["p", "x"], 1, ["p", "m"])
    assert got["kind"] == "other" and got["constraint"] is None
    assert kind_of("{ return f(p, (size_t)m); }", ["p", "(size_t)m"], 1, ["p", "m"])["kind"] == "other"


def test_an_unreadable_call_is_unreadable():
    for position in (0, 3):
        got = callers.classify(site("{ return f(; }", None), position)
        assert got["kind"] == "unreadable" and got["constraint"] is None
    assert kind_of("{ return f(k); }", ["k"], 1)["kind"] == "unreadable"


def test_a_site_is_read_where_it_stands_when_the_same_call_text_comes_twice(tmp_path):
    put(tmp_path / "a.c", "int g(const unsigned char *p, unsigned long m)\n{\n    f(p, m);\n    if (m == 0) return -1;\n    return f(p, m);\n}\n")
    first, second = callers.call_sites(tmp_path, "f", [], [])
    assert callers.classify(first, 1)["kind"] == "passthrough"
    got = callers.classify(second, 1)
    assert got["kind"] == "bounded" and (got["constraint"]["op"], got["constraint"]["value"]) == ("!=", 0)


def record(kind, op=None, value=None, line=1, file="src/lib.c", caller="c"):
    constraint = None if op is None else {"op": op, "value": value, "parameter": ""}
    return {"file": file, "line": line, "caller": caller, "kind": kind, "constraint": constraint, "detail": ""}


def pairs(belief):
    return [(item["op"], item["value"]) for item in belief]


def test_a_belief_is_the_sorted_distinct_constraints_every_site_has():
    got = callers.believe([record("constant", "==", 20, 1), record("constant", "==", 16, 2), record("constant", "==", 16, 3)], False)
    assert pairs(got["belief"]) == [("==", 16), ("==", 20)]
    assert got["deviant"] == []
    got = callers.believe([record("bounded", "!=", 0), record("constant", "==", 4), record("bounded", ">=", 1)], False)
    assert pairs(got["belief"]) == [("==", 4), ("!=", 0), (">=", 1)]


def test_one_site_without_a_bound_stops_the_belief_and_is_named_as_deviant():
    rows = [record("constant", "==", 16, 1), record("constant", "==", 20, 2), record("constant", "==", 4, 3), record("other", None, None, 9, "src/lib.c")]
    got = callers.believe(rows, False)
    assert got["belief"] is None
    assert got["deviant"] == ["src/lib.c:9"]
    assert "1 of 4" in got["note"]
    rows = [record("constant", "==", 16, 1), record("passthrough", None, None, 7, "src/x.c")]
    assert callers.believe(rows, False)["deviant"] == []
    rows = [record("constant", "==", 16, 1), record("constant", "==", 20, 2), record("unreadable", None, None, 5), record("sizeof", None, None, 6)]
    assert callers.believe(rows, False)["deviant"] == []


def test_callers_that_only_pass_their_own_parameters_make_no_belief_and_no_deviants():
    got = callers.believe([record("passthrough", None, None, 1), record("passthrough", None, None, 2)], False)
    assert got["belief"] is None and got["deviant"] == []


def test_a_size_a_function_computed_is_never_assumed():
    rows = [record("from_call", "from_call", "g", 1), record("from_call", "from_call", "g", 2)]
    got = callers.believe(rows, False)
    assert got["belief"] is None
    assert got["note"] == "sized by g at 2 of 2 call sites, not assumed"
    got = callers.believe([record("constant", "==", 4, 1), record("from_call", "from_call", "g", 2)], False)
    assert got["belief"] is None and got["note"] == "sized by g at 1 of 2 call sites, not assumed"


def test_a_public_function_never_gets_a_belief_from_its_own_callers():
    got = callers.believe([record("constant", "==", 16, 1), record("constant", "==", 20, 2)], True)
    assert got["belief"] is None and "public" in got["note"]
    assert callers.believe([], False) == {"belief": None, "deviant": [], "note": "no call sites found"}
    assert callers.believe([], True)["note"] == "no call sites found"


def test_a_trusted_senders_real_value_is_not_a_caller_belief():
    got = callers.believe([record("passthrough", "real", "m < 512", 1), record("constant", "==", 4, 2)], False)
    assert got["belief"] is None and "trusted sender" in got["note"]


def sender(entry, **more):
    return {"entry": entry, "input": "m", "sender": "person", "trusted": False, "source": "test", **more}


def counted(tmp_path, *senders, extra=None):
    project(tmp_path)
    for name, text in (extra or {}).items():
        put(tmp_path / name, text)
    domain = domain_file.empty_domain()
    domain["senders"] = list(senders)
    return callers.count(tmp_path, "f", includes=[str(tmp_path / "src")], defines=[], domain=domain)


def by_caller(report, parameter):
    return {row["caller"]: row for row in report["parameters"][parameter]["sites"]}


def test_count_reports_what_each_caller_passes_to_each_parameter(tmp_path):
    report = counted(tmp_path)
    assert report["function"] == "f" and report["public"] is False and report["static"] is False
    assert report["definition"] == "src/lib.c:" + str(line_of(LIB_C, "int f(const"))
    assert report["limits"] == ["C only; calls through function pointers and macros the preprocessor did not expand are not seen; it counts, it does not prove"]
    assert list(report["parameters"]) == ["buf", "n"]
    size = report["parameters"]["n"]
    assert size["position"] == 1
    rows = by_caller(report, "n")
    assert set(rows) == {"use_a", "use_b", "use_c"}
    assert (rows["use_a"]["kind"], rows["use_a"]["constraint"]["op"], rows["use_a"]["constraint"]["value"]) == ("sizeof", "==", 16)
    assert (rows["use_b"]["kind"], rows["use_b"]["constraint"]["op"], rows["use_b"]["constraint"]["value"]) == ("bounded", "!=", 0)
    assert (rows["use_c"]["kind"], rows["use_c"]["constraint"]["op"], rows["use_c"]["constraint"]["value"]) == ("constant", "==", 2)
    assert (rows["use_a"]["file"], rows["use_a"]["line"]) == ("src/lib.c", line_of(LIB_C, "return f(k"))
    assert size["counts"] == {"sizeof": 1, "bounded": 1, "constant": 1}
    assert pairs(size["belief"]) == [("==", 2), ("==", 16), ("!=", 0)]
    assert {item["parameter"] for item in size["belief"]} == {"n"}
    assert size["deviant"] == [] and size["senders"] == []
    pointer = report["parameters"]["buf"]
    assert pointer["position"] == 0 and pointer["belief"] is None
    assert pointer["counts"] == {"other": 1, "passthrough": 1, "string": 1}


def test_a_static_function_is_found_with_its_definition_and_is_not_public(tmp_path):
    put(tmp_path / "include" / "api.h", "int g(int x);\nint s(int x);\n")
    put(tmp_path / "a.c", "static int s(int x)\n{\n    return x;\n}\nint g(int x)\n{\n    return s(3) + s(4);\n}\n")
    domain = domain_file.empty_domain()
    inner = callers.count(tmp_path, "s", includes=[], defines=[], domain=domain)
    assert inner["static"] is True and inner["public"] is False and inner["definition"] == "a.c:1"
    assert pairs(inner["parameters"]["x"]["belief"]) == [("==", 3), ("==", 4)]
    outer = callers.count(tmp_path, "g", includes=[], defines=[], domain=domain)
    assert outer["public"] is True and outer["static"] is False and outer["definition"] == "a.c:5"
    assert outer["parameters"]["x"]["sites"] == [] and outer["parameters"]["x"]["note"] == "no call sites found"


def test_a_public_function_keeps_its_counts_but_forms_no_belief(tmp_path):
    put(tmp_path / "include" / "api.h", "int f(const unsigned char *buf, unsigned long n);\n")
    report = counted(tmp_path)
    assert report["public"] is True
    size = report["parameters"]["n"]
    assert size["belief"] is None and "public" in size["note"] and len(size["sites"]) == 3


def test_a_function_with_no_definition_in_the_project_names_its_parameters_by_position(tmp_path):
    put(tmp_path / "a.c", "int g(void)\n{\n    return ext(1, 2) + ext(3, 2);\n}\n")
    report = callers.count(tmp_path, "ext", includes=[], defines=[], domain=domain_file.empty_domain())
    assert report["definition"] is None and report["static"] is False
    assert list(report["parameters"]) == ["arg0", "arg1"]
    assert pairs(report["parameters"]["arg1"]["belief"]) == [("==", 2)]


def test_a_parameter_with_no_name_is_skipped_and_the_others_keep_their_places(tmp_path):
    put(tmp_path / "a.c", "int h(int, int n)\n{\n    return n;\n}\nint g(void)\n{\n    return h(1, 5);\n}\n")
    report = callers.count(tmp_path, "h", includes=[], defines=[], domain=domain_file.empty_domain())
    assert list(report["parameters"]) == ["n"] and report["parameters"]["n"]["position"] == 1
    assert pairs(report["parameters"]["n"]["belief"]) == [("==", 5)]


def test_a_sender_of_the_function_or_of_a_caller_that_passes_the_input_on_is_listed(tmp_path):
    own = {"entry": "f", "input": "n", "sender": "network", "trusted": False, "source": "test"}
    up = sender("use_b")
    elsewhere = sender("use_a")
    report = counted(tmp_path, own, up, elsewhere)
    assert report["parameters"]["n"]["senders"] == [own, up]
    assert report["parameters"]["buf"]["senders"] == []
    again = counted(tmp_path, up, up)
    assert again["parameters"]["n"]["senders"] == [up]


def test_a_trusted_senders_real_value_replaces_the_constraint_only_where_the_value_is_passed_straight_on(tmp_path):
    use_d = '#include "lib.h"\nint use_d(const unsigned char *p, unsigned long m)\n{\n    return f(p, m);\n}\n'
    real = sender("use_d", sender="program", trusted=True, real="m < 512")
    report = counted(tmp_path, real, extra={"src/d.c": use_d})
    row = by_caller(report, "n")["use_d"]
    assert row["kind"] == "passthrough"
    assert row["constraint"] == {"op": "real", "value": "m < 512", "parameter": "m"}
    assert report["parameters"]["n"]["belief"] is None and "trusted sender" in report["parameters"]["n"]["note"]
    assert report["parameters"]["n"]["senders"] == [real]
    same = counted(tmp_path, sender("use_b", sender="program", trusted=True, real="m < 512"))
    row = by_caller(same, "n")["use_b"]
    assert row["kind"] == "bounded" and (row["constraint"]["op"], row["constraint"]["value"]) == ("!=", 0)
    untrusted = sender("use_d", sender="program", trusted=False, real="m < 512")
    row = by_caller(counted(tmp_path, untrusted, extra={"src/d.c": use_d}), "n")["use_d"]
    assert row["constraint"] is None


def passes(body):
    return kind_of(body, ["p", "m"], 1, ["p", "m"])


def test_a_change_after_the_call_inside_a_loop_reaches_the_next_call_so_no_bound_is_kept():
    for body in ("{ if (m > 64) return -1; while (x) { f(p, m); m = 1000; } return 0; }",
                 "{ if (m < 64) { while (x) { f(p, m); m = 1000; } } return 0; }",
                 "{ if (m > 64) return -1; for (;;) { f(p, m); m -= 100; } }",
                 "{ if (m > 64) return -1; for (i = 0; i < 9; m += 5) { f(p, m); } }",
                 "{ if (m > 64) return -1; do { f(p, m); m = 1000; } while (x); }",
                 "{ if (m > 64) return -1; while (x) { while (y) { f(p, m); } m = 1000; } }"):
        got = passes(body)
        assert got["kind"] != "bounded" and got["constraint"] is None, body


def test_a_bound_set_inside_the_loop_or_by_the_loops_own_condition_is_rechecked_each_time():
    assert bound_of("{ while (m > 0) { f(p, m); m--; } }") == (">", 0)
    assert bound_of("{ while (x) { if (m > 64) return -1; f(p, m); m = 1000; } }") == ("<=", 64)
    assert bound_of("{ while (x) { if (m > 0) { f(p, m); } m = 1000; } }") == (">", 0)
    assert bound_of("{ if (m > 64) return -1; while (x) { f(p, m); q = 1000; } }") == ("<=", 64)


def at_second_call(body):
    """The classification of the last `f(p, m)` in the body."""
    return callers.classify({**site(body, ["p", "m"], ["p", "m", "q"]), "offset": body.rindex("f(p, m)")}, 1)


def test_a_label_between_the_guard_and_the_call_lets_a_path_skip_the_guard():
    for body in ("{ switch (k) { case 1: g(); if (m == 0) return -1; return f(p, m); case 2: g(); return f(p, m); } return 0; }",
                 "{ switch (k) { case 1: if (m == 0) return -1; g(); default: return f(p, m); } }",
                 "{ if (m == 0) return -1; lbl: g(); return f(p, m); }",
                 "{ if (m == 0) return -1; g(); { lbl: g(); } return f(p, m); }",
                 "{ if (m == 0) return -1; g(); if (x) goto lbl; g(); lbl: return f(p, m); }"):
        got = at_second_call(body)
        assert got["kind"] == "passthrough" and got["constraint"] is None, body
    # Only the later call is reached around the guard: the call before the label stays guarded.
    body = "{ switch (k) { case 1: if (m == 0) return -1; return f(p, m); case 2: return f(q, m); } return 0; }"
    first = callers.classify({**site(body, ["p", "m"], ["p", "m", "q"]), "offset": body.index("f(p, m)")}, 1)
    assert first["kind"] == "bounded"


def test_a_colon_that_is_not_a_label_and_a_switch_after_the_guard_leave_the_guard_in_place():
    assert bound_of("{ if (m == 0) return -1; x = k ? 1 : 2; return f(p, m); }") == ("!=", 0)
    assert bound_of("{ if (m == 0) return -1; switch (k) { case 1: return f(p, m); default: break; } return 0; }") == ("!=", 0)
    assert bound_of("{ if (m == 0) return -1; g(k ? a : b); return f(p, m); }") == ("!=", 0)


def test_a_site_sized_by_a_function_counts_as_holding_a_constraint_when_finding_deviants():
    rows = [record("from_call", "from_call", "g", 1), record("from_call", "from_call", "g", 2), record("from_call", "from_call", "g", 3),
            record("other", None, None, 9)]
    got = callers.believe(rows, False)
    assert got["belief"] is None and got["deviant"] == ["src/lib.c:9"]
    assert got["note"] == "sized by g at 3 of 4 call sites, not assumed"
    one = [record("from_call", "from_call", "g", 1), record("other", None, None, 9)]
    assert callers.believe(one, False)["deviant"] == []


def test_a_parameter_the_caller_changes_before_the_call_or_around_it_in_a_loop_is_not_passed_straight_on():
    for body in ("{ m = m * 2; return f(p, m); }", "{ m++; return f(p, m); }", "{ g(&m); return f(p, m); }",
                 "{ while (x) { f(p, m); m = 3; } }", "{ for (;; m++) { f(p, m); } }"):
        got = passes(body)
        assert got["kind"] == "other" and got["constraint"] is None, body
    assert passes("{ g(m); return f(p, m); }")["kind"] == "passthrough"
    assert passes("{ while (x) { f(p, m); q = 3; } }")["kind"] == "passthrough"


def test_a_reassigned_parameter_gets_no_real_value_but_its_sender_is_still_listed(tmp_path):
    use_e = '#include "lib.h"\nint use_e(const unsigned char *p, unsigned long m)\n{\n    m = m * 2;\n    return f(p, m);\n}\n'
    real = sender("use_e", sender="program", trusted=True, real="m < 512")
    report = counted(tmp_path, real, extra={"src/e.c": use_e})
    row = by_caller(report, "n")["use_e"]
    assert row["kind"] == "other" and row["constraint"] is None
    assert report["parameters"]["n"]["senders"] == [real]


def test_a_loop_is_found_whatever_stands_before_its_head_and_whether_or_not_its_body_has_braces():
    for body in ("{ if (m > 64) return -1; switch (k) { case 1: while (x) { f(p, m); m = 1000; } } }",
                 "{ if (m > 64) return -1; if (y) { g(); } else for (;;) { f(p, m); m = 1000; } }",
                 "{ if (m > 64) return -1; if (y) while (x) { f(p, m); m = 1000; } }",
                 "{ if (m > 64) return -1; lbl: while (x) { f(p, m); m = 1000; } }",
                 "{ if (m > 64) return -1; do { f(p, m); } while (m++ < 100); }",
                 "{ if (m > 64) return -1; do f(p, m); while (m++ < 100); }",
                 "{ if (m > 64) return -1; while (x) f(p, m), m = 1000; }",
                 "{ if (m > 64) return -1; for (; x; m <<= 1) f(p, m); }",
                 "{ if (m > 64) return -1; while (x) if (y) f(p, m); else m = 1000; }",
                 "{ if (m > 64) return -1; while (x) for (;;) { f(p, m); m = 1000; } }",
                 "{ if (m > 64) return -1; while (next(&m)) { f(p, m); } }"):
        got = passes(body)
        assert got["kind"] == "other" and got["constraint"] is None, body


def test_a_loop_that_does_not_change_the_variable_keeps_the_bound_whatever_its_shape():
    assert bound_of("{ if (m > 64) return -1; switch (k) { case 1: while (x) { f(p, m); q = 1000; } } }") == ("<=", 64)
    assert bound_of("{ if (m > 64) return -1; while (x) f(p, m), q = 1000; }") == ("<=", 64)
    assert bound_of("{ if (m > 64) return -1; for (; x; q <<= 1) f(p, m); }") == ("<=", 64)
    assert bound_of("{ if (m > 64) return -1; do f(p, m); while (q++ < 100); }") == ("<=", 64)
    assert bound_of("{ if (m > 64) return -1; while (x) { g(); } f(p, m); m = 1000; }") == ("<=", 64)
    assert bound_of("{ if (m > 0) while (x) f(p, m); }") == (">", 0)
    assert bound_of("{ for (; m > 0; ) f(p, m); }") == (">", 0)


# A function used as a value is reachable through calls that are not seen, so the callers seen form no belief.

TABLE = """static int f(char *buf, int n)
{
    return buf[n];
}
typedef int (*cb)(char *, int);
static cb table[] = { f };
int g(void)
{
    char k[16];
    return f(k, 8) + f(k, 4);
}
"""


def counted_text(tmp_path, text, name="a.c"):
    put(tmp_path / name, text)
    return callers.count(tmp_path, "f", includes=[], defines=[], domain=domain_file.empty_domain())


def test_a_function_only_called_directly_keeps_its_belief(tmp_path):
    report = counted_text(tmp_path, TABLE.replace("static cb table[] = { f };\n", ""))
    assert pairs(report["parameters"]["n"]["belief"]) == [("==", 4), ("==", 8)]
    assert report["limits"] == [callers.LIMITS]


def test_a_function_in_an_initializer_table_forms_no_belief_and_the_note_names_the_place(tmp_path):
    report = counted_text(tmp_path, TABLE)
    place = "a.c:" + str(line_of(TABLE, "table[]"))
    for name in ("buf", "n"):
        found = report["parameters"][name]
        assert found["belief"] is None
        assert "address is taken at " + place in found["note"] and "calls through it are not seen" in found["note"]
        assert len(found["sites"]) == 2
    assert any(place in line and "calls through" in line for line in report["limits"])


def test_a_function_used_as_a_value_in_any_other_place_forms_no_belief(tmp_path):
    uses = {"an assignment": "p = f;", "an argument": "reg(f);", "the address operator": "reg(&f);", "a comparison": "p = (cb)(f != 0);", "a cast": "p = (cb)f;"}
    for number, (what, statement) in enumerate(uses.items()):
        text = ("static int f(char *buf, int n)\n{\n    return buf[n];\n}\ntypedef int (*cb)(char *, int);\nint g(void)\n{\n    cb p;\n    char k[16];\n"
                "    f(k, 8);\n    f(k, 4);\n    " + statement + "\n    return 0;\n}\n")
        report = counted_text(tmp_path / f"case{number}", text)
        assert report["parameters"]["n"]["belief"] is None, what
        assert "a.c:" + str(line_of(text, statement)) in report["parameters"]["n"]["note"], what


def test_a_function_returned_as_a_value_forms_no_belief(tmp_path):
    text = "static int f(char *buf, int n)\n{\n    return buf[n];\n}\nint (*pick(void))(char *, int)\n{\n    return f;\n}\nint g(void)\n{\n    char k[4];\n    return f(k, 2);\n}\n"
    report = counted_text(tmp_path, text)
    assert report["parameters"]["n"]["belief"] is None and "a.c:7" in report["parameters"]["n"]["note"]


def test_the_name_inside_a_longer_name_a_comment_a_string_a_member_and_the_declarations_are_not_uses(tmp_path):
    text = """int f(char *buf, int n);
static int f_other(char *buf, int n) { return n; }
int xf(void);
int f(char *buf, int n)
{
    return buf[n];
}
/* f is only called */
static const char *name = "f";
struct s;
int g(struct s *p, struct s q)
{
    char k[16];
    f_other(k, 1);
    return f(k, 8) + p->f + q.f + (int)sizeof("f");
}
"""
    report = counted_text(tmp_path, text)
    assert pairs(report["parameters"]["n"]["belief"]) == [("==", 8)]
    assert report["limits"] == [callers.LIMITS]


def test_a_file_the_preprocessor_cannot_read_is_read_as_text_for_uses_too(tmp_path):
    text = '#include "missing_generated.h"\n' + TABLE
    report = counted_text(tmp_path, text)
    assert report["parameters"]["n"]["belief"] is None
    assert "a.c:" + str(line_of(text, "table[]")) in report["parameters"]["n"]["note"]


@needs_gcc
def test_a_use_behind_a_macro_is_found_in_the_preprocessed_text(tmp_path):
    text = "#define ENTRY f\n" + TABLE.replace("{ f }", "{ ENTRY }")
    report = counted_text(tmp_path, text)
    assert report["parameters"]["n"]["belief"] is None
    assert "a.c:" + str(line_of(text, "table[]")) in report["parameters"]["n"]["note"]


def test_a_use_in_another_file_stops_the_belief_and_is_named_with_its_file(tmp_path):
    put(tmp_path / "other.c", "extern int f(char *, int);\nint (*saved)(char *, int) = f;\n")
    report = counted_text(tmp_path, TABLE.replace("static cb table[] = { f };\n", ""))
    assert report["parameters"]["n"]["belief"] is None and "other.c:2" in report["parameters"]["n"]["note"]


def test_believe_with_places_taken_forms_none_and_says_why():
    rows = [record("constant", "==", 4, 1), record("constant", "==", 8, 2)]
    got = callers.believe(rows, False, ["a.c:6"])
    assert got["belief"] is None and "a.c:6" in got["note"] and "address is taken" in got["note"]
    assert callers.believe(rows, False, [])["belief"] is not None


TWO = {"include/lib.h": "int clamp(int v);\n",
       "a.c": "static int clamp(int v) { return v; }\nint use_a(void) { return clamp(3) + clamp(5); }\n",
       "b.c": '#include "include/lib.h"\nint use_b(int n) { return clamp(n * 2); }\n',
       "lib.c": '#include "include/lib.h"\nint clamp(int v) { return v + 1; }\n'}


def two(tmp_path, source):
    for name, text in TWO.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    return callers.count(tmp_path, "clamp", includes=[], defines=[], domain=domain_file.empty_domain(), source=tmp_path / source)


def test_the_callers_of_a_static_function_say_nothing_about_another_files_function_of_the_name(tmp_path):
    """A real overflow in lib.c was held back because `the callers state v == 3 || v == 5`: a.c's, of a.c's own clamp."""
    found = two(tmp_path, "lib.c")
    assert found["definition"] == "lib.c:2" and not found["static"] and found["public"]
    assert [site["file"] for site in found["parameters"]["v"]["sites"]] == ["b.c"] and not found["parameters"]["v"]["belief"]


def test_a_static_functions_callers_are_those_in_its_own_file(tmp_path):
    found = two(tmp_path, "a.c")
    assert found["definition"] == "a.c:1" and found["static"]
    assert [site["file"] for site in found["parameters"]["v"]["sites"]] == ["a.c", "a.c"]


def test_two_functions_other_files_can_call_are_named_as_a_limit(tmp_path):
    two(tmp_path, "lib.c")
    (tmp_path / "tool.c").write_text("int clamp(int v) { return 0; }\nint main(void) { return clamp(7); }\n", encoding="utf-8")
    found = callers.count(tmp_path, "clamp", includes=[], defines=[], domain=domain_file.empty_domain(), source=tmp_path / "lib.c")
    assert any("2 files define a function of this name" in line for line in found["limits"])
