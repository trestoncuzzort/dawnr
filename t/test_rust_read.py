"""t/rust_read.py: a Rust file read without a compiler, far enough to pose one free function: its signature, its
doc comment, its text and the file's functions it calls. What the scanner must not mistake for a function follows
the Rust Reference's lexical rules (doc.rust-lang.org/reference/tokens.html: nested block comments, raw strings with
any number of #, character literals against lifetimes) and its function items
(doc.rust-lang.org/reference/items/functions.html). A misread cannot give a false result: the compiler checks the
caller written from it against the real signature."""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import rust_read as rr                                          # noqa: E402

GCD = "/// The greatest common divisor.\npub fn gcd(mut a: u64, mut b: u64) -> u64 {\n    while b != 0 { let t = b; b = a % b; a = t; }\n    a\n}\n"


def test_a_plain_function_is_read_with_its_types_its_doc_comment_and_its_text():
    f = rr.read_function(GCD)
    assert (f["fn"], f["params"], f["kinds"], f["written"]) == ("gcd", ["a", "b"], ["int", "int"], ["u64", "u64"])
    assert f["doc"] == "The greatest common divisor." and f["language"] == "Rust" and f["code"] == GCD
    assert f["definition"].startswith("pub fn gcd(") and f["definition"].rstrip().endswith("}")
    assert f["rust"]["returns"] == {"k": "int", "name": "u64"} and f["rust"]["adapters"] == []
    assert [p["by"] for p in f["rust"]["params"]] == ["value", "value"]


@pytest.mark.parametrize("written, kind", [
    ("i32", "int"), ("usize", "int"), ("bool", "bool"), ("String", "str"), ("&str", "str"), ("Vec<i64>", "list[int]"),
    ("&[u8]", "list[int]"), ("&Vec<Vec<i32>>", "list[list[int]]"), ("(i64, bool)", "tuple[int, bool]"),
    ("&[String]", "list[str]"), ("Vec<(i64, i64)>", "list[tuple[int, int]]"), ("std::vec::Vec<i64>", "list[int]"),
    ("&i64", "int"), ("&(i64, String)", "tuple[int, str]")])
def test_each_carried_type_has_its_kind(written, kind):
    assert rr.read_function(f"fn f(x: {written}) -> i64 {{ 0 }}")["kinds"] == [kind]


@pytest.mark.parametrize("source, fn, word, reason", [
    ("struct S;\n", None, "the file has no free function", "no free function"),
    ("fn a(x: i64) -> i64 { x }\nfn b(x: i64) -> i64 { x }\n", None, "more than one function; say which with --fn (a, b)", "more than one function"),
    ("fn a(x: i64) -> i64 { x }\n", "b", "no free function `b`", "no free function"),
    ("struct S;\nimpl S { fn m(&self, x: i64) -> i64 { x } }\n", "m", "`m` is a method; only free functions are read", "method"),
    ("fn a() -> i64 { 1 }\n", None, "`a` takes no parameter", "no parameter"),
    ("fn a(x: f64) -> i64 { 0 }\n", None, "`x: f64` is a float; floats are not read yet", "float"),
    ("fn a(x: i64) -> f32 { 0.0 }\n", None, "returns `f32`, a float; floats are not read yet", "float"),
    ("fn a(m: std::collections::HashMap<i64, i64>) -> i64 { 0 }\n", None, "is not a type this reads (integers, bool", "type not read"),
    ("fn a(x: &[&str]) -> i64 { 0 }\n", None, "`x: &[&str]` holds a reference inside a collection; that is not carried yet", "reference inside a collection"),
    ("fn a(x: Option<i64>) -> i64 { 0 }\n", None, "`x: Option<i64>` is an optional argument; those are not posed yet", "optional argument"),
    ("fn a(x: [i64; 3]) -> i64 { 0 }\n", None, "`x: [i64; 3]` is a fixed-size array; arrays are not posed yet", "fixed-size array"),
    ("fn a(x: i64) -> Option<Option<i64>> { None }\n", None, "an Option inside an Option cannot cross", "option inside option"),
    ("fn a(x: Result<i64, String>) -> i64 { 0 }\n", None, "is not a type this reads", "type not read"),
    ("fn a(f: impl Fn(i64) -> i64) -> i64 { f(1) }\n", None, "is not a type this reads", "type not read"),
    ("fn a(c: char) -> i64 { 0 }\n", None, "is not a type this reads", "type not read"),
    ("fn a<const N: usize>(x: [i64; N]) -> i64 { 0 }\n", None, "`a` has a const generic", "const generic"),
    ("unsafe fn a(x: i64) -> i64 { x }\n", None, "`a` is unsafe; only a plain function is read", "not a plain function"),
    ("async fn a(x: i64) -> i64 { x }\n", None, "`a` is async; only a plain function is read", "not a plain function"),
    ("fn a(x: i64) { }\n", None, "`a` returns nothing and changes none of its arguments", "returns nothing")])
