"""tshape.py: the type shapes a task uses, and which of them a lowering does not carry yet.

SPEC.md "Compositional types (v1)" (2026-10-06) made t's types an algebra: a pair of any two types, tuples, seq<T>
and set<T> over any element type. The seven lowerings carried a fixed list before that day (int, bool, seq, seq<seq>,
a pair of two base types, set, a declared datatype). A lowering that has not yet been written for a shape must
ABSTAIN WITH THE SHAPE NAMED (an honest refusal beats a false verdict), never emit a kernel source
that happens to typecheck as something else. `abstain_unless_carried(task, body, kernel)` is that refusal: it raises
NotImplementedError naming the first shape beyond the list, which run_par.py routes to the ABSTAIN cell. A lowering
that carries a shape removes it from its `carried` set here, so the matrix in AGREEMENT.md says, kernel by kernel,
what is lowered and what is not.
"""
from __future__ import annotations

import copy

V1_PAIR_SIDES = ("int", "bool", "seq")


def shape(t) -> str:
    """A type written as the notation writes it (seq<T>, (T1, T2, ...), set<T>, a datatype's name)."""
    if isinstance(t, dict) and len(t) == 1:
        (kind, inner), = t.items()
        if kind in ("pair", "tuple"):
            return "(%s)" % ", ".join(shape(c) for c in inner)
        if kind in ("seq", "set"):
            return "%s<%s>" % (kind, shape(inner))
        if kind == "map":
            return "map<%s, %s>" % (shape(inner[0]), shape(inner[1]))   # SPEC.md "Maps (v1)" (2026-10-06)
        if kind == "datatype":
            return str(inner)
    return str(t)


def beyond_v1(t) -> str | None:
    """The first sub-shape of `t` outside what every lowering carried before 2026-10-06, named, or None."""
    if t in ("int", "bool", "seq", "set") or t == {"seq": "seq"}:
        return None
    if isinstance(t, dict) and len(t) == 1:
        (kind, inner), = t.items()
        if kind == "datatype":
            return None
        if kind == "pair" and all(c in V1_PAIR_SIDES for c in inner):
            return None
        return shape(t)
    return shape(t)


def declared_types(task: dict, body: list) -> list:
    """Every declared type in the task and this body: params, the return, spec_fun params and results, methods'
    and lemmas' params and returns, and every local `var`."""
    out = [p["type"] for p in task.get("params", [])] + [r["type"] for r in task.get("returns", [])]
    for f in task.get("spec_funs", []):
        out += [p["type"] for p in f.get("params", [])] + [f.get("result")]
    for m in task.get("methods", []) + task.get("lemmas", []):
        out += [p["type"] for p in m.get("params", [])] + [r["type"] for r in m.get("returns", [])]

    def walk(stmts):
        for s in stmts:
            if "var" in s:
                out.append(s["var"]["type"])
            elif "if" in s:
                walk(s["if"]["then"])
                walk(s["if"]["else"])
            elif "while" in s:
                walk(s["while"]["body"])
            elif "par" in s:
                walk(s["par"]["body"])
    walk(body)
    for m in task.get("methods", []):
        walk(m.get("body", []))
    return out


def uses_ops(body: list, task: dict, ops: set) -> set:
    """Which of `ops` the task's expressions use (requires, ensures, spec_funs, the body)."""
    found = set()

    def walk(e):
        if isinstance(e, dict):
            if e.get("op") in ops:
                found.add(e["op"])
            for v in e.values():
                walk(v)
        elif isinstance(e, list):
            for v in e:
                walk(v)
    walk(task.get("requires", []))
    walk(task.get("ensures", []))
    walk(task.get("decreases"))                                     # a measure is lowered text as well
    walk([[f.get("body"), f.get("decreases")] for f in task.get("spec_funs", [])])
    for m in task.get("methods", []) + task.get("lemmas", []):     # their bodies and contracts are lowered too
        walk(m.get("requires", []))
        walk(m.get("ensures", []))
        walk(m.get("decreases"))
        walk(m.get("body", []))
    walk(body)
    return found


def abstain_unless_carried(task: dict, body: list, kernel: str, carried: set = frozenset(),
                           lib: frozenset = frozenset()) -> None:
    """Raise NotImplementedError naming the first declared shape beyond the pre-2026-10-06 list that `kernel`
    does not carry (`carried`: shape strings this lowering handles, as `shape()` writes them, or the wildcard
    "*" when it handles every shape), or the first tuple/proj operator when the kernel carries no tuples."""
    body = body or []   # a lowering is called with body=None for a task whose ladder found no twin (lean's methods probe)
    if "tables" not in carried:
        abstain_on_tables(task, body, kernel)
    if "*" in carried:
        if "real" not in carried:
            abstain_on_reals(task, body, kernel)
        abstain_on_library(task, body, kernel, lib)      # the library is carried by name, never by the wildcard
        return
    for t in declared_types(task, body):
        s = beyond_v1(t)
        if s is not None and s not in carried and not ("tables" in carried and _holds_type(t, "table")):
            raise NotImplementedError(f"{kernel}: the type {s} is not lowered yet (SPEC.md 'Compositional types (v1)')")
    if not any(c.startswith("(") for c in carried):
        used = uses_ops(body, task, {"tuple", "proj"})
        if used:
            raise NotImplementedError(f"{kernel}: {', '.join(sorted(used))} is not lowered yet (SPEC.md 'Compositional types (v1)')")
    if "real" not in carried:
        abstain_on_reals(task, body, kernel)
    abstain_on_library(task, body, kernel, lib)
    if "comp" not in carried and has_comprehension(task, body, under_reduction_ok="comp-reduction" in carried):
        raise NotImplementedError(f"{kernel}: comprehensions are not lowered yet (SPEC.md 'Comprehensions (v1)')")
    if "exit" not in carried:
        abstain_on_exits(task, body, kernel)
    if "strlib2" not in carried and strlib2_used(task, body):
        raise NotImplementedError(f"{kernel}: the string library's second wave is not lowered yet "
                                  f"(SPEC.md 'The string library (v2)')")
    if "collection-quant" not in carried and collection_quantified(task, body):
        raise NotImplementedError(f"{kernel}: a quantifier over a set's or seq's elements is not lowered yet "
                                  f"(SPEC.md 'Quantifiers over a collection')")


