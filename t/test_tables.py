#!/usr/bin/env python3
"""test_tables.py: SPEC.md "Memory (v1)", refs and tables: the notation, the checker, the interpreter, the input
worlds, the twins, where each lowering owes `p != null`, and what each refuses by name.
Standard library only, no kernel runs."""
from __future__ import annotations

import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import check_wf  # noqa: E402
import harness  # noqa: E402
import interp  # noqa: E402
import surface  # noqa: E402
import tasks_io  # noqa: E402
import tlib  # noqa: E402
import to_python  # noqa: E402
import tshape  # noqa: E402

CHECKS = 0
TASKS = ("mem_write_two", "mem_frame", "mem_two_steps", "mem_swap_val", "mem_push_front", "mem_list_sum",
         "mem_list_set_all", "mem_reverse")
FOUR = ("dafny", "verus", "fstar", "lean")


def ok(cond, what):
    global CHECKS
    CHECKS += 1
    if not cond:
        print("FAIL:", what)
        sys.exit(1)


def load(name: str) -> dict:
    return tasks_io.load_task(str(HERE / "tasks" / f"{name}.t"))


def errors(src: str) -> list:
    return check_wf.check_wf(surface.parse(src))


def refused(src: str, rule: str, what: str):
    errs = errors(src)
    ok(any(check_wf.RULES[rule] in e for e in errs), f"{what}: refused under {rule}, got {errs}")


def task(params: str, body: str = "  r := 0;\n", clauses: str = "  ensures true\n", extra: str = "",
         ret: str = "r: int") -> str:
    return f"t 1\ntask f({params}) returns ({ret})\n{clauses}{extra}{{\n{body}}}\n"


P = "v: table, w: table<ref>, p: ref, q: ref, s: seq<ref>, n: int"


def test_notation():
    for name in TASKS:
        t = load(name)
        ok(check_wf.check_wf(t) == [], f"{name} is well-formed: {check_wf.check_wf(t)}")
        ok(surface.parse(surface.print_task(t)) == t, f"{name} prints and parses back")
    src = task(P, clauses="  modifies v\n  ensures p != null ==> unchanged v except p, w[q]\n"
                          "  ensures (unchanged v except in s[0..1]) and w[p] == null\n"
                          "  ensures old(v[p]) == old(v)[p]\n  ensures [p, q] == s\n")
    t = surface.parse(src)
    ok(t["params"][1]["type"] == {"table": "ref"} and t["params"][4]["type"] == {"seq": "ref"}, "the types")
    ok(t["ensures"][0]["args"][1] == {"unchanged": {"table": "v", "except": [
        {"var": "p"}, {"op": "at", "args": [{"var": "w"}, {"var": "q"}]}]}}, "unchanged except")
    ok("in" in t["ensures"][1]["args"][0]["unchanged"], "unchanged except in")
    ok(surface.parse(surface.print_task(t)) == t, "every form prints and parses back")
    named = surface.parse(task("unchanged: int, except: int, ref: int, table: int",
                               clauses="  ensures unchanged == except + ref + table\n"))
    ok(check_wf.check_wf(named) == [], "the contextual words stay names")
    try:
        surface.parse(task("null: int"))
        ok(False, "null is a keyword")
    except surface.SurfaceError:
        ok(True, "null is a keyword")
    try:
        surface.parse("t 1\ntask f(v: table) returns (r: int)\n  ensures true\nmethod m(v: table) returns (z: int)\n"
                      "  modifies v\n  ensures true\n{\n  z := 0;\n}\n{\n  r := 0;\n}\n")
        ok(False, "a method's modifies is refused")
    except surface.SurfaceError as e:
        ok("not supported yet" in str(e), f"refused by name: {e}")


def test_checker():
    refused(task("p: ref", ret="r: (ref, int)", body="  r := (p, 0);\n"), "ref-place", "a ref in a pair")
    refused(task("p: ref", body="  r := card({p});\n"), "ref-place", "a set of refs")
    refused(task("p: ref", body="  r := len([(p, 1)]);\n"), "ref-place", "a ref in a tuple display")
    refused(task("s: seq<(ref, int)>"), "ref-place", "a seq of pairs holding refs")
    refused("datatype D = K(x: ref)\n" + task("p: int"), "ref-place", "a datatype field")
    refused(task("v: table", clauses="  ensures v[0] == 0\n"), "ref-read", "an int as an address")
    refused(task("s: seq<ref>", clauses="  ensures forall x in s . x != null\n"), "ref-quant",
            "a quantifier over refs")
    for what, src in {
        "a table result": task("v: table", ret="r: table", body="  r := v;\n"),
        "a table local": task("v: table", body="  var u: table := v;\n  r := 0;\n"),
        "a table in a seq": task("s: seq<table>"),
    }.items():
        refused(src, "table-place", what)
    for what, src in {
        "two tables compared": task("v: table, u: table", clauses="  ensures v == u\n"),
        "old table compared": task("v: table", clauses="  ensures old(v) == v\n"),
        "a table assigned whole": task("v: table, u: table", body="  v := u;\n  r := 0;\n",
                                       clauses="  modifies v\n  ensures true\n"),
        "a table's length": task("v: table", clauses="  ensures len(v) == 0\n"),
        "an updated table": task("v: table, p: ref", clauses="  ensures v[p := 1][p] == 1\n"),
        "a table in an ite": task("v: table, u: table, p: ref",
                                  clauses="  ensures (if p == null then v else u)[p] == 0\n"),
    }.items():
        refused(src, "table-value", what)
    write = "  v[p] := 1;\n  r := 0;\n"
    refused(task("v: table, p: ref", body=write), "table-write", "a write not in modifies")
    refused(task("v: table, p: ref, u: table", body=write, clauses="  modifies u\n  ensures true\n"),
            "table-write", "a write to the table modifies does not name")
    refused(task("v: table<ref>, p: ref", body=write, clauses="  modifies v\n  ensures true\n"), "table-write",
            "an int into a table of refs")
    refused(task("v: table, p: int", body=write, clauses="  modifies v\n  ensures true\n"), "table-write",
            "an int as a written address")
    refused("t 1\ntask f(v: table, p: ref) returns (r: int)\n  ensures true\n"
            "method m(u: table, a: ref) returns (z: int)\n  ensures true\n{\n  u[a] := 1;\n  z := 0;\n}\n"
            "{\n  r := 0;\n}\n", "table-method", "a method that writes a table")
    refused("t 1\ntask f(v: table, p: ref, n: int) returns (r: int)\n  modifies v\n  requires n >= 0\n"
            "  ensures true\n  decreases n\n{\n  if n == 0 {\n    r := 0;\n  } else {\n    r := f(v, p, n - 1);\n"
            "  }\n}\n", "table-call", "a task that writes a table and calls itself")
    refused(task(P, clauses="  requires unchanged v except p\n  ensures true\n"), "old-position", "in a requires")
    refused(task(P, extra="spec fun g(u: table, a: ref): bool\n= unchanged u except a\n"), "old-position",
            "in a spec function")
    refused(task(P, clauses="  ensures unchanged n except p\n"), "unchanged", "not a table")
    refused(task(P, clauses="  ensures unchanged v except n\n"), "unchanged", "an int exception")
    refused(task(P, clauses="  ensures unchanged v except in [n]\n"), "unchanged", "a seq of ints")
    refused(task(P, clauses="  ensures p < q\n"), "cmp-int", "refs are not ordered")
    refused(task(P, clauses="  ensures p + 1 == q\n"), "arith-int", "no arithmetic on refs")
    refused(task(P, clauses="  ensures p == 0\n"), "eq-types", "a ref is not an int")
    refused(task(P, clauses="  ensures null == 0\n"), "eq-types", "nor is null")
    refused(task(P, body="  r := p;\n"), "assign-type", "a ref into an int")
    ok(errors(task(P, clauses="  ensures w[p] != q or p == null\n")) == [], "refs compare")


