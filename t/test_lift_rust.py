"""t/test_lift_rust.py: the reader of plain Rust bodies (t/lift_rust.py).

    python3 -m pytest t/test_lift_rust.py

Every test but the last two reads a tree recorded in t/rust_syntax_cases/, so the rules are tested on a machine with no
grammar helper, no Dafny and no Rust compiler. Each case file compiles with the pinned rustc; what a case means in
Rust is said in the file itself. EXPECT names the outcome of every function of every case file, so a case cannot be
added without saying what the reader must do with it."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import lift_rust
import rust_syntax as rs

needs_helper = pytest.mark.skipif(not rs.available(), reason="the grammar helper is not built here")


def reading(case: str, fn: str) -> "lift_rust.Reading":
    return lift_rust.read(rs.recorded(case), fn)


def ok(case: str, fn: str) -> str:
    """The Dafny text of a function that must be read."""
    r = reading(case, fn)
    assert r.refusal is None and r.refusals == [], f"{case}.{fn} was refused: {r.refusals}"
    assert r.dafny
    return r.dafny


def no(case: str, fn: str) -> str:
    """The first refusal's name for a function that must not be read."""
    r = reading(case, fn)
    assert r.dafny is None, f"{case}.{fn} was read:\n{r.dafny}"
    assert r.refusals and r.refusal == r.refusals[0]
    return r.refusal[0]


def reasons(case: str, fn: str) -> list:
    return [reason for reason, _ in reading(case, fn).refusals]


def lines(case: str, fn: str) -> list:
    """The lines of the method's body, without their indentation."""
    text = ok(case, fn).splitlines()
    return [line.strip() for line in text[text.index("{") + 1:-1]]


def header(case: str, fn: str) -> list:
    """The lines from `method` up to the body."""
    text = ok(case, fn).splitlines()
    return [line.strip() for line in text[2:text.index("{")]]


def top_functions(case: str) -> list:
    return [item["fn"]["ident"] for item in rs.recorded(case)["file"]["items"] if "fn" in item]


# ----------------------------------------------------------------------------------------------- every case --

EXPECT = {
    "basics": dict.fromkeys(
        ["add", "unsigned", "early", "count_up", "for_range", "for_inclusive", "for_end_changes", "push_and_set",
         "tail_if", "if_value", "else_if", "pair", "pair_by_return", "vec_literal", "slices", "inclusive_slice",
         "unsigned_elements", "mut_param", "logic", "guarded_index", "refs", "only_lifetimes", "pop_statement",
         "block_value", "nested_block", "later_assigned", "returns_only", "flag_loop", "constant_function",
         "documented", "limits", "byte_literal", "literals", "unit_if", "equal_vectors", "nested_vectors",
         "shadowed_loop_variable", "first_repeat"], "ok"),
    "types": {"all_integers": "ok", "boolean": "ok", "full_path": "ok", "returns_a_reference": "ok",
              "reference_to_integer": "ok", "bool_pair": "ok", "paren_type": "ok", "nested": "ok",
              "slice_of_vectors": "nested-unsigned", "unsigned_result": "ok"},
    "names": dict.fromkeys(
        ["block_shadow", "loop_shadow", "branch_shadow", "rebind", "takes_the_free_name", "writes_result", "reserved",
         "shadows_parameter", "end_name", "expression_scope", "underscore_twin"], "ok"),
    "casts": {"widen": "ok", "signed_widen": "ok", "unsigned_to_wider_signed": "ok", "literal_suffix": "ok",
              "literal_cast": "ok", "negative_literal_cast": "ok", "literal_cast_wraps": "literal-out-of-range",
              "literal_cast_big": "literal-type", "narrow": "as-cast", "signed_to_unsigned": "as-cast",
              "signed_to_wider_unsigned": "as-cast", "same_width_sign_change": "as-cast", "sum_narrowed": "as-cast",
              "unknown_source": "as-cast", "bool_as_int": "as-cast", "to_float": "as-cast", "index_cast": "ok",
              "index_cast_small": "ok", "index_cast_i128": "as-cast", "index_cast_u128": "as-cast",
              "index_cast_not_direct": "as-cast", "index_cast_in_a_sum": "as-cast", "index_cast_to_u32": "as-cast",
              "range_cast": "ok", "inclusive_range_cast": "as-cast", "inclusive_range_cast_unsigned": "ok",
              "assigned_index_cast": "ok", "len_cast": "ok", "len_cast_narrow": "as-cast",
              "usize_to_u64": "ok", "u64_to_usize": "ok", "same_type": "ok", "element_widen": "ok",
              "difference_widen": "ok"},
    "division": {"unsigned_div": "ok", "signed_by_literal": "ok", "signed_by_variable": "exec-signed-div",
                 "signed_by_negative_literal": "exec-signed-div", "euclid": "ok", "untyped_local": "ok",
                 "div_assign": "ok", "element_div": "ok", "widened_then_divided": "ok",
                 "widened_untyped_then_divided": "ok", "widened_by_variable": "exec-signed-div", "length_div": "ok",
                 "unsigned_through_a_local": "ok", "signed_through_a_local": "exec-signed-div"},
    "methods": {"min": "ok", "length": "ok", "empty": "ok", "copies": "ok", "smallest": "ok", "largest": "ok",
                "magnitude": "ok", "std_min": "ok", "std_max": "ok", "new_vec": "ok", "typed_new_vec": "ok",
                "with_capacity": "ok", "own_min": "calls-other-method", "first_": "datatype", "last_": "datatype",
                "get_": "datatype", "pop_": "datatype", "add_": "std-method", "swap_": "std-method",
                "sort_": "std-method", "contains_": "std-method", "wrapping": "std-method", "pow_": "std-method",
                "iter_sum": "iterator", "for_each_element": "iterator", "for_ref": "iterator",
                "recursion": "calls-other-method", "helper_call": "calls-other-method",
                "min_of_vectors": "ordering", "pushed_value": "statement-as-value",
                "push_to_element": "assign-target", "unknown_elements": "ordering", "length_of_text": "string"},
    "literals": {"fits_declared": "ok", "wraps_declared": "literal-out-of-range",
                 "wraps_compared": "literal-out-of-range", "wraps_returned": "literal-out-of-range",
                 "wraps_by_return": "literal-out-of-range", "fits_other_side": "ok",
                 "wraps_other_side": "literal-out-of-range", "literal_on_the_left": "literal-out-of-range",
                 "small_untyped": "ok", "big_untyped": "literal-type", "big_untyped_wraps": "literal-type",
                 "suffix_fits": "ok", "suffix_wraps": "literal-out-of-range", "least_i8": "ok",
                 "least_i8_suffix": "ok", "below_i8": "literal-out-of-range", "negative_untyped": "ok",
                 "negative_untyped_big": "literal-type", "pushed": "literal-out-of-range",
                 "stored": "literal-out-of-range", "vector_of_literals": "literal-out-of-range",
                 "vector_untyped": "literal-type", "index_literal": "ok", "method_argument": "literal-out-of-range",
                 "range_typed": "ok", "range_wraps": "literal-out-of-range", "range_untyped": "literal-type",
                 "range_small_untyped": "ok", "spelled": "ok", "hex_that_ends_like_a_float": "ok",
                 "hex_wraps": "literal-out-of-range",
                 "in_a_branch": "literal-out-of-range", "assigned": "literal-out-of-range",
                 "compared_with_length": "ok"},
    "refusals": {
        "uses_macro": "macro", "macro_value": "macro", "vec_repeat": "vec-repeat", "asserts": "assert",
        "asserts_equal": "assert", "panics": "panic", "unreachable_": "panic", "todo_": "panic", "loops": "loop",
        "breaks": "break", "continues": "continue", "matches_": "match", "if_let": "if-let",
        "while_let": "while-let", "let_else": "pattern", "closure": "closure", "tuple_pattern": "pattern",
        "wild_let": "pattern", "for_pattern": "pattern", "mut_loop_variable": "pattern",
        "mut_reference": "reference", "ref_pattern": "reference", "label": "label", "unsafe_": "unsafe",
        "nested_item": "nested-item", "struct_literal": "struct", "tries": "datatype", "string_param": "string",
        "string_literal": "string", "char_param": "char", "char_literal": "char", "float_param": "float",
        "float_literal": "float", "array_param": "fixed-array", "array_literal": "fixed-array",
        "array_repeat": "fixed-array", "bit_and": "bitvector", "shift": "bitvector", "xor_assign": "bitvector",
        "bit_not": "bitvector", "bool_and_without_short_circuit": "bitvector", "constant": "const",
        "bits_constant": "const", "stmt_attribute": "attribute", "fn_attribute": "attribute",
        "generic": "generics", "const_generic": "generics", "impl_trait": "generics",
        "mut_ref_param": "mut-ref-param", "mut_ref_param_with_result": "mut-ref-param",
        "option_result": "datatype", "struct_param": "datatype", "tuple_param": "tuple", "triple": "tuple",
        "pair_of_vectors": "tuple", "tuple_value": "tuple", "map_param": "map", "tree_map_param": "map",
        "set_param": "set", "nothing": "zero-returns", "deep": "nested-seq-depth", "bools": "seq-of-bool",
        "range_value": "range", "compare_vectors": "ordering", "compare_bools": "ordering",
        "expression_statement": "unused-value", "nested_index_assign": "assign-target",
        "raw_identifier": "identifier", "assignment_in_a_value": "statement-as-value",
        "if_without_else_value": "statement-as-value", "several": "macro", "only_a_macro": "macro",
        "asynchronous": "fn-qualifier", "unsafe_function": "unsafe", "foreign": "fn-qualifier",
        "where_clause": "ok", "boxed": "datatype", "never": "unread-type", "pointer": "unread-type",
        "turbofish": "std-call", "method_turbofish": "iterator", "dereferenced_assignment": "reference",
        "number_for_a_refused_type": "datatype", "number_after_a_refused_value": "string",
        "number_before_a_refused_value": "string", "number_with_no_type": "literal-type",
        "returns_early": "zero-returns", "open_range": "range", "pushes_a_vector_of_vectors": "nested-seq-depth",
        "float_written_as_an_integer": "float", "reversed_range": "iterator"},
    "macros": {"build": "assert", "tail": "ok", "others": "macro"},
    "std_imports": {"imported_min": "ok", "imported_max": "ok", "module_min": "ok", "core_max": "ok",
                    "renamed": "std-call", "imported_vec": "ok"},
    "own_macro": {"uses_own": "shadowed-macro", "uses_none": "shadowed-macro"},
    "own_trait": {"takes_the_trait": "own-trait", "another_method": "own-trait", "no_method": "own-trait"},
    "own_names": {"own_u8": "shadowed-name", "bystander": "shadowed-name"},
    "renamed_import": {"length": "shadowed-name", "bystander": "shadowed-name"},
    "imports": {"star_max": "import", "bystander": "import"},
    "named_import": {"takes_the_trait": "import", "bystander": "import"},
    "std_glob": {"plain": "import"},
    "file_macro": {"plain": "file-macro"},
    "file_attribute": {"plain": "file-attribute"},
    "negative": {"sign": "match", "below": "float", "shifted": "datatype", "negated": "ok"},
}

