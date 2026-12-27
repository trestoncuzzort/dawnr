#!/usr/bin/env python3
"""test_wf_errors.py: the well-formedness half of ROADMAP 14.2, "Errors
with a position" (the parse half -- a bad TOKEN's file/line/col, and the
corpus in t/malformed/*.t with t/malformed/EXPECTED.tsv -- is separate,
already in the tree, and not read by this file).

t/malformed/EXPECTED-WF.tsv holds one row (file, line, col, rule) per key
in check_wf.RULES that a malformed but PARSEABLE .t file can trigger; the
matching t/malformed/wf-<rule>.t is a minimal task built by hand so that
`surface.check_file` on it reports a check_wf.WfError with exactly that
rule, at exactly that line and column. Not every RULES key has a row: some
are structural guards check_wf keeps for a hand-built (non-notation) task
dict -- the AST the surface grammar itself can produce already satisfies
them, so no .t file can ever reach them. UNREACHABLE below is that list,
with the reason for each; test_coverage_matches_rules asserts
len(EXPECTED-WF rows) + len(UNREACHABLE) == len(check_wf.RULES), so a new
rule added to RULES with no matching .t file and no stated reason fails
this test rather than going unnoticed.

Ported 2026-09-11 onto this tree from a wf-positions patch built
independently on an older base (see the ROADMAP 14.2 note in check_wf.py's
own docstring): the malformed corpus and this test file are that patch's,
with seven of EXPECTED-WF.tsv's (line, col) pairs corrected to match what
THIS tree's surface.py positions map actually records for the offending
node (arith-int, at-types, op-unknown, proj-nonpair, slice-types,
strlib-types, update-types -- each an operator or postfix-index node,
where this tree's parser marks the position at the operator/bracket token
that introduces the construct, not the left operand's start; the operator
is the thing the rule text says is at fault, so that is the token these
rows now name).

Run: python3 t/test_wf_errors.py
"""

from __future__ import annotations

import copy
import csv
import glob
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
MALFORMED = os.path.join(HERE, "malformed")

import check_wf                                                # noqa: E402
import surface                                                 # noqa: E402
import tasks_io                                                # noqa: E402