def evaluate(expr: str, env: dict):
    return interp.ev(surface.parse_expr(expr), env, {}, interp.St())


def test_interpreter():
    A, B, C = interp.Ref(1), interp.Ref(2), interp.Ref(3)
    t = load("mem_swap_val")
    for p, q in ((A, B), (A, A)):
        env = {"vals": interp.Table.of(0, {A: 5, B: 6}), "p": p, "q": q, "done": None}
        env[interp.OLD_KEY] = {"vals": env["vals"]}
        interp.exec_body(t["body"], env, {}, interp.St())
        ok(all(interp.ev(c, env, {}, interp.St()) for c in t["ensures"]), f"swap, p={p.n} q={q.n}: the contract")
    ok(env["vals"].get(A) == 5, "swapping a cell with itself")
    t = load("mem_write_two")
    env = {"vals": interp.Table(0), "p": A, "q": A, "done": None, interp.OLD_KEY: {"vals": interp.Table(0)}}
    interp.exec_body(t["body"], env, {}, interp.St())
    ok(env["vals"].get(A) == 2, "aliasing is equality of addresses: the second write wins")
    for what, run in (("read", lambda: evaluate("v[null]", {"v": interp.Table(0)})),
                      ("write", lambda: interp.exec_body([{"aset": ["v", {"null": True}, {"int": 1}]}],
                                                         {"v": interp.Table(0)}, {}, interp.St())),
                      ("old", lambda: evaluate("old(v[p])", {"v": interp.Table(0), "p": interp.NULL,
                                                             interp.OLD_KEY: {"v": interp.Table(0)}}))):
        try:
            run()
            ok(False, f"a {what} through null is undefined")
        except interp.Undef:
            ok(True, f"a {what} through null is undefined")
    ok(evaluate("p != null ==> v[p] == 0", {"v": interp.Table(0), "p": interp.NULL}) is True, "a guarded read")
    cycle = {"nexts": interp.Table.of(interp.NULL, {A: B, B: A})}
    ok(evaluate("nexts[nexts[p]] == p", {**cycle, "p": A}), "a cycle")
    try:
        walk = load("mem_list_set_all")
        env = {"vals": interp.Table(1), "nexts": cycle["nexts"], "h": A, "q": A, "path": (), "steps": None}
        interp.exec_body(walk["body"], env, {}, interp.St())
        ok(False, "a walk around a cycle never ends")
    except interp.Budget:
        ok(True, "a walk around a cycle never ends")
    two = {"v": interp.Table(0), "u": interp.Table(0), "p": A}
    interp.exec_body(surface.parse(task("v: table, u: table, p: ref", body="  v[p] := 3;\n  r := u[p];\n",
                                        clauses="  modifies v\n  ensures true\n"))["body"], two, {}, interp.St())
    ok(two["r"] == 0 and two["v"].get(A) == 3 and two["u"] == interp.Table(0), "two tables are two memories")
    old = interp.Table.of(0, {A: 1})
    env = {"v": old.put(B, 2), "p": A, "q": B, "s": (B,), interp.OLD_KEY: {"v": old}}
    ok(evaluate("unchanged v except q", env) and evaluate("unchanged v except in s", env), "one cell changed")
    ok(not evaluate("unchanged v except p", env) and not evaluate("unchanged v except in s[0..0]", env),
       "a changed cell left out")
    ok(evaluate("old(v[q]) == 0", env) and evaluate("old(v)[q] == 0", env) and evaluate("v[q] == 2", env), "old")
    nexts = interp.Table.of(interp.NULL, {A: C})
    changed = {"v": interp.Table(0).put(B, 7), "w": nexts.put(A, B), "p": A,
               interp.OLD_KEY: {"v": interp.Table(0), "w": nexts}}
    ok(not evaluate("unchanged v except w[p]", changed), "an exception reads its table at entry")
    ok(interp.Table.of(0, {A: 0}) == interp.Table(0), "one map, one value")