def desugar_seq_quants(task: dict, body: list) -> tuple[dict, list]:
    """SPEC.md "Quantifiers over a collection" (2026-10-07): `forall x in S . P` over a SEQ S is exact sugar for
    `forall i in [0, len(S)) . P[x := S[i]]`, the index form every kernel's automation is built around (a membership
    range over a seq leaves Dafny and Verus a witness index to find, measured on a loop probe). Rewritten here, before
    any lowering sees the task, so all seven state it; a set range is left as it is. Returns (task, body) themselves
    when nothing is rewritten, so a task with no such quantifier lowers byte for byte as before."""
    import check_wf
    funs = {f["name"]: f for f in task.get("spec_funs", [])}
    dtypes = {d["name"]: d for d in task.get("datatypes", [])}
    taken = set()

    def names(x):
        if isinstance(x, dict):
            for v in x.values():
                names(v)
        elif isinstance(x, list):
            for v in x:
                names(v)
        elif isinstance(x, str):
            taken.add(x)
    names(task)
    names(body)
    ctr = [0]

    def fresh() -> str:
        while True:
            ctr[0] += 1
            n = f"qi{ctr[0]}"
            if n not in taken:
                taken.add(n)
                return n

    def free_vars(x, out: set) -> set:
        if isinstance(x, dict):
            if "var" in x and isinstance(x["var"], str) and len(x) == 1:
                out.add(x["var"])
            for v in x.values():
                free_vars(v, out)
        elif isinstance(x, list):
            for v in x:
                free_vars(v, out)
        return out

    def renamed(bound: list, inner: dict) -> dict:
        """Binders that occur free in a replacement value are renamed before the substitution goes under them:
        `forall x in seq(j) . exists j . x == r` must not become `exists j . seq(j)[i] == r`."""
        fv: set = set()
        for v in inner.values():
            free_vars(v, fv)
        return {b: fresh() for b in bound if b in fv}

    def sub(x, m: dict):
        if isinstance(x, list):
            return [sub(v, m) for v in x]
        if not isinstance(x, dict):
            return x
        if "var" in x and isinstance(x["var"], str) and len(x) == 1:
            return m.get(x["var"], x)
        for k in ("forall", "exists"):
            if isinstance(x.get(k), dict):
                q = x[k]
                inner = {a: b for a, b in m.items() if a != q["var"]}
                rn = renamed([q["var"]], inner)
                if rn:
                    q = {**q, "var": rn[q["var"]], "body": sub(q["body"], {q["var"]: {"var": rn[q["var"]]}})}
                return {k: {kk: (sub(vv, inner) if kk == "body" else sub(vv, m) if kk != "var" else vv)
                            for kk, vv in q.items()}}
        if "comp" in x:
            c = x["comp"]
            inner = {a: b for a, b in m.items() if a != c["var"]}
            rn = renamed([c["var"]], inner)
            if rn:
                r1 = {c["var"]: {"var": rn[c["var"]]}}
                c = {**c, "var": rn[c["var"]], **{kk: sub(c[kk], r1) for kk in ("cond", "body") if kk in c}}
            return {"comp": {kk: (sub(vv, inner) if kk in ("cond", "body") else sub(vv, m) if kk != "var" else vv)
                             for kk, vv in c.items()}}
        if "lam" in x:
            inner = {a: b for a, b in m.items() if a not in x["lam"]["vars"]}
            rn = renamed(list(x["lam"]["vars"]), inner)
            lam = x["lam"]
            if rn:
                lam = {"vars": [rn.get(v, v) for v in lam["vars"]],
                       "body": sub(lam["body"], {b: {"var": n} for b, n in rn.items()})}
            return {"lam": {"vars": lam["vars"], "body": sub(lam["body"], inner)}}
        if "match" in x:
            mm = x["match"]
            arms = []
            for a in mm["arms"]:
                binders = list(a.get("binders") or [])
                inner = {k: v for k, v in m.items() if k not in binders}
                rn = renamed(binders, inner)
                body = a["body"]
                if rn:
                    body = sub(body, {b: {"var": n} for b, n in rn.items()})
                    binders = [rn.get(b, b) for b in binders]
                arms.append({**a, **({"binders": binders} if a.get("binders") else {}), "body": sub(body, inner)})
            return {"match": {"scrutinee": sub(mm["scrutinee"], m), "arms": arms}}
        return {k: sub(v, m) for k, v in x.items()}

    def walk(x, env: dict):
        if isinstance(x, list):
            return [walk(v, env) for v in x]
        if not isinstance(x, dict):
            return x
        for k in ("forall", "exists"):
            if isinstance(x.get(k), dict) and "in" in x[k]:
                q = x[k]
                rng = walk(q["in"], env)
                try:
                    rt, errs = check_wf.expression_type(rng, dict(env), functions=funs, datatypes=dtypes)
                except Exception:                     # noqa: BLE001  (an untypeable range stays as written)
                    rt, errs = None, ["?"]
                is_seq = not errs and (rt == "seq" or (isinstance(rt, dict) and set(rt) == {"seq"}))
                el = ("int" if rt == "seq" else rt["seq"]) if is_seq else "int"
                body = walk(q["body"], {**env, q["var"]: el})
                if not is_seq:
                    return {k: {"var": q["var"], "in": rng, "body": body}}
                i = fresh()
                return {k: {"var": i, "lo": {"int": 0}, "hi": {"op": "len", "args": [rng]},
                            "body": sub(body, {q["var"]: {"op": "at", "args": [rng, {"var": i}]}})}}
        return {kk: walk(vv, env) for kk, vv in x.items()}

    if not collection_quantified(task, body):
        return task, body
    env = {p["name"]: p["type"] for p in task["params"]}
    env.update({r["name"]: r["type"] for r in task["returns"]})

    def locals_of(stmts):
        for st in stmts or []:
            if isinstance(st, dict):
                if "var" in st and isinstance(st["var"], dict):
                    env.setdefault(st["var"]["name"], st["var"]["type"])
                for v in st.values():
                    if isinstance(v, (list, dict)):
                        locals_of(v if isinstance(v, list) else [v])
    locals_of(body)
    new = dict(task)
    for k in ("requires", "ensures", "decreases"):
        if k in task:
            new[k] = walk(task[k], env)
    new["spec_funs"] = [{**f, "body": walk(f["body"], {**env, **{p["name"]: p["type"] for p in f["params"]}})}
                        for f in task.get("spec_funs", [])]
    if "spec_funs" not in task:
        del new["spec_funs"]
    for key in ("lemmas", "methods"):
        if key in task:
            new[key] = [walk(x, {**env, **{p["name"]: p["type"] for p in x.get("params", [])}}) for x in task[key]]
    new_body = walk(body, env)
    if "body" in task:
        # the real body stays the same object as task["body"]: a lowering tells real from twin by identity
        new["body"] = new_body if body is task["body"] else walk(task["body"], env)
    return new, new_body


def collection_quantified(task: dict, body: list) -> bool:
    """Does any quantifier in the task or body range over a set's or seq's elements (SPEC.md "Quantifiers over a
    collection", 2026-10-07)?"""
    def walk(x) -> bool:
        if isinstance(x, dict):
            for k in ("forall", "exists"):
                if isinstance(x.get(k), dict) and "in" in x[k]:
                    return True
            return any(walk(v) for v in x.values())
        if isinstance(x, list):
            return any(walk(v) for v in x)
        return False
    return walk(body) or walk({k: v for k, v in task.items() if k != "body"})


LIB_OPS = frozenset({"min", "max", "abs", "sum", "gcd", "pow", "isqrt", "rev", "sort",
                     "any", "all", "toset",    # SPEC.md "Reductions (v1)" (2026-10-06)
                     "isint", "toint",         # SPEC.md "The string library (v2)" (2026-10-06)
                     "fold", "sort_by", "max_by", "min_by"})   # SPEC.md "Higher-order calls (v1)" (2026-10-06)
STRLIB2_OPS = frozenset({"index", "rfind", "zfill", "center", "ljust", "rjust", "capitalize", "swapcase", "title",
                         "isspace", "isalnum", "splitlines", "partition"})


def _scope_of(task: dict, body: list) -> dict:
    """name -> declared type over params, the return, locals anywhere and spec_fun params (shadowing ignored)."""
    out = {p["name"]: ("seq" if p["type"] == "array" else p["type"]) for p in task.get("params", [])}   # Heap (v1)
    for r in task.get("returns", []):
        out[r["name"]] = r["type"]
    for f in task.get("spec_funs", []):
        for p in f.get("params", []):
            out.setdefault(p["name"], p["type"])

    def walk(stmts):
        for st in stmts or []:
            if "var" in st:
                out[st["var"]["name"]] = st["var"]["type"]
            elif "if" in st:
                walk(st["if"]["then"])
                walk(st["if"]["else"])
            elif "while" in st:
                walk(st["while"]["body"])
    walk(body)
    for m in task.get("methods", []):
        walk(m.get("body", []))
    return out


def seq_membership_used(task: dict, body: list) -> bool:
    """Whether an `in` node's right operand is a seq (SPEC.md "The library (v1)": membership in a seq), typed
    with check_wf under the task's declared names; an operand that cannot be typed reads as not a seq."""
    import check_wf
    scope = _scope_of(task, body)
    funs = {f["name"]: f for f in task.get("spec_funs", [])}
    found = []

    def walk(e, sc):
        if isinstance(e, dict):
            if e.get("op") == "in" and len(e.get("args", [])) == 2:
                try:
                    t, errs = check_wf.expression_type(e["args"][1], dict(sc), functions=funs)
                except Exception:                           # noqa: BLE001
                    t = None
                if t == "seq" or (isinstance(t, dict) and "seq" in t):
                    found.append(e)
            for v in e.values():
                walk(v, sc)
        elif isinstance(e, list):
            for v in e:
                walk(v, sc)
    walk(task.get("requires", []), scope)
    walk(task.get("ensures", []), scope)
    for f in task.get("spec_funs", []):          # a parameter name reused across spec functions keeps each one's type
        walk(f.get("body"), {**scope, **{p["name"]: p["type"] for p in f.get("params", [])}})
    walk(body or [], scope)
    return bool(found)


def abstain_on_library(task: dict, body: list, kernel: str, carried: frozenset = frozenset()) -> None:
    """Raise NotImplementedError naming the first library function (SPEC.md "The library (v1)", 2026-10-06) the
    task uses that `kernel` does not carry (`carried`: the op names its lowering emits definitions for, and
    "in" when it carries membership in a seq)."""
    used = sorted(uses_ops(body or [], task, LIB_OPS - set(carried)))
    if used:
        raise NotImplementedError(f"{kernel}: {', '.join(used)} is not lowered yet (SPEC.md 'The library (v1)')")
    if "maxs" not in carried and _extrema_of_one(task, body):
        # SPEC.md "Reductions (v1)" (2026-10-06): max(s)/min(s) of one argument are their own library shape
        raise NotImplementedError(f"{kernel}: max/min of one argument are not lowered yet (SPEC.md 'Reductions (v1)')")
    if "in" not in carried and seq_membership_used(task, body):
        raise NotImplementedError(f"{kernel}: membership in a seq is not lowered yet (SPEC.md 'The library (v1)')")