# Mirrors the generator the malformed corpus and EXPECTED-WF.tsv were built
# with: a RULES key with no .t file because the surface grammar cannot
# build an AST that would trip it.
UNREACHABLE = {
    "no-type": "every case of the typer that finds no type reports why; the rule guards against one that does not.",
    "name":"the lexer's identifier regex (_ID) is exactly NAME_RE; no "
            "token the lexer can produce for a task name ever fails it.",
    "int-literal": "the lexer builds an int literal from a digit run, so its "
                   "payload is always an int; the rule guards hand-written JSON.",
    "bool-literal": "the lexer builds a bool literal from `true`/`false`, so its "
                    "payload is always a bool; the rule guards hand-written JSON.",
    "one-return": "SYNTAX.md's `returns` production has notation for "
                  "exactly one `(name: Type)`; there is no way to write a "
                  "second return in the surface syntax (program() eats "
                  "exactly one Id ':' Type between the parens).",
    "valid-type": "ptype() is recursive since SPEC.md \"Compositional "
                  "types (v1)\" (2026-10-06) and refuses the non-canonical "
                  "spellings itself (seq<int>, set<int>, a one-component "
                  "tuple), so every Type the grammar builds is already "
                  "_valid_type()-valid; the rule guards the JSON gate.",
    "tuple-arity": "the parser builds a `tuple` display only from three or "
                   "more parenthesised expressions (two are a `pair`, one is "
                   "a parenthesised expression), so no notation reaches "
                   "check_wf with a tuple of fewer than three components "
                   "(SPEC.md \"Compositional types (v1)\", 2026-10-06).",
    "rat-literal": "the parser reduces every decimal literal to lowest terms "
                   "with a denominator of the form 2^a 5^b (a finite "
                   "decimal is nothing else), so a `rat` node from the "
                   "notation is always canonical; the rule guards the JSON "
                   "gate (SPEC.md \"Exact rationals (v1)\", 2026-10-06).",
    "op-arity": "every operator's AST arity is fixed by which grammar rule "
               "built it (p_add/p_mul/p_cmp always build 2 args, unary "
               "prefixes always 1, `and`/`or` fold to a chain of >=2 "
               "operands, ternary forms (update/slice/replace) and "
               "string-library forms are arity-checked by the parser "
               "itself, one .err() per member, before the AST node is "
               "built); no notation reaches check_wf with a wrong-arity "
               "op node.",
    "strlib-arity": "the parser itself raises SurfaceError for a "
                    "string-library call with the wrong argument count "
                    "before an AST node is ever built (p_postfix's "
                    ".split/.join/.replace/.count/.find/... arms each "
                    "check len(margs) and self.err() on mismatch), so "
                    "check_wf's own arity check on that node can never "
                    "see a bad count.",
    "unknown-stmt": "stmt() raises SurfaceError itself for anything that "
                    "is not return/assign/var/if/while; check_wf's `else` "
                    "branch in _check_stmts has no AST shape a parse can "
                    "produce to reach it.",
    "return-name": "the parser fills a `return` node's name from "
                   "self.ret_name (the task's own declared return name) "
                   "at parse time (stmt()'s `return` arm); there is no "
                   "notation for a `return` naming any other variable.",
    "spec-fun-result": "spec_fun()'s result is read by ptype(), which builds "
                       "only _valid_type()-valid types (any type since "
                       "SPEC.md \"Compositional types (v1)\", 2026-10-06; a "
                       "bare unknown name reads as a datatype and is refused "
                       "by name elsewhere), so the notation cannot reach this "
                       "rule; it guards the JSON gate (a lifted task) and "
                       "t/test_seq_spec_fun.py triggers it on the AST.",
    # SPEC.md "Datatypes (v1)" (2026-09-27): datatype-name/-dup/-empty and
    # ctor-name/-unknown are all guards the PARSER itself already enforces
    # before check_wf ever sees the task, exactly the same posture as
    # "name"/"return-name"/"strlib-arity" above. (SPEC.md "Datatypes (v2):
    # fields", 2026-10-07: a fielded constructor is now written, so
    # ctor-argtype has a fixture and ctor-fields-not-v1 is retired.)
    "datatype-name": "datatype_decl() reads a datatype's name with "
                     "self.name() (an 'id' token, already NAME_RE by "
                     "construction, exactly as a task/spec_fun name is), "
                     "so no notation token can fail this check.",
    "datatype-dup": "datatype_decl() itself refuses a second `datatype` "
                    "declaration whose name is already in self.datatypes "
                    "(program()'s own loop, a SurfaceError, before `t N` "
                    "is even read), so check_wf's own dup check can never "
                    "see two entries of the same name from a parse.",
    "datatype-empty": "datatype_decl()'s ctor loop reads self.name() "
                      "unconditionally before checking for '|', so the "
                      "notation cannot write a `datatype D = ` with zero "
                      "constructors; every parsed datatype has at least one.",
    "datatype-unknown": "ptype()'s datatype branch and p_atom()'s "
                        "ctor-reference branch both gate on `name in "
                        "self.datatypes` before building a `{\"datatype\": "
                        "..}` type or a `ctor` node at all; an undeclared "
                        "name simply never takes either branch (it falls "
                        "through to an ordinary type-keyword or var/call "
                        "read instead), so no notation reaches check_wf "
                        "carrying a datatype name it does not know.",
    "ctor-name": "a constructor name is read with self.name() in both "
                 "datatype_decl() (the declaration) and p_atom()'s "
                 "ctor-reference branch (a use), each an 'id' token, "
                 "already NAME_RE by construction.",
    "ctor-unknown": "p_atom()'s ctor-reference branch (`D.C`) checks `C` "
                    "against self.datatypes[D] (the declared constructor "
                    "list) and raises a SurfaceError itself when it is "
                    "not there, before any ctor AST node is built.",
}


def load_expected():
    path = os.path.join(MALFORMED, "EXPECTED-WF.tsv")
    rows = []
    with open(path, encoding="utf-8", newline="") as fh:
        for row in csv.reader(fh, delimiter="\t"):
            if not row or row[0].startswith("#"):
                continue
            fname, line, col, rule = row
            rows.append((fname, int(line), int(col), rule))
    return rows


def test_coverage_matches_rules():
    """Every check_wf.RULES key is either covered by a row in
    EXPECTED-WF.tsv or named in UNREACHABLE, and not both."""
    rows = load_expected()
    covered = {r[3] for r in rows}
    assert covered <= set(check_wf.RULES), covered - set(check_wf.RULES)
    assert set(UNREACHABLE) <= set(check_wf.RULES), \
        set(UNREACHABLE) - set(check_wf.RULES)
    overlap = covered & set(UNREACHABLE)
    assert not overlap, f"in both EXPECTED-WF.tsv and UNREACHABLE: {overlap}"
    missing = set(check_wf.RULES) - covered - set(UNREACHABLE)
    assert not missing, f"RULES key with no .t file and no stated reason: {missing}"
    assert len(covered) + len(UNREACHABLE) == len(check_wf.RULES)
    print(f"test_coverage_matches_rules: {len(covered)} covered by a .t "
          f"file, {len(UNREACHABLE)} unreachable, {len(check_wf.RULES)} "
          f"RULES keys total")
    return len(covered)


