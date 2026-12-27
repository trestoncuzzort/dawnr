#!/usr/bin/env python3
"""t/verify_rs_census.py -- how many of a folder's Rust functions `dawnr verify` can pose.

    python3 t/verify_rs_census.py FOLDER --json OUT.json [--jobs N] [--edition 2021] [--any-rustc]

Every free function outside tests in every `.rs` file under FOLDER (rust_read.functions) is counted once. A
function is posed when its signature is read (t/rust_read.py), its file compiles alone with the caller
(t/rust_harness.py) in the sandbox (t/rust_sandbox.py), and verify_py.entry_for returns: at least two examples the
function answered and the gate read, chosen as t/verify_rs.py chooses them (the file's own direct assertions that
hold, when at least two do, else inputs drawn from the function). Any other function counts under its first refusal:
the reader's reason; `does not compile alone`; `does not compile, alone or with i64` (a generic function); `answered
fewer than two inputs`; `examples are not values t holds`; `other`, with the message kept on the row. A function
whose name an earlier function in the same file already has is `other`: `dawnr verify --fn` picks the earlier one.

This counts posing, not proving: no model and no prover is run, as in t/verify_reader_census.py, whose column name
"first refusal" the table keeps. Every file is compiled and run only in the sandbox. The count refuses to run with
a compiler other than rust_sandbox.RUSTC_PINNED unless --any-rustc is given, so two counts name the same compiler."""
from __future__ import annotations

import argparse
import json
import sys
import types
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import rust_read                                                # noqa: E402
import rust_sandbox                                             # noqa: E402
import rust_subject                                             # noqa: E402
import verify_py                                                # noqa: E402
import verify_rs                                                # noqa: E402

POSED = "posed"
NO_COMPILE = "does not compile alone"
NO_COMPILE_GENERIC = "does not compile, alone or with i64"
TOO_FEW = "answered fewer than two inputs"
NOT_VALUES = "examples are not values t holds"
OTHER = "other"


def _refusal(message: str, fn: str) -> str:
    """The census label of a verify_py.Refused from entry_for: its two refusals a census can meet by name, and
    `other` for the ones it should not meet (a flaky function failing an assertion that held a moment before)."""
    if message.startswith(f"`{fn}` answered fewer than two"):
        return TOO_FEW
    if message.startswith(("no --test was given", "your function fails your own example", "the examples call")):
        return OTHER
    return NOT_VALUES                                           # the gate's reading (gate.entry_of) refused a value


def _pose(path: Path, source: str, fn: str, edition: str) -> dict:
    """One function's row: {"fn", "outcome", "adapters", "examples"}, and "message" when the outcome is `other`."""
    row = {"fn": fn, "outcome": None, "adapters": [], "examples": None}
    try:
        function = rust_read.read_function(source, fn)
    except rust_read.Refused as refused:
        return dict(row, outcome=refused.reason)
    row["adapters"] = list(function["rust"]["adapters"])
    try:
        subject = rust_subject.RustSubject(function, edition)
    except rust_sandbox.LoadError as error:
        return dict(row, outcome=NO_COMPILE_GENERIC if function["rust"]["generics"] else NO_COMPILE, message=str(error))
    except Exception as error:                                  # noqa: BLE001 -- counted, with its words, never hidden
        return dict(row, outcome=OTHER, message=f"{type(error).__name__}: {error}"[:240])
    with subject:
        try:
            tests, from_file, _unused = verify_rs._examples(types.SimpleNamespace(test=[]), source, function, subject)
            verify_py.entry_for(function, tests, subject=subject)
        except verify_py.Refused as refused:
            label = _refusal(str(refused), fn)
            return dict(row, outcome=label, **({"message": str(refused)[:240]} if label == OTHER else {}))
        except Exception as error:                              # noqa: BLE001
            return dict(row, outcome=OTHER, message=f"{type(error).__name__}: {error}"[:240])
    return dict(row, outcome=POSED, examples="file" if from_file else "drawn")


def census(folder: Path, jobs: int = 1, edition: str = "2021") -> dict:
    """{"files", "functions", "posed", "refused": {first refusal: functions}, "rows", "rustc", "files not read"}."""
    folder = Path(folder)
    paths = sorted(folder.rglob("*.rs"))
    work, unread = [], []
    for path in paths:
        name = path.relative_to(folder).as_posix()
        try:
            source = path.read_text(encoding="utf-8")
            listed = [f["name"] for f in rust_read.functions(source)]
        except Exception as error:                              # noqa: BLE001 -- a file not read is counted, by name
            unread.append({"file": name, "why": f"{type(error).__name__}: {error}"[:240]})
            continue
        seen = set()
        for fn in listed:
            work.append((name, path, source, fn, fn in seen))
            seen.add(fn)

    def one(item):
        name, path, source, fn, again = item
        if again:
            row = {"fn": fn, "outcome": OTHER, "adapters": [], "examples": None,
                   "message": "an earlier function in the file has the same name; `dawnr verify --fn` picks that one"}
        else:
            row = _pose(path, source, fn, edition)
        return {"file": name, **row}

    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        rows = list(pool.map(one, work))
    refused = Counter(r["outcome"] for r in rows if r["outcome"] != POSED)
    found = rust_sandbox.toolchain()
    return {"files": len(paths), "functions": len(rows), "posed": sum(r["outcome"] == POSED for r in rows),
            "refused": dict(refused.most_common()), "rows": rows, "rustc": found["version"] if found else None,
            "edition": edition, "files not read": unread}


def table(c: dict) -> str:
    """The count as one table whose rows add up to the functions counted, the compiler in its first line."""
    lines = [f"rustc {c['rustc']}, edition {c['edition']}: {c['files']} files, {c['functions']} free functions "
             f"outside tests, {c['posed']} posed",
             "", "| first refusal | functions |", "|---|---:|", f"| {POSED} | {c['posed']} |"]
    lines += [f"| {reason} | {count} |" for reason, count in c["refused"].items()]
    lines.append(f"| all | {c['functions']} |")
    if c["files not read"]:
        lines += ["", f"{len(c['files not read'])} file(s) could not be read and are not in the table: "
                  + ", ".join(f["file"] for f in c["files not read"])]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", type=Path, help="a folder of Rust files")
    ap.add_argument("--json", type=Path, required=True, help="write the count and every function's row here")
    ap.add_argument("--jobs", type=int, default=1, help="functions at once")
    ap.add_argument("--edition", choices=verify_rs.EDITIONS, default="2021")
    ap.add_argument("--any-rustc", action="store_true", help=f"count with a compiler other than {rust_sandbox.RUSTC_PINNED}")
    a = ap.parse_args(argv)
    if not a.folder.is_dir():
        raise SystemExit(f"census: {a.folder} is not a folder")
    if not rust_sandbox.available():
        raise SystemExit(f"census: Rust compiles and runs only in a sandbox here, and {rust_sandbox.why_unavailable()}")
    version = rust_sandbox.toolchain()["version"]
    if version != rust_sandbox.RUSTC_PINNED and not a.any_rustc:
        raise SystemExit(f"census: the compiler is rustc {version}, not {rust_sandbox.RUSTC_PINNED}; "
                         "pass --any-rustc to count with it anyway")
    c = census(a.folder, a.jobs, a.edition)
    a.json.write_text(json.dumps(c, indent=1) + "\n", encoding="utf-8")
    print(table(c))
    return 0


if __name__ == "__main__":                                      # pragma: no cover
    raise SystemExit(main())
