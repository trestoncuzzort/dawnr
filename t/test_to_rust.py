#!/usr/bin/env python3
"""t/to_rust.py: a `t` task written as one plain Rust `pub fn`, the printer the Rust reader's fuzzer uses.

The printer writes only what it can write exactly; everything else is refused by name (`Unprinted`). So these tests
assert the exact Rust text of each row of the table in the module's docstring, and that what has no Rust writing is
named rather than approximated. The test that compiles printed programs and compares their answers with the
interpreter's runs only where the sandbox for Rust runs (see t/test_rust_sandbox.py); elsewhere it is skipped.
"""
import ast
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import fuzz_lower as fz                                         # noqa: E402
import interp                                                   # noqa: E402
import rust_read as rr                                          # noqa: E402
import rust_sandbox as rs                                       # noqa: E402
import surface                                                  # noqa: E402
import to_rust                                                  # noqa: E402

needs_rust = pytest.mark.skipif(not rs.available(), reason="no sandbox for Rust here")


def parse(body: str, params: str = "n: int, s: seq", ret: str = "int") -> dict:
    return surface.parse(f"t 1\ngate loops\ntask f({params}) returns (r: {ret})\n{{\n{body}\n}}\n")


def task(body, params=(("n", "int"), ("s", "seq")), ret="int", name="f", **extra) -> dict:
    return {"t": 1, "name": name, "params": [{"name": n, "type": t} for n, t in params],
            "returns": [{"name": "r", "type": ret}], "requires": [], "ensures": [], "body": body, **extra}


def inner(t: dict) -> str:
    """The printed statements of the body: the text between `let mut r: T;` and the tail `r`."""
    lines = to_rust.translate(t)[0].splitlines()
    assert lines[1].startswith("    let mut r: ") and lines[-2] == "    r" and lines[-1] == "}"
    return "\n".join(lines[2:-2])


def printed(body: str, params: str = "n: int, s: seq", ret: str = "int") -> str:
    return inner(parse(body, params, ret))


def refused(t: dict) -> str:
    with pytest.raises(to_rust.Unprinted) as why:
        to_rust.translate(t)
    return why.value.what


# ------------------------------------------------------------------------------------------ the whole program --

LOOP = """
t 1
gate loops
task fz_v1loop_001(n: int) returns (r: int)
  requires n >= 0
  ensures 2 * r == n * (n + 1)
{
  r := 0;
  var i: int := 0;
  while i < n
    invariant 2 * r == i * (i + 1)
    invariant 0 <= i and i <= n
    decreases n - i
  {
    i := i + 1;
    r := r + i;
  }
}
"""


def test_a_loop_program_prints_as_rust():
    src, name = to_rust.translate(surface.parse(LOOP.strip() + "\n"))
    assert name == "fz_v1loop_001"
    assert src == (
        "pub fn fz_v1loop_001(n: i64) -> i64 {\n"
        "    let mut r: i64;\n"
        "    r = 0;\n"
        "    let mut i: i64 = 0;\n"
        "    while i < n {\n"
        "        i = i + 1;\n"
        "        r = r + i;\n"
        "    }\n"
        "    r\n"
        "}\n")


def test_the_fragment_is_one_paragraph():
    assert isinstance(to_rust.FRAGMENT, str) and "\n" not in to_rust.FRAGMENT.strip() and len(to_rust.FRAGMENT) > 100


# ------------------------------------------------------------------------------------------- one test per row --

def test_the_types_are_i64_and_vec_of_i64_and_a_pair_of_them():
    assert to_rust.translate(parse("r := 0;", "n: int, s: seq"))[0].splitlines()[0] == \
        "pub fn f(n: i64, s: Vec<i64>) -> i64 {"
    assert to_rust.translate(parse("r := n > 0;", ret="bool"))[0].splitlines()[:2] == \
        ["pub fn f(n: i64, s: Vec<i64>) -> bool {", "    let mut r: bool;"]
    assert to_rust.translate(parse("r := (n, true);", ret="(int, bool)"))[0].splitlines()[:2] == \
        ["pub fn f(n: i64, s: Vec<i64>) -> (i64, bool) {", "    let mut r: (i64, bool);"]
    assert to_rust.translate(parse("r := (true, n);", ret="(bool, int)"))[0].splitlines()[:2] == \
        ["pub fn f(n: i64, s: Vec<i64>) -> (bool, i64) {", "    let mut r: (bool, i64);"]
    assert to_rust.translate(parse("r := [];", ret="seq"))[0].splitlines()[:2] == \
        ["pub fn f(n: i64, s: Vec<i64>) -> Vec<i64> {", "    let mut r: Vec<i64>;"]


