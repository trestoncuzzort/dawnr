#!/usr/bin/env python3
"""t/verify_rs_tally.py -- the tables under a measured run of t/verify_rs.py, counted from the run's own folder.

    python3 t/verify_rs_tally.py RUN [--against OTHER] [--without-asking-again]

RUN is the folder the registered command leaves (t/PREDICT-2026-12-12-rust-verify-posing.md):

  functions.txt   a file and a function a line: the functions asked, in order
  exits.txt       a file, a function and the exit code of its `verify_rs.py` a line
  out/NAME.json   the record `verify_rs.py --json` wrote for the function; NAME is the file with `/` written `_`, two
                  underscores and the function
  out/NAME.txt    what that `verify_rs.py` printed, errors included

A function ends in `MATCH` (exit 0 and a twin on record) or `NO MATCH SHOWN` (exit 1 and a record without one). Any
other end is named and counted, never dropped: `stopped by the time limit` (exit 124, what `timeout` gives), `exit
N`, `not run` (no line in exits.txt), an exit code its own record contradicts, and exit 1 with no record. That last
one is two things, because verify_rs.py writes its record only after the model was asked: `refused before the model
was asked` when out/NAME.txt has a line that starts `verify:` and no traceback, which is how verify_rs.py refuses,
and `exit 1 with no record` otherwise (a crash, or an output that was not kept).

Only the records of functions that ended `MATCH` or `NO MATCH SHOWN` are counted in the tables; a record beside
another end is counted in one line of its own. A `NO MATCH SHOWN` function is counted at the furthest stage any of
its candidates reached, in verify_py.STAGES order: `stopped at`, as t/verify_panel.py counts it for a Python panel,
and `none` when its record has no refusal. "At the prover" is such a function with a refusal at the `prover` stage:
a candidate that passed every other check and was not proved. The refusals table counts every candidate of every
counted function, the ones with a twin included.

With --against OTHER the two runs are read function by function. Rows are where a function ended in OTHER and
columns where it ended in RUN. The two must list the same functions in the same order. A last line is of the first
whole answer, which verify asks for at temperature 0 with one seed (t/verify_py.py), so with the same examples it is
one request in both runs. A refusal up to the examples is settled by the reply alone (the parser, the well-formed
check, the examples run under a step budget), so such a refusal in one run beside another end in the other means two
different replies; two different ends after the examples can be one reply judged twice.

The parse refusals are grouped by what the parser said (PARSE_KINDS, each a pattern over the refusal's reason). A
reason no pattern names is `other`.

One table is of the first replies of the functions with no twin, by kind (a whole answer, a specification, a body):
how many the parser and the well-formed check refused, how many got past both, and how many of those an example then
refused. Its last column is, for the replies those two checks refused, the share of the other first replies of the
kind for the same function that got past both: what one more reply to the same question could be expected to do.

A run made with `--ask-again N` (t/ask_again.py) is two counts in one folder. `verify` asks again only when both of
its routes have shown nothing, and marks in the record everything that came of it, so each record also says how the
function would have ended had nothing been asked again (`without`). The tables above are then of the run as it ran,
but for the table of first replies, which is of the replies before anything was asked again. A last part gives both
counts side by side, the replies there were to ask about, and what came of each question by the kind of reply and the
try: `taken` is a reply its question's own cheap gate took (the parser alone for a specification; the parser, the
well-formed check and the examples for a whole answer or a body), `already tried` one it took that is a program tried
before. Under them, the share of corrections that got past the parser and the well-formed check stands beside the
share of other first replies that did. With --without-asking-again the whole run is counted as it would stand
without, which is how it is read beside an earlier run.

The count stops, with the reason, on a folder that does not add up: a list that is missing, a function listed twice
or given two exit codes, an exit code for a function that was not asked, two functions whose records would have one
name, a refusal at a stage verify_py.STAGES does not have, records that do not agree about asking again."""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import verify_py                                                # noqa: E402

