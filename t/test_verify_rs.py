"""dawnr verify FILE.rs (t/verify_rs.py): a Rust function the person already has, given a proved t twin. The
function, compiled alone and run in the sandbox (t/rust_subject.py), decides what a specification and a body are
worth, as the oracle does in VERT (arXiv:2404.18852); the provers decide the rest. Where the Rust gives no answer (a
panic, an overflow, an error result, an argument its type cannot hold, the time limit) the input is set aside. The
tests that compile Rust are skipped where no sandbox for Rust runs."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import rust_read                                                # noqa: E402
import rust_sandbox                                             # noqa: E402
import rust_subject                                             # noqa: E402
import spec_check                                               # noqa: E402
import verify_probes                                            # noqa: E402
import verify_py                                                # noqa: E402
import verify_rs                                                # noqa: E402
import verify_rs_census                                         # noqa: E402

needs_rust = pytest.mark.skipif(not rust_sandbox.available(), reason="no sandbox for Rust here")

ALL = {k: "verified / refuted" for k in spec_check.KERNELS}


def t(ensures, body=""):                                        # as in t/test_verify_py.py
    return f"```t\nt 1\ntask double(n: int) returns (r: int)\n  ensures {ensures}\n{{\n{body}}}\n```"


BODY = t("r == 2 * n", "  r := 2 * n;\n")


def student(*replies):
    queue = list(replies)
    asked = []

    def decode(conversations, temperature, salt, first, max_new):
        asked.append(conversations[0])
        return [(queue.pop(0) if queue else "no answer", True, 0)]
    decode.asked = asked
    return decode


def prover(cells_for):
    return lambda tasks, jobs: {task["name"]: cells_for(task) for task in tasks}


DOUBLE = "/// Twice the number.\npub fn double(n: i64) -> i64 {\n    2 * n\n}\n"
ODD_ONE_OUT = t("r == 2 * n", "  if n == 7 {\n    r := 0;\n  } else {\n    r := 2 * n;\n  }\n")
COUNTS_CHARACTERS = "```t\nt 1\ntask size(s: seq) returns (r: int)\n  ensures r == len(s)\n{\n  r := len(s);\n}\n```"


@needs_rust
def test_a_proved_program_that_answers_as_the_rust_function_does_is_shown():
    f = rust_read.read_function(DOUBLE)
    with rust_subject.RustSubject(f) as subject:
        entry, drawn = verify_py.entry_for(f, [], subject=subject)
        assert drawn and entry["rec"]["test_list"][0] == "assert double(2) == 4" and entry["rec"]["text"] == "Twice the number."
        r = verify_py.verify(entry, f, student(BODY), whole=1, prover=prover(lambda task: ALL), subject=subject)
    assert r["route"] == "answers" and r["shown"]["proved by"] == 7 and r["shown"]["set aside"] == 0 and r["shown"]["same as yours on"] >= 10
    assert "Rust `double` matched it on" in verify_py.render(r, drawn).splitlines()[len(r["tests"]) + 2]


@needs_rust
def test_a_wrong_twin_is_refused_with_the_input_named():
    f = rust_read.read_function(DOUBLE)
    model = student(t("r == 2 * n"), ODD_ONE_OUT, BODY)
    with rust_subject.RustSubject(f) as subject:
        entry, _ = verify_py.entry_for(f, ["assert double(3) == 6", "assert double(0) == 0"], subject=subject)
        r = verify_py.by_specification(entry, f, model, specs=1, answers=2, prover=prover(lambda task: ALL), subject=subject)
    assert r["shown"] and any("it does not answer as your function does (`double(*[7]) == 0`" in x for x in r["refused"])
    # the model was shown the Rust function each time, in a rust fence
    assert len(model.asked) == 3 and all("```rust\npub fn double(n: i64) -> i64" in conversation[-1]["content"] for conversation in model.asked)


@needs_rust
def test_a_special_case_at_a_rare_number_in_the_rust_is_found_from_its_source():
    f = rust_read.read_function("pub fn double(n: i64) -> i64 { if n == 123456 { 7 } else { 2 * n } }\n")
    with rust_subject.RustSubject(f) as subject:
        entry, _ = verify_py.entry_for(f, ["assert double(3) == 6", "assert double(0) == 0"], subject=subject)
        r = verify_py.by_answers(entry, f, student(BODY), answers=1, prover=prover(lambda task: ALL), subject=subject)
    assert r["shown"] is None and any("123456" in x for x in r["refused"])


@needs_rust
def test_an_overflow_is_set_aside_and_never_compared_as_a_number():
    f = rust_read.read_function("/// Twice the number.\npub fn double(n: i8) -> i8 { 2 * n }\n")
    pack = verify_probes.pack
    with rust_subject.RustSubject(f) as subject:
        rows = [{"args": pack([100]), "answer": pack(200)}, {"args": pack([100]), "answer": pack(-56)},
                {"args": pack([1000]), "answer": pack(2000)}, {"args": pack([3]), "answer": pack(6)}]
        assert subject.run_rows(rows) == ["none", "none", "none", "pass"]


@needs_rust
def test_bytes_are_not_characters():
    f = rust_read.read_function("/// How long the text is.\npub fn size(s: &str) -> usize { s.len() }\n")
    with rust_subject.RustSubject(f) as subject:
        tests = verify_py.drawn_tests(f, subject=subject)
        assert tests[:3] == ["assert size('ab') == 2", "assert size('') == 0", "assert size('naïve') == 6"]
        entry, _ = verify_py.entry_for(f, tests, subject=subject)
        r = verify_py.by_answers(entry, f, student(COUNTS_CHARACTERS), answers=1, prover=prover(lambda task: ALL), subject=subject)
    assert r["shown"] is None and any("fails a test (`assert size('naïve') == 6`: it returns 5)" in x for x in r["refused"])


PLUSES_LAST = ("/// The letters and digits of an expression, with every plus sign moved behind them.\n"
               "pub fn pluses_last(s: &str) -> Result<String, String> {\n"
               "    let mut out = String::new();\n"
               "    let mut pluses = 0;\n"
               "    for c in s.chars() {\n"
               "        match c {\n"
               "            c if c.is_alphanumeric() => out.push(c),\n"
               "            '+' => pluses += 1,\n"
               "            _ => return Err(format!(\"unknown character {c}\")),\n"
               "        }\n"
               "    }\n"
               "    for _ in 0..pluses {\n"
               "        out.push('+');\n"
               "    }\n"
               "    Ok(out)\n"
               "}\n")
UNCHANGED = "```t\nt 1\ntask pluses_last(s: seq) returns (r: seq)\n  ensures r == s\n{\n  r := s;\n}\n```"


@needs_rust
def test_a_twin_that_returns_its_text_is_refused_on_a_character_the_function_names():
    # the wrong MATCH of the run of 2026-12-14, on a small function: the ordinary inputs are control characters, where
    # the function returns an error, so only the letters and digits of the examples were compared
    f = rust_read.read_function(PLUSES_LAST)
    with rust_subject.RustSubject(f) as subject:
        entry, _ = verify_py.entry_for(f, [], subject=subject)
        r = verify_py.by_answers(entry, f, student(UNCHANGED), answers=1, prover=prover(lambda task: ALL), subject=subject)
    assert r["shown"] is None
    assert any("it does not answer as your function does (`pluses_last(*['a+b']) == 'a+b'`" in x for x in r["refused"])


@needs_rust
def test_a_special_case_at_one_text_in_the_rust_is_found_from_its_source():
    f = rust_read.read_function('/// How long the text is.\n'
                                'pub fn size(s: &str) -> usize { if s == "quit now" { 0 } else { s.chars().count() } }\n')
    with rust_subject.RustSubject(f) as subject:
        entry, _ = verify_py.entry_for(f, [], subject=subject)
        r = verify_py.by_answers(entry, f, student(COUNTS_CHARACTERS), answers=1, prover=prover(lambda task: ALL), subject=subject)
    assert r["shown"] is None and any("(`size(*['quit now']) == 8`" in x for x in r["refused"])


@needs_rust
def test_a_text_that_only_the_tests_of_the_file_hold_is_tried_whole():
    # the assertion is not a direct one, so the text is no example; nothing in the function spells it
    f = rust_read.read_function("/// How long the text is.\n"
                                "pub fn size(s: &str) -> usize {\n"
                                "    if s.len() == 7 && s.starts_with(char::is_uppercase) { 0 } else { s.chars().count() }\n"
                                "}\n"
                                "#[cfg(test)]\nmod tests {\n    use super::*;\n    #[test]\n    fn a_title_of_seven_letters() {\n"
                                '        let title = "Abcdefg";\n        assert_eq!(size(title), 0);\n    }\n}\n')
    with rust_subject.RustSubject(f) as subject:
        entry, _ = verify_py.entry_for(f, [], subject=subject)
        assert not any("Abcdefg" in line for line in entry["rec"]["test_list"])
        r = verify_py.by_answers(entry, f, student(COUNTS_CHARACTERS), answers=1, prover=prover(lambda task: ALL), subject=subject)
    assert r["shown"] is None and any("(`size(*['Abcdefg']) == 7`" in x for x in r["refused"])


@needs_rust
def test_the_command_refuses_before_any_model_is_asked(tmp_path):
    path = tmp_path / "f.rs"
    path.write_text("use rand::Rng;\npub fn f(n: i64) -> i64 { n }\n")
    with pytest.raises(SystemExit, match="verify: the file does not compile alone"):
        verify_rs.main(["--student", "127.0.0.1:1", "--file", str(path)])
    path.write_text(DOUBLE)
    with pytest.raises(SystemExit, match="your function fails your own example"):
        verify_rs.main(["--student", "127.0.0.1:1", "--file", str(path), "--test", "assert_eq!(double(3), 7);"])


def test_a_function_that_is_not_read_is_refused_with_its_sentence_not_its_label(tmp_path):
    # the short label is the census's; the person is told the sentence, with the hint it carries
    path = tmp_path / "f.rs"
    for source in ("pub fn ratio(x: f64) -> f64 { x }\n", "pub fn a(n: i64) -> i64 { n }\npub fn b(n: i64) -> i64 { n }\n"):
        path.write_text(source, encoding="utf-8")
        with pytest.raises(rust_read.Refused) as refused:
            rust_read.read_function(source)
        with pytest.raises(SystemExit) as stop:
            verify_rs.main(["--student", "127.0.0.1:1", "--file", str(path)])
        assert str(refused.value) != refused.value.reason and str(stop.value) == f"verify: {refused.value}"
    assert "say which with --fn (a, b)" in str(stop.value)


def test_a_certificate_for_rust_is_refused_in_plain_words(tmp_path, capsys):
    assert verify_rs.main(["--student", "127.0.0.1:1", "--file", str(tmp_path / "f.rs"), "--certificate", str(tmp_path / "c.json")]) == 2
    assert "a certificate for a Rust file is not built yet; nothing was written" in capsys.readouterr().err


def test_a_rust_example_that_is_not_direct_is_refused_with_the_form_to_write():
    with pytest.raises(verify_py.Refused, match=r"write it as `assert double\(\.\.\.\) == \.\.\.`"):
        verify_rs.given(["assert_eq!(double(x), 6);"], "double")
    assert verify_rs.given(["assert_eq!(double(3), 6);", "assert double(0) == 0"], "double") == ["assert double(3) == 6", "assert double(0) == 0"]


def test_the_launcher_sends_a_rust_file_to_the_rust_command():
    text = (Path(__file__).resolve().parents[1] / "bin" / "dawnr").read_text(encoding="utf-8")
    assert "t/verify_rs.py" in text and "rust_sandbox_check" in text and text.count("FILE.py | FILE.rs") == 4


@needs_rust
def test_the_census_counts_each_function_once_under_posed_or_its_first_refusal(tmp_path):
    (tmp_path / "a.rs").write_text(DOUBLE + "pub fn ratio(x: f64) -> f64 { x }\n")
    (tmp_path / "b.rs").write_text("use rand::Rng;\npub fn f(n: i64) -> i64 { n }\n")
    (tmp_path / "c.rs").write_text("pub fn never(n: i64) -> i64 { panic!(\"{n}\") }\n")
    c = verify_rs_census.census(tmp_path, jobs=1, edition="2021")
    assert (c["files"], c["functions"], c["posed"]) == (3, 4, 1)
    assert c["refused"] == {"float": 1, "does not compile alone": 1, "answered fewer than two inputs": 1}


@needs_rust
def test_bytes_are_not_characters_when_the_examples_are_the_persons_own_too():
    # examples given with --test, or taken from the file's tests, are often plain ASCII: one more, on text that is
    # not, is taken from the function, so a twin that counts characters is refused for a function that counts bytes
    f = rust_read.read_function("/// How long the text is.\npub fn size(s: &str) -> usize { s.len() }\n")
    with rust_subject.RustSubject(f) as subject:
        entry, drawn = verify_py.entry_for(f, ["assert size('ab') == 2", "assert size('') == 0"], subject=subject)
        assert not drawn and entry["rec"]["test_list"][-1] == "assert size('naïve') == 6"
        r = verify_py.by_answers(entry, f, student(COUNTS_CHARACTERS), answers=1, prover=prover(lambda task: ALL), subject=subject)
    assert r["shown"] is None and any("assert size('naïve') == 6" in x for x in r["refused"])


@needs_rust
def test_text_inside_a_list_is_drawn_once_not_plain_ascii():
    f = rust_read.read_function("/// Bytes in all the words.\npub fn total(xs: &[String]) -> usize { xs.iter().map(|s| s.len()).sum() }\n")
    with rust_subject.RustSubject(f) as subject:
        tests = verify_py.drawn_tests(f, subject=subject)
    assert any("naïve" in line for line in tests)


@needs_rust
def test_the_command_says_when_it_added_an_example_on_text_that_is_not_plain_ascii(tmp_path, monkeypatch, capsys):
    path = tmp_path / "size.rs"
    path.write_text("/// How long the text is.\npub fn size(s: &str) -> usize { s.len() }\n", encoding="utf-8")
    monkeypatch.setattr(verify_rs.python_beside, "api_decode", lambda *a, **k: student())
    monkeypatch.setattr(verify_rs.verify_py, "verify", lambda entry, *a, **k: {
        "fn": "size", "tests": entry["rec"]["test_list"], "refused": [], "stages": [], "shown": None, "why": "nothing shown"})
    assert verify_rs.main(["--student", "127.0.0.1:1", "--file", str(path),
                           "--test", "assert_eq!(size(\"ab\"), 2);", "--test", "assert_eq!(size(\"\"), 0);"]) == 1
    out = capsys.readouterr().out
    assert "One more example was taken from your function, on text that is not plain ASCII:" in out
    assert "  assert size('naïve') == 6" in out


@needs_rust
def test_the_command_says_the_function_was_tested_as_a_debug_build(tmp_path, monkeypatch, capsys):
    # overflow checks and debug assertions are both on, so code under cfg(debug_assertions) is the code compared
    path = tmp_path / "double.rs"
    path.write_text(DOUBLE, encoding="utf-8")
    monkeypatch.setattr(verify_rs.python_beside, "api_decode", lambda *a, **k: student())
    monkeypatch.setattr(verify_rs.verify_py, "verify", lambda entry, *a, **k: {
        "fn": "double", "tests": entry["rec"]["test_list"], "refused": [], "stages": [], "shown": None, "why": "nothing shown"})
    verify_rs.main(["--student", "127.0.0.1:1", "--file", str(path), "--test", "assert_eq!(double(3), 6);",
                    "--test", "assert_eq!(double(0), 0);"])
    assert "Compiled alone with rustc 1.97.1 as a debug build: overflow checks and debug assertions on." in capsys.readouterr().out