def test_the_result_is_declared_without_a_value_and_is_the_tail_and_a_return_names_its_value():
    src = to_rust.translate(parse("r := n;"))[0]
    assert src == "pub fn f(n: i64, s: Vec<i64>) -> i64 {\n    let mut r: i64;\n    r = n;\n    r\n}\n"
    t = task([fz.RET("r", fz.OP("+", fz.V("n"), fz.I(1)))])
    assert inner(t) == "    return n + 1;"
    assert printed("if n > 0 {\n r := 1;\n return r;\n} else {\n r := 2;\n}") == \
        "    if n > 0 {\n        r = 1;\n        return r;\n    } else {\n        r = 2;\n    }"


def test_arithmetic_and_negation_are_parenthesised_by_structure():
    assert printed("r := (n + 1) * 2 - n;") == "    r = ((n + 1) * 2) - n;"
    assert printed("r := n - (1 - n);") == "    r = n - (1 - n);"
    assert printed("r := -n;") == "    r = -n;"
    assert printed("r := -(n + 1);") == "    r = -(n + 1);"
    assert printed("r := -5 * n;") == "    r = (-5) * n;"
    assert printed("r := 7;") == "    r = 7;"
    assert printed("r := -5;") == "    r = -5;"
    t = task([fz.ASG("r", fz.OP("neg", fz.OP("neg", fz.V("n"))))])
    assert inner(t) == "    r = -(-n);"


def test_the_largest_and_smallest_i64_are_printed_and_one_past_each_is_named():
    assert printed("r := 9223372036854775807;") == "    r = 9223372036854775807;"
    assert inner(task([fz.ASG("r", fz.I(-9223372036854775808))])) == "    r = -9223372036854775808;"
    assert refused(task([fz.ASG("r", fz.I(9223372036854775808))])) == "integer literal"
    assert refused(task([fz.ASG("r", fz.I(-9223372036854775809))])) == "integer literal"


def test_comparisons_and_or_not_keep_their_operators():
    assert printed("r := n < 3 and (n == 1 or not (n != 2));", ret="bool") == \
        "    r = (n < 3) && ((n == 1) || (!(n != 2)));"
    assert printed("r := n <= 1 or n > 2 or n >= 3;", ret="bool") == "    r = (n <= 1) || (n > 2) || (n >= 3);"
    assert printed("r := true and false;", ret="bool") == "    r = true && false;"
    assert printed("r := s == s;", ret="bool") == "    r = s == s;"
    assert printed("r := (n < 1) == (n > 2);", ret="bool") == "    r = (n < 1) == (n > 2);"


def test_implies_is_not_a_or_b():
    assert printed("r := n > 0 ==> n < 5;", ret="bool") == "    r = !(n > 0) || (n < 5);"
    assert printed("r := (n > 0 ==> n < 5) and n != 3;", ret="bool") == "    r = (!(n > 0) || (n < 5)) && (n != 3);"


def test_ite_is_an_if_expression_and_is_parenthesised_where_it_is_an_operand():
    assert printed("r := if n > 0 then n else -n;") == "    r = if n > 0 { n } else { -n };"
    assert printed("r := 1 + (if n > 0 then n else 2);") == "    r = 1 + (if n > 0 { n } else { 2 });"


def test_div_and_mod_are_euclidean_methods():
    assert printed("r := n / 2 + n % -3;") == "    r = n.div_euclid(2) + n.rem_euclid(-3);"
    assert printed("r := (n + 1) / (n - 1);") == "    r = (n + 1).div_euclid(n - 1);"
    assert printed("r := n / 2 / 3;") == "    r = n.div_euclid(2).div_euclid(3);"


