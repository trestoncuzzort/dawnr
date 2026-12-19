#!/usr/bin/env python3
"""t/lift_rust_census.py -- how far each free function of a folder of Rust files gets through the reader and the body
check.

    python3 t/lift_rust_census.py FOLDER --out DIR [--jobs N] [--edition 2021] [--any-rustc] [--reading-only]

Every free function outside tests in every `.rs` file under FOLDER (rust_read.functions) is one row of `DIR/census.json`,
and the stage that stopped it is on the row. The stages, in order:
  signature  rust_read.read_function refuses (its reason, as t/verify_rs_census.py counts it);
  reader     the function would be posed with an adapter (`adapter: generics`, `adapter: mut-ref-param`,
             `adapter: error-result`), or the reader (t/lift_rust.py) refuses it;
  syntax     the file has no tree (`not-parsed`);
  lifter     the printer refuses what the reader read;
  compile    the function does not compile alone (t/rust_subject.py, in the sandbox of t/rust_sandbox.py);
  compare    t/lift_check_rust.py holds the program beside the compiled function: `disagrees`, `too few answered` or
             `signature differs`.
A function that passes every stage is `agrees`. A name an earlier function of its file already has is `other`, as in
t/verify_rs_census.py (`dawnr verify --fn` picks the earlier one), and so is anything else that is raised while one
function is counted, with the words kept on the row: nothing is hidden and nothing stops the count.

How the count is shown follows two public lists of what a Rust front end could not take. The evaluation of hax lists
its failures by reason with a count each ("Binder panic", "Stack overflow in Rustc", ...) and keeps apart what failed
before the tool was reached: "Out of 1000 crates, our tool failed to run `cargo check` on 41 of them due to setup
issues." (https://pereq.dev/hax/frontend/evaluation/). Charon keeps "Tracking issue for unsupported rust features"
(https://github.com/AeneasVerif/charon/issues/142), one named feature a line (`dyn Trait`, `async`, "`vec![...]`
macro"), so that the next feature to build is a line to pick. Here the first table has one line per first refusal with
its stage, its rows add up to the functions counted, files that could not be read are named under it and not counted as
functions, and the second table says what one more rule of the reader would buy: the functions whose every reader
refusal has that one reason. A function that stops at an adapter is not in the second table: the reader is not asked
about it, so what else it would refuse there is not known. `--reading-only` asks it about every function.

`--reading-only` is the count of the reader alone, on the grammar helper's trees, with nothing compiled and no sandbox
or Dafny: each function is read with the reader's self-checks off, as a person's run reads it, and once more with them
on, and a difference or an exception there is a fault and is listed. It writes `DIR/reading.json`. It reads one
function at a time, so --jobs, --edition and --any-rustc say nothing to it. The full count is refused where Dafny is not
installed: every function that is read would be counted as one the lifter refuses.

The same collection read by the same code gives the same bytes, so the sha256 in the record can be checked by counting
again: equal counts are put in the order of their names. "Data structures such as [...] Python dictionaries and sets
[...] will list their keys in a different order on every run" (https://reproducible-builds.org/docs/stable-outputs/).

Both counts run inside run_record.Record, so `DIR/run.json` says which code, which collection and which compiler made
them. The count refuses to run with a compiler other than rust_sandbox.RUSTC_PINNED unless --any-rustc is given, so two
counts name the same compiler."""
from __future__ import annotations

import argparse
import json
import sys
import threading
import traceback
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import lift_check_rust                                          # noqa: E402
import lift_rust                                                # noqa: E402
import run_record                                               # noqa: E402
import rust_read                                                # noqa: E402
import rust_sandbox                                             # noqa: E402
import rust_subject                                             # noqa: E402
import rust_syntax                                              # noqa: E402
from verifiers import dafny                                     # noqa: E402