def test_each_row():
    """Every row of EXPECTED-WF.tsv: surface.check_file on the named
    t/malformed/ file reports a check_wf.WfError at exactly that rule,
    line and column."""
    rows = load_expected()
    assert rows, "EXPECTED-WF.tsv has no rows"
    ok = 0
    for fname, line, col, rule in rows:
        path = os.path.join(MALFORMED, fname)
        assert os.path.exists(path), f"{fname} named in EXPECTED-WF.tsv, missing on disk"
        errs = surface.check_file(path)
        hit = [e for e in errs
              if getattr(e, "rule", None) == rule
              and getattr(e, "line", None) == line
              and getattr(e, "col", None) == col]
        seen = [(getattr(e, "rule", None), getattr(e, "line", None),
                getattr(e, "col", None)) for e in errs]
        assert hit, (
            f"{fname}: expected rule={rule!r} line={line} col={col}, "
            f"got {seen}")
        assert str(hit[0]).startswith(f"{path}:{line}:{col}: "), str(hit[0])
        assert hit[0].rule in check_wf.RULES
        ok += 1
    print(f"test_each_row: {ok} of {len(rows)} rows of EXPECTED-WF.tsv "
          f"reproduce their expected file:line:col and rule")
    return ok


MSG_TABLE = os.path.join(MALFORMED, "EXPECTED-MSG.tsv")
MSG_DIR = os.path.join(MALFORMED, "msg")


def test_message_rows():
    """The checker rows of t/malformed/EXPECTED-MSG.tsv (the programs under
    t/malformed/msg/). A program that parses and is refused by check_wf
    reports exactly `count` errors, one of them at the row's rule, line and
    column, and that one's message says what to write (contains the row's
    text). A row that does not parse is test_surface_errors.py's."""
    ok = n_fixed = 0
    with open(MSG_TABLE, encoding="utf-8") as fh:
        rows = [ln.rstrip("\n").split("\t") for ln in fh
                if ln.strip() and not ln.startswith("#") and not ln.startswith("file\t")]
    for cols in rows:
        assert len(cols) == 7, f"EXPECTED-MSG.tsv row needs 7 tab-separated columns: {cols!r}"
        fname, line, col, rule, count, text, fixed = cols
        line, col, count = int(line), int(col), int(count)
        path = os.path.join(MALFORMED, fname)
        assert os.path.exists(path), f"{fname} named in EXPECTED-MSG.tsv, missing on disk"
        if fixed != "-":
            # the hint is followed: the corrected program parses and check_wf says nothing about it
            fixed_path = os.path.join(MSG_DIR, fixed)
            assert os.path.exists(fixed_path), f"{fixed} named in EXPECTED-MSG.tsv, missing on disk"
            fixed_errs = surface.check_file(fixed_path)
            assert fixed_errs == [], f"the corrected program {fixed} is not clean: {[str(e) for e in fixed_errs]}"
            n_fixed += 1
        errs = surface.check_file(path)
        if any(isinstance(e, surface.SurfaceError) for e in errs):
            continue
        assert len(errs) == count, f"{fname}: want {count} error(s), got {[str(e) for e in errs]}"
        if text.startswith("NOT "):
            assert not any(text[4:] in e.message for e in errs), f"{fname}: {text[4:]!r} must not be said: {[str(e) for e in errs]}"
            ok += 1
            continue
        hit = [e for e in errs
               if e.rule == rule and e.line == line and e.col == col and text in e.message]
        assert hit, f"{fname}: want rule={rule!r} at {line}:{col} with {text!r} in the message, got {[str(e) for e in errs]}"
        ok += 1
    print(f"test_message_rows: {ok} checker rows of EXPECTED-MSG.tsv say what to write; {n_fixed} corrected programs are clean")
    return ok