def test_worlds_and_twins():
    for name in TASKS:
        t = load(name)
        ref = interp.Reference(t)
        ok(len(ref.points) > 20, f"{name}: the worlds meet `requires` ({len(ref.points)} points)")
        ok(harness.real_witness(t) is None, f"{name}: the body meets its contract on every world")
        tw, op, w = harness.twin_for(t)
        ok(tw is not None and w.get("_ens") is True, f"{name}: a twin that breaks the contract: {op} {w}")
    points = [e for e, _ in interp.Reference(load("mem_swap_val")).points]
    ok(any(e["p"] == e["q"] for e in points) and any(e["p"] != e["q"] for e in points), "aliased and not")
    lad = list(interp.domain(load("mem_reverse"), interp._names(load("mem_reverse"))))
    ok(any(e["h"] == interp.NULL for e in lad), "null among the worlds")
    ok(any(e["nexts"].get(e["nexts"].get(e["h"])) == e["h"] for e in lad if e["h"] != interp.NULL), "a cycle among them")
    ok(any(len(e["path"]) >= 3 for e, _ in interp.Reference(load("mem_reverse")).points), "a path of three")
    body = load("mem_push_front")["body"]
    moved = list(harness._c_drop_write(body, [("vals", "table"), ("nexts", {"table": "ref"})]))
    ok(len(moved) == 2 and all(len(b) == len(body) - 1 for b in moved), "drop-write drops each write")
    two = [{"aset": ["a", {"var": "p"}, {"int": 1}]}, {"aset": ["b", {"var": "p"}, {"int": 2}]}]
    ok(len(list(harness._c_wrong_field(two, [("a", "table"), ("b", "table")]))) == 2, "wrong-field moves a write")


# ---------------------------------------------------------------------------
# Where each lowering owes `p != null`, one program per position.

HEAD = "t 1\ntask o(vals: table, p: ref, n: int) returns (r: int)\n  requires n >= 0\n"
LOOP = ("  ensures r == n\n{\n  r := 0;\n  while r < n\n    invariant 0 <= r and r <= n\n%s    decreases n - r\n  {\n"
        "%s    r := r + 1;\n  }\n}\n")
ZERO = "{\n  r := 0;\n}\n"
# position -> (source after HEAD, the Dafny line, the Verus proof fn, the Lean theorem)
POSITIONS = {
    "code": ("  ensures r == r\n{\n  r := vals[p];\n}\n", r"r := t_rd\(vals, p\);", "o", "o_t_wfbody"),
    "local": ("  ensures r == 0\n{\n  var y: int := vals[p];\n  r := 0;\n}\n", r"var y: int := t_rd\(vals, p\);",
              "o", "o_t_wfbody"),
    "write": ("  modifies vals\n  ensures r == 0\n{\n  vals[p] := 1;\n  r := 0;\n}\n",
              r"t_cur_vals := t_wr\(t_cur_vals, p, 1\);", "o", "o_t_wfbody"),
    "if": ("  ensures r == 0\n{\n  if vals[p] == 0 {\n    r := 0;\n  } else {\n    r := 0;\n  }\n}\n",
           r"if \(t_rd\(vals, p\) == 0\)", "o", "o_t_wfbody"),
    "requires": ("  requires vals[p] == 0\n  ensures r == 0\n" + ZERO, r"requires \(t_rd\(vals, p\) == 0\)",
                 "t_wf_o_req1", "o_t_wf1"),
    "ensures": ("  ensures vals[p] == vals[p]\n" + ZERO, r"ensures \(t_rd\(vals, p\) == t_rd\(vals, p\)\)",
                "t_wf_o_ens0", "o_t_wf1"),
    "quantifier": ("  ensures forall k in [0, 1) . vals[p] == k\n" + ZERO, r"ensures \(forall k.*t_rd\(vals, p\)",
                   "t_wf_o_ens0", "o_t_wf1"),
    "old": ("  ensures old(vals[p]) == 0\n" + ZERO, r"ensures \(t_rd\(vals, p\) == 0\)", "t_wf_o_ens0",
            "o_t_wf1"),
    "invariant": (LOOP % ("    invariant vals[p] == vals[p]\n", ""),
                  r"invariant \(t_rd\(vals, p\) == t_rd\(vals, p\)\)", "t_wf_o_l0_inv1", "o_t_wf1"),
    "loop body": ("  modifies vals\n" + LOOP % ("", "    vals[p] := r;\n"),
                  r"t_cur_vals := t_wr\(t_cur_vals, p, r\);", "t_lp_o_0", "o_t_wf1"),
    "spec fun": ("  ensures r == 0\nspec fun g(v: table, p: ref): int\n= v[p]\n" + ZERO, r"^  t_rd\(v, p\)$",
                 "t_wf_o_fn_g", "g_s_wf"),
    "lemma requires": ("  ensures r == 0\nlemma l(v: table, p: ref)\n  requires v[p] == 0\n  ensures true\n{\n}\n"
                       + ZERO, r"requires \(t_rd\(v, p\) == 0\)", "t_wf_l_clause0", "l_l_wf1"),
    "lemma ensures": ("  ensures r == 0\nlemma l(v: table, p: ref)\n  ensures v[p] == v[p]\n{\n}\n" + ZERO,
                      r"ensures \(t_rd\(v, p\) == t_rd\(v, p\)\)", "t_wf_l_clause0", "l_l_wf1"),
    "method body": ("  ensures r == 0\nmethod m(v: table, p: ref) returns (z: int)\n  ensures true\n{\n"
                    "  z := v[p];\n}\n" + ZERO, r"z := t_rd\(v, p\);", "m", "m_t_wfbody"),
    "return": ("  ensures r == r\n{\n  return vals[p];\n}\n", r"r := t_rd\(vals, p\);", "o", "o_t_wfbody"),
    "while": ("  ensures r >= 0\n{\n  r := 0;\n  while r < n and vals[p] == 0\n    invariant 0 <= r\n"
              "    decreases n - r\n  {\n    r := r + 1;\n  }\n}\n", r"while .*t_rd\(vals, p\)", "t_lp_o_0",
              "o_t_wf1"),
    "loop measure": ("  ensures r == n\n{\n  r := 0;\n  while r < n\n    invariant 0 <= r and r <= n\n"
                     "    decreases n - r + (vals[p] - vals[p])\n  {\n    r := r + 1;\n  }\n}\n",
                     r"decreases .*t_rd\(vals, p\)", "t_lp_o_0", "o_t_wf1"),
    "lemma argument": ("  ensures r == 0\nlemma l(x: int)\n  ensures true\n{\n}\n{\n  l(vals[p]);\n  r := 0;\n}\n",
                       r"l\(t_rd\(vals, p\)\);", "o", "o_t_wfbody"),
    "lemma body": ("  ensures r == 0\nlemma l(v: table, p: ref)\n  ensures true\n{\n  assert v[p] == v[p];\n}\n"
                   + ZERO, r"assert \(t_rd\(v, p\)", "l", "l_l"),
    "method requires": ("  ensures r == 0\nmethod m(v: table, p: ref) returns (z: int)\n  requires v[p] == 0\n"
                        "  ensures true\n{\n  z := 0;\n}\n" + ZERO, r"requires \(t_rd\(v, p\) == 0\)",
                        "t_wf_m_req0", "m_t_wf1"),
    "method ensures": ("  ensures r == 0\nmethod m(v: table, p: ref) returns (z: int)\n  ensures v[p] == v[p]\n"
                       "{\n  z := 0;\n}\n" + ZERO, r"ensures \(t_rd\(v, p\) == t_rd\(v, p\)\)", "t_wf_m_ens0",
                       "m_t_wf1"),
}


