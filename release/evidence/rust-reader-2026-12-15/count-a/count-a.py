"""Count A: every free function outside tests of a collection, read by t/lift_rust.py alone. Nothing is compiled or run.

    python3 count-a.py OUT.json FOLDER COLLECTION_COMMIT READER_COMMIT

Run inside the Linux clone's t/ folder (through w.sh). The functions are the ones t/verify_rs_census.py counts: every
`.rs` file under FOLDER in sorted order, `rust_read.functions` of each, a later function of the same name in a file
counted as `other`. Each is read from the grammar helper's tree of its file with the self-checks off, as a person's run
would read it, and once more with them on: a difference or an exception there is a fault and is listed.

The record holds one row per function (file, fn, outcome, detail, refusals, rewrites), the first-refusal table, the
table "read with this one rule" (functions whose every refusal has that one reason), and the details seen per reason.
"""
import json
import os
import subprocess
import sys
import time
import traceback
from collections import Counter
from pathlib import Path

sys.path.insert(0, os.getcwd())
sys.setrecursionlimit(3000)

import lift_rust  # noqa: E402
import rust_read  # noqa: E402
import rust_syntax  # noqa: E402

READ, OTHER = "read", "other"


def one(tree, why, fn):
    """(row fields, fault or None) for one function of a file whose tree is `tree` (None when it did not parse)."""
    if tree is None:
        return {"outcome": "not-parsed", "detail": why, "refusals": [["not-parsed", why]], "rewrites": [], "dafny": None}, None
    fault = None
    plain = lift_rust.read(json.loads(json.dumps(tree)), fn)
    lift_rust.SELF_CHECK = True
    try:
        checked = lift_rust.read(json.loads(json.dumps(tree)), fn)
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


def main(argv):
    out, folder, collection, reader = Path(argv[0]), Path(argv[1]), argv[2], argv[3]
    started = time.time()
    rows, faults, unread = [], [], []
    paths = sorted(folder.rglob("*.rs"))
    for path in paths:
        name = path.relative_to(folder).as_posix()
        try:
            source = path.read_text(encoding="utf-8")
            listed = [f["name"] for f in rust_read.functions(source)]
        except Exception as error:                              # noqa: BLE001 -- a file not read is counted, by name
            unread.append({"file": name, "why": f"{type(error).__name__}: {error}"[:240]})
            continue
        tree, why = None, None
        if listed:
            try:
                tree = rust_syntax.parse(source)
            except rust_syntax.NotParsed as e:
                why = str(e)[:240]
        seen = set()
        for fn in listed:
            if fn in seen:
                rows.append({"file": name, "fn": fn, "outcome": OTHER, "refusals": [], "rewrites": [], "dafny": None,
                             "detail": "an earlier function in the file has the same name"})
                continue
            seen.add(fn)
            row, fault = one(tree, why, fn)
            rows.append({"file": name, "fn": fn, **row})
            if fault:
                faults.append({"file": name, "fn": fn, "fault": fault})
    first = Counter(r["outcome"] for r in rows)
    alone, every, details = Counter(), Counter(), {}
    for r in rows:
        reasons = {reason for reason, _ in r["refusals"]}
        for reason in reasons:
            every[reason] += 1
        if len(reasons) == 1:
            alone[next(iter(reasons))] += 1
        for reason, detail in {tuple(x) for x in r["refusals"]}:
            details.setdefault(reason, Counter())[detail] += 1
    rustc = subprocess.run(["rustc", "+1.97.1", "--version"], capture_output=True, text=True).stdout.strip()
    record = {
        "what": "count A: free functions outside tests read by t/lift_rust.py alone; nothing compiled or run",
        "collection": {"name": "TheAlgorithms/Rust", "commit": collection, "folder": "src"},
        "reader commit": reader, "python": sys.version.split()[0], "rustc of the helper's build": rustc,
        "helper format": rust_syntax.FORMAT, "seconds": round(time.time() - started, 1),
        "files": len(paths), "files not read": unread, "functions": len(rows), "read": first[READ],
        "first refusal": dict(first.most_common()), "with this one rule": dict(alone.most_common()),
        "functions with the reason anywhere": dict(every.most_common()),
        "details": {k: dict(v.most_common(40)) for k, v in sorted(details.items())},
        "faults": faults, "rows": rows,
    }
    out.write_text(json.dumps(record, indent=1, sort_keys=True), encoding="utf-8")
    print(json.dumps({k: record[k] for k in ("files", "functions", "read", "seconds")}), "faults", len(faults),
          "files not read", len(unread))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