def _extrema_of_one(task: dict, body: list) -> bool:
    """Whether a max(s) or min(s) of one argument occurs in the body or the task's spec (SPEC.md "Reductions (v1)")."""
    def walk(x) -> bool:
        if isinstance(x, dict):
            if x.get("op") in ("min", "max") and len(x.get("args", [])) == 1:
                return True
            return any(walk(v) for v in x.values())
        return isinstance(x, list) and any(walk(v) for v in x)
    return walk(body or []) or walk(task.get("requires", [])) or walk(task.get("ensures", [])) \
        or walk(task.get("spec_funs", [])) or walk(task.get("methods", []))


def strlib2_used(task: dict, body: list) -> bool:
    """Whether the task uses a second-wave string member (SPEC.md "The string library (v2)", 2026-10-06): one of
    STRLIB2_OPS, a strip with a character set, or a split with a sequence separator (told by the argument's type)."""
    import check_wf
    scope = _scope_of(task, body)
    funs = {f["name"]: f for f in task.get("spec_funs", [])}

    def walk(x) -> bool:
        if isinstance(x, dict):
            op, args = x.get("op"), x.get("args", [])
            if op in STRLIB2_OPS:
                return True
            if op in ("strip", "lstrip", "rstrip") and len(args) == 2:
                return True
            if op == "split" and len(args) == 2:
                try:
                    t, errs = check_wf.expression_type(args[1], dict(scope), functions=funs)
                except Exception:                           # noqa: BLE001
                    t, errs = None, ["?"]
                if not errs and t == "seq":
                    return True
            return any(walk(v) for v in x.values())
        return isinstance(x, list) and any(walk(v) for v in x)
    return walk(body or []) or walk(task.get("requires", [])) or walk(task.get("ensures", [])) \
        or walk(task.get("spec_funs", [])) or walk(task.get("methods", []))


def has_exit(task: dict, body: list) -> bool:
    """Whether this body or a method's holds a `break`, a `continue` or a `while true` (SPEC.md "Early exits (v1)",
    2026-10-06)."""
    def walk(x) -> bool:
        if isinstance(x, dict):
            if "break" in x or "continue" in x:
                return True
            if "while" in x and isinstance(x["while"], dict) and x["while"].get("cond") == {"bool": True}:
                return True
            return any(walk(v) for v in x.values())
        return isinstance(x, list) and any(walk(v) for v in x)
    return walk(body or []) or walk(task.get("methods", []))


def _rename_var(x, old: str, new: str):
    if isinstance(x, list):
        return [_rename_var(v, old, new) for v in x]
    if not isinstance(x, dict):
        return x
    if x.get("var") == old:
        return {**x, "var": new}
    return {k: _rename_var(v, old, new) for k, v in x.items()}


def desugar_par(task: dict, body: list) -> tuple:
    """SPEC.md "Concurrency (v1)" : each `parallel for i in [lo, hi)` as the sequential `for` it equals
    under `par-race`: `var i := lo; while i < hi invariant lo <= i and i <= hi, ... decreases hi - i { body;
    i := i + 1; }`. The index is renamed when another declaration in the body already has its name, so two parallel
    loops in one block declare two variables. The real body stays the same object as task["body"]."""
    def has(x) -> bool:
        if isinstance(x, dict):
            return "par" in x or any(has(v) for v in x.values())
        return isinstance(x, list) and any(has(v) for v in x)
    if not has(body or []) and not has(task.get("body") or []):
        return task, body
    names: set = set()

    def declared(x):
        if isinstance(x, dict):
            if "var" in x and isinstance(x["var"], dict):
                names.add(x["var"]["name"])
            if "par" in x and isinstance(x["par"], dict):
                names.add(x["par"]["var"])
            for v in x.values():
                declared(v)
        elif isinstance(x, list):
            for v in x:
                declared(v)
    counter = [0]
    taken: set = set(json_names(task)) | set(json_names(body or []))

    def one(stmts: list) -> list:
        out = []
        for st in stmts:
            if "par" in st:
                w = st["par"]
                counter[0] += 1
                i = w["var"]
                if i in seen:
                    i2 = _fresh(f"{i}_p{counter[0]}", taken)      # no clash with a parameter or any declaration
                    taken.add(i2)
                    # the par node itself carries `var`: rename inside its parts, not the node
                    w = {**w, "var": i2, "body": _rename_var(w["body"], i, i2),
                         "invariants": _rename_var(w.get("invariants", []), i, i2)}
                    i = i2
                seen.add(i)
                iv = {"var": i}
                out.append({"var": {"name": i, "type": "int", "init": copy.deepcopy(w["lo"])}})
                out.append({"while": {
                    "cond": {"op": "<", "args": [iv, copy.deepcopy(w["hi"])]},
                    "invariants": [{"op": "<=", "args": [copy.deepcopy(w["lo"]), iv]},
                                   {"op": "<=", "args": [iv, copy.deepcopy(w["hi"])]}] + copy.deepcopy(w["invariants"]),
                    "decreases": {"op": "-", "args": [copy.deepcopy(w["hi"]), iv]},
                    "body": one(copy.deepcopy(w["body"])) + [{"assign": [i, {"op": "+", "args": [iv, {"int": 1}]}]}]}})
            elif "if" in st:
                f = st["if"]
                out.append({"if": {**f, "then": one(f["then"]), "else": one(f.get("else", []))}})
            elif "while" in st:
                out.append({"while": {**st["while"], "body": one(st["while"]["body"])}})
            else:
                if "var" in st and isinstance(st["var"], dict):
                    seen.add(st["var"]["name"])
                out.append(st)
        return out
    seen: set = {p["name"] for p in task.get("params", [])} | {r["name"] for r in task.get("returns", [])}
    new_body = one(body or [])
    new = dict(task)
    if "body" in task:
        seen = {p["name"] for p in task.get("params", [])} | {r["name"] for r in task.get("returns", [])}
        counter[0] = 0
        new["body"] = new_body if body is task["body"] else one(task["body"])
    return new, new_body


def has_float(task: dict, body: list) -> bool:
    """Whether the task or this body names the float type or a float operation (SPEC.md "Floats (v1)")."""
    def ftype(t) -> bool:
        if t in ("float", "float32"):      # SPEC.md "Floats (v1)" and "Floats (v1): binary32": the two sizes
            return True
        if isinstance(t, dict):
            return any(ftype(v) for v in t.values())
        return isinstance(t, list) and any(ftype(v) for v in t)

    def walk(x) -> bool:
        if isinstance(x, dict):
            if ftype(x.get("type")) or ftype(x.get("result")) or x.get("op") in ("float", "float32", "sqrt"):
                return True
            return any(walk(v) for v in x.values())
        return isinstance(x, list) and any(walk(v) for v in x)
    return walk([task.get("params"), task.get("returns"), task.get("requires"), task.get("ensures"),
                 task.get("spec_funs"), task.get("methods"), task.get("lemmas"), body or []])


def _float_declared(t) -> bool:
    """Whether a declared type holds a float: a float itself, or one inside a seq, a set or a map. A pair or a tuple
    of floats is not refused here."""
    if t in ("float", "float32"):
        return True
    if isinstance(t, dict):
        return any(_float_declared(t[k]) for k in ("seq", "set") if k in t) or (
            "map" in t and any(_float_declared(x) for x in t["map"]))
    return False


def _float_names(node, out: set) -> set:
    """The names the task declares as a float or a float32, parameter, return or local, at any depth."""
    if isinstance(node, dict):
        if node.get("type") in ("float", "float32") and isinstance(node.get("name"), str):
            out.add(node["name"])
        for v in node.values():
            _float_names(v, out)
    elif isinstance(node, list):
        for v in node:
            _float_names(v, out)
    return out


def _mentions_float(node, names: set) -> bool:
    """Whether an expression contains a float operation or a name the task declares as a float."""
    if isinstance(node, dict):
        if node.get("op") in ("float", "float32", "sqrt") or (isinstance(node.get("var"), str) and node["var"] in names):
            return True
        return any(_mentions_float(v, names) for v in node.values())
    if isinstance(node, list):
        return any(_mentions_float(v, names) for v in node)
    return False


