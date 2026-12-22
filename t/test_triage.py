"""Controls for triage: a finished scan goes through count, gate, rules and the taste check, and every row is kept with its reason."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import native_run
import native_scaffold as scaffold
import taste_check
import triage

CBMC = os.environ.get("CBMC", "")
real = pytest.mark.skipif(not CBMC, reason="set CBMC to run the scan and the gate with the real tool")
NATIVE_REASON = native_run.unavailable()
needs_gcc = pytest.mark.skipif(bool(NATIVE_REASON), reason=NATIVE_REASON or "native execution is ready")
pytestmark = needs_gcc  # a draft starts by preprocessing C, which runs as a confined native job

SOURCE = """int last(const unsigned char *buf, unsigned long n)
{
\treturn buf[n - 1];
}
int first(const unsigned char *buf, unsigned long n)
{
\treturn buf[0] + (int)n;
}
int third(const unsigned char *buf, unsigned long n)
{
\treturn buf[2] + (int)n;
}
"""
DATE = "2026-11-20"


def scan_row(function: str, candidate: bool = True, doubt=None, case: str | None = None) -> dict:
    return {"function": function, "case": case or f"/home/runner/work/x/out/scan-a/{function}", "verdict": "counterexample" if candidate else "complete",
            "reason": "a property failed", "failing": ["buf[n - 1] upper bound"] if candidate else [], "witness": {"buf": "00000000", "n": "0000000000000000"} if candidate else None,
            "witness_statuses": ["memory_error"] if candidate else [], "sample": {"status": "sanitizer_report"}, "guesses": [], "models": [], "candidate": candidate,
            "doubt": doubt, "project_assert": False, "sanitizer": "AddressSanitizer: heap-buffer-overflow", "single_elements": [], "stops": [], "unsized_strings": []}


def make_scan(folder: Path, rows: list[dict], source: str = "util.c", repository: str = "example/project", revision: str = "0123456789abcdef0123") -> Path:
    """A scan folder as the scan writes it, with a drafted case beside scan.json for every function a row names."""
    folder.mkdir(parents=True)
    unit = scaffold.analyse(SOURCE)
    for row in rows:
        result = scaffold.draft(unit, row["function"], folder / row["function"], source)
        assert "refused" not in result
    report = {"format": "dawnr-native-scan", "source": source, "repository": repository, "revision": revision, "functions": len(rows), "drafted": len(rows),
              "refused": [], "verdicts": {}, "candidates": [row for row in rows if row["candidate"]], "project_asserts": [], "rows": rows,
              "reminder": "a candidate is not a bug until someone has read it"}
    (folder / "scan.json").write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return folder


def project_with(tmp_path: Path, *names: str) -> Path:
    project = tmp_path / "project"
    for name in names or ("src/util.c",):
        (project / name).parent.mkdir(parents=True, exist_ok=True)
        (project / name).write_text(SOURCE, encoding="utf-8")
    return project


def counted(function: str, senders=(), deviant=()) -> dict:
    return {"function": function, "public": False, "static": False, "definition": "src/util.c:1",
            "parameters": {"buf": {"position": 0, "sites": [], "counts": {"constant": 2}, "belief": [{"op": "==", "value": 4, "parameter": "buf"}], "deviant": list(deviant),
                                   "senders": list(senders), "note": "all 2 call sites pass a value the belief covers"}},
            "limits": ["a call site that passes a variable is not followed"]}


def fake_counter(project, function, **options):
    return counted(function)


def gate_result(outcome: str, note: str = "a note", assumptions=()) -> dict:
    return {"outcome": outcome, "assumptions": list(assumptions), "case": "unused", "receipt": None, "vacuous_control": None, "sample": None, "note": note}


HELD = [{"line": "(n) == 4", "source": "src/util.c:30", "kind": "callers", "parameter": "n"}]


def gate_by(outcomes: dict):
    calls = []

    def fake_gate(case_dir, function, assumptions, out, **options):
        calls.append({"case_dir": Path(case_dir), "function": function, "assumptions": assumptions, "out": Path(out), "options": options})
        outcome = outcomes.get(function, "no_assumption")
        return gate_result(outcome, assumptions=HELD if outcome == "held_by_domain" else ())
    fake_gate.calls = calls
    return fake_gate


def model_saying(**answers):
    """A decode that answers every checklist item as given (default: a real sender, a wrong result, nothing else), and counts its calls."""
    base = {"C1": "person", "C2": "yes", "C3": "yes", "C4": "no", "C5": "no", "C6": "no", "reason": "a person sends it"}
    base.update(answers)
    calls = []

    def decode(batch, temperature, seed, stop, max_new):
        calls.append(batch)
        return [[json.dumps(base)] for _ in batch]
    decode.calls = calls
    return decode


def person_sends(*functions):
    """A counter that reports a person sending the input of each function named (of every function when none is named)."""
    senders = [{"entry": "last", "input": "buf", "sender": "person", "trusted": False, "source": "https://example.org/a"}]

    def counter(project, function, **options):
        return counted(function, senders=senders if not functions or function in functions else ())
    return counter


def run(tmp_path, scan, project=None, **overrides):
    options = dict(includes=[], defines=[], domain_path=None, use_model=False, student=None, corpus=None, record=tmp_path / "record.jsonl",
                   out=tmp_path / "work", date=DATE, counter=fake_counter, gater=gate_by({}))
    options.update(overrides)
    return triage.triage(scan, project or project_with(tmp_path), **options)


# load_scan, case_dir, find_source

def test_one_folder_with_scan_json_loads_as_one_scan(tmp_path):
    folder = make_scan(tmp_path / "scan-a", [scan_row("last")])
    found = triage.load_scan(folder)
    assert [path for path, _ in found] == [folder] and found[0][1]["format"] == "dawnr-native-scan"


def test_a_parent_of_scan_folders_loads_each_in_name_order_and_ignores_other_entries(tmp_path):
    parent = tmp_path / "out"
    make_scan(parent / "scan-b", [scan_row("first")])
    make_scan(parent / "scan-a", [scan_row("last")])
    (parent / "scan-a.txt").write_text("log")
    (parent / "log.txt").write_text("log")
    assert [path.name for path, _ in triage.load_scan(parent)] == ["scan-a", "scan-b"]


def test_a_folder_with_no_scan_is_refused(tmp_path):
    (tmp_path / "empty").mkdir()
    with pytest.raises(FileNotFoundError):
        triage.load_scan(tmp_path / "empty")


def test_a_scan_that_is_not_a_scan_is_refused(tmp_path):
    (tmp_path / "scan.json").write_text('{"format": "something-else"}', encoding="utf-8")
    with pytest.raises(ValueError):
        triage.load_scan(tmp_path)


def test_a_case_written_on_a_runner_is_found_beside_the_scan_by_function_name(tmp_path):
    folder = make_scan(tmp_path / "scan-a", [scan_row("last")])
    assert triage.case_dir(folder, scan_row("last")) == folder / "last"
    gater = gate_by({})
    run(tmp_path, folder, gater=gater)
    assert [call["case_dir"] for call in gater.calls] == [folder / "last"]


def test_a_function_name_cannot_walk_out_of_the_scan_folder(tmp_path):
    with pytest.raises(ValueError):
        triage.case_dir(tmp_path, {"function": "../elsewhere", "case": "x"})


def test_a_source_found_once_under_the_project_is_that_file(tmp_path):
    project = project_with(tmp_path, "src/util.c", "src/other.c")
    assert triage.find_source(project, "util.c", None) == project / "src" / "util.c"


def test_two_files_with_the_name_are_refused_naming_both_and_source_picks_one(tmp_path):
    project = project_with(tmp_path, "a/util.c", "b/util.c")
    with pytest.raises(ValueError) as error:
        triage.find_source(project, "util.c", None)
    assert "a/util.c" in str(error.value).replace("\\", "/") and "b/util.c" in str(error.value).replace("\\", "/")
    assert triage.find_source(project, "util.c", project / "b" / "util.c") == project / "b" / "util.c"
    assert triage.find_source(project, "util.c", Path("a/util.c")) == project / "a" / "util.c"


def test_a_source_that_is_not_there_is_refused(tmp_path):
    project = project_with(tmp_path)
    with pytest.raises(FileNotFoundError):
        triage.find_source(project, "missing.c", None)
    with pytest.raises(FileNotFoundError):
        triage.find_source(project, "util.c", project / "nope.c")


def test_a_git_folder_is_not_searched(tmp_path):
    project = project_with(tmp_path, "src/util.c", ".git/util.c")
    assert triage.find_source(project, "util.c", None) == project / "src" / "util.c"


def test_triage_with_two_files_of_the_name_raises_and_source_lets_it_go_on(tmp_path):
    project = project_with(tmp_path, "a/util.c", "b/util.c")
    folder = make_scan(tmp_path / "scan-a", [scan_row("last")])
    with pytest.raises(ValueError):
        run(tmp_path, folder, project)
    report = run(tmp_path, folder, project, source=project / "b" / "util.c")
    assert report["rows"][0]["source"] == "b/util.c"


# fix round 1

def test_source_names_the_file_of_its_own_scan_and_the_other_scans_are_found_by_name(tmp_path):
    project = project_with(tmp_path, "a/util.c", "b/util.c", "src/other.c")
    parent = tmp_path / "out"
    make_scan(parent / "scan-a", [scan_row("last")], source="util.c")
    make_scan(parent / "scan-b", [scan_row("first")], source="other.c")
    report = run(tmp_path, parent, project, source=project / "b" / "util.c")
    assert [(row["function"], row["source"]) for row in report["rows"]] == [("last", "b/util.c"), ("first", "src/other.c")]


def test_source_that_fits_no_scan_does_not_hide_a_duplicate_name_in_another(tmp_path):
    project = project_with(tmp_path, "a/util.c", "b/util.c", "src/other.c")
    parent = tmp_path / "out"
    make_scan(parent / "scan-a", [scan_row("last")], source="other.c")
    make_scan(parent / "scan-b", [scan_row("first")], source="util.c")
    with pytest.raises(ValueError):
        run(tmp_path, parent, project, source=project / "src" / "other.c")


def test_a_gate_that_raises_on_one_row_of_three_leaves_the_other_two_and_names_the_error(tmp_path):
    folder = make_scan(tmp_path / "scan-a", [scan_row("last"), scan_row("first"), scan_row("third")])
    inner = gate_by({"last": "survives", "third": "held_by_domain"})

    def gater(case_dir, function, assumptions, out, **options):
        if function == "first":
            raise RuntimeError("cbmc went away")
        return inner(case_dir, function, assumptions, out, **options)
    report = run(tmp_path, folder, gater=gater)
    by = {row["function"]: row for row in report["rows"]}
    assert list(by) == ["last", "first", "third"]
    assert by["last"]["gate"]["outcome"] == "survives" and by["last"]["decision"] == "hold" and by["last"]["rule"] == "R8"
    assert by["third"]["gate"]["outcome"] == "held_by_domain" and by["third"]["decision"] == "hold"
    assert by["first"]["gate"]["outcome"] == "gate_error" and by["first"]["decision"] == "unknown"
    assert by["first"]["model_error"] is None and by["first"]["overruled"] is None
    assert "cbmc went away" in by["first"]["reason"] and "RuntimeError" in by["first"]["reason"]
    assert by["first"]["scan"]["function"] == "first"
    assert report["counts"] == {"show": 0, "hold": 2, "unknown": 1}


def test_a_check_that_raises_on_an_r4_row_leaves_the_gate_and_r4s_show_and_says_so(tmp_path):
    folder = make_scan(tmp_path / "scan-a", [scan_row("last"), scan_row("first")])
    good = model_saying()

    def decode(batch, *rest):
        if "last in src/util.c" in json.dumps(batch):
            raise ConnectionError("the model server went away")
        return good(batch, *rest)
    report = run(tmp_path, folder, use_model=True, decode_factory=lambda: decode, gater=gate_by({"last": "survives"}), counter=person_sends("last"))
    by = {row["function"]: row for row in report["rows"]}
    last = by["last"]
    assert (last["decision"], last["rule"], last["overruled"]) == ("show", "R4", None) and last["gate"]["outcome"] == "survives" and last["taste"] is None
    assert last["reason"].startswith("A sender can send any value")
    assert last["reason"].endswith(" The checklist could not run (ConnectionError: the model server went away), so R4's show stands unchecked.")
    assert last["model_error"] == "ConnectionError: the model server went away"
    assert last["sources"] == [triage.taste_rules.PX4_REAL, triage.taste_rules.LIBCOAP]
    assert any("the checklist could not run for last" in line and "the model server went away" in line for line in report["limits"])
    assert by["first"]["decision"] == "hold" and by["first"]["rule"] == "R8" and by["first"]["model_error"] is None
    assert report["counts"] == {"show": 1, "hold": 1, "unknown": 0}


def test_the_error_text_of_a_model_that_fails_is_cut_to_200_characters(tmp_path):
    def decode(batch, *rest):
        raise ConnectionError("x" * 500)
    row = run(tmp_path, make_scan(tmp_path / "scan-a", [scan_row("last")]), use_model=True, decode_factory=lambda: decode, counter=person_sends())["rows"][0]
    assert row["model_error"] == "ConnectionError: " + "x" * 200 and row["decision"] == "show"


def test_a_row_that_cannot_be_read_is_kept_with_the_error_and_the_others_go_on(tmp_path):
    folder = make_scan(tmp_path / "scan-a", [scan_row("last"), scan_row("first")])
    data = json.loads((folder / "scan.json").read_text(encoding="utf-8"))
    data["candidates"][0]["function"] = "../elsewhere"
    (folder / "scan.json").write_text(json.dumps(data), encoding="utf-8")
    report = run(tmp_path, folder)
    assert [row["decision"] for row in report["rows"]] == ["unknown", "hold"]
    assert report["rows"][0]["gate"]["outcome"] == "gate_error" and "not a plain name" in report["rows"][0]["reason"]
    assert report["rows"][0]["scan"]["function"] == "../elsewhere"


def test_two_rows_with_one_id_are_named_in_a_limits_line(tmp_path):
    parent = tmp_path / "out"
    make_scan(parent / "scan-a", [scan_row("last")])
    make_scan(parent / "scan-b", [scan_row("last")])
    report = run(tmp_path, parent)
    ids = [row["id"] for row in report["rows"]]
    assert ids[0] == ids[1]
    assert any(ids[0] in line and "more than one row" in line for line in report["limits"])
    assert not any("more than one row" in line for line in run(tmp_path, make_scan(tmp_path / "scan-c", [scan_row("last")]))["limits"])


def test_a_date_taken_from_the_file_time_says_so_in_the_limits(tmp_path):
    folder = make_scan(tmp_path / "scan-a", [scan_row("last")])
    taken = run(tmp_path, folder, date=None)
    assert any("modification day of scan.json" in line for line in taken["limits"])
    given = run(tmp_path, folder, date=DATE)
    assert not any("modification day of scan.json" in line for line in given["limits"])


# rows

def test_every_candidate_is_a_row_and_a_function_that_is_not_a_candidate_is_not(tmp_path):
    folder = make_scan(tmp_path / "scan-a", [scan_row("last"), scan_row("first", candidate=False), scan_row("third")])
    report = run(tmp_path, folder)
    assert report["format"] == "dawnr-triage/1"
    assert [row["function"] for row in report["rows"]] == ["last", "third"]
    assert [row["id"] for row in report["rows"]] == ["scan:example/project@0123456789ab:last", "scan:example/project@0123456789ab:third"]
    assert report["counts"] == {"show": 0, "hold": 2, "unknown": 0}


def test_a_row_has_exactly_the_documented_fields(tmp_path):
    report = run(tmp_path, make_scan(tmp_path / "scan-a", [scan_row("last")]))
    assert set(report) == {"format", "scans", "project", "domain", "model", "rows", "counts", "limits"}
    assert set(report["rows"][0]) == {"id", "function", "source", "scan", "count", "gate", "rule", "also", "overruled", "model_error", "taste", "decision", "reason", "sources"}
    assert report["rows"][0]["source"] == "src/util.c"


def test_the_scan_row_is_kept_exactly_as_loaded(tmp_path):
    rows = [scan_row("last", doubt="a guess")]
    folder = make_scan(tmp_path / "scan-a", rows)
    original = json.dumps(json.loads((folder / "scan.json").read_text(encoding="utf-8"))["candidates"][0], sort_keys=True)
    report = run(tmp_path, folder)
    assert json.dumps(report["rows"][0]["scan"], sort_keys=True) == original


def test_scans_of_a_parent_folder_all_become_rows_in_order(tmp_path):
    parent = tmp_path / "out"
    make_scan(parent / "scan-a", [scan_row("last")])
    make_scan(parent / "scan-b", [scan_row("first")])
    report = run(tmp_path, parent)
    assert [row["function"] for row in report["rows"]] == ["last", "first"]
    assert len(report["scans"]) == 2


def test_the_id_falls_back_to_local_and_unknown_when_the_scan_names_neither(tmp_path):
    folder = make_scan(tmp_path / "scan-a", [scan_row("last")])
    data = json.loads((folder / "scan.json").read_text(encoding="utf-8"))
    del data["repository"], data["revision"]
    (folder / "scan.json").write_text(json.dumps(data), encoding="utf-8")
    assert run(tmp_path, folder)["rows"][0]["id"] == "scan:local@unknown:last"


def test_the_report_says_what_it_hides_and_that_nothing_is_deleted(tmp_path):
    report = run(tmp_path, make_scan(tmp_path / "scan-a", [scan_row("last")]))
    assert any("never deleted" in line for line in report["limits"])
    assert any("a call site that passes a variable is not followed" in line for line in report["limits"])


# order of the steps and the model

def test_a_held_row_keeps_its_reason_and_its_sources(tmp_path):
    folder = make_scan(tmp_path / "scan-a", [scan_row("last")])
    report = run(tmp_path, folder, gater=gate_by({"last": "held_by_domain"}))
    row = report["rows"][0]
    assert row["decision"] == "hold" and row["rule"] == "R1"
    assert row["reason"].strip() and "src/util.c:30" in row["sources"]
    assert row["taste"] is None
    assert report["counts"] == {"show": 0, "hold": 1, "unknown": 0}


def test_a_row_no_rule_decides_is_held_by_r8_and_the_model_is_not_asked(tmp_path):
    def refuse():
        raise AssertionError("no model was asked for")
    for use_model in (False, True):
        report = run(tmp_path, make_scan(tmp_path / f"scan-{use_model}", [scan_row("last")]), use_model=use_model, decode_factory=refuse if not use_model else model_saying,
                     record=tmp_path / "r.jsonl")
        row = report["rows"][0]
        assert (row["decision"], row["rule"], row["overruled"], row["taste"]) == ("hold", "R8", None, None)
        assert "buf, n" in row["reason"] and "name who sends buf, n in the domain file" in row["reason"]
        assert "there is no domain file to say who sends them" in row["reason"]
        assert row["sources"] == [triage.taste_rules.PULSE_X]
        assert report["model"]["asked"] == 0


def test_a_row_the_rules_leave_without_a_decision_is_still_shown_with_the_old_reason(tmp_path, monkeypatch):
    # decide() always answers now; the old branch stays for safety
    monkeypatch.setattr(triage.taste_rules, "decide", lambda row: None)
    row = run(tmp_path, make_scan(tmp_path / "scan-a", [scan_row("last")]), use_model=False)["rows"][0]
    assert (row["decision"], row["rule"], row["taste"], row["overruled"]) == ("show", None, None, None)
    assert row["reason"] == "no rule applied; shown"


def test_only_a_row_r4_showed_is_sent_to_the_model(tmp_path):
    folder = make_scan(tmp_path / "scan-a", [scan_row("last"), scan_row("first"), scan_row("third")])
    decode = model_saying()
    report = run(tmp_path, folder, use_model=True, decode_factory=lambda: decode, gater=gate_by({"last": "held_by_domain"}), counter=person_sends("first", "third"))
    by = {row["function"]: row for row in report["rows"]}
    assert by["last"]["taste"] is None and by["last"]["rule"] == "R1"
    assert by["first"]["taste"]["decision"] == "show" and by["first"]["rule"] == "R4" and by["first"]["decision"] == "show"
    assert len(decode.calls) == 2 and report["model"]["asked"] == 2


def test_the_model_is_built_once_and_only_when_a_row_needs_it(tmp_path):
    built = []

    def factory():
        built.append(1)
        return model_saying()
    folder = make_scan(tmp_path / "scan-a", [scan_row("last")])
    run(tmp_path, folder, use_model=True, decode_factory=factory, gater=gate_by({"last": "held_by_domain"}))
    assert built == []
    folder = make_scan(tmp_path / "scan-b", [scan_row("first"), scan_row("third")])
    run(tmp_path, folder, use_model=True, decode_factory=factory)
    assert built == []
    folder = make_scan(tmp_path / "scan-c", [scan_row("first"), scan_row("third")])
    run(tmp_path, folder, use_model=True, decode_factory=factory, counter=person_sends())
    assert built == [1]


def test_a_model_without_a_student_or_a_factory_is_refused_before_any_work(tmp_path):
    folder = make_scan(tmp_path / "scan-a", [scan_row("last")])
    with pytest.raises(ValueError):
        run(tmp_path, folder, use_model=True, student=None)


def test_a_check_that_holds_a_row_r4_showed_names_its_item_the_items_sources_and_r4(tmp_path):
    folder = make_scan(tmp_path / "scan-a", [scan_row("last")])
    report = run(tmp_path, folder, use_model=True, decode_factory=lambda: model_saying(C3="no", reason="it only needs a stricter name"), counter=person_sends())
    row = report["rows"][0]
    assert row["decision"] == "hold" and row["taste"]["item"] == "C3" and row["rule"] is None and row["overruled"] == "R4"
    assert "it only needs a stricter name" in row["reason"] and "C3" in row["reason"]
    assert "Rule R4 had shown it: A sender can send any value" in row["reason"]
    held_by = taste_check.CHECKLIST[2]["from"]
    assert row["sources"][:len(held_by)] == held_by and triage.taste_rules.PX4_REAL in row["sources"] and triage.taste_rules.LIBCOAP in row["sources"]
    assert report["model"]["asked"] == 1 and report["counts"] == {"show": 0, "hold": 1, "unknown": 0}


def test_a_check_that_shows_a_row_r4_showed_leaves_it_shown_by_r4(tmp_path):
    folder = make_scan(tmp_path / "scan-a", [scan_row("last")])
    report = run(tmp_path, folder, use_model=True, decode_factory=model_saying, counter=person_sends())
    row = report["rows"][0]
    assert (row["decision"], row["rule"], row["overruled"]) == ("show", "R4", None)
    assert row["taste"]["decision"] == "show" and row["reason"].startswith("A sender can send any value")
    assert report["model"]["asked"] == 1


def test_a_check_that_cannot_decide_leaves_the_row_shown_by_r4(tmp_path):
    folder = make_scan(tmp_path / "scan-a", [scan_row("last")])
    report = run(tmp_path, folder, use_model=True, decode_factory=lambda: model_saying(C1="unknown"), counter=person_sends())
    row = report["rows"][0]
    assert (row["decision"], row["rule"], row["overruled"]) == ("show", "R4", None) and row["taste"]["decision"] == "unknown"
    assert report["counts"] == {"show": 1, "hold": 0, "unknown": 0}


def test_r7_rows_are_shown_and_never_sent_to_the_model(tmp_path):
    def refuse():
        raise AssertionError("no model was asked for")
    report = run(tmp_path, make_scan(tmp_path / "scan-a", [scan_row("last")]), use_model=True, decode_factory=refuse, gater=gate_by({"last": "vacuous_domain"}),
                 counter=person_sends())
    row = report["rows"][0]
    assert (row["decision"], row["rule"], row["taste"], row["overruled"]) == ("show", "R7", None, None)
    assert report["model"]["asked"] == 0


def test_a_witness_that_is_not_a_dict_gives_no_inputs_and_r8_says_its_inputs(tmp_path):
    row = scan_row("last")
    row["witness"] = ["buf", "n"]
    report = run(tmp_path, make_scan(tmp_path / "scan-a", [row]))
    assert report["rows"][0]["rule"] == "R8" and "values of its inputs," in report["rows"][0]["reason"]


def test_the_sampler_draws_name_the_inputs_when_there_is_no_witness_dict(tmp_path):
    # the sampler's lines, as native_sample.py's dawnr_show_input prints them after "native-sample: input draw "
    row = scan_row("last")
    row["witness"] = None
    row["sample"] = {"status": "sanitizer_report", "first_inputs": ["12: len=3 buf=0", "40: len=7 buf=1 extra=2"]}
    reason = run(tmp_path, make_scan(tmp_path / "scan-a", [row]))["rows"][0]["reason"]
    assert "values of buf, len," in reason
    row["sample"] = {"status": "sanitizer_report", "first_inputs": ["12:"]}
    assert "values of its inputs," in run(tmp_path, make_scan(tmp_path / "scan-b", [row]))["rows"][0]["reason"]
    row["sample"] = {"status": "sanitizer_report", "first_inputs": {"len": "3"}}
    assert "values of its inputs," in run(tmp_path, make_scan(tmp_path / "scan-c", [row]))["rows"][0]["reason"]


def test_a_domain_file_that_names_no_sender_for_the_row_gives_r8_the_old_clause(tmp_path):
    domain = tmp_path / "domain.json"
    domain.write_text(json.dumps({"format": "dawnr-domain/1", "project": "example/project", "revision": "r", "public_headers": ["include"], "senders": [], "assume": [],
                                  "intended": []}), encoding="utf-8")
    row = run(tmp_path, make_scan(tmp_path / "scan-a", [scan_row("last")]), domain_path=domain)["rows"][0]
    assert row["rule"] == "R8" and "and no sender in the domain file sends them, so it depends" in row["reason"]


def test_only_senders_that_are_not_real_named_in_the_domain_file_give_r8_the_not_real_clause(tmp_path):
    domain = tmp_path / "domain.json"
    domain.write_text(json.dumps({"format": "dawnr-domain/1", "project": "example/project", "revision": "r", "public_headers": ["include"], "senders": [], "assume": [],
                                  "intended": []}), encoding="utf-8")
    trusted = [{"entry": "last", "input": "buf", "sender": "program", "trusted": True, "source": "https://example.org/a"}]
    row = run(tmp_path, make_scan(tmp_path / "scan-a", [scan_row("last")]), domain_path=domain,
              counter=lambda project, function, **options: counted(function, senders=trusted))["rows"][0]
    assert row["rule"] == "R8" and "names only senders that are not real for them (trusted, internal or tests)" in row["reason"]


def test_a_gate_that_did_not_finish_says_so_in_the_r8_reason(tmp_path):
    folder = make_scan(tmp_path / "scan-a", [scan_row("last"), scan_row("first")])
    domain = tmp_path / "domain.json"
    domain.write_text(json.dumps({"format": "dawnr-domain/1", "project": "example/project", "revision": "r", "public_headers": ["include"], "senders": [], "assume": [],
                                  "intended": []}), encoding="utf-8")
    report = run(tmp_path, folder, gater=gate_by({"last": "unknown_at_bound"}), domain_path=domain)
    by = {row["function"]: row for row in report["rows"]}
    assert by["last"]["rule"] == "R8" and "The check under the domain file did not finish (unknown_at_bound)" in by["last"]["reason"]
    assert "did not finish" not in by["first"]["reason"]
    # with no domain file the sentence is about the callers' beliefs
    bare = run(tmp_path, folder, out=tmp_path / "w2", gater=gate_by({"last": "unknown_at_bound"}))["rows"][0]
    assert "The check did not finish (unknown_at_bound), so the callers' beliefs were not tested on this finding." in bare["reason"]
    assert "under the domain file" not in bare["reason"]


def test_a_row_the_callers_hold_is_held_by_r1_even_when_a_real_sender_sends_the_input(tmp_path):
    decode = model_saying()
    report = run(tmp_path, make_scan(tmp_path / "scan-a", [scan_row("last")]), gater=gate_by({"last": "held_by_domain"}), use_model=True,
                 decode_factory=lambda: decode, counter=person_sends())
    row = report["rows"][0]
    assert (row["decision"], row["rule"], row["overruled"], row["taste"]) == ("hold", "R1", None, None)
    assert report["model"]["asked"] == 0
    # the held row keeps the fact that a real sender was named: in `also`, in the reason, in the sources and in the rendered report
    assert row["also"] == ["R4"]
    assert " Rule R4 would have shown it: A sender can send any value, so a failing value is a real one:" in row["reason"]
    assert triage.taste_rules.PX4_REAL in row["sources"] and "src/util.c:30" in row["sources"]
    assert row["sources"].index("src/util.c:30") < row["sources"].index(triage.taste_rules.PX4_REAL)
    assert "    also fired: R4\n" in triage.render(report)


def test_every_row_has_also_and_it_is_empty_when_a_model_decided_or_the_row_failed(tmp_path):
    # "last" has a doubt and no assumption, so R3 fires beside R4: R4's own `also` is ["R3"] before the checklist holds the row
    folder = make_scan(tmp_path / "scan-a", [scan_row("last", doubt="a guess"), scan_row("first")])

    def gater(case_dir, function, assumptions, out, **options):
        if function == "first":
            raise RuntimeError("cbmc went away")
        return gate_result("no_assumption")
    unchecked = run(tmp_path, folder, out=tmp_path / "w0", gater=gater, counter=person_sends("last"))
    assert unchecked["rows"][0]["rule"] == "R4" and unchecked["rows"][0]["also"] == ["R3"]
    report = run(tmp_path, folder, gater=gater, use_model=True, decode_factory=lambda: model_saying(C3="no"), counter=person_sends("last"))
    by = {row["function"]: row for row in report["rows"]}
    assert by["last"]["overruled"] == "R4" and by["last"]["rule"] is None and by["last"]["also"] == []
    assert by["first"]["decision"] == "unknown" and by["first"]["also"] == []
    assert "also fired" not in triage.render(report)


def test_a_trusted_senders_real_values_that_still_fail_show_the_row_by_r4(tmp_path):
    real = [{"line": "mode < 4", "source": "docs/p.md", "kind": "real", "parameter": "mode"}]

    def gater(case_dir, function, assumptions, out, **options):
        return gate_result("survives", assumptions=real)
    trusted = [{"entry": "last", "input": "buf", "sender": "program", "trusted": True, "source": "https://example.org/a"}]
    decode = model_saying()
    report = run(tmp_path, make_scan(tmp_path / "scan-a", [scan_row("last")]), gater=gater, use_model=True, decode_factory=lambda: decode,
                 counter=lambda project, function, **options: counted(function, senders=trusted))
    row = report["rows"][0]
    assert (row["decision"], row["rule"]) == ("show", "R4") and "mode < 4" in row["reason"] and report["model"]["asked"] == 1


def test_r4_stands_unchecked_when_no_model_is_used(tmp_path):
    def refuse():
        raise AssertionError("no model was asked for")
    report = run(tmp_path, make_scan(tmp_path / "scan-a", [scan_row("last")]), use_model=False, decode_factory=refuse, counter=person_sends())
    row = report["rows"][0]
    assert (row["decision"], row["rule"], row["taste"], row["overruled"]) == ("show", "R4", None, None)
    assert report["model"]["asked"] == 0


def test_the_model_sees_the_nearest_corpus_rows_from_before_the_scan_day_only(tmp_path):
    corpus = tmp_path / "corpus.jsonl"
    old = {"id": "c1", "created": "2026-10-01", "label": "fixed", "basis": "merged", "card": {"title": "last read past the buffer", "where": "last in util.c", "input": "n", "sender": "person", "wrong": "reads before the buffer"}}
    later = {**old, "id": "c2", "created": "2026-12-01", "card": {**old["card"], "title": "last read after the scan day"}}
    corpus.write_text(json.dumps(old) + "\n\n" + json.dumps(later) + "\n", encoding="utf-8")
    decode = model_saying()
    run(tmp_path, make_scan(tmp_path / "scan-a", [scan_row("last")]), use_model=True, decode_factory=lambda: decode, corpus=corpus, counter=person_sends())
    prompt = json.dumps(decode.calls[0])
    assert "last read past the buffer" in prompt and "last read after the scan day" not in prompt


def test_a_corpus_line_that_is_not_json_is_refused_with_its_line_number(tmp_path):
    corpus = tmp_path / "corpus.jsonl"
    corpus.write_text('{"id": "a"}\nnot json\n', encoding="utf-8")
    with pytest.raises(ValueError, match="line 2"):
        run(tmp_path, make_scan(tmp_path / "scan-a", [scan_row("last")]), use_model=True, decode_factory=model_saying, corpus=corpus)


def test_a_model_run_and_a_run_without_one_leave_scan_and_gate_alone(tmp_path):
    folder = make_scan(tmp_path / "scan-a", [scan_row("last"), scan_row("first"), scan_row("third")])
    outcomes = {"last": "survives", "first": "unknown_at_bound"}
    plain = run(tmp_path, folder, out=tmp_path / "w1", gater=gate_by(outcomes), counter=person_sends())
    yes = run(tmp_path, folder, out=tmp_path / "w2", gater=gate_by(outcomes), use_model=True, counter=person_sends(),
              decode_factory=lambda: model_saying(C1="yes", C2="yes", C3="yes", C4="yes", C5="yes", C6="yes"), record=tmp_path / "yes.jsonl")
    assert [row["decision"] for row in plain["rows"]] == ["show", "show", "show"]
    assert [row["decision"] for row in yes["rows"]] == ["hold", "hold", "hold"]
    for a, b in zip(plain["rows"], yes["rows"]):
        assert json.dumps(a["scan"], sort_keys=True) == json.dumps(b["scan"], sort_keys=True)
        assert json.dumps(a["gate"], sort_keys=True) == json.dumps(b["gate"], sort_keys=True)


def test_a_run_with_no_out_leaves_no_work_folder_behind_and_says_so(tmp_path, monkeypatch):
    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    gater = gate_by({})
    report = run(tmp_path, make_scan(tmp_path / "scan-a", [scan_row("last")]), out=None, gater=gater)
    assert Path(gater.calls[0]["out"]).is_relative_to(temp) and Path(gater.calls[0]["out"]).parent.parent.name.startswith("dawnr-triage-")
    assert list(temp.iterdir()) == []
    assert any("work folder" in line and "--out" in line for line in report["limits"])


def test_a_run_that_fails_with_no_out_leaves_no_work_folder_behind(tmp_path, monkeypatch):
    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))

    def broken(*args, **options):
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        run(tmp_path, make_scan(tmp_path / "scan-a", [scan_row("last")]), out=None, gater=broken)
    assert list(temp.iterdir()) == []


def test_a_run_with_out_keeps_the_folder_it_was_given_and_makes_no_other(tmp_path, monkeypatch):
    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    report = run(tmp_path, make_scan(tmp_path / "scan-a", [scan_row("last")]))
    assert (tmp_path / "work").is_dir() and list(temp.iterdir()) == []
    assert not any("work folder" in line for line in report["limits"])


def test_each_row_gets_its_own_fresh_gate_folder(tmp_path):
    folder = make_scan(tmp_path / "scan-a", [scan_row("last"), scan_row("first")])
    gater = gate_by({})
    run(tmp_path, folder, gater=gater)
    outs = [call["out"] for call in gater.calls]
    assert len(set(outs)) == 2 and all(path.parent.parent == tmp_path / "work" for path in outs) and not any(path.exists() for path in outs)


def test_the_rules_row_carries_the_gate_the_count_the_doubt_the_senders_and_the_intended_fact(tmp_path):
    seen = []
    senders = [{"entry": "last", "input": "buf", "sender": "person", "trusted": False, "source": "https://example.org/a"}]

    def counter(project, function, **options):
        return counted(function, senders=senders + senders)

    def spy(row):
        seen.append(row)
        return None
    domain = tmp_path / "domain.json"
    domain.write_text(json.dumps({"format": "dawnr-domain/1", "project": "example/project", "revision": "r", "public_headers": ["include"], "senders": [], "assume": [],
                                  "intended": [{"function": "last", "what": "reads whole words", "source": "util.c:9"}]}), encoding="utf-8")
    original = triage.taste_rules.decide
    triage.taste_rules.decide = spy
    try:
        run(tmp_path, make_scan(tmp_path / "scan-a", [scan_row("last", doubt="a guess")]), counter=counter, domain_path=domain)
    finally:
        triage.taste_rules.decide = original
    row = seen[0]
    assert set(row) == {"gate", "count", "doubt", "senders", "intended", "inputs", "domain"}
    assert row["domain"] is True
    assert row["doubt"] == "a guess" and row["senders"] == senders and row["intended"]["what"] == "reads whole words"
    assert row["inputs"] == ["buf", "n"]
    assert row["gate"]["outcome"] == "no_assumption" and row["count"]["function"] == "last"


def test_a_count_that_fails_is_kept_as_a_note_and_the_row_goes_on(tmp_path):
    def broken(project, function, **options):
        raise OSError("the project could not be read")
    row = run(tmp_path, make_scan(tmp_path / "scan-a", [scan_row("last")]), counter=broken)["rows"][0]
    assert "the project could not be read" in " ".join(row["count"]["limits"])
    assert (row["decision"], row["rule"]) == ("hold", "R8")


def test_a_doubt_row_whose_count_failed_is_not_held_by_r3_and_its_reason_names_the_failure(tmp_path):
    def broken(project, function, **options):
        raise OSError("the project could not be read")
    row = run(tmp_path, make_scan(tmp_path / "scan-a", [scan_row("last", doubt="a guess")]), counter=broken)["rows"][0]
    assert row["decision"] == "hold" and row["rule"] == "R8"
    assert "caller count failed" in row["reason"] and "the project could not be read" in row["reason"]
    assert row["count"]["error"].startswith("OSError")


def test_a_doubt_row_whose_count_succeeded_is_still_held_by_r3(tmp_path):
    row = run(tmp_path, make_scan(tmp_path / "scan-a", [scan_row("last", doubt="a guess")]), counter=lambda project, function, **options: {
        "function": function, "public": False, "static": False, "definition": None, "parameters": {}, "limits": []})["rows"][0]
    assert (row["decision"], row["rule"]) == ("hold", "R3")
    assert "caller count failed" not in row["reason"]


def test_a_case_that_is_missing_makes_a_gate_error_row_and_not_a_crash(tmp_path):
    folder = make_scan(tmp_path / "scan-a", [scan_row("last")])
    shutil.rmtree(folder / "last")
    gater = gate_by({})
    row = run(tmp_path, folder, gater=gater)["rows"][0]
    assert row["gate"]["outcome"] == "gate_error" and row["gate"]["note"] and gater.calls == []


def test_the_gate_gets_the_options_of_the_run(tmp_path):
    gater = gate_by({})
    run(tmp_path, make_scan(tmp_path / "scan-a", [scan_row("last")]), gater=gater, cbmc="cbmc-x", timeout=7.0, memory_limit_mb=99, solver="minisat2", compiler="cc")
    options = gater.calls[0]["options"]
    assert (options["cbmc"], options["timeout"], options["memory_limit_mb"], options["solver"], options["compiler"]) == ("cbmc-x", 7.0, 99, "minisat2", "cc")
    assert callable(options["redraft"])


# the card

def card_of(tmp_path, **options):
    folder = make_scan(tmp_path / "scan-a", [scan_row("last")])
    path, data = triage.load_scan(folder)[0]
    row = data["candidates"][0]
    senders = options.pop("senders", [])
    return triage.scan_card(row, {**data, "date": DATE}, options.pop("count", counted("last")),
                            options.pop("gate", gate_result("survives", "a counterexample remains")), senders)


def test_a_scan_card_has_the_fields_of_a_task_9_card(tmp_path):
    card = card_of(tmp_path)
    assert set(card) == {"id", "origin", "project", "date", "title", "where", "input", "sender", "wrong", "evidence", "callers", "gate", "text"}
    assert card["id"] == "scan:example/project@0123456789ab:last" and card["origin"] == "scan" and card["project"] == "example/project"
    assert card["date"] == DATE and card["text"] == ""
    assert card["title"] == "last in util.c" and card["where"] == "last (util.c)"
    assert card["sender"] == "unknown"
    assert "buf" in card["input"]
    assert card["gate"] == "survives: a counterexample remains"


def test_a_scan_card_states_the_proof_as_a_fact_and_the_wrong_result_in_words(tmp_path):
    card = card_of(tmp_path)
    assert card["evidence"] == "CBMC found a counterexample and it was replayed natively, as memory_error."
    assert "buf[n - 1] upper bound" in card["wrong"] and "counterexample" in card["wrong"]
    assert "\u2014" not in json.dumps(card, ensure_ascii=False)


def test_a_scan_card_with_no_witness_says_what_the_sampler_found(tmp_path):
    folder = make_scan(tmp_path / "scan-a", [scan_row("last")])
    _, data = triage.load_scan(folder)[0]
    row = {**data["candidates"][0], "witness": None, "witness_statuses": [], "sample": {"status": "sanitizer_report", "first_inputs": ["buf=[00 00] n=0", "buf=[01] n=0"]}}
    card = triage.scan_card(row, {**data, "date": DATE}, counted("last"), gate_result("survives"), [])
    assert card["evidence"] == "The native sampler found a sanitizer report."
    # the sampler's first_inputs is a list of the draws as text (native_sample.py), not a dict
    assert "buf=[00 00] n=0" in card["input"] and "buf=[01] n=0" in card["input"]


def test_a_long_list_of_sampler_draws_is_cut_short(tmp_path):
    folder = make_scan(tmp_path / "scan-a", [scan_row("last")])
    _, data = triage.load_scan(folder)[0]
    row = {**data["candidates"][0], "witness": None, "sample": {"status": "sanitizer_report", "first_inputs": ["x" * 150, "y" * 150]}}
    card = triage.scan_card(row, {**data, "date": DATE}, counted("last"), gate_result("survives"), [])
    assert card["input"].startswith("x" * 150) and len(card["input"]) <= triage.INPUT_WIDTH


def test_a_scan_card_takes_the_first_sender_and_describes_the_callers(tmp_path):
    senders = [{"entry": "last", "input": "buf", "sender": "network", "trusted": False, "source": "s"}, {"entry": "last", "input": "n", "sender": "person", "trusted": False, "source": "s"}]
    card = card_of(tmp_path, senders=senders, count=counted("last", deviant=["src/a.c:9"]))
    assert card["sender"] == "network"
    assert "buf" in card["callers"] and "constant 2" in card["callers"] and "== 4" in card["callers"] and "src/a.c:9" in card["callers"]
    assert "a call site that passes a variable is not followed" in card["callers"]


def test_a_scan_card_with_no_belief_says_so(tmp_path):
    count = counted("last")
    count["parameters"]["buf"]["belief"] = None
    assert "no belief" in card_of(tmp_path, count=count)["callers"]


def test_the_scan_day_is_the_date_given_and_it_is_checked(tmp_path):
    folder = make_scan(tmp_path / "scan-a", [scan_row("last")])
    for bad in ("2026-13-01", "20-12-2026", "yesterday", "2026-12-01T10:00:00"):
        with pytest.raises(ValueError):
            run(tmp_path, folder, date=bad)
    seen = []

    def spy(card, corpus, k):
        seen.append(card)
        return []
    original = triage.taste_retrieve.nearest
    triage.taste_retrieve.nearest = spy
    corpus = tmp_path / "c.jsonl"
    corpus.write_text("", encoding="utf-8")
    try:
        run(tmp_path, folder, use_model=True, decode_factory=model_saying, corpus=corpus, date="2026-11-02", counter=person_sends())
    finally:
        triage.taste_retrieve.nearest = original
    assert seen[0]["date"] == "2026-11-02"


def test_with_no_date_given_the_day_is_the_scan_files_modification_day_in_utc(tmp_path):
    folder = make_scan(tmp_path / "scan-a", [scan_row("last")])
    stamp = 1763600000    # 2025-11-20 00:53:20 UTC
    os.utime(folder / "scan.json", (stamp, stamp))
    seen = []

    def spy(card, corpus, k):
        seen.append(card["date"])
        return []
    original = triage.taste_retrieve.nearest
    triage.taste_retrieve.nearest = spy
    corpus = tmp_path / "c.jsonl"
    corpus.write_text("", encoding="utf-8")
    try:
        run(tmp_path, folder, use_model=True, decode_factory=model_saying, corpus=corpus, date=None, counter=person_sends())
    finally:
        triage.taste_retrieve.nearest = original
    assert seen == ["2025-11-20"]


def test_the_loaded_scan_is_not_given_a_date(tmp_path):
    folder = make_scan(tmp_path / "scan-a", [scan_row("last")])
    report = run(tmp_path, folder)
    assert "date" not in report["rows"][0]["scan"]
    assert report["scans"][0]["date"] == DATE


# render

def test_render_lists_show_then_unknown_then_hold_with_reason_and_sources_under_each(tmp_path):
    folder = make_scan(tmp_path / "scan-a", [scan_row("last"), scan_row("first"), scan_row("third")])
    inner = gate_by({"last": "held_by_domain"})

    def gater(case_dir, function, assumptions, out, **options):
        if function == "first":
            raise RuntimeError("cbmc went away")
        return inner(case_dir, function, assumptions, out, **options)
    report = run(tmp_path, folder, use_model=True, decode_factory=model_saying, gater=gater, counter=person_sends("first", "third"))
    text = triage.render(report)
    assert text.index("third (src/util.c)") < text.index("first (src/util.c)") < text.index("last (src/util.c)")
    held = text[text.index("last (src/util.c)"):]
    assert "    " in held and "src/util.c:30" in held
    assert "\u2014" not in text
    assert "never deleted" in text


def test_render_of_an_empty_report_still_says_what_it_is(tmp_path):
    report = run(tmp_path, make_scan(tmp_path / "scan-a", [scan_row("last", candidate=False)]))
    assert report["rows"] == []
    assert "0 shown" in triage.render(report)


# marks

def test_a_mark_appends_one_line_and_returns_it(tmp_path):
    line = triage.mark("scan:example/project@0123456789ab:last", "useful", "a maintainer fixed it", tmp_path / "home")
    path = tmp_path / "home" / "taste" / "marks.jsonl"
    written = [json.loads(text) for text in path.read_text(encoding="utf-8").splitlines()]
    assert written == [line]
    assert set(line) == {"format", "id", "value", "why", "at"}
    assert line["format"] == "dawnr-taste-mark/1" and line["id"] == "scan:example/project@0123456789ab:last"
    assert line["value"] == "useful" and line["why"] == "a maintainer fixed it"
    assert line["at"].endswith("+00:00") and line["at"][:4].isdigit()
    triage.mark("other", "not-useful", "", tmp_path / "home")
    assert len(path.read_text(encoding="utf-8").splitlines()) == 2


def test_a_mark_with_another_value_or_no_finding_is_refused_and_writes_nothing(tmp_path):
    for value in ("maybe", "Useful", "", "not useful"):
        with pytest.raises(ValueError):
            triage.mark("x", value, "", tmp_path / "home")
    for finding in ("", "   "):
        with pytest.raises(ValueError):
            triage.mark(finding, "useful", "", tmp_path / "home")
    assert not (tmp_path / "home" / "taste" / "marks.jsonl").exists()


# command line

def test_the_default_home_with_no_dawnr_home_is_the_data_folder_the_launcher_and_privacy_md_name(tmp_path, monkeypatch):
    monkeypatch.delenv("DAWNR_HOME", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert triage.default_home() == tmp_path / ".local" / "share" / "dawnr"


def test_the_command_line_marks_a_finding_into_the_home_it_is_given(tmp_path, capsys):
    assert triage.main(["--mark", "scan:a@b:f", "useful", "--why", "fixed", "--home", str(tmp_path / "home")]) == 0
    assert json.loads((tmp_path / "home" / "taste" / "marks.jsonl").read_text(encoding="utf-8"))["why"] == "fixed"
    assert triage.main(["--mark", "scan:a@b:f", "perhaps", "--home", str(tmp_path / "home")]) == 2
    assert "useful" in capsys.readouterr().err


def test_the_home_of_a_mark_is_dawnr_home_when_set(tmp_path, monkeypatch):
    monkeypatch.setenv("DAWNR_HOME", str(tmp_path / "elsewhere"))
    assert triage.main(["--mark", "x", "not-useful"]) == 0
    assert (tmp_path / "elsewhere" / "taste" / "marks.jsonl").exists()


def test_the_command_line_writes_the_report_and_prints_it(tmp_path, capsys):
    folder = make_scan(tmp_path / "scan-a", [scan_row("last", candidate=False)])
    project = project_with(tmp_path)
    out = tmp_path / "report.json"
    assert triage.main([str(folder), str(project), "--no-model", "--date", DATE, "--json", str(out), "--out", str(tmp_path / "work")]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["format"] == "dawnr-triage/1"
    assert "0 shown" in capsys.readouterr().out


def test_the_command_line_wants_a_model_by_default_and_says_how_to_do_without_one(tmp_path, capsys):
    # t/PREDICT-2026-12-17-taste-filter.md, amendment: the model runs unless --no-model is given
    assert triage.MODEL_BY_DEFAULT is True
    folder = make_scan(tmp_path / "scan-a", [scan_row("last")])
    assert triage.main([str(folder), str(project_with(tmp_path)), "--date", DATE]) == 2
    err = capsys.readouterr().err
    assert "--student" in err and "--no-model" in err and "dawnr triage" in err


def test_the_command_line_runs_on_its_rules_alone_when_it_is_given_no_model(tmp_path, capsys, monkeypatch):
    real_triage = triage.triage
    seen = []

    def with_fakes(*args, **options):
        seen.append(options["use_model"])
        return real_triage(*args, **{**options, "counter": fake_counter, "gater": gate_by({})})
    monkeypatch.setattr(triage, "triage", with_fakes)
    folder = make_scan(tmp_path / "scan-a", [scan_row("last")])
    assert triage.main([str(folder), str(project_with(tmp_path)), "--no-model", "--date", DATE, "--out", str(tmp_path / "work")]) == 0
    assert seen == [False]
    out = capsys.readouterr().out
    assert "0 shown, 0 unknown, 1 held" in out and "[R8]" in out and "Held as latent" in out


def test_the_command_line_refuses_a_bad_date(tmp_path, capsys):
    folder = make_scan(tmp_path / "scan-a", [scan_row("last")])
    assert triage.main([str(folder), str(project_with(tmp_path)), "--no-model", "--date", "soon"]) == 2
    assert "date" in capsys.readouterr().err


def test_no_em_dash_is_in_the_module():
    assert "\u2014" not in Path(triage.__file__).read_text(encoding="utf-8")


# end to end

LIB = """int last(const unsigned char *buf, unsigned long n)
{
\treturn buf[n - 1];
}