STAGES = verify_py.STAGES
MATCH, NO_MATCH = "MATCH", "NO MATCH SHOWN"
COUNTED = (MATCH, NO_MATCH)
TIME_LIMIT = 124                                                # what timeout(1) exits with when it stops a command
PARSE_KINDS = (
    ("a specification function or a gate line where the task or the end is expected",
     r"expected '(task|eof)', found '(spec|gate)'"),
    ("a quantifier, an if or a var where an expression must start", r"'(forall|exists|if|var)' does not start an expression"),
    ("ends early, or leaves a block or a text open", r"end of input|unterminated"),
    ("a datatype", r"found 'datatype'"),
    ("the name t", r"expected 'id', found 't'"),
    ("the character ^ or &", r"unexpected character '[\^&]'"),
)


def _lines(path: Path) -> list[str]:
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _refused(said: str | None) -> bool:
    """The command's own refusal: a line that starts `verify:`, and no traceback."""
    return bool(said) and "Traceback (most recent call last)" not in said and any(
        line.startswith("verify:") for line in said.splitlines())


def _end(code: int | None, record: dict | None, said: str | None = None) -> str:
    if code is None:
        return "not run"
    if code == TIME_LIMIT:
        return "stopped by the time limit"
    if code not in (0, 1):
        return f"exit {code}"
    if record is None:
        return "exit 0 with no record" if code == 0 else "refused before the model was asked" if _refused(said) \
            else "exit 1 with no record"
    if code == 0:
        return MATCH if record.get("shown") else "exit 0 with no twin on record"
    return "exit 1 with a twin on record" if record.get("shown") else NO_MATCH


def _stopped_at(record: dict) -> str:
    stages = [s["stage"] for s in record.get("stages", [])]
    return max(stages, key=STAGES.index) if stages else "none"


def read(root: Path) -> list[dict]:
    """One row per function of functions.txt, in its order: the file, the function, its exit code, its record, how it
    ended, and for a `NO MATCH SHOWN` the stage it stopped at. SystemExit on a folder that does not add up."""
    root = Path(root)
    for name in ("functions.txt", "exits.txt"):
        if not (root / name).exists():
            raise SystemExit(f"verify_rs_tally: no {name} in {root}")
    asked = [tuple(line.rsplit(None, 1)) for line in _lines(root / "functions.txt")]
    exits: dict[tuple[str, str], int] = {}
    for line in _lines(root / "exits.txt"):
        file, fn, code = line.rsplit(None, 2)
        if (file, fn) in exits:
            raise SystemExit(f"verify_rs_tally: {root / 'exits.txt'} names {file} {fn} twice; which run is counted?")
        if (file, fn) not in asked:
            raise SystemExit(f"verify_rs_tally: {root / 'exits.txt'} has an exit code for {file} {fn}, "
                             "which functions.txt does not list")
        exits[(file, fn)] = int(code)
    rows, stems = [], {}
    for file, fn in asked:
        stem = file.replace("/", "_") + "__" + fn
        if stems.get(stem) == (file, fn):
            raise SystemExit(f"verify_rs_tally: {root / 'functions.txt'} lists {file} {fn} twice")
        if stem in stems:
            raise SystemExit(f"verify_rs_tally: {' '.join(stems[stem])} and {file} {fn} would have the same record, "
                             f"out/{stem}.json; whose is it?")
        stems[stem] = (file, fn)
        path, output = root / "out" / (stem + ".json"), root / "out" / (stem + ".txt")
        record = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
        for s in (record or {}).get("stages", []):
            if s["stage"] not in STAGES:
                raise SystemExit(f"verify_rs_tally: the record of {file} {fn} has a refusal at the stage {s['stage']!r}, "
                                 "which verify_py.STAGES does not have; it would be counted in one table and not in another")
        said = output.read_text(encoding="utf-8", errors="replace") if output.exists() else None
        end = _end(exits.get((file, fn)), record, said)
        rows.append({"file": file, "fn": fn, "exit": exits.get((file, fn)), "record": record, "end": end,
                     "stopped at": _stopped_at(record) if end == NO_MATCH else None})
    return rows


def _in_order(counts: Counter) -> dict:
    return {k: counts[k] for k in sorted(counts, key=lambda k: STAGES.index(k) if k in STAGES else len(STAGES))}