def test_what_is_not_read_is_refused_by_name(source, fn, word, reason):
    with pytest.raises(rr.Refused, match=re.escape(word)) as refused:
        rr.read_function(source, fn)
    assert refused.value.reason == reason


def test_one_public_function_beside_private_helpers_needs_no_fn():
    assert rr.read_function("fn h(x: i64) -> i64 { x }\npub fn f(n: i64) -> i64 { h(n) }\n")["fn"] == "f"


def test_the_function_no_other_calls_is_the_entry_and_shown_holds_only_what_it_calls():
    f = rr.read_function("fn h(x: i64) -> i64 { x }\nfn spare(x: i64) -> i64 { x }\nfn f(n: i64) -> i64 { h(n) }\n", "f")
    assert f["shown"].startswith("fn f(") and "fn h(" in f["shown"] and "spare" not in f["shown"]
    assert rr.read_function("fn h(x: i64) -> i64 { x }\nfn f(n: i64) -> i64 { h(n) }\n")["fn"] == "f"


def test_main_and_test_functions_are_never_the_entry():
    source = GCD + "fn main() { println!(\"{}\", gcd(4, 6)); }\n#[cfg(test)]\nmod tests {\n    use super::*;\n    #[test]\n    fn small() { assert_eq!(gcd(4, 6), 2); }\n}\n"
    assert [f["name"] for f in rr.functions(source)] == ["gcd", "main"] and rr.read_function(source)["fn"] == "gcd"


def test_fn_inside_comments_strings_raw_strings_and_macros_is_not_a_function():
    source = ('// fn ghost(x: i64) -> i64 { x }\n/* fn ghost2() {} /* nested */ still a comment */\n'
              'const S: &str = "fn ghost3(x: i64) -> i64 { x }";\nconst R: &str = r#"fn ghost4() { " }"#;\n'
              'macro_rules! m { () => { fn ghost5(x: i64) -> i64 { x } } }\n'
              "fn real<'a>(c: &'a str) -> usize { let _q = '{'; let _b = b'}'; let _s = \"}\"; c.len() }\n")
    assert [f["name"] for f in rr.functions(source)] == ["real"]


def test_windows_line_endings_and_a_byte_order_mark_read_the_same():
    assert rr.read_function("﻿" + GCD.replace("\n", "\r\n"))["kinds"] == ["int", "int"]


def test_a_generic_function_is_posed_with_i64_and_says_so():
    f = rr.read_function("pub fn largest<T: Ord + Copy>(xs: &[T]) -> Option<T> { xs.iter().copied().max() }\n")
    assert f["kinds"] == ["list[int]"] and f["rust"]["generics"] == ["T"]
    assert f["rust"]["answer"] == {"k": "option", "of": {"k": "int", "name": "i64"}}
    assert f["rust"]["adapters"] == ["posed with `i64` for `T`"]


def test_a_result_is_posed_as_its_value_and_says_errors_are_not_covered():
    f = rr.read_function("pub fn half(n: i64) -> Result<i64, String> { if n % 2 == 0 { Ok(n / 2) } else { Err(\"odd\".into()) } }\n")
    assert f["rust"]["returns"]["k"] == "result" and f["rust"]["answer"] == {"k": "int", "name": "i64"}
    assert f["rust"]["adapters"] == ["inputs where it returns an error are not covered"]