def test_a_method_cannot_be_called_on_a_number_with_no_type_so_such_a_receiver_is_suffixed():
    # rustc E0689: "can't call method on ambiguous numeric type `{integer}`"
    assert printed("r := 7 / n;") == "    r = 7i64.div_euclid(n);"
    assert printed("r := -7 / n;") == "    r = (-7i64).div_euclid(n);"
    assert printed("r := (1 + 2) % n;") == "    r = (1i64 + 2i64).rem_euclid(n);"
    assert printed("r := (if n > 0 then 1 else 2) / n;") == "    r = (if n > 0i64 { 1i64 } else { 2i64 }).div_euclid(n);"


def test_len_is_an_i64_and_at_is_an_index_cast_to_usize():
    assert printed("r := len(s);") == "    r = s.len() as i64;"
    assert printed("r := len(s) + 1;") == "    r = (s.len() as i64) + 1;"
    assert printed("r := s[n];") == "    r = s[n as usize];"
    assert printed("r := s[n + 1];") == "    r = s[(n + 1) as usize];"
    assert printed("r := s[0] + s[s[0]];") == "    r = s[0 as usize] + s[s[0 as usize] as usize];"
    assert printed("r := s[n / 2];") == "    r = s[n.div_euclid(2) as usize];"
    assert printed("r := s[len(s) - 1];") == "    r = s[((s.len() as i64) - 1) as usize];"


def test_an_index_with_no_typed_part_is_cast_from_a_suffixed_literal():
    assert printed("r := s[1 + 2];") == "    r = s[(1i64 + 2i64) as usize];"


def test_a_sequence_literal_is_vec_and_an_empty_one_is_allowed_where_the_type_is_known():
    assert printed("var q: seq := [1, n, -3];\nr := len(q);") == \
        "    let q: Vec<i64> = vec![1, n, -3];\n    r = q.len() as i64;"
    assert printed("r := [];", ret="seq") == "    r = vec![];"
    assert printed("var q: seq := [];\nr := len(q);") == "    let q: Vec<i64> = vec![];\n    r = q.len() as i64;"
    assert inner(task([fz.RET("r", fz.SEQ())], ret="seq")) == "    return vec![];"
    assert printed("r := [n + 1, s[0]];", ret="seq") == "    r = vec![n + 1, s[0 as usize]];"


def test_x_gets_x_plus_a_literal_is_a_push_for_each_element():
    assert printed("r := [];\nr := r + [n];", ret="seq") == "    r = vec![];\n    r.push(n);"
    assert printed("r := [];\nr := r + [n, 2, -1];", ret="seq") == \
        "    r = vec![];\n    r.push(n);\n    r.push(2);\n    r.push(-1);"
    assert printed("s := s + [len(s)];\nr := 0;") == "    s.push(s.len() as i64);\n    r = 0;"


def test_a_pushed_parameter_is_printed_mut_and_one_nobody_assigns_is_not():
    t = parse("s := s + [n];\nr := 0;")
    assert to_rust.translate(t)[0].splitlines()[0] == "pub fn f(n: i64, mut s: Vec<i64>) -> i64 {"
    assert inner(t) == "    s.push(n);\n    r = 0;"
    t = parse("n := n + 1;\nr := n;")
    assert to_rust.translate(t)[0].splitlines()[0] == "pub fn f(mut n: i64, s: Vec<i64>) -> i64 {"


def test_x_gets_update_x_is_an_indexed_write_and_the_value_is_read_before_it():
    assert printed("s := s[0 := n];\nr := 0;") == "    s[0 as usize] = n;\n    r = 0;"
    assert printed("s := s[n := s[0] + 1];\nr := 0;") == "    s[n as usize] = s[0 as usize] + 1;\n    r = 0;"
    assert printed("s := s[n + 1 := len(s)];\nr := 0;") == "    s[(n + 1) as usize] = s.len() as i64;\n    r = 0;"
    assert refused(parse("s := s[len(s) - 1 := 4];")) == "update index reading its own sequence"
    assert refused(parse("s := s[s[0] := 4];")) == "update index reading its own sequence"
    assert to_rust.translate(parse("s := s[0 := n];\nr := 0;"))[0].splitlines()[0] == \
        "pub fn f(n: i64, mut s: Vec<i64>) -> i64 {"