def tally(rows: list[dict]) -> dict:
    """The counts the result tables give: how the functions ended, where those with no twin stopped, every
    candidate's refusal by stage, the questions asked, and each twin with what it was held to. The refusals and the
    questions are those of the functions that ended `MATCH` or `NO MATCH SHOWN`; `asked` has `again`, the
    questions asked again, for a run made with --ask-again."""
    without = [r for r in rows if r["end"] == NO_MATCH]
    refusals, asked = Counter(), Counter(answers=0, specifications=0, bodies=0)
    for r in rows:
        if r["end"] in COUNTED:
            refusals.update(s["stage"] for s in r["record"].get("stages", []))
            for kind in ("answers", "specifications", "bodies"):
                asked[kind] += r["record"].get(f"{kind} asked") or 0
            if "asked again" in r["record"]:
                asked["again"] += r["record"]["asked again"]["questions"]
    twins = [{"file": r["file"], "fn": r["fn"], "route": r["record"].get("route"),
              "proved by": r["record"]["shown"].get("proved by"),
              "same as the function on": r["record"]["shown"].get("same as yours on"),
              "set aside": r["record"]["shown"].get("set aside")} for r in rows if r["end"] == MATCH]
    return {"functions": len(rows), "ends": dict(Counter(r["end"] for r in rows)),
            "stopped at": _in_order(Counter(r["stopped at"] for r in without)), "without a twin": len(without),
            "at the prover": sum(1 for r in without if any(s["stage"] == "prover" for s in r["record"].get("stages", []))),
            "refusals": _in_order(refusals), "asked": dict(asked, all=sum(asked.values())), "twins": twins,
            "records not counted": sum(1 for r in rows if r["record"] is not None and r["end"] not in COUNTED)}


def _place(row: dict) -> str:
    """Where a function ended, for a comparison: a twin, the stage it stopped at, or its other end."""
    return row["stopped at"] if row["end"] == NO_MATCH else row["end"]


def _rank(place: str) -> int:
    return len(STAGES) if place == MATCH else STAGES.index(place) if place in STAGES else -1


def _first_answer(record: dict) -> tuple[str, str] | None:
    """What became of the first whole answer before anything was asked again: the stage and the reason of its
    refusal, None when it has none on record. What came of asking again about it has another source (`answer 1,
    asked again`)."""
    for s in record.get("stages", []):
        if s.get("source") == "answer 1":
            return s["stage"], str(s.get("reason", ""))
    return None


def _first_answers(here: list[dict], there: list[dict]) -> dict:
    """The first whole answer of each function both runs asked for with the same examples: how often it ended the
    same way, how often the two replies differ for certain, and how often the ends differ only after the examples."""
    settled = STAGES[STAGES.index("reply"):STAGES.index("examples") + 1]
    out = {"one request": 0, "same end": 0, "two replies": 0, "another end later": 0}
    for r, o in zip(here, there):
        mine, other = r["record"], o["record"]
        if not (mine and other and mine.get("answers asked") and other.get("answers asked")
                and mine.get("tests") == other.get("tests")):
            continue
        a, b = _first_answer(mine), _first_answer(other)
        out["one request"] += 1
        out["same end" if a == b else "two replies" if any(x and x[0] in settled for x in (a, b)) else "another end later"] += 1
    return out


def compare(here: list[dict], there: list[dict]) -> dict:
    """Two runs over the same functions, function by function. `cross` counts (where it ended there, where it ended
    here); a twin only one run shows carries where the other run stopped. A function with no refusal on record
    (`none`) is not past the examples. `first answer` is what became of the first whole answer in both
    (_first_answers)."""
    if [(r["file"], r["fn"]) for r in here] != [(r["file"], r["fn"]) for r in there]:
        raise SystemExit("verify_rs_tally: the two runs are not the same functions in the same order, so they are not compared")
    pairs = [(r["file"], r["fn"], _place(r), _place(o)) for r, o in zip(here, there)]
    early = STAGES[:STAGES.index("examples") + 1] + ("none",)
    return {"cross": Counter((o, m) for _file, _fn, m, o in pairs),
            "both": [(file, fn) for file, fn, m, o in pairs if m == MATCH and o == MATCH],
            "only here": [(file, fn, o) for file, fn, m, o in pairs if m == MATCH and o != MATCH],
            "only there": [(file, fn, m) for file, fn, m, o in pairs if m != MATCH and o == MATCH],
            "further here": sum(1 for _file, _fn, m, o in pairs if _rank(m) > _rank(o)),
            "further there": sum(1 for _file, _fn, m, o in pairs if _rank(m) < _rank(o)),
            "same": sum(1 for _file, _fn, m, o in pairs if _rank(m) == _rank(o)),
            "neither past the examples": sum(1 for _file, _fn, m, o in pairs if m in early and o in early),
            "first answer": _first_answers(here, there)}


