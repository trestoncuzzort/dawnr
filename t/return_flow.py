"""Definite assignment for lowerings that carry a result slot through pure functions."""
from __future__ import annotations

import operator


_SCALAR = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge,
           "==": operator.eq, "!=": operator.ne, "+": operator.add, "-": operator.sub}
_SIGNS = {"<": {-1}, "<=": {-1, 0}, ">": {1}, ">=": {0, 1}, "==": {0}, "!=": {-1, 1}}
_ANY_ORDER = frozenset((-1, 0, 1))


def _orders(key, state):
    """Possible comparison results, including integer bounds from earlier conditions."""
    a, b = key
    if a == b:
        return {0}
    possible = state.get(key, _ANY_ORDER)
    if a[0] == "int" and b[0] == "var":
        lo, hi = -float("inf"), float("inf")
        for pair, signs in state.items():
            if not isinstance(pair, tuple) or pair[1] != b or pair[0][0] != "int":
                continue
            bound = pair[0][1]
            if 1 not in signs:
                lo = max(lo, bound if 0 in signs else bound + 1)
            if -1 not in signs:
                hi = min(hi, bound if 0 in signs else bound - 1)
        n = a[1]
        possible = possible & {s for s, allowed in ((-1, n < hi), (0, lo <= n <= hi), (1, lo < n))
                               if allowed}
    return possible


def _join(paths):
    """Keep facts common to the reachable paths on which the return is still unassigned."""
    live = [p for p in paths if p is not None]
    if not live:
        return None
    return {k: v for k, v in live[0].items() if all(p.get(k) == v for p in live[1:])}


