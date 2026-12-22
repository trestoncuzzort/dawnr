#!/usr/bin/env python3
r"""t/c_machine.py - one C function with an ACSL contract, as a `t` task that keeps C's integer limits.

    python3 t/c_machine.py FILE.c --function NAME [--sites] [--include DIR]

The data model is x86-64 Linux (LP64): char is signed and 8 bits, short 16, int 32, long, long long and size_t
64. A C integer is a t `int`. Each operation C can leave undefined is a call of a small t method whose `requires`
is exactly the defined case, so every prover owes it at the call. Unsigned arithmetic and conversions to unsigned
are reductions modulo 2^width. A conversion to a narrower signed type follows GCC (reduce modulo 2^width into
range). Contracts are read over mathematical integers; only the body is machine arithmetic. A construct this file
does not handle is refused by name, never guessed.

The C reader (preprocessor, parser, contract parser) is t/lift_acsl.py's.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import namedtuple
from dataclasses import dataclass
from pathlib import Path

import surface
import tlib
from lift_acsl import (NUM_RE, AcslRefusal, CType, E, Parser, Preprocessor, Program, Translator, free_vars,
                       parse_annot_text, scan, subst, walk)

Refused = AcslRefusal

# ------------------------------------------------------------------- C types --

IT = namedtuple("IT", "signed bits")            # an integer type; _Bool is the one-bit unsigned type
BOOL, INT, SIZE_T = IT(False, 1), IT(True, 32), IT(False, 64)
BITS = {"char": 8, "short": 16, "int": 32, "long": 64}


def low(t: IT) -> int:
    return -(1 << (t.bits - 1)) if t.signed else 0


def high(t: IT) -> int:
    return (1 << (t.bits - 1)) - 1 if t.signed else (1 << t.bits) - 1


def tag(t: IT) -> str:
    return ("i" if t.signed else "u") + str(t.bits)


def promote(t: IT) -> IT:
    return INT if t.bits < 32 else t


def common(a: IT, b: IT) -> IT:
    """The usual arithmetic conversions (ISO C 6.3.1.8). long and long long have one representation, so merging
    their ranks changes no value."""
    a, b = promote(a), promote(b)
    if a.signed == b.signed:
        return max(a, b, key=lambda t: t.bits)
    u, s = (a, b) if not a.signed else (b, a)
    return u if u.bits >= s.bits else s


def literal_type(text: str, value: int) -> IT:
    """The type of an integer constant (ISO C 6.4.4.1): the first of the suffix's list that holds it."""
    suffix = NUM_RE.fullmatch(text).group(2).lower()
    if suffix not in ("", "u", "l", "ul", "lu", "ll", "ull", "llu"):
        raise Refused("literal", text)
    decimal = text[0] != "0"
    for bits in ((64,) if "l" in suffix else (32, 64)):
        if "u" not in suffix and value <= high(IT(True, bits)):
            return IT(True, bits)
        if ("u" in suffix or not decimal) and value <= high(IT(False, bits)):
            return IT(False, bits)
    raise Refused("literal", f"{text} fits no type")


# ------------------------------------------------------------ t expressions --

def I(n):
    return {"int": n}


def V(x):
    return {"var": x}


def op(o, *args):
    return {"op": o, "args": list(args)}


def ite(c, a, b):
    return {"ite": {"cond": c, "then": a, "else": b}}


def assign(name, value):
    return {"assign": [name, value]}


def declare(name, type_, init):
    return {"var": {"name": name, "type": type_, "init": init}}


def if_(cond, then, else_):
    return {"if": {"cond": cond, "then": then, "else": else_}}


def in_range(x, t: IT):
    return op("and", op("<=", I(low(t)), x), op("<=", x, I(high(t))))


def is_trunc_quotient(a, b):
    """C's quotient, truncated toward zero; t's div is Euclidean and agrees with it on a non-negative dividend."""
    return ite(op(">=", a, I(0)), op("div", a, b), op("neg", op("div", op("neg", a), b)))


def trunc_remainder(a, b):
    return ite(op(">=", a, I(0)), op("mod", a, b), op("neg", op("mod", op("neg", a), b)))


def convert_expr(x, src, dst: IT):
    """x, of type src (None: a mathematical integer), converted to dst."""
    if dst == BOOL:
        if src == BOOL:
            return x
        return I(int(x["int"] != 0)) if "int" in x else ite(op("!=", x, I(0)), I(1), I(0))
    if src is not None and low(dst) <= low(src) and high(src) <= high(dst):
        return x
    size = 1 << dst.bits
    half = size >> 1 if dst.signed else 0
    if "int" in x:
        return I((x["int"] + half) % size - half)
    if not dst.signed:
        return op("mod", x, I(size))
    return op("-", op("mod", op("+", x, I(half)), I(size)), I(half))


# ------------------------------------------------------------------- parser --

class CParser(Parser):
    """lift_acsl's parser, keeping what machine arithmetic needs: a literal's spelling, `sizeof`, and the name of
    a comma expression."""

    def primary(self) -> E:
        first = self.peek()
        x = super().primary()
        if first.kind == "num":
            follow = self.peek()
            if follow.text == "." or follow.kind == "id":
                raise Refused("literal", first.text + follow.text, first.at())
            x.text = first.text           # the suffix and base decide the type
        return x

    def unary(self) -> E:
        t = self.peek()
        if t.kind == "id" and t.text == "sizeof" and not self.logic_mode:
            self.next()
            if self.is_("(") and self.at_type(1):
                self.next()
                ty = self.ctype()
                self.expect(")")
                return E("sizeof", (ty, None), t.line)
            return E("sizeof", (None, self.unary()), t.line)
        return super().unary()

    def expect(self, text: str):
        if text in (")", ";", "]") and self.is_(","):
            raise Refused("comma-expression", ",", self.peek().at())
        return super().expect(text)


