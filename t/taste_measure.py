#!/usr/bin/env python3
"""The measurement runs of the domain gate and the taste filter, and the scorecard they feed (t/taste_scorecard.py).

    taste_measure.py scans --with-domain|--without-domain --scans DIR --out DIR [--work DIR] [--domains DIR] [--model ...]
    taste_measure.py fixtures --out DIR [--work DIR]
    taste_measure.py cards --split train|test --out FILE [--private FILE] [--record FILE] [--student URL --student-name NAME]
    taste_measure.py score --cards FILE... --scans-without FILE... [--scans-with FILE...] --fixtures FILE --out FILE

The manifest `t/taste/measure.json` names the three scan plans and the eight fixtures with the revision of each. Project folders are
made under `--work` (in WSL, `/root/taste-work`), never inside the repository. Each project is fetched at its revision with
`git fetch --depth 1 origin REVISION`, then `prepare` runs once, with no shell, and the scan is triaged.

    scans      triage each downloaded scan, with the project's domain file or with none. With no model this is the clean rules-only number;
               with `--model` the taste check reads only the rows R4 shows.
    fixtures   caller counting on each merged fixture's function at its revision. A belief the callers all hold is mapped through the harness
               call onto the harness's own input, and the fixture is checked again with it assumed. `lost` means the counterexample went away
               under that belief, which hides a real bug. `kept` means it stayed. `not_exercised` means no belief could be mapped.
    cards      the taste check over the pull request cards of the corpus, with the private texts, for one side of the split date.
    score      everything joined into the scorecard.
               It refuses a triage row that failed or could not be checked, a card id given twice, a fixtures.json that is not the manifest's fixtures, and reports that mix
               runs with and without the model. `scans` exits 1 when any row failed or could not be checked, so such a row is never scored as a shown one.

A model is reached only by `scans --model` and `cards`; `--replay` answers from the record and never asks a model. A reply the server fails
to give is an error, never an empty reply kept in the record.

The date split follows Pendlebury et al. 2019, "TESSERACT: Eliminating Experimental Bias in Malware Classification across Space and Time"
(arXiv:1807.07838, https://arxiv.org/abs/1807.07838): the tuning cards come from before the split date and the test from on or after it.
INVENTED: the manifest layout, the scorecard JSON layout, and treating an empty model reply as an error. Searched t/ for a script that
fetches a project at a revision for measurement: none; this one uses plain git.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import caller_count
import domain_file
import domain_gate
import native_case as cases
import python_beside
import taste_check
import taste_retrieve
import taste_scorecard as scorecard
import triage
from taste_record import Recorder

FORMAT = "dawnr-taste-measure/1"
SCORECARD_FORMAT = "dawnr-taste-scorecard/1"
HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
DEFAULT_MANIFEST = HERE / "taste" / "measure.json"
DEFAULT_DOMAINS = HERE / "taste" / "domains"
DEFAULT_CORPUS = HERE / "taste" / "corpus.jsonl"
DEFAULT_FIXTURES = HERE / "native_fixtures"
DEFAULT_WORK = Path("/root/taste-work")
FETCH_SECONDS = 900
PREPARE_SECONDS = 3600
PREPARED_MARK = ".dawnr-prepared"
NEAREST = 5
JUDGED = ("useful", "not_useful", "weak_not_useful")
CARD_EVIDENCE = "a pull request; no proof result is attached"
FAILED_ROW = ("triage failed on this row", "triage stopped on this row")

REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
NAME = re.compile(r"[A-Za-z0-9_.-]+")
REVISION = re.compile(r"[0-9a-f]{40}")
DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
REPORT_NAME = re.compile(r"(?P<scan>.+)-(?P<variant>with|without)(?P<model>-model)?")


class MeasureError(Exception):
    """A run that cannot go on, with the reason in words."""


# ----- the manifest -----

def _text(value, where: str, pattern: re.Pattern) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(f"{where} is {value!r}, which is not a plain {pattern.pattern}")
    return value


def _words(value, where: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise ValueError(f"{where} must be a list of non-empty text")
    return value


def load_manifest(path: Path) -> dict:
    """The manifest, checked: every repository, revision, name and day is read here so that nothing odd reaches a git command or a file name."""
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError(f"{path} is not a {FORMAT} file: the format must be {FORMAT!r}")
    _text(data.get("split"), "split", DAY)
    for index, plan in enumerate(data.get("scans") or []):
        where = f"scans[{index}]"
        _text(plan.get("scan"), f"{where}.scan", NAME)
        _text(plan.get("repo"), f"{where}.repository", REPOSITORY)
        _text(plan.get("revision"), f"{where}.revision", REVISION)
        _text(plan.get("date"), f"{where}.date", DAY)
        for key in ("includes", "defines"):
            _words(plan.get(key), f"{where}.{key}")
        for item in plan["includes"]:
            if Path(item).is_absolute() or ".." in Path(item).parts:
                raise ValueError(f"{where}.includes holds {item!r}, which is not a folder inside the project")
        if plan.get("prepare") is not None and not (isinstance(plan["prepare"], str) and plan["prepare"].strip()):
            raise ValueError(f"{where}.prepare must be text or null")
        if plan.get("label") not in JUDGED:
            raise ValueError(f"{where}.label must be one of {', '.join(JUDGED)}")
    names = [plan["scan"] for plan in data.get("scans") or []]
    if len(set(names)) != len(names):
        raise ValueError("two scans have the same name")
    for index, item in enumerate(data.get("fixtures") or []):
        where = f"fixtures[{index}]"
        _text(item.get("case"), f"{where}.case", NAME)
        _text(item.get("repository"), f"{where}.repository", REPOSITORY)
        _text(item.get("revision"), f"{where}.revision", REVISION)
        _text(item.get("function"), f"{where}.function", IDENTIFIER)
    data.setdefault("scans", [])
    data.setdefault("fixtures", [])
    return data


def _only(items: list[dict], key: str, only) -> list[dict]:
    if not only:
        return items
    known = {item[key] for item in items}
    unknown = sorted(set(only) - known)
    if unknown:
        raise MeasureError(f"{', '.join(unknown)} is not in the manifest; it names {', '.join(sorted(known))}")
    return [item for item in items if item[key] in set(only)]


# ----- fetching and preparing -----

def run_command(argv, cwd=None, timeout=None):
    """Run a command with no shell and no prompt for a password; returns the finished process."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout, errors="replace", env=env)


