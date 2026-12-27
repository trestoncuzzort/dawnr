"""t/verify_rs_recompare.py holds the twins a kept run showed against their Rust functions again, by the comparison
as it stands now, with no model and no prover. The tests that compile Rust are skipped where no sandbox for Rust
runs."""
import hashlib
import json
import re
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
HELD_AGAIN = KEPT / "verify-rs-recompare-2026-12-14"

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


def kept_row(name, then, now):
    """A row as --json writes one."""
    return {"run": "verify-rs-run-x", "name": name, "file": "f.rs", "fn": name.split("__")[1], "then": then, "now": now}


def test_a_kept_output_is_read_back_as_it_was_printed_and_summed_by_kind(tmp_path, capsys):
    text = {"text inputs": {"characters": 1, "texts": 2, "attempted": 5, "already drawn": 1, "added": 4,
                            "skipped inputs": {}}}
    rows = [kept_row("a.rs__more", {"inputs": 54, "set aside": 0},
                     {"agrees": True, "inputs": 64, "set aside": 0, "seeding": {"added": 3, **text}}),
            kept_row("a.rs__no_more", {"inputs": 54, "set aside": 0},
                     {"agrees": True, "inputs": 54, "set aside": 0, "seeding": text}),
            kept_row("a.rs__wrong", {"inputs": 11, "set aside": 221},
                     {"agrees": False, "inputs": 34, "set aside": 240, "first": "assert wrong(*['x+y']) == 'x+y'",
                      "why": "it does not answer as your function does", "seeding": text}),
            kept_row("b.rs__same", {"inputs": 43, "set aside": 7},
                     {"agrees": True, "inputs": 43, "set aside": 7, "seeding": {"added": 3}}),
            kept_row("b.rs__moved", {"inputs": 43, "set aside": 7},
                     {"agrees": True, "inputs": 43, "set aside": 8, "seeding": {}}),
            kept_row("b.rs__undecided", {"inputs": 9, "set aside": 0},
                     {"agrees": False, "abstained": True, "why": "no verdict", "inputs": 3, "set aside": 0, "seeding": {}}),
            kept_row("b.rs__gone", {"inputs": 12, "set aside": 0}, {"error": "Refused: no function gone"})]
    kept = tmp_path / "kept.jsonl"
    kept.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    assert again.main(["--read", str(kept)]) == 2
    printed = capsys.readouterr().out.splitlines()
    assert printed[:7] == [again.said(row, row["now"]) for row in rows]
    assert printed[0] == ("verify-rs-run-x a.rs__more: agrees on 64 compared inputs (the record: 54), "
                          "0 set aside (the record: 0)")
    assert printed[7:] == [
        "Twins held again: 7. Agree: 4. Refused: 1. Abstained: 1. Not compared: 1.",
        "With text inputs: 3. Agree: 2, on more compared inputs than the record: 1. Refused: 1. Abstained: 0.",
        "Without: 4. Agree: 2, on the record's compared inputs and inputs set aside: 1. Refused: 0. Abstained: 1. "
        "Not compared: 1."]


def test_reading_takes_a_kept_output_and_nothing_else_and_a_run_needs_its_collection(tmp_path, capsys):
    kept = tmp_path / "kept.jsonl"
    kept.write_text("", encoding="utf-8")
    alone, needs = "--read takes a kept output and nothing else", "a run needs --src and at least one run folder"
    for argv, said in [(["--read", str(kept), "--src", str(tmp_path)], alone),
                       (["--read", str(kept), str(tmp_path)], alone),
                       (["--read", str(kept), "--json", str(tmp_path / "o.jsonl")], alone),
                       (["--read", str(kept), "--edition", "2018"], alone),
                       ([str(tmp_path)], needs), (["--src", str(tmp_path)], needs)]:
        with pytest.raises(SystemExit) as stop:
            again.main(argv)
        assert stop.value.code == 2 and said in capsys.readouterr().err, argv
    assert again.main(["--read", str(kept)]) == 0                  # nothing kept, nothing refused
    assert capsys.readouterr().out.splitlines()[0] == ("Twins held again: 0. Agree: 0. Refused: 0. Abstained: 0. "
                                                       "Not compared: 0.")


def test_a_run_compiles_in_the_edition_named_and_in_2021_when_none_is(tmp_path, monkeypatch, capsys):
    twin = {"run": "verify-rs-run-x", "name": "a.rs__f", "file": "a.rs", "fn": "f", "then": {"inputs": 1, "set aside": 0}}
    editions = []
    monkeypatch.setattr(again, "twins", lambda run: [twin])
    monkeypatch.setattr(again, "recompare", lambda twin, src, edition="2021": (
        editions.append(edition), {"agrees": True, "inputs": 1, "set aside": 0})[1])
    assert again.main(["--src", str(tmp_path), str(tmp_path)]) == 0
    assert again.main(["--src", str(tmp_path), str(tmp_path), "--edition", "2018"]) == 0
    assert editions == ["2021", "2018"]


def test_the_kept_output_of_the_twins_held_again_reads_back_as_the_run_printed_it(capsys):
    # release/evidence/verify-rs-recompare-2026-12-14: now.jsonl is what the registered command wrote and now.txt
    # what it printed; the two lines by kind were added to the script after that run
    assert again.main(["--read", str(HELD_AGAIN / "now.jsonl")]) == 1
    printed = capsys.readouterr().out.splitlines()
    assert printed[:35] == (HELD_AGAIN / "now.txt").read_text(encoding="utf-8").splitlines()
    assert printed[34] == "Twins held again: 34. Agree: 33. Refused: 1. Abstained: 0. Not compared: 0."
    assert printed[35:] == [
        "With text inputs: 7. Agree: 6, on more compared inputs than the record: 6. Refused: 1. Abstained: 0.",
        "Without: 27. Agree: 27, on the record's compared inputs and inputs set aside: 27. Refused: 0. Abstained: 0. "
        "Not compared: 0."]


