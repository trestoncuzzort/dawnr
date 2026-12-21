"""t/test_lift_rust_lifter.py: a reading taken on through Dafny to a t program (lift_rust.lift).

    python3 -m pytest t/test_lift_rust_lifter.py

Every test gives `lift` a tree recorded in t/rust_syntax_cases/, so no grammar helper and no Rust compiler is needed.
The tests that run Dafny are skipped where it is not installed. The values of the table were worked out from the Rust,
by hand: t/test_lift_check_rust.py and t/lift_rust_census.py put a lifted program beside the compiled function."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_wf
import interp
import lift_ast
import lift_rust
import lifter
import rust_syntax as rs
import surface
import to_python
from verifiers import dafny

needs_dafny = pytest.mark.skipif(not dafny.DAFNY, reason="Dafny is not installed here")


def lifted(case: str, fn: str, folder) -> dict:
    return lift_rust.lift("", fn, folder, tree=rs.recorded(case))


def run(task: dict, args: tuple):
    """What the program gives for these arguments, in the order of its parameters."""
    got, outside = to_python._interp_result(task, {p["name"]: a for p, a in zip(task["params"], args, strict=True)})
    assert outside is None
    return got


@needs_dafny
def test_a_read_function_becomes_a_well_formed_task(tmp_path):
    r = lifted("basics", "count_up", tmp_path)
    assert (r["fn"], r["outcome"], r["stage"], r["reason"], r["detail"], r["refusals"]) == (
        "count_up", "lifted", None, None, None, [])
    assert check_wf.check_wf(r["task"]) == [] and run(r["task"], (5,)) == 10
    reading = lift_rust.read(rs.recorded("basics"), "count_up")
    assert (r["dafny"], r["params"], r["returns"]) == (reading.dafny, reading.params, reading.returns)
    assert r["dafny"] == (tmp_path / "count_up.dfy").read_text(encoding="utf-8")
    assert r["rewrites"][:len(reading.rewrites)] == reading.rewrites and len(set(r["rewrites"])) == len(r["rewrites"])


VALUES = [
    ("basics", "add", (2, -5), -3),
    ("basics", "early", (7, 3), 4), ("basics", "early", (3, 7), 4),
    ("basics", "for_range", (5,), 10), ("basics", "for_range", (0,), 0),
    ("basics", "for_inclusive", (4,), 10), ("basics", "for_inclusive", (0,), 0),
    ("basics", "push_and_set", (3, 9), (9, 5, 3)),
    ("basics", "tail_if", (2, 5), 2), ("basics", "tail_if", (5, 2), 2),
    ("basics", "pair", (1, 2), interp.Pair(2, 1)),
    ("basics", "slices", ((1, 2, 3, 4), 1, 3), (2, 3, 4)),
    ("basics", "mut_param", (2, 3), 5),
    ("basics", "shadowed_loop_variable", (4,), 106),
    # Rust rounds toward zero: -7 / 3 is -2 and -7 % 3 is -1
    ("division", "signed_by_literal", (-7,), -3), ("division", "signed_by_literal", (7,), 3),
    # the Euclidean pair: the remainder is never negative, so -7 is -3 * 3 + 2 and -2 * -4 + 1
    ("division", "euclid", (-7, 3), -1), ("division", "euclid", (-7, -4), 3),
    ("casts", "index_cast", ((10, 20, 30), 1), 20),
]


@needs_dafny
def test_the_program_gives_what_the_rust_gives(tmp_path):
    tasks = {}
    for case, fn, args, want in VALUES:
        if (case, fn) not in tasks:
            r = lifted(case, fn, tmp_path / case)
            assert r["outcome"] == "lifted", (case, fn, r["reason"], r["detail"])
            tasks[case, fn] = r["task"]
        assert run(tasks[case, fn], args) == want, (case, fn, args)


@needs_dafny
def test_a_loop_dafny_finds_no_measure_for_is_the_lifters_refusal(tmp_path):
    r = lifted("basics", "flag_loop", tmp_path)
    assert (r["outcome"], r["stage"], r["reason"], r["task"]) == ("refused", "lifter", "uninferable-decreases", None)
    assert r["refusals"] == [] and r["dafny"] and "while" in r["detail"]


def with_text(monkeypatch, text: str) -> None:
    """`lift` with a reader that gave this Dafny text for `f`."""
    monkeypatch.setattr(lift_rust, "read", lambda tree, fn: lift_rust.Reading(fn, text, None))


@needs_dafny
def test_a_text_dafny_does_not_type_is_a_refusal_and_no_crash(tmp_path, monkeypatch):
    with_text(monkeypatch, "method f(a: int) returns (result: int)\n  ensures true\n{\n  result := !a;\n}\n")
    r = lift_rust.lift("", "f", tmp_path, tree={})
    assert (r["outcome"], r["stage"], r["reason"], r["task"]) == ("refused", "lifter", "resolve-failure", None)
    assert r["detail"]


@needs_dafny
def test_an_old_result_in_the_folder_is_not_used_again(tmp_path):
    first = lifted("basics", "add", tmp_path)
    (tmp_path / "add.add.json").write_text("{}", encoding="utf-8")
    assert lifted("basics", "add", tmp_path)["task"] == first["task"] != {}


# ------------------------------------------------------------------------------------------------ without Dafny --

def no_lifter(monkeypatch) -> None:
    monkeypatch.setattr(lifter, "lift_file", lambda *a, **k: pytest.fail("the lifter was called"))


def test_a_refused_reading_never_reaches_the_lifter(tmp_path, monkeypatch):
    no_lifter(monkeypatch)
    monkeypatch.setattr(dafny, "DAFNY", "")                     # the reader's own reason comes first
    r = lifted("refusals", "several", tmp_path)
    reading = lift_rust.read(rs.recorded("refusals"), "several")
    assert (r["outcome"], r["stage"], r["task"], r["dafny"]) == ("refused", "reader", None, None)
    assert (r["reason"], r["detail"]) == reading.refusal
    assert r["refusals"] == [list(pair) for pair in reading.refusals] and len(r["refusals"]) > 1
    assert list(tmp_path.iterdir()) == []


def test_a_file_that_is_not_rust_is_refused_at_the_syntax(tmp_path, monkeypatch):
    no_lifter(monkeypatch)

    def stop(source):
        raise rs.NotParsed("expected an item")
    monkeypatch.setattr(rs, "parse", stop)
    r = lift_rust.lift("fn broken( {", "broken", tmp_path)
    assert (r["outcome"], r["stage"], r["reason"]) == ("refused", "syntax", "not-parsed")
    assert "expected an item" in r["detail"]


def test_without_dafny_it_says_so(tmp_path, monkeypatch):
    no_lifter(monkeypatch)
    monkeypatch.setattr(dafny, "DAFNY", "")
    r = lifted("basics", "add", tmp_path)
    assert (r["outcome"], r["stage"], r["reason"], r["task"]) == ("refused", "lifter", "no-dafny", None)
    assert "dafny" in r["detail"].lower() and r["refusals"] == [] and r["dafny"]


ADD = {"name": "add"}


def outcome(*methods, **kw) -> "lifter.FileOutcome":
    return lifter.FileOutcome(source_path=Path("f.dfy"), methods=list(methods), **kw)


def refusal(reason: str) -> "lift_ast.Refusal":
    return lift_ast.Refusal(reason=reason, token="what", line=7, stage="classify")


@pytest.mark.parametrize("given,reason", [
    (outcome(resolve_refusal=refusal("resolve-failure")), "resolve-failure"),
    (outcome(parse_refusal=refusal("parse-failure")), "parse-failure"),
    (outcome(lifter.MethodOutcome("add", refusal=refusal("array"))), "array"),
], ids=["resolve", "parse", "method"])
def test_each_refusal_of_the_lifter_keeps_its_own_reason(tmp_path, monkeypatch, given, reason):
    monkeypatch.setattr(dafny, "DAFNY", "/somewhere/dafny")
    monkeypatch.setattr(lifter, "lift_file", lambda *a, **k: given)
    r = lifted("basics", "add", tmp_path)
    assert (r["outcome"], r["stage"], r["reason"], r["refusals"]) == ("refused", "lifter", reason, [])
    assert "what" in r["detail"] and "7" in r["detail"]


def test_a_program_that_is_not_well_formed_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(dafny, "DAFNY", "/somewhere/dafny")
    monkeypatch.setattr(lifter, "lift_file", lambda *a, **k: outcome(lifter.MethodOutcome("add", task=dict(ADD))))
    monkeypatch.setattr(check_wf, "check_wf", lambda task: ["a name that is not in scope"])
    r = lifted("basics", "add", tmp_path)
    assert (r["outcome"], r["stage"], r["reason"], r["task"]) == ("refused", "lifter", "check-wf-failed", None)
    assert "a name that is not in scope" in r["detail"]


@pytest.mark.parametrize("methods", [(), (lifter.MethodOutcome("add", task=ADD), lifter.MethodOutcome("b", task=ADD))],
                         ids=["none", "two"])
def test_a_reading_is_one_method_and_anything_else_is_a_fault(tmp_path, monkeypatch, methods):
    monkeypatch.setattr(dafny, "DAFNY", "/somewhere/dafny")
    monkeypatch.setattr(lifter, "lift_file", lambda *a, **k: outcome(*methods))
    r = lifted("basics", "add", tmp_path)
    assert (r["outcome"], r["stage"], r["reason"], r["task"]) == ("refused", "lifter", "error", None)


# ---------------------------------------------------------------------------------------------- the command line --

@pytest.fixture
def rust_file(tmp_path, monkeypatch):
    """A Rust file whose tree is the recorded one of `basics`."""
    monkeypatch.setattr(rs, "parse", lambda source: rs.recorded("basics"))
    path = tmp_path / "basics.rs"
    path.write_text("", encoding="utf-8")
    return str(path)


def test_the_command_prints_the_dafny_text_or_the_refusals(rust_file, capsys):
    assert lift_rust.main([rust_file, "--fn", "add"]) == 0
    assert capsys.readouterr().out == lift_rust.read(rs.recorded("basics"), "add").dafny
    assert lift_rust.main([rust_file, "--fn", "nowhere"]) == 1
    assert "refused: no-function" in capsys.readouterr().err


@needs_dafny
def test_the_command_with_out_prints_the_t_program(rust_file, tmp_path, capsys):
    assert lift_rust.main([rust_file, "--fn", "count_up", "--out", str(tmp_path / "out")]) == 0
    task = surface.parse(capsys.readouterr().out)
    assert run(task, (5,)) == 10 and (tmp_path / "out" / "count_up.dfy").exists()
    assert lift_rust.main([rust_file, "--fn", "flag_loop", "--out", str(tmp_path / "out")]) == 1
    assert "refused: uninferable-decreases" in capsys.readouterr().err


def test_the_command_with_out_and_no_dafny_is_not_a_refusal_of_the_function(rust_file, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(dafny, "DAFNY", "")
    assert lift_rust.main([rust_file, "--fn", "add", "--out", str(tmp_path / "out")]) == 2
    assert "dafny" in capsys.readouterr().err.lower()