EVERY = [(case, fn, want) for case, fns in EXPECT.items() for fn, want in fns.items()]
READ = [(case, fn) for case, fn, want in EVERY if want == "ok"]


def test_every_function_of_every_case_file_has_its_expected_outcome_here():
    assert sorted(EXPECT) == sorted(p.stem for p in rs.CASES.glob("*.rs"))
    for case, fns in EXPECT.items():
        assert sorted(fns) == sorted(top_functions(case)), case


@pytest.mark.parametrize("case,fn,want", EVERY, ids=[f"{c}.{f}" for c, f, _ in EVERY])
def test_the_outcome_of(case, fn, want):
    r = reading(case, fn)
    assert r.fn == fn
    if want == "ok":
        assert r.refusals == [] and r.refusal is None, r.refusals
        assert r.dafny.startswith(f"// rendered from Rust by t/lift_rust.py: fn {fn}\n")
        assert "\n  ensures true\n" in r.dafny or "\n  ensures forall" in r.dafny
    else:
        assert r.dafny is None
        assert r.refusal[0] == want, r.refusals
        assert r.refusal == r.refusals[0]


# ------------------------------------------------------------------------------------------ what is written --

BODIES = {
    ("basics", "add"): ["result := (a + b);"],
    ("basics", "unsigned"): ["var t: nat := 7;", "if (n > 0) {", "result := t;", "return;", "}", "result := t;"],
    ("basics", "early"): ["if (a > b) {", "result := (a - b);", "return;", "}", "result := (b - a);"],
    ("basics", "count_up"): ["var total := 0;", "var i := 0;", "while (i < n)", "{", "total := (total + i);",
                             "i := (i + 1);", "}", "result := total;"],
    ("basics", "for_range"): ["var total := 0;", "var i := 0;", "while i < n", "decreases n - i", "{",
                              "total := (total + i);", "i := i + 1;", "}", "result := total;"],
    ("basics", "for_inclusive"): ["var total := 0;", "var i := 1;", "while i < (n + 1)", "decreases (n + 1) - i", "{",
                                  "total := (total + i);", "i := i + 1;", "}", "result := total;"],
    # the body pushes to the vector whose length is the end: Rust reads the end once, so it is read once here
    ("basics", "for_end_changes"): ["var v := [n];", "var i := 0;", "var i_end := |v|;", "while i < i_end",
                                    "decreases i_end - i", "{", "v := v + [i];", "i := i + 1;", "}", "result := v;"],
    ("basics", "push_and_set"): ["var v := [x, x];", "v := v + [x];", "v := v[0 := y];", "v := v[1 := (v[1] + 2)];",
                                 "result := v;"],
    ("basics", "tail_if"): ["if (a < b) {", "result := a;", "} else {", "result := b;", "}"],
    ("basics", "if_value"): ["var m := (if (a < b) then a else b);", "result := (m + 1);"],
    ("basics", "else_if"): ["if (a < 0) {", "result := -1;", "} else {", "if (a == 0) {", "result := 0;", "} else {",
                            "result := 1;", "}", "}"],
    ("basics", "pair"): ["result_0 := b;", "result_1 := a;"],
    ("basics", "pair_by_return"): ["if b {", "result_0 := false;", "result_1 := a;", "return;", "}",
                                   "result_0 := true;", "result_1 := (a + 1);"],
    ("basics", "vec_literal"): ["var e: seq<int> := [];", "var w := [a, (a + 1)];", "w := w + [|e|];", "result := w;"],
    ("basics", "slices"): ["var out := v[a..b];", "var tail := v[a..];", "var head := v[..b];", "var all := v;",
                           "out := out + [((tail[0] + head[0]) + all[0])];", "result := out;"],
    ("basics", "inclusive_slice"): ["result := v[a..(b + 1)];"],
    ("basics", "unsigned_elements"): ["var m := 0;", "var i := 0;", "while i < |v|", "decreases |v| - i", "{",
                                      "if (v[i] > m) {", "m := v[i];", "}", "i := i + 1;", "}", "result := m;"],
    ("basics", "mut_param"): ["var a_1 := a;", "a_1 := (a_1 + b);", "result := a_1;"],
    ("basics", "logic"): ["result := ((((a) && (!b))) || (c));"],                 # Rust: (a && !b) || c
    ("basics", "guarded_index"): ["result := (((i < |v|)) && ((v[i] == 0)));"],
    ("basics", "refs"): ["var w := v;", "result := w[i];"],
    ("basics", "only_lifetimes"): ["result := |v|;"],
    ("basics", "pop_statement"): ["var v_1 := v;", "if |v_1| > 0 { v_1 := v_1[..|v_1| - 1]; }", "result := v_1;"],
    ("basics", "block_value"): ["var b := ((var c := (a + 1); (c * 2)));", "result := (b - a);"],
    ("basics", "nested_block"): ["var x := a;", "x := (x + 1);", "result := x;"],
    ("basics", "later_assigned"): ["var x;", "if (a > 0) {", "x := 1;", "} else {", "x := 2;", "}", "result := x;"],
    ("basics", "returns_only"): ["var i := 0;", "while (i < n)", "{", "if (i == 7) {", "result := i;", "return;", "}",
                                 "i := (i + 1);", "}", "result := i;", "return;"],
    ("basics", "flag_loop"): ["var done := false;", "var i := 0;", "while !done", "{", "i := (i + 1);",
                              "if (i >= n) {", "done := true;", "}", "}", "result := i;"],
    ("basics", "constant_function"): ["result := a;"],
    ("basics", "documented"): ["result := a;", "return;"],
    ("basics", "byte_literal"): ["result := 97;"],
    ("basics", "literals"): ["result := (((((a + 1000) + 255) + 3) + 15) + 7);"],
    ("basics", "unit_if"): ["var a_1 := a;", "if c {", "a_1 := (a_1 + 1);", "}", "result := a_1;"],
    ("basics", "equal_vectors"): ["result := (a == b);"],
    ("basics", "nested_vectors"): ["result := (g[i][j] + |g[i]|);"],
    # the loop's own `i` gets another name, and the `i` after the loop is the outer one
    ("basics", "shadowed_loop_variable"): ["var i := 100;", "var s := 0;", "var i_1 := 0;", "while i_1 < n",
                                           "decreases n - i_1", "{", "s := (s + i_1);", "i_1 := i_1 + 1;", "}",
                                           "result := (s + i);"],
    ("basics", "first_repeat"): ["var i := 0;", "while i < |v|", "decreases |v| - i", "{", "var j := (i + 1);",
                                 "while (j < |v|)", "{", "if (v[i] == v[j]) {", "result := j;", "return;", "}",
                                 "j := (j + 1);", "}", "i := i + 1;", "}", "result := |v|;"],
    # Review Focus 1: a name bound twice
    ("names", "block_shadow"): ["var x := a;", "var x_1 := 1;", "var u_y := x_1;", "result := x;"],
    ("names", "loop_shadow"): ["var x := a;", "var s := 0;", "var i := 0;", "while (i < n)", "{",
                               "var x_1 := (x + 1);", "s := (s + x_1);", "i := (i + 1);", "}", "result := (s + x);"],
    ("names", "branch_shadow"): ["var x := a;", "if c {", "var x_1 := 5;", "result := x_1;", "return;", "}",
                                 "result := x;"],
    ("names", "rebind"): ["var x := a;", "var x_1 := (x + 1);", "result := x_1;"],
    ("names", "takes_the_free_name"): ["var x_1 := a;", "var x := x_1;", "var x_2 := (x + 1);", "result := x_2;"],
    ("names", "writes_result"): ["var result := (a + 1);", "result_r := result;"],
    ("names", "reserved"): ["var u_tmp := seq_v;", "var var_v := (u_tmp + 1);", "result := var_v;"],
    ("names", "shadows_parameter"): ["var a_1 := (a + 1);", "result := a_1;"],
    ("names", "end_name"): ["var v := [n];", "var i := 0;", "var i_end := |v|;", "while i < i_end",
                            "decreases i_end - i", "{", "v := v + [i];", "i := i + 1;", "}", "var i_end_1 := |v|;",
                            "result := i_end_1;"],
    ("names", "expression_scope"): ["var x := a;", "var y := ((var x_1 := (x * 2); (x_1 + 1)));",
                                    "result := (x + y);"],
    ("names", "underscore_twin"): ["var u_k_1 := (u_k + 1);", "result := (u_k_1 + u_k);"],
    # Review Focus 2: casts
    ("casts", "widen"): ["result := x;"],
    ("casts", "signed_widen"): ["result := x;"],
    ("casts", "unsigned_to_wider_signed"): ["result := x;"],
    ("casts", "literal_suffix"): ["result := 7;"],
    ("casts", "literal_cast"): ["result := 7;"],
    ("casts", "negative_literal_cast"): ["result := -1;"],
    ("casts", "index_cast"): ["result := v[i];"],
    ("casts", "index_cast_small"): ["result := v[i];"],
    ("casts", "range_cast"): ["result := v[a..b];"],
    ("casts", "inclusive_range_cast_unsigned"): ["result := v[a..(b + 1)];"],
    ("casts", "assigned_index_cast"): ["var v_1 := v;", "v_1 := v_1[i := 0];", "result := v_1;"],
    ("casts", "len_cast"): ["result := |v|;"],
    ("casts", "usize_to_u64"): ["result := n;"],
    ("casts", "u64_to_usize"): ["result := n;"],
    ("casts", "same_type"): ["result := n;"],
    ("casts", "element_widen"): ["result := v[i];"],
    ("casts", "difference_widen"): ["result := ((a - b));"],            # the parentheses of the text are kept
    ("division", "unsigned_div"): ["result := ((a / b) + (a % b));"],
    ("division", "signed_by_literal"): ["result := ((if a >= 0 then a / 3 else -((-a) / 3)) + "
                                        "(if a >= 0 then a % 3 else -((-a) % 3)));"],
    ("division", "euclid"): ["result := ((a / b) + (a % b));"],
    # the type of k is not known, so the form that is right for signed and unsigned is written
    ("division", "untyped_local"): ["var k := 10;", "result := (if k >= 0 then k / 2 else -((-k) / 2));"],
    ("division", "div_assign"): ["var y := x;", "y := (y / 2);", "y := (y % 7);", "result := y;"],
    ("division", "element_div"): ["result := (v[i] / 2);"],
    # the cast is kept for the printer: without it the sum would pass as unsigned and be divided directly
    ("division", "widened_then_divided"): ["result := (if ((x + k)) >= 0 then ((x + k)) / 2 else -((-((x + k))) / 2));"],
    ("division", "widened_untyped_then_divided"): ["var k := -3;", "result := (if ((x + k)) >= 0 then ((x + k)) / 2 "
                                                   "else -((-((x + k))) / 2));"],
    ("division", "length_div"): ["result := (|v| / k);"],
    ("division", "unsigned_through_a_local"): ["var m := (if c then a else b);", "result := (m / k);"],
    # Review Focus 3: methods, each with its plain Rust meaning
    ("methods", "length"): ["result := |v|;"],
    ("methods", "empty"): ["result := (|v| == 0);"],
    ("methods", "copies"): ["var a := v;", "var b := a;", "result := b;"],
    ("methods", "smallest"): ["result := (if a <= b then a else b);"],
    ("methods", "largest"): ["result := (if a >= b then a else b);"],
    ("methods", "magnitude"): ["result := (if a < 0 then -a else a);"],
    ("methods", "std_min"): ["result := (if a <= b then a else b);"],
    ("methods", "std_max"): ["result := (if a >= (b + 1) then a else (b + 1));"],
    ("methods", "new_vec"): ["var v := [];", "v := v + [1];", "result := v;"],
    ("methods", "typed_new_vec"): ["var v := [];", "v := v + [1];", "result := v;"],
    ("methods", "with_capacity"): ["var v := [];", "v := v + [n];", "result := v;"],
    ("std_imports", "imported_min"): ["result := (if a <= b then a else b);"],
    ("std_imports", "imported_max"): ["result := (if a >= b then a else b);"],
    ("std_imports", "module_min"): ["result := (if a <= b then a else b);"],
    ("std_imports", "core_max"): ["result := (if a >= b then a else b);"],
    ("std_imports", "imported_vec"): ["var v := [];", "v := v + [a];", "result := v;"],
    ("types", "boolean"): ["result := !a;"],
    ("types", "full_path"): ["result := |v|;"],
    ("types", "returns_a_reference"): ["result := v[1..];"],
    ("types", "reference_to_integer"): ["if b {", "result := a;", "} else {", "result := (a + 1);", "}"],
    ("types", "bool_pair"): ["result_0 := (a > 0);", "result_1 := a;"],
    ("types", "paren_type"): ["result := a;"],
    ("types", "nested"): ["result := |v|;"],
    ("types", "unsigned_result"): ["result := v;"],
    ("literals", "fits_declared"): ["var x: nat := 200;", "result := x;"],
    ("literals", "fits_other_side"): ["result := (a + 4000000000);"],
    ("literals", "small_untyped"): ["var k := 100;", "result := (a + k);"],
    ("literals", "suffix_fits"): ["result := 200;"],
    ("literals", "least_i8"): ["result := -128;"],
    ("literals", "least_i8_suffix"): ["result := -128;"],
    ("literals", "negative_untyped"): ["var k := -128;", "result := (a + k);"],
    ("literals", "index_literal"): ["result := v[300];"],
    ("literals", "range_typed"): ["var s := 0;", "var u_i := 0;", "while u_i < n", "decreases n - u_i", "{",
                                  "s := (s + 1);", "u_i := u_i + 1;", "}", "result := s;"],
    ("literals", "range_small_untyped"): ["var s := 0;", "var u_i := 0;", "while u_i < 10", "decreases 10 - u_i", "{",
                                          "s := (s + 1);", "u_i := u_i + 1;", "}", "result := s;"],
    ("literals", "spelled"): ["result := ((((a + 1000) + 255) + 240) + 63);"],
    ("literals", "hex_that_ends_like_a_float"): ["result := (a + 7986);"],           # 0x1f32 is no float
    ("literals", "compared_with_length"): ["result := (|v| > 5000000000);"],
    ("refusals", "where_clause"): ["result := (|v| + |w|);"],
    ("macros", "tail"): ["result := [a, (a + 1)];"],
}


