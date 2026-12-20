#!/usr/bin/env python3
"""Triage: a finished scan goes through caller counting, the domain gate, the named rules and, for what R4 showed, the taste check.

    load_scan(path) -> [(folder, scan.json as loaded)]       one scan folder, or a parent of scan-* folders
    case_dir(folder, row) -> Path                            a row's case, found beside its scan.json by function name
    find_source(project, name, source) -> Path               the file a scan was run on, found under the project
    scan_card(row, report, count, gate, senders) -> dict     the card the taste check reads
    triage(scan, project, ...) -> dict                       the report: every candidate is a row, with its decision and its reason
    render(report) -> str                                    the rows as text: show, then unknown, then hold
    mark(finding, value, why, home) -> dict                  a later word on one finding: useful or not-useful

Every row is kept. A held row is hidden from the shown list and stays in the report with the reason it was held and where the reason
comes from, so the person reading can overrule it and a filter that was wrong can be found out. That is this filter's own choice, not the
paper's: Sadowski et al. 2018, "Lessons from Building Static Analysis Tools at Google", says that a tool wasting developer time on false
positives and low-priority issues loses their faith, and counts a finding as an effective false positive when developers took no action.
The order is fixed: count, gate, rules, then the taste check, which only reads a row R4 showed and only when a model is used. R8 holds every
raw finding no other rule decided, so no row is left to the model. When the check holds a row R4 showed, the row is held, `overruled` is "R4"
and the reason keeps R4's words; when it shows or cannot decide, R4's show stands. R7 rows never go to the model.
The model runs unless the command line gives --no-model (the prediction's decision rule, t/PREDICT-2026-12-17-taste-filter.md).
Nothing here changes the scan's row or the gate's result: the model never reaches either.

Source: https://6826.csail.mit.edu/2020/papers/google-analysis-cacm.pdf
INVENTED: the report layout, the row id, and the day the scan ran being given by the caller (a downloaded scan carries its download time).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import native_case as cases
import native_scaffold as scaffold
import caller_count
import domain_file
import domain_gate
import python_beside
import taste_check
import taste_retrieve
import taste_rules
from taste_record import Recorder

FORMAT = "dawnr-triage/1"
MARK_FORMAT = "dawnr-taste-mark/1"
SCAN_FORMAT = "dawnr-native-scan"
MODEL_BY_DEFAULT = True   # the model runs whenever a provider is configured: see the amendment in t/PREDICT-2026-12-17-taste-filter.md (its decision rule, after the C6 fix)
MARK_VALUES = ("useful", "not-useful")
NEAREST = 5
HIDDEN = "held rows are hidden from the shown list, never deleted: every row and its reason stays in the report"
NOT_RULED = "no rule applied; shown"
CHECKLIST = {item["id"]: item for item in taste_check.CHECKLIST}
FAILING_SHOWN = 3
INPUT_WIDTH = 200
VALUE_WIDTH = 60
ERROR_WIDTH = 200


def load_scan(path: Path) -> list[tuple[Path, dict]]:
    """The scans under a path: the folder itself when it holds scan.json, else each scan-* folder under it that does, in name order."""
    path = Path(path)
    if path.is_file() and path.name == "scan.json":
        files = [path]
    elif (path / "scan.json").is_file():
        files = [path / "scan.json"]
    else:
        files = sorted(path.glob("scan-*/scan.json")) if path.is_dir() else []
    if not files:
        raise FileNotFoundError(f"{path} holds no scan.json and no scan-* folder with one")
    found = []
    for file in files:
        try:
            data = json.loads(file.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError as error:
            raise ValueError(f"{file} is not JSON: {error}") from error
        if not isinstance(data, dict) or data.get("format") != SCAN_FORMAT or not isinstance(data.get("candidates"), list):
            raise ValueError(f"{file} is not a {SCAN_FORMAT} file with a list of candidates")
        found.append((file.parent, data))
    return found


def case_dir(folder: Path, row: dict) -> Path:
    """A row's case folder. A scan written on another machine names its cases by that machine's paths, so the case is found by function name
    beside scan.json; the written path is tried only when nothing is there."""
    name = row.get("function")
    if not isinstance(name, str) or not name or Path(name).name != name or name in (".", ".."):
        raise ValueError(f"the row's function name {name!r} is not a plain name, so it cannot name a folder")
    beside = Path(folder) / name
    written = row.get("case")
    if not beside.is_dir() and isinstance(written, str) and Path(written).is_dir():
        return Path(written)
    return beside


def find_source(project: Path, name: str, source: Path | None) -> Path:
    """The file the scan ran on. `source` names it outright (as given, or under the project); otherwise it is the one file under the project
    with that name, and two of them are refused with both named."""
    project = Path(project)
    if source is not None:
        source = Path(source)
        for option in ([source] if source.is_absolute() else [source, project / source]):
            if option.is_file():
                return option
        raise FileNotFoundError(f"the source {source} is not a file, as given or under {project}")
    found = []
    for root, dirs, files in os.walk(project):
        dirs[:] = sorted(item for item in dirs if item != ".git")
        for file in sorted(files):
            path = Path(root) / file
            relative = path.relative_to(project).as_posix()
            if file == name or relative == name or relative.endswith("/" + name):
                found.append(path)
    if not found:
        raise FileNotFoundError(f"no file named {name} under {project}")
    if len(found) > 1:
        listing = " and ".join(path.relative_to(project).as_posix() for path in found)
        raise ValueError(f"{name} is more than one file under {project}: {listing}; give --source to say which the scan ran on")
    return found[0]


def _day(value) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError(f"the date {value!r} is not a day written YYYY-MM-DD")
    try:
        dt.date.fromisoformat(value)
    except ValueError as error:
        raise ValueError(f"the date {value!r} is not a day: {error}") from error
    return value


def _modified_day(path: Path) -> str:
    return dt.datetime.fromtimestamp(path.stat().st_mtime, dt.timezone.utc).date().isoformat()


def _name(row: dict, report: dict, field: str, fallback: str) -> str:
    for holder in (row, report):
        value = holder.get(field)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return fallback


def row_id(row: dict, report: dict) -> str:
    return f"scan:{_name(row, report, 'repository', 'local')}@{_name(row, report, 'revision', 'unknown')[:12]}:{row['function']}"


def _brief(value, width: int = VALUE_WIDTH) -> str:
    text = value if isinstance(value, str) else json.dumps(value, sort_keys=True, separators=(",", ":"))
    return text if len(text) <= width else text[:width - 3] + "..."


def _input(row: dict) -> str:
    inputs = row.get("witness")
    if isinstance(inputs, dict) and inputs:
        return "; ".join(f"{name}={_brief(value)}" for name, value in sorted(inputs.items()))[:INPUT_WIDTH]
    # the sampler keeps its first draws as a list of text lines (native_sample.py), the first of them the ones that failed
    draws = (row.get("sample") or {}).get("first_inputs")
    if isinstance(draws, list) and draws:
        return " | ".join(str(draw) for draw in draws)[:INPUT_WIDTH]
    if isinstance(draws, dict) and draws:
        return "; ".join(f"{name}={_brief(value)}" for name, value in sorted(draws.items()))[:INPUT_WIDTH]
    return "not recorded"


def _wrong(row: dict) -> str:
    parts = [f"The scan's verdict is {row.get('verdict')}"]
    failing = [str(text) for text in row.get("failing") or []][:FAILING_SHOWN]
    if failing:
        parts.append("the failing property is " + "; ".join(failing))
    if row.get("sanitizer"):
        parts.append(f"the sanitizer says: {row['sanitizer']}")
    return "; ".join(parts) + "."


def _evidence(row: dict) -> str:
    replayed = [status for status in row.get("witness_statuses") or [] if status in ("memory_error", "undefined_behavior")]
    if replayed:
        return f"CBMC found a counterexample and it was replayed natively, as {', '.join(replayed)}."
    if (row.get("sample") or {}).get("status") == "sanitizer_report":
        return "The native sampler found a sanitizer report."
    return f"The scan's verdict is {row.get('verdict')}."


def _inputs(scan_row: dict) -> list[str]:
    """The names of the inputs the failure used: the witness's, else the names in the sampler's first draw, else none. The sampler keeps its draws as text
    lines, `N: name=hex name=hex ...` (native_sample.py, `dawnr_show_input`), and every line it keeps is a draw that failed, died or stopped."""
    witness = scan_row.get("witness")
    if isinstance(witness, dict):
        return sorted(witness.keys())
    sample = scan_row.get("sample")
    draws = sample.get("first_inputs") if isinstance(sample, dict) else None
    if not isinstance(draws, list) or not draws:
        return []
    _, _, values = str(draws[0]).partition(":")
    return sorted(set(re.findall(r"([^\s=]+)=", values)))


def _callers(count: dict) -> str:
    parts = []
    for name, info in (count.get("parameters") or {}).items():
        counts = ", ".join(f"{kind} {number}" for kind, number in (info.get("counts") or {}).items()) or "no call sites"
        belief = " or ".join(f"{item['op']} {item['value']}" for item in info["belief"]) if info.get("belief") else "no belief"
        deviant = "deviant sites " + ", ".join(info["deviant"]) if info.get("deviant") else "no deviant sites"
        parts.append(f"{name}: {counts}; {belief}; {deviant}")
    parts = parts or ["no parameter was counted"]
    limits = " ".join(count.get("limits") or [])
    return " | ".join(parts) + (f" | limits: {limits}" if limits else "")


def scan_card(row: dict, report: dict, count: dict, gate: dict, senders: list[dict]) -> dict:
    """The card the taste check reads about one scan row. The proof is stated as a fact, the day is the day the scan ran (`report["date"]`)."""
    source = report.get("source_path") or report.get("source") or "unknown"
    function = row["function"]
    return {"id": row_id(row, report), "origin": "scan", "project": _name(row, report, "repository", "local"), "date": report.get("date"),
            "title": f"{function} in {source}", "where": f"{function} ({source})", "input": _input(row),
            "sender": senders[0]["sender"] if senders else "unknown", "wrong": _wrong(row), "evidence": _evidence(row),
            "callers": _callers(count), "gate": f"{gate.get('outcome')}: {gate.get('note')}", "text": ""}


def load_corpus(path: Path | None) -> list[dict] | None:
    """The corpus rows of a JSONL file, or None when there is no file. A line that is not a JSON object is refused with its number."""
    if path is None:
        return None
    rows = []
    for number, text in enumerate(Path(path).read_text(encoding="utf-8-sig").split("\n"), start=1):
        if not text.strip():
            continue
        try:
            row = json.loads(text)
        except json.JSONDecodeError as error:
            raise ValueError(f"{path} line {number} is not JSON: {error}") from error
        if not isinstance(row, dict):
            raise ValueError(f"{path} line {number} is not a JSON object")
        rows.append(row)
    return rows


def _count(counter, project: Path, function: str, options: dict) -> dict:
    try:
        return counter(project, function, **options)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        what = f"{type(error).__name__}: {error}"
        return {"function": function, "public": False, "static": False, "definition": None, "parameters": {}, "error": what,
                "limits": [f"the caller count failed for {function}: {what}"]}


def _senders(count: dict) -> list[dict]:
    found: list[dict] = []
    for info in (count.get("parameters") or {}).values():
        for one in info.get("senders") or []:
            if one not in found:
                found.append(one)
    return found


def _decision_from_rule(found: dict) -> dict:
    return {"decision": found["decision"], "reason": found["reason"], "sources": list(found["sources"]), "rule": found["rule"], "also": list(found["also"])}


def _decision_from_check(result: dict) -> dict:
    item = CHECKLIST[result["item"]]
    said = result.get("reason") or ""
    verb = {"hold": "held it", "show": "showed it", "unknown": "could not decide"}[result["decision"]]
    note = "" if result.get("parsed", True) else " The model's reply held no JSON object."
    reason = (said.strip() + " " if said.strip() else "") + f"Checklist item {item['id']} ({item['question']}) {verb}.{note}"
    return {"decision": result["decision"], "reason": reason, "sources": list(item["from"]), "rule": None}


def triage(scan: Path, project: Path, *, out: Path | None = None, **options) -> dict:
    """Every candidate of a scan (see `_triage`). With no `out` the gate works in a new folder of the system's temporary folder, which is
    removed when the run ends, whether it succeeds or raises; the report says so. With `out`, the folder is the person's and stays."""
    if out is not None:
        return _triage(scan, project, out=out, **options)
    work = Path(tempfile.mkdtemp(prefix="dawnr-triage-"))
    try:
        report = _triage(scan, project, out=work, **options)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    report["limits"].insert(len(report["limits"]) - 1, "the work folder (the case copies and the prover's output) was removed when the run ended; give --out DIR to keep it")
    return report