def verus_unit(src: str, name: str) -> str:
    """The proof fn `name` of a Verus file."""
    found = re.search(r"^proof fn %s\(.*?^\}" % re.escape(name), src, re.M | re.S)
    return found.group(0) if found else ""


def lean_unit(src: str, name: str) -> str:
    found = re.search(r"^theorem %s\b.*?(?=^(theorem|def|#print)\b|\Z)" % re.escape(name), src, re.M | re.S)
    return found.group(0) if found else ""


def test_obligations():
    for where, (rest, dafny_line, verus_fn, lean_thm) in POSITIONS.items():
        t = surface.parse(HEAD + rest)
        ok(check_wf.check_wf(t) == [], f"{where}: well-formed: {check_wf.check_wf(t)}")
        src = tlib.lower(t, "dafny")
        ok("function t_rd(f: int -> int, p: int): int\n  requires p != 0" in src
           and "function t_wr(f: int -> int, p: int, v: int): int -> int\n  requires p != 0" in src,
           f"{where}: Dafny's preconditions")
        ok(any(re.search(dafny_line, line.strip() if not dafny_line.startswith("^") else line)
               for line in src.splitlines()), f"{where}: Dafny reads through t_rd:\n{src}")
        src = tlib.lower(t, "fstar")
        ok("let t_rd (f: int -> int) (p: int{p <> 0})" in src and "let t_wr (f: int -> int) (p: int{p <> 0})" in src,
           f"{where}: F*'s refinements")
        uses = len(re.findall(r"\(t_(rd|wr) ", src))
        ok(uses >= 1, f"{where}: F* reads or writes through the refined definitions:\n{src}")
        src = tlib.lower(t, "verus")
        unit = verus_unit(src, verus_fn)
        ok(re.search(r"assert\(.*\(p != \(0int\)\)", unit), f"{where}: Verus owes p != 0 in {verus_fn}:\n{src}")
        src = tlib.lower(t, "lean")
        unit = lean_unit(src, lean_thm)
        ok("p ≠ (0 : Int)" in unit, f"{where}: Lean owes p != 0 in {lean_thm}:\n{src}")


def test_no_guard_no_extra_obligation():
    # an exception that is a plain ref reads nothing, so it may be null; one that reads a table owes its address
    t = surface.parse(HEAD + "  modifies vals\n  ensures unchanged vals except p\n" + ZERO)
    ok("p != (0int)" not in tlib.lower(t, "verus"), "a null exception owes nothing")
    t = surface.parse("t 1\ntask o(vals: table, w: table<ref>, p: ref) returns (r: int)\n  modifies vals\n"
                      "  ensures unchanged vals except w[p]\n{\n  r := 0;\n}\n")
    ok("(p != (0int))" in verus_unit(tlib.lower(t, "verus"), "t_wf_o_ens0"), "Verus: the exception's read")
    ok("p ≠ (0 : Int)" in lean_unit(tlib.lower(t, "lean"), "o_t_wf1"), "Lean: the exception's read")
    ok("t_rd(w, p)" in tlib.lower(t, "dafny") and "(t_rd w p)" in tlib.lower(t, "fstar"), "Dafny, F*")


def test_lowering_shapes():
    for name in TASKS:
        t = load(name)
        for k in FOUR:
            src = tlib.lower(t, k)
            ok(src, f"{name}: {k} lowers")
            tw, _op, _w = harness.twin_for(t)
            ok(tlib.lower(t, k, twin_body=True), f"{name}: {k} lowers the twin")
    src = tlib.lower(load("mem_reverse"), "lean")
    ok("def t_at (s : List Int) (i : Int) : Int" in src and "(t_at path" in src and "path[" not in src,
       "Lean reads a seq of refs by a total function")
    src = tlib.lower(load("mem_reverse"), "fstar")
    ok("Seq.index path" in src, "F* reads a seq of refs with Seq.index, whose own refinement owes the index")
    two = surface.parse(task("v: table, u: table, p: ref", clauses="  requires p != null\n"
                             "  modifies v\n  ensures r == u[p]\n", body="  v[p] := 1;\n  r := u[p];\n"))
    ok("requires v != u" not in tlib.lower(two, "dafny"), "two tables are two parameters, nothing said about them")
    plain = load("swap_at")
    ok(tshape.desugar_tables(plain, plain["body"], None)[0] is plain, "a task without refs is left alone")
    clash = surface.parse(task("v: table, t_rd: ref", clauses="  requires t_rd != null\n  ensures r == v[t_rd]\n",
                               body="  r := v[t_rd];\n"))
    for k in FOUR:
        ok("t_u_t_rd" in tlib.lower(clash, k), f"{k}: a name of the task does not capture an emitted one")


def framed(exc: str) -> str:
    """A task whose ensures holds by its second half unless the frame's exceptions are undefined."""
    return ("t 1\ntask f(v: table, w: table<ref>, p: ref, q: ref, s: seq<ref>, n: int, m: int) returns (r: int)\n"
            "  modifies v\n  requires q != null\n  requires 0 <= m\n"
            f"  ensures (unchanged v except in {exc}) or v[q] == 1\n{{\n  v[q] := 1;\n  r := 0;\n}}\n")