def test_a_slice_is_a_range_copied_into_a_new_vec():
    assert printed("r := s[1..n];", ret="seq") == "    r = s[1 as usize..n as usize].to_vec();"
    assert printed("r := s[..n];", ret="seq") == "    r = s[0 as usize..n as usize].to_vec();"
    assert printed("r := s[n..];", ret="seq") == "    r = s[n as usize..(s.len() as i64) as usize].to_vec();"
    assert printed("r := len(s[n..n + 2]);") == "    r = s[n as usize..(n + 2) as usize].to_vec().len() as i64;"


def test_a_pair_is_printed_only_as_the_value_of_the_result():
    assert printed("r := (n, n > 0);", ret="(int, bool)") == "    r = (n, n > 0);"
    assert printed("if n > 0 {\n r := (n, true);\n} else {\n r := (0, false);\n}", ret="(int, bool)") == \
        "    if n > 0 {\n        r = (n, true);\n    } else {\n        r = (0, false);\n    }"
    t = task([fz.RET("r", fz.PAIR(fz.V("n"), fz.BL(True)))], ret={"pair": ["int", "bool"]})
    assert inner(t) == "    return (n, true);"


def test_statements_if_while_and_var_are_blocks_and_lets():
    assert printed("var i: int := n;\nvar b: bool := i > 0;\nif b {\n i := i - 1;\n} else {\n i := i + 1;\n}\nr := i;") == \
        ("    let mut i: i64 = n;\n    let b: bool = i > 0;\n    if b {\n        i = i - 1;\n    } else {\n"
         "        i = i + 1;\n    }\n    r = i;")
    assert printed("r := 0;\nif n > 0 {\n} else {\n r := 1;\n}") == \
        "    r = 0;\n    if n > 0 {\n    } else {\n        r = 1;\n    }"
    assert printed("var i: int := 0;\nwhile i < n\n decreases n - i\n{\n}\nr := i;") == \
        "    let i: i64 = 0;\n    while i < n {\n    }\n    r = i;"


def test_a_name_that_is_a_rust_keyword_gets_an_underscore():
    t = task([fz.LOC("loop", "int", fz.V("fn")), fz.ASG("r", fz.OP("+", fz.V("loop"), fz.V("self")))],
             params=(("fn", "int"), ("self", "int")), name="match")
    assert to_rust.translate(t) == (
        "pub fn match_(fn_: i64, self_: i64) -> i64 {\n    let mut r: i64;\n    let loop_: i64 = fn_;\n"
        "    r = loop_ + self_;\n    r\n}\n", "match_")
    for word in ("as", "async", "await", "dyn", "type", "try", "gen", "yield", "Self", "_", "move", "ref"):
        t = task([fz.ASG("r", fz.V(word))], params=((word, "int"),))
        assert inner(t) == f"    r = {word}_;"
    t = task([fz.ASG("r", fz.V("union"))], params=(("union", "int"),))
    assert inner(t) == "    r = union;"


def test_two_names_that_end_up_alike_are_refused():
    t = task([fz.ASG("r", fz.OP("+", fz.V("type"), fz.V("type_")))], params=(("type", "int"), ("type_", "int")))
    assert refused(t) == "name clash"


def test_a_name_rust_cannot_spell_is_refused():
    accented = chr(233)
    assert refused(task([fz.ASG("r", fz.V(accented))], params=((accented, "int"),))) == "identifier"


# --------------------------------------------------------------------------------------- what has no Rust --

def test_what_has_no_rust_is_named():
    assert refused(parse("r := seq(n, 0);", ret="seq")) == "fill"
    assert refused(parse("var q: set := {1, 2};\nr := 0;")) == "type set"
    assert refused(parse("r := len(s.split());")) == "split"
    assert refused(parse("r := s.count(s);")) == "count"
    assert refused(parse("var b: bool := forall i in [0, n). i >= 0;\nr := 0;")) == "forall"
    assert refused(parse("var b: bool := exists i in [0, n). i >= 0;\nr := 0;")) == "exists"
    assert refused(task([fz.ASG("r", fz.CALL("g", fz.V("n")))],
                        spec_funs=[{"name": "g", "params": [{"name": "x", "type": "int"}], "body": fz.V("x")}])) == "call"
    assert refused(parse("var q: seq := s + s;\nr := 0;")) == "seq concatenation"
    assert refused(parse("r := s + [n];", ret="seq")) == "seq concatenation"
    assert refused(parse("r := [n] + r;", ret="seq")) == "seq concatenation"
    assert refused(parse("r := 99999999999999999999;")) == "integer literal"
    assert refused(parse("r := -99999999999999999999;")) == "integer literal"