def _run(runner, argv: list[str], cwd: Path, timeout: float):
    try:
        done = runner(argv, cwd=cwd, timeout=timeout)
    except subprocess.TimeoutExpired as error:
        raise MeasureError(f"`{' '.join(argv)}` did not finish in {timeout} seconds") from error
    if done.returncode != 0:
        said = " ".join(((done.stderr or "") + " " + (done.stdout or "")).split())[-400:]
        raise MeasureError(f"`{' '.join(argv)}` failed with exit code {done.returncode}: {said}")
    return done


def check_work(work: Path, repo_root: Path = REPO_ROOT) -> Path:
    """The work folder as an absolute path; a folder inside the repository is refused, so no project tree can end up in a commit."""
    resolved, root = Path(work).resolve(), Path(repo_root).resolve()
    if resolved == root or root in resolved.parents:
        raise MeasureError(f"the work folder {resolved} is inside the repository {root}; give --work a folder outside it")
    return resolved


def _head(runner, tree: Path) -> str | None:
    done = runner(["git", "rev-parse", "HEAD"], cwd=tree, timeout=60)
    return done.stdout.strip() if done.returncode == 0 else None


def fetch(repo: str, revision: str, work: Path, runner=run_command, *, repo_root: Path = REPO_ROOT) -> Path:
    """The project at one revision, under WORK/OWNER__NAME@REVISION12. A tree that is already at that revision is reused."""
    work = check_work(work, repo_root)
    tree = work / f"{repo.replace('/', '__')}@{revision[:12]}"
    if (tree / ".git").is_dir() and _head(runner, tree) == revision:
        return tree
    tree.mkdir(parents=True, exist_ok=True)
    if not (tree / ".git").is_dir():
        _run(runner, ["git", "init"], tree, 120)
    if runner(["git", "remote", "get-url", "origin"], cwd=tree, timeout=60).returncode != 0:
        _run(runner, ["git", "remote", "add", "origin", f"https://github.com/{repo}.git"], tree, 120)
    _run(runner, ["git", "fetch", "--depth", "1", "origin", revision], tree, FETCH_SECONDS)
    _run(runner, ["git", "checkout", "--detach", "FETCH_HEAD"], tree, FETCH_SECONDS)
    head = _head(runner, tree)
    if head != revision:
        raise MeasureError(f"{repo} was checked out at revision {head}, not {revision}")
    return tree