@pytest.mark.parametrize("case,fn", sorted(BODIES), ids=[f"{c}.{f}" for c, f in sorted(BODIES)])
def test_the_body_written_for(case, fn):
    assert lines(case, fn) == BODIES[(case, fn)]


def test_a_function_is_a_method_with_no_contract():
    assert ok("basics", "add") == ("// rendered from Rust by t/lift_rust.py: fn add\n\n"
                                   "method add(a: int, b: int) returns (result: int)\n"
                                   "  ensures true\n{\n  result := (a + b);\n}\n")


def test_unsigned_types_keep_their_lower_bound():
    assert header("basics", "unsigned") == ["method unsigned(n: nat) returns (result: nat)", "ensures true"]
    assert header("types", "all_integers")[0] == ("method all_integers(a: int, b: int, c: int, d: int, e: int, "
                                                  "f: int, g: nat, h: nat, i: nat, j: nat, k: nat, l: nat) "
                                                  "returns (result: bool)")


def test_a_sequence_of_unsigned_numbers_states_the_bound_of_its_elements():
    assert header("basics", "unsigned_elements") == [
        "method unsigned_elements(v: seq<int>) returns (result: nat)",
        "requires forall i: int :: 0 <= i < |v| ==> v[i] >= 0", "ensures true"]
    assert "unsigned-elements-bound" in reading("basics", "unsigned_elements").rewrites
    assert header("types", "unsigned_result") == [
        "method unsigned_result(v: seq<int>) returns (result: seq<int>)",
        "requires forall i: int :: 0 <= i < |v| ==> v[i] >= 0",
        "ensures forall i: int :: 0 <= i < |result| ==> result[i] >= 0"]
    assert header("types", "nested")[0] == "method nested(v: seq<seq<int>>) returns (result: nat)"