# SPEC.md "Floats (v1): binary32": the argument positions of a sequence, set or fill node that hold its elements
_ELEMENT_ARGS = {"seq": None, "set": None, "fill": (1,), "update": (2,)}


def refuse_float_elements(task: dict, body: list, kernel: str) -> None:
    """Refuse by name a task whose sequences, sets or maps hold floats: a sequence literal, a fill, an update or a
    comprehension with a float element, and a declared type that holds one. The kernels have no float element type,
    and the literal's text would type as int there."""
    names = _float_names(task, set())
    for p in task.get("params", []):
        if isinstance(p.get("type"), dict) and _float_declared(p.get("type")):
            raise NotImplementedError(f"{kernel}: a sequence of floats is not lowered yet (SPEC.md 'Floats (v1): binary32')")

    def walk(x) -> None:
        if isinstance(x, dict):
            op = x.get("op")
            if op in _ELEMENT_ARGS:
                args = x.get("args", [])
                pos = range(len(args)) if _ELEMENT_ARGS[op] is None else _ELEMENT_ARGS[op]
                for i in pos:
                    if i < len(args) and _mentions_float(args[i], names):
                        raise NotImplementedError(f"{kernel}: a float element of a {op} is not lowered yet "
                                                  f"(SPEC.md 'Floats (v1): binary32')")
            if "comp" in x and _mentions_float(x["comp"].get("body", {}), names):
                raise NotImplementedError(f"{kernel}: a float element of a comprehension is not lowered yet "
                                          f"(SPEC.md 'Floats (v1): binary32')")
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk([task.get("requires", []), task.get("ensures", []), task.get("spec_funs", []),
          task.get("methods", []), task.get("lemmas", []), body or []])


def abstain_on_floats(task: dict, body: list, kernel: str) -> None:
    if has_float(task, body):
        raise NotImplementedError(f"{kernel}: floats are not lowered yet (SPEC.md 'Floats (v1)')")


# Heap (v1) by copy-in/copy-out, for a kernel that writes a task as a function of values. With no aliasing
# and nothing escaping (SPEC.md "Heap (v1)", Ada RM 6.2), a task writing array m in place is the same program as a value
# task returning the pair (its result, m's final contents): the body works on a local copy, `m[i] := e` is
# `copy := update(copy, i, e)`, the ensures reads `r` as `t_out.0` and m as `t_out.1`, and `old(e)` is e over the
# parameters, which now hold the entry contents. A task that writes two arrays, or whose result has no default value,
# refuses by name.
_HEAP_DEFAULT = {"int": {"int": 0}, "bool": {"bool": False}, "seq": {"op": "seq", "args": []},
                 "float": {"op": "float", "args": [{"int": 0}]},
                 "float32": {"op": "float32", "args": [{"int": 0}]}}


def desugar_heap(task: dict, body: list, witness: dict | None = None) -> tuple:
    """(task, body, witness) with every array parameter a seq (the comment above); unchanged when the task
    has no array. The real body stays the same object as task["body"]."""
    arrays = [p["name"] for p in task.get("params", []) if p.get("type") == "array"]
    if not arrays:
        return task, body, witness
    mods = list(task.get("modifies", []))
    if len(mods) > 1:
        raise NotImplementedError("a task writing two arrays is not lowered yet by copy-in/copy-out "
                                  "(SPEC.md 'Heap (v1)')")
    params = [{**p, "type": "seq"} if p["type"] == "array" else p for p in task["params"]]

    def unold(x):
        """old(e) is e: the parameters now hold the entry contents."""
        if isinstance(x, list):
            return [unold(v) for v in x]
        if not isinstance(x, dict):
            return x
        if "old" in x:
            return unold(x["old"])
        return {k: unold(v) for k, v in x.items()}
    if not mods:
        new = {k: v for k, v in task.items() if k != "modifies"}
        new["params"] = params
        new["ensures"] = unold(task["ensures"])
        nb = unold(body)
        new["body"] = nb if body is task.get("body") else unold(task.get("body"))
        return new, nb, witness
    m = mods[0]
    if len(task.get("returns", [])) != 1:
        raise NotImplementedError("a heap task with more than one result is not lowered yet by copy-in/copy-out "
                                  "(SPEC.md 'Heap (v1)', PREDICT T53)")
    ret = task["returns"][0]
    r, rt = ret["name"], ret["type"]
    if not isinstance(rt, str) or rt not in _HEAP_DEFAULT:
        raise NotImplementedError(f"a heap task whose result is a {rt!r} has no default value for copy-in/copy-out "
                                  f"(SPEC.md 'Heap (v1)')")
    names = set(json_names(task))
    cur, out = _fresh("t_cur_" + m, names), _fresh("t_out", names)

    def code(x, in_old=False):
        """A body or invariant expression/statement: m is the working copy, old(e) reads the parameters."""
        if isinstance(x, list):
            return [code(v, in_old) for v in x]
        if not isinstance(x, dict):
            return x
        if "old" in x:
            return code(x["old"], True)
        if x.get("var") == m and set(x) == {"var"}:
            return x if in_old else {"var": cur}
        return {k: code(v, in_old) for k, v in x.items()}

    def stmts(ss):
        o = []
        for st in ss:
            if "aset" in st:
                _, i, e = st["aset"]
                o.append({"assign": [cur, {"op": "update", "args": [{"var": cur}, code(i), code(e)]}]})
            elif "return" in st:
                o.append({"return": [out, {"op": "pair", "args": [code(st["return"][1]), {"var": cur}]}]})
            elif "if" in st:
                f = st["if"]
                o.append({"if": {"cond": code(f["cond"]), "then": stmts(f["then"]), "else": stmts(f.get("else", []))}})
            elif "while" in st:
                w = st["while"]
                o.append({"while": {**{k: code(v) for k, v in w.items() if k != "body"}, "body": stmts(w["body"])}})
            elif "par" in st:
                w = st["par"]
                o.append({"par": {**{k: code(v) for k, v in w.items() if k != "body"}, "body": stmts(w["body"])}})
            else:
                o.append(code(st))
        return o

    def whole(b):
        nb = [{"var": {"name": cur, "type": "seq", "init": {"var": m}}},
              {"var": {"name": r, "type": rt, "init": _HEAP_DEFAULT[rt]}}] + stmts(b)
        if not _ends(nb):
            nb.append({"assign": [out, {"op": "pair", "args": [{"var": r}, {"var": cur}]}]})
        return nb

    def post(x):
        """An ensures: r is t_out.0, m is t_out.1, old(e) reads the parameters."""
        if isinstance(x, list):
            return [post(v) for v in x]
        if not isinstance(x, dict):
            return x
        if "old" in x:
            return unold(x["old"])
        if x.get("var") == r and set(x) == {"var"}:
            return {"op": "fst", "args": [{"var": out}]}
        if x.get("var") == m and set(x) == {"var"}:
            return {"op": "snd", "args": [{"var": out}]}
        for k in ("forall", "exists", "comp"):
            if isinstance(x.get(k), dict) and x[k].get("var") in (r, m):
                q = x[k]                        # a bound variable of that name is its own, not the result
                return {k: {kk: (vv if kk in ("var", "body", "cond") else post(vv)) for kk, vv in q.items()}}
        if isinstance(x.get("lam"), dict) and any(v in (r, m) for v in x["lam"].get("vars", [])):
            return x
        if isinstance(x.get("match"), dict):
            mm = x["match"]
            return {"match": {"scrutinee": post(mm["scrutinee"]),
                              "arms": [a if any(b in (r, m) for b in (a.get("binders") or []))
                                       else {**a, "body": post(a["body"])} for a in mm["arms"]]}}
        return {k: post(v) for k, v in x.items()}
    new = {k: v for k, v in task.items() if k != "modifies"}
    new["params"] = params
    new["returns"] = [{"name": out, "type": {"pair": [rt, "seq"]}}]
    new["ensures"] = post(task["ensures"])
    nb = whole(body)
    new["body"] = nb if body is task.get("body") else whole(task.get("body"))
    w2 = witness
    if witness is not None and witness.get("_kind") == "value":
        w2 = dict(witness)
        for side in ("_real", "_twin"):
            heap = witness.get(f"{side}_heap") or {}
            if m in heap:
                w2[side] = [witness[side], heap[m]]
    return new, nb, w2


def json_names(x) -> list:
    out = []
    if isinstance(x, dict):
        for k, v in x.items():
            if k in ("var", "name") and isinstance(v, str):
                out.append(v)
            out += json_names(v)
    elif isinstance(x, list):
        for v in x:
            out += json_names(v)
    return out