def prepare(tree: Path, command: str | None, runner=run_command) -> None:
    """Run a plan's `prepare` once in the tree, split into words and run with no shell. A mark in the tree says it was done."""
    if not command:
        return
    mark = Path(tree) / PREPARED_MARK
    if mark.is_file() and mark.read_text(encoding="utf-8") == command:
        return
    _run(runner, shlex.split(command), Path(tree), PREPARE_SECONDS)
    mark.write_text(command, encoding="utf-8")


# ----- the model -----

def replay_decode(*_arguments, **_keywords):
    raise LookupError("replay: no reply is on file for this call, and a replay never asks a model")


def strict(decode):
    """A decode that raises on an empty reply, which the engine's client gives for a request that failed, so that the record never keeps one."""
    def answer(conversations, temperature, salt, first, max_new):
        replies = decode(conversations, temperature, salt, first, max_new)
        if any(not (one and isinstance(one[0], str) and one[0].strip()) for one in replies):
            raise MeasureError("the model server gave an empty reply (a request that failed); nothing was recorded")
        return replies
    return answer


def _decode_factory(student: str | None, student_name: str, replay: bool):
    if replay:
        return lambda: replay_decode
    return lambda: strict(python_beside.api_decode("openai", [student], student_name))


def row_failed(row: dict) -> bool:
    """Whether triage gave up on a row, under either of the two words it uses, or the model could not answer it (`model_error`: R4's show stood
    unchecked because the checklist could not run, so the row is not the one the measurement asked about)."""
    return str(row.get("reason", "")).startswith(FAILED_ROW) or bool(row.get("model_error"))


def _failed(report: dict) -> int:
    return sum(1 for row in report["rows"] if row_failed(row))


def _write_json(path: Path, data) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


# ----- scans -----

def run_scans(manifest: dict, *, scans: Path, work: Path, domains: Path, out: Path, with_domain: bool, use_model: bool = False, student: str | None = None,
              student_name: str = "student", corpus: Path | None = None, record: Path | None = None, replay: bool = False, only=None, runner=run_command,
              fetcher=fetch, preparer=prepare, triager=triage.triage, cbmc: str = "cbmc", timeout: float = 60.0, memory_limit_mb: int = 2048,
              solver: str = "cadical", repo_root: Path = REPO_ROOT) -> list[dict]:
    """Triage each downloaded scan of the manifest, with its domain file or with none, and write `OUT/SCAN-with|without[-model].json`."""
    work = check_work(work, repo_root)
    plans = _only(manifest["scans"], "scan", only)
    variant = "with" if with_domain else "without"
    scans, domains, out = Path(scans), Path(domains), Path(out)
    if replay and not use_model:
        raise MeasureError("--replay answers the model from the record, so it needs --model")
    if use_model:
        if corpus is None or not Path(corpus).is_file():
            raise MeasureError(f"the model run needs the corpus for its nearest examples, and {corpus} is not a file")
        if not replay and not student:
            raise MeasureError("the model run needs --student (the model server), or --replay to answer from the record")
    missing = [plan["scan"] for plan in plans if not (scans / plan["scan"] / "out").is_dir()]
    if missing:
        raise MeasureError(f"no scan folder {scans}/<scan>/out for {', '.join(missing)}")
    if with_domain:
        lost = [plan["scan"] for plan in plans if not (domains / f"{plan['scan']}.json").is_file()]
        if lost:
            raise MeasureError(f"the scan {', '.join(lost)} has no domain file in {domains}; --with-domain never falls back to no domain")
    done, failed_any = [], 0
    for plan in plans:
        name = plan["scan"]
        tree = fetcher(plan["repo"], plan["revision"], work, runner)
        preparer(tree, plan["prepare"], runner)
        report = triager(scans / name / "out", tree, includes=[str(tree / item) for item in plan["includes"]], defines=list(plan["defines"]),
                         domain_path=domains / f"{name}.json" if with_domain else None, use_model=use_model, student=student, student_name=student_name,
                         corpus=Path(corpus) if use_model else None, record=Path(record) if record else out / f"{name}-calls.jsonl",
                         out=out / f"{name}-{variant}", cbmc=cbmc, timeout=timeout, memory_limit_mb=memory_limit_mb, solver=solver,
                         decode_factory=_decode_factory(student, student_name, replay) if use_model else None, date=plan["date"])
        path = out / f"{name}-{variant}{'-model' if use_model else ''}.json"
        _write_json(path, report)
        failed = _failed(report)
        failed_any += failed
        done.append({"scan": name, "variant": variant, "model": use_model, "report": str(path), "counts": report["counts"], "failed": failed})
    if replay and failed_any:
        raise MeasureError(f"replay: {failed_any} row(s) had no recorded answer, failed another way or could not be checked; the reports are written, read the reasons in them")
    return done