# A call to the compiled function is cut at one second and is then "no answer": the input is set aside. The body check's
# own tests had inputs that ran into the 3 second limit of a call eight times in one function (24 s); a cut call can
# turn `agrees` into `too few answered`, never the other way, because a set aside input claims nothing.
CALL_SECONDS = 1
EDITIONS = ("2015", "2018", "2021", "2024")
AGREES, OTHER, NOT_PARSED = "agrees", "other", "not-parsed"
NO_COMPILE = "does not compile alone"
SIGNATURE, READER, SYNTAX, LIFTER, COMPILE, COMPARE = "signature", "reader", "syntax", "lifter", "compile", "compare"
NO_STAGE = "none"           # the key of `by stage` for the rows with no stage: `agrees` and `other`
SAME_NAME = "an earlier function in the file has the same name; `dawnr verify --fn` picks that one"
READ = "read"
DETAILS = 40                # how many of a reason's details the reading's record lists, the most seen first


class _Source:
    """One file's text and the functions it lists. Its tree is asked of the grammar helper once, by the first function
    that needs it, and the answer (or the refusal) is the same for the rest, whichever thread asks."""

    def __init__(self, name: str, text: str, listed: list):
        self.name, self.text, self.listed = name, text, listed
        self._lock, self._done, self._tree, self._error = threading.Lock(), False, None, None

    def tree(self) -> dict:
        with self._lock:
            if not self._done:
                try:
                    self._tree = rust_syntax.parse(self.text)
                except Exception as error:                      # noqa: BLE001 -- kept, and raised to every asker
                    self._error = error
                self._done = True
        if self._error is not None:
            raise self._error
        return self._tree


def _files(folder: Path) -> tuple:
    """(the paths, the readable files as _Source, the files not read as {"file", "why"}), in sorted order."""
    paths = sorted(p for p in Path(folder).rglob("*.rs") if p.is_file())     # not the lifted/X.rs folders of an earlier run
    sources, unread = [], []
    for path in paths:
        name = path.relative_to(folder).as_posix()
        try:
            text = path.read_text(encoding="utf-8")
            listed = [f["name"] for f in rust_read.functions(text)]
        except Exception as error:                              # noqa: BLE001 -- a file not read is counted, by name
            unread.append({"file": name, "why": f"{type(error).__name__}: {error}"[:240]})
            continue
        sources.append(_Source(name, text, listed))
    return paths, sources, unread


def _copy(tree):
    return json.loads(json.dumps(tree))


# ---------------------------------------------------------------- the count of the whole pipeline

def _row(file: str, fn: str, outcome: str, stage, detail=None, **more) -> dict:
    return {"file": file, "fn": fn, "outcome": outcome, "stage": stage, "detail": detail, "refusals": [], "rewrites": [],
            "adapters": [], "answered": None, "set aside": None, "first": None, **more}


def _written_return(function: dict) -> str:
    """The return type as it is written in the function's text; the kind the reader read when that is not found."""
    head = function["definition"].split("{", 1)[0]
    if "->" in head:
        return head.rsplit("->", 1)[1].split(" where ")[0].strip()
    return function["rust"]["returns"]["k"]


def _adapters(function: dict) -> list:
    """The adapters that make a function be posed with a change, as refusals [reason, detail], in the order generics,
    a `&mut` parameter, an error result. The reader does not run for such a function."""
    rust, found = function["rust"], []
    if rust["generics"]:
        found.append(["adapter: generics", "type parameters: " + ", ".join(rust["generics"])])
    changed = [p["name"] for p in rust["params"] if p["by"] == "mut"]
    if changed:
        found.append(["adapter: mut-ref-param", "parameters: " + ", ".join(changed)])
    if rust["returns"]["k"] == "result":
        found.append(["adapter: error-result", "returns " + _written_return(function)])
    return found