@pytest.mark.parametrize("line, want", [
    ("assert_eq!(gcd(12, 18), 6);", "assert gcd(12, 18) == 6"),
    ("assert_eq!(6, gcd(12, 18));", "assert gcd(12, 18) == 6"),
    ('assert_eq!(gcd(12, 18), 6, "small case");', "assert gcd(12, 18) == 6"),
    ("assert_eq!(super::gcd(0x10, 1_000u64), 8);", "assert gcd(16, 1000) == 8"),
    ("assert_eq!(total(&[1, 2, 3], 4_usize), 10u64);", "assert total([1, 2, 3], 4) == 10"),
    ("assert_eq!(rev(vec![1, -2]), vec![-2, 1]);", "assert rev([1, -2]) == [-2, 1]"),
    ('assert_eq!(shout("ab"), "AB".to_string());', "assert shout('ab') == 'AB'"),
    ("assert_eq!(find(&[3, 4], 4), Some(1));", "assert find([3, 4], 4) == 1"),
    ("assert_eq!(find(&[3, 4], 9), None);", "assert find([3, 4], 9) == None"),
    ('assert_eq!(parse("7"), Ok(7));', "assert parse('7') == 7"),
    ("assert_eq!(pair(2), (2, true));", "assert pair(2) == (2, True)"),
    ("assert!(is_even(4));", "assert is_even(4) == True"),
    ("assert!(!is_even(3));", "assert is_even(3) == False")])
def test_a_direct_rust_assertion_becomes_the_gates_line(line, want):
    assert rr.as_assert(line, want.split()[1].split("(")[0]) == want


@pytest.mark.parametrize("line", [
    "assert_eq!(gcd(a, 18), 6);", "assert_eq!(gcd(12, 18), other(3));", 'assert_eq!(gcd(1, 2), Err("no"));',
    "assert_eq!(gcd(1.5, 2), 3);", "assert_eq!(v, vec![1, 2]);", "assert_ne!(gcd(1, 2), 3);", "let x = gcd(1, 2);",
    "assert_eq!(gcd('a', 2), 3);"])
def test_anything_else_is_passed_over(line):
    assert rr.as_assert(line, "gcd") is None


def test_the_files_own_direct_tests_are_the_examples():
    source = GCD + ("#[cfg(test)]\nmod tests {\n    use super::*;\n    #[test]\n    fn small() {\n        assert_eq!(gcd(12, 18), 6);\n"
                    "        let x = 5;\n        assert_eq!(gcd(x, 10), 5);\n        assert_eq!(gcd(7, 0), 7);\n        assert_eq!(gcd(12, 18), 6);\n    }\n"
                    "    #[test]\n    #[should_panic]\n    fn bad() { assert_eq!(gcd(1, 1), 99); }\n}\n")
    assert rr.file_examples(source, "gcd") == ["assert gcd(12, 18) == 6", "assert gcd(7, 0) == 7"]


def test_integers_of_the_function_come_first_and_a_bound_on_a_parameter_is_preferred():
    source = "const LIMIT: u32 = 77;\npub fn clamp(n: u32) -> u32 { if n > 1_000 { 1000 } else if n == 0x10 { 3u32 } else { n } }\n"
    values, preferred, reason = rr.integer_seeds(source, "clamp")
    assert list(values) == [1000, 16, 3, 77] and preferred == {0: {1000: None, 16: None}} and reason is None
    assert rr.integer_seeds(source, "absent")[2] == "the file has no free function `absent`"


def test_a_changed_argument_comes_back_as_the_answer_and_says_so():
    f = rr.read_function("pub fn bump(v: &mut Vec<i64>) { for x in v.iter_mut() { *x += 1; } }\n")
    assert f["rust"]["params"][0]["by"] == "mut" and f["kinds"] == ["list[int]"]
    assert f["rust"]["answer"] == {"k": "seq", "of": {"k": "int", "name": "i64"}}
    assert f["rust"]["adapters"] == ["the changed argument `v` is returned as the answer"]
    g = rr.read_function("pub fn pop_last(v: &mut Vec<i64>) -> Option<i64> { v.pop() }\n")
    assert g["rust"]["answer"]["k"] == "tuple" and g["rust"]["adapters"] == ["the answer is the returned value with the changed argument `v`"]