# ----- fixtures -----

def _argument_text(item: dict, parameter: str, argument: str, inputs: list[dict]) -> str | None:
    """One belief as a condition over the harness's input, or None when it cannot be written as one."""
    op, value = item.get("op"), item.get("value")
    if op == "string":
        return domain_gate.render(item, argument, inputs)
    if op in domain_gate.COMPARISONS and isinstance(value, int) and not isinstance(value, bool):
        text = f"{parameter} {op} {value}"
    elif op == "real" and isinstance(value, str):
        text = value
    else:
        return None
    return re.sub(r"(?<![\w.$])(?<!->)" + re.escape(parameter) + r"(?![\w$])", lambda _: argument, text)


def map_beliefs(case: dict, function: str, count: dict) -> tuple[dict, list[dict]]:
    """(the beliefs by parameter, the assumption lines they map to). A belief maps when the harness's argument at the parameter's position
    is a plain identifier that is one of the case's inputs; the parameter's name is replaced by that input's name, as a whole word."""
    beliefs = {name: info["belief"] for name, info in (count.get("parameters") or {}).items() if info.get("belief")}
    arguments = domain_gate.harness_arguments(case["harness"], function)
    names = {item["name"] for item in case["inputs"]}
    mapped = []
    for name, belief in beliefs.items():
        info = count["parameters"][name]
        position = info.get("position")
        argument = arguments[position] if isinstance(position, int) and 0 <= position < len(arguments) else None
        if argument is None or not IDENTIFIER.fullmatch(argument) or argument not in names:
            continue
        lines = [_argument_text(item, name, argument, case["inputs"]) for item in belief]
        if not lines or None in lines:
            continue
        line = lines[0] if len(lines) == 1 else " || ".join(f"({each})" for each in lines)
        sites = list(dict.fromkeys(f"{site['file']}:{site['line']}" for site in info.get("sites") or []))
        mapped.append({"line": line, "parameter": name, "input": argument, "source": ", ".join(sites)})
    return beliefs, mapped


def _fixture_row(entry: dict, function: str, beliefs: dict, mapped: list[dict], outcome: str, note: str) -> dict:
    return {"case": entry["case"], "function": function, "beliefs": beliefs, "mapped": mapped, "outcome": outcome, "note": note}