def _stages(src: _Source, fn: str, out: Path, edition: str) -> dict:
    file = src.name
    try:
        function = rust_read.read_function(src.text, fn)
    except rust_read.Refused as refused:
        return _row(file, fn, refused.reason, SIGNATURE, str(refused))
    base = _row(file, fn, OTHER, None, adapters=list(function["rust"]["adapters"]))
    found = _adapters(function)
    if found:
        return dict(base, outcome=found[0][0], stage=READER, detail=found[0][1], refusals=found)
    try:
        tree = src.tree()
    except rust_syntax.NotParsed as error:
        return dict(base, outcome=NOT_PARSED, stage=SYNTAX, detail=str(error)[:240])
    lifted = lift_rust.lift(src.text, fn, out / "lifted" / file.replace("/", "__"), tree=_copy(tree))
    if lifted["outcome"] == "refused":
        return dict(base, outcome=lifted["reason"], stage=lifted["stage"] or READER, detail=lifted["detail"],
                    refusals=[list(r) for r in lifted["refusals"]], rewrites=list(lifted["rewrites"]))
    if lifted["outcome"] != "lifted":
        raise ValueError(f"lift gave the outcome {lifted['outcome']!r}")
    base["rewrites"] = list(lifted["rewrites"])
    try:
        subject = rust_subject.RustSubject(function, edition, per_call=CALL_SECONDS)
    except rust_sandbox.LoadError as error:
        return dict(base, outcome=NO_COMPILE, stage=COMPILE, detail=(str(error).splitlines() or [""])[0][:240])
    with subject:
        result = lift_check_rust.compare(lifted["task"], function, subject, src.text)
    base.update(answered=result["answered"], first=result["first"])
    base["set aside"] = result["set aside"]
    if result["outcome"] == AGREES:
        return dict(base, outcome=AGREES, stage=None)
    return dict(base, outcome=result["outcome"], stage=COMPARE, detail=result["why"])


def _count(item: tuple, out: Path, edition: str) -> dict:
    src, fn, again = item
    if again:
        return _row(src.name, fn, OTHER, None, SAME_NAME)
    try:
        return _stages(src, fn, out, edition)
    except Exception as error:                                  # noqa: BLE001 -- counted, with its words, never hidden
        return _row(src.name, fn, OTHER, None, f"{type(error).__name__}: {error}"[:240])


def census(folder: Path, out: Path, jobs: int = 1, edition: str = "2021") -> dict:
    """{"files", "functions", "agrees", "past the signature", "by outcome", "by stage", "rows", "rustc", "edition",
    "files not read"}. `out` is the folder the lifter's files go under (`out/lifted/FILE/`). The rows are in the order
    of the files and of the functions in them, whatever the jobs. `past the signature` counts the rows whose stage is
    not `signature` and whose outcome is not `other`."""
    folder, out = Path(folder), Path(out)
    paths, sources, unread = _files(folder)
    work = []
    for src in sources:
        seen = set()
        for fn in src.listed:
            work.append((src, fn, fn in seen))
            seen.add(fn)
    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        rows = list(pool.map(lambda item: _count(item, out, edition), work))
    found = rust_sandbox.toolchain()
    return {"files": len(paths), "functions": len(rows), "agrees": sum(r["outcome"] == AGREES for r in rows),
            "past the signature": sum(r["stage"] != SIGNATURE and r["outcome"] != OTHER for r in rows),
            "by outcome": dict(Counter(r["outcome"] for r in rows).most_common()),
            "by stage": dict(Counter(r["stage"] or NO_STAGE for r in rows).most_common()),
            "rows": rows, "rustc": found["version"] if found else None, "edition": edition, "files not read": unread}


# ---------------------------------------------------------------- the tables

def _alone(reason_sets) -> Counter:
    """The reasons that are the only reason of a function, with how many functions each is the only reason of."""
    return Counter(next(iter(s)) for s in reason_sets if len(s) == 1)


def _ranked(counter: Counter, most: int | None = None) -> dict:
    """The entries from the most counted down, equal counts by name: a counter filled from a set has no order of its
    own, so `most_common` alone would list, and cut, them differently on every run."""
    return dict(sorted(counter.items(), key=lambda item: (-item[1], str(item[0])))[:most])


def _unread_note(unread: list) -> list:
    if not unread:
        return []
    return ["", f"{len(unread)} file(s) could not be read and are not in the tables: " + ", ".join(f["file"] for f in unread)]