def literal_of(e: E):
    """(text, value) when e is an integer constant as written, else None. The base parser wraps a `u` constant in
    a cast that carries the constant's own spelling."""
    if e.k == "int":
        return getattr(e, "text", str(e.a[0])), e.a[0]
    if e.k == "cast" and hasattr(e, "text"):
        return e.text, e.a[1].a[0]
    return None


# ------------------------------------------------------------------ program --

_U, _S = False, True
TYPEDEFS = {name: CType("int", signed, width, name=name) for name, signed, width in (
    ("int8_t", _S, "char"), ("uint8_t", _U, "char"), ("int16_t", _S, "short"), ("uint16_t", _U, "short"),
    ("int32_t", _S, "int"), ("uint32_t", _U, "int"), ("int64_t", _S, "long"), ("uint64_t", _U, "long"),
    ("size_t", _U, "long"), ("ssize_t", _S, "long"), ("ptrdiff_t", _S, "long"))}
TYPEDEFS["_Bool"] = TYPEDEFS["bool"] = CType("bool", name="_Bool")

# <limits.h> and <stdint.h> names lift_acsl does not define, and the target's predefined macros: an undefined one
# would silently send an #ifdef down the other branch.
MACROS = {
    "__LP64__": "1", "_LP64": "1", "__x86_64__": "1", "__x86_64": "1", "__amd64__": "1", "__amd64": "1",
    "__linux__": "1", "__linux": "1", "__unix__": "1", "__unix": "1", "__GNUC__": "4", "__STDC__": "1",
    "SCHAR_MIN": "(-127-1)", "SCHAR_MAX": "127", "UCHAR_MAX": "255", "CHAR_MIN": "(-127-1)", "CHAR_MAX": "127",
    "LONG_MIN": "(-9223372036854775807L-1L)", "LONG_MAX": "9223372036854775807L", "ULONG_MAX": "18446744073709551615UL",
    "LLONG_MIN": "(-9223372036854775807LL-1LL)", "LLONG_MAX": "9223372036854775807LL",
    "ULLONG_MAX": "18446744073709551615ULL", "SIZE_MAX": "18446744073709551615UL",
    "INT8_MIN": "(-127-1)", "INT8_MAX": "127", "UINT8_MAX": "255",
    "INT16_MIN": "(-32767-1)", "INT16_MAX": "32767", "UINT16_MAX": "65535",
    "INT32_MIN": "(-2147483647-1)", "INT32_MAX": "2147483647", "UINT32_MAX": "4294967295U",
    "INT64_MIN": "(-9223372036854775807L-1L)", "INT64_MAX": "9223372036854775807L",
    "UINT64_MAX": "18446744073709551615UL",
}


class CProgram(Program):
    """lift_acsl's program, also keeping each function's tokens and the constant globals."""

    parser_class = CParser

    def __init__(self, unit):
        self.globals: dict = {}       # name -> (ctype, is_array, size expr, initializer) or None (not a constant)
        self.spans: dict = {}         # function name -> its tokens
        super().__init__(unit)

    def _parse(self) -> None:
        self.typedefs.update(TYPEDEFS)
        super()._parse()

    def _annot_parser(self, tok):
        p = parse_annot_text(tok, self.unit.macros, self.typedefs)
        return CParser(p.toks[:-1], self.typedefs, p.macros, logic_mode=True)

    def _function(self, p, pending):
        start = p.i
        if not p.accept("_Bool"):
            p.ctype()
        name = p.ident().text
        if p.is_("("):
            p.i = start
            out = super()._function(p, pending)
            span = p.toks[start:p.i]
            if name not in self.spans or any(t.text == "{" for t in span):     # a definition beats a prototype
                self.spans[name] = span
            return out
        p.i = start
        self._global(p)
        return None

    def _global(self, p) -> None:
        start, depth = p.i, 0
        while p.peek().kind != "eof":
            t = p.next()
            depth += (t.text == "{") - (t.text == "}")
            if t.text == ";" and depth == 0:
                break
        toks = p.toks[start:p.i]
        words = {t.text for t in toks if t.kind == "id"}
        q = CParser(toks, self.typedefs)
        try:
            ty = q.ctype()
            while True:
                name = q.ident().text
                self.globals[name] = None
                array, size, init = q.accept("["), None, None
                if array:
                    size = None if q.is_("]") else q.expr()
                    q.expect("]")
                if q.accept("="):
                    if array:
                        q.expect("{")
                        init = []
                        while not q.is_("}"):
                            init.append(q.expr())
                            if not q.accept(","):
                                break
                        q.expect("}")
                    else:
                        init = q.expr()
                if {"static", "const"} <= words and "volatile" not in words and ty.kind in ("int", "bool") \
                        and init is not None:
                    self.globals[name] = (ty, array, size, init)
                if not q.accept(","):
                    break
            q.expect(";")
        except Refused:
            pass                      # refused by name where the function uses it


# -------------------------------------------------------------- translation --

@dataclass
class Var:
    name: str                  # the t name
    type: IT                   # for a seq, the element's
    kind: str                  # local | out | seq


@dataclass
class Translated:
    text: str
    task: dict
    sites: list
    notes: list


BANNED = {"goto": "goto", "switch": "switch", "union": "union", "struct": "struct", "volatile": "volatile",
          "float": "float", "double": "float", "asm": "inline-assembly", "__asm__": "inline-assembly",
          "__asm": "inline-assembly", "__attribute__": "attribute", "extern": "extern", "_Atomic": "atomic"}
RESERVED = surface.KEYWORDS | {"old", "assert", "method", "inline", "lemma"}
ARITH = {"+": "add", "-": "sub", "*": "mul", "/": "div", "%": "rem"}
SHIFTS_AND_BITS = {"<<": "shift", ">>": "shift", "&": "bit-operation", "|": "bit-operation", "^": "bit-operation"}
COMPARE = ("==", "!=", "<", "<=", ">", ">=")