def test_sliced_frame_owes_its_slice():
    for exc in ("[w[p]][0..m]", "s[0..m]", "s[n..m]", "s[0..n][0..m]"):
        t = surface.parse(framed(exc))
        src = tlib.lower(t, "dafny")
        ok("predicate t_rng(lo: int, hi: int, n: int)\n  requires 0 <= lo <= hi <= n" in src, f"{exc}: Dafny's bounds")
        ok(re.search(r"\(t_rng\(.*\) && \(forall t_a", src), f"{exc}: Dafny, beside the frame:\n{src}")
        src = tlib.lower(t, "fstar")
        ok("let t_rng (lo: int{0 <= lo}) (hi: int{lo <= hi}) (n: int{hi <= n})" in src, f"{exc}: F*'s bounds")
        ok(re.search(r"\(\(t_rng .*\) ==> \(forall \(t_a:int\)", src), f"{exc}: F*, beside the frame:\n{src}")
    # the length is of the slice's own sequence as written, so what it reads is read
    src = tlib.lower(surface.parse(framed("[w[p]][0..m]")), "dafny")
    ok(re.search(r"t_rng\(0, m, \|\[t_rd\(w, p\)\]\|\)", src), f"the sequence is evaluated:\n{src}")
    # an exception that is not a slice needs no such conjunct
    ok("t_rng" not in tlib.lower(load("mem_two_steps"), "dafny"), "no slice, no bounds definition")
    ok("t_rng" not in tlib.lower(surface.parse(framed("s")), "fstar"), "a whole sequence")


def test_unused_measure_is_checked():
    head = "t 1\ntask f(v: table, p: ref, n: int) returns (r: int)\n  ensures r == g(v, p, n)\n"
    for dec, kind in (("v[a]", "int"), ("k / n", "int")):
        src = tlib.lower(surface.parse(head + "spec fun g(v: table, a: ref, k: int): int\n  decreases "
                                       + dec.replace("/ n", "/ k") + "\n= 1\n{\n  r := 1;\n}\n"), "fstar")
        ok(re.search(r"^let t_measure_of_g \(v:int -> int\) \(a:int\) \(k:int\) : Tot %s = " % kind, src, re.M),
           f"F* checks the measure {dec} of a function that never calls itself:\n{src}")


def test_exit_from_a_loop_that_writes():
    src = tlib.lower(surface.parse(
        "t 1\ntask f(v: table, p: ref, n: int) returns (r: int)\n  modifies v\n  requires p != null\n"
        "  requires n >= 0\n  ensures r >= 0\n{\n  r := 0;\n  while r < n\n    invariant 0 <= r and r <= n\n"
        "    decreases n - r\n  {\n    v[p] := r;\n    if r == 3 {\n      return r;\n    } else {\n    }\n"
        "    r := r + 1;\n  }\n}\n"), "verus")
    ok("(|t_x: int| 0int)" in src, "Verus has a placeholder table for a return inside a loop")


def test_worlds_hold_null_and_low_ints():
    t = surface.parse(task("v: table, p: ref, s: seq<ref>", clauses="  ensures r == 0\n"))
    points = list(interp.domain(t, interp._names(t)))
    ok(any(interp.NULL in e["s"] for e in points), "a null inside a sequence of refs is among the inputs")
    ok(any(x < -10 for e in points for _, x in e["v"].items), "a table entry far below zero is among the inputs")


# Methods in a task with tables, as a translated C function has them. A call owes the callee's requires and gives its
# ensures and nothing else.
READ = ("method mem_read(l: table, p: ref) returns (z: int)\n  requires p != null\n  requires l[p] != 0\n"
        "  ensures z == 0\n{\n  z := 0;\n}\n")
WRITE = ("method mem_write(l: table, p: ref) returns (z: int)\n  requires p != null\n  requires l[p] == 1\n"
         "  ensures z == 0\n{\n  z := 0;\n}\n")
ADD = ("method i32_add(a: int, b: int) returns (z: int)\n"
       "  requires -2147483648 <= a + b and a + b <= 2147483647\n  ensures z == a + b\n{\n  z := a + b;\n}\n")
NEXT = ("method next_of(nexts: table<ref>, p: ref) returns (z: ref)\n  requires p != null\n"
        "  ensures z == nexts[p]\n{\n  z := nexts[p];\n}\n")
GET = ("method cell_at(v: table, p: ref) returns (z: int)\n  requires p != null\n  ensures z == v[p]\n"
       "{\n  z := v[p];\n}\n")
PATH = ("  requires forall k in [0, len(path)) . path[k] != null\n"
        "  requires forall a in [0, len(path)) . forall b in [0, len(path)) . a != b ==> path[a] != path[b]\n"
        "  requires forall k in [0, len(path) - 1) . nexts[path[k]] == path[k + 1]\n"
        "  requires len(path) == 0 or nexts[path[len(path) - 1]] == null\n"
        "  requires len(path) == 0 ==> h == null\n  requires len(path) > 0 ==> h == path[0]\n")


def program(params: str, ret: str, clauses: str, methods: str, body: str) -> str:
    return f"t 1\ntask f({params}) returns ({ret})\n{clauses}{methods}{{\n{body}}}\n"


LIVE_P = "  requires p != null\n  requires live[p] != 0\n"
RIGHT_WITH_METHODS = {
    "reader": program("live: table, val: table, p: ref", "r: int", LIVE_P + "  ensures r == val[p]\n", READ,
                      "  var c: int := mem_read(live, p);\n  r := val[p];\n"),
    "add": program(
        "live: table, val: table, p: ref, q: ref", "r: int",
        LIVE_P + "  requires q != null\n  requires live[q] != 0\n"
        "  requires -1000 <= val[p] and val[p] <= 1000\n  requires -1000 <= val[q] and val[q] <= 1000\n"
        "  ensures r == val[p] + val[q]\n", READ + ADD,
        "  var c: int := mem_read(live, p);\n  var d: int := mem_read(live, q);\n"
        "  r := i32_add(val[p], val[q]);\n"),
    "write": program(
        "live: table, val: table, p: ref, x: int", "r: int",
        "  modifies val\n  requires p != null\n  requires live[p] == 1\n  ensures val[p] == x\n"
        "  ensures unchanged val except p\n  ensures r == 0\n", WRITE,
        "  r := mem_write(live, p);\n  val[p] := x;\n"),
    "ref_result": program(
        "live: table, nexts: table<ref>, p: ref", "r: ref",
        LIVE_P + "  requires nexts[p] != null\n  ensures r == nexts[nexts[p]]\n", READ + NEXT,
        "  var c: int := mem_read(live, p);\n  var q: ref := next_of(nexts, p);\n  r := next_of(nexts, q);\n"),
    "walk": program(
        "live: table, nexts: table<ref>, h: ref, path: seq<ref>", "steps: int",
        PATH + "  requires forall k in [0, len(path)) . live[path[k]] != 0\n  ensures steps == len(path)\n",
        READ + NEXT,
        "  var p: ref := h;\n  steps := 0;\n  while p != null\n    invariant 0 <= steps and steps <= len(path)\n"
        "    invariant p == (if steps < len(path) then path[steps] else null)\n    decreases len(path) - steps\n"
        "  {\n    var c: int := mem_read(live, p);\n    p := next_of(nexts, p);\n    steps := steps + 1;\n  }\n"),
    "after_write": program(
        "val: table, p: ref", "r: int", "  modifies val\n  requires p != null\n  ensures r == 1\n", GET,
        "  val[p] := 1;\n  r := cell_at(val, p);\n"),
    "same_table_twice": program(
        "val: table, p: ref", "r: int", "  requires p != null\n  ensures r == 0\n",
        "method minus(a: table, b: table, p: ref) returns (z: int)\n  requires p != null\n"
        "  ensures z == a[p] - b[p]\n{\n  z := a[p] - b[p];\n}\n", "  r := minus(val, val, p);\n"),
    "recursion": program(
        "val: table, n: int", "r: int", "  requires n >= 0\n  ensures r == 0\n",
        "method down(k: int) returns (z: int)\n  requires k >= 0\n  ensures z == 0\n  decreases k\n{\n"
        "  if k == 0 {\n    z := 0;\n  } else {\n    z := down(k - 1);\n  }\n}\n", "  r := down(n);\n"),
}