def parse_kinds(rows: list[dict]) -> list[tuple[str, int]]:
    """The parse refusals of every candidate of the counted functions by PARSE_KINDS, then `other` (no pattern names
    it) and `all`."""
    reasons = [str(s.get("reason", "")) for r in rows if r["end"] in COUNTED
               for s in r["record"].get("stages", []) if s["stage"] == "parse"]
    named = sum(1 for reason in reasons if any(re.search(pattern, reason) for _label, pattern in PARSE_KINDS))
    return ([(label, sum(1 for reason in reasons if re.search(pattern, reason))) for label, pattern in PARSE_KINDS]
            + [("other", len(reasons) - named), ("all", len(reasons))])


KINDS = (("answer", "whole answers"), ("specification", "specifications"), ("body", "bodies"))
OUTCOMES = (("taken", "taken"), ("already tried", "already tried"), ("parse", "the parser"),
            ("well formed", "the well-formed check"), ("examples", "the examples"), ("reply", "no task"),
            ("same", "the same task"))
FORM = ("parse", "well formed")         # the two checks that read a reply and run nothing (t/ask_again.py STAGES)
# what came of a question when its correction got past both: the cheap gate of a whole answer or a body goes on to
# the examples, a specification's ends at the parser
PAST = {"answer": ("taken", "already tried", "examples"), "body": ("taken", "already tried", "examples"),
        "specification": ("taken",)}


def _reply_kind(stage: dict) -> str:
    """The kind of reply a refusal on record is about."""
    if stage["route"] == "answers":
        return "answer"
    return "body" if ", body " in stage["source"] else "specification"


def _share(x: float | None) -> str:
    return "-" if x is None else f"{x:.1%}"


def first_replies(rows: list[dict]) -> dict:
    """The first replies of the functions that ended `NO MATCH SHOWN`, by kind: {kind: {"asked", "no task", "parse",
    "well formed": refused there, "past": the replies both of those checks took, "examples": those of them an
    example then refused, "others"}}. `others` is, over the replies the parser or the well-formed check refused, the
    share of the other first replies of the kind for the same function that got past both, or None when no such
    reply has another to be held against. Give it `without(rows)` for a run made with --ask-again."""
    asked_key = {"answer": "answers asked", "specification": "specifications asked", "body": "bodies asked"}
    out = {kind: {"asked": 0, "no task": 0, "parse": 0, "well formed": 0, "past": 0, "examples": 0} for kind, _label in KINDS}
    held = {kind: [0.0, 0] for kind, _label in KINDS}
    for r in rows:
        if r["end"] != NO_MATCH:
            continue
        stages = Counter((_reply_kind(s), s["stage"]) for s in r["record"].get("stages", []))
        for kind, _label in KINDS:
            asked = r["record"].get(asked_key[kind]) or 0
            refused = stages[(kind, "parse")] + stages[(kind, "well formed")]
            past = asked - refused - stages[(kind, "reply")]
            for key, n in (("asked", asked), ("no task", stages[(kind, "reply")]), ("parse", stages[(kind, "parse")]),
                           ("well formed", stages[(kind, "well formed")]), ("past", past), ("examples", stages[(kind, "examples")])):
                out[kind][key] += n
            if refused and asked > 1:
                held[kind][0] += refused * past / (asked - 1)
                held[kind][1] += refused
    for kind, _label in KINDS:
        out[kind]["others"] = held[kind][0] / held[kind][1] if held[kind][1] else None
    return out


