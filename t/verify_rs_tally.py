#!/usr/bin/env python3
"""t/verify_rs_tally.py -- the tables under a measured run of t/verify_rs.py, counted from the run's own folder.

    python3 t/verify_rs_tally.py RUN [--against OTHER]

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
columns where it ended in RUN. The two must list the same functions in the same order.

The parse refusals are grouped by what the parser said (PARSE_KINDS, each a pattern over the refusal's reason). A
reason no pattern names is `other`.

The count stops, with the reason, on a folder that does not add up: a list that is missing, a function listed twice
or given two exit codes, an exit code for a function that was not asked, two functions whose records would have one
name, a refusal at a stage verify_py.STAGES does not have."""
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
    questions are those of the functions that ended `MATCH` or `NO MATCH SHOWN`."""
    without = [r for r in rows if r["end"] == NO_MATCH]
    refusals, asked = Counter(), Counter(answers=0, specifications=0, bodies=0)
    for r in rows:
        if r["end"] in COUNTED:
            refusals.update(s["stage"] for s in r["record"].get("stages", []))
            for kind in ("answers", "specifications", "bodies"):
                asked[kind] += r["record"].get(f"{kind} asked") or 0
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


def compare(here: list[dict], there: list[dict]) -> dict:
    """Two runs over the same functions, function by function. `cross` counts (where it ended there, where it ended
    here); a twin only one run shows carries where the other run stopped. A function with no refusal on record
    (`none`) is not past the examples."""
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
            "neither past the examples": sum(1 for _file, _fn, m, o in pairs if m in early and o in early)}


def parse_kinds(rows: list[dict]) -> list[tuple[str, int]]:
    """The parse refusals of every candidate of the counted functions by PARSE_KINDS, then `other` (no pattern names
    it) and `all`."""
    reasons = [str(s.get("reason", "")) for r in rows if r["end"] in COUNTED
               for s in r["record"].get("stages", []) if s["stage"] == "parse"]
    named = sum(1 for reason in reasons if any(re.search(pattern, reason) for _label, pattern in PARSE_KINDS))
    return ([(label, sum(1 for reason in reasons if re.search(pattern, reason))) for label, pattern in PARSE_KINDS]
            + [("other", len(reasons) - named), ("all", len(reasons))])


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
            f"{a['bodies']:,} bodies)", ""]
    out += _table("parse refusals, by what the parser said", "refusals", parse_kinds(rows))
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
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run", type=Path, help="the run's folder: functions.txt, exits.txt and out/")
    ap.add_argument("--against", type=Path, metavar="OTHER", help="a second run over the same functions, read beside this one")
    a = ap.parse_args(argv)
    against = read(a.against) if a.against else None
    print(render(read(a.run), against, (a.run.name, a.against.name if a.against else "")))
    return 0


if __name__ == "__main__":                                      # pragma: no cover
    raise SystemExit(main())