def test_a_pair_is_two_results():
    assert header("basics", "pair")[0] == "method pair(a: int, b: int) returns (result_0: int, result_1: int)"
    assert header("types", "bool_pair")[0] == "method bool_pair(a: int) returns (result_0: bool, result_1: int)"
    assert "pair-result-as-two-returns" in reading("basics", "pair").rewrites


def test_the_result_and_reserved_words_get_names_dafny_accepts():
    assert header("names", "writes_result")[0] == "method writes_result(a: int) returns (result_r: int)"
    assert header("names", "reserved")[0] == "method reserved(seq_v: int) returns (result: int)"


def test_the_constants_of_the_integer_types_are_their_numbers():
    text = ok("basics", "limits")
    for part in ("(a < 9223372036854775807)", "(a > -9223372036854775808)", "(a != 255)"):
        assert part in text


def test_what_a_rule_dropped_or_widened_is_on_the_reading():
    def has(case, fn, *names):
        got = reading(case, fn).rewrites
        assert got == sorted(got) and set(names) <= set(got), (case, fn, got)

    has("basics", "add", "machine-int-widened")
    has("basics", "for_range", "for-range-as-while")
    has("basics", "mut_param", "mut-param-as-local")
    has("basics", "refs", "shared-ref-as-value")
    has("basics", "guarded_index", "shared-ref-as-value")           # a `&` in the signature alone
    has("names", "rebind", "shadowing-let-renamed")
    has("names", "shadows_parameter", "shadowing-let-renamed")
    has("basics", "shadowed_loop_variable", "shadowing-let-renamed")
    has("casts", "widen", "machine-int-widened")
    has("casts", "index_cast", "index-cast", "usize-as-64-bits")
    has("casts", "range_cast", "index-cast", "usize-as-64-bits")
    has("casts", "usize_to_u64", "usize-as-64-bits")
    has("casts", "u64_to_usize", "usize-as-64-bits")
    has("casts", "len_cast", "usize-as-64-bits")
    has("literals", "compared_with_length", "usize-as-64-bits")
    has("division", "signed_by_literal", "exec-truncating-div-written-out")
    has("methods", "with_capacity", "capacity-dropped")
    assert "shadowing-let-renamed" not in reading("basics", "mut_param").rewrites
    assert "shadowing-let-renamed" not in reading("basics", "add").rewrites
    assert "usize-as-64-bits" not in reading("casts", "widen").rewrites
    assert reading("types", "boolean").rewrites == []


