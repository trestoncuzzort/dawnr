"""t/verify_rs_recompare.py holds the twins a kept run showed against their Rust functions again, by the comparison
as it stands now, with no model and no prover. The tests that compile Rust are skipped where no sandbox for Rust
runs."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import rust_read                                                # noqa: E402
import rust_sandbox                                             # noqa: E402
import rust_subject                                             # noqa: E402
import spec_check                                               # noqa: E402
import verify_py                                                # noqa: E402
import verify_rs_recompare as again                             # noqa: E402

needs_rust = pytest.mark.skipif(not rust_sandbox.available(), reason="no sandbox for Rust here")
KEPT = Path(__file__).resolve().parents[1] / "release" / "evidence"

DOUBLE = "/// Twice the number.\npub fn double(n: i64) -> i64 {\n    2 * n\n}\n"
TWICE = "t 1\ntask double(n: int) returns (r: int)\n  ensures r == 2 * n\n{\n  r := 2 * n;\n}\n"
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
UNCHANGED = "t 1\ntask pluses_last(s: seq) returns (r: seq)\n  ensures r == s\n{\n  r := s;\n}\n"
SAME = "/// The text as it is.\npub fn same(s: &str) -> String {\n    s.to_string()\n}\n"
AS_IT_IS = "t 1\ntask same(s: seq) returns (r: seq)\n  ensures r == s\n{\n  r := s;\n}\n"
ALL = {k: "verified / refuted" for k in spec_check.KERNELS}


def student(reply):                                             # as in t/test_verify_rs.py
    return lambda conversations, temperature, salt, first, max_new: [(reply, True, 0)]


def run_folder(root, records):
    """A run folder as release/evidence keeps one: functions.txt and out/NAME.json. `records` maps (file, fn) to
    (program or None, examples, compared inputs, set aside)."""
    (root / "out").mkdir(parents=True)
    (root / "functions.txt").write_text("".join(f"{file} {fn}\n" for file, fn in records), encoding="utf-8")
    for (file, fn), (program, tests, inputs, aside) in records.items():
        shown = program and {"program": program, "same as yours on": inputs, "set aside": aside}
        record = {"fn": fn, "tests": tests, "shown": shown}
        (root / "out" / f"{file.replace('/', '_')}__{fn}.json").write_text(json.dumps(record), encoding="utf-8")
    return root


def test_the_twins_of_a_run_are_its_records_with_a_shown_program_in_the_order_asked(tmp_path):
    run = run_folder(tmp_path / "verify-rs-run-x", {("math/double.rs", "double"): (TWICE, ["assert double(3) == 6"], 12, 1),
                                                    ("math/half.rs", "half"): (None, ["assert half(4) == 2"], 0, 0)})
    assert again.twins(run) == [{"run": "verify-rs-run-x", "name": "math_double.rs__double", "file": "math/double.rs",
                                 "fn": "double", "program": TWICE, "tests": ["assert double(3) == 6"],
                                 "then": {"inputs": 12, "set aside": 1}}]


def test_the_kept_runs_hold_34_shown_twins_of_20_functions():
    kept = [again.twins(run) for run in sorted(KEPT.glob("verify-rs-run-*"))]
    assert [len(t) for t in kept] == [6, 14, 14]
    assert len({t["name"] for run in kept for t in run}) == 20


@needs_rust
def test_a_twin_that_is_not_its_function_is_refused_again_and_a_right_one_agrees(tmp_path, capsys):
    src = tmp_path / "src"
    (src / "math").mkdir(parents=True)
    (src / "math" / "double.rs").write_text(DOUBLE, encoding="utf-8")
    (src / "math" / "pluses.rs").write_text(PLUSES_LAST, encoding="utf-8")
    texts = ["ab", "", "na\u00efve", "a", "hello", "a1b2"]
    run = run_folder(tmp_path / "verify-rs-run-x", {
        ("math/double.rs", "double"): (TWICE, ["assert double(3) == 6", "assert double(0) == 0"], 12, 0),
        ("math/pluses.rs", "pluses_last"): (UNCHANGED, [f"assert pluses_last({t!r}) == {t!r}" for t in texts], 11, 98)})
    right, wrong = [again.recompare(twin, src) for twin in again.twins(run)]
    assert right["agrees"] and right["inputs"] >= 10 and "first" not in right
    assert not wrong["agrees"] and not wrong.get("abstained") and wrong["first"] == "assert pluses_last(*['a+b']) == 'a+b'"
    assert wrong["seeding"]["text inputs"]["characters"] == 4          # the plus sign, and the space and braces of its message
    out = tmp_path / "now.jsonl"
    assert again.main(["--src", str(src), str(run), "--json", str(out)]) == 1
    printed = capsys.readouterr().out.splitlines()
    assert printed[0].startswith("verify-rs-run-x math_double.rs__double: agrees on ")
    assert printed[1].startswith("verify-rs-run-x math_pluses.rs__pluses_last: REFUSED at `pluses_last(*['a+b']) == 'a+b'`")
    assert printed[-1] == "Twins held again: 2. Agree: 1. Refused: 1. Abstained: 0. Not compared: 0."
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert [row["name"] for row in rows] == ["math_double.rs__double", "math_pluses.rs__pluses_last"]
    assert rows[1]["then"] == {"inputs": 11, "set aside": 98} and rows[1]["now"]["agrees"] is False


@needs_rust
@pytest.mark.parametrize("file, fn, rust, program", [("math/double.rs", "double", DOUBLE, TWICE),
                                                     ("string/same.rs", "same", SAME, AS_IT_IS)],
                         ids=["numbers", "a text"])
def test_a_twin_is_held_again_on_the_inputs_of_the_run_that_showed_it(tmp_path, file, fn, rust, program):
    # what the third prediction of t/PREDICT-2026-12-14-rust-text-inputs.md rests on: a record made by the command's
    # own route, with its examples taken from the function and one more on text outside ASCII, is compared again on
    # the inputs it was compared on, no more and no fewer
    src = tmp_path / "src"
    (src / file).parent.mkdir(parents=True)
    (src / file).write_text(rust, encoding="utf-8")
    f = rust_read.read_function(rust, fn)
    with rust_subject.RustSubject(f) as subject:
        entry, drawn = verify_py.entry_for(f, [], subject=subject)
        r = verify_py.verify(entry, f, student(f"```t\n{program}```"), whole=1,
                             prover=lambda tasks, jobs: {task["name"]: ALL for task in tasks}, subject=subject)
    assert drawn and r["shown"]["program"] and r["shown"]["same as yours on"] >= 10
    run = tmp_path / "verify-rs-run-x"
    (run / "out").mkdir(parents=True)
    (run / "functions.txt").write_text(f"{file} {fn}\n", encoding="utf-8")
    (run / "out" / f"{file.replace('/', '_')}__{fn}.json").write_text(json.dumps(r, default=str), encoding="utf-8")
    (twin,) = again.twins(run)
    now = again.recompare(twin, src)
    assert now["agrees"] and twin["tests"] == r["tests"]
    assert (now["inputs"], now["set aside"]) == (r["shown"]["same as yours on"], r["shown"]["set aside"])


def test_a_function_that_cannot_be_read_now_is_said_and_counted(tmp_path, capsys):
    src = tmp_path / "src"
    src.mkdir()
    (src / "gone.rs").write_text("pub fn other(n: i64) -> i64 { n }\n", encoding="utf-8")
    run = run_folder(tmp_path / "verify-rs-run-x", {("gone.rs", "double"): (TWICE, ["assert double(3) == 6"], 12, 0)})
    assert again.main(["--src", str(src), str(run)]) == 2
    printed = capsys.readouterr().out.splitlines()
    assert printed[0].startswith("verify-rs-run-x gone.rs__double: NOT COMPARED: ")
    assert printed[-1] == "Twins held again: 1. Agree: 0. Refused: 0. Abstained: 0. Not compared: 1."