def run_fixtures(manifest: dict, *, fixtures: Path, work: Path, out: Path, runner=run_command, fetcher=fetch, counter=caller_count.count,
                 gater=domain_gate.gate, cbmc: str = "cbmc", timeout: float = 60.0, compiler: str = "gcc", memory_limit_mb: int = 2048,
                 solver: str = "cadical", only=None, repo_root: Path = REPO_ROOT) -> list[dict]:
    """Count the callers of each fixture's function at its revision, map what they all believe onto the harness, and check the fixture again."""
    work = check_work(work, repo_root)
    entries = _only(manifest["fixtures"], "case", only)
    out = Path(out)
    loaded = []
    for entry in entries:
        folder = Path(fixtures) / entry["case"]
        try:
            case = cases.load(folder)
        except (OSError, ValueError) as error:
            raise MeasureError(f"the fixture {entry['case']} cannot be read: {error}") from error
        original = case["sources"]["original"]
        if original.get("revision") != entry["revision"]:
            raise MeasureError(f"the fixture {entry['case']} is at revision {original.get('revision')}, and the manifest says revision {entry['revision']}")
        if case["repository"] != entry["repository"]:
            raise MeasureError(f"the fixture {entry['case']} is of {case['repository']}, and the manifest says {entry['repository']}")
        if entry["function"] not in [item["name"] for item in original["definitions"]]:
            raise MeasureError(f"{entry['function']} is not a definition of the fixture {entry['case']}")
        loaded.append((entry, folder, case))
    domain = domain_file.load_domain(None)
    rows: list[dict] = []

    def add(row: dict) -> None:
        """Keep the row and write the file again, so that a crash on a later fixture leaves the rows before it."""
        rows.append(row)
        _write_json(out / "fixtures.json", rows)

    for entry, folder, case in loaded:
        function = entry["function"]
        try:
            tree = fetcher(entry["repository"], entry["revision"], work, runner)
        except MeasureError as error:
            add(_fixture_row(entry, function, {}, [], "fetch_error", str(error)))
            continue
        includes = [str(tree / Path(case["path"]).parent), str(tree / "include")]
        includes = [item for item in includes if Path(item).is_dir()]
        try:
            count = counter(tree, function, includes=includes, defines=[], compiler=compiler, machine=case["machine"], domain=domain)
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
            add(_fixture_row(entry, function, {}, [], "count_error", f"{type(error).__name__}: {error}"))
            continue
        beliefs, mapped = map_beliefs(case, function, count)
        if not mapped:
            why = ("no belief was found among the callers" if not beliefs else
                   f"a belief on {', '.join(beliefs)} was found, and none of them is passed as a plain input of the harness")
            add(_fixture_row(entry, function, beliefs, [], "not_exercised", why))
            continue
        lines = [{"line": item["line"], "source": item["source"], "kind": "callers", "parameter": item["parameter"]} for item in mapped]
        try:
            gate = gater(folder, function, lines, out / entry["case"], cbmc=cbmc, timeout=timeout, compiler=compiler, memory_limit_mb=memory_limit_mb,
                         solver=solver, redraft=None)
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
            add(_fixture_row(entry, function, beliefs, mapped, "gate_error", f"{type(error).__name__}: {error}"))
            continue
        outcome = {"held_by_domain": "lost", "survives": "kept"}.get(gate["outcome"], gate["outcome"])
        add(_fixture_row(entry, function, beliefs, mapped, outcome, str(gate.get("note") or "")))
    _write_json(out / "fixtures.json", rows)
    return rows


# ----- cards -----

def _private_texts(path: Path | None) -> dict[str, str]:
    if path is None:
        return {}
    if not Path(path).is_file():
        raise MeasureError(f"the private file {path} is not a file")
    return {row["id"]: row["text"] for row in triage.load_corpus(path) if isinstance(row.get("id"), str) and isinstance(row.get("text"), str)}


def card_of(row: dict, text: str) -> dict:
    """The card the taste check reads about one past pull request: its fields, its private text, and no proof, callers or gate."""
    fields = row["card"]
    return {"id": row["id"], "origin": "pr", "project": row.get("project"), "date": row["created"], "twin_of": row.get("twin_of"),
            "title": fields.get("title", ""), "where": fields.get("where", ""), "input": fields.get("input", ""), "sender": fields.get("sender", ""),
            "wrong": fields.get("wrong", ""), "text": text, "evidence": CARD_EVIDENCE, "callers": "", "gate": ""}


def run_cards(*, corpus: Path, split_name: str, split_date: str, private: Path | None, record: Path, out: Path, student: str | None,
              student_name: str = "student", replay: bool = False, decode_factory=None) -> list[dict]:
    """The taste check over every pull request card of one side of the split date, with the nearest earlier cards as examples. No domain file."""
    if split_name not in scorecard.SPLITS:
        raise MeasureError(f"the split is train or test, not {split_name!r}")
    if decode_factory is None and not replay and not student:
        raise MeasureError("the cards need --student (the model server), or --replay to answer from the record")
    rows = triage.load_corpus(Path(corpus))
    texts = _private_texts(private)
    judged = [row for row in rows if row.get("label") in JUDGED and isinstance(row.get("created"), str)
              and (row["created"] < split_date) == (split_name == "train")]
    lacking = [row["id"] for row in judged if row["id"] not in texts]
    if lacking:
        where = f"the private file {private}" if private is not None else "no private file (none was given)"
        shown = ", ".join(lacking[:10]) + (", ..." if len(lacking) > 10 else "")
        print(f"taste_measure: {len(lacking)} of {len(judged)} cards have no text in {where}: {shown}", file=sys.stderr)
    recorder = Recorder(Path(record), student_name, replay=replay)
    decode = None
    done = []
    for row in judged:
        card = card_of(row, texts.get(row["id"], ""))
        if decode is None:
            decode = strict(decode_factory()) if decode_factory is not None else (replay_decode if replay else _decode_factory(student, student_name, False)())
        result = taste_check.check(card, taste_retrieve.nearest(card, rows, NEAREST), None, recorder, decode)
        done.append({"id": row["id"], "set": "pr", "split": split_name, "label": row["label"], "decision": result["decision"], "decided_by": "model",
                     "private_text": row["id"] in texts, "taste": result})
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in done), encoding="utf-8", newline="\n")
    return done