# none of these may be proved
WRONG_WITH_METHODS = {
    "null": program("live: table, p: ref", "r: int", "  requires p == null or live[p] != 0\n  ensures r == 0\n",
                    READ, "  r := mem_read(live, p);\n"),
    "dead": program("live: table, p: ref", "r: int", "  requires p != null\n  ensures r == 0\n", READ,
                    "  r := mem_read(live, p);\n"),
    "overflow": program("val: table, a: int, b: int", "r: int",
                        "  requires 0 <= a and a <= 2147483647\n  requires 0 <= b and b <= 2147483647\n"
                        "  ensures r == a + b\n", ADD, "  r := i32_add(a, b);\n"),
    "not_in_ensures": program(
        "val: table, x: int", "r: int", "  ensures r == 0\n",
        "method some(x: int) returns (z: int)\n  ensures z >= 0\n{\n  z := 0;\n}\n", "  r := some(x);\n"),
    "body_breaks_ensures": program(
        "val: table, x: int", "r: int", "  ensures r == 1\n",
        "method one(x: int) returns (z: int)\n  ensures z == 1\n{\n  z := 0;\n}\n", "  r := one(x);\n"),
    "old_table": program("val: table, p: ref", "r: int",
                         "  modifies val\n  requires p != null\n  ensures r == old(val[p])\n", GET,
                         "  val[p] := 1;\n  r := cell_at(val, p);\n"),
    "requires_after_write": program(
        "val: table, p: ref", "r: int", "  modifies val\n  requires p != null\n  requires val[p] == 0\n"
        "  ensures r == 0\n",
        "method zero_at(v: table, p: ref) returns (z: int)\n  requires p != null\n  requires v[p] == 0\n"
        "  ensures z == 0\n{\n  z := 0;\n}\n", "  val[p] := 1;\n  r := zero_at(val, p);\n"),
    "same_table_requires": program(
        "val: table, p: ref", "r: int", "  requires p != null\n  ensures r == 0\n",
        "method differ(a: table, b: table, p: ref) returns (z: int)\n  requires p != null\n"
        "  requires a[p] != b[p]\n  ensures z == 0\n{\n  z := 0;\n}\n", "  r := differ(val, val, p);\n"),
    "same_table_ensures": program(
        "val: table, p: ref", "r: int", "  requires p != null\n  ensures r == 1\n",
        "method differ(a: table, b: table, p: ref) returns (z: int)\n  requires p != null\n  ensures z == 1\n"
        "{\n  if a[p] == b[p] {\n    z := 0;\n  } else {\n    z := 1;\n  }\n}\n", "  r := differ(val, val, p);\n"),
    "unused_contradiction": program(
        "val: table, x: int", "r: int", "  ensures r == 1\n",
        "method never(x: int) returns (z: int)\n  requires x > 0 and x < 0\n  ensures z == 1\n{\n  z := 0;\n}\n",
        "  r := 0;\n"),
    "circular": program(
        "val: table, n: int", "r: int", "  requires n >= 0\n  ensures r == 1\n",
        "method spin(k: int) returns (z: int)\n  requires k >= 0\n  ensures z == 1\n  decreases k\n{\n"
        "  z := spin(k);\n}\n", "  r := spin(n);\n"),
    "null_in_ensures": program(
        "val: table, p: ref", "r: int", "  requires p != null\n  ensures r == 0\n",
        "method peek(v: table, p: ref) returns (z: int)\n  ensures v[p] == v[p]\n  ensures z == 0\n"
        "{\n  z := 0;\n}\n", "  r := peek(val, p);\n"),
}


def test_methods_with_tables():
    for name, src in {**RIGHT_WITH_METHODS, **WRONG_WITH_METHODS}.items():
        t = surface.parse(src)
        ok(check_wf.check_wf(t) == [], f"{name}: well-formed: {check_wf.check_wf(t)}")
        for k in ("framac", "rocq"):
            ok(tlib.lower(t, k), f"{name}: {k} lowers it")
    lower = lambda name, k: tlib.lower(surface.parse(RIGHT_WITH_METHODS[name]), k)
    src = lower("add", "framac")
    ok("int mem_read_t(int *l, int p)" in src and "int i32_add_t(int a, int b)" in src, f"a C function each:\n{src}")
    ok(re.search(r"int t_call\d+ = mem_read_t\(live, p\);", src), f"a call into a fresh variable:\n{src}")
    unit = src[:src.index("int mem_read_t(")].rsplit("/*@", 1)[1]
    ok("requires (l[p] != (0));" in unit and "assigns \\nothing;" in unit and "ensures (\\result == (0));" in unit
       and "base_addr" not in unit and "valid" not in unit, f"the contract of a method:\n{unit}")
    ok("requires \\base_addr(live) != \\base_addr(val);" in src, "the task's tables stay apart")
    src = lower("same_table_twice", "framac")
    ok("base_addr" not in src and "minus_t(val, val, p)" in src, f"one table may be given twice:\n{src}")
    ok("decreases k;" in lower("recursion", "framac"), "a method that calls itself owes its measure")
    src = lower("add", "rocq")
    ok("Definition t_mspec_mem_read (t_mf : (Z -> Z) -> Z -> Z) : Prop" in src, f"a table parameter:\n{src}")
    ok(re.search(r"Theorem f_t_spec :\s+forall \(t_m_mem_read", src), f"the callee is a variable:\n{src}")
    ok("Lemma mem_read_t_closed" in src and "Theorem f_t_closed" in src, "the composed program")