def table(c: dict) -> str:
    """The count as two tables: the first refusal of each function with its stage, adding up to the functions counted
    (the compiler in the line above them), and what one rule of the reader would read."""
    groups = Counter((r["outcome"], r["stage"]) for r in c["rows"])
    ordered = sorted(groups.items(), key=lambda item: (item[0][0] != AGREES, -item[1]))
    lines = [f"rustc {c['rustc']}, edition {c['edition']}: {c['files']} files, {c['functions']} free functions outside "
             f"tests, {c['past the signature']} past the signature, {c['agrees']} agree", "",
             "| first refusal | stage | functions |", "|---|---|---:|"]
    if not groups.get((AGREES, None)):
        lines.append(f"| {AGREES} |  | 0 |")
    lines += [f"| {outcome} | {stage or ''} | {n} |" for (outcome, stage), n in ordered]
    lines.append(f"| all |  | {c['functions']} |")
    stopped = [r for r in c["rows"] if r["stage"] == READER]
    asked = [r for r in stopped if not r["outcome"].startswith("adapter: ")]
    alone = _alone({reason for reason, _ in r["refusals"]} or {r["outcome"]} for r in asked)
    lines += ["", "would be read with this one rule (functions whose every reader refusal has that reason):",
              "| rule | functions |", "|---|---:|"]
    lines += [f"| {reason} | {n} |" for reason, n in alone.most_common()]
    if len(asked) < len(stopped):
        lines += ["", f"{len(stopped) - len(asked)} function(s) stopped at an adapter and are not in this table: the "
                      "reader was not asked what else it would refuse in them (--reading-only asks it)"]
    return "\n".join(lines + _unread_note(c["files not read"]))


# ---------------------------------------------------------------- the reading alone

def _read_once(tree, why: str | None, fn: str) -> tuple:
    """(row fields, fault or None) for one function of a file whose tree is `tree` (None when it did not parse, and
    `why` then says why)."""
    if tree is None:
        return {"outcome": NOT_PARSED, "detail": why, "refusals": [[NOT_PARSED, why]], "rewrites": [], "dafny": None}, None
    fault = None
    plain = lift_rust.read(_copy(tree), fn)
    lift_rust.SELF_CHECK = True
    try:
        checked = lift_rust.read(_copy(tree), fn)
        if (checked.dafny, checked.refusals) != (plain.dafny, plain.refusals):
            fault = "the reading differs with the self-checks on"
    except Exception:                                           # noqa: BLE001 -- a fault of the reader, kept
        fault = traceback.format_exc()[-1500:]
    finally:
        lift_rust.SELF_CHECK = False
    if any(reason in ("reader-fault", "verus-unparsed") for reason, _ in plain.refusals):
        fault = fault or "; ".join(f"{a}: {b}" for a, b in plain.refusals)[:600]
    if plain.dafny is not None:
        return {"outcome": READ, "detail": None, "refusals": [], "rewrites": list(plain.rewrites), "dafny": plain.dafny}, fault
    reason, detail = plain.refusal
    return {"outcome": reason, "detail": detail, "refusals": [list(r) for r in plain.refusals],
            "rewrites": list(plain.rewrites), "dafny": None}, fault


def reading_only(folder: Path) -> dict:
    """The count of the reader alone over every function of the folder (the same functions as `census`): {"files",
    "files not read", "functions", "read", "first refusal", "with this one rule", "functions with the reason anywhere",
    "details" (per reason, what was seen and how often, DETAILS of them), "details not shown" (per reason, how many more
    there are), "faults", "rows"}. Needs the grammar helper and nothing else."""
    paths, sources, unread = _files(Path(folder))
    rows, faults = [], []
    for src in sources:
        tree, why = None, None
        if src.listed:
            try:
                tree = src.tree()
            except rust_syntax.NotParsed as error:
                why = str(error)[:240]
        seen = set()
        for fn in src.listed:
            if fn in seen:
                rows.append({"file": src.name, "fn": fn, "outcome": OTHER, "detail": "an earlier function in the file has "
                             "the same name", "refusals": [], "rewrites": [], "dafny": None})
                continue
            seen.add(fn)
            fields, fault = _read_once(tree, why, fn)
            rows.append({"file": src.name, "fn": fn, **fields})
            if fault:
                faults.append({"file": src.name, "fn": fn, "fault": fault})
    first = Counter(r["outcome"] for r in rows)
    anywhere, details = Counter(), {}
    for r in rows:
        anywhere.update({reason for reason, _ in r["refusals"]})
        for reason, detail in {tuple(x) for x in r["refusals"]}:
            details.setdefault(reason, Counter())[detail] += 1
    alone = _alone({reason for reason, _ in r["refusals"]} for r in rows)
    return {"files": len(paths), "files not read": unread, "functions": len(rows), "read": first[READ],
            "first refusal": dict(first.most_common()), "with this one rule": dict(alone.most_common()),
            "functions with the reason anywhere": _ranked(anywhere),
            "details": {k: _ranked(v, DETAILS) for k, v in sorted(details.items())},
            "details not shown": {k: len(v) - DETAILS for k, v in sorted(details.items()) if len(v) > DETAILS},
            "faults": faults, "rows": rows}