int caller(void)
{
\tunsigned char k[4] = {1, 2, 3, 4};
\treturn last(k, sizeof(k));
}
"""


@real
@needs_gcc
def test_a_scanned_candidate_whose_only_caller_passes_four_is_held_by_r1_at_the_call_line(tmp_path):
    project = tmp_path / "project"
    (project / "src").mkdir(parents=True)
    (project / "src" / "lib.c").write_text(LIB, encoding="utf-8")
    scan_out = tmp_path / "scan"
    done = subprocess.run([sys.executable, str(Path(__file__).resolve().parent / "native_scaffold.py"), str(project / "src" / "lib.c"), "--scan", "--out", str(scan_out),
                           "--cbmc", CBMC, "--repository", "example/project", "--revision", "0123456789abcdef", "--sample", "200", "--jobs", "2"], capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "last" in json.loads(done.stdout)["candidates"]
    report = triage.triage(scan_out, project, includes=[], defines=[], domain_path=None, use_model=False, student=None, corpus=None, record=tmp_path / "record.jsonl",
                           out=tmp_path / "work", cbmc=CBMC, date=DATE)
    row = next(row for row in report["rows"] if row["function"] == "last")
    line = LIB.splitlines().index("\treturn last(k, sizeof(k));") + 1
    assert row["gate"]["outcome"] == "held_by_domain", row["gate"]
    assert row["decision"] == "hold" and row["rule"] == "R1"
    assert f"src/lib.c:{line}" in row["sources"]
    assert row["source"] == "src/lib.c"