def test_the_signature_is_on_the_reading():
    r = reading("basics", "unsigned")
    assert r.params == [{"name": "n", "rust": "u32", "kind": "nat"}]
    assert r.returns == {"rust": "u64", "kind": "nat"}
    r = reading("basics", "slices")
    assert r.params[0] == {"name": "v", "rust": "&[i32]", "kind": "seq"}
    assert r.returns == {"rust": "Vec<i32>", "kind": "seq"}
    assert reading("basics", "pair").returns == {"rust": "(i32, i32)", "kind": "pair"}
    assert reading("types", "full_path").params == [{"name": "v", "rust": "std::vec::Vec<u8>", "kind": "seq"}]
    r = reading("refusals", "float_param")                           # refused: what was seen is still said
    assert r.params == [{"name": "x", "rust": "f64", "kind": None}] and r.returns == {"rust": "f64", "kind": None}


# ----------------------------------------------------------------------------- what the compiler is asked --

def test_the_reading_says_what_it_took_each_name_to_be():
    assert reading("basics", "count_up").claims["bindings"] == [["n", "u64"], ["total", None], ["i", None]]
    assert reading("basics", "vec_literal").claims["bindings"] == [["a", "i64"], ["e", "[i64]"], ["w", "[i64]"]]
    assert reading("basics", "slices").claims["bindings"][:4] == [["v", "[i32]"], ["a", "usize"], ["b", "usize"],
                                                                  ["out", "[i32]"]]
    assert reading("basics", "mut_param").claims["bindings"] == [["a", "u64"], ["b", "u64"]]
    assert reading("names", "rebind").claims["bindings"] == [["a", "i32"], ["x", "i32"], ["x", "i32"]]
    assert reading("basics", "for_range").claims["bindings"] == [["n", "usize"], ["total", None], ["i", "usize"]]
    assert reading("basics", "later_assigned").claims["bindings"] == [["a", "i32"], ["x", None]]
    assert reading("methods", "new_vec").claims["bindings"] == [["v", None]]


def test_the_reading_says_which_type_it_gave_each_number():
    assert reading("literals", "fits_declared").claims["literals"] == [[200, "u8"]]
    assert reading("literals", "small_untyped").claims["literals"] == [[100, None]]
    assert reading("literals", "least_i8").claims["literals"] == [[-128, "i8"]]
    assert reading("literals", "suffix_fits").claims["literals"] == [[200, "u8"]]
    assert reading("literals", "index_literal").claims["literals"] == [[300, "usize"]]
    assert reading("basics", "literals").claims["literals"] == [[1000, "u64"], [255, "u64"], [3, "u64"], [15, "u64"],
                                                                [7, "u64"]]
    assert reading("basics", "byte_literal").claims["literals"] == [[97, "u8"]]


def test_the_reading_says_which_casts_and_standard_functions_it_relied_on():
    assert reading("casts", "widen").claims["casts"] == [["u32", "u64"]]
    assert reading("casts", "index_cast").claims["casts"] == [["i64", "usize"]]
    assert reading("casts", "len_cast").claims["casts"] == [["usize", "i64"]]
    assert reading("basics", "add").claims == {"bindings": [["a", "i64"], ["b", "i64"]], "literals": [], "casts": [],
                                               "calls": []}
    assert reading("methods", "smallest").claims["calls"] == ["min"]
    assert reading("methods", "std_min").claims["calls"] == ["cmp::min"]
    assert reading("methods", "magnitude").claims["calls"] == ["abs"]
    assert reading("methods", "with_capacity").claims["calls"] == ["Vec::with_capacity", "push"]
    assert sorted(reading("basics", "vec_literal").claims["calls"]) == ["len", "push", "vec!", "vec!"]
    assert reading("basics", "slices").claims["calls"].count("slice") == 4
    assert reading("division", "euclid").claims["calls"] == ["div_euclid", "rem_euclid"]


# ------------------------------------------------------------------------------------------------- refusals --

def test_every_refusal_is_collected_in_order():
    assert reasons("refusals", "several") == ["macro", "loop", "as-cast"]
    assert reasons("refusals", "asserts_equal") == ["assert", "assert"]
    assert reasons("refusals", "nested_item") == ["nested-item", "calls-other-method"]
    assert reasons("refusals", "mut_ref_param") == ["mut-ref-param", "zero-returns"]
    assert reasons("methods", "pop_") == ["datatype", "datatype"]
    assert reasons("methods", "pushed_value") == ["statement-as-value", "pattern"]


def test_one_cause_is_one_refusal():
    """A name whose binding was refused, or a value that was, raises nothing more: the count of Task 7 asks how many
    functions one new rule would unlock, and a refusal that only follows from another would hide that."""
    assert reasons("refusals", "string_literal") == ["string"]
    assert reasons("refusals", "tuple_pattern") == ["pattern", "tuple"]
    assert reasons("refusals", "matches_") == ["match"]
    assert reasons("refusals", "closure") == ["closure"]
    assert reasons("refusals", "generic") == ["generics"]
    assert reasons("refusals", "const_generic") == ["generics"]
    assert reasons("refusals", "char_literal") == ["char"]
    assert reasons("refusals", "pointer") == ["unread-type"]
    assert reasons("refusals", "if_let") == ["if-let"]
    assert reasons("refusals", "while_let") == ["while-let"]
    assert reasons("refusals", "for_pattern") == ["pattern", "iterator", "iterator"]
    assert reasons("refusals", "asserts") == ["assert"]
    assert reasons("refusals", "expression_statement") == ["unused-value"]
    assert reasons("casts", "to_float") == ["as-cast"]
    assert reasons("methods", "swap_") == ["std-method"]
    assert reasons("methods", "helper_call") == ["calls-other-method"]
    assert reasons("refusals", "returns_early") == ["zero-returns"]
    assert reasons("refusals", "open_range") == ["range"]
    assert reasons("refusals", "pushes_a_vector_of_vectors") == ["nested-seq-depth"]
    assert reading("refusals", "reversed_range").refusals == [("iterator", ".rev() on a range")]
    assert reasons("refusals", "float_written_as_an_integer") == ["float", "float"]


def test_a_cast_at_the_end_of_an_inclusive_slice_is_not_read_as_its_operand():
    """`v[a..=b as usize]` ends one past b. Read as b itself, b = -1 would end the slice at 0, an answer where Rust
    panics; so a signed bound there is refused, and an unsigned one is read as any cast that keeps the value."""
    assert reading("casts", "inclusive_range_cast").refusals == [("as-cast", "i64 as usize")]
    assert reading("casts", "range_cast").refusal is None


def test_a_number_beside_something_refused_is_no_refusal_of_its_own():
    """A number with no suffix takes its type from what stands beside it. Where that was refused, the number has
    nothing to answer for; where it was read and names no type, the number is refused as before."""
    assert reasons("refusals", "number_for_a_refused_type") == ["datatype"]
    assert reasons("refusals", "number_after_a_refused_value") == ["string"]
    assert reasons("refusals", "number_before_a_refused_value") == ["string"]
    assert reading("refusals", "number_with_no_type").refusals == [
        ("literal-type", "300: nothing here names its type")]
    assert reading("literals", "big_untyped").refusals[0][0] == "literal-type"