def reading_table(c: dict) -> str:
    """The reading alone as two tables: the first refusal of each function, adding up to the functions counted, and
    what one rule would read."""
    refusals = [(reason, n) for reason, n in c["first refusal"].items() if reason != READ]
    lines = [f"{c['files']} files, {c['functions']} free functions outside tests, {c['read']} read", "",
             "| first refusal | functions |", "|---|---:|", f"| {READ} | {c['read']} |"]
    lines += [f"| {reason} | {n} |" for reason, n in refusals]
    lines.append(f"| all | {c['functions']} |")
    lines += ["", "would be read with this one rule (functions whose every refusal has that reason):",
              "| rule | functions |", "|---|---:|"]
    lines += [f"| {reason} | {n} |" for reason, n in c["with this one rule"].items()]
    return "\n".join(lines + _unread_note(c["files not read"]))


# ---------------------------------------------------------------- the command

def _save(path: Path, record: dict) -> None:
    path.write_text(json.dumps(record, indent=1, default=str) + "\n", encoding="utf-8", newline="\n")


def main(argv: list | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", type=Path, help="a folder of Rust files")
    ap.add_argument("--out", type=Path, required=True, help="the folder the count, the lifted files and run.json go in")
    ap.add_argument("--jobs", type=int, default=1, help="functions at once")
    ap.add_argument("--edition", choices=EDITIONS, default="2021")
    ap.add_argument("--any-rustc", action="store_true", help=f"count with a compiler other than {rust_sandbox.RUSTC_PINNED}")
    ap.add_argument("--reading-only", action="store_true", help="count what the reader does alone: no compiler, no Dafny")
    a = ap.parse_args(argv)
    command = list(sys.argv) if argv is None else ["t/lift_rust_census.py", *argv]
    if not a.folder.is_dir():
        raise SystemExit(f"lift_rust_census: {a.folder} is not a folder")
    if not rust_syntax.available():
        raise SystemExit(f"lift_rust_census: {rust_syntax.why_unavailable()}")
    collection = {"collection commit": run_record.commit_of(a.folder),
                  "collection tree clean": run_record.clean_tree(a.folder)}
    if a.reading_only:
        with run_record.Record(a.out, command, HERE.parent, {**collection, "helper format": rust_syntax.FORMAT}):
            c = reading_only(a.folder)
            _save(a.out / "reading.json", c)
        print(reading_table(c))
        return 0
    if not dafny.DAFNY:
        raise SystemExit("lift_rust_census: the full count takes each reading on through Dafny (--reading-only counts what "
                         f"the reader does alone), and {dafny._DAFNY_WHY}")
    if not rust_sandbox.available():
        raise SystemExit("lift_rust_census: Rust compiles and runs only in a sandbox here, and "
                         + rust_sandbox.why_unavailable())
    version = rust_sandbox.toolchain()["version"]
    if version != rust_sandbox.RUSTC_PINNED and not a.any_rustc:
        raise SystemExit(f"lift_rust_census: the compiler is rustc {version}, not {rust_sandbox.RUSTC_PINNED}; "
                         "pass --any-rustc to count with it anyway")
    also = {**collection, "rustc": version, "edition": a.edition, "jobs": a.jobs}
    with run_record.Record(a.out, command, HERE.parent, also):
        c = census(a.folder, a.out, a.jobs, a.edition)
        _save(a.out / "census.json", c)
    print(table(c))
    return 0


if __name__ == "__main__":                                      # pragma: no cover
    raise SystemExit(main())
