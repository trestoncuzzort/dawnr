#!/usr/bin/env python3
"""t/to_rust.py -- a `t` task written as one plain Rust `pub fn`, for the fuzzer of the Rust reader (2026-12-15).

    import to_rust
    src, name = to_rust.translate(task)      # Rust source of one `pub fn`, and its name
    to_rust.FRAGMENT                         # one paragraph: what is printed

The pattern is t/to_python.py (its `_Writer`): one pass over the task's tree, one text per construct. The difference is
the stake. A Python function run beside `t` is checked on every input before it is shown; here the Rust is read back into
`t` by a separate reader and the two programs are compared, so the printer must write ONLY what it can write exactly.
What it cannot write raises `Unprinted`, named by the construct, and a wrong writing is never an answer.

What is printed, and as what (the semantics are t/interp.py's `ev` and `exec_body`):

    int, seq                      i64, Vec<i64>
    the result r                  `let mut r: T;` with no value at the top, `r` as the tail; `return r, e` is `return e;`
    + - *, neg, comparisons,
    and, or, not                  the same operators, every operand parenthesised unless it is a name, a literal or a call
    implies(a, b)                 (!a || b)
    ite(c, a, b)                  (if c { a } else { b })
    div(a, b), mod(a, b)          a.div_euclid(b), a.rem_euclid(b)
    len(s)                        (s.len() as i64)
    at(s, i)                      s[i as usize]
    a sequence literal            vec![...]
    x := x + [e, ...]             x.push(e); for each
    x := update(x, i, v)          x[i as usize] = v;
    slice(s, a, b)                s[a as usize..b as usize].to_vec()
    pair(a, b), as the result     (a, b)

`t` has no bound on an int and Rust's i64 has one, and Rust's `usize` index is unsigned. The Rust is meant to be built
with overflow checks on, where an i64 overflow is a panic (Reference, "Operator expressions": integer operators panic
when they overflow in debug mode), a negative index cast `as usize` is a huge index and panics at the bounds check
(Vec docs: an index not in the Vec panics; slice indexing by a range panics when the start is past the end or the end is
out of bounds), and a division by zero panics, as does `i64::MIN` divided by -1 (i64 docs for div_euclid and rem_euclid).
Each of these is "Rust gave no answer", never a wrapped number, and the printer adds no guard for them. Euclidean
division is what `t` defines (SPEC.md "Division and modulo": 0 <= r < |y|), and it is what div_euclid and rem_euclid
compute for every sign of both operands (i64 docs, with their examples for negative operands).

Six rules of Rust the text is shaped by:
  * a method cannot be called on a number whose type is not known (rustc E0689), so the receiver of div_euclid or
    rem_euclid, and the source of an `as usize`, is written with `i64` suffixes when no part of it has a type; a literal
    written directly before `as usize` takes that type and is left alone, and a negative one is suffixed because a
    negation of a `usize` literal is an error. What has a type (`typed`): a name, `len`, a call of div or mod, and an
    operation, an `if`, an element or a slice of a sequence literal when a part of it has; an int literal has none;
  * a number that nothing types is a 32-bit number ("If the program context under-constrains the type, it defaults to
    the signed 32-bit integer `i32`", Reference, "Integer literal expressions"), and under the sandbox's
    `--cap-lints allow` the lint that would object to a literal past i32 is off, so it wraps without a word
    (`3000000000 > 5` is false). A comparison of two ints or two seqs of which neither side has a type is therefore
    written with `i64` suffixes on both sides; a comparison with a typed side is not, the typed side fixes the other;
  * a Vec is moved when it is used as a value, so a sequence name is printed only where it is read (len, at, slice,
    ==, !=, the sequence pushed to or written in place), never as a copy (`y := x`), which is `Unprinted("seq copy")`;
    a `return` of a name is a move at the end of the function and is printed;
  * an empty `vec![]` has a type only where Rust is told one, so it is printed as the whole value of an assignment, a
    declaration or a return, and refused elsewhere;
  * `x[i] = v` borrows x mutably before `i` is read (rustc E0502), so an index that reads x is refused, and a push of
    several elements reads x after the earlier pushes, so a later element that reads x is refused;
  * the result is declared with no value (a start value would give Rust an answer where `t` has none), and rustc refuses
    a read of a name that may have none (E0381: "It is not allowed to use or capture an uninitialized variable"), so a
    program is printed only if it compiles in that respect. The rule, from measurements, keeps two facts along the
    statements: the result has a value on every path to here, and here can be reached. An assignment to the result gives
    it a value (its right side is read first); `return` makes the rest of its block unreachable; after an `if` the end is
    reachable if either branch's is, and the result has a value if it has in every branch whose end is reachable; a
    `while` is checked with the facts from before it, and after it they are those facts (it may run no round, and
    `while true` is not special). A read of the result, by any use of its name (also a push or an indexed write), at a
    reachable point without a value is `Unprinted("result read before it has a value")`; a reachable end without a value
    is `Unprinted("result not set on every path")`. Code that cannot be reached is not checked, as in rustc.

A name that is a Rust keyword gets `_` appended, and two names that then meet are `Unprinted("name clash")`. A parameter
the body assigns is printed `mut`, and so is a local the body assigns. The loop's invariants, `decreases`, `requires`
and `ensures` are not part of the program and are not printed.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import surface                                                  # noqa: E402

INDENT = "    "
I64_MIN, I64_MAX = -(1 << 63), (1 << 63) - 1
FRAGMENT = (
    "The printed fragment is a task with parameters of type int and seq and one result of type int, bool, seq or a pair "
    "whose two parts are each int or bool, whose body uses no spec_funs, methods or datatypes and only the statements var, "
    "assign, if, while and return, over int literals within i64, bool literals, names, + - * and neg, div and mod "
    "(Euclidean), the comparisons, and, or, not, implies, ite, len, at, slice, sequence literals, x := x + [e, ...], "
    "x := update(x, i, v) and, as the result's value, pair; every other construct, every sequence copied as a value, and "
    "every program that reads the result where it may have no value or leaves it unset on a path is refused by name.")
# the strict and the reserved keywords of the Reference (doc.rust-lang.org/reference/keywords.html), `_` included; the
# weak ones (union, macro_rules, raw, safe) are ordinary names
_KEYWORDS = frozenset((
    "as async await break const continue crate dyn else enum extern false fn for if impl in let loop match mod move mut pub "
    "ref return self Self static struct super trait true type unsafe use where while _ abstract become box do final gen macro "
    "override priv try typeof unsized virtual yield").split())
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_SCALARS = ("int", "bool", "seq")
_RUST = {"int": "i64", "bool": "bool", "seq": "Vec<i64>"}
_COMPARE = ("==", "!=", "<", "<=", ">", ">=")
_ORDER = ("<", "<=", ">", ">=")


class Unprinted(Exception):
    """A construct with no Rust writing in the fragment; `what` names it (an operator, a statement, a type)."""

    def __init__(self, what: str):
        super().__init__(f"no Rust writing for {what}")
        self.what = what


def _ill() -> Unprinted:
    return Unprinted("ill-typed")


def _words(ty) -> str:
    try:
        return surface._print_type(ty)
    except Exception:                                           # noqa: BLE001 -- words for a refusal
        return str(ty)


def _is_pair(ty) -> bool:
    return (isinstance(ty, dict) and len(ty) == 1 and isinstance(ty.get("pair"), list) and len(ty["pair"]) == 2
            and all(c in ("int", "bool") for c in ty["pair"]))


def _rust_type(ty) -> str:
    if _is_pair(ty):
        return "(" + ", ".join(_RUST[c] for c in ty["pair"]) + ")"
    return _RUST[ty]


def _rename(name: str) -> str:
    return name + "_" if name in _KEYWORDS else name


def _statements(body: list):
    """Every statement of a body, at any depth of `if` and `while`."""
    for s in body:
        yield s
        if "if" in s:
            yield from _statements(s["if"].get("then", []))
            yield from _statements(s["if"].get("else", []))
        elif "while" in s:
            yield from _statements(s["while"].get("body", []))


def _mentions(e, name: str) -> bool:
    if isinstance(e, dict):
        return e.get("var") == name or any(_mentions(v, name) for v in e.values())
    if isinstance(e, list):
        return any(_mentions(v, name) for v in e)
    return False


def _top(r: tuple) -> str:
    """An expression's text without the one pair of parentheses around the whole of it."""
    text, _ty, wrapped = r
    return text[1:-1] if wrapped else text


