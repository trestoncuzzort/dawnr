"""t/verify_rs_recompare.py holds the twins a kept run showed against their Rust functions again, by the comparison
as it stands now, with no model and no prover. The tests that compile Rust are skipped where no sandbox for Rust
runs."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import rust_sandbox                                             # noqa: E402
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


def test_a_function_that_cannot_be_read_now_is_said_and_counted(tmp_path, capsys):
    src = tmp_path / "src"
    src.mkdir()
    (src / "gone.rs").write_text("pub fn other(n: i64) -> i64 { n }\n", encoding="utf-8")
    run = run_folder(tmp_path / "verify-rs-run-x", {("gone.rs", "double"): (TWICE, ["assert double(3) == 6"], 12, 0)})
    assert again.main(["--src", str(src), str(run)]) == 2
    printed = capsys.readouterr().out.splitlines()
    assert printed[0].startswith("verify-rs-run-x gone.rs__double: NOT COMPARED: ")
    assert printed[-1] == "Twins held again: 1. Agree: 0. Refused: 0. Abstained: 0. Not compared: 1."