def test_the_rest_of_the_table_is_named_too():
    assert refused(parse("r := s;", ret="seq")) == "seq copy"
    assert refused(parse("var q: seq := s;\nr := 0;")) == "seq copy"
    assert refused(parse("r := (if n > 0 then s else s);", ret="seq")) == "seq copy"
    assert refused(parse("var q: seq := s[0..1] + s;\nr := [];", ret="seq")) == "seq concatenation"
    assert refused(parse("r := s[0 := n];", ret="seq")) == "update"
    assert refused(parse("var q: seq := s[0 := n];\nr := 0;")) == "update"
    assert refused(parse("r := (n, n > 0).0;")) == "fst"
    assert refused(parse("r := (n, n > 0).1;", ret="bool")) == "snd"
    assert refused(parse("var q: (int, bool) := (n, true);\nr := 0;")) == "type (int, bool)"
    assert refused(parse("r := (if n > 0 then (n, true) else (0, false));", ret="(int, bool)")) == "pair"
    assert refused(parse("r := max(n, 2);")) == "max"
    assert refused(parse("r := abs(n);")) == "abs"
    assert refused(parse("r := n;", params="n: int, b: bool")) == "parameter type bool"
    assert refused(parse("r := 0;", params="n: set")) == "parameter type set"
    assert refused(parse("r := [];", params="n: int", ret="seq<seq>")) == "result type seq<seq>"
    assert refused(parse("r := [];", params="n: int", ret="set")) == "result type set"
    assert refused(parse("r := (n, s);", ret="(int, seq)")) == "result type (int, seq)"


def test_statements_outside_the_fragment_are_named():
    assert refused(task([fz.WH(fz.BL(True), [], fz.I(0), [{"break": True}])])) == "statement break"
    assert refused(task([{"aset": ["s", fz.I(0), fz.I(1)]}])) == "statement aset"
    assert refused(task([{"lemma": {"name": "x", "args": []}}])) == "statement lemma"
    assert refused(task([{"par": {"var": "i", "lo": fz.I(0), "hi": fz.I(1), "body": []}}])) == "statement par"


def test_a_return_that_is_not_the_result_and_a_second_result_are_refused():
    assert refused(task([fz.RET("q", fz.I(1))])) == "return of another name"
    t = task([fz.ASG("r", fz.I(1))])
    t["returns"].append({"name": "q", "type": "int"})
    assert refused(t) == "results"


def test_a_push_that_reads_the_sequence_after_an_earlier_push_is_refused_and_a_single_one_is_not():
    assert printed("r := [];\nr := r + [len(r)];", ret="seq") == "    r = vec![];\n    r.push(r.len() as i64);"
    assert refused(parse("r := [];\nr := r + [1, len(r)];", ret="seq")) == "seq append reading its own sequence"
    assert printed("r := [];\nr := r + [r[0], 1];", ret="seq") == "    r = vec![];\n    r.push(r[0 as usize]);\n    r.push(1);"


def test_an_empty_sequence_literal_is_refused_where_rust_could_not_tell_its_type():
    assert refused(parse("r := len([]);")) == "empty sequence literal"
    assert refused(parse("r := (if n > 0 then [] else [1]);", ret="seq")) == "empty sequence literal"
    assert refused(parse("r := s + [];", ret="seq")) == "seq concatenation"
    assert refused(parse("r := [];\nr := r + [];", ret="seq")) == "seq concatenation"