def _triage(scan: Path, project: Path, *, includes=None, defines=None, compiler: str = "gcc", machine: str = "LP64", domain_path: Path | None = None,
           use_model: bool = MODEL_BY_DEFAULT, student: str | None = None, student_name: str = "student", corpus: Path | None = None,
           record: Path | None = None, out: Path, source: Path | None = None, cbmc: str = "cbmc", timeout: float = 60.0,
           memory_limit_mb: int = 2048, solver: str = "cadical", counter=caller_count.count, gater=domain_gate.gate, decode_factory=None,
           date: str | None = None) -> dict:
    """Every candidate of a scan, each with its count, its gate, the rule or the check that decided it, its decision and the reason."""
    project = Path(project)
    includes, defines = list(includes or []), list(defines or [])
    day = _day(date) if date is not None else None
    if use_model and record is None:
        raise ValueError("a model run needs a record file for its calls")
    if use_model and decode_factory is None and not student:
        raise ValueError("a model run needs a student (the server host) or a decode_factory")
    scans = load_scan(Path(scan))
    domain = domain_file.load_domain(domain_path)
    examples_from = load_corpus(corpus)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    options = {"includes": includes, "defines": defines, "compiler": compiler, "machine": machine, "domain": domain}
    gate_options = {"cbmc": cbmc, "timeout": timeout, "compiler": compiler, "memory_limit_mb": memory_limit_mb, "solver": solver}
    units: dict[Path, dict] = {}
    state = {"recorder": None, "decode": None, "asked": 0}
    rows, listed, limits = [], [], []

    def model():
        if state["recorder"] is None:
            state["decode"] = decode_factory() if decode_factory is not None else python_beside.api_decode("openai", [student], student_name)
            state["recorder"] = Recorder(Path(record), student_name)
        return state["recorder"], state["decode"]

    def _ask(scan_row, report, count, gate, senders):
        card = scan_card(scan_row, report, count, gate, senders)
        examples = taste_retrieve.nearest(card, examples_from, NEAREST) if examples_from is not None else []
        recorder, decode = model()
        state["asked"] += 1
        return taste_check.check(card, examples, domain, recorder, decode)

    def one_row(scan_row, folder, data, report, path, shown, stage):
        function = scan_row["function"]
        stage["function"] = function
        count = stage["count"] = _count(counter, project, function, {**options, "source": path})
        for line in count.get("limits") or []:
            if line not in limits:
                limits.append(line)
        senders = _senders(count)
        case_folder = case_dir(folder, scan_row)

        def redraft(length, unwind, root):
            try:
                if path not in units:
                    units[path] = scaffold.load_unit(path, includes, defines, compiler, machine, max(timeout, 120.0))
                result = scaffold.draft(units[path], function, root, path.name, machine, length, unwind,
                                        _name(scan_row, data, "repository", "unknown"), _name(scan_row, data, "revision", "unpinned"))
            except (subprocess.SubprocessError, IndexError, StopIteration) as error:
                raise ValueError(f"the case could not be drafted again: {type(error).__name__}: {error}") from error
            if "refused" in result:
                raise ValueError(f"the case could not be drafted again: {result['refused']}")
            return Path(result["case"])

        try:
            assumptions = domain_gate.assumptions_for(cases.load(case_folder), function, count, domain)
        except (OSError, ValueError, KeyError, TypeError) as error:
            gate = {"outcome": "gate_error", "assumptions": [], "case": str(case_folder), "receipt": None, "vacuous_control": None, "sample": None,
                    "note": f"the case could not be read: {type(error).__name__}: {error}"}
        else:
            number = len(rows) + 1
            safe = re.sub(r"[^A-Za-z0-9_.-]", "_", function)
            while (here := out / "gate" / f"{safe}-{number}").exists():
                number += 1
            gate = gater(case_folder, function, assumptions, here, redraft=redraft, **gate_options)
        stage["gate"], stage["after_gate"] = gate, True
        fired = taste_rules.decide({"gate": gate, "count": count, "doubt": scan_row.get("doubt"), "senders": senders,
                                    "intended": domain_file.intended_for(domain, function), "inputs": _inputs(scan_row), "domain": domain_path is not None})
        taste, overruled, model_error = None, None, None
        if fired is not None:
            decided = _decision_from_rule(fired)
            if fired["rule"] == "R4" and use_model:
                # R4 shows a finding because a real sender sends the input, or a trusted sender's stated values still reach the failure; the checklist may still hold it (a wrong result nobody would see, intended behaviour)
                try:
                    taste = _ask(scan_row, report, count, gate, senders)
                except Exception as error:      # noqa: BLE001  a model that is down is not a hold: R4's show stands, and the row says the check did not run
                    model_error = f"{type(error).__name__}: {str(error)[:ERROR_WIDTH]}"
                    decided["reason"] += f" The checklist could not run ({model_error}), so R4's show stands unchecked."
                    limits.append(f"the checklist could not run for {function} ({model_error}), so R4's show stands unchecked for that row")
                if taste is not None and taste["decision"] == "hold":
                    held = _decision_from_check(taste)
                    decided = {"decision": "hold", "reason": held["reason"] + " Rule R4 had shown it: " + fired["reason"],
                               "sources": held["sources"] + [source for source in fired["sources"] if source not in held["sources"]], "rule": None}
                    overruled = "R4"
        # The two branches below cannot run while taste_rules.decide answers every row (R8 decides what no other rule does). They are kept so that a
        # rules table without R8 still gives every row a decision.
        elif use_model:
            taste = _ask(scan_row, report, count, gate, senders)
            decided = _decision_from_check(taste)
        else:
            decided = {"decision": "show", "reason": NOT_RULED, "sources": [], "rule": None}
        reason = decided["reason"]
        if count.get("error"):
            reason += ("" if reason.endswith(".") else ".") + f" The caller count failed ({count['error']}), so no caller was read for this row."
        return {"id": row_id(scan_row, report), "function": function, "source": shown, "scan": scan_row, "count": count, "gate": gate,
                "rule": decided["rule"], "also": decided.get("also", []), "overruled": overruled, "model_error": model_error, "taste": taste, "decision": decided["decision"], "reason": reason, "sources": decided["sources"]}

    def failed_row(scan_row, report, shown, stage, error):
        """The row a failure leaves: unknown, the error named in its reason. A failure before the rules or in the gate is a gate_error, so a
        row nobody could gate is never read as one nothing was wrong with."""
        function = stage["function"] or (scan_row.get("function") if isinstance(scan_row, dict) and isinstance(scan_row.get("function"), str) else "unknown")
        try:
            identity = row_id(scan_row, report)
        except (KeyError, TypeError, AttributeError):
            identity = f"scan:{_name({}, report, 'repository', 'local')}@{_name({}, report, 'revision', 'unknown')[:12]}:{function}"
        what = f"{type(error).__name__}: {error}"
        count = stage["count"] or {"function": function, "public": False, "static": False, "definition": None, "parameters": {}, "limits": []}
        if stage["after_gate"]:
            gate, reason = stage["gate"], f"triage stopped on this row after the gate ({what}), so no decision was made"
        else:
            gate = {"outcome": "gate_error", "assumptions": [], "case": None, "receipt": None, "vacuous_control": None, "sample": None,
                    "note": f"triage failed before the gate finished: {what}"}
            reason = f"triage failed on this row before the gate finished ({what}), so no decision was made"
        return {"id": identity, "function": function, "source": shown, "scan": scan_row, "count": count, "gate": gate, "rule": None, "also": [], "overruled": None, "model_error": None, "taste": None,
                "decision": "unknown", "reason": reason, "sources": []}

    dates_from_files = False
    for folder, data in scans:
        if day is None:
            dates_from_files = True
        scan_day = day or _modified_day(folder / "scan.json")
        listed.append({"folder": str(folder), "source": data.get("source"), "repository": data.get("repository"), "revision": data.get("revision"),
                       "date": scan_day, "candidates": len(data["candidates"])})
        if not data["candidates"]:
            continue
        # --source names the file of the scan that was run on it; every other scan is found by its own file name
        named = source is not None and Path(source).name == str(data.get("source"))
        path = find_source(project, str(data.get("source")), source if named else None)
        try:
            shown = path.relative_to(project).as_posix()
        except ValueError:
            shown = str(path)
        report = {**data, "date": scan_day, "source_path": shown}
        for scan_row in data["candidates"]:
            stage = {"after_gate": False, "count": None, "gate": None, "function": None}
            try:
                row = one_row(scan_row, folder, data, report, path, shown, stage)
            except Exception as error:      # noqa: BLE001  one row's failure is that row's outcome, and the others go on
                row = failed_row(scan_row, report, shown, stage, error)
            rows.append(row)

    counts = {name: sum(1 for row in rows if row["decision"] == name) for name in ("show", "hold", "unknown")}
    shared = sorted({row["id"] for row in rows if sum(1 for other in rows if other["id"] == row["id"]) > 1})
    if shared:
        limits.append(f"{len(shared)} row id{' is' if len(shared) == 1 else 's are'} shared by more than one row: {', '.join(shared)}; "
                      "a mark on it cannot tell those rows apart")
    if dates_from_files:
        limits.append("the scan day is the modification day of scan.json in UTC, not a day that was given; a scan downloaded after it ran "
                      "carries the download day, so give --date YYYY-MM-DD to keep the nearest past findings to ones from before the scan")
    return {"format": FORMAT, "scans": listed, "project": str(project),
            "domain": {"path": str(domain_path) if domain_path is not None else None, "project": domain.get("project"), "revision": domain.get("revision")},
            "model": {"used": bool(use_model), "name": student_name if use_model else None, "asked": state["asked"]},
            "rows": rows, "counts": counts, "limits": [*limits, HIDDEN]}


