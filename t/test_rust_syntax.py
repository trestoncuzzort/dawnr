"""t/test_rust_syntax.py: the grammar helper for plain Rust (t/rust_syntax.py and the small program in
t/rust_syntax_helper/).

    python3 -m pytest t/test_rust_syntax.py

The trees recorded in t/rust_syntax_cases/ are read on any machine. The tests that run the helper itself are skipped
where it is not built (`python3 t/rust_syntax.py --build` needs cargo)."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import rust_syntax as rs

needs_helper = pytest.mark.skipif(not rs.available(), reason="the grammar helper is not built here")


def stmts(case: str, fn: str) -> list:
    return rs.function(rs.recorded(case), fn)["stmts"]


def init(stmt: dict) -> dict:
    """The initialiser of a `let` statement."""
    return stmt["let"]["init"]["expr"]


def test_every_case_has_its_recorded_tree():
    names = sorted(p.stem for p in rs.CASES.glob("*.rs"))
    assert names, "no case file"
    for name in names:
        assert rs.recorded(name)["format"] == rs.FORMAT, name


def test_a_listed_macro_is_a_call_with_its_arguments():
    body = stmts("macros", "build")
    name, args = rs.opened(body[0]["expr"][0])                   # assert!(n < 1000, "too long: {}", n);
    assert (name, len(args)) == ("assert", 3)
    assert args[0]["binary"]["op"] == "<"
    name, args = rs.opened(init(body[1]))                        # let mut v = vec![x; n];
    assert name == "vec_repeat"
    assert [a["path"]["segments"][0]["ident"] for a in args] == ["x", "n"]
    name, args = rs.opened(init(body[2]))                        # let w = vec![1, 2, 3];
    assert (name, [a["lit"]["int"] for a in args]) == ("vec_list", ["1", "2", "3"])
    assert rs.opened(init(body[3])) == ("vec_list", [])          # let e: Vec<i32> = vec![];
    then = body[5]["expr"][0]["if"]["then_branch"]               # if v.is_empty() { panic!("empty"); }
    name, args = rs.opened(then[0]["expr"][0])
    assert (name, len(args)) == ("panic", 1)
    name, args = rs.opened(init(body[7]))                        # let grid = vec![vec![0; n]; 2];
    assert name == "vec_repeat" and rs.opened(args[0])[0] == "vec_repeat"


def test_a_macro_as_the_last_expression_is_opened_too():
    (tail,) = stmts("macros", "tail")
    expr, semicolon = tail["expr"]
    assert semicolon is False
    assert rs.opened(expr)[0] == "vec_list"


def test_any_other_macro_stays_a_macro():
    body = stmts("macros", "build")
    assert body[6]["macro"]["path"]["segments"][0]["ident"] == "println"     # println!("{}", v.len());
    others = stmts("macros", "others")
    assert init(others[0])["macro"]["path"]["segments"][0]["ident"] == "matches"
    assert init(others[1])["macro"]["path"]["segments"][0]["ident"] == "format"
    two_part = others[2]["expr"][0]["index"]["expr"]["macro"]["path"]["segments"]      # std::vec![1][0]
    assert [s["ident"] for s in two_part] == ["std", "vec"]
    assert rs.opened(init(others[0])) is None


def test_a_negative_number_is_a_minus_and_a_number_wherever_it_stands():
    minus = lambda kind, text: {"unary": {"op": "-", "expr": {"lit": {kind: text}}}}       # noqa: E731
    (tail,) = stmts("negative", "sign")
    pats = [arm["pat"] for arm in tail["expr"][0]["match"]["arms"]]
    assert rs.negative(pats[0]) == {"int": "1"}                                             # -1 =>
    assert (pats[1]["range"]["start"], pats[1]["range"]["end"]) == (minus("int", "9"), minus("int", "2"))
    assert pats[2] == {"lit": {"int": "5"}} and [rs.negative(p) for p in pats[1:]] == [None] * 3
    (tail,) = stmts("negative", "below")
    assert rs.negative(tail["expr"][0]["match"]["arms"][0]["pat"]) == {"float": "1.5"}      # -1.5 =>
    (tail,) = stmts("negative", "shifted")                                                  # Shift::<-1>
    last = tail["expr"][0]["path"]["segments"][-1]
    assert last["arguments"]["angle_bracketed"]["args"] == [{"const": minus("int", "1")}]
    (tail,) = stmts("negative", "negated")                                                  # -1 - x, as it always was
    assert tail["expr"][0]["binary"]["left"] == minus("int", "1")


def test_the_functions_come_with_their_lines():
    tree = rs.recorded("macros")
    text = (rs.CASES / "macros.rs").read_text(encoding="utf-8").splitlines()
    assert [f["fn"] for f in tree["functions"]] == ["build", "tail", "others"]
    for f in tree["functions"]:
        assert f"fn {f['fn']}(" in text[f["line"] - 1]


def test_function_finds_one_and_refuses_none_or_two():
    tree = rs.recorded("macros")
    assert rs.function(tree, "tail")["ident"] == "tail"
    with pytest.raises(KeyError):
        rs.function(tree, "absent")
    twice = {"file": {"items": [{"fn": {"ident": "f"}}, {"struct": {"ident": "f"}}, {"fn": {"ident": "f"}}]}}
    with pytest.raises(ValueError):
        rs.function(twice, "f")


def test_without_a_helper_parse_says_how_to_build_it(monkeypatch):
    monkeypatch.setattr(rs, "helper", lambda: None)
    assert not rs.available()
    with pytest.raises(rs.Unavailable) as said:
        rs.parse("fn f() {}")
    assert "cargo build --release --locked" in str(said.value)
    assert "cargo build --release --locked" in rs.why_unavailable()


def test_a_file_over_the_size_limit_is_refused_before_the_helper_runs(monkeypatch):
    monkeypatch.setattr(rs, "helper", lambda: pytest.fail("the helper was looked for"))
    with pytest.raises(rs.NotParsed) as said:
        rs.parse("// " + "x" * rs.MAX_BYTES)
    assert "larger" in str(said.value)


@needs_helper
def test_the_recorded_trees_are_what_the_helper_prints():
    for path in sorted(rs.CASES.glob("*.rs")):
        assert rs.parse(path.read_text(encoding="utf-8")) == rs.recorded(path.stem), path.name


@needs_helper
def test_a_file_that_does_not_parse_is_refused_with_its_line():
    with pytest.raises(rs.NotParsed) as said:
        rs.parse("fn ok() {}\nfn f( {\n")
    assert said.value.line == 2


@needs_helper
def test_the_reserved_name_is_refused():
    with pytest.raises(rs.NotParsed) as said:
        rs.parse("fn f() { let __dawnr_macro = 1; }")
    assert rs.MARK in str(said.value)


@needs_helper
def test_deep_nesting_ends_in_a_refusal_not_a_crash():
    deep = "fn f() -> i32 { " + "(" * 20000 + "1" + ")" * 20000 + " }"
    try:
        tree = rs.parse(deep)
    except rs.NotParsed:
        return
    assert tree["format"] == rs.FORMAT          # a helper with room for it may read it; it must not die another way


@needs_helper
def test_the_helper_writes_one_line_of_json(tmp_path):
    import subprocess
    done = subprocess.run([str(rs.helper())], input=b"fn f(a: u8) -> u8 { a }\n", capture_output=True, timeout=20)
    assert done.returncode == 0 and done.stderr == b""
    assert done.stdout.count(b"\n") == 1 and json.loads(done.stdout)["functions"] == [{"fn": "f", "line": 1}]