# ----- score -----

def _decided_by(row: dict) -> str:
    if row.get("rule"):
        return "rule"
    return "model" if row.get("taste") else "none"


def _reports(paths: list[Path], variant: str, plans: list[dict], split: str) -> list[dict]:
    """The scorecard rows of a set of triage reports, one report for each scan of the manifest, named SCAN-with|without[-model].json."""
    by_name = {plan["scan"]: plan for plan in plans}
    seen: dict[str, Path] = {}
    modelled: dict[Path, bool] = {}
    for path in paths:
        found = REPORT_NAME.fullmatch(Path(path).stem)
        if not found or found["variant"] != variant:
            raise MeasureError(f"{Path(path).name} is not named SCAN-{variant}.json or SCAN-{variant}-model.json")
        if found["scan"] not in by_name:
            raise MeasureError(f"{Path(path).name} names the scan {found['scan']}, which the manifest does not")
        if found["scan"] in seen:
            raise MeasureError(f"the scan {found['scan']} is given twice: {seen[found['scan']].name} and {Path(path).name}")
        seen[found["scan"]] = Path(path)
        modelled[Path(path)] = found["model"] is not None
    if len(set(modelled.values())) > 1:
        raise MeasureError(f"the {variant} reports are a mix of runs with the model ({', '.join(p.name for p, m in modelled.items() if m)}) and "
                           f"runs without it ({', '.join(p.name for p, m in modelled.items() if not m)}); give one kind")
    absent = [name for name in by_name if name not in seen]
    if paths and absent:
        raise MeasureError(f"no {variant} report for the scan {', '.join(absent)}")
    rows = []
    for name, path in seen.items():
        plan = by_name[name]
        for row in json.loads(Path(path).read_text(encoding="utf-8"))["rows"]:
            if row_failed(row):
                raise MeasureError(f"{Path(path).name}: the row {row.get('id')} failed or could not be checked ({row.get('model_error') or str(row.get('reason'))[:200]}), so it has "
                                   "no decision or an unchecked one and would be scored as if it were a real one; run that scan again")
            rows.append({"id": row["id"], "set": "scan", "split": "test" if plan["date"] >= split else "train", "label": plan["label"],
                         "decision": row["decision"], "decided_by": _decided_by(row)})
    return rows


def _fixture_rows(path: Path) -> tuple[list[dict], list[dict]]:
    fixtures = json.loads(Path(path).read_text(encoding="utf-8"))
    return fixtures, [{"id": f"fixture:{item['case']}", "set": "fixture", "split": "test", "label": "useful",
                       "decision": "hold" if item["outcome"] == "lost" else "show", "decided_by": "rule"} for item in fixtures]


def fixture_tally(outcomes: list[dict]) -> dict:
    """How many fixtures lost their counterexample, kept it, or were not exercised, and every other outcome by name."""
    names = [item["outcome"] for item in outcomes]
    other = {name: names.count(name) for name in dict.fromkeys(names) if name not in ("lost", "kept", "not_exercised")}
    return {"lost": names.count("lost"), "kept": names.count("kept"), "not_exercised": names.count("not_exercised"), "other": other}