def test_a_name_that_is_not_in_scope_and_a_name_declared_twice_are_refused():
    assert refused(task([fz.ASG("r", fz.V("zz"))])) == "undeclared name"
    assert refused(task([fz.IFS(fz.BL(True), [fz.LOC("i", "int", fz.I(0))], []), fz.ASG("r", fz.V("i"))])) == "undeclared name"
    assert refused(task([fz.LOC("n", "int", fz.I(0)), fz.ASG("r", fz.I(0))])) == "redeclared name"


def test_an_ill_typed_program_is_refused_not_printed():
    assert refused(task([fz.ASG("r", fz.BL(True))])) == "ill-typed"
    assert refused(task([fz.ASG("r", fz.OP("+", fz.V("n"), fz.BL(True)))])) == "ill-typed"
    assert refused(task([fz.ASG("r", fz.OP("<", fz.V("s"), fz.V("s")))], ret="bool")) == "ill-typed"
    assert refused(task([fz.ASG("r", fz.OP("at", fz.V("n"), fz.I(0)))])) == "ill-typed"


# ----------------------------------------------------------------------------------------- the generators --

# ------------------------------------------------------- a number nothing gives a type is a 32-bit number --
# Reference, "Integer literal expressions": "If the program context under-constrains the type, it defaults to the
# signed 32-bit integer `i32`." Measured with rustc 1.97.1 under the sandbox's flags (--cap-lints allow switches the
# overflowing_literals lint off): `3000000000 > 5` is false, `vec![4294967296] == vec![0]` is true.

def test_a_comparison_of_two_untyped_sides_is_written_in_i64():
    assert printed("r := 3000000000 > 5;", ret="bool") == "    r = 3000000000i64 > 5i64;"
    assert printed("r := [4294967296] == [0];", ret="bool") == "    r = vec![4294967296i64] == vec![0i64];"
    assert printed("r := (1 + 2) > 5;", ret="bool") == "    r = (1i64 + 2i64) > 5i64;"
    assert printed("r := -3000000000 < 5;", ret="bool") == "    r = (-3000000000i64) < 5i64;"
    assert printed("r := (3000000000 > 5) == true;", ret="bool") == "    r = (3000000000i64 > 5i64) == true;"


def test_such_a_comparison_in_a_condition_is_written_in_i64_too():
    assert printed("r := if 3000000000 > 5 then 1 else 2;") == "    r = if 3000000000i64 > 5i64 { 1 } else { 2 };"
    assert printed("r := 0;\nif 3000000000 > 5 {\n r := 1;\n} else {\n}") == \
        "    r = 0;\n    if 3000000000i64 > 5i64 {\n        r = 1;\n    }"
    assert printed("r := 0;\nwhile 3000000000 > 5\n decreases n\n{\n r := 1;\n}") == \
        "    r = 0;\n    while 3000000000i64 > 5i64 {\n        r = 1;\n    }"


def test_a_comparison_with_a_typed_side_is_unchanged():
    assert printed("r := n < 3000000000;", ret="bool") == "    r = n < 3000000000;"
    assert printed("r := 3000000000 < len(s);", ret="bool") == "    r = 3000000000 < (s.len() as i64);"
    assert printed("r := s == [4294967296];", ret="bool") == "    r = s == vec![4294967296];"
    assert printed("r := [1] == [n];", ret="bool") == "    r = vec![1] == vec![n];"
    assert printed("r := s[0] == 3000000000;", ret="bool") == "    r = s[0 as usize] == 3000000000;"
    assert printed("r := 3000000000 > (if n > 0 then n else 1);", ret="bool") == \
        "    r = 3000000000 > (if n > 0 { n } else { 1 });"


def test_an_element_of_a_literal_sequence_has_no_type_so_at_does_not_give_one():
    assert printed("r := [5][0] / n;") == "    r = vec![5i64][0 as usize].div_euclid(n);"
    assert printed("r := s[[4294967297][0]];") == "    r = s[vec![4294967297i64][0 as usize] as usize];"
    assert printed("r := len([5][0..1]);") == "    r = vec![5][0 as usize..1 as usize].to_vec().len() as i64;"
    assert printed("r := [5, n][0] / 2;") == "    r = vec![5, n][0 as usize].div_euclid(2);"
    assert printed("r := (7 / 2) / n;") == "    r = 7i64.div_euclid(2).div_euclid(n);"