def _fresh(base: str, taken: set) -> str:
    n, k = base, 0
    while n in taken:
        k += 1
        n = f"{base}{k}"
    taken.add(n)
    return n


def has_heap(task: dict) -> bool:
    """Whether the task has an array parameter (SPEC.md "Heap (v1)")."""
    return any(p.get("type") == "array" for p in task.get("params", []))


def abstain_on_heap(task: dict, kernel: str) -> None:
    if has_heap(task):
        raise NotImplementedError(f"{kernel}: arrays by reference are not lowered yet (SPEC.md 'Heap (v1)')")


# SPEC.md "Memory (v1)": refs and tables, rewritten once for the kernels that carry them. A ref becomes an int and
# null becomes 0: the checker lets nothing in a task see a number behind a ref, so no program can tell. A table
# becomes a total map int -> int, the type "table" of the rewritten task, which each lowering renders as its own
# function type. f[p] becomes {"op": "t_rd"} and f[p] := e an assignment of {"op": "t_wr"} to a local copy; each
# lowering owes `p != 0` at both, wherever it owes a divisor's `!= 0`. `unchanged` becomes a {"frame": ...} node,
# a quantifier over every address. A task that writes tables returns its result and their final contents, as
# `desugar_heap` does for one array; two table parameters stay two unrelated maps.

# the names of the definitions the lowerings emit for reads and writes
EMITTED = {"t_rd", "t_rd_applies", "t_wr", "t_upd", "t_at", "t_rng"}


def _is_table_type(t) -> bool:
    return t == "table" or t == {"table": "ref"}


def _holds_type(t, word: str) -> bool:
    if t == word:
        return True
    if isinstance(t, dict):
        return word in t or any(_holds_type(v, word) for k, v in t.items() if k != "datatype")
    return isinstance(t, list) and any(_holds_type(v, word) for v in t)


def uses_memory(task: dict, body: list) -> bool:
    """Whether the task or this body has a ref or a table, or says null or unchanged."""
    if any(_holds_type(t, "ref") or _holds_type(t, "table") for t in declared_types(task, body or [])):
        return True

    def walk(x) -> bool:
        if isinstance(x, dict):
            return "null" in x or "unchanged" in x or any(walk(v) for v in x.values())
        return isinstance(x, list) and any(walk(v) for v in x)
    return walk(body or []) or walk(task)


def has_ranged_frame(task: dict, body: list) -> bool:
    """Whether the rewritten task or body has a frame over a slice, whose bounds are owed by a definition."""
    def walk(x) -> bool:
        if isinstance(x, dict):
            return ("frame" in x and "rng" in x["frame"]) or any(walk(v) for v in x.values())
        return isinstance(x, list) and any(walk(v) for v in x)
    return walk(body or []) or walk(task)


def abstain_on_tables(task: dict, body: list, kernel: str) -> None:
    if uses_memory(task, body):
        raise NotImplementedError(f"{kernel}: refs and tables are not lowered yet (SPEC.md 'Memory (v1)')")


def _value_type(t):
    """A type after the rewrite: ref is int, seq<ref> is seq, both table types are "table"."""
    if t == "ref":
        return "int"
    if t == {"seq": "ref"}:
        return "seq"
    return "table" if _is_table_type(t) else t


def _reads_inside_binders(x, tables: set, inside: bool = False) -> bool:
    """Whether a table is named inside a comprehension or a lambda, where a lowering has no place for the
    obligation of a read."""
    if isinstance(x, list):
        return any(_reads_inside_binders(v, tables, inside) for v in x)
    if not isinstance(x, dict):
        return False
    if inside and set(x) == {"var"} and x["var"] in tables:
        return True
    inside = inside or "comp" in x or "lam" in x
    return any(_reads_inside_binders(v, tables, inside) for v in x.values())