def test_the_characters_of_a_function_and_the_texts_of_its_file_are_read_for_trying():
    # characters: the function's own, the neighbours of a bound it compares by order, then the signs in its texts
    # and the file's other characters by turns; texts: the function's own, then the file's others, each once
    source = ('const SEP: &str = "; ";\n'
              "const MARK: char = '#';\n"
              "pub fn f<'a>(s: &'a str) -> String {\n"
              "    match s.chars().next() {\n"
              "        Some('+') | Some('\\n') | Some('\\'') => String::from(\"sign: %\"),\n"
              "        Some(c) if c == b'-' as char => String::new(),\n"
              "        Some(c) if c >= 'b' && c <= 'y' => String::from(\"letter\"),\n"
              "        _ => s.to_string(),\n"
              "    }\n"
              "}\n"
              "#[cfg(test)]\nmod tests {\n    use super::*;\n    #[test]\n    fn t() {\n"
              '        assert_eq!(f("a+b"), "a+b");\n'
              '        assert_eq!(f(r#"x"y"#), "x\\"y");\n'
              "    }\n}\n")
    characters, texts, reason = rr.text_seeds(source, "f")
    assert characters == ["+", "\n", "'", "-", "b", "y", "c", "a", "z", "x", ":", "#", " ", "%"]
    assert texts == ["sign: %", "letter", "; ", "a+b", 'x"y']
    assert reason is None
    assert rr.text_seeds(source, "absent") == ([], [], "the file has no free function `absent`")


def test_the_ends_of_a_range_of_characters_bring_their_neighbours():
    source = "pub fn f(s: &str) -> bool { s.chars().all(|c| matches!(c, '0'..='8')) }\n"
    assert rr.text_seeds(source, "f")[0] == ["0", "8", "1", "/", "9", "7"]


def test_the_signs_of_a_long_message_crowd_out_neither_the_neighbours_of_a_bound_nor_the_files_characters():
    source = ("const STOPS: [char; 2] = ['.', '!'];\n"
              "pub fn f(s: &str) -> Result<String, String> {\n"
              "    if !s.chars().all(|c| ('a'..='z').contains(&c) || STOPS.contains(&c)) {\n"
              "        return Err(format!(\"bad text {s:?}: expected [a-z], got ({}) at #{} <{}>\", 1, 2, 3));\n"
              "    }\n"
              "    Ok(s.to_string())\n"
              "}\n")
    characters = rr.text_seeds(source, "f")[0]
    assert characters[:6] == ["a", "z", "b", "`", "{", "y"] and len(characters) == rr.CHARACTERS
    assert characters[6:10] == [" ", ".", "!", ":"]           # a sign, then a character of the file, by turns


def test_the_characters_and_texts_read_for_trying_are_bounded():
    marks = ", ".join(f"'{chr(0x4e00 + i)}'" for i in range(40))
    cases = " ".join(f'f("case {i}");' for i in range(60))
    source = (f"pub fn f(s: &str) -> usize {{\n    let _marks = [{marks}];\n    let _bytes = b\"bytes\";\n"
              f"    let _long = \"{'x' * 65}\";\n    let _empty = \"\";\n    s.len()\n}}\n"
              f"#[test]\nfn t() {{ {cases} }}\n")
    characters, texts, _ = rr.text_seeds(source, "f")
    assert characters == [chr(0x4e00 + i) for i in range(rr.CHARACTERS)] and rr.CHARACTERS == 16
    # a byte string, a text over 64 characters and the empty text are not tried; 48 of the 60 others are
    assert texts == [f"case {i}" for i in range(rr.TEXTS)] and (rr.TEXTS, rr.TEXT_LENGTH) == (48, 64)