def without(rows: list[dict]) -> list[dict]:
    """The rows of a run made with --ask-again as they would stand had nothing been asked again: each record without
    what is marked `again` in it, without the first bodies that came of asking, and without a twin that did. A row
    whose record does not speak of asking again is returned as it is."""
    out = []
    for r in rows:
        record = r["record"]
        if record is None or "asked again" not in record:
            out.append(r)
            continue
        asked = record["asked again"]
        plain = {key: value for key, value in record.items() if key != "asked again"}
        stages = record.get("stages", [])
        if "refused" in record:
            if len(record["refused"]) != len(stages):
                raise SystemExit(f"verify_rs_tally: the record of {r['file']} {r['fn']} has {len(record['refused'])} refusal "
                                 f"lines and {len(stages)} refusals with a stage; which came of asking again?")
            plain["refused"] = [line for line, s in zip(record["refused"], stages) if "again" not in s]
        for key in ("stages", "candidates", "specifications"):
            if key in record:
                plain[key] = [x for x in record[key] if "again" not in x]
        if "bodies asked" in record:
            plain["bodies asked"] = record["bodies asked"] - asked["bodies asked"]
        if asked["shown"]:
            plain.update(shown=None, why=asked.get("without"))
            plain.pop("route", None)
        end = r["end"] if r["end"] not in COUNTED else MATCH if plain.get("shown") else NO_MATCH
        out.append(dict(r, record=plain, end=end, exit=1 if (r["end"], end) == (MATCH, NO_MATCH) else r["exit"],
                        **{"stopped at": _stopped_at(plain) if end == NO_MATCH else None}))
    return out


def asked_again(rows: list[dict]) -> dict | None:
    """What a run made with --ask-again asked again and what came of it, over the functions that ended `MATCH` or
    `NO MATCH SHOWN`; None for a run made without. `replies` counts the replies there were to ask about by (kind,
    the stage that refused them), `tries` what came of each question by (kind, try, outcome), `won` the functions
    whose twin came of asking, each with the candidate shown and how often the model was asked on the way to it."""
    counted = [r for r in rows if r["end"] in COUNTED]
    have = [r for r in counted if "asked again" in r["record"]]
    if not have:
        return None
    if len(have) != len(counted):
        raise SystemExit(f"verify_rs_tally: {len(have)} of the {len(counted)} records were written with --ask-again "
                         "and the others without; they are not one run")
    rounds = sorted({r["record"]["asked again"]["rounds"] for r in have})
    if len(rounds) != 1:
        raise SystemExit(f"verify_rs_tally: the records were written with different limits for --ask-again "
                         f"({', '.join(map(str, rounds))}); they are not one run")
    replies, tries, questions, bodies, won = Counter(), Counter(), 0, 0, []
    for r in have:
        asked = r["record"]["asked again"]
        listed = sum(len(c["then"]) for c in asked["chains"])
        if listed != asked["questions"]:
            raise SystemExit(f"verify_rs_tally: the record of {r['file']} {r['fn']} says the model was asked again "
                             f"{asked['questions']} times and lists {listed}")
        questions += asked["questions"]
        bodies += asked["bodies asked"]
        for c in asked["chains"]:
            replies[(c["kind"], c["first"])] += 1
            tries.update((c["kind"], n, outcome) for n, outcome in enumerate(c["then"], 1))
        if asked["shown"]:
            won.append((r["file"], r["fn"], asked.get("source"), asked.get("again")))
    return {"rounds": rounds[0], "functions": len(have), "asked about": sum(1 for r in have if r["record"]["asked again"]["chains"]),
            "questions": questions, "bodies asked": bodies, "replies": dict(replies), "tries": dict(tries), "won": won}