def test_a_refusal_of_the_file_stands_on_every_function_of_it():
    for case, fn, name in (("own_macro", "uses_none", "shadowed-macro"), ("own_trait", "no_method", "own-trait"),
                           ("own_names", "bystander", "shadowed-name"), ("imports", "bystander", "import"),
                           ("named_import", "bystander", "import"), ("std_glob", "plain", "import"),
                           ("renamed_import", "bystander", "shadowed-name"), ("file_macro", "plain", "file-macro"),
                           ("file_attribute", "plain", "file-attribute")):
        assert reasons(case, fn) == [name], (case, fn)


def test_the_refusal_says_what_was_seen():
    assert reading("refusals", "uses_macro").refusal == ("macro", "println!")
    assert reading("casts", "narrow").refusal == ("as-cast", "u64 as u32")
    assert reading("casts", "unknown_source").refusal == ("as-cast", "source type not known as u8")
    assert reading("casts", "bool_as_int").refusal == ("as-cast", "bool as i32")
    assert reading("literals", "wraps_declared").refusal == ("literal-out-of-range", "300 as u8")
    assert reading("literals", "below_i8").refusal == ("literal-out-of-range", "-129 as i8")
    assert reading("methods", "own_min").refusal == ("calls-other-method", "min")
    assert reading("methods", "wrapping").refusal == ("std-method", ".wrapping_add()")
    assert reading("own_trait", "no_method").refusal == ("own-trait", "trait Len")
    assert reading("own_names", "bystander").refusal == ("shadowed-name", "type u8")
    assert reading("imports", "bystander").refusal == ("import", "use inner::*")
    assert reading("named_import", "bystander").refusal == ("import", "use inner::Len")
    assert reading("std_glob", "plain").refusal == ("import", "use std::collections::*")
    assert reading("renamed_import", "bystander").refusal == ("shadowed-name",
                                                              "use std::collections::VecDeque as Vec")
    assert reading("file_macro", "plain").refusal == ("file-macro", "make!")
    assert reading("file_attribute", "plain").refusal == ("file-attribute", "#![no_implicit_prelude]")


def test_no_function_and_two_functions():
    tree = rs.recorded("basics")
    r = lift_rust.read(tree, "nowhere")
    assert r.dafny is None and r.refusal[0] == "no-function" and r.refusals == [r.refusal]
    tree["file"]["items"].append(json.loads(json.dumps(tree["file"]["items"][0])))
    assert lift_rust.read(tree, "add").refusal[0] == "ambiguous-function"
    inner = rs.recorded("imports")                    # a function inside a module is not a function of the file
    assert lift_rust.read(inner, "max").refusal[0] == "no-function"


def tail_of(tree: dict, fn: str) -> dict:
    """The last statement's expression of a function of the tree."""
    return rs.function(tree, fn)["stmts"][-1]["expr"][0]


def test_an_unknown_key_is_refused_not_skipped():
    tree = rs.recorded("basics")
    tail_of(tree, "add")["binary"]["dawnr_test"] = 1
    r = lift_rust.read(tree, "add")
    assert r.dafny is None and r.refusal[0] == "unread-syntax" and "dawnr_test" in r.refusal[1]
    tree = rs.recorded("basics")
    rs.function(tree, "add")["dawnr_test"] = 1
    assert lift_rust.read(tree, "add").refusal[0] == "unread-syntax"
    tree = rs.recorded("basics")
    rs.function(tree, "count_up")["stmts"][0]["let"]["dawnr_test"] = 1
    assert lift_rust.read(tree, "count_up").refusal[0] == "unread-syntax"
    tree = rs.recorded("basics")
    rs.function(tree, "add")["inputs"][0]["typed"]["ty"]["path"]["dawnr_test"] = 1
    assert lift_rust.read(tree, "add").refusal[0] == "unread-syntax"
    tree = rs.recorded("basics")
    tree["file"]["dawnr_test"] = 1
    assert lift_rust.read(tree, "add").refusal[0] == "unread-item"


def test_an_unknown_node_kind_is_refused():
    tree = rs.recorded("basics")
    rs.function(tree, "add")["stmts"][-1]["expr"][0] = {"new_kind": {}}
    assert lift_rust.read(tree, "add").refusal == ("unread-syntax", "the expression kind new_kind")
    tree = rs.recorded("basics")
    rs.function(tree, "add")["stmts"].insert(0, {"new_statement": {}})
    assert lift_rust.read(tree, "add").refusal[0] == "unread-syntax"
    tree = rs.recorded("basics")
    rs.function(tree, "add")["inputs"][0]["typed"]["ty"] = {"new_type": {}}
    assert lift_rust.read(tree, "add").refusal[0] == "unread-type"
    tree = rs.recorded("basics")
    tree["file"]["items"].append({"new_item": {}})
    assert lift_rust.read(tree, "add").refusal == ("unread-item", "new_item")


def test_an_attribute_inside_a_body_is_refused_wherever_it_stands():
    tree = rs.recorded("basics")
    tail_of(tree, "add")["binary"]["attrs"] = [{"meta": {"path": {"segments": [{"ident": "rustfmt"}]}}, "style": "outer"}]
    assert lift_rust.read(tree, "add").refusal[0] == "attribute"
    assert reading("refusals", "stmt_attribute").refusal == ("attribute", "on a `let`")
    assert reading("refusals", "fn_attribute").refusal == ("attribute", "#[cfg] on the function")


def test_a_tree_that_is_not_the_helpers_is_refused_and_nothing_is_raised():
    for bad in ({}, {"file": 3}, {"file": {"items": 7}}, {"file": {"items": [{"fn": {"ident": "f"}}]}},
                {"file": {"items": [{"fn": {"ident": "f", "inputs": 5, "output": None, "stmts": "x"}}]}},
                {"file": {"items": [{"fn": {"ident": "f", "inputs": [], "output": {"path": 1}, "stmts": [3]}}]}},
                {"file": {"items": [{"fn": {"ident": "f", "inputs": [None], "output": [], "stmts": [{"expr": 1}]}}]}}):
        r = lift_rust.read(bad, "f")
        assert r.dafny is None and r.refusal is not None, bad


def test_a_function_nested_too_deeply_is_refused():
    tree = rs.recorded("basics")
    stmt = rs.function(tree, "add")["stmts"][-1]["expr"]
    for _ in range(20000):
        stmt[0] = {"paren": {"expr": stmt[0]}}
    r = lift_rust.read(tree, "add")
    assert r.dafny is None and r.refusal[0] == "too-deep"


def method_node(tree: dict, fn: str) -> dict:
    return tail_of(tree, fn)["method_call"]


# The names lift_verus.Renderer.method reads with their Verus meaning (a `first` there is `v[0]`, an `add` is `+`).
PRINTER_METHODS = ("index", "spec_index", "subrange", "take", "skip", "first", "last", "drop_last", "drop_first",
                   "add", "contains", "update", "map", "map_values", "get", "view", "deep_view", "as_slice", "into",
                   "set", "insert", "remove")


@pytest.mark.parametrize("name", PRINTER_METHODS)
def test_a_method_the_printer_knows_from_verus_is_refused_here(name):
    for count in (0, 1, 2):
        tree = rs.recorded("methods")
        node = method_node(tree, "length")
        node["method"] = name
        node["args"] = [{"lit": {"int": "1"}}] * count
        r = lift_rust.read(tree, "length")
        assert r.dafny is None and r.refusal[0] in ("std-method", "iterator", "datatype"), (name, count, r.dafny)