# `div` and `mod` in a task with tables: t's are Euclidean, C's truncate
READ32 = "(v[p] + 2147483648) % 4294967296 - 2147483648"
SEVEN = "  requires p != null\n  requires v[p] == -7\n"
RIGHT_DIVMOD = {
    "typed_read": program("v: table, p: ref", "r: int", f"  requires p != null\n  ensures r == {READ32}\n", "",
                          f"  r := {READ32};\n"),
    "negative": program(
        "v: table, p: ref", "r: int",
        SEVEN + "  ensures r == 2\n  ensures v[p] / 3 == -3 and v[p] / -3 == 3 and v[p] % -3 == 2\n", "",
        "  r := v[p] % 3;\n"),
    "guarded": program("v: table, p: ref, d: int", "r: int", "  requires p != null\n  ensures r == 0 or r == 1\n", "",
                       "  if d != 0 and v[p] % d == 0 {\n    r := 1;\n  } else {\n    r := 0;\n  }\n"),
    "invariant": program(
        "v: table, p: ref, n: int", "r: int", "  requires n >= 0\n  ensures r == (n - 10) % 4\n", "",
        "  var i: int := 0;\n  r := (0 - 10) % 4;\n  while i < n\n    invariant 0 <= i and i <= n\n"
        "    invariant r == (i - 10) % 4\n    decreases n - i\n  {\n    i := i + 1;\n    r := (i - 10) % 4;\n  }\n"),
    "spec_fun": program(
        "v: table, p: ref", "r: int", SEVEN + "  ensures r == half(v, p)\n  ensures r == -4\n",
        "spec fun half(u: table, a: ref): int\n= if a != null then u[a] / 2 else 0\n", "  r := v[p] / 2;\n"),
    "method": program(
        "v: table, p: ref", "r: int", "  requires p != null\n  requires v[p] == -1\n  ensures r == 4\n",
        "method five(x: int) returns (z: int)\n  ensures z == x % 5\n  ensures 0 <= z and z < 5\n"
        "{\n  z := x % 5;\n}\n", "  r := five(v[p]);\n"),
}
WRONG_DIVMOD = {
    "truncating": program("v: table, p: ref", "r: int", SEVEN + "  ensures r == -1\n", "", "  r := v[p] % 3;\n"),
    "zero_in_body": program("v: table, p: ref, d: int", "r: int", "  requires p != null\n  ensures true\n", "",
                            "  r := v[p] % d;\n"),
    "zero_in_ensures": program("v: table, p: ref, d: int", "r: int",
                               "  requires p != null\n  ensures v[p] / d == v[p] / d\n", "", "  r := 0;\n"),
    "zero_in_requires": program(
        "v: table, x: int", "r: int", "  ensures r == 0\n",
        "method m(x: int, d: int) returns (z: int)\n  requires x % d == x % d\n  ensures z == 0\n{\n  z := 0;\n}\n",
        "  r := 0;\n"),
    "wraps": program("v: table, p: ref", "r: int", "  requires p != null\n  requires v[p] == 4294967295\n"
                     "  ensures r == 0\n", "", "  r := v[p] + 1;\n"),
    "out_of_range": program("v: table, p: ref", "r: int", "  requires p != null\n  ensures r == v[p]\n", "",
                            f"  r := {READ32};\n"),
}


def test_divmod_with_tables():
    for name, src in {**RIGHT_DIVMOD, **WRONG_DIVMOD}.items():
        t = surface.parse(src)
        ok(check_wf.check_wf(t) == [], f"{name}: well-formed: {check_wf.check_wf(t)}")
        for k in ("framac", "rocq"):
            ok(tlib.lower(t, k), f"{name}: {k} lowers it")
    src = tlib.lower(surface.parse(RIGHT_DIVMOD["typed_read"]), "framac")
    ok("logic integer t_mod(integer x, integer y)" in src and "ensures (\\result == (t_mod(" in src,
       f"the contract says Euclidean:\n{src}")
    ok("4294967296" not in re.sub(r"(?s)/\*.*?\*/", "", src), f"the code's constants fit an int:\n{src}")
    ok(re.search(r"assert \(+v\[p\] \+ .*\?.*\) == \(t_mod\(", src), f"the C text is tied to t_mod:\n{src}")
    src = tlib.lower(surface.parse(WRONG_DIVMOD["zero_in_body"]), "framac")
    ok(re.search(r"assert .*\(d != 0\)", src), f"a divisor is owed:\n{src}")
    ok("t_mod" not in tlib.lower(load("mem_reverse"), "framac"), "no definition where nothing divides")


# what Frama-C and Rocq refuse by name among the positions above: they would drop a contract nothing states
REFUSED = {"framac": ("lemma",), "rocq": ("lemma",)}


def test_three_obligations():
    for where, (rest, *_) in POSITIONS.items():
        t = surface.parse(HEAD + rest)
        src = tlib.lower(t, "spark")
        ok("function T_Rd (F : T_Table; P : Big_Integer) return Big_Integer is\n     (T_Get (F, P))\n"
           "   with Pre => P /= Big_Integer'(0);" in src
           and "   with Pre => P /= Big_Integer'(0),\n     Post => T_Get (T_Wr'Result, P) = V" in src,
           f"{where}: SPARK's preconditions")
        if where != "lemma body":                  # an assert SPARK cannot place is left out (SPEC.md "Lemmas (v1)")
            ok(re.search(r"T_(Rd|Wr) \((?!F)", src), f"{where}: SPARK reads or writes through them:\n{src}")
        for k, owes in (("framac", r"\(?p != 0\)"), ("rocq", r"\(p <> 0\)\.")):
            if where.startswith(REFUSED[k]):
                try:
                    tlib.lower(t, k)
                    ok(False, f"{where}: {k} refuses")
                except NotImplementedError as e:
                    ok("not lowered yet" in str(e), f"{where}: {k} refuses by name: {e}")
                continue
            src = tlib.lower(t, k)
            ok(re.search(owes, src), f"{where}: {k} owes p != null:\n{src}")