def test_the_published_counts_of_the_twins_held_again():
    # the numbers of t/PREDICT-2026-12-14-rust-text-inputs.md, "Result", held to the kept rows; and the rows held to
    # the kept runs: they are the 34 shown twins, in order, each beside the counts of its record
    rows = [json.loads(line) for line in (HELD_AGAIN / "now.jsonl").read_text(encoding="utf-8").splitlines()]
    twins = [twin for run in sorted(KEPT.glob("verify-rs-run-*")) for twin in again.twins(run)]
    assert [(row["run"], row["name"], row["then"]) for row in rows] == [(t["run"], t["name"], t["then"]) for t in twins]
    (wrong,) = [row for row in rows if not row["now"].get("agrees")]
    assert (wrong["run"], wrong["fn"]) == ("verify-rs-run-2026-12-14-qwen4-ask-again", "infix_to_postfix")
    assert wrong["now"]["first"] == "assert infix_to_postfix(*['x+y']) == 'x+y'" and not wrong["now"].get("abstained")
    assert (wrong["then"], wrong["now"]["inputs"], wrong["now"]["set aside"]) == ({"inputs": 11, "set aside": 221}, 34, 240)
    given = [row for row in rows if "text inputs" in row["now"]["seeding"]]
    assert [row["fn"] for row in given].count("reverse") == 3 and [row["fn"] for row in given].count("caesar") == 2
    # the function, then compared inputs on record and now, and inputs set aside now
    assert sorted({(row["fn"], row["then"]["inputs"], row["now"]["inputs"], row["now"]["set aside"]) for row in given}) == [
        ("caesar", 314, 375, 0), ("infix_to_postfix", 11, 34, 240), ("is_isomorphic", 206, 228, 0), ("reverse", 54, 64, 0)]
    # the function, then the characters and the texts read from its file, the text inputs tried and those added
    read = ("characters", "texts", "attempted", "added")
    assert sorted({(row["fn"], *(row["now"]["seeding"]["text inputs"][k] for k in read)) for row in given}) == [
        ("caesar", 3, 21, 69, 61), ("infix_to_postfix", 8, 25, 96, 96), ("is_isomorphic", 0, 11, 22, 22),
        ("reverse", 0, 11, 11, 10)]
    # of the 96 added for the refused twin, 23 more are answered alike and 19 more set aside: on 54 the two differ
    alike, aside = wrong["now"]["inputs"] - wrong["then"]["inputs"], wrong["now"]["set aside"] - wrong["then"]["set aside"]
    assert (alike, aside, 96 - alike - aside) == (23, 19, 54)
    rest = [row for row in rows if row not in given]
    assert len(rest) == 27 and all(row["now"]["agrees"] and row["now"]["inputs"] == row["then"]["inputs"]
                                   and row["now"]["set aside"] == row["then"]["set aside"] for row in rest)
    # for all 34 the report of the inputs built from integers is the one in the record
    for row in rows:
        record = json.loads((KEPT / row["run"] / "out" / f"{row['name']}.json").read_text(encoding="utf-8"))
        integers = {k: v for k, v in row["now"]["seeding"].items() if k != "text inputs"}
        assert integers == record["shown"]["seeding"], row["name"]


def as_git_holds(path):
    """The sha256 of a kept file, with the line ends git holds it with."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def test_the_kept_record_of_the_command_run_again_names_the_bytes_kept_beside_it(capsys):
    # release/evidence/verify-rs-recompare-2026-12-14/controls.txt: the registered command once more at four commits,
    # the registered run's and the one before the sandbox's change among them, each in a checkout of its own with no
    # file changed. state.txt: the two lines the wrapper of the registered run wrote around it
    record = (HELD_AGAIN / "controls.txt").read_text(encoding="utf-8")
    wrote, printed = as_git_holds(HELD_AGAIN / "now.jsonl"), as_git_holds(HELD_AGAIN / "now.txt")
    assert f"kept now.jsonl: sha256 {wrote}\n" in record and f"kept now.txt: sha256 {printed}\n" in record
    runs = re.findall(r"^commit ([0-9a-f]{40}), files changed in its checkout: (\d+); from \S+ to \S+; exit code (\d+); "
                      r"(\d+) bytes on standard error\n  wrote: sha256 ([0-9a-f]{64})\n  printed: sha256 ([0-9a-f]{64})$",
                      record, re.M)
    assert [commit[:8] for commit, *_ in runs] == ["48a059b5", "0d24773e", "c7d06f2f", "d94cfa27"]
    assert [tuple(rest) for _, *rest in runs] == [("0", "1", "0", wrote, printed)] * 4
    assert record.count("sha256 ") == 2 + 2 * len(runs)             # no run of the record is left out above
    assert re.search(r"^collection: commit 976f1cdc[0-9a-f]{32}; .*; files changed in it: 0$", record, re.M)
    # the exit code the registered run ended with is the one its kept rows give
    assert again.main(["--read", str(HELD_AGAIN / "now.jsonl")]) == 1
    assert (HELD_AGAIN / "state.txt").read_text(encoding="utf-8").splitlines()[-1].endswith(" exit code 1")
