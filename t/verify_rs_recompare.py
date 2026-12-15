#!/usr/bin/env python3
"""t/verify_rs_recompare.py -- hold the twins that kept runs showed against their Rust functions again.

    python3 t/verify_rs_recompare.py --src COLLECTION/src RUN_FOLDER [RUN_FOLDER ...] [--json OUT.jsonl]
    python3 t/verify_rs_recompare.py --read OUT.jsonl

A run folder is one of release/evidence/verify-rs-run-*: `functions.txt` (a file of the collection and a function a
line) and `out/NAME.json`, the record `dawnr verify --json` wrote for each. For every record whose `shown` holds a
program, the function is read and compiled as `dawnr verify FILE.rs` does, with the record's examples, and the
program is compared with it by the comparison as the code stands now (verify_py._compared). No model is asked and no
prover runs: the proof is of the program against its specification and does not depend on the inputs compared.

A line is printed for each twin: the run, the record, what the comparison says now beside what the record says
(compared inputs, inputs set aside), and the program's answer at the first input the function answers differently.
Exit code 0 when every twin agrees again, 1 when one is refused or the comparison abstains on one, 2 when one was
not compared at all (its function is not read, does not compile, or fails an example of the record).

`--read` runs nothing. It prints the lines of a kept `--json` file as the run printed them, then two lines that sum
them up apart: the twins whose comparison was given text inputs (their function takes a text; t/text_seeds.py) and
the others. Its exit code is the one the run ended with.

The functions of a collection are other people's code: this runs them only as t/rust_sandbox.py does."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import rust_read                                                # noqa: E402
import rust_sandbox                                             # noqa: E402
import rust_subject                                             # noqa: E402
import surface                                                  # noqa: E402
import verify_py                                                # noqa: E402


def twins(run: Path) -> list[dict]:
    """The shown twins of a run folder, in the order of its functions.txt: the record's name, the file and the
    function, the program, the examples, and the counts the record gives."""
    out = []
    for line in (run / "functions.txt").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        file, fn = line.split()
        name = f"{file.replace('/', '_')}__{fn}"
        record = json.loads((run / "out" / f"{name}.json").read_text(encoding="utf-8"))
        shown = record.get("shown") or {}
        if shown.get("program"):
            out.append({"run": run.name, "name": name, "file": file, "fn": fn, "program": shown["program"],
                        "tests": record["tests"],
                        "then": {"inputs": shown.get("same as yours on"), "set aside": shown.get("set aside")}})
    return out


def recompare(twin: dict, src: Path, edition: str = "2021") -> dict:
    """What the comparison says of a twin now: `agrees`, `inputs`, `set aside`, `seeding`, and `first` and `why` when
    it does not agree; or {"error": why} when the function was not compared at all."""
    try:
        function = rust_read.read_function((src / twin["file"]).read_text(encoding="utf-8"), twin["fn"])
        with rust_subject.RustSubject(function, edition) as subject:
            entry, _ = verify_py.entry_for(function, twin["tests"], subject=subject)
            same = verify_py._compared(surface.parse(twin["program"]), function["code"], entry["fn"],
                                       entry["rec"]["test_list"], entry, subject)
    except (OSError, rust_read.Refused, verify_py.Refused, rust_sandbox.LoadError, RuntimeError) as why:
        return {"error": f"{type(why).__name__}: {why}"}
    return {key: same[key] for key in ("agrees", "abstained", "inputs", "set aside", "first", "why", "seeding") if key in same}


def said(twin: dict, now: dict) -> str:
    """The line printed for a twin."""
    head = f"{twin['run']} {twin['name']}: "
    then = twin["then"]
    if "error" in now:
        return head + f"NOT COMPARED: {now['error']}"
    counts = (f"{now.get('inputs')} compared inputs (the record: {then['inputs']}), "
              f"{now.get('set aside')} set aside (the record: {then['set aside']})")
    if now.get("agrees"):
        return head + f"agrees on {counts}"
    if now.get("abstained"):
        return head + f"ABSTAINED: {now.get('why')}; {counts}"
    return head + f"REFUSED at `{(now.get('first') or '')[7:]}`, the program's answer and not the function's; {counts}"


def counted(rows: list[dict]) -> dict:
    """How many of the rows agree, were refused, ended in an abstention, and were not compared at all."""
    agree = sum(bool(r["now"].get("agrees")) for r in rows)
    unread = sum("error" in r["now"] for r in rows)
    abstained = sum(bool(r["now"].get("abstained")) for r in rows)
    return {"agree": agree, "refused": len(rows) - agree - unread - abstained, "abstained": abstained, "unread": unread}


def by_kind(rows: list[dict]) -> list[str]:
    """Two lines for rows as `--json` writes them. The first counts the twins whose comparison was given text inputs
    (`seeding` holds `text inputs`: the function takes a text), and how many of those that agree do so on more
    compared inputs than their record gives. The second counts the others, and how many of those that agree do so
    on the record's count of compared inputs and of inputs set aside. A twin that was not compared has no seeding
    and is counted with the others."""
    given = [r for r in rows if "text inputs" in (r["now"].get("seeding") or {})]
    rest = [r for r in rows if "text inputs" not in (r["now"].get("seeding") or {})]
    g, o = counted(given), counted(rest)
    more = sum(bool(r["now"].get("agrees")) and r["now"]["inputs"] > r["then"]["inputs"] for r in given)
    same = sum(bool(r["now"].get("agrees")) and r["now"]["inputs"] == r["then"]["inputs"]
               and r["now"]["set aside"] == r["then"]["set aside"] for r in rest)
    return [f"With text inputs: {len(given)}. Agree: {g['agree']}, on more compared inputs than the record: {more}. "
            f"Refused: {g['refused']}. Abstained: {g['abstained']}.",
            f"Without: {len(rest)}. Agree: {o['agree']}, on the record's compared inputs and inputs set aside: {same}. "
            f"Refused: {o['refused']}. Abstained: {o['abstained']}. Not compared: {o['unread']}."]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("runs", nargs="*", type=Path, help="run folders, each with functions.txt and out/")
    ap.add_argument("--src", type=Path, help="the collection's src folder")
    ap.add_argument("--edition", help="the Rust edition the files are written in; 2021 when none is named")
    ap.add_argument("--json", type=Path, help="write a line of JSON for each twin here")
    ap.add_argument("--read", type=Path, metavar="OUT.jsonl",
                    help="run nothing: print a kept --json file again, summed by kind")
    a = ap.parse_args(argv)
    if a.read and (a.runs or a.src or a.json or a.edition):
        ap.error("--read takes a kept output and nothing else")
    if not a.read and not (a.runs and a.src):
        ap.error("a run needs --src and at least one run folder")
    rows = []
    if a.read:
        rows = [json.loads(line) for line in a.read.read_text(encoding="utf-8").splitlines() if line.strip()]
        for row in rows:
            print(said(row, row["now"]))
    for run in a.runs:
        for twin in twins(run):
            now = recompare(twin, a.src, a.edition or "2021")
            rows.append({**{k: twin[k] for k in ("run", "name", "file", "fn", "then")}, "now": now})
            print(said(twin, now), flush=True)
    n = counted(rows)
    print(f"Twins held again: {len(rows)}. Agree: {n['agree']}. Refused: {n['refused']}. Abstained: {n['abstained']}. "
          f"Not compared: {n['unread']}.")
    if a.read:
        print(*by_kind(rows), sep="\n")
    if a.json:
        a.json.write_text("".join(json.dumps(r, default=str) + "\n" for r in rows), encoding="utf-8")
    return 2 if n["unread"] else 1 if n["refused"] or n["abstained"] else 0


if __name__ == "__main__":                                      # pragma: no cover
    raise SystemExit(main())