def run_score(*, cards: list[Path], scans_without: list[Path], scans_with: list[Path], fixtures: Path, manifest: Path, out: Path) -> dict:
    """Join the card rows, the scan reports and the fixture outcomes into the scorecard and write it to `out`."""
    plans = load_manifest(manifest)
    split = plans["split"]
    card_rows, first_in = [], {}
    for path in cards:
        for row in triage.load_corpus(Path(path)) or []:
            if row.get("id") in first_in:
                raise MeasureError(f"the card {row.get('id')} appears twice: in {first_in[row['id']].name} and in {Path(path).name}")
            first_in[row.get("id")] = Path(path)
            card_rows.append(row)
    outcomes, fixture_rows = _fixture_rows(fixtures)
    wanted = [item["case"] for item in plans["fixtures"]]
    got = [item["case"] for item in outcomes]
    repeated = sorted({name for name in got if got.count(name) > 1})
    if repeated:
        raise MeasureError(f"{Path(fixtures).name} holds the case {', '.join(repeated)} more than once")
    if set(wanted) - set(got):
        raise MeasureError(f"{Path(fixtures).name} is missing the fixtures {', '.join(sorted(set(wanted) - set(got)))} of the manifest")
    if set(got) - set(wanted):
        raise MeasureError(f"{Path(fixtures).name} holds the cases {', '.join(sorted(set(got) - set(wanted)))}, which are not in the manifest")
    without = _reports(list(scans_without), "without", plans["scans"], split)
    with_domain = _reports(list(scans_with), "with", plans["scans"], split) if scans_with else None
    test_cards = [row for row in card_rows if row.get("set") == "pr" and row.get("split") == "test" and row.get("label") in scorecard.LABELS]
    result = {
        "format": SCORECARD_FORMAT, "split": split,
        "without_domain": {"label": "the scan rows with no domain file at all: caller counting, the gate and the rules",
                           "score": scorecard.score(card_rows + without + fixture_rows)},
        "with_domain": None if with_domain is None else {"label": "the scan rows with domain files written after the outcomes were known",
                                                         "score": scorecard.score(card_rows + with_domain + fixture_rows)},
        "fixtures": fixture_tally(outcomes),
        "fixture_outcomes": outcomes,
        "cards_without_private_text": scorecard.share(sum(1 for row in card_rows if row.get("private_text") is False),
                                                      sum(1 for row in card_rows if "private_text" in row)),
        "model_default": scorecard.model_default(card_rows + without),
        "model_default_basis": "the model's holds on the test pull request cards and on the scan rows with no domain file",
        "unknown_test_pr_cards": scorecard.share(sum(1 for row in test_cards if row["decision"] == "unknown"), len(test_cards)),
        "notes": [
            "Shown means show or unknown: an unknown row is shown to the person. weak_not_useful rows are counted apart and are never unused.",
            "The test split is thin on not-useful pull request cards, so a share of shown findings that went unused rests on a few rows: read the counts.",
            "The scan rows shaped the idea of caller counting, so they are not a clean held-out set.",
            "The scores with domain files are labelled as such because the domain files were written after the outcomes were known.",
            "The fixtures are a control and are never pooled with the test set. px4-wrap-bin is C++ and is left out of the eight.",
        ],
    }
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    return result


# ----- the command line -----

def _common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST, help="the manifest of scans and fixtures (default t/taste/measure.json)")


def _tools(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--cbmc", default="cbmc")
    parser.add_argument("--timeout", type=float, default=60.0, help="seconds for each stage of each gate")
    parser.add_argument("--memory-limit-mb", type=int, default=2048)
    parser.add_argument("--solver", choices=cases.SOLVERS, default="cadical")


def _model(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--student", default=None, help="the model server, host:port or a base URL")
    parser.add_argument("--student-name", default="student", help="the model's name, as the server knows it")
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS, help="the corpus of past findings (default t/taste/corpus.jsonl)")
    parser.add_argument("--record", type=Path, default=None, help="the file that keeps every model call")
    parser.add_argument("--replay", action="store_true", help="answer from the record only and never ask a model")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="taste_measure", description="Measure the domain gate and the taste filter, and write the scorecard.")
    sub = parser.add_subparsers(dest="command", required=True)
    scans = sub.add_parser("scans", help="triage each downloaded scan, with or without its domain file")
    _common(scans)
    _tools(scans)
    _model(scans)
    which = scans.add_mutually_exclusive_group(required=True)
    which.add_argument("--with-domain", action="store_true", help="give each scan its domain file; a missing file is an error")
    which.add_argument("--without-domain", action="store_true", help="give no domain file")
    scans.add_argument("--scans", type=Path, required=True, help="the folder holding the downloaded scans, each SCAN/out")
    scans.add_argument("--work", type=Path, default=DEFAULT_WORK, help="where the projects are fetched (default /root/taste-work, never inside the repository)")
    scans.add_argument("--domains", type=Path, default=DEFAULT_DOMAINS, help="the folder of SCAN.json domain files (default t/taste/domains)")
    scans.add_argument("--out", type=Path, required=True, help="where the reports and the gate's work go")
    scans.add_argument("--model", action="store_true", help="also run the taste check on the rows R4 shows (off by default)")
    scans.add_argument("--only", action="append", default=[], help="run only this scan; may be repeated")
    fixtures = sub.add_parser("fixtures", help="count callers for each merged fixture and check it again with the belief assumed")
    _common(fixtures)
    _tools(fixtures)
    fixtures.add_argument("--fixtures", type=Path, default=DEFAULT_FIXTURES, help="the fixture folders (default t/native_fixtures)")
    fixtures.add_argument("--work", type=Path, default=DEFAULT_WORK)
    fixtures.add_argument("--out", type=Path, required=True, help="where fixtures.json and the gate's work go")
    fixtures.add_argument("--compiler", default="gcc")
    fixtures.add_argument("--only", action="append", default=[], help="run only this case; may be repeated")
    cards = sub.add_parser("cards", help="the taste check over the pull request cards of one side of the split date")
    _common(cards)
    _model(cards)
    cards.add_argument("--split", choices=scorecard.SPLITS, required=True)
    cards.add_argument("--private", type=Path, default=None, help="the private bodies.jsonl of {id, text} from taste_corpus")
    cards.add_argument("--out", type=Path, required=True, help="the JSONL of judged cards")
    score = sub.add_parser("score", help="join the cards, the scans and the fixtures into the scorecard")
    _common(score)
    score.add_argument("--cards", type=Path, nargs="+", required=True, help="JSONL files from `cards`")
    score.add_argument("--scans-without", type=Path, nargs="+", required=True, help="triage reports of scans with no domain file")
    score.add_argument("--scans-with", type=Path, nargs="*", default=[], help="triage reports of scans with domain files")
    score.add_argument("--fixtures", type=Path, required=True, help="the fixtures.json from `fixtures`")
    score.add_argument("--out", type=Path, required=True, help="the scorecard JSON")
    return parser