# ----------------------------------------------------------------- the result may have no value (E0381) --
# https://doc.rust-lang.org/error_codes/E0381.html : "It is not allowed to use or capture an uninitialized variable."
# The rule is from measurements with rustc 1.97.1 (see the module docstring).

NOT_SET = "result not set on every path"
READ_FIRST = "result read before it has a value"
RES, NN = fz.V("r"), fz.V("n")


def _set(v):
    return fz.ASG("r", fz.I(v))


def _positive():
    return fz.OP(">", NN, fz.I(0))


def _count_loop(body):
    return [fz.LOC("i", "int", fz.I(0)),
            fz.WH(fz.OP("<", fz.V("i"), NN), [], fz.I(0), body + [fz.ASG("i", fz.OP("+", fz.V("i"), fz.I(1)))])]


def test_a_result_that_may_have_no_value_at_the_end_is_refused():
    assert refused(task([fz.IFS(_positive(), [_set(1)], [])])) == NOT_SET
    assert refused(task(_count_loop([_set(1)]))) == NOT_SET
    assert refused(task([fz.WH(fz.BL(True), [], fz.I(0), [fz.ASG("r", NN), fz.RET("r", RES)])])) == NOT_SET
    assert refused(task([fz.IFS(_positive(), [_set(1)], []), fz.IFS(fz.OP("<=", NN, fz.I(0)), [_set(2)], [])])) == NOT_SET
    assert refused(task([])) == NOT_SET
    assert refused(parse("var i: int := 0;\nwhile i < n\n decreases n - i\n{\n r := i;\n i := i + 1;\n}")) == NOT_SET


def test_a_read_of_the_result_where_it_has_no_value_is_refused():
    assert refused(task([fz.ASG("r", fz.OP("+", RES, NN))])) == READ_FIRST
    assert refused(task([fz.ASG("r", fz.OP("+", RES, fz.SEQ(NN)))], ret="seq")) == READ_FIRST
    assert refused(task([fz.ASG("r", fz.UPD("r", fz.I(0), fz.I(1)))], ret="seq")) == READ_FIRST
    assert refused(task([fz.WH(fz.OP("<", RES, NN), [], fz.I(0), [_set(1)]), _set(2)])) == READ_FIRST
    assert refused(task([fz.IFS(_positive(), [_set(1)], []), fz.LOC("q", "int", RES), _set(0)])) == READ_FIRST
    assert refused(task([fz.IFS(fz.OP(">", RES, fz.I(0)), [_set(1)], [_set(2)])])) == READ_FIRST
    assert refused(task([fz.RET("r", RES)])) == READ_FIRST


def test_a_result_that_has_a_value_wherever_it_is_read_is_printed():
    both = fz.IFS(_positive(), [_set(1)], [_set(2)])
    assert inner(task([both])) == "    if n > 0 {\n        r = 1;\n    } else {\n        r = 2;\n    }"
    assert inner(task([fz.IFS(_positive(), [fz.RET("r", fz.I(5))], [_set(2)])])) == \
        "    if n > 0 {\n        return 5;\n    } else {\n        r = 2;\n    }"
    ok = [
        [fz.IFS(_positive(), [_set(1)], [fz.RET("r", fz.I(0))]),
         fz.WH(fz.OP("<", RES, NN), [], fz.I(0), [fz.ASG("r", fz.OP("+", RES, fz.I(1)))])],
        [fz.WH(_positive(), [], fz.I(0), [fz.RET("r", fz.I(1))]), _set(2)],
        _count_loop([fz.ASG("r", fz.V("i")), fz.ASG("i", fz.OP("+", RES, fz.I(1)))]) + [_set(2)],
        [fz.ASG("r", fz.I(0)), fz.ASG("r", fz.OP("+", RES, fz.I(1)))],
    ]
    for body in ok:
        assert to_rust.translate(task(body))[0].startswith("pub fn f(")