def _asked_part(rows: list[dict], a: dict, first: dict) -> list[str]:
    """The last part of the tables of a run made with --ask-again: both counts, the replies, each question, and how
    often a correction got past the parser and the well-formed check beside how often another first reply did
    (`first`, from `first_replies`)."""
    with_it, plain_rows = tally(rows), without(rows)
    plain = tally(plain_rows)
    stopped = {(r["file"], r["fn"]): r["stopped at"] for r in plain_rows}
    out = [f"Asked again, at most {a['rounds']} time{'' if a['rounds'] == 1 else 's'} a reply, only where nothing had been shown.", "",
           f"| | `{MATCH}` | `{NO_MATCH}` |", "|---|---:|---:|",
           f"| without asking again | {plain['ends'].get(MATCH, 0)} | {plain['ends'].get(NO_MATCH, 0)} |",
           f"| with asking again | {with_it['ends'].get(MATCH, 0)} | {with_it['ends'].get(NO_MATCH, 0)} |", "",
           "| replies there were to ask about | " + " | ".join(label for _kind, label in KINDS) + " | all |",
           "|---|" + "---:|" * (len(KINDS) + 1)]
    for stage, label in (("parse", "refused by the parser"), ("well formed", "refused by the well-formed check")):
        cells = [a["replies"].get((kind, stage), 0) for kind, _label in KINDS]
        out.append(f"| {label} | " + " | ".join(map(str, cells)) + f" | {sum(cells)} |")
    out += ["", "| what came of each question | questions | " + " | ".join(label for _o, label in OUTCOMES) + " | other |",
            "|---|" + "---:|" * (len(OUTCOMES) + 2)]

    def line(label: str, counts: Counter) -> str:
        cells = [counts[outcome] for outcome, _label in OUTCOMES]
        return f"| {label} | {sum(counts.values())} | " + " | ".join(map(str, cells)) + f" | {sum(counts.values()) - sum(cells)} |"
    every = Counter()
    for kind, label in KINDS:
        for n in sorted({n for k, n, _outcome in a["tries"] if k == kind}):
            counts = Counter({outcome: count for (k, m, outcome), count in a["tries"].items() if k == kind and m == n})
            every.update(counts)
            out.append(line(f"{label}, try {n}", counts))
    out += [line("all", every), "", "| past the parser and the well-formed check | " + " | ".join(label for _kind, label in KINDS) + " |",
            "|---|" + "---:|" * len(KINDS)]

    def past(tries) -> list[str]:
        cells = []
        for kind, _label in KINDS:
            asked = sum(count for (k, n, _outcome), count in a["tries"].items() if k == kind and n == 1)
            got = sum(count for (k, n, outcome), count in a["tries"].items() if k == kind and tries(n) and outcome in PAST[kind])
            cells.append(f"{got} of {asked} ({got / asked:.1%})" if asked else "-")
        return cells
    out += ["| the first correction | " + " | ".join(past(lambda n: n == 1)) + " |",
            "| a correction at any try | " + " | ".join(past(lambda n: True)) + " |",
            "| another first reply for the same function | " + " | ".join(_share(first[kind]["others"]) for kind, _label in KINDS) + " |",
            ""]

    def of(part: int, whole: int) -> str:
        return f"{part} of {whole} ({part / whole:.1%})" if whole else "-"
    got = {n == 1: sum(count for (kind, m, outcome), count in a["tries"].items() if (m == 1) == (n == 1) and outcome in PAST[kind])
           for n in (1, 2)}
    answers = Counter()
    for (kind, _n, outcome), count in a["tries"].items():
        if kind == "answer" and outcome in PAST["answer"]:
            answers[outcome] += count
    out += [f"of the corrections that got past both checks, on the first try: {of(got[True], got[True] + got[False])}",
            "of the corrected whole answers that got past both checks, refused by an example: "
            f"{of(answers['examples'], sum(answers.values()))}",
            "",
            f"questions asked again: {a['questions']:,}, in {a['asked about']} of the {plain['without a twin']} functions with "
            f"no twin before; first bodies asked for specifications that came of it: {a['bodies asked']:,}",
            f"a twin only with asking again: {len(a['won'])}"
            + "".join(f"\n  {file} {fn} ({source}; without it, stopped at {stopped[(file, fn)]})" for file, fn, source, _n in a["won"]),
            ""]
    return out


def _table(first: str, second: str, rows) -> list[str]:
    return [f"| {first} | {second} |", "|---|---:|"] + [f"| {k} | {v:,} |" for k, v in rows] + [""]


def _places(rows: list[dict]) -> list[str]:
    return sorted({_place(r) for r in rows}, key=lambda p: (_rank(p) < 0, _rank(p), p))


