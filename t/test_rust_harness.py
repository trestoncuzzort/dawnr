"""t/rust_harness.py: the Rust text compiled with a person's file, so that their function can be called one line of
JSON at a time and answer one line, as t/py_sandbox.py's Python session does. Each call runs under
std::panic::catch_unwind (doc.rust-lang.org/std/panic/fn.catch_unwind.html), and the person's file is kept whole as a
module of its own through the `path` attribute (doc.rust-lang.org/reference/items/modules.html). These tests read the
text only; t/test_rust_sandbox.py compiles and runs it."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import rust_harness as rh                                       # noqa: E402
import rust_read as rr                                          # noqa: E402


def test_the_caller_reads_owned_values_and_passes_them_as_the_signature_asks():
    g = rh.glue(rr.read_function("pub fn total(xs: &[i64], k: usize, name: &str) -> i64 { 0 }\n"))
    assert "let a0: ::std::vec::Vec<i64> =" in g and "let a1: usize =" in g and "let a2: ::std::string::String =" in g
    assert "total(&a0, a1, a2.as_str())" in g and "Reply::Unfit(1)" in g and "Reply::Unfit(3)" in g and "!" not in g.replace("!p.", "")


def test_a_generic_function_is_called_at_i64():
    assert "largest::<i64>(&a0)" in rh.glue(rr.read_function("pub fn largest<T: Ord + Copy>(xs: &[T]) -> Option<T> { None }\n"))


def test_a_changed_argument_is_passed_by_mut_reference_and_shown_after_the_call():
    g = rh.glue(rr.read_function("pub fn bump(v: &mut Vec<i64>) { v.push(0); }\n"))
    assert "let mut a0: ::std::vec::Vec<i64> =" in g and "bump(&mut a0);" in g and "show(&a0," in g
    g = rh.glue(rr.read_function("pub fn pop_last(v: &mut Vec<i64>) -> Option<i64> { v.pop() }\n"))
    # shown part by part: a returned value may still borrow the changed argument
    assert "let r = self::pop_last(&mut a0);" in g and "show(&r, &mut out);" in g and "show(&a0, &mut out);" in g


def test_the_function_is_called_by_its_path_so_no_local_name_hides_it():
    assert "self::p(a0)" in rh.glue(rr.read_function("pub fn p(n: i64) -> i64 { n }\n"))


def test_a_function_named_with_a_raw_identifier_is_called_by_one():
    assert "self::r#type(a0)" in rh.glue(rr.read_function("pub fn r#type(n: i64) -> i64 { n }\n"))


def test_a_static_reference_is_made_to_outlive_the_call():
    g = rh.glue(rr.read_function("pub fn f(s: &'static str, v: &'static [i64], t: &str) -> usize { s.len() }\n"))
    assert "f(::std::boxed::Box::leak(a0.into_boxed_str()), &*::std::boxed::Box::leak(::std::boxed::Box::new(a1)), a2.as_str())" in g


def test_a_path_from_the_crate_root_is_read_from_the_persons_file():
    source = ("use crate::inner::g;\nfn helper(n: i64) -> i64 { n } // crate::helper\nmod inner { pub(in crate::inner) fn h() {} pub(crate) fn g() { crate::mac!(); } }\n"
              "macro_rules! m { () => { $crate::helper(1) } }\npub fn f(n: i64) -> i64 { let _ = \"crate::x\"; crate::helper(n) }\n")
    text = rh.subject_rs(source, rr.read_function(source, "f"))
    root = "crate::__dawnr_subject::"
    assert text.startswith(source.replace("use crate::", "use " + root).replace("in crate::", "in " + root).replace("$crate::", "$" + root)
                           .replace("; crate::helper", "; " + root + "helper") + "\n")


def test_an_err_is_no_answer():
    g = rh.glue(rr.read_function("pub fn half(n: i64) -> Result<i64, String> { Ok(n) }\n"))
    assert '::std::result::Result::Err(_) => return crate::__dawnr_rt::Reply::NoAnswer("returned Err")' in g


def test_a_file_without_a_crate_path_is_kept_whole_as_a_module_of_its_own():
    source = "fn main() {}\npub fn f(n: i64) -> i64 { n }"
    assert rh.subject_rs(source, rr.read_function(source, "f")).startswith(source + "\n")
    assert '#[path = "subject.rs"]\nmod __dawnr_subject;' in rh.main_rs() and "fn main()" in rh.main_rs()


@pytest.mark.parametrize("types, args, line", [
    ("xs: &[i64], k: i64, s: &str", [[1, 2, 3], 4, "ab"], '[[1, 2, 3], 4, "ab"]'),
    ("xs: &[i64]", [(1, 2)], "[[1, 2]]"),
    ("p: (i64, i64), b: bool", [(1, 2), True], "[[1, 2], true]"),
    ("p: (i64, i64)", [[1, 2]], "[[1, 2]]"),
    ("n: i128", [10 ** 30], "[1000000000000000000000000000000]"),
    ("s: String", ["naïve"], '["na\\u00efve"]')])
def test_arguments_cross_as_one_line_of_json(types, args, line):
    assert rh.arguments(args, rr.read_function(f"fn f({types}) -> i64 {{ 0 }}\n")) == line


@pytest.mark.parametrize("types, args", [("xs: Vec<i64>", ["ab"]), ("n: i64", [True]), ("n: i64", [1.5]), ("b: bool", [1]),
                                         ("n: i64", [1, 2]), ("p: (i64, i64)", [[1, 2, 3]]), ("s: &str", [None]), ("s: &str", [7])])
def test_a_value_of_the_wrong_shape_does_not_cross(types, args):
    with pytest.raises(rh.Unfit):
        rh.arguments(args, rr.read_function(f"fn f({types}) -> i64 {{ 0 }}\n"))