def ctext(e) -> str:
    """The C text of an expression, for the site map."""
    def wrap(x):
        s = ctext(x)
        return f"({s})" if x.k in ("bin", "ite", "assign") and literal_of(x) is None else s
    lit = literal_of(e)
    if lit:
        return lit[0]
    k, a = e.k, e.a
    if k == "var":
        return a[0]
    if k == "bool":
        return "true" if a[0] else "false"
    if k == "un":
        return a[0] + wrap(a[1])
    if k == "bin":
        return f"{wrap(a[1])} {a[0]} {wrap(a[2])}"
    if k == "assign":
        return f"{ctext(a[1])} {a[0]} {ctext(a[2])}"
    if k == "incr":
        return a[0] + ctext(a[1]) if a[2] else ctext(a[1]) + a[0]
    if k == "index":
        return f"{wrap(a[0])}[{ctext(a[1])}]"
    if k == "ite":
        return f"{wrap(a[0])} ? {wrap(a[1])} : {wrap(a[2])}"
    if k == "cast":
        return f"({a[0].show()}){wrap(a[1])}"
    if k == "sizeof":
        return f"sizeof({a[0].show() if a[0] else ctext(a[1])})"
    return k


class Machine:
    def __init__(self, prog: CProgram, fname: str, file: str):
        self.prog, self.fname, self.file = prog, fname, file
        self.func = prog.funcs[fname]
        self.line = 0
        self.scopes: list[dict] = []
        self.da: set = set()                  # t names assigned on every path to here
        self.cnames = {t.text for t in prog.spans[fname] if t.kind == "id"} | {p for _, p in self.func.params}
        self.taken: set = set()               # t names in use
        self.methods: dict = {}
        self.method_names: dict = {}
        self.pure: dict = {}                  # temporary -> the expression it stands for when nothing is undefined
        self.sites: list = []
        self.notes: list = []

    # -- helpers
    def refuse(self, reason: str, detail: str = ""):
        raise Refused(reason, detail, f"{self.file}:{self.line}" if self.line else self.file)

    def note(self, text: str) -> None:
        if text not in self.notes:
            self.notes.append(text)

    def fresh(self, base: str) -> str:
        """A t name for something this file introduces: no name of the C function, none already taken."""
        k = 1
        while f"{base}_{k}" in self.taken or f"{base}_{k}" in self.cnames:
            k += 1
        self.taken.add(f"{base}_{k}")
        return f"{base}_{k}"

    def keep(self, cname: str) -> str:
        """The t name of a C name: itself unless t cannot spell it or it is already taken."""
        base = cname.lstrip("_") or "v"
        if not base[0].isalpha():
            base = "v" + base
        if base == cname and base not in self.taken and base not in RESERVED:
            self.taken.add(base)
            return base
        return self.fresh(base)

    def itype(self, ty: CType, what: str = "") -> IT:
        if ty.kind == "int":
            return IT(ty.signed, BITS[ty.width])
        if ty.kind == "bool":
            return BOOL if ty.name == "_Bool" else INT        # `typedef int bool` is an int
        self.refuse({"ptr": "pointer", "void": "void"}.get(ty.kind, ty.kind), what)

    def lookup(self, cname: str):
        for scope in reversed(self.scopes):
            if cname in scope:
                return scope[cname]
        return None

    def read(self, var: Var):
        if var.name not in self.da:
            self.refuse("uninitialized-read", var.name)
        return V(var.name)

    def site(self, kind: str, e: E, method: str) -> None:
        self.sites.append({"kind": kind, "file": self.file, "line": e.line or self.line, "expr": ctext(e),
                           "method": method})

    def convert(self, x, src: IT, dst: IT, e: E):
        out = convert_expr(x, src, dst)
        if out is not x and dst.signed and dst != BOOL and high(src) > high(dst):
            self.site("implementation-defined-conversion", e, "")
            self.note("implementation-defined: a conversion to a narrower signed type reduces modulo 2^width (GCC)")
        return out

    def size_of(self, e: E):
        ty, x = e.a
        if ty is not None:
            return max(1, self.itype(ty, "sizeof").bits // 8)
        count = 1
        if x.k == "var" and self.lookup(x.a[0]) is None and self.prog.globals.get(x.a[0]):
            ctype, values = self.constant(x.a[0])
            count = len(values) if isinstance(values, list) else 1
            t = ctype
        elif x.k == "var" and self.lookup(x.a[0]) is not None and self.lookup(x.a[0]).kind == "local":
            t = self.lookup(x.a[0]).type
        elif (x.k == "index" or (x.k == "un" and x.a[0] == "*")):
            base = x.a[0] if x.k == "index" else x.a[1]
            var = self.lookup(base.a[0]) if base.k == "var" else None
            if var is not None and var.kind in ("seq", "out"):
                t = var.type
            elif base.k == "var" and var is None and isinstance(self.constant(base.a[0])[1], list):
                t = self.constant(base.a[0])[0]
            else:
                self.refuse("sizeof", ctext(x))
        else:
            self.refuse("sizeof", ctext(x))
        return count * max(1, t.bits // 8)

    # -- constant globals
    def constant(self, name: str):
        """(element type, value or list of values) of a `static const` global with constant initializers."""
        entry = self.prog.globals.get(name)
        if entry is None:
            self.refuse("global" if name in self.prog.globals else "unknown-name", name)
        ctype, array, size, init = entry
        t = self.itype(ctype, name)

        def value(x):
            v, vt = self.const_value(x)
            return convert_expr(I(v), vt, t)["int"]
        if not array:
            return t, value(init)
        values = [value(x) for x in init]
        if size is not None:
            n = self.const_value(size)[0]
            if not len(values) <= n <= 1000:
                self.refuse("global-initializer", f"{name}[{n}]")
            values += [0] * (n - len(values))
        return t, values

    def const_value(self, e: E):
        lit = literal_of(e)
        if lit:
            return lit[1], literal_type(*lit)
        if e.k == "bool":
            return int(e.a[0]), INT
        if e.k == "un" and e.a[0] in ("-", "+"):
            v, t = self.const_value(e.a[1])
            t = promote(t)
            v = -v if e.a[0] == "-" else v
        elif e.k == "bin" and e.a[0] in ("+", "-"):
            (a, ta), (b, tb) = self.const_value(e.a[1]), self.const_value(e.a[2])
            t = common(ta, tb)
            a, b = (convert_expr(I(x), None, t)["int"] for x in (a, b))
            v = a + b if e.a[0] == "+" else a - b
        else:
            self.refuse("global-initializer", ctext(e))
        if not t.signed:
            v %= 1 << t.bits
        if not low(t) <= v <= high(t):
            self.refuse("global-initializer", ctext(e))
        return v, t

    # -- obligations
    def call(self, kind: str, t: IT, args: list, e: E, out: list):
        """A temporary holding the result of the method for operation `kind` in type t, called before the statement
        that needs it. The method's requires is the operation's defined case."""
        key = f"{tag(t)}_{kind}"
        if key not in self.methods:
            name = key if key not in self.cnames and key not in self.taken else self.fresh(key)
            self.taken.add(name)
            self.method_names[key] = name
            params = [V("a"), V("b")][:len(args)]
            a, b = V("a"), V("b")
            requires, pure = [], None
            if kind == "neg":
                pure = op("neg", a)
                requires = [in_range(pure, t)]
            elif kind in ("add", "sub", "mul"):
                pure = op({"add": "+", "sub": "-", "mul": "*"}[kind], a, b)
                requires = [in_range(pure, t)]
            else:
                if t.signed:
                    quotient = is_trunc_quotient(a, b)
                    pure = quotient if kind == "div" else trunc_remainder(a, b)
                    requires = [op("!=", b, I(0)), in_range(quotient, t)]
                else:
                    pure = op("div" if kind == "div" else "mod", a, b)
                    requires = [op("!=", b, I(0))]
            self.methods[key] = {
                "name": name, "params": [{"name": p["var"], "type": "int"} for p in params],
                "returns": [{"name": "z", "type": "int"}], "requires": requires,
                "ensures": [op("==", V("z"), pure)], "body": [assign("z", pure)]}
        method = self.methods[key]
        temp = self.fresh(key)
        out.append(declare(temp, "int", {"call": {"fun": method["name"], "args": args}}))
        self.pure[temp] = self.substitute(method["ensures"][0]["args"][1],
                                          {p["name"]: self.expand(x) for p, x in zip(method["params"], args)})
        self.site("division" if kind in ("div", "rem") else "signed-overflow", e, method["name"])
        return V(temp)

    def substitute(self, x, env: dict):
        if isinstance(x, dict):
            if set(x) == {"var"} and x["var"] in env:
                return env[x["var"]]
            return {k: self.substitute(v, env) for k, v in x.items()}
        if isinstance(x, list):
            return [self.substitute(v, env) for v in x]
        return x

    def expand(self, x):
        """x with every temporary replaced by what it stands for: the mathematical reading of a C condition."""
        return self.substitute(x, self.pure)

    def arithmetic(self, o: str, a, b, t: IT, e: E, out: list):
        if t.signed:
            return self.call(ARITH[o], t, [a, b], e, out)
        if o in ("/", "%"):
            return self.call(ARITH[o], t, [a, b], e, out)
        return op("mod", op(o, a, b), I(1 << t.bits))

    # -- expressions: (t expression, C type), obligations appended to `out`
    def value(self, e: E, out: list):
        lit = literal_of(e)
        if lit:
            return I(lit[1]), literal_type(*lit)
        k = e.k
        if k == "bool":
            return I(int(e.a[0])), INT
        if k == "var":
            var = self.lookup(e.a[0])
            if var is not None:
                if var.kind != "local":
                    self.refuse("pointer", f"{e.a[0]} used as a value")
                return self.read(var), var.type
            t, values = self.constant(e.a[0])
            if isinstance(values, list):
                self.refuse("pointer", f"array {e.a[0]} used as a value")
            return I(values), t
        if k == "un":
            o, x = e.a
            if o == "!":
                return ite(self.test(e, out), I(1), I(0)), INT
            if o == "*":
                return self.element(x, I(0), e, out)
            if o in ("-", "+"):
                v, t = self.value(x, out)
                p = promote(t)
                v = self.convert(v, t, p, x)
                if o == "+":
                    return v, p
                if p.signed:
                    return self.call("neg", p, [v], e, out), p
                return op("mod", op("-", I(0), v), I(1 << p.bits)), p
            self.refuse("address-of" if o == "&" else "bit-operation", ctext(e))
        if k == "bin":
            o, x, y = e.a
            if o in COMPARE or o in ("&&", "||"):
                return ite(self.test(e, out), I(1), I(0)), INT
            if o in SHIFTS_AND_BITS:
                self.refuse(SHIFTS_AND_BITS[o], ctext(e))
            if o not in ARITH:
                self.refuse("operator", o)
            a, ta = self.value(x, out)
            b, tb = self.value(y, out)
            t = common(ta, tb)
            return self.arithmetic(o, self.convert(a, ta, t, x), self.convert(b, tb, t, y), t, e, out), t
        if k == "ite":
            c = self.test(e.a[0], out)
            pre_a, pre_b = [], []
            a, ta = self.value(e.a[1], pre_a)
            b, tb = self.value(e.a[2], pre_b)
            t = common(ta, tb)
            a, b = self.convert(a, ta, t, e.a[1]), self.convert(b, tb, t, e.a[2])
            if not pre_a and not pre_b:
                return ite(c, a, b), t
            temp = self.fresh(f"cond_{tag(t)}")
            out.append(declare(temp, "int", I(0)))
            out.append(if_(c, pre_a + [assign(temp, a)], pre_b + [assign(temp, b)]))
            self.pure[temp] = ite(self.expand(c), self.expand(a), self.expand(b))
            return V(temp), t
        if k == "index":
            i, _ = self.value(e.a[1], out)
            return self.element(e.a[0], i, e, out)
        if k == "cast":
            ty, x = e.a
            if ty.kind == "ptr":
                self.refuse("pointer-cast", ctext(e))
            t = self.itype(ty, ctext(e))
            v, src = self.value(x, out)
            return self.convert(v, src, t, e), t
        if k == "sizeof":
            return I(self.size_of(e)), SIZE_T
        if k in ("assign", "incr"):
            self.refuse("assignment-in-expression", ctext(e))
        if k == "call":
            self.refuse("recursion" if e.a[0] == self.fname else "call", e.a[0])
        self.refuse({"member": "struct"}.get(k, "expression"), k)

    def element(self, base: E, index, e: E, out: list):
        """base[index] for an array parameter or a constant table; t's `at` carries the bounds obligation."""
        if base.k != "var":
            self.refuse("pointer", ctext(e))
        var = self.lookup(base.a[0])
        if var is not None and var.kind == "out" and e.k == "un":
            return self.read(var), var.type
        if var is not None:
            if var.kind != "seq":
                self.refuse("pointer", ctext(e))
            seq, t = V(var.name), var.type
        else:
            t, values = self.constant(base.a[0])
            if not isinstance(values, list):
                self.refuse("pointer", ctext(e))
            seq = op("seq", *map(I, values))
        self.site("index-bounds", e, "at")
        return op("at", seq, index), t

    def test(self, e: E, out: list):
        """e as a t bool: C's `e != 0`."""
        if e.k == "un" and e.a[0] == "!":
            return op("not", self.test(e.a[1], out))
        if e.k == "bin" and e.a[0] in ("&&", "||"):
            o = e.a[0]
            left = self.test(e.a[1], out)
            pre: list = []
            right = self.test(e.a[2], pre)          # C evaluates this only when the left part does not decide
            both = op("and" if o == "&&" else "or", left, right)
            if not pre:
                return both
            flag = self.fresh("and" if o == "&&" else "or")
            out.append(declare(flag, "bool", {"bool": o == "||"}))
            out.append(if_(left if o == "&&" else op("not", left), pre + [assign(flag, right)], []))
            self.pure[flag] = self.expand(both)
            return V(flag)
        if e.k == "bin" and e.a[0] in COMPARE:
            a, ta = self.value(e.a[1], out)
            b, tb = self.value(e.a[2], out)
            t = common(ta, tb)
            return op(e.a[0], self.convert(a, ta, t, e.a[1]), self.convert(b, tb, t, e.a[2]))
        v, _ = self.value(e, out)
        return op("!=", v, I(0))

    # -- statements: True when every path through them returns
    def block(self, stmts: list, out: list) -> bool:
        self.scopes.append({})
        try:
            for s in stmts:
                if self.stmt(s, out):
                    return True
            return False
        finally:
            self.scopes.pop()

    def target(self, lhs: E) -> Var:
        if lhs.k == "var":
            var = self.lookup(lhs.a[0])
            if var is None:
                self.refuse("global" if lhs.a[0] in self.prog.globals else "unknown-name", lhs.a[0])
            if var.kind != "local":
                self.refuse("pointer", f"assignment to {lhs.a[0]}")
            return var
        if lhs.k == "un" and lhs.a[0] == "*" and lhs.a[1].k == "var":
            var = self.lookup(lhs.a[1].a[0])
            if var is not None and var.kind == "out":
                return var
        self.refuse("array-write" if lhs.k == "index" else "pointer" if lhs.k == "un" else "struct"
                    if lhs.k == "member" else "assignment-target", ctext(lhs))

    def effect(self, e: E, out: list) -> None:
        """An assignment, compound assignment, ++ or -- as a statement."""
        self.line = e.line or self.line
        if e.k == "assign":
            o, lhs, rhs = e.a
        elif e.k == "incr":
            o, lhs, rhs = e.a[0][0] + "=", e.a[1], E("int", (1,), e.line)
        elif e.k == "call":
            self.refuse("recursion" if e.a[0] == self.fname else "call", e.a[0])
        else:
            self.refuse("expression-statement", ctext(e))
        var = self.target(lhs)
        if o == "=":
            v, t = self.value(rhs, out)
        else:
            o = o[:-1]
            if o in SHIFTS_AND_BITS:
                self.refuse(SHIFTS_AND_BITS[o], ctext(e))
            old = self.read(var)
            v, tr = self.value(rhs, out)
            t = common(var.type, tr)
            v = self.arithmetic(o, self.convert(old, var.type, t, lhs), self.convert(v, tr, t, rhs), t, e, out)
        out.append(assign(var.name, self.convert(v, t, var.type, e)))
        self.da.add(var.name)

    def stmt(self, s: tuple, out: list) -> bool:
        kind = s[0]
        if kind == "block":
            return self.block(s[1], out)
        if kind == "skip":
            return False
        self.line = s[-1]
        if kind == "decl":
            _, ty, name, init, _ = s
            t = self.itype(ty, name)
            var = Var(self.keep(name), t, "local")
            self.scopes[-1][name] = var            # in scope in its own initializer (ISO C 6.2.1)
            self.da.discard(var.name)
            if init is None:
                out.append(declare(var.name, "int", I(0)))       # never read before an assignment
            else:
                v, src = self.value(init, out)
                out.append(declare(var.name, "int", self.convert(v, src, t, init)))
                self.da.add(var.name)
            return False
        if kind == "expr":
            self.effect(s[1], out)
            return False
        if kind == "if":
            _, c, then, else_, _ = s
            cond = self.test(c, out)
            before = set(self.da)
            a, b = [], []
            ra = self.block(then, a)
            da_a, self.da = self.da, set(before)
            rb = self.block(else_, b)
            self.da = self.da if ra else da_a if rb else da_a & self.da
            out.append(if_(cond, a, b))
            return ra and rb
        if kind == "while":
            _, c, body, annot, _ = s
            return self.loop(c, body, None, annot, out)
        if kind == "for":
            _, init, c, step, body, annot, _ = s
            self.scopes.append({})
            try:
                for x in init:
                    self.stmt(x, out)
                return self.loop(c, body, step, annot, out)
            finally:
                self.scopes.pop()
        if kind == "do":
            _, body, c, annot, line = s
            if self.block(body, out):                 # the first iteration, then the rest as a while loop
                return True
            self.line = line
            return self.loop(c, body, None, annot, out)
        if kind == "return":
            out.append({"return": [self.result, self.result_value(s[1], out)]})
            return True
        if kind == "assert":
            self.refuse("assert-annotation", "")
        self.refuse(kind, kind)

    def loop(self, c, body, step, annot, out: list) -> bool:
        line = self.line
        if annot is None or annot.variant is None:
            self.refuse("loop-variant-missing", "a loop needs an ACSL `loop variant`")
        invariants = [self.spec(x, "invariant") for x in annot.invariants]
        variant = self.spec(annot.variant, "invariant")
        pre: list = []
        cond = {"bool": True} if c is None else self.test(c, pre)
        if c is None and not _returns(body):
            self.refuse("infinite-loop", "no return in a loop without a condition")
        out.extend(pre)                                  # obligations of the first test
        before = set(self.da)
        inner: list = []
        if not self.block(body, inner):
            if step is not None:
                self.effect(step, inner)
            if pre:                                      # and of every later test
                self.line = line
                self.test(c, inner)
        self.da = before
        out.append({"while": {"cond": self.expand(cond), "invariants": invariants, "decreases": variant,
                              "body": inner}})
        if c is None:
            out.append(assign(self.result, self.zero()))     # unreachable; t wants the result assigned
            return True
        return False

    # -- results
    def zero(self):
        return I(0) if len(self.outputs) == 1 else op("pair", I(0), I(0))

    def result_value(self, x, out: list):
        values = []
        if self.ret is None:
            if x is not None:
                self.refuse("return-value", "return with a value in a void function")
        else:
            if x is None:
                self.refuse("return-value", "return without a value")
            v, t = self.value(x, out)
            values.append(self.convert(v, t, self.ret, x))
        for var in self.outs:
            if var.name not in self.da:
                self.refuse("out-pointer-not-written", var.name)
            values.append(V(var.name))
        return values[0] if len(values) == 1 else op("pair", *values)

    # -- contract
    def spec(self, e: E, mode: str, bound: dict | None = None, old: bool = False):
        """An ACSL expression over mathematical integers. mode: requires | ensures | invariant."""
        bound = bound or {}

        def go(x, m=mode, b=bound, o=old):
            return self.spec(x, m, b, o)
        self.line = e.line or self.line
        lit = literal_of(e)
        if lit:
            return I(lit[1])
        k, a = e.k, e.a
        if k == "bool":
            return {"bool": a[0]}
        if k == "var":
            name = a[0]
            if name in bound:
                return V(bound[name])
            var = self.lookup(name) if mode == "invariant" and not old else self.params.get(name)
            if var is not None:
                if var.kind != "local":
                    self.refuse("pointer", f"{name} in a contract")
                return V(var.name)
            value = self.constant(name)[1]
            if isinstance(value, list):
                self.refuse("pointer", f"array {name} in a contract")
            return I(value)
        if k == "result":
            if mode != "ensures" or old or self.ret is None:
                self.refuse("contract-result", "\\result")
            return self.output(0)
        if k == "un" and a[0] == "*":
            if a[1].k == "var" and a[1].a[0] not in bound:
                var = self.lookup(a[1].a[0]) if mode == "invariant" else self.params.get(a[1].a[0])
                if var is not None and var.kind == "out":
                    if old or mode == "requires":
                        self.refuse("contract-old-out", f"*{a[1].a[0]} before it is written")
                    if mode == "invariant":
                        return V(var.name)
                    return self.output(self.outs.index(var) + (self.ret is not None))
            return self.spec_at(a[1], I(0), mode, old)
        if k == "un":
            if a[0] in ("!", "-", "+"):
                x = go(a[1])
                return x if a[0] == "+" else op("not" if a[0] == "!" else "neg", x)
            self.refuse("contract-expression", a[0])
        if k == "bin":
            o = a[0]
            x, y = go(a[1]), go(a[2])
            if o in ("+", "-", "*") or o in COMPARE:
                return op(o, x, y)
            if o == "/":
                return is_trunc_quotient(x, y)
            if o == "%":
                return trunc_remainder(x, y)
            logic = {"&&": "and", "||": "or", "==>": "implies", "<==>": "=="}
            if o not in logic:
                self.refuse("contract-expression", o)
            return op(logic[o], x, y)
        if k == "chain":
            ops, xs = a
            parts = [go(x) for x in xs]
            return op("and", *[op(o, p, q) for o, p, q in zip(ops, parts, parts[1:])])
        if k == "ite":
            return ite(go(a[0]), go(a[1]), go(a[2]))
        if k == "old":
            return go(a[0], o=True)
        if k == "at":
            if a[1] not in ("Here", "Pre", "Old"):
                self.refuse("logic-label", a[1])
            return go(a[0], o=old or a[1] != "Here")
        if k == "index":
            return self.spec_at(a[0], go(a[1]), mode, old, bound)
        if k == "cast":
            if a[0].kind == "integer":
                return go(a[1])
            return convert_expr(go(a[1]), None, self.itype(a[0], "cast"))
        if k == "quant":
            return self.quantifier(e, mode, bound, old)
        if k == "call":
            return go(self.logic(e))
        self.refuse("contract-expression", k)

    def spec_at(self, base: E, index, mode: str, old: bool, bound=()):
        if base.k == "var" and base.a[0] not in bound:
            var = self.lookup(base.a[0]) if mode == "invariant" and not old else self.params.get(base.a[0])
            if var is not None and var.kind == "seq":
                return op("at", V(var.name), index)
            if var is None:
                values = self.constant(base.a[0])[1]
                if isinstance(values, list):
                    return op("at", op("seq", *map(I, values)), index)
        self.refuse("contract-expression", "index of " + ctext(base))

    def quantifier(self, e: E, mode: str, bound: dict, old: bool):
        """`\\forall integer i; lo <= i < hi ==> P` and `\\exists integer i; lo <= i < hi && P`."""
        kind, binders, body = e.a
        if len(binders) != 1 or binders[0][0].kind != "integer":
            self.refuse("quantifier", "one integer binder only")
        name = binders[0][1]
        join = "==>" if kind == "forall" else "&&"
        if body.k != "bin" or body.a[0] != join:
            self.refuse("quantifier", f"expected lo <= {name} < hi {join} ...")
        guard, inner = body.a[1], body.a[2]
        if guard.k == "bin" and guard.a[0] == "&&":
            guard = E("chain", ((guard.a[1].a[0], guard.a[2].a[0]), (guard.a[1].a[1], guard.a[1].a[2],
                                                                    guard.a[2].a[2])), e.line) \
                if guard.a[1].k == guard.a[2].k == "bin" and ctext(guard.a[1].a[2]) == ctext(guard.a[2].a[1]) \
                else guard
        if guard.k != "chain" or len(guard.a[0]) != 2 or not set(guard.a[0]) <= {"<", "<="} \
                or guard.a[1][1].k != "var" or guard.a[1][1].a[0] != name:
            self.refuse("quantifier", f"expected lo <= {name} < hi {join} ...")
        (first, second), (lo, _, hi) = guard.a
        lo, hi = (self.spec(x, mode, bound, old) for x in (lo, hi))
        lo = op("+", lo, I(1)) if first == "<" else lo
        hi = op("+", hi, I(1)) if second == "<=" else hi
        var = self.keep(name)
        return {kind: {"var": var, "lo": lo, "hi": hi,
                       "body": self.spec(inner, mode, {**bound, name: var}, old)}}

    def logic(self, e: E) -> E:
        """A predicate or logic function over integers that is not recursive, expanded at its use."""
        name, labels, args = e.a
        d = self.prog.logic.get((name, "v" * len(args)))
        if d is None or d.body is None or d.labels or labels or d.result.kind not in ("integer", "boolean") \
                or any(t.kind != "integer" for t, _ in d.params) or len(d.params) != len(args) \
                or not free_vars(d.body) <= {p for _, p in d.params}:
            self.refuse("logic-function", name)
        calls = []
        walk(d.body, lambda x: calls.append(x.a[0]) if x.k == "call" else None)
        if calls:
            self.refuse("logic-function", f"{name} calls another")
        return subst(d.body, {p: x for (_, p), x in zip(d.params, args)})

    def output(self, i: int):
        r = V(self.result)
        return r if len(self.outputs) == 1 else op("fst" if i == 0 else "snd", r)

    # -- the whole function
    def run(self) -> Translated:
        f = self.func
        self.scopes = [{}]
        name = self.keep(self.fname)
        self.ret = None if f.ret.kind == "void" else self.itype(f.ret, "return type")
        contract = f.contract
        requires, ensures, behaviors = (contract.requires, contract.ensures, contract.behaviors) \
            if contract else ([], [], [])
        for word, _ in (contract.other if contract else []):
            if word not in ("complete behaviors", "disjoint behaviors"):
                self.refuse("contract-clause", word)
            self.note(f"not checked: {word}")

        def conjuncts(x):
            return conjuncts(x.a[1]) + conjuncts(x.a[2]) if x.k == "bin" and x.a[0] == "&&" else [x]
        valid, plain = {}, []          # pointer -> (\valid or \valid_read, length parameter or None)
        for x in [y for r in requires for y in conjuncts(r)]:
            if x.k == "valid":
                kind, arg = x.a
                shape = Translator._range_shape(None, arg)
                if shape is None and arg.k != "var":
                    self.refuse("valid-shape", ctext(arg) if arg.k != "bin" else "\\valid of this range")
                valid[shape[0] if shape else arg.a[0]] = (kind, shape[1] if shape else None)
            elif x.k != "sep":
                plain.append(x)

        ranges, pointers, self.params, self.outs = [], [], {}, []
        for ty, p in f.params:
            if ty.kind == "ptr":
                t = self.itype(ty.elem, f"parameter {p}")
                if ty.const:
                    if valid.get(p, (None, None))[1] is None:
                        self.refuse("pointer", f"const pointer {p} needs \\valid_read({p} + (0..n-1))")
                    var = Var(self.keep(p), t, "seq")
                else:
                    if p in valid and valid[p] != ("valid", None):
                        self.refuse("pointer", f"writable pointer {p} may only have \\valid({p})")
                    var = Var(self.keep(p), t, "out")
                    self.outs.append(var)
                pointers.append(var)
            else:
                var = Var(self.keep(p), self.itype(ty, f"parameter {p}"), "local")
                self.da.add(var.name)
            self.params[p] = var
            self.scopes[0][p] = var
        if set(valid) - {p for _, p in f.params}:
            self.refuse("valid-shape", "\\valid of something that is not a parameter")
        self.outputs = ([self.ret] if self.ret else []) + [v.type for v in self.outs]
        if not 1 <= len(self.outputs) <= 2:
            self.refuse("result-count", f"{len(self.outputs)} results (return value and out-pointers); one or two")
        self.result = self.keep("r")
        if self.outs:
            self.note("assumed: out-pointers " + ", ".join(v.name for v in self.outs)
                      + " are valid and distinct from each other and every array (\\separated)")

        task_params = []
        for p, var in self.params.items():
            if var.kind != "out":
                task_params.append({"name": var.name, "type": "seq" if var.kind == "seq" else "int"})
                if var.kind == "local":
                    ranges.append(in_range(V(var.name), var.type))
        for p, var in self.params.items():
            if var.kind == "seq":
                n = self.params.get(valid[p][1])
                if n is None or n.kind != "local":
                    self.refuse("valid-shape", f"the length of {p} is not an integer parameter")
                length = V(n.name) if not n.type.signed else ite(op(">", V(n.name), I(0)), V(n.name), I(0))
                ranges.append(op("==", op("len", V(var.name)), length))
                i = self.fresh("k")
                ranges.append({"forall": {"var": i, "lo": I(0), "hi": op("len", V(var.name)),
                                          "body": in_range(op("at", V(var.name), V(i)), var.type)}})

        pre = [self.spec(x, "requires") for x in plain]
        post = [self.spec(x, "ensures") for x in ensures]
        for b in behaviors:
            assumes = None
            for x in b.assumes:
                y = self.spec(x, "requires")
                assumes = y if assumes is None else op("and", assumes, y)
            guarded = (lambda y: y) if assumes is None else (lambda y: op("implies", assumes, y))
            pre += [guarded(self.spec(x, "requires")) for x in b.requires]
            post += [guarded(self.spec(x, "ensures")) for x in b.ensures]
        if not post:
            post = [in_range(self.output(i), t) for i, t in enumerate(self.outputs)]
            self.note("no contract to prove: the task checks definedness only")
        if contract and (contract.assigns or any(b.assigns for b in behaviors)):
            self.note("not checked: assigns clauses")

        self.line = 0
        body: list = []
        written = set()
        walk_all(f.body, lambda x: written.add(x.a[1].a[0]) if x.k in ("assign", "incr") and x.a[1].k == "var"
                 else None)
        for p, var in self.params.items():
            if var.kind == "local" and p in written:          # t parameters cannot be assigned
                copy = Var(self.fresh(var.name), var.type, "local")
                body.append(declare(copy.name, "int", V(var.name)))
                self.scopes[0][p] = copy
                self.da.add(copy.name)
        for var in self.outs:
            body.append(declare(var.name, "int", I(0)))       # never read before a write

        if not self.block(f.body, body):
            if self.ret is not None:
                self.refuse("missing-return", "a path reaches the end of the function")
            body.append({"return": [self.result, self.result_value(None, body)]})
        if "return" in body[-1]:
            body[-1] = assign(*body[-1]["return"])

        type_ = "int" if len(self.outputs) == 1 else {"pair": ["int", "int"]}
        task = {"t": 1, "name": name, "params": task_params, "returns": [{"name": self.result, "type": type_}],
                "requires": ranges + pre, "ensures": post, "body": body}
        if self.methods:
            task["methods"] = list(self.methods.values())
        text = surface.print_task(task)
        task = surface.parse(text)
        errors = tlib.check_task(task)
        if errors:
            self.line = 0
            self.refuse("ill-formed", "; ".join(map(str, errors)))
        return Translated(text, task, self.sites, self.notes)


def walk_all(body, fn) -> None:
    """fn on every expression node in a statement tree."""
    if isinstance(body, E):
        walk(body, fn)
    elif isinstance(body, (list, tuple)):
        for x in body:
            walk_all(x, fn)


def _returns(body) -> bool:
    if isinstance(body, tuple) and body and body[0] == "return":
        return True
    return isinstance(body, (list, tuple)) and any(_returns(x) for x in body)


# ---------------------------------------------------------------------- API --

def translate(c_file, function: str, includes=()) -> Translated:
    """The t task of one C function, or Refused (an AcslRefusal) naming what is not handled."""
    path = Path(c_file)
    pre = Preprocessor([Path(d) for d in includes])
    pre.macros.update({k: scan(v) for k, v in MACROS.items()})
    try:
        prog = CProgram(pre.run(path))
        func = prog.funcs.get(function)
        if func is None:
            if prog.decl_errors:
                raise prog.decl_errors[0]
            raise Refused("no-function", function, path.name)
        for t in prog.spans[function]:
            if t.kind == "id" and t.text in BANNED:
                raise Refused(BANNED[t.text], t.text, t.at())
        if func.error is not None:
            raise func.error
        if func.body is None:
            raise Refused("no-body", function, func.where)
        return Machine(prog, function, path.name).run()
    except Refused as r:
        if r.reason == "real":
            raise Refused("float", r.detail, r.where) from None
        raise


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("file", type=Path)
    ap.add_argument("--function", required=True)
    ap.add_argument("--include", action="append", default=[], help="a directory to search for #include \"...\"")
    ap.add_argument("--sites", action="store_true", help="print the obligation site map instead of the task")
    a = ap.parse_args(argv)
    try:
        out = translate(a.file, a.function, a.include)
    except Refused as r:
        print(f"refused: {r.reason}: {r.detail} {r.where}")
        return 1
    print(json.dumps(out.sites, indent=2) if a.sites else out.text)
    for note in out.notes:
        print(note, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