def test_a_method_with_the_wrong_number_of_arguments_is_refused():
    tree = rs.recorded("methods")
    method_node(tree, "length")["args"] = [{"lit": {"int": "1"}}]
    assert lift_rust.read(tree, "length").refusal[0] == "std-method"
    tree = rs.recorded("methods")
    method_node(tree, "smallest")["args"] = []
    assert lift_rust.read(tree, "smallest").refusal[0] == "std-method"
    tree = rs.recorded("methods")
    method_node(tree, "length")["turbofish"] = {"args": []}
    assert lift_rust.read(tree, "length").refusal[0] == "std-method"


def tags(tree, found: list) -> list:
    """Every (tag, name) of a method or call node in the tree handed to the printer."""
    if isinstance(tree, tuple):
        if tree and tree[0] == "method":
            found.append(("method", tree[2]))
        if tree and tree[0] == "call":
            found.append(("call", tree[1]))
        for part in tree:
            tags(part, found)
    elif isinstance(tree, (list, dict)):
        for part in (tree.values() if isinstance(tree, dict) else tree):
            tags(part, found)
    return found


def test_the_printer_only_sees_names_the_walker_made():
    """The gatekeeper: nothing reaches lift_verus's printer that the walker did not check. The printer reads more
    method and call names than these, with their Verus meaning."""
    seen = set()
    for case, fn in READ:
        walked = lift_rust._walk(rs.recorded(case), fn)
        assert walked.refusals == [] and walked.exec is not None, (case, fn)
        seen |= set(tags(walked.exec.body, []))
    assert seen == {("method", "len"), ("method", "subrange"), ("method", "take"), ("method", "skip"),
                    ("method", "push"), ("method", "pop"), ("method", "abs"), ("call", "Vec::new"),
                    ("call", "std::cmp::min"), ("call", "std::cmp::max")}


def test_the_two_ways_the_reader_types_an_expression_agree():
    """`natural` types an expression without recording anything; `value` types it while it reads. With the check on,
    a difference between the two raises."""
    lift_rust.SELF_CHECK = True
    try:
        for case, fn, _ in EVERY:
            reading(case, fn)
    finally:
        lift_rust.SELF_CHECK = False


def test_no_reading_of_a_case_met_a_broken_tree_or_the_printers_own_refusal():
    for case, fn, _ in EVERY:
        for reason, detail in reading(case, fn).refusals:
            assert "helper's format" not in detail, (case, fn, detail)
            assert reason != "verus-unparsed", (case, fn, detail)
            assert reason != "reader-fault", (case, fn, detail)


def test_a_fault_of_the_printer_is_a_refusal_and_is_raised_under_the_self_check(monkeypatch):
    def broken(*args, **kwargs):
        raise KeyError("a fault")

    monkeypatch.setattr(lift_rust.lv, "_render_file", broken)
    r = reading("basics", "add")
    assert r.dafny is None and r.refusals == [("verus-unparsed", "the printer failed (KeyError)")]
    monkeypatch.setattr(lift_rust, "SELF_CHECK", True)
    with pytest.raises(KeyError):
        reading("basics", "add")


def test_a_fault_of_the_walk_has_its_own_name_and_is_raised_under_the_self_check(monkeypatch):
    def broken(self, tree):
        raise KeyError("a fault")

    monkeypatch.setattr(lift_rust._Walk, "run", broken)
    r = reading("basics", "add")
    assert r.dafny is None and r.refusals == [("reader-fault", "the walk failed (KeyError)")]
    monkeypatch.setattr(lift_rust, "SELF_CHECK", True)
    with pytest.raises(KeyError):
        reading("basics", "add")


def test_the_question_mark_is_refused_by_its_own_name():
    assert "try" in reasons("refusals", "tries")


# Every alphabetic string of the grammar of the pinned Dafny, Source/DafnyCore/Dafny.atg at v4.11.0, whose TOKENS
# section says: "all alphabetic strings used in the grammar become reserved words automatically". Left out: `bv`, the
# start of the bit-vector names, and `object?`, which no Rust name can be.
DAFNY_WORDS = (
    "ORDINAL abstract allocated array as assert assigned assume bool break by calc case char class codatatype colemma "
    "const constructor continue copredicate datatype decreases else ensures exists expect export extends false field for "
    "forall fresh function ghost greatest hide if imap import in include inductive int invariant is iset iterator label "
    "least lemma locals map match method modifies modify module multiset nameonly nat new newtype nonincreases null "
    "object old older opaque opened predicate print provides reads real refines replaceable replaces requires return "
    "returns reveal reveals seq set static string then this trait true twostate type unchanged var while witness yield "
    "yields").split()
# the words the grammar's own `Ident` turns back into a name ("convert it to an ident")
DAFNY_NAMES_AFTER_ALL = {"least", "greatest", "older", "opaque", "hide", "reveal", "field", "locals"}


def test_a_word_the_pinned_dafny_reserves_is_renamed_or_refused():
    assert len(DAFNY_WORDS) == 100
    for word in DAFNY_WORDS:
        kept = lift_rust.lv.dn(word) == word and not lift_rust._DAFNY_TOKEN.fullmatch(word)
        assert not kept or word in DAFNY_NAMES_AFTER_ALL, word
    assert lift_rust.lv.dn("assigned") == "assigned_v" and lift_rust.lv.dn("replaces") == "replaces_v"


def test_a_number_token_is_read_as_rustc_writes_it():
    assert lift_rust._int_literal("1_000u64") == (1000, "u64")
    assert lift_rust._int_literal("0xff") == (255, None)
    assert lift_rust._int_literal("0x1f32") == (7986, None)             # hex digits, not a float's suffix
    assert lift_rust._int_literal("0b1111_0000") == (240, None)
    assert lift_rust._int_literal("0o7_7i8") == (63, "i8")
    assert lift_rust._int_literal("1f32") is None
    assert lift_rust._int_literal("0b12") is None
    assert lift_rust._int_literal(chr(0x663)) is None                   # a digit that is not ASCII
    assert lift_rust._int_literal("") is None


def test_every_refusal_name_is_documented():
    seen = {reason for case, fn, _ in EVERY for reason, _ in reading(case, fn).refusals}
    seen |= {"no-function", "ambiguous-function", "unread-syntax", "unread-item", "too-deep", "not-parsed", "reader-fault"}
    assert seen <= set(lift_rust.REFUSALS), sorted(seen - set(lift_rust.REFUSALS))
    for name, sentence in lift_rust.REFUSALS.items():
        assert sentence.endswith(".") and len(sentence) > 20, name
    wanted = {want for _, _, want in EVERY if want != "ok"}
    assert wanted <= set(lift_rust.REFUSALS)


# ------------------------------------------------------------------------------ the guard on the whole file --

def with_item(case: str, item: dict) -> dict:
    tree = rs.recorded(case)
    tree["file"]["items"].insert(0, item)
    return tree


def attribute(name: str) -> dict:
    return {"meta": {"path": {"segments": [{"ident": name}]}}, "style": "outer"}


def test_a_name_the_reader_relies_on_must_not_be_the_files_own():
    for kind in ("struct", "enum", "union", "type", "mod", "const", "static", "fn", "trait"):
        for name in ("Vec", "u8", "usize", "bool", "std", "core", "i64"):
            body = {"ident": name}
            if kind == "fn":
                body.update(inputs=[], output=None, stmts=[])
            r = lift_rust.read(with_item("basics", {kind: body}), "add")
            assert r.dafny is None, (kind, name)
            assert "shadowed-name" in [reason for reason, _ in r.refusals], (kind, name, r.refusals)
    assert lift_rust.read(with_item("basics", {"struct": {"ident": "Point"}}), "add").refusal is None
    assert lift_rust.read(with_item("basics", {"mod": {"ident": "tests", "attrs": [attribute("cfg")]}}),
                          "add").refusal is None