def test_valid_programs():
    """Every program under t/malformed/msg/valid/ is valid: it parses and check_wf says nothing. These are the
    programs a lowering must still type (a quantifier's variable is not in the scope the lowering gives), and an
    identifier spelled like a keyword of another language that t does not have."""
    paths = sorted(glob.glob(os.path.join(MSG_DIR, "valid", "*.t")))
    assert paths
    for p in paths:
        errs = surface.check_file(p)
        assert errs == [], f"{os.path.basename(p)} is valid but gets {[str(e) for e in errs]}"
    print(f"test_valid_programs: {len(paths)} valid programs, all clean")


def test_hand_written_json():
    """check_wf on JSON written by hand, with a call or a constructor missing a field or with a field of the
    wrong kind, reports an error and does not raise."""
    base = {"t": 1, "name": "f", "params": [{"name": "x", "type": "int"}],
            "returns": [{"name": "r", "type": "int"}], "requires": [], "ensures": [],
            "body": [{"assign": ["r", {"var": "x"}]}]}
    cases = {
        "call without args": {"call": {"fun": "g"}},
        "call with args that is no list": {"call": {"fun": "g", "args": 5}},
        "string-library name with no args": {"call": {"fun": "count"}},
        "ctor whose name is a dict": {"ctor": {"dtype": "s", "name": {"x": 1}, "args": []}},
        "ctor whose args are None": {"ctor": {"dtype": "sum", "name": "sum", "args": None}},
        "ctor whose name is a list": {"ctor": {"dtype": "s", "name": ["sum"], "args": []}},
    }
    for label, expr in cases.items():
        task = copy.deepcopy(base)
        task["ensures"] = [{"op": "==", "args": [{"var": "r"}, expr]}]
        errs = check_wf.check_wf(task)
        assert errs, f"{label}: no error reported"
    print(f"test_hand_written_json: {len(cases)} hand-written malformed calls and constructors, no exception")


def test_types_do_not_depend_on_messages():
    """A subexpression with a name missing from its scope gets the type it always got. The lowerings type
    `x in s[0..k]` and `s[0..k]` with k outside the scope; the slice's type is seq, not None."""
    task = surface.parse_file(os.path.join(MSG_DIR, "valid", "spark-member.t"))
    slices = [n for n in _walk(task) if isinstance(n, dict) and n.get("op") == "slice"]
    assert slices, "the fixture has no slice"
    t, _errs = check_wf.expression_type(slices[0], {"s": "seq", "x": "int"})
    assert t == "seq", f"a slice with k missing from the scope has type {t!r}, want 'seq'"
    print("test_types_do_not_depend_on_messages: the slice keeps its type with k out of scope")


def _walk(x):
    yield x
    if isinstance(x, dict):
        for v in x.values():
            yield from _walk(v)
    elif isinstance(x, list):
        for v in x:
            yield from _walk(v)


def test_no_position_falls_back():
    """check_wf(task) with no positions argument returns exactly what it
    always did -- a list[str], each "message [SPEC: rule]" -- so any
    existing caller (fuzz_lower.py, grade.py, test_check_wf.py) is
    unaffected by check_wf growing position-awareness."""
    task = surface.parse(
        "t 1 task f(x: int) returns (r: int) ensures true { r := true }")
    errs = check_wf.check_wf(task)
    assert errs, "expected at least the assign-type error"
    assert all(isinstance(e, str) for e in errs), errs
    assert all(" [SPEC: " in e and not e.startswith("<string>:")
              for e in errs), errs
    print(f"test_no_position_falls_back: {len(errs)} error(s), "
          f"plain strings, no position on any of them")


def test_well_formed_tasks_clean():
    """Every committed task in t/tasks/*.t is well-formed under
    check_wf.py's own logic (not just fuzz_lower.py's re-export): zero
    errors on all of them, read through tasks_io as the rest of the tree
    does (ROADMAP 14.1: tasks live as .t files, the JSON derived)."""
    paths = sorted(glob.glob(os.path.join(HERE, "tasks", "*.t")))
    assert paths
    bad = []
    for p in paths:
        task = tasks_io.load_task(p)
        errs = check_wf.check_wf(task)
        if errs:
            bad.append((p, errs))
    assert not bad, bad
    print(f"test_well_formed_tasks_clean: {len(paths)} committed tasks, 0 check_wf errors")


def main():
    n_rows = test_coverage_matches_rules()
    n_each = test_each_row()
    test_message_rows()
    test_valid_programs()
    test_hand_written_json()
    test_types_do_not_depend_on_messages()
    test_no_position_falls_back()
    test_well_formed_tasks_clean()
    print(f"OK: {n_rows} rules covered by {n_each} malformed .t files, "
          f"{len(UNREACHABLE)} rules unreachable through valid syntax")


if __name__ == "__main__":
    main()