def test_three_shapes():
    for name in TASKS:
        t = load(name)
        tw, _op, _w = harness.twin_for(t)
        for k in ("spark", "framac", "rocq"):
            ok(tlib.lower(t, k) and tlib.lower(t, k, twin_body=True), f"{name}: {k} lowers it and its twin")
    src = tlib.lower(load("mem_list_set_all"), "framac")
    ok("\\valid" not in src and "requires \\base_addr(vals) != \\base_addr(nexts);" in src,
       "Frama-C: tables are different blocks, with no validity claim")
    ok("vals[p] = (0);" in src and "loop assigns p, steps, { vals[t_k] | integer t_k; \\true };" in src,
       "Frama-C writes in place and names the written table's cells")
    ok("vals[t_a] == t_get{Pre}(vals, t_a)" in src and "vals[t_a] == t_get{Old}(vals, t_a)" in src,
       "Frama-C: `unchanged` reads the entry state, inside the loop too")
    early = surface.parse(task("v: table, p: ref", body="  return v[p];\n", clauses="  requires p != null\n"
                                                                                  "  ensures true\n"))
    ok("return r;" not in tlib.lower(early, "framac"), "Frama-C: no dead return after a body that returns")
    # C types a constant that does not fit an int as long and narrows it when it is stored; the lowest int is minus
    # a constant that does not fit either
    for params, sign in (("v: table, p: ref, x: int", "v"), ("x: int", "")):
        for n in (5000000000, -5000000000, 2147483648, -2147483648):
            src = tlib.lower(surface.parse(task(params, body=f"  return x + {n};\n", clauses="  ensures true\n")),
                             "framac")
            code = re.sub(r"(?s)/\*.*?\*/", "", src)
            ok(all(int(d) <= 2147483647 for d in re.findall(r"\b\d+\b", code)),
               f"Frama-C{sign and ' with a table'}: {n} is written in constants that fit an int")
    src = tlib.lower(load("mem_reverse"), "spark")
    ok("Key_Type => Big_Integer" in src and "Ptr" not in src and "array" not in src,
       "SPARK: no bound on the number of refs")
    for name in TASKS[:5]:
        ok("t_path_next" not in tlib.lower(load(name), "rocq"), f"{name}: no path fact without a loop")
    ok("Lemma t_path_next" in tlib.lower(load("mem_list_sum"), "rocq"), "Rocq proves the fact it uses")
    for k in ("spark", "framac", "rocq"):
        plain = tlib.lower(load("swap_at"), k)
        ok("T_Table" not in plain and "t_get" not in plain and "t_path_next" not in plain, f"{k}: no refs, no prelude")


def test_a_table_spec_function_lemma_stands_alone():
    """The termination lemmas come before the definition and call it nowhere, whatever the guard, the arguments
    or the measure say."""
    head = "t 1\ntask f(v: table, k: int) returns (r: int)\n  ensures r == 0\nspec fun g(u: table, k: int, n: int): int\n"
    for spec in ("  decreases n\n= if n <= 0 or n > k then 0 else (if g(u, k, n - 1) == 0 then g(u, k, n) + 1 else 0)\n",
                 "  decreases g(u, k, n)\n= if k <= 0 then 0 else (if n == 1 then g(u, k, g(u, k, 2)) else 0)\n"):
        src = tlib.lower(surface.parse(head + spec + "{\n  r := 0;\n}\n"), "framac")
        start = src.index("logic integer g{L}(")
        lemmas = list(re.finditer(r"lemma g_terminates_\d+\{L\}:(.*?)\*/", src, re.S))
        ok(lemmas and all(m.start() < start for m in lemmas), f"the lemmas come first:\n{src}")
        ok(not any("g{L}(" in m.group(1) or "g(" in m.group(1) for m in lemmas), f"no own call:\n{src}")
        ok(any("integer t_any1" in m.group(1) for m in lemmas), f"an own call stands for any value:\n{src}")


def test_three_frames_and_measures():
    for exc, bounds in (("[w[p]][0..m]", None), ("s[0..m]", "m"), ("s[n..m]", "m")):
        t = surface.parse(framed(exc))
        ok("T_Rng (" in tlib.lower(t, "spark"), f"{exc}: SPARK's bounds")
        if bounds is None:
            try:
                tlib.lower(t, "framac")
                ok(False, "Frama-C refuses a sequence that is not named")
            except NotImplementedError as e:
                ok("not a parameter" in str(e), f"refused by name: {e}")
        else:
            ok(re.search(r"ensures \(\(0 <= .* <= m <= s_n\)\)", tlib.lower(t, "framac")), f"{exc}: Frama-C's bounds")
        ok(re.search(r"<= m /\\ m <= ", tlib.lower(t, "rocq")), f"{exc}: Rocq's bounds")
    head = "t 1\ntask f(v: table, p: ref, n: int) returns (r: int)\n  ensures r == g(v, p, n)\n"
    t = surface.parse(head + "spec fun g(v: table, a: ref, k: int): int\n  decreases v[a]\n= 1\n{\n  r := 1;\n}\n")
    ok("function T_Measure_Of_G " in tlib.lower(t, "spark"), "SPARK checks an unused measure")
    ok("(a != 0)" in tlib.lower(t, "framac"), "Frama-C checks an unused measure")
    ok("(a <> 0)." in tlib.lower(t, "rocq"), "Rocq checks an unused measure")


def test_refusals():
    for name in ("mem_swap_val", "mem_reverse"):
        t = load(name)
        try:
            to_python.translate(t)
            ok(False, "the hand-back refuses tables")
        except to_python.Unsupported as e:
            ok("refs and tables" in str(e), f"refused by name: {e}")
    t = surface.parse(task("v: table, p: ref", clauses="  requires p != null\n  ensures r == len([v[p] for x in "
                                                         "[0, 1)])\n", body="  r := 1;\n"))
    for k in FOUR:
        try:
            tlib.lower(t, k)
            ok(False, f"{k}: a read in a comprehension")
        except NotImplementedError as e:
            ok("comprehension" in str(e), f"{k} refuses by name: {e}")


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"{name}: ok")
    print(f"{CHECKS} checks")