def test_what_can_not_be_reached_is_not_checked():
    unreachable = [
        [fz.RET("r", NN)],
        [fz.IFS(_positive(), [fz.RET("r", fz.I(1))], [fz.RET("r", fz.I(2))])],
        [fz.IFS(_positive(), [fz.RET("r", fz.I(1)), fz.ASG("r", fz.OP("+", RES, fz.I(1)))], [_set(2)])],
        [fz.WH(_positive(), [], fz.I(0), [fz.RET("r", fz.I(1)), fz.ASG("r", fz.OP("+", RES, fz.I(1)))]), _set(0)],
    ]
    for body in unreachable:
        assert to_rust.translate(task(body))[0].startswith("pub fn f(")


def test_the_generators_programs_print_or_are_named():
    corpus = [t for t in fz.build_corpus(300, 7) if not t.get("_wf_errors")]
    done = 0
    for t in corpus:
        try:
            src, name = to_rust.translate(t)
        except to_rust.Unprinted as why:
            assert isinstance(why.what, str) and why.what and why.what != "malformed task", why
            continue
        done += 1
        lines = src.splitlines()
        assert src.endswith("}\n") and lines[0].startswith(f"pub fn {name}(") and src.isascii()
        assert "\t" not in src and chr(0x2014) not in src
    assert done >= 100


# ---------------------------------------------------------------------- the programs against the interpreter --

def _t_value(v):
    if isinstance(v, interp.Pair):
        return (_t_value(v.a), _t_value(v.b))
    if isinstance(v, tuple):
        return [_t_value(x) for x in v]
    return v


@needs_rust
def test_printed_programs_compile_and_answer_as_t_does():
    rng = random.Random(3)
    compiled = answered = 0
    for t in fz.build_corpus(60, 3):
        if t.get("_wf_errors") or compiled == 20:
            continue
        try:
            src, name = to_rust.translate(t)
            read = rr.read_function(src, name)
        except (to_rust.Unprinted, rr.Refused):
            continue
        with rs.Build(src, read) as b, b.session() as s:
            compiled += 1
            ret = t["returns"][0]["name"]
            for env in fz.sample_inputs(t, rng, 30):
                env2 = dict(env, **{ret: None})
                funs = interp.funs_of(t, t["body"])
                try:
                    if not all(interp.ev(c, dict(env), funs, interp.St()) for c in t.get("requires", [])):
                        continue
                    interp.exec_body(t["body"], env2, funs, interp.St())
                except (interp.Undef, interp.Budget, RecursionError):
                    continue
                try:
                    got = ast.literal_eval(s.call([_t_value(env[p["name"]]) for p in t["params"]]))
                except (rs.CallError, rs.CallTimeout):
                    continue                                    # Rust gave no answer: a panic, or a value past i64
                answered += 1
                assert got == _t_value(env2[ret]), (name, env)
    assert compiled == 20 and answered > 0


@needs_rust
@pytest.mark.parametrize("body, ret", [
    ("r := 3000000000 > 5;", "bool"),
    ("r := [4294967296] == [0];", "bool"),
    ("r := -3000000000 < 5;", "bool"),
    ("r := if 3000000000 > 5 then 1 else 2;", "int"),
    ("r := [5][0] / n;", "int"),
    ("r := [4294967297][0] % 7;", "int"),
    ("r := s[[4294967297][0]];", "int"),
    ("r := s[[1][0]] + [4294967298][0] / 2;", "int"),
    ("r := 0;\nif 3000000000 > 5 {\n r := n;\n} else {\n}", "int")])
def test_numbers_nothing_types_are_not_wrapped_to_32_bits(body, ret):
    t = parse(body, ret=ret)
    src, name = to_rust.translate(t)
    with rs.Build(src, rr.read_function(src, name)) as b, b.session() as s:
        answered = 0
        for n in (-3, 0, 1, 2, 7):
            for seq in ((), (4, 5, 6)):
                env = {"n": n, "s": seq, "r": None}
                try:
                    interp.exec_body(t["body"], env, interp.funs_of(t, t["body"]), interp.St())
                    want = _t_value(env["r"])
                except interp.Undef:
                    want = None                                 # t has no value: Rust must have none either
                try:
                    got = ast.literal_eval(s.call([n, list(seq)]))
                except rs.CallError:
                    got = None
                assert got == want, (body, n, seq)
                answered += got is not None
        assert answered > 0 or "s[[" in body