def _say(text: str) -> None:
    sys.stdout.write(text + "\n")


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "score":
            result = run_score(cards=args.cards, scans_without=args.scans_without, scans_with=args.scans_with, fixtures=args.fixtures, manifest=args.manifest, out=args.out)
            pooled = result["without_domain"]["score"]["pooled_test"]
            _say(f"scorecard written to {args.out}: model default {result['model_default']}; pooled test, no domain files: "
                 f"{pooled['unused_among_shown']['count']} of {pooled['unused_among_shown']['of']} shown findings unused")
            return 0
        manifest = load_manifest(args.manifest)
        if args.command == "scans":
            done = run_scans(manifest, scans=args.scans, work=args.work, domains=args.domains, out=args.out, with_domain=args.with_domain, use_model=args.model,
                             student=args.student, student_name=args.student_name, corpus=args.corpus, record=args.record, replay=args.replay, only=args.only,
                             cbmc=args.cbmc, timeout=args.timeout, memory_limit_mb=args.memory_limit_mb, solver=args.solver)
            for item in done:
                counts = item["counts"]
                _say(f"{item['scan']} {item['variant']}{' with the model' if item['model'] else ''}: {counts['show']} shown, {counts['unknown']} unknown, "
                     f"{counts['hold']} held, {item['failed']} failed -> {item['report']}")
            failed = [f"{item['scan']} ({item['failed']})" for item in done if item["failed"]]
            if failed:
                print(f"taste_measure: rows failed or could not be checked: {', '.join(failed)}; the reports are written, but such a row has no decision "
                      "or an unchecked one and the score refuses it. Find the cause in the reasons and run that scan again.", file=sys.stderr)
                return 1
        elif args.command == "fixtures":
            for item in run_fixtures(manifest, fixtures=args.fixtures, work=args.work, out=args.out, cbmc=args.cbmc, timeout=args.timeout, compiler=args.compiler,
                                     memory_limit_mb=args.memory_limit_mb, solver=args.solver, only=args.only):
                _say(f"{item['case']} ({item['function']}): {item['outcome']}: {item['note']}")
        else:
            record = args.record or args.out.with_name(f"{args.out.stem}-calls.jsonl")
            rows = run_cards(corpus=args.corpus, split_name=args.split, split_date=manifest["split"], private=args.private, record=record, out=args.out,
                             student=args.student, student_name=args.student_name, replay=args.replay)
            counts = {name: sum(1 for row in rows if row["decision"] == name) for name in scorecard.DECISIONS}
            _say(f"{len(rows)} cards of the {args.split} split: {counts['show']} shown, {counts['unknown']} unknown, {counts['hold']} held -> {args.out}")
    except (MeasureError, OSError, ValueError, LookupError) as error:
        print(f"taste_measure: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