def test_a_macro_named_as_one_the_helper_opens_is_refused_wherever_it_is_defined():
    macro = {"macro": {"ident": "assert", "path": {"segments": [{"ident": "macro_rules"}]}, "delimiter": "brace",
                       "tokens": []}}
    assert lift_rust.read(with_item("basics", macro), "add").refusal == ("shadowed-macro", "macro_rules! assert")
    inside = {"mod": {"ident": "m", "content": [macro]}}
    assert lift_rust.read(with_item("basics", inside), "add").refusal[0] == "shadowed-macro"
    carried = {"mod": {"ident": "m", "attrs": [attribute("macro_use")]}}
    assert lift_rust.read(with_item("basics", carried), "add").refusal[0] == "shadowed-macro"
    other = {"macro": {"ident": "mine", "path": {"segments": [{"ident": "macro_rules"}]}, "delimiter": "brace",
                       "tokens": []}}
    assert lift_rust.read(with_item("basics", other), "add").refusal is None


def test_a_trait_for_a_type_of_the_file_is_no_refusal_and_one_for_another_type_is():
    def implement(for_type):
        return {"impl": {"items": [], "self_ty": for_type, "trait": [False, {"segments": [{"ident": "Clone"}]}]}}

    own = {"path": {"segments": [{"ident": "Point"}]}}
    assert lift_rust.read(with_item("refusals", implement(own)), "where_clause").refusal is None
    assert lift_rust.read(with_item("refusals", implement({"reference": {"elem": own}})),
                          "where_clause").refusal is None
    for other in ({"path": {"segments": [{"ident": "i32"}]}}, {"path": {"segments": [{"ident": "T"}]}},
                  {"slice": {"elem": own}}, {"tuple": {"elems": [own, own]}}):
        assert lift_rust.read(with_item("refusals", implement(other)), "where_clause").refusal[0] == "own-trait"
    inherent = {"impl": {"items": [], "self_ty": own}}
    assert lift_rust.read(with_item("refusals", inherent), "where_clause").refusal is None


def use(*path, glob=False, rename=None) -> dict:
    """A `use` item for a path, written as the helper writes it."""
    leaf = "*" if glob else {"rename": {"ident": path[-1], "rename": rename}} if rename else {"ident": path[-1]}
    for part in reversed(path[:-1] if not glob else path):
        leaf = {"path": {"ident": part, "tree": leaf}}
    return {"use": {"tree": leaf}}


def test_only_named_imports_from_the_standard_library_are_let_through():
    def first(item):
        r = lift_rust.read(with_item("basics", item), "add")
        return r.refusal and r.refusal[0]

    assert first(use("std", "collections", "HashMap")) is None
    assert first(use("core", "cmp", "Ordering")) is None
    assert first(use("alloc", "vec", "Vec")) is None
    assert first(use("std", "vec")) is None
    assert first(use("std", "cmp", "self")) is None
    assert first(use("std", "collections", "HashMap", rename="Map")) is None
    assert first(use("crate", "helpers", "thing")) == "import"
    assert first(use("super", "thing")) == "import"
    assert first(use("self", "inner", "thing")) == "import"
    assert first(use("rand", "Rng")) == "import"
    assert first(use("std", "collections", glob=True)) == "import"
    assert first(use("std", "collections", "VecDeque", rename="Vec")) == "shadowed-name"
    assert first(use("std", "primitive", "u16", rename="u8")) == "shadowed-name"
    assert first(use("std", "println", rename="vec")) == "shadowed-name"
    assert first(use("std", "debug_assert", rename="assert")) == "shadowed-name"
    assert first(use("std", "os", "raw", "c_int", rename="i32")) == "shadowed-name"
    assert first({"use": {"tree": {"path": {"ident": "std", "tree": {"group": [
        {"path": {"ident": "cmp", "tree": {"ident": "min"}}}, {"path": {"ident": "mine", "tree": "*"}}]}}}}}) == "import"


def test_min_and_max_are_the_standard_ones_only_through_the_files_imports():
    tree = rs.recorded("std_imports")
    assert lift_rust.read(tree, "imported_min").refusal is None
    tree["file"]["items"] = [item for item in tree["file"]["items"] if "use" not in item]
    assert lift_rust.read(tree, "imported_min").refusal == ("std-call", "min")
    assert lift_rust.read(tree, "module_min").refusal == ("std-call", "cmp::min")
    assert lift_rust.read(tree, "core_max").refusal is None                     # written with its whole path
    swapped = rs.recorded("std_imports")
    swapped["file"]["items"].insert(0, use("std", "cmp", "max", rename="min"))  # the file calls `max` `min`
    assert lift_rust.read(swapped, "module_min").refusal is None
    del swapped["file"]["items"][3]                                             # the honest import of min and max
    assert lift_rust.read(swapped, "imported_min").refusal == ("std-call", "min")


def test_an_item_the_guard_has_no_rule_for_is_refused():
    assert lift_rust.read(with_item("basics", {"extern_crate": {"ident": "alloc"}}), "add").refusal == (
        "unread-item", "extern_crate")
    assert lift_rust.read(with_item("basics", {"foreign_mod": {"items": []}}), "add").refusal[0] == "unread-item"


def test_only_attributes_that_change_nothing_are_let_through_on_the_function():
    def with_attribute(name):
        tree = rs.recorded("basics")
        rs.function(tree, "add")["attrs"] = [attribute(name)]
        r = lift_rust.read(tree, "add")
        return r.refusal

    for name in ("doc", "inline", "must_use", "allow", "expect", "warn", "deny", "forbid"):
        assert with_attribute(name) is None, name
    for name in ("cfg", "cfg_attr", "test", "track_caller", "no_mangle", "target_feature", "cold", "derive"):
        assert with_attribute(name) == ("attribute", f"#[{name}] on the function"), name


def test_only_lint_and_doc_attributes_of_the_file_are_let_through():
    def file_attribute(name):
        tree = rs.recorded("basics")
        tree["file"]["attrs"] = [dict(attribute(name), style="inner")]
        r = lift_rust.read(tree, "add")
        return r.refusal and r.refusal[0]

    for name in ("allow", "warn", "deny", "forbid", "expect", "doc"):
        assert file_attribute(name) is None, name
    for name in ("no_implicit_prelude", "no_std", "feature", "cfg", "cfg_attr", "macro_use", "recursion_limit"):
        assert file_attribute(name) == "file-attribute", name


# ------------------------------------------------------------------------------------- with the helper built --

@needs_helper
def test_render_reads_the_text_as_read_reads_the_recorded_tree():
    for case in ("basics", "names", "casts", "literals", "methods"):
        source = (rs.CASES / f"{case}.rs").read_text(encoding="utf-8")
        for fn in top_functions(case):
            assert lift_rust.render(source, fn) == reading(case, fn), (case, fn)


@needs_helper
def test_a_file_that_does_not_parse_is_a_refusal():
    r = lift_rust.render("fn broken( {", "broken")
    assert r.dafny is None and r.refusal[0] == "not-parsed" and r.refusals == [r.refusal]