def desugar_tables(task: dict, body: list, witness: dict | None = None, tuples: bool = True,
                   total_seq_reads: bool = False) -> tuple:
    """(task, body, witness) with no ref and no table access left (the comment above); unchanged when the task uses
    neither. `tuples`: whether the kernel takes a tuple of three or more for the outputs, or nested pairs.
    `total_seq_reads`: an element of a variable of type seq<ref> becomes {"op": "t_at"}, which the kernel reads with
    a total function; its index is owed as before. The witness of a task that uses refs or tables is dropped: no
    certificate is written over them."""
    if not uses_memory(task, body):
        return task, body, witness
    import names
    if has_heap(task):
        raise NotImplementedError("a task with both array parameters and refs or tables is not lowered yet "
                                  "(SPEC.md 'Memory (v1)')")
    is_real = body is task.get("body")
    # a name of the task never captures the emitted definitions
    task, renames = names.sanitize(task, EMITTED, uppercase_ok=True, prefix="t_u_")
    body = task.get("body") if is_real else names.rename_body(body, renames)
    units = [task] + [u for k in ("spec_funs", "methods", "lemmas") for u in task.get(k, [])]
    for u in units:
        tables = {p["name"] for p in u.get("params", []) if _is_table_type(p["type"])}
        parts = [u.get(k) for k in ("requires", "ensures", "decreases", "body")] + ([body] if u is task else [])
        if tables and _reads_inside_binders(parts, tables):
            raise NotImplementedError("a table read inside a comprehension or a higher-order call is not lowered "
                                      "yet (SPEC.md 'Memory (v1)')")
    taken = set(names._collect_names(task)) | set(names._collect_names(body))
    addr = _fresh("t_a", taken)
    index = _fresh("t_j", taken)
    ref_seqs: set = set()                    # the names of type seq<ref> in the unit being rewritten

    def note_ref_seqs(u, extra):
        ref_seqs.clear()
        if not total_seq_reads:
            return
        ref_seqs.update(p["name"] for p in u.get("params", []) + u.get("returns", []) if p["type"] == {"seq": "ref"})

        def walk(x):
            if isinstance(x, dict):
                if "var" in x and isinstance(x["var"], dict) and x["var"].get("type") == {"seq": "ref"}:
                    ref_seqs.add(x["var"]["name"])
                for v in x.values():
                    walk(v)
            elif isinstance(x, list):
                for v in x:
                    walk(v)
        walk([u.get("body"), extra])

    def rewrite(x, tables: set, current: dict, entry: bool = False):
        """x with memory rewritten. `current` maps a name to what reading it means now (a written table's copy, a
        result's part of the returned tuple); inside old(...) and inside the exceptions of `unchanged`
        (`entry`), a table means the parameter."""
        if isinstance(x, list):
            return [rewrite(v, tables, current, entry) for v in x]
        if not isinstance(x, dict):
            return x
        if "old" in x:
            return rewrite(x["old"], tables, current, True)
        if "var" in x and isinstance(x["var"], dict):        # a local's declaration
            d = x["var"]
            return {"var": {**d, "type": _value_type(d["type"]), "init": rewrite(d["init"], tables, current, entry)}}
        if set(x) == {"var"} and x["var"] in current:
            return x if entry and x["var"] in tables else current[x["var"]]
        if "null" in x:
            return {"int": 0}
        if "unchanged" in x:
            u = x["unchanged"]
            me = {"var": addr}
            rng = None
            if "in" in u:
                # the elements of a slice s[lo..hi] are read on s itself, over [lo, hi): the terms a prover already
                # has from the loop's other invariants
                seq, lo, hi = u["in"], None, None
                if seq.get("op") == "slice":
                    seq, lo, hi = seq["args"]
                named = isinstance(seq, dict) and seq.get("var") in ref_seqs
                sliced = lo is not None
                if not sliced:
                    lo, hi = {"int": 0}, {"op": "len", "args": [seq]}
                lo, hi = (rewrite(x, tables, current, True) for x in (lo, hi))
                s = rewrite(seq, tables, current, True)
                at = {"op": "t_at" if named else "at", "args": [s, {"var": index}]}
                guard = {"forall": {"var": index, "lo": lo, "hi": hi, "body": {"op": "!=", "args": [me, at]}}}
                # taking the slice apart must not lose what it owes: s defined and 0 <= lo <= hi <= len(s), even
                # over an empty range, where nothing in the guard reads s. The kernels that owe definedness through
                # `deps` take the whole slice; those that check by typing take `rng`
                deps = [rewrite(u["in"], tables, current, True)]
                if sliced:
                    rng = [lo, hi, {"op": "len", "args": [s]}]
            else:
                deps = [rewrite(e, tables, current, True) for e in u["except"]]
                differ = [{"op": "!=", "args": [me, d]} for d in deps]
                guard = differ[0] if len(differ) == 1 else {"op": "and", "args": differ}
            table = {"var": u["table"]}
            frame = {"addr": addr, "guard": guard, "deps": deps,
                     "cur": rewrite(table, tables, current, False), "orig": table}
            if rng is not None:
                frame["rng"] = rng
            return {"frame": frame}
        if x.get("op") == "at":
            base = x["args"][0]
            while isinstance(base, dict) and "old" in base:
                base = base["old"]
            if isinstance(base, dict) and isinstance(base.get("var"), str):
                if base["var"] in tables:
                    return {"op": "t_rd", "args": [rewrite(a, tables, current, entry) for a in x["args"]]}
                if base["var"] in ref_seqs:
                    return {"op": "t_at", "args": [rewrite(a, tables, current, entry) for a in x["args"]]}
        return {k: rewrite(v, tables, current, entry) for k, v in x.items()}

    def typed(params):
        return [{**p, "type": _value_type(p["type"])} for p in params]

    def unit(u):
        tables = {p["name"] for p in u.get("params", []) if _is_table_type(p["type"])}
        note_ref_seqs(u, None)
        out = dict(u)
        out["params"] = typed(u.get("params", []))
        if "returns" in u:
            out["returns"] = typed(u["returns"])
        if "result" in u:
            out["result"] = _value_type(u["result"])
        for k in ("requires", "ensures", "decreases", "body"):
            if k in u:
                out[k] = rewrite(u[k], tables, {})
        return out

    tables = {p["name"] for p in task["params"] if _is_table_type(p["type"])}
    written = [n for n in task.get("modifies", []) if n in tables]
    new = dict(task)
    new["params"] = typed(task["params"])
    new["returns"] = typed(task["returns"])
    for k in ("spec_funs", "methods", "lemmas"):
        if k in task:
            new[k] = [unit(u) for u in task[k]]
    new.pop("modifies", None)
    note_ref_seqs(task, body)                # the task's own names, for its contract and both bodies
    for k in ("requires", "decreases"):
        if k in task:
            new[k] = rewrite(task[k], tables, {})
    if not written:
        new["ensures"] = rewrite(task["ensures"], tables, {})
        nb = rewrite(body, tables, {})
        new["body"] = nb if is_real else rewrite(task.get("body"), tables, {})
        return new, (new["body"] if is_real else nb), None

    if len(task.get("returns", [])) != 1:
        raise NotImplementedError("a task that writes a table and has more than one result is not lowered yet "
                                  "(SPEC.md 'Memory (v1)')")
    ret = new["returns"][0]
    r, rt = ret["name"], ret["type"]
    if not isinstance(rt, str) or rt not in _HEAP_DEFAULT:
        raise NotImplementedError(f"a task that writes a table and returns a {rt!r} has no default value for "
                                  f"copy-in/copy-out (SPEC.md 'Memory (v1)')")
    copies = {n: _fresh("t_cur_" + n, taken) for n in written}
    out = _fresh("t_out", taken)
    types = [rt] + ["table"] * len(written)
    as_tuple = tuples and len(types) > 2

    def together(values):
        if as_tuple:
            return {"op": "tuple", "args": values}
        if len(values) == 2:
            return {"op": "pair", "args": values}
        return {"op": "pair", "args": [values[0], together(values[1:])]}

    def out_type(ts):
        if as_tuple:
            return {"tuple": ts}
        return {"pair": ts} if len(ts) == 2 else {"pair": [ts[0], out_type(ts[1:])]}

    def part(k):
        """The k-th of the returned values."""
        x = {"var": out}
        if as_tuple:
            return ({"op": ("fst", "snd")[k], "args": [x]} if k < 2
                    else {"op": "proj", "args": [x, {"int": k}]})
        for _ in range(min(k, len(types) - 2)):
            x = {"op": "snd", "args": [x]}
        return {"op": "snd" if k == len(types) - 1 else "fst", "args": [x]}

    in_body = {n: {"var": c} for n, c in copies.items()}
    final = [{"var": r}] + [{"var": copies[n]} for n in written]

    def stmts(ss):
        o = []
        for st in ss:
            if "aset" in st:
                n, p, v = st["aset"]
                args = [{"var": copies[n]}, rewrite(p, tables, in_body), rewrite(v, tables, in_body)]
                o.append({"assign": [copies[n], {"op": "t_wr", "args": args}]})
            elif "return" in st:
                value = rewrite(st["return"][1], tables, in_body)
                o.append({"return": [out, together([value] + final[1:])]})
            elif "if" in st:
                f = st["if"]
                o.append({"if": {"cond": rewrite(f["cond"], tables, in_body), "then": stmts(f["then"]),
                                 "else": stmts(f.get("else", []))}})
            elif "while" in st:
                w = st["while"]
                o.append({"while": {**{k: rewrite(v, tables, in_body) for k, v in w.items() if k != "body"},
                                    "body": stmts(w["body"])}})
            else:
                o.append(rewrite(st, tables, in_body))
        return o

    def whole(b):
        nb = [{"var": {"name": copies[n], "type": "table", "init": {"var": n}}} for n in written]
        nb += [{"var": {"name": r, "type": rt, "init": _HEAP_DEFAULT[rt]}}] + stmts(b)
        if not _ends(nb):
            nb.append({"assign": [out, together(final)]})
        return nb

    after = {r: part(0), **{n: part(k + 1) for k, n in enumerate(written)}}
    new["returns"] = [{"name": out, "type": out_type(types)}]
    new["ensures"] = rewrite(task["ensures"], tables, after)
    nb = whole(body)
    new["body"] = nb if is_real else whole(task.get("body"))
    return new, (new["body"] if is_real else nb), None


def abstain_on_exits(task: dict, body: list, kernel: str) -> None:
    if has_exit(task, body):
        raise NotImplementedError(f"{kernel}: break, continue and while-true loops are not lowered yet "
                                  f"(SPEC.md 'Early exits (v1)')")


# `break` and `continue` rewritten away, once for every kernel that writes a loop as a recursive function
# and already carries `return` inside a loop (SPEC.md "Early exit (v1)"). Receipt 28d3ddecb054.
# - `continue` ends the iteration: what follows it on its path never runs, so the rest of the body moves into the
#   other branch of each `if` on that path (`_skip_rest`). The iteration ends in the same state, where the invariants
#   and `decreases` are owed exactly as at the `continue`.
# - `break` leaves the loop, and what runs next is the loop's continuation: the rest of the task body after it. So a
#   `break` becomes that continuation followed by `return` (`_walk`); a `return` inside a loop owes the task's
#   `ensures` and not the invariant, which is the `break` rule. A loop inside another loop's body has the rest of that
#   body and then the next iteration as its continuation, which no statement list says; its `break` is refused by
#   name, unless the rest of that body ends in `return` and holds no `continue`.
# `while true` is left as it is. The rewrite is checked against the interpreter (test_exits_desugar.py).

def _is_exit(s: dict, key: str) -> bool:
    return isinstance(s, dict) and key in s and s[key] is True


def _level_has(stmts: list, key: str) -> bool:
    """Whether `stmts` holds a `break`/`continue` of the loop whose body they are in: through `if`s, never inside a
    nested loop."""
    for s in stmts:
        if _is_exit(s, key):
            return True
        if "if" in s and (_level_has(s["if"]["then"], key) or _level_has(s["if"].get("else", []), key)):
            return True
    return False


def _ends(stmts: list) -> bool:
    """Whether control never runs past the end of `stmts`: it ends in `return`, or in an `if` whose branches both do."""
    if not stmts:
        return False
    s = stmts[-1]
    if "return" in s:
        return True
    return "if" in s and _ends(s["if"]["then"]) and _ends(s["if"].get("else", []))


def _walk(stmts: list, cont, brk, ret: str) -> list:
    """`stmts` with every `break` replaced. `cont`: the statements that run after `stmts` up to the task's end, or None
    inside a loop body, where it is unknown. `brk`: what a `break` at this level becomes, or None outside any loop."""
    out = []
    for i, s in enumerate(stmts):
        rest = stmts[i + 1:]
        if cont is not None:
            here = rest + cont
        else:
            here = rest if _ends(rest) and not _level_has(rest, "continue") else None
        if _is_exit(s, "break"):
            if brk is None:
                raise NotImplementedError(
                    "a `break` of a loop nested in another loop's body (SPEC.md 'Early exits (v1)'): its "
                    "continuation is the rest of the outer iteration, which this lowering does not write as statements")
            return out + brk
        if "if" in s:
            f = s["if"]
            out.append({"if": {**f, "then": _walk(f["then"], here, brk, ret),
                               "else": _walk(f.get("else", []), here, brk, ret)}})
        elif "while" in s:
            w = s["while"]
            inner = None
            if here is not None:
                k = _walk(copy.deepcopy(here), [], brk, ret)
                if not _ends(k):
                    # the continuation's last assignment to the return name becomes the `return` itself
                    last = k[-1] if k else None
                    if last is not None and "assign" in last and last["assign"][0] == ret:
                        k = k[:-1] + [{"return": [ret, last["assign"][1]]}]
                    else:
                        k = k + [{"return": [ret, {"var": ret}]}]
                inner = k
            out.append({"while": {**w, "body": _walk(w["body"], None, inner, ret)}})
        else:
            out.append(s)
    return out