def _line(text) -> str:
    return " ".join(str(text).split())


def render(report: dict) -> str:
    """The rows as text: show, then unknown, then hold. A row is one line, then its reason, the other rules that fired when there are any, and its sources, indented."""
    counts = report["counts"]
    lines = [f"{counts['show']} shown, {counts['unknown']} unknown, {counts['hold']} held"]
    titles = {"show": "Shown", "unknown": "Unknown, a person decides", "hold": "Held, hidden from the shown list and kept here with the reason"}
    for decision in ("show", "unknown", "hold"):
        group = [row for row in report["rows"] if row["decision"] == decision]
        if not group:
            continue
        lines += ["", f"{titles[decision]} ({len(group)})"]
        for row in group:
            lines.append(f"- {row['function']} ({row['source']})" + (f" [{row['rule']}]" if row.get("rule") else ""))
            lines.append("    " + _line(row["reason"]))
            if row.get("also"):
                lines.append("    also fired: " + ", ".join(row["also"]))
            if row["sources"]:
                lines.append("    sources: " + ", ".join(row["sources"]))
    lines += ["", *[f"note: {_line(text)}" for text in report["limits"]]]
    return "\n".join(lines) + "\n"


def mark(finding: str, value: str, why: str, home: Path) -> dict:
    """Append one word on a finding to HOME/taste/marks.jsonl: `useful` or `not-useful`, and why. Returns the line written."""
    if not isinstance(finding, str) or not finding.strip():
        raise ValueError("a mark needs the id of a finding")
    if value not in MARK_VALUES:
        raise ValueError(f"a mark is one of {', '.join(MARK_VALUES)}, not {value!r}")
    line = {"format": MARK_FORMAT, "id": finding, "value": value, "why": why, "at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    path = Path(home) / "taste" / "marks.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(line, ensure_ascii=False) + "\n")
    return line


