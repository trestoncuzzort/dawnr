#!/usr/bin/env python3
"""t/reader_body.py -- the body the Rust reader reads, put under a contract a model wrote (2026-12-19).

`dawnr verify FILE.rs` asks a model for a contract and then for a body that does what the Rust does. Where
t/lift_rust.py can read the function, the body need not come from a model: `read` takes it from the Rust by rule and
`under` puts it under the contract. Nothing is decided here. The program `under` gives goes through what a model's
goes through (t/verify_py.py, `_body`): the examples, the comparison with the compiled function, the provers and the
sabotaged twin.

The contract is never touched. Verifiers that let a model write into the program it is proving have to look for "cheating
behaviors" such as a changed specification or changed code (AutoVerus, arXiv:2409.13082), and DafnyBench counts an answer
only when it "preserves all preconditions (requires statements) and postconditions (ensures statements)"
(arXiv:2406.08467). Here the two halves come from different places, and t/spec_given.kept holds the result to the
contract.

Loops: the reader writes no invariants beyond the bounds of unsigned numbers, so a body with a loop is seldom proved
by this alone.
"""
from __future__ import annotations

import copy
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_wf                                                 # noqa: E402
import invariant_repair                                         # noqa: E402
import lift_rust                                                # noqa: E402
import names                                                    # noqa: E402
import rust_syntax                                              # noqa: E402
import surface                                                  # noqa: E402

# what a program read from Rust consists of; one that carries anything else is refused by that name
_PARTS = {"t", "gate", "name", "params", "returns", "requires", "ensures", "body"}


def read(source: str, fn: str, timeout_s: float = 120.0) -> dict:
    """{"task": the function `fn` of a Rust file's text as a `t` program, or None, "why": what stopped the reader}."""
    with tempfile.TemporaryDirectory(prefix="reader-body-") as tmp:
        try:
            r = lift_rust.lift(source, fn, Path(tmp), timeout_s=timeout_s)
        except rust_syntax.Unavailable as missing:
            return {"task": None, "why": str(missing)}
        except Exception as fault:                              # noqa: BLE001 -- recorded; the route goes on without it
            return {"task": None, "why": f"the reader failed: {type(fault).__name__}: {fault}"}
    return {"task": r["task"], "why": None if r["task"] else f"{r['reason']}: {r['detail']}"}


def not_worth_proving(task: dict) -> str | None:
    """Why a program with a read body is not given to all the provers, or None. With a loop, Dafny is asked first: it
    answers in seconds, where every prover on a loop without its invariants takes about a minute for each contract.
    Dafny only turns away here, as in t/proof_repair.py; what it proves goes through the whole gate."""
    if invariant_repair.loops(task) and not invariant_repair.diagnose(task)["verified"]:
        return "Dafny does not prove it with the loop's invariants still missing"
    return None


def _fresh(name: str, taken: set[str]) -> str:
    k = 2
    while f"{name}_{k}" in taken:
        k += 1
    return f"{name}_{k}"


def under(spec: dict, read_task: dict) -> tuple[dict | None, str | None]:
    """(the contract `spec` with the body of `read_task`, None), or (None, why they do not go together).

    Parameters and the result are matched by position, as the examples' arguments are. A name the body declares that
    the contract uses for something else gets a new one."""
    more = sorted(k for k in read_task if k not in _PARTS and read_task[k])
    if more:
        return None, f"the reading carries more than a body ({', '.join(more)})"
    if check_wf._self_calls(read_task["body"], read_task["name"]):
        return None, "the body calls itself"
    for part, word in (("params", "parameter"), ("returns", "result")):
        if len(spec[part]) != len(read_task[part]):
            return None, f"the contract has {len(spec[part])} {word}s and the Rust {len(read_task[part])}"
        for ours, theirs in zip(spec[part], read_task[part]):
            if ours["type"] != theirs["type"]:
                what = f"`{ours['name']}`" if part == "params" else "the result"
                wants, has = surface._print_type(ours["type"]), surface._print_type(theirs["type"])
                return None, f"{what} is {wants} in the contract and {has} in the Rust"
    mapping = {theirs["name"]: ours["name"] for part in ("params", "returns")
               for ours, theirs in zip(spec[part], read_task[part])}
    used = names._collect_names({k: v for k, v in spec.items() if k != "body"})
    taken = used | names._collect_names(read_task["body"]) | set(mapping)
    for local in sorted(names._declared_in(read_task["body"]) - set(mapping)):
        if local in used:
            mapping[local] = _fresh(local, taken)
            taken.add(mapping[local])
    task = copy.deepcopy(spec)
    task.pop("decreases", None)                                 # the proof's, and for a body that calls itself
    task["t"] = max(spec.get("t", 0), read_task.get("t", 0))
    if read_task.get("gate") and not task.get("gate"):
        task["gate"] = read_task["gate"]
    task["body"] = names.rename_body(copy.deepcopy(read_task["body"]), mapping)
    return task, None