def _check(unit, body, kernel):
    result = unit["returns"][0]["name"]
    params = {p["name"] for p in unit["params"] if p["type"] == "int"}

    def refuse(site):
        raise NotImplementedError(
            f"{kernel}: unassigned return {result!r} in {unit['name']!r} {site} "
            "(SPEC.md 'Early exit (v1)' and 'The twins', WRONG-VAR)")

    def comparison(expr, state):
        # Only immutable parameters and literal values can be remembered across writes.
        op = expr.get("op")
        if op not in _SIGNS:
            return None
        terms = []
        for arg in expr["args"]:
            v = arg.get("var")
            n = state.get(v, arg.get("int"))
            if type(n) is int:
                terms.append(("int", n))
            elif v in params:
                terms.append(("var", v))
            else:
                return None
        a, b = terms
        if a > b:
            return (b, a), {-s for s in _SIGNS[op]}
        return (a, b), _SIGNS[op]

    def value(expr, state):
        if "var" in expr:
            return state.get(expr["var"])
        if "int" in expr:
            return expr["int"]
        if "bool" in expr:
            return expr["bool"]
        op = expr.get("op")
        if op == "len" and expr["args"][0].get("op") == "seq":
            return len(expr["args"][0].get("args", []))
        if op in ("and", "or", "implies"):
            values = [value(e, state) for e in expr["args"]]
            if op == "implies":
                values[0] = None if values[0] is None else not values[0]
            decisive = op != "and"
            if decisive in values:
                return decisive
            return None if None in values else not decisive
        if op == "not":
            x = value(expr["args"][0], state)
            return None if x is None else not x
        if op in _SCALAR and len(expr["args"]) == 2:
            a, b = (value(e, state) for e in expr["args"])
            if a is not None and b is not None:
                return _SCALAR[op](a, b)
            cmp = comparison(expr, state)
            if cmp:
                possible = _orders(cmp[0], state)
                if possible <= cmp[1]:
                    return True
                if possible.isdisjoint(cmp[1]):
                    return False
        return None

    def assume(expr, truth, state):
        known = value(expr, state)
        if known is not None:
            return state if known == truth else None
        if expr.get("op") == "not":
            return assume(expr["args"][0], not truth, state)
        if (truth and expr.get("op") == "and") or (not truth and expr.get("op") == "or"):
            for arg in expr["args"]:
                state = assume(arg, truth, state)
                if state is None:
                    break
            return state
        if "var" in expr:
            return {**state, expr["var"]: truth}
        cmp = comparison(expr, state)
        if cmp:
            key, signs = cmp
            possible = _orders(key, state)
            allowed = possible & signs if truth else possible - signs
            return {**state, key: allowed} if allowed else None
        return state

    def reads(node, state, site):
        if state is None:
            return
        if isinstance(node, list):
            for child in node:
                reads(child, state, site)
        elif isinstance(node, dict):
            if node == {"var": result}:
                refuse(site)
            if "ite" in node:
                c = node["ite"]
                reads(c["cond"], state, site)
                for truth, arm in ((True, "then"), (False, "else")):
                    reads(c[arm], assume(c["cond"], truth, state), site)
            elif node.get("op") in ("and", "or", "implies"):
                for arg in node["args"]:
                    reads(arg, state, site)
                    state = assume(arg, node["op"] != "or", state)
                    if state is None:
                        break
            elif domain := node.get("forall") or node.get("exists") or node.get("comp"):
                for key in ("lo", "hi", "in", "seq"):
                    if key in domain:
                        reads(domain[key], state, site)
                if "lo" in domain:
                    enters = {"op": "<", "args": [domain["lo"], domain["hi"]]}
                    state = assume(enters, True, state)
                else:
                    source = domain.get("in", domain.get("seq"))
                    if source.get("op") in ("seq", "set") and not source.get("args"):
                        return
                if state is not None and domain["var"] in state:
                    state = dict(state)
                    del state[domain["var"]]
                if state is not None and "cond" in domain:
                    reads(domain["cond"], state, site)
                    state = assume(domain["cond"], True, state)
                reads(domain["body"], state, site)
            elif "match" in node:
                match = node["match"]
                reads(match["scrutinee"], state, site)
                ctor = match["scrutinee"].get("ctor", {}).get("name")
                for arm in match["arms"]:
                    if ctor is None or ctor == arm["ctor"]:
                        outer = {k: v for k, v in state.items() if k not in arm.get("binders", [])}
                        reads(arm["body"], outer, site)
            elif "lam" in node:
                lam = node["lam"]
                reads(lam["body"], {k: v for k, v in state.items() if k not in lam["vars"]}, site)
            else:
                for child in node.values():
                    reads(child, state, site)

    def block(stmts, state, breaks, continues):
        for stmt in stmts:
            if state is None:
                break
            if "if" in stmt:
                c = stmt["if"]
                reads(c["cond"], state, "in an if condition")
                state = _join(block(c[arm], assume(c["cond"], truth, state), breaks, continues)
                              for truth, arm in ((True, "then"), (False, "else")))
            elif "while" in stmt:
                w = stmt["while"]
                exits = []
                head = state
                back = None
                while head is not None:
                    reads(w.get("invariants", []), head, "at loop entry")
                    reads(w["cond"], head, "in the loop guard")
                    exits.append(assume(w["cond"], False, head))
                    entry = assume(w["cond"], True, head)
                    reads(w["decreases"], entry, "in the loop measure")
                    again = []
                    fallthrough = block(w["body"], entry, exits, again)
                    # Keep the first guard separate: a counted loop can be known to enter.
                    # At a back edge, facts only disappear until the loop state stabilizes.
                    head = _join([back, fallthrough, *again])
                    if head == back:
                        break
                    back = head
                state = _join(exits)
            elif "break" in stmt or "continue" in stmt:
                (breaks if "break" in stmt else continues).append(state)
                return None
            elif "assign" in stmt or "return" in stmt or "var" in stmt:
                if "var" in stmt:
                    name, expr = stmt["var"]["name"], stmt["var"]["init"]
                else:
                    name, expr = stmt.get("assign", stmt.get("return"))
                reads(expr, state, "on the right-hand side")
                if name == result:
                    return None
                known = value(expr, state)
                state = dict(state)
                if known is None:
                    state.pop(name, None)
                else:
                    state[name] = known
            else:
                reads(stmt, state, "before its first assignment")
        return state

    state = {}
    for req in unit.get("requires", []):
        state = assume(req, True, state)
        if state is None:
            return
    if block(body, state, [], []) is not None:
        refuse("at the end of the body")


def require_assigned_return(task, body, kernel):
    """Check the selected body and each method before a backend constructs any placeholder terms."""
    _check(task, task["body"] if body is None else body, kernel)
    for method in task.get("methods", []):
        _check(method, method["body"], kernel)