def default_home() -> Path:
    return Path(os.environ.get("DAWNR_HOME") or Path.home() / ".local/share/dawnr")


def _mark_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="triage --mark", description="Say whether a finding turned out useful.")
    parser.add_argument("--mark", nargs=2, metavar=("ID", "VALUE"), required=True, help="the finding's id, and useful or not-useful")
    parser.add_argument("--why", default="", help="a sentence on why")
    parser.add_argument("--home", type=Path, default=None, help="where the marks are kept (default $DAWNR_HOME or ~/.local/share/dawnr)")
    args = parser.parse_args(argv)
    try:
        line = mark(args.mark[0], args.mark[1], args.why, args.home or default_home())
    except (ValueError, OSError) as error:
        print(f"triage: {error}", file=sys.stderr)
        return 2
    print(json.dumps(line, ensure_ascii=False))
    return 0


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--mark" in argv:
        return _mark_main(argv)
    parser = argparse.ArgumentParser(prog="triage", description="Triage a finished scan: count callers, apply the domain gate and the rules, then the taste check "
                                     "for what R4 showed. Every row is kept with its reason; held rows are hidden from the shown list, never deleted. "
                                     "To record how a finding turned out: triage --mark ID VALUE [--why TEXT] [--home DIR].")
    parser.add_argument("scan", type=Path, help="a scan folder with scan.json, or a folder of scan-* folders")
    parser.add_argument("project", type=Path, help="the project the scan ran on")
    parser.add_argument("-I", dest="include", action="append", default=[], help="an include directory")
    parser.add_argument("-D", dest="define", action="append", default=[], help="a macro definition")
    parser.add_argument("--compiler", default="gcc")
    parser.add_argument("--machine", choices=sorted(cases.MACHINES), default="LP64")
    parser.add_argument("--domain", type=Path, default=None, help="the project's domain file")
    parser.add_argument("--model", action=argparse.BooleanOptionalAction, default=MODEL_BY_DEFAULT,
                        help="ask a model about rows R4 showed (the default, as t/PREDICT-2026-12-17-taste-filter.md decided); "
                        "--no-model leaves R4's show standing unchecked")
    parser.add_argument("--student", default=None, help="the model server, host:port or a base URL (needed unless --no-model)")
    parser.add_argument("--student-name", default="student", help="the model's name, as the server knows it")
    parser.add_argument("--corpus", type=Path, default=None, help="a JSONL of corpus rows to take the nearest past findings from")
    parser.add_argument("--record", type=Path, default=None, help="the file that keeps every model call (default HOME/taste/record.jsonl)")
    parser.add_argument("--out", type=Path, default=None, help="where the gate works, a folder per row (default: a new temporary folder)")
    parser.add_argument("--source", type=Path, default=None, help="the file the scan ran on, when its name is not one file under the project")
    parser.add_argument("--cbmc", default="cbmc")
    parser.add_argument("--timeout", type=float, default=60.0, help="seconds for each stage of each gate")
    parser.add_argument("--memory-limit-mb", type=int, default=2048)
    parser.add_argument("--solver", choices=cases.SOLVERS, default="cadical")
    parser.add_argument("--date", default=None, help="the day the scan ran, YYYY-MM-DD (default: the modification day of scan.json, in UTC)")
    parser.add_argument("--json", dest="json_out", type=Path, default=None, help="also write the report here as JSON")
    args = parser.parse_args(argv)
    if args.model and not args.student:
        print("triage: a model needs --student HOST (the model server); give --no-model for rules only, or run it through `dawnr triage`", file=sys.stderr)
        return 2
    try:
        report = triage(args.scan, args.project, includes=args.include, defines=args.define, compiler=args.compiler, machine=args.machine, domain_path=args.domain,
                        use_model=args.model, student=args.student, student_name=args.student_name, corpus=args.corpus,
                        record=args.record or default_home() / "taste" / "record.jsonl", out=args.out, source=args.source, cbmc=args.cbmc,
                        timeout=args.timeout, memory_limit_mb=args.memory_limit_mb, solver=args.solver, date=args.date)
        if args.json_out is not None:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(json.dumps(report, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    except (OSError, ValueError, LookupError) as error:
        print(f"triage: {error}", file=sys.stderr)
        return 2
    sys.stdout.write(render(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