def render(rows: list[dict], against: list[dict] | None = None, names: tuple[str, str] = ("this run", "the other run")) -> str:
    t = tally(rows)
    others = [f"{n} {end}" for end, n in t["ends"].items() if end not in COUNTED]
    out = [f"{t['functions']} functions; " + ", ".join([f"{t['ends'].get(MATCH, 0)} {MATCH}",
                                                       f"{t['ends'].get(NO_MATCH, 0)} {NO_MATCH}"] + others), ""]
    if t["records not counted"] == 1:
        out += ["1 record of a function that ended another way is not counted below", ""]
    elif t["records not counted"]:
        out += [f"{t['records not counted']} records of functions that ended another way are not counted below", ""]
    out += _table(f"furthest stage of a function that ended `{NO_MATCH}`", "functions",
                  list(t["stopped at"].items()) + [("all", t["without a twin"])])
    share = f" ({t['at the prover'] / t['without a twin']:.0%})" if t["without a twin"] else ""
    out += [f"{t['at the prover']} of the {t['without a twin']} `{NO_MATCH}` have a refusal at the `prover` stage{share}", ""]
    out += ["| `MATCH` | route | provers that proved it | same as the function on | inputs set aside |",
            "|---|---|---:|---:|---:|"]
    out += [f"| `{w['file']}` `{w['fn']}` | {w['route']} | {w['proved by']} | {w['same as the function on']} | {w['set aside']} |"
            for w in t["twins"]] + [""]
    out += _table("refusals, by stage (every candidate)", "refusals",
                  list(t["refusals"].items()) + [("all", sum(t["refusals"].values()))])
    a = t["asked"]
    out += [f"questions asked: {a['all']:,} ({a['answers']:,} whole answers, {a['specifications']:,} specifications, "
            f"{a['bodies']:,} bodies" + (f", {a['again']:,} asked again" if "again" in a else "") + ")", ""]
    out += _table("parse refusals, by what the parser said", "refusals", parse_kinds(rows))
    asked = asked_again(rows)
    first = first_replies(without(rows))
    out += ["| first replies of the functions with no `MATCH` | asked | no task | refused by the parser | "
            "refused by the well-formed check | past both | of these, refused by an example | "
            "of the others for the same function, past both |", "|---|" + "---:|" * 7]
    out += [f"| {label} | " + " | ".join(str(first[kind][key]) for key in ("asked", "no task", "parse", "well formed", "past", "examples"))
            + f" | {_share(first[kind]['others'])} |" for kind, label in KINDS] + [""]
    if asked is not None:
        out += _asked_part(rows, asked, first)
    if against is not None:
        c = compare(rows, against)
        columns, lines = _places(rows), _places(against)
        out += [f"Rows are where a function ended in {names[1]}, columns where it ended in {names[0]}.", "",
                f"| {names[1]} \\ {names[0]} | " + " | ".join(columns) + " | all |", "|---|" + "---:|" * (len(columns) + 1)]
        for line in lines:
            cells = [c["cross"][(line, column)] for column in columns]
            out.append(f"| {line} | " + " | ".join(str(n) for n in cells) + f" | {sum(cells)} |")
        totals = [sum(c["cross"][(line, column)] for line in lines) for column in columns]
        out += ["| all | " + " | ".join(str(n) for n in totals) + f" | {sum(totals)} |", ""]
        out += [f"a twin in both: {len(c['both'])}" + "".join(f"\n  {file} {fn}" for file, fn in c["both"]),
                f"a twin here only: {len(c['only here'])}"
                + "".join(f"\n  {file} {fn} (there: {where})" for file, fn, where in c["only here"]),
                f"a twin there only: {len(c['only there'])}"
                + "".join(f"\n  {file} {fn} (here: {where})" for file, fn, where in c["only there"]),
                f"further here on {c['further here']}, further there on {c['further there']}, "
                f"the same stage on {c['same']}",
                f"neither got past the examples on {c['neither past the examples']}", ""]
        f = c["first answer"]
        out += [f"the first whole answer, one request in both runs (temperature 0, one seed, the same examples) for "
                f"{f['one request']} functions: the same end on {f['same end']}, two different replies on {f['two replies']}, "
                f"another end after the examples on {f['another end later']}", ""]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run", type=Path, help="the run's folder: functions.txt, exits.txt and out/")
    ap.add_argument("--against", type=Path, metavar="OTHER", help="a second run over the same functions, read beside this one")
    ap.add_argument("--without-asking-again", action="store_true",
                    help="count a run made with --ask-again as it would stand had nothing been asked again")
    a = ap.parse_args(argv)
    against = read(a.against) if a.against else None
    rows = without(read(a.run)) if a.without_asking_again else read(a.run)
    print(render(rows, against, (a.run.name, a.against.name if a.against else "")))
    return 0


if __name__ == "__main__":                                      # pragma: no cover
    raise SystemExit(main())