def _skip_rest(stmts: list, rest: list) -> list:
    """`stmts` followed by `rest`, where a `continue` at this level skips everything after it, `rest` included."""
    out = []
    for i, s in enumerate(stmts):
        if _is_exit(s, "continue"):
            return out
        if "return" in s:
            return out + [s]
        if "if" in s and _level_has([s], "continue"):
            k = _skip_rest(stmts[i + 1:], rest)
            f = s["if"]
            return out + [{"if": {**f, "then": _skip_rest(f["then"], k), "else": _skip_rest(f.get("else", []), k)}}]
        out.append(s)
    return out if _ends(out) else out + rest


def _continues(stmts: list) -> list:
    out = []
    for s in stmts:
        if out and "while" in out[-1] and out[-1]["while"].get("cond") == {"bool": True}:
            # after the rewrite a `while true` has no `break` left, so nothing after it runs: the statements are
            # dropped (measured: Frama-C's smoke test flags the dead `r := i` after find_zero's loop)
            break
        if "if" in s:
            f = s["if"]
            out.append({"if": {**f, "then": _continues(f["then"]), "else": _continues(f.get("else", []))}})
        elif "while" in s:
            w = s["while"]
            out.append({"while": {**w, "body": _skip_rest(_continues(w["body"]), [])}})
        else:
            out.append(s)
    return out


def desugar_exits(task: dict, body: list) -> tuple:
    """(task, body) with no `break` and no `continue` in `body` or in `task["body"]` (the comment above), or
    both as they are when `body` has neither. The real body stays the same object as `task["body"]`, as
    `desugar_seq_quants` keeps it: a lowering tells real from twin by identity. A method body with either, or a `break`
    in a task of several returns, is refused by name."""
    def any_exit(x) -> bool:
        if isinstance(x, dict):
            return _is_exit(x, "break") or _is_exit(x, "continue") or any(any_exit(v) for v in x.values())
        return isinstance(x, list) and any(any_exit(v) for v in x)
    if any_exit(task.get("methods", [])):
        raise NotImplementedError("a `break` or `continue` in a method body is not lowered yet "
                                  "(SPEC.md 'Early exits (v1)')")
    if not any_exit(body or []) and not any_exit(task.get("body") or []):
        return task, body
    if len(task["returns"]) != 1:
        raise NotImplementedError("a `break` in a task with several returns: `return` names one "
                                  "(SPEC.md 'Early exits (v1)')")
    import check_wf

    def one(b: list) -> list:
        if not any_exit(b or []):
            return b
        out = _continues(_walk(copy.deepcopy(b), [], None, task["returns"][0]["name"]))
        errs = check_wf.check_wf({**task, "body": out})
        if errs and not check_wf.check_wf({**task, "body": b}):
            raise NotImplementedError(
                f"the rewrite of `break`/`continue` gives an ill-formed body: {errs[0]}")
        return out
    new_body = one(body)
    new = dict(task)
    if "body" in task:
        new["body"] = new_body if body is task["body"] else one(task["body"])
    return new, new_body


def has_comprehension(task: dict, body: list, under_reduction_ok: bool = False) -> bool:
    """Whether the task or this body holds a `comp` node (SPEC.md "Comprehensions (v1)", 2026-10-06). With
    `under_reduction_ok`, a comprehension over a seq that is the one argument of any/all does not count (a kernel that
    states any/all over a predicate carries it, SPEC.md "Reductions (v1)"); one inside its parts still does."""
    def walk(x) -> bool:
        if isinstance(x, dict):
            a = x.get("args", [])
            if (under_reduction_ok and x.get("op") in ("any", "all") and len(a) == 1 and isinstance(a[0], dict)
                    and "comp" in a[0] and "seq" in a[0]["comp"]):
                c = a[0]["comp"]
                return walk(c["seq"]) or walk(c["cond"]) or walk(c["body"])
            return "comp" in x or any(walk(v) for v in x.values())
        return isinstance(x, list) and any(walk(v) for v in x)
    return walk(body or []) or walk(task.get("requires", [])) or walk(task.get("ensures", [])) \
        or walk(task.get("spec_funs", [])) or walk(task.get("methods", []))


def mentions_real(t) -> bool:
    """Whether a type is `real` or has a `real` component or element anywhere."""
    if t == "real":
        return True
    if isinstance(t, dict):
        return any(mentions_real(c) for v in t.values() for c in (v if isinstance(v, list) else [v]))
    return False


def abstain_on_reals(task: dict, body: list, kernel: str) -> None:
    """Raise NotImplementedError naming reals when the task declares a real anywhere, uses real(x)/floor/ceil, or
    writes a real literal (SPEC.md "Exact rationals (v1)", 2026-10-06): a kernel with no exact rationals, or one
    whose lowering is not written yet, abstains by name rather than emit a source that typechecks as something
    else."""
    body = body or []
    if any(mentions_real(t) for t in declared_types(task, body)):
        raise NotImplementedError(f"{kernel}: real numbers are not lowered yet (SPEC.md 'Exact rationals (v1)')")
    used = uses_ops(body, task, {"toreal", "floor", "ceil"})

    def has_rat(x):
        if isinstance(x, dict):
            # SPEC.md "Floats (v1)": a decimal directly under float or float32 is a rounded constant, not a real
            # number, so it is not a real literal here; everything else that writes one still abstains
            args = x.get("args")
            if x.get("op") in ("float", "float32") and isinstance(args, list) and args \
                    and isinstance(args[0], dict) and "rat" in args[0]:
                return False
            return "rat" in x or any(has_rat(v) for v in x.values())
        return isinstance(x, list) and any(has_rat(v) for v in x)
    if used or has_rat(body) or has_rat(task.get("ensures", [])) or has_rat(task.get("requires", [])) \
            or has_rat(task.get("spec_funs", [])):
        raise NotImplementedError(f"{kernel}: real numbers are not lowered yet (SPEC.md 'Exact rationals (v1)')")