class _Writer:
    def __init__(self, task: dict):
        self.task = task
        self.scopes: list[dict] = []
        self.assigned: set = set()
        self.suffix = False                 # literals written with `i64`: inside a part of the program that has no type
        self.rn: dict = {}
        self.ret = ""
        self.ret_type = None

    # ---------------------------------------------------------------------------------------------- names --
    def declare(self, name: str, ty) -> None:
        if any(name in sc for sc in self.scopes):
            raise Unprinted("redeclared name")
        self.scopes[-1][name] = ty

    def lookup(self, name: str):
        for sc in reversed(self.scopes):
            if name in sc:
                return sc[name]
        raise Unprinted("undeclared name")

    def check_names(self, task: dict) -> None:
        names = [p["name"] for p in task["params"]] + [task["returns"][0]["name"]]
        names += [s["var"]["name"] for s in _statements(task["body"]) if isinstance(s.get("var"), dict)]
        if not all(isinstance(n, str) and _IDENT.match(n) for n in names + [task["name"]]):
            raise Unprinted("identifier")
        self.rn = {n: _rename(n) for n in names}
        if len(set(self.rn.values())) != len(set(names)):
            raise Unprinted("name clash")
        self.assigned = {s["assign"][0] for s in _statements(task["body"]) if "assign" in s}

    # ---------------------------------------------------------------------------------------- expressions --
    def typed(self, e: dict) -> bool:
        """Whether rustc can type `e` from the expression alone. A name, a length and a call of div_euclid (whose receiver
        is suffixed when it has no type) have a type; a literal has none; an operation, an `if`, an element of a sequence
        or a slice of one has a type when a part of it has."""
        if "int" in e or "bool" in e:
            return False
        if "ite" in e:
            return self.typed(e["ite"]["then"]) or self.typed(e["ite"]["else"])
        op, args = e.get("op"), e.get("args", [])
        if op in ("+", "-", "*", "seq"):
            return any(self.typed(a) for a in args)
        if op in ("neg", "at", "slice"):
            return self.typed(args[0])
        return True

    def operand(self, e: dict, cast: bool) -> tuple:
        """An int that rustc must be able to type without help: the receiver of a method (`cast` False) or the source of
        `as usize` (`cast` True, where a literal written bare takes the type of the cast)."""
        bare = cast and type(e.get("int")) is int and e["int"] >= 0
        saved = self.suffix
        self.suffix = False if bare else saved or not self.typed(e)
        try:
            r = self.x(e)
        finally:
            self.suffix = saved
        if r[1] != "int":
            raise _ill()
        return r

    def want(self, e: dict, ty: str) -> str:
        r = self.x(e)
        if r[1] != ty:
            raise _ill()
        return r[0]

    def val(self, e: dict, top: bool, moves_ok: bool = False) -> tuple:
        """An expression whose value is stored or returned, where a Vec named by a variable would be moved."""
        if e.get("op") == "seq" and not e.get("args"):
            if top:
                return "vec![]", "seq", False
            raise Unprinted("empty sequence literal")
        r = self.x(e)
        if r[1] == "seq" and "var" in e and not moves_ok:
            raise Unprinted("seq copy")
        return r

    def x(self, e: dict) -> tuple:
        """(text, type, whether the text is wrapped in one pair of parentheses). The text is a name, a literal, a call, an
        index or a parenthesised group, so it can be an operand of anything with its meaning unchanged."""
        if "int" in e:
            n = e["int"]
            if type(n) is not int or not I64_MIN <= n <= I64_MAX:
                raise Unprinted("integer literal")
            text = f"{abs(n)}{'i64' if self.suffix else ''}"
            return (f"(-{text})", "int", True) if n < 0 else (text, "int", False)
        if "bool" in e:
            return ("true" if e["bool"] else "false"), "bool", False
        if "var" in e:
            if not isinstance(e["var"], str):
                raise Unprinted("var")
            ty = self.lookup(e["var"])
            if not (ty in _SCALARS):
                raise Unprinted("pair")
            return self.rn[e["var"]], ty, False
        if "ite" in e:
            c = e["ite"]
            cond = self.x(c["cond"])
            a, b = self.val(c["then"], False), self.val(c["else"], False)
            if cond[1] != "bool" or a[1] != b[1]:
                raise _ill()
            return f"(if {_top(cond)} {{ {_top(a)} }} else {{ {_top(b)} }})", a[1], True
        if "op" not in e:
            raise Unprinted(next(iter(e)) if e else "empty expression")
        op, args = e["op"], e.get("args", [])
        if op in ("and", "or"):
            if not args:
                raise _ill()
            return "(" + (" && " if op == "and" else " || ").join(self.want(a, "bool") for a in args) + ")", "bool", True
        if op in ("implies", "+", "-", "*", "div", "mod", "at", "slice", "len", "neg", "not", "seq", *_COMPARE):
            return self.known(op, args)
        raise Unprinted(op)

    def known(self, op: str, args: list) -> tuple:
        n = {"not": 1, "neg": 1, "len": 1, "seq": None, "slice": 3}.get(op, 2)
        if n is not None and len(args) != n:
            raise _ill()
        if op == "not":
            return f"(!{self.want(args[0], 'bool')})", "bool", True
        if op == "neg":
            return f"(-{self.want(args[0], 'int')})", "int", True
        if op == "implies":
            return f"(!{self.want(args[0], 'bool')} || {self.want(args[1], 'bool')})", "bool", True
        if op == "len":
            return f"({self.want(args[0], 'seq')}.len() as i64)", "int", True
        if op == "seq":
            elems = [self.x(a) for a in args]
            if not elems:
                raise Unprinted("empty sequence literal")
            if any(r[1] != "int" for r in elems):
                raise _ill()
            return "vec![" + ", ".join(_top(r) for r in elems) + "]", "seq", False
        if op == "at":
            s = self.want(args[0], "seq")
            return f"{s}[{self.operand(args[1], True)[0]} as usize]", "int", False
        if op == "slice":
            s = self.want(args[0], "seq")
            lo, hi = self.operand(args[1], True)[0], self.operand(args[2], True)[0]
            return f"{s}[{lo} as usize..{hi} as usize].to_vec()", "seq", False
        if op in ("div", "mod"):
            recv = self.operand(args[0], False)[0]
            arg = self.x(args[1])
            if arg[1] != "int":
                raise _ill()
            return f"{recv}.{'div_euclid' if op == 'div' else 'rem_euclid'}({_top(arg)})", "int", False
        a = self.x(args[0])
        if op == "+" and a[1] == "seq":
            raise Unprinted("seq concatenation")
        b = self.x(args[1])
        if op in _COMPARE and a[1] == b[1] and (op not in _ORDER or a[1] == "int"):
            if a[1] != "bool" and not self.suffix and not (self.typed(args[0]) or self.typed(args[1])):
                # rustc types two sides that nothing types as i32, and a literal past i32 wraps without a word
                self.suffix = True
                try:
                    a, b = self.x(args[0]), self.x(args[1])
                finally:
                    self.suffix = False
            return f"({a[0]} {op} {b[0]})", "bool", True
        if op in ("+", "-", "*") and a[1] == b[1] == "int":
            return f"({a[0]} {op} {b[0]})", "int", True
        raise _ill()

    # ----------------------------------------------------------------------------------------- statements --
    def cond(self, e: dict) -> str:
        r = self.x(e)
        if r[1] != "bool":
            raise _ill()
        return r[0] if "ite" in e else _top(r)

    def block(self, body: list, depth: int, out: list) -> None:
        self.scopes.append({})
        for s in body:
            self.stmt(s, depth, out)
        self.scopes.pop()

    def assign(self, name: str, e: dict, pad: str, out: list) -> None:
        ty, rn = self.lookup(name), self.rn[name]
        op, args = e.get("op"), e.get("args", [])
        if ty == "seq" and op == "+" and len(args) == 2 and args[0] == {"var": name}:
            elems = args[1].get("args", []) if args[1].get("op") == "seq" else []
            if elems:
                if any(_mentions(el, name) for el in elems[1:]):
                    raise Unprinted("seq append reading its own sequence")
                for el in elems:
                    r = self.x(el)
                    if r[1] != "int":
                        raise _ill()
                    out.append(f"{pad}{rn}.push({_top(r)});")
                return
        if ty == "seq" and op == "update" and len(args) == 3 and args[0] == {"var": name}:
            if _mentions(args[1], name):
                # rustc E0502: `s[s.len() - 1] = v` borrows s mutably before the index reads it
                raise Unprinted("update index reading its own sequence")
            i = self.operand(args[1], True)[0]
            v = self.x(args[2])
            if v[1] != "int":
                raise _ill()
            out.append(f"{pad}{rn}[{i} as usize] = {_top(v)};")
            return
        out.append(f"{pad}{rn} = {self.stored(ty, e)};")

    def stored(self, ty, e: dict, moves_ok: bool = False) -> str:
        """The text of `e` as the whole value of a place of type `ty`."""
        if _is_pair(ty) and e.get("op") == "pair":
            parts = [self.x(a) for a in e.get("args", [])]
            if [r[1] for r in parts] != ty["pair"]:
                raise _ill()
            return "(" + ", ".join(_top(r) for r in parts) + ")"
        r = self.val(e, True, moves_ok)
        if r[1] != ty:
            raise _ill()
        return _top(r)

    def stmt(self, s: dict, depth: int, out: list) -> None:
        pad = INDENT * depth
        if "assign" in s:
            name, e = s["assign"]
            self.assign(name, e, pad, out)
        elif "return" in s:
            name, e = s["return"]
            if name != self.ret:
                raise Unprinted("return of another name")
            out.append(f"{pad}return {self.stored(self.ret_type, e, True)};")
        elif "var" in s:
            d = s["var"]
            if d["type"] not in _SCALARS:
                raise Unprinted(f"type {_words(d['type'])}")
            text = self.stored(d["type"], d["init"])
            self.declare(d["name"], d["type"])
            mut = "mut " if d["name"] in self.assigned else ""
            out.append(f"{pad}let {mut}{self.rn[d['name']]}: {_RUST[d['type']]} = {text};")
        elif "if" in s:
            c = s["if"]
            out.append(f"{pad}if {self.cond(c['cond'])} {{")
            self.block(c["then"], depth + 1, out)
            if c.get("else"):
                out.append(f"{pad}}} else {{")
                self.block(c["else"], depth + 1, out)
            out.append(f"{pad}}}")
        elif "while" in s:
            w = s["while"]
            out.append(f"{pad}while {self.cond(w['cond'])} {{")
            self.block(w["body"], depth + 1, out)
            out.append(f"{pad}}}")
        else:
            raise Unprinted(f"statement {next(iter(s)) if s else 'empty'}")

    # ------------------------------------------------------------------------------- the result has a value --
    def read(self, e: dict, has: bool) -> None:
        if not has and _mentions(e, self.ret):
            raise Unprinted("result read before it has a value")

    def flow(self, body: list, has: bool) -> tuple:
        """(whether the result has a value on every path to the end of `body`, whether the end can be reached), for a body
        entered at a reachable point. rustc refuses to read a name that may have no value (E0381) and does not look at code
        that cannot be reached; a loop may run no round, so what it assigns does not count after it."""
        for s in body:
            if "assign" in s:
                name, e = s["assign"]
                self.read(e, has)
                has = has or name == self.ret
            elif "return" in s:
                self.read(s["return"][1], has)
                return has, False
            elif "var" in s:
                self.read(s["var"]["init"], has)
            elif "if" in s:
                c = s["if"]
                self.read(c["cond"], has)
                ends = [self.flow(c["then"], has), self.flow(c.get("else", []), has)]
                reached = [h for h, r in ends if r]
                if not reached:
                    return True, False
                has = all(reached)
            elif "while" in s:
                self.read(s["while"]["cond"], has)
                self.flow(s["while"]["body"], has)
        return has, True

    # --------------------------------------------------------------------------------------------- function --
    def function(self) -> tuple:
        task = self.task
        if len(task["returns"]) != 1:
            raise Unprinted("results")
        for p in task["params"]:
            if p["type"] not in ("int", "seq"):
                raise Unprinted(f"parameter type {_words(p['type'])}")
        self.ret, self.ret_type = task["returns"][0]["name"], task["returns"][0]["type"]
        if not (self.ret_type in _SCALARS or _is_pair(self.ret_type)):
            raise Unprinted(f"result type {_words(self.ret_type)}")
        self.check_names(task)
        self.scopes = [{}]
        for p in task["params"]:
            self.declare(p["name"], p["type"])
        self.declare(self.ret, self.ret_type)
        body: list = []
        for s in task["body"]:
            self.stmt(s, 1, body)
        has, reach = self.flow(task["body"], False)
        if reach and not has:
            raise Unprinted("result not set on every path")
        params = ", ".join(f"{'mut ' if p['name'] in self.assigned else ''}{self.rn[p['name']]}: {_RUST[p['type']]}"
                           for p in task["params"])
        name = _rename(task["name"])
        rn = self.rn[self.ret]
        lines = [f"pub fn {name}({params}) -> {_rust_type(self.ret_type)} {{",
                 f"{INDENT}let mut {rn}: {_rust_type(self.ret_type)};"] + body + [f"{INDENT}{rn}", "}"]
        return "\n".join(lines) + "\n", name


def translate(task: dict) -> tuple[str, str]:
    """(the Rust source of one `pub fn`, its name). Raises `Unprinted` for whatever the fragment does not write."""
    try:
        return _Writer(task).function()
    except (KeyError, IndexError, TypeError, ValueError, AttributeError) as why:
        raise Unprinted("malformed task") from why