def empty_display_types(task: dict, body: list, everywhere: bool = False) -> dict:
    """id(node) -> the t type of every empty `[]`/`{}` display a declared type reaches (SPEC.md "Compositional
    types (v1)": the display takes the expected type): a local's or the return's declared type, a param's or a
    local's type on the other side of `==`/`!=`/union/inter/setminus or as the set of an `in`, through pair,
    tuple and seq displays and `ite` branches. A lowering uses it to type an empty display in a kernel whose
    inference will not (Dafny's `{}` under `|..|`, Verus's `Seq::empty()`/`Set::empty()`)."""
    body = body or []
    scope = {p["name"]: p["type"] for p in task["params"]}
    for ret in task["returns"]:
        scope[ret["name"]] = ret["type"]
    out: dict = {}

    def is_set(t):
        return t == "set" or (isinstance(t, dict) and set(t) == {"set"})

    def is_seq(t):
        return t == "seq" or (isinstance(t, dict) and set(t) == {"seq"})

    def note(e, ty):
        if not isinstance(e, dict) or ty is None:
            return
        if e.get("op") in ("set", "seq") and not e.get("args") and (is_set(ty) if e["op"] == "set" else is_seq(ty)):
            out[id(e)] = ty
        elif e.get("op") == "mapdisp" and not e.get("args") and isinstance(ty, dict) and set(ty) == {"map"}:
            out[id(e)] = ty          # SPEC.md "Maps (v1)" (2026-10-06): map[] takes the expected map type
        elif e.get("op") in ("pair", "tuple") and isinstance(ty, dict) and (set(ty) == {"pair"} or set(ty) == {"tuple"}):
            for a, t in zip(e["args"], list(ty.values())[0]):
                note(a, t)
        elif e.get("op") == "seq" and is_seq(ty):
            for a in e["args"]:
                note(a, "int" if ty == "seq" else ty["seq"])
        elif "ite" in e:
            note(e["ite"]["then"], ty)
            note(e["ite"]["else"], ty)

    def walk_expr(e, sc):
        # a `==`/`!=`/`in`/union-style use beside a typed name types the other side
        if not isinstance(e, dict):
            return
        if e.get("op") in ("==", "!=", "union", "inter", "diff") and len(e.get("args", [])) == 2:
            a, b = e["args"]
            for x, y in ((a, b), (b, a)):
                if isinstance(x, dict) and "var" in x and x["var"] in sc:
                    note(y, sc[x["var"]])
        if e.get("op") == "in" and len(e.get("args", [])) == 2 and isinstance(e["args"][1], dict) \
                and "var" in e["args"][1] and e["args"][1]["var"] in sc:
            st = sc[e["args"][1]["var"]]
            if is_set(st):
                note(e["args"][0], "int" if st == "set" else st["set"])
        for k in ("args",):
            for a in e.get(k, []) or []:
                walk_expr(a, sc)
        for k in ("ite", "forall", "exists"):
            if k in e:
                for v in e[k].values():
                    walk_expr(v, sc)

    def walk(stmts, sc):
        sc = dict(sc)
        for st in stmts:
            if "var" in st:
                note(st["var"]["init"], st["var"]["type"])
                walk_expr(st["var"]["init"], sc)
                sc[st["var"]["name"]] = st["var"]["type"]
            elif "assign" in st:
                note(st["assign"][1], sc.get(st["assign"][0]))
                walk_expr(st["assign"][1], sc)
            elif "return" in st:
                note(st["return"][1], sc.get(st["return"][0]))
                walk_expr(st["return"][1], sc)
            elif "if" in st:
                walk_expr(st["if"]["cond"], sc)
                walk(st["if"]["then"], sc)
                walk(st["if"]["else"], sc)
            elif "while" in st:
                walk_expr(st["while"]["cond"], sc)
                for inv in st["while"].get("invariants", []):
                    walk_expr(inv, sc)
                walk(st["while"]["body"], sc)
    for e in task.get("requires", []) + task.get("ensures", []):
        walk_expr(e, scope)
    walk(body, scope)
    if everywhere:
        for key, ty in _typed_empties(task, body).items():
            out.setdefault(key, ty)
    return out


def _typed_empties(task: dict, body: list) -> dict:
    """id(node) -> type, for every empty display whose place asks for something other than the default (the seq or
    set of ints, the map from int to int), wherever it stands: every expression of the task, its spec functions,
    methods and lemmas, typed as check_wf types them. For a lowering that must write the element type out."""
    import check_wf
    funs = {f["name"]: f for f in task.get("spec_funs", [])}
    dtypes = {d["name"]: d for d in task.get("datatypes", [])}
    units = task.get("methods", []) + task.get("lemmas", [])
    called = {u["name"]: u for u in [task] + units + list(funs.values()) if "name" in u}
    kinds = {"seq": "seq", "set": "set", "mapdisp": "map"}
    out: dict = {}

    def type_of(e, sc):
        try:
            t, errs = check_wf.expression_type(e, dict(sc), functions=funs, datatypes=dtypes)
        except Exception:                                   # noqa: BLE001  (untyped: keep the default)
            return None
        return None if errs else t

    def elem(t):
        return check_wf._elem(t) if check_wf._is_seq(t) else t.get("set", "int") if isinstance(t, dict) else "int"

    def visit(e, sc, want=None):
        if isinstance(e, list):
            for x in e:
                visit(x, sc)
            return
        if not isinstance(e, dict):
            return
        op = e.get("op")
        args = e.get("args", [])
        if op in kinds and not args:
            kind = kinds[op]
            if isinstance(want, dict) and set(want) == {kind} and want != {"map": ["int", "int"]}:
                out[id(e)] = want
        elif "ite" in e:
            visit(e["ite"]["cond"], sc)
            visit(e["ite"]["then"], sc, want)
            visit(e["ite"]["else"], sc, want)
        elif "old" in e:
            visit(e["old"], sc, want)
        elif "match" in e:
            visit(e["match"]["scrutinee"], sc)
            st = type_of(e["match"]["scrutinee"], sc)
            decl = dtypes.get(st.get("datatype"), {}) if isinstance(st, dict) else {}
            fields = {c["name"]: [f["type"] for f in c.get("fields") or []] for c in decl.get("ctors", [])}
            for a in e["match"]["arms"]:
                visit(a["body"], {**sc, **dict(zip(a.get("binders", []), fields.get(a["ctor"], [])))}, want)
        elif "call" in e:
            params = called.get(e["call"]["fun"], {}).get("params", [])
            for p, a in zip(params, e["call"]["args"]):
                visit(a, sc, p["type"])
        elif "ctor" in e:
            decl = dtypes.get(e["ctor"].get("dtype"), {})
            ctor = next((c for c in decl.get("ctors", []) if c["name"] == e["ctor"].get("name")), {})
            for f, a in zip(ctor.get("fields") or [], e["ctor"].get("args", [])):
                visit(a, sc, f["type"])
        elif any(k in e for k in ("forall", "exists", "comp")):
            q = e.get("forall") or e.get("exists") or e["comp"]
            source = q.get("seq", q.get("in"))
            st = type_of(source, sc) if source is not None else None
            sub = {**sc, q["var"]: elem(st) if st is not None else "int"}
            for k in ("lo", "hi", "seq", "in"):
                visit(q.get(k), sc)
            for k in ("cond", "body"):
                visit(q.get(k), sub)
        elif op is not None:
            if want is None and op in ("seq", "set", "mapdisp", "pair", "tuple"):
                # a display whose place gives no type takes its own type, so an empty entry beside a typed
                # entry gets the element type the typed entry gives
                want = type_of(e, sc)
            wants = [None] * len(args)
            if op == "seq" and check_wf._is_seq(want) or op == "set" and check_wf._is_set(want):
                wants = [elem(want)] * len(args)
            elif op == "mapdisp" and check_wf._is_map(want):
                wants = list(want["map"]) * (len(args) // 2)
            elif op in ("pair", "tuple") and check_wf._components(want) is not None:
                wants = list(check_wf._components(want))
            elif op in ("==", "!=", "union", "inter", "diff"):
                wants = [type_of(args[1], sc), type_of(args[0], sc)]
            elif op in ("in", "update", "at", "remove"):
                coll = type_of(args[1] if op == "in" else args[0], sc)
                if check_wf._is_map(coll):
                    key, value = coll["map"]
                    wants = [key, None] if op == "in" else [None, key, value][:len(args)]
                elif coll is not None and op == "in":
                    wants = [elem(coll), None]
                elif coll is not None and op == "update":
                    wants = [None, None, elem(coll)]
            for a, w in zip(args, wants):
                if isinstance(a, dict) and "lam" in a:      # its parameters are elements, fold's first the total
                    seq = type_of(args[2] if op == "fold" else args[0], sc)
                    names = a["lam"]["vars"]
                    tys = ([type_of(args[1], sc)] if op == "fold" else []) + [elem(seq) if seq else "int"]
                    visit(a["lam"]["body"], {**sc, **dict(zip(names, tys))})
                else:
                    visit(a, sc, w)
        else:
            for v in e.values():
                visit(v, sc)

    def stmts(ss, sc, ret=None):
        sc = dict(sc)
        for s in ss or []:
            if "var" in s:
                visit(s["var"]["init"], sc, s["var"]["type"])
                sc[s["var"]["name"]] = s["var"]["type"]
            elif "assign" in s or "return" in s:
                name, e = s.get("assign") or s["return"]
                visit(e, sc, sc.get(name))
            elif "if" in s:
                visit(s["if"]["cond"], sc)
                stmts(s["if"]["then"], sc)
                stmts(s["if"]["else"], sc)
            elif "while" in s or "par" in s:
                w = s.get("while") or s["par"]
                inner = {**sc, w["var"]: "int"} if "par" in s else sc
                for k in ("cond", "lo", "hi", "invariants", "decreases"):
                    visit(w.get(k), inner)
                stmts(w["body"], inner)
            elif "lemma" in s:
                visit({"call": {"fun": s["lemma"]["name"], "args": s["lemma"]["args"]}}, sc)
            else:
                for v in s.values():
                    visit(v, sc)

    for f in funs.values():
        sc = {p["name"]: p["type"] for p in f["params"]}
        visit(f["body"], sc, f["result"])
        visit(f.get("decreases"), sc)
    for u in [task] + units:
        sc = {p["name"]: p["type"] for p in u.get("params", []) + u.get("returns", [])}
        for k in ("requires", "ensures", "decreases"):
            visit(u.get(k), sc)
        stmts(body if u is task else u.get("body"), sc)
    return out
