#!/usr/bin/env python3
"""t/to_python.py -- a proved `t` answer handed back as a Python function, checked against `t` itself (2026-10-05).

    import to_python
    src, fn = to_python.translate(task, examples)        # readable Python, the question's own types at the boundary
    report = to_python.check(task, src, fn, examples)    # {"agrees": bool, "inputs": N, ...}

What the provers prove is the `t` program. This writes the same program in Python and checks the translation, rather
than proving the translator: every answer's Python is run beside `t`'s reference interpreter (t/interp.py, whose
semantics every prover's lowering follows) on the question's own tests and on up to N inputs from the interpreter's
own bounded domain that satisfy the program's `requires`, and the Python is shown only when every one agrees
(differential testing: two implementations, the same inputs, any disagreement a bug; research receipt 3a0219b3d74f).
Dafny's own Python backend is the other route (a verified compiler's output, verbose and needing Dafny's runtime);
this one is meant to be read.

Faithful by construction where it matters: inside the function, values are the interpreter's own (ints, bools,
tuples for sequences, frozensets for sets, (a, b) for pairs); integer division and modulo are Euclidean, as `t`
defines them, not Python's floor division; the string library's operations are the interpreter's own functions,
copied in by source. Only the boundary converts: a sequence the question's tests pass as a Python `str` arrives as
its code points and leaves as a `str`, a `list` arrives as a tuple and leaves as a list.

The proof covers the inputs the program's `requires` admits, of the types it declares, and nothing else, so the
Python refuses the rest instead of answering it: a `ValueError` outside the `requires`, a `TypeError` for an
argument that is not of the declared type ("a runtime wrapper enforces the proved input domain",
the design notes; Meyer's design by contract, where a violated precondition is the caller's
fault and is reported at the call). The check runs the guard beside the interpreter too: on drawn inputs the
`requires` excludes, the Python must refuse.

Compound values at the boundary (the values t/typed_values.py reads). The boundary writes a value as the Python
value the test wrote, at the type the program declares:
  - a map is a dict, a tuple of any arity a tuple, a set a set, and a string inside any of them a str;
  - a datatype value is the Python value typed_values read it from: an option's None or the value itself, a record
    the tuple of its fields, one constructor of several the value of its kind.
Inside the function a map is a dict, a tuple a tuple, and a datatype value a tuple of its constructor's name and its
fields. Each position's written form is kept in a small form (`_form`) that `_t_in` and `_t_out` read, in the
generated Python and beside the interpreter alike, so the comparison and the hand-back cross the boundary by the same
code. A value with no faithful writing is refused by name (`Uncarried`): a dict inside a set, a datatype whose
constructors have no fields, or a sequence that the tests write as a list in one test and a tuple in another, where
the result is compared.

Not translated (the answer keeps its `t` form only): a datatype the task does not declare.
"""
from __future__ import annotations

import contextlib
import inspect
import itertools
import json
import keyword
import random
import struct
import sys
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import check_wf                                                 # noqa: E402
import interp                                                   # noqa: E402
import surface                                                  # noqa: E402
import tshape                                                   # noqa: E402
import typed_values                                             # noqa: E402

INDENT = "    "
_RENAME_SUFFIX = "_"
# the string library: interp's own implementations, copied by source, so the semantics are the same functions
_STR_HELPERS = {
    "split": ["_str_split_ws", "_str_split_sep"], "join": ["_str_join"], "tostr": ["_str_tostr"],
    "count": ["_str_count"], "find": ["_str_find"], "strip": ["_str_strip"], "lstrip": ["_str_strip"],
    "rstrip": ["_str_strip"], "replace": ["_str_replace"], "lower": ["_str_lower", "_is_upper_letter"],
    "upper": ["_str_upper", "_is_lower_letter"], "isdigit": ["_str_isdigit"],
    "isalpha": ["_str_isalpha", "_is_upper_letter", "_is_lower_letter"],
    "isupper": ["_str_isupper", "_is_upper_letter", "_is_lower_letter"],
    "islower": ["_str_islower", "_is_upper_letter", "_is_lower_letter"],
    "startswith": ["_str_startswith"], "endswith": ["_str_endswith"],
    # SPEC.md "The string library (v2)" (2026-10-06)
    "index": ["_str_index", "_str_find"], "rfind": ["_str_rfind"], "zfill": ["_str_zfill"],
    "center": ["_str_just"], "ljust": ["_str_just"], "rjust": ["_str_just"],
    "capitalize": ["_str_capitalize", "_str_upper", "_str_lower", "_is_upper_letter", "_is_lower_letter"],
    "swapcase": ["_str_swapcase", "_is_upper_letter", "_is_lower_letter"],
    "title": ["_str_title", "_is_upper_letter", "_is_lower_letter"],
    "isspace": ["_str_isspace"], "isalnum": ["_str_isalnum", "_is_upper_letter", "_is_lower_letter"],
    "splitlines": ["_str_splitlines"], "partition": ["_str_partition3", "_str_find"],
    "isint": ["_str_isint"], "toint": ["_str_toint"],
}
_BINOP = {"+": "+", "-": "-", "*": "*", "==": "==", "!=": "!=", "<": "<", "<=": "<=", ">": ">", ">=": ">="}


class Unsupported(Exception):
    """A construct this translation does not write; the answer is shown in `t` only."""


def _ident(name: str) -> str:
    # only a hard keyword cannot name a variable or function; a soft keyword (match, case, type) can, and a renamed
    # `match` would no longer be the function the question's tests call
    if keyword.iskeyword(name) or name.startswith("_t_"):
        return name + _RENAME_SUFFIX
    return name


class _Writer:
    def __init__(self, task: dict, versions: list | None = None):
        self.task = task
        self.versions = versions              # with a list: each float32 operation is put in it and written `_t_one(k, ...)`
        self.here = None                      # the function being written, None outside one (the `requires`)
        self.calls: dict[str, set] = {}       # function -> the functions its text calls
        self.helpers: list[str] = []          # interp function names to copy in
        self.need_divmod = False
        self.fun_names = {f["name"] for f in task.get("spec_funs", [])} | {m["name"] for m in task.get("methods", [])}
        self.floats = "float" in json.dumps(task)     # SPEC.md "Floats (v1)": a task naming the type or float()
        # SPEC.md "Floats (v1): binary32": a float32 operation is emitted with its own rounding, so in a task with a
        # float every operation's type is read, by check_wf's own rules, and one with no type is refused (_unreadable).
        # `types` holds the declared types of the names in scope where an expression is being written, never another
        # scope's: a spec function's parameter may share its name with a variable a comprehension binds (_scope)
        self.types: dict = {}
        self.dtypes = {d["name"]: d for d in task.get("datatypes", []) or []}
        self.self_name = task["name"]
        self.sigs = {f["name"]: f for f in task.get("spec_funs", [])}
        for m in [*task.get("methods", []), task]:
            if len(m["returns"]) == 1:
                self.sigs[m["name"]] = {"params": m["params"], "result": m["returns"][0]["type"]}

    def _ty(self, e: dict):
        """The type of the expression e where it stands, by check_wf's rules (`expression_type`), or None: e is not
        well-typed, or the task has no float, whose size is all that is asked of a type here."""
        if not self.floats:
            return None
        t, errors = check_wf.expression_type(e, self.types, self.sigs, datatypes=self.dtypes)
        return None if errors else t

    def _is32(self, e: dict) -> bool:
        """Whether the float expression e has type float32 (SPEC.md "Floats (v1): binary32")."""
        return self._ty(e) == "float32"

    def _version(self, e: dict) -> int | None:
        """The number of the float32 operation e among those that can be switched to binary64 one at a time, or None: no
        versions are asked for, e is in the `requires`, or it has constants alone under it and one value at both sizes."""
        if self.versions is None or self.here is None or _one_value_at_both(e):
            return None
        self.versions.append((self.here, e))
        return len(self.versions) - 1

    def reached(self, start: str = "_t_core") -> set:
        """The functions `start` runs: itself and those its text calls, and so on."""
        seen, todo = set(), [start]
        while todo:
            f = todo.pop()
            if f not in seen:
                seen.add(f)
                todo += self.calls.get(f, ())
        return seen

    def _unreadable(self, e: dict) -> bool:
        """Whether e, an operation in a task with a float, has no readable type and so no known rounding: refused."""
        return self._ty(e) is None

    def _element(self, e: dict):
        """The type of the elements of the sequence or set e, which a variable that ranges over it has; None where not
        read."""
        t = self._ty(e)
        return check_wf._elem(t) if check_wf._is_seq(t) else check_wf._set_elem(t) if check_wf._is_set(t) else None

    def _hof_args(self, op: str, a: list) -> list[str]:
        """The arguments of a higher-order call, its lambda written with the types its position gives its parameters:
        the accumulator's and the element's for `fold(f, init, s)`, the element's for the rest (`(s, key)`)."""
        given = [self._ty(a[1]), self._element(a[2])] if op == "fold" else [self._element(a[0])]
        out = []
        for x in a:
            with self._scope(dict(zip(x["lam"]["vars"], given)) if "lam" in x else None):
                out.append(self.expr(x))
        return out

    @contextlib.contextmanager
    def _scope(self, names: dict | None = None, own: bool = False):
        """Write what is inside with `names` (name -> type) in scope too, and only them when `own` (a definition's body,
        which sees none of the caller's names). A block's own locals go out of scope with it, as check_wf has it."""
        outer = self.types
        self.types = {**({} if own else outer), **(names or {})}
        try:
            yield
        finally:
            self.types = outer

    def _need(self, names: list[str]) -> None:
        for n in names:
            if n not in self.helpers:
                self.helpers.append(n)

    # ---------------------------------------------------------------- expressions --
    def datatype_expr(self, e: dict) -> str:
        """SPEC.md "Datatypes (v1)" and "(v2): fields": a datatype value is the tuple of its constructor's name and its
        fields (structural equality, as t's), `match` a chain of conditionals that evaluates only the chosen arm, a field
        the position of the name in the constructor that carries it."""
        declared = {d["name"]: d for d in self.task.get("datatypes", []) or []}
        if "ctor" in e:
            c = e["ctor"]
            if c.get("dtype") not in declared or "name" not in c:
                raise Unsupported(f"datatypes: {c.get('dtype')} is not one the task declares")
            return "(" + "".join(v + ", " for v in [repr(c["name"])] + [self.expr(a) for a in c.get("args", [])]) + ")"
        if "match" in e:
            m = e["match"]
            # check_wf asks for distinct constructor names within one datatype only, so the scrutinee's type says whose
            of = self._ty(m["scrutinee"])
            own = self.dtypes.get(of["datatype"], {}) if isinstance(of, dict) and "datatype" in of else {}
            arms = []
            for arm in m["arms"]:
                binders = ", ".join(_ident(b) for b in arm.get("binders", []))
                fields = next((c.get("fields") or [] for c in own.get("ctors", []) if c["name"] == arm["ctor"]), [])
                with self._scope({b: f["type"] for b, f in zip(arm.get("binders", []), fields)}):
                    body = self.expr(arm["body"])
                arms.append((arm["ctor"], f"(lambda {binders}: {body})(*_t_s[1:{1 + len(arm.get('binders', []))}])"))
            chain = arms[-1][1]                                     # check_wf: one arm for every constructor
            for ctor, body in reversed(arms[:-1]):
                chain = f"({body} if _t_s[0] == {ctor!r} else {chain})"
            return f"(lambda _t_s: {chain})({self.expr(m['scrutinee'])})"
        f = e["field"]
        where: dict = {}
        for d in declared.values():
            for c in d["ctors"]:
                names = [x["name"] for x in c.get("fields") or []]
                if f["name"] in names and where.setdefault(c["name"], names.index(f["name"]) + 1) != names.index(f["name"]) + 1:
                    raise Unsupported(f"datatypes: field {f['name']} at different places in constructors of one name")
        if not where:
            raise Unsupported(f"datatypes: no constructor of the task has the field {f['name']}")
        return f"_t_field({self.expr(f['of'])}, {where!r})"

    def expr(self, e: dict) -> str:
        if "int" in e:
            return repr(e["int"])
        if e.get("op") == "float32":
            # SPEC.md "Floats (v1): binary32": a literal rounded here once to binary32, exactly as t rounds it; an int
            # or a binary64 converted at run time, an overflow raising
            a0 = e["args"][0]
            k = self._version(e)
            if "rat" in a0 or "int" in a0:
                import fractions
                q = fractions.Fraction(a0["rat"][0], a0["rat"][1]) if "rat" in a0 else a0["int"]
                try:
                    v = repr(float(interp.round_fraction(q, "float32")))
                except OverflowError:
                    raise Unsupported("float32() of a literal past the largest finite binary32") from None
                return v if k is None else f"_t_one({k}, 'literal', {v}, {float(q)!r})"
            return f"_t_r32({self.expr(a0)})" if k is None else f"_t_one({k}, 'float32', {self.expr(a0)})"
        if e.get("op") == "float":
            # SPEC.md "Floats (v1)": a real literal rounded here, exactly as t rounds it (Python's float of a
            # Fraction is correctly rounded); an int converted at run time, an overflow raising
            a0 = e["args"][0]
            if "rat" in a0:
                import fractions
                v = float(fractions.Fraction(a0["rat"][0], a0["rat"][1]))
                return repr(v)
            return f"_t_tofloat({self.expr(a0)})"
        if e.get("op") == "sqrt":
            if self._unreadable(e):
                raise Unsupported("sqrt of a float whose size cannot be read here (SPEC.md 'Floats (v1): binary32')")
            if self._is32(e["args"][0]):
                k, x0 = self._version(e), self.expr(e["args"][0])
                return f"_t_r32sqrt({x0})" if k is None else f"_t_one({k}, 'sqrt', {x0})"
            return f"_t_sqrt({self.expr(e['args'][0])})"
        if "bool" in e:
            return "True" if e["bool"] else "False"
        if "var" in e:
            return _ident(e["var"])
        if "ite" in e:
            c = e["ite"]
            return f"({self.expr(c['then'])} if {self.expr(c['cond'])} else {self.expr(c['else'])})"
        if "ctor" in e or "match" in e or "field" in e:
            return self.datatype_expr(e)
        if "lam" in e:
            # SPEC.md "Higher-order calls (v1)" (2026-10-06): Python's own lambda
            return "(lambda %s: %s)" % (", ".join(_ident(v) for v in e["lam"]["vars"]), self.expr(e["lam"]["body"]))
        if "comp" in e:
            # SPEC.md "Comprehensions (v1)" (2026-10-06): Python's own, as a tuple
            c = e["comp"]
            v = _ident(c["var"])
            src = (f"range({self.expr(c['lo'])}, {self.expr(c['hi'])})" if "lo" in c else self.expr(c["seq"]))
            with self._scope({c["var"]: "int" if "lo" in c else self._element(c["seq"])}):
                cond = "" if c["cond"] == {"bool": True} else f" if {self.expr(c['cond'])}"
                return f"tuple({self.expr(c['body'])} for {v} in {src}{cond})"
        if "forall" in e or "exists" in e:
            kind = "forall" if "forall" in e else "exists"
            q = e[kind]
            fn = "all" if kind == "forall" else "any"
            v = _ident(q["var"])
            if "in" in q:
                # SPEC.md "Quantifiers over a collection": Python iterates a set or a list directly
                src = self.expr(q["in"])
            else:
                src = f"range({self.expr(q['lo'])}, {self.expr(q['hi'])})"
            with self._scope({q["var"]: self._element(q["in"]) if "in" in q else "int"}):
                return f"{fn}({self.expr(q['body'])} for {v} in {src})"
        if "call" in e:
            c = e["call"]
            name = c["fun"]
            args = ", ".join(self.expr(a) for a in c["args"])
            if name != self.self_name and name not in self.fun_names:
                raise Unsupported(f"a call to {name}, which the task does not define")
            written = "_t_core" if name == self.self_name else f"_t_fn_{name}"
            self.calls.setdefault(self.here, set()).add(written)
            return f"{written}({args})"
        op = e.get("op")
        a = e.get("args", [])
        x = self._hof_args(op, a) if op in check_wf.HOF_OPS else [self.expr(v) for v in a]
        if op == "and":
            return "(" + " and ".join(x) + ")"
        if op == "or":
            return "(" + " or ".join(x) + ")"
        if op == "implies":
            return f"((not {x[0]}) or {x[1]})"
        if op == "not":
            return f"(not {x[0]})"
        if op == "neg":
            return f"(-{x[0]})"
        if op == "len":
            return f"len({x[0]})"
        if op == "at":
            return f"{x[0]}[{x[1]}]"
        if op == "update":
            return f"_t_update({x[0]}, {x[1]}, {x[2]})"
        if op == "fill":
            return f"(({x[1]},) * {x[0]})"
        if op == "seq":
            return "(" + "".join(v + ", " for v in x) + ")" if x else "()"
        if op == "slice":
            return f"{x[0]}[{x[1]}:{x[2]}]"
        if op == "pair":
            return f"({x[0]}, {x[1]})"
        if op == "tuple":
            return "(" + "".join(v + ", " for v in x) + ")"       # SPEC.md "Compositional types (v1)": three or more
        if op == "proj":
            return f"{x[0]}[{x[1]}]"
        if op == "fst":
            return f"{x[0]}[0]"
        if op == "snd":
            return f"{x[0]}[1]"
        if op == "set":
            return "frozenset((" + "".join(v + ", " for v in x) + "))"
        if op == "mapdisp":
            # SPEC.md "Maps (v1)" (2026-10-06): Python's own dict (the rightmost of two equal keys wins there too)
            return "{" + ", ".join(f"{x[i]}: {x[i + 1]}" for i in range(0, len(x), 2)) + "}"
        if op == "keys":
            return f"frozenset({x[0]}.keys())"
        if op == "remove":
            return f"_t_mapdel({x[0]}, {x[1]})"
        if op == "in":
            return f"({x[0]} in {x[1]})"
        # SPEC.md "The library (v1)" (2026-10-06): Python's own where it has one, a helper where it does not
        if op == "fold":
            return f"__import__('functools').reduce({x[0]}, {x[2]}, {x[1]})"   # SPEC.md "Higher-order calls (v1)"
        if op == "sort_by":
            return f"tuple(sorted({x[0]}, key={x[1]}))"
        if op in ("max_by", "min_by"):
            return f"{op[:3]}({x[0]}, key={x[1]})"
        if op in ("min", "max", "abs", "sum", "any", "all"):
            return f"{op}({', '.join(x)})"   # Python's own, at either arity of min/max (SPEC.md "Reductions (v1)")
        if op == "toset":
            return f"frozenset({x[0]})"
        if op == "gcd":
            return f"_t_gcd({x[0]}, {x[1]})"
        if op == "pow":
            base = f"({x[0]})" if x[0].startswith("-") else x[0]     # Python reads -1 ** n as -(1 ** n)
            return f"({base} ** {x[1]})"
        if op == "isqrt":
            return f"_t_isqrt({x[0]})"
        if op == "rev":
            return f"{x[0]}[::-1]"
        if op == "sort":
            return f"tuple(sorted({x[0]}))"   # SPEC.md "Sorting (v1)" (2026-10-06)
        if op == "card":
            return f"len({x[0]})"
        if op == "union":
            return f"({x[0]} | {x[1]})"
        if op == "inter":
            return f"({x[0]} & {x[1]})"
        if op == "diff":
            return f"({x[0]} - {x[1]})"
        if self.floats and op in ("+", "-", "*", "div") and self._unreadable(e):
            # SPEC.md "Floats (v1): binary32": an operation whose size cannot be read, over a float, is refused
            raise Unsupported(f"{op} over a float whose size cannot be read here (SPEC.md 'Floats (v1): binary32')")
        if self.versions is not None and op in ("+", "-", "*", "div") and self._is32(e) and (k := self._version(e)) is not None:
            return f"_t_one({k}, {op!r}, {x[0]}, {x[1]})"
        if op == "div" and self.floats and self._is32(e):
            return f"_t_r32div({x[0]}, {x[1]})"    # SPEC.md "Floats (v1): binary32": one rounding, to binary32
        if op == "div" and self.floats:
            return f"_t_fdiv({x[0]}, {x[1]})"      # SPEC.md "Floats (v1)": a float's quotient, or an int's Euclidean one
        if op in ("div", "mod"):
            self.need_divmod = True
            return f"_t_{op}({x[0]}, {x[1]})"
        if op in _STR_HELPERS:
            self._need(_STR_HELPERS[op])
            if op == "split":
                if len(x) == 1:
                    return f"_str_split_ws({x[0]})"
                self._need(["_str_split_str"])   # SPEC.md "The string library (v2)": by the separator's kind
                return f"(_str_split_sep({x[0]}, {x[1]}) if isinstance({x[1]}, int) else _str_split_str({x[0]}, {x[1]}))"
            if op in ("strip", "lstrip", "rstrip"):
                left, right = op != "rstrip", op != "lstrip"
                if len(x) == 2:
                    self._need(["_str_strip_chars"])
                    return f"_str_strip_chars({x[0]}, {x[1]}, {left}, {right})"
                return f"_str_strip({x[0]}, {left}, {right})"
            if op in ("center", "ljust", "rjust"):
                fill = x[2] if len(x) == 3 else "32"
                return f"_str_just({x[0]}, {x[1]}, {fill}, {op[0]!r})"
            if op == "partition":
                return f"_str_partition3({x[0]}, {x[1]})"
            return f"_str_{op}({', '.join(x)})"
        if op in _BINOP:
            if self.floats and op in ("+", "-", "*") and self._is32(e):
                return f"_t_r32(Fraction({x[0]}) {_BINOP[op]} Fraction({x[1]}))"   # SPEC.md "Floats (v1): binary32"
            if self.floats and op in ("+", "-", "*"):
                return f"_t_f({x[0]} {_BINOP[op]} {x[1]})"   # SPEC.md "Floats (v1)": no value unless finite
            return f"({x[0]} {_BINOP[op]} {x[1]})"
        raise Unsupported(f"operator {op!r}")

    # ----------------------------------------------------------------- statements --
    def stmts(self, body: list, depth: int) -> list[str]:
        pad = INDENT * depth
        out: list[str] = []
        for s in body:
            if "assign" in s:
                name, e = s["assign"]
                out.append(f"{pad}{_ident(name)} = {self.expr(e)}")
            elif "aset" in s:
                # SPEC.md "Heap (v1)": the caller's list, one element written; a negative index is t's undefined
                # write, not Python's write from the end
                name, i, e = s["aset"]
                out.append(f"{pad}_t_aset({_ident(name)}, {self.expr(i)}, {self.expr(e)})")
            elif "var" in s:
                d = s["var"]
                out.append(f"{pad}{_ident(d['name'])} = {self.expr(d['init'])}")
                self.types[d["name"]] = d["type"]
            elif "return" in s:
                _name, e = s["return"]
                out.append(f"{pad}return {self.expr(e)}")
            elif "break" in s or "continue" in s:
                out.append(f"{pad}{'break' if 'break' in s else 'continue'}")   # SPEC.md "Early exits (v1)"
            elif "if" in s:
                c = s["if"]
                out.append(f"{pad}if {self.expr(c['cond'])}:")
                with self._scope():
                    out += self.stmts(c["then"], depth + 1) or [f"{pad}{INDENT}pass"]
                if c.get("else"):
                    out.append(f"{pad}else:")
                    with self._scope():
                        out += self.stmts(c["else"], depth + 1)
            elif "while" in s:
                w = s["while"]
                for inv in w.get("invariants", []):
                    out.append(f"{pad}# invariant: {surface.pexpr(inv)}")
                if w.get("decreases") is not None:
                    out.append(f"{pad}# decreases: {surface.pexpr(w['decreases'])}")
                out.append(f"{pad}while {self.expr(w['cond'])}:")
                with self._scope():
                    out += self.stmts(w["body"], depth + 1) or [f"{pad}{INDENT}pass"]
            elif "par" in s:
                # SPEC.md "Concurrency (v1)": each iteration a call on a thread pool; `par-race` gives each one its own
                # element and its own locals, so the threads share nothing they write
                w = s["par"]
                self.par_k = getattr(self, "par_k", 0) + 1
                fn = f"_t_iter{self.par_k}"
                for inv in w.get("invariants", []):
                    out.append(f"{pad}# invariant: {surface.pexpr(inv)}")
                out.append(f"{pad}def {fn}({_ident(w['var'])}):")
                with self._scope({w["var"]: "int"}):
                    out += self.stmts(w["body"], depth + 1) or [f"{pad}{INDENT}pass"]
                out.append(f"{pad}_t_par({fn}, {self.expr(w['lo'])}, {self.expr(w['hi'])})")
            elif "lemma" in s:
                continue                                        # ghost: erased at run time (SPEC.md "Lemmas (v1)")
            else:
                raise Unsupported(f"statement {list(s)[0]!r}")
        return out

    def function(self, py_name: str, params: list, body: list, ret: dict, depth: int = 0) -> list[str]:
        pad = INDENT * depth
        ps = ", ".join(_ident(p["name"]) for p in params)
        lines = [f"{pad}def {py_name}({ps}):"]
        self.here = py_name
        with self._own_scope([*params, ret]):
            lines += self.stmts(body, depth + 1)
        self.here = None
        lines.append(f"{pad}{INDENT}return {_ident(ret['name'])}")
        return lines

    def _own_scope(self, declared: list):
        """The scope of a definition that declares these names (each a {"name", "type"}): the task, a method, a spec
        function, the task's `requires`."""
        return self._scope({p["name"]: "seq" if p["type"] == "array" else p["type"] for p in declared}, own=True)


def _one_value_at_both(e: dict) -> bool:
    """Whether the float32 operation e has constants alone under it and gives the one value it has at both sizes
    (`float32(2)`): written in binary64 it is the same program, not a wrong one."""
    if any(f'"{k}"' in json.dumps(e) for k in ("var", "vars", "call", "ctor", "match", "field")):
        return False
    try:
        a = [Fraction(interp.ev(x, {}, {}, interp.St())) for x in e["args"]]
        if e["op"] == "sqrt":
            return float(interp.round_sqrt(a[0], "float32")) == interp.round_sqrt(a[0], "float")
        q = {"float32": lambda: a[0], "+": lambda: a[0] + a[1], "-": lambda: a[0] - a[1], "*": lambda: a[0] * a[1],
             "div": lambda: a[0] / a[1]}[e["op"]]()
        return float(interp.round_fraction(q, "float32")) == interp.round_fraction(q, "float")
    except (interp.Undef, interp.Budget, ArithmeticError, ValueError, TypeError):
        return False                                            # no value here: an operation like any other


# The float32 operation number k as proved, or, while k is in `_t_wide`, with its binary64 result; and a call at the real
# sizes, for the `requires`, which may call a function the body calls too.
_ONE = """
_t_wide = frozenset()

def _t_one(k, op, x, y=None):
    if k in _t_wide:
        if op == 'literal':
            return y
        if op == 'float32':
            return _t_tofloat(x)
        if op == 'sqrt':
            return _t_sqrt(x)
        if op == 'div':
            return _t_fdiv(x, y)
        return _t_f(x + y if op == '+' else x - y if op == '-' else x * y)
    if op == 'literal':
        return x
    if op == 'float32':
        return _t_r32(x)
    if op == 'sqrt':
        return _t_r32sqrt(x)
    if op == 'div':
        return _t_r32div(x, y)
    x, y = Fraction(x), Fraction(y)
    return _t_r32(x + y if op == '+' else x - y if op == '-' else x * y)

def _t_as_proved(f, *args):
    global _t_wide
    wide, _t_wide = _t_wide, frozenset()
    try:
        return f(*args)
    finally:
        _t_wide = wide
"""


# ------------------------------------------------------------------ the boundary --

def _literal_kind(node) -> str:
    """How a test writes one value: "str", "char" (a one-character string), "strs" (a list of strings), "list",
    else "value"."""
    import ast
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return "char" if len(node.value) == 1 else "str"
    if isinstance(node, (ast.List, ast.Tuple)):
        if any(isinstance(x, ast.Constant) and isinstance(x.value, str) for x in node.elts):
            return "strs"
        return "list"
    return "value"


def _containers(node) -> tuple[str, ...]:
    """How a test writes a sequence at each depth, "list" or "tuple", down its first elements: `[(1, 2), (3, 4)]`
    is ("list", "tuple"). () for anything that is not a list or a tuple."""
    import ast
    out = []
    while isinstance(node, (ast.List, ast.Tuple)):
        out.append("tuple" if isinstance(node, ast.Tuple) else "list")
        node = node.elts[0] if node.elts else None
    return tuple(out)


def _merge(a: str, b: str) -> str:
    rank = {"value": 0, "list": 1, "char": 2, "str": 3, "strs": 4}
    return a if rank[a] >= rank[b] else b


def _boundary_kinds(task: dict, tests: list[str]) -> tuple[list[str], str]:
    """For each parameter and for the result, its form at the boundary, from its declared `t` type and from how the
    question's own tests write it (the parsed points no longer tell a string from a list of code points):
    "str" (a seq written as a Python string), "strs" (a seq<seq> written as a list of strings), "char" (an int
    written as a one-character string), "list" (any other seq or seq<seq>), "set", or "value" (as is)."""
    import ast
    seen_in = ["value"] * len(task["params"])
    seen_out = "value"
    out_containers: tuple[str, ...] = ()
    nodes_in: list[list] = [[] for _ in task["params"]]       # every test's own writing, for the typed positions
    nodes_out: list = []
    for line in tests or []:
        try:
            node = ast.parse(line.strip()).body[0]
        except (SyntaxError, IndexError):
            continue
        if not (isinstance(node, ast.Assert) and isinstance(node.test, ast.Compare) and node.test.comparators
                and isinstance(node.test.left, ast.Call)):
            continue
        for i, arg in enumerate(node.test.left.args[:len(seen_in)]):
            seen_in[i] = _merge(seen_in[i], _literal_kind(arg))
            nodes_in[i].append(arg)
        nodes_out.append(node.test.comparators[0])
        seen_out = _merge(seen_out, _literal_kind(node.test.comparators[0]))
        if len(_containers(node.test.comparators[0])) > len(out_containers):
            out_containers = _containers(node.test.comparators[0])   # the deepest writing seen (an empty one says less)

    def form(ttype, seen: str) -> str:
        if ttype == "array":
            return "array"          # SPEC.md "Heap (v1)": the caller's own list, written in place, never copied
        if ttype == "seq":
            return "str" if seen in ("str", "char") else "list"
        if isinstance(ttype, dict) and "seq" in ttype:          # seq<seq>, stored as {"seq": "seq"}
            return "strs" if seen == "strs" else "list"
        if ttype == "set" or (isinstance(ttype, dict) and "set" in ttype):
            return "set"
        if ttype == "int" and seen == "char":
            return "char"
        return "value"
    ins = [form(p["type"], k) for p, k in zip(task["params"], seen_in)]
    out = form(task["returns"][0]["type"], seen_out)
    # A position the typed reader read (t/typed_values.py) that the boundary above does not carry is written by a form
    # of its declared type and of how the tests write it; Uncarried where it has no faithful writing.
    dts = typed_values.datatypes_of(task)
    for i, (p, ns) in enumerate(zip(task["params"], nodes_in)):
        f = _form_of(p["type"], ns, dts, False)
        if f is not None:
            ins[i] = "form:" + json.dumps(f)
    f = _form_of(task["returns"][0]["type"], nodes_out, dts, True)
    if f is not None:
        out = "form:" + json.dumps(f)
    # 2026-10-05, the wider reader: a result the tests write with a tuple somewhere (`(0, 4, 5, 1)`, `[(1, 2), (3, 4)]`)
    # leaves in that writing, or Python's == finds the list unequal to the tuple and the question's own test fails
    if "tuple" in out_containers:
        if out == "list":
            out = "shape:" + ",".join(out_containers)
        elif out == "strs" and out_containers[0] == "tuple":
            out = "strs-tuple"
    return ins, out


_IN = {"str": "tuple(ord(c) for c in {v})", "strs": "tuple(tuple(ord(c) for c in x) for x in {v})",
       "char": "ord({v})", "list": "_t_tuple({v})", "set": "frozenset({v})"}
_OUT = {"str": "''.join(chr(c) for c in {v})", "strs": "[''.join(chr(c) for c in x) for x in {v}]",
        "char": "chr({v})", "list": "_t_list({v})", "set": "set({v})", "value": "{v}"}


def _depth(ttype) -> int | None:
    """How deep a parameter's sequences nest: 1 for seq, 2 for seq<seq>; None for a type that is not one of these."""
    if ttype == "seq":
        return 1
    if isinstance(ttype, dict) and ttype.get("seq") == "seq":
        return 2
    return None


def _type_guard(ttype, kind: str, v: str) -> tuple[str, str] | None:
    """(a Python test that the argument is of the declared type as the boundary writes it, its name in words), or
    None for a type the guard does not know and so does not judge."""
    if kind == "str":
        return f"isinstance({v}, str)", "a string"
    if kind == "char":
        return f"isinstance({v}, str) and len({v}) == 1", "a one-character string"
    if kind == "strs":
        return f"isinstance({v}, (list, tuple)) and all(isinstance(x, str) for x in {v})", "a list of strings"
    if kind == "set":
        return f"isinstance({v}, (set, frozenset)) and all(_t_ints(x, 0) for x in {v})", "a set of integers"
    if kind == "list" and _depth(ttype):
        return f"_t_ints({v}, {_depth(ttype)})", "a list of integers" if _depth(ttype) == 1 else "a list of lists of integers"
    if kind == "array":
        return f"isinstance({v}, list) and _t_ints({v}, 1)", "a list of integers (written in place)"
    if kind == "value" and ttype == "float":
        return f"isinstance({v}, float) and __import__('math').isfinite({v})", "a finite float"   # SPEC.md "Floats (v1)"
    if kind == "value" and ttype == "float32":
        # SPEC.md "Floats (v1): binary32": a float32 argument is a binary32 value, so a double that is not one is refused
        return (f"isinstance({v}, float) and __import__('math').isfinite({v}) and _t_is32({v})",
                "a finite float32 (a binary32 value)")
    if kind == "value" and ttype == "int":
        return f"_t_ints({v}, 0)", "an integer"
    if kind == "value" and ttype == "bool":
        return f"isinstance({v}, bool)", "a boolean"
    return None


# ------------------------------------------------- compound values at the boundary --
# A position's "form" says how its values are written in Python, as a JSON-able list (it is embedded in the generated
# source):
#   ["int"], ["bool"]
#   ["char"]                                    an int written as a one-character str
#   ["str"]                                     a seq written as a str
#   ["seq", container, elem]
#   ["set", elem, frozen, empty]
#   ["tup", container, [elems]]                 a pair or a tuple of three or more
#   ["map", key, value]
#   ["opt", bare, one, field]                   None, or the value
#   ["rec", ctor, container, [fields]]          a record, from the tuple of its fields
#   ["sum", bare, [[ctor, kind, field], ...]]   one constructor of several, chosen by the value's kind
# `container` is "list" or "tuple". A set's `empty` is "set" or "dict": MBPP writes an empty set as `{}` as often as
# `set()`, and `set() == {}` is False in Python, so the empty set is written as the tests write it. Inside the function
# a value is the interpreter's, except that a map is a dict, a pair or tuple a tuple, and a datatype value a tuple (its
# constructor's name, then its fields).


class Uncarried(Unsupported):
    """A value the boundary cannot write as the Python value the test wrote, named; nothing is compared or shown."""


def _t_in(v, f):
    """The Python value `v` of a position written as `f`, as the function inside holds it; TypeError when it is not one."""
    k = f[0]
    if k == "int":
        if isinstance(v, int) and not isinstance(v, bool):
            return v
    elif k == "bool":
        if isinstance(v, bool):
            return v
    elif k == "char":
        if isinstance(v, str) and len(v) == 1:
            return ord(v)
    elif k == "str":
        if isinstance(v, str):
            return tuple(ord(c) for c in v)
    elif k == "seq":
        if isinstance(v, (list, tuple)):
            return tuple(_t_in(x, f[2]) for x in v)
    elif k == "set":
        if isinstance(v, (set, frozenset)) or (f[3] == "dict" and isinstance(v, dict) and not v):
            return frozenset(_t_in(x, f[1]) for x in v)
    elif k == "tup":
        if isinstance(v, (list, tuple)) and len(v) == len(f[2]):
            return tuple(_t_in(x, g) for x, g in zip(v, f[2]))
    elif k == "map":
        if isinstance(v, dict):
            return {_t_in(a, f[1]): _t_in(b, f[2]) for a, b in v.items()}
    elif k == "opt":
        if v is None:
            return (f[1],)
        return (f[2], _t_in(v, f[3]))
    elif k == "rec":
        if isinstance(v, (list, tuple)) and len(v) == len(f[3]):
            return (f[1],) + tuple(_t_in(x, g) for x, g in zip(v, f[3]))
    elif k == "sum":
        if v is None and f[1] is not None:
            return (f[1],)
        hit = [(c, g) for c, kind, g in f[2]
               if (kind == "bool" and isinstance(v, bool))
               or (kind == "int" and isinstance(v, int) and not isinstance(v, bool))
               or (kind in ("str", "seq") and isinstance(v, str))
               or (kind in ("list", "seq") and isinstance(v, (list, tuple)))]
        if len(hit) == 1:
            return (hit[0][0], _t_in(v, hit[0][1]))
    raise TypeError("a value of the declared type")


def _t_out(v, f):
    """The function's value `v` of a position written as `f`, as the Python value the test writes; ValueError when it has none."""
    k = f[0]
    if k == "char":
        return chr(v)
    if k == "str":
        return "".join(chr(c) for c in v)
    if k == "seq":
        xs = [_t_out(x, f[2]) for x in v]
        return xs if f[1] == "list" else tuple(xs)
    if k == "tup":
        xs = [_t_out(x, g) for x, g in zip(v, f[2])]
        return xs if f[1] == "list" else tuple(xs)
    if k == "set":
        xs = {_t_out(x, f[1]) for x in v}
        return {} if f[3] == "dict" and not xs else frozenset(xs) if f[2] else xs
    if k == "map":
        return {_t_out(a, f[1]): _t_out(b, f[2]) for a, b in v.items()}
    if k == "opt":
        return None if v[0] == f[1] else _t_out(v[1], f[3])
    if k == "rec":
        xs = [_t_out(x, g) for x, g in zip(v[1:], f[3])]
        return xs if f[2] == "list" else tuple(xs)
    if k == "sum":
        if v[0] == f[1]:
            return None
        for c, _kind, g in f[2]:
            if v[0] == c:
                return _t_out(v[1], g)
        raise ValueError("a constructor with no Python value")
    return v


def _t_field(v, where):
    if v[0] not in where:
        raise ValueError("a field the constructor does not have, undefined in t")
    return v[where[v[0]]]


def _native(v):
    """An interpreter value as the generated function holds it (see above)."""
    if isinstance(v, interp.Pair):
        return (_native(v.a), _native(v.b))
    if isinstance(v, interp.Tup):
        return tuple(_native(x) for x in v.items)
    if isinstance(v, interp.MapV):
        return {_native(a): _native(b) for a, b in v.items}
    if isinstance(v, interp.Ctor):
        return (v.ctor,) + tuple(_native(a) for a in v.args)
    if isinstance(v, tuple):
        return tuple(_native(x) for x in v)
    if isinstance(v, frozenset):
        return frozenset(_native(x) for x in v)
    return v


def _words(ty) -> str:
    try:
        return surface._print_type(ty)
    except Exception:                                           # noqa: BLE001 -- words for a refusal
        return str(ty)


def _container(raws: list, strict: bool, what: str, default: str = "list") -> str:
    """"list" or "tuple", as the tests write the collections at one position; where they differ, the first one's for an
    argument (a function takes either) and a refusal for a result (an equal list and tuple are unequal in Python).
    With no test to say, `default`: a sequence is a list, a tuple or a record's fields a tuple."""
    kinds = {"tuple" if isinstance(r, tuple) else "list" for r in raws}
    if len(kinds) > 1 and strict:
        raise Uncarried(f"{what} written as a list in one test and as a tuple in another")
    return ("tuple" if isinstance(raws[0], tuple) else "list") if raws else default


def _form(ty, raws: list, dts: dict, strict: bool, hashable: bool = False):
    """How the values `raws` (the tests' own, at this position) of declared type `ty` are written in Python. Uncarried
    where a Python value cannot hold them as the tests wrote them. `strict`: a result, compared with `==`; `hashable`:
    inside a set or as a key, where a list or a dict cannot be."""
    if ty == "int":
        strs = [r for r in raws if isinstance(r, str)]
        if strs:
            if len(strs) != len(raws) or any(len(r) != 1 for r in strs):
                raise Uncarried("an int written as a string in one test and otherwise in another")
            return ["char"]
        return ["int"]
    if ty == "bool":
        return ["bool"]
    if ty == "seq":
        strs = [r for r in raws if isinstance(r, str)]
        if strs:
            if len(strs) != len(raws):
                raise Uncarried("a sequence written as a string in one test and as a list in another")
            return ["str"]
        ty = {"seq": "int"}
    if ty == "set":
        ty = {"set": "int"}
    if not isinstance(ty, dict) or len(ty) != 1:
        raise Uncarried(f"the type {_words(ty)}")
    (k, inner), = ty.items()
    if k in ("seq", "set"):
        if k == "seq" and not all(isinstance(r, (list, tuple)) for r in raws):
            raise Uncarried(f"a value that is not a list or tuple where {_words(ty)} is declared")
        if k == "set" and not all(isinstance(r, (set, frozenset)) or r == {} for r in raws):
            raise Uncarried(f"a value that is not a set where {_words(ty)} is declared")
        flat = [x for r in raws for x in r]
        if k == "set":
            as_dict = [r for r in raws if isinstance(r, dict)]
            as_set = [r for r in raws if not isinstance(r, dict) and not r]
            if as_dict and as_set and strict:
                raise Uncarried("an empty set written as {} in one test and as set() in another")
            return ["set", _form(inner, flat, dts, strict, True), hashable,
                    "dict" if as_dict and not as_set and not hashable else "set"]
        return ["seq", "tuple" if hashable else _container(raws, strict, "a sequence"),
                _form(inner, flat, dts, strict, hashable)]
    if k in ("pair", "tuple"):
        if not all(isinstance(r, (list, tuple)) and len(r) == len(inner) for r in raws):
            raise Uncarried(f"a value that is not a {len(inner)}-tuple where {_words(ty)} is declared")
        return ["tup", "tuple" if hashable else _container(raws, strict, "a tuple", "tuple"),
                [_form(t, [r[i] for r in raws], dts, strict, hashable) for i, t in enumerate(inner)]]
    if k == "map":
        if hashable:
            raise Uncarried("a dict inside a set or as a key (a dict has no hash in Python)")
        if not all(isinstance(r, dict) for r in raws):
            raise Uncarried(f"a value that is not a dict where {_words(ty)} is declared")
        return ["map", _form(inner[0], [a for r in raws for a in r], dts, strict, True),
                _form(inner[1], [b for r in raws for b in r.values()], dts, strict)]
    if k == "datatype":
        return _form_datatype(inner, raws, dts, strict, hashable)
    raise Uncarried(f"the type {_words(ty)}")


def _form_datatype(name: str, raws: list, dts: dict, strict: bool, hashable: bool):
    """A datatype value as typed_values.read_at reads it (`_read_ctor`): None the constructor without fields, a record
    from the tuple of its fields, an option's value as itself, else the constructor whose field has the value's kind.
    A result (`strict`) must have a Python value for every constructor, or what it does not write goes unseen."""
    if name not in dts:
        raise Uncarried(f"a datatype {name} the task does not declare")
    ctors = dts[name]["ctors"]
    bare = [c for c in ctors if not c.get("fields")]
    one = [c for c in ctors if len(c.get("fields") or []) == 1]
    full = [r for r in raws if r is not None]
    if len(ctors) == 1 and len(ctors[0].get("fields") or []) >= 2:
        c = ctors[0]
        fields = c["fields"]
        if not all(isinstance(r, (list, tuple)) and len(r) == len(fields) for r in full) or len(full) != len(raws):
            raise Uncarried(f"a value that is not a tuple of {len(fields)} where the record {name} is declared")
        return ["rec", c["name"], "tuple" if hashable else _container(full, strict, f"the record {name}", "tuple"),
                [_form(f["type"], [r[i] for r in full], dts, strict, hashable) for i, f in enumerate(fields)]]
    if len(bare) == 1 and len(one) == 1 and len(ctors) == 2:
        return ["opt", bare[0]["name"], one[0]["name"], _form(one[0]["fields"][0]["type"], full, dts, strict, hashable)]
    seqs = [c for c in one if c["fields"][0]["type"] == "seq"]
    taken: dict = {}
    for r in full:                                              # the constructor each test value is read as
        try:
            taken.setdefault(typed_values.read_at(r, {"datatype": name}, dts).ctor, []).append(r)
        except typed_values.Unreadable as why:
            raise Uncarried(f"a value of {name} that typed_values cannot read ({why})") from None
    entries, unwritten = [], [c["name"] for c in ctors if c not in one and c not in bare]
    unwritten += [c["name"] for c in bare] if len(bare) != 1 else []
    for c in one:
        ft, n = c["fields"][0]["type"], c["name"]
        kind = {"bool": "bool", "int": "int"}.get(ft) if isinstance(ft, str) else None
        if ft == "seq":
            kind = "seq" if len(seqs) == 1 else {"Str": "str", "Seq": "list"}.get(n)
        if kind is None:
            unwritten.append(n)
            continue
        mine = taken.get(n, [])
        if kind == "str":
            g = ["str"]
        elif kind == "list":
            g = ["seq", "tuple" if hashable else _container(mine, strict, f"a sequence in {n}"),
                 _form("int", [x for r in mine for x in r], dts, strict)]
        else:
            g = _form(ft, mine, dts, strict, hashable)
        entries.append([n, kind, g])
    if not entries and len(bare) != 1:
        raise Uncarried(f"the datatype {name}, whose constructors have no Python value")
    if strict and unwritten:
        raise Uncarried(f"the constructor {unwritten[0]} of {name}, which has no Python value")
    return ["sum", bare[0]["name"] if len(bare) == 1 else None, entries]


def _needs_form(ty) -> bool:
    """Whether the function inside holds a value of `ty` otherwise than a Python caller does: a map, a tuple of three or
    more, a datatype value (anywhere in the type)."""
    text = json.dumps(ty)
    return any(f'"{k}"' in text for k in ("map", "tuple", "datatype")) and "float" not in text and "real" not in text


def _form_of(ty, nodes: list, dts: dict, result: bool):
    """The form of a position the typed reader read (the plain reader refuses a test value there), or of a type the
    interpreter holds otherwise than a Python caller does (a map, a tuple of three or more, a datatype: `_needs_form`);
    None for the rest, which keeps the plain boundary. A typed position always gets a form, even where the plain
    boundary would write part of it (a list of tuples it would write as lists): it is written as the tests write it.
    Uncarried where that cannot be."""
    if not nodes and _needs_form(ty):
        return _form(ty, [], dts, result)                       # no test to say how it is written: the plain Python value
    if not nodes or "float" in json.dumps(ty) or "real" in json.dumps(ty):
        return None
    raws = []
    for n in nodes:
        try:
            raws.append(typed_values.literal(n))
        except typed_values.Unreadable:
            return None                                         # a float, a call, a name: not a value the typed reader reads
    import mbpp_dfy
    wide = dict(strings=True, nested_strings=True, tuples=True, nested_ints=True)
    for n in nodes:
        try:
            mbpp_dfy._literal(n, **wide)
        except Exception:                                       # noqa: BLE001 -- plain reader refuses: a typed position
            break
    else:
        if not _needs_form(ty):
            return None                                         # read by the plain reader, of a type it holds as it is
    return _form(ty, raws, dts, result)


def uncarried(ty, raws: list, dts: dict | None = None, result: bool = False) -> str | None:
    """None when the boundary writes the values `raws` of declared type `ty` as the tests wrote them (a form, `_form`),
    else why not, in words. verify asks it before a model is asked for a program, to say
    what the comparison with the person's function cannot carry."""
    try:
        _form(ty, raws, dts or {}, result)
    except Uncarried as why:
        return str(why)
    return None


def _handed(ty, v: str, depth: int = 1) -> str:
    """The Python expression that hands back `v`, the text of a value of type `ty` as the function inside holds it (a
    sequence and a pair alike a tuple), where no test shows how it is written: each part by its own type, a sequence a
    list and a pair a tuple, as `_t_value_to_py` writes the reference. What a longer tuple, a set or a map holds stays as
    it is, there and here."""
    if check_wf._is_seq(ty):
        x = f"_t_x{depth}"
        inner = _handed(check_wf._elem(ty), x, depth + 1)
        # no name of Python's: a parameter may be called `list`
        return f"[*{v}]" if inner == x else f"[{inner} for {x} in {v}]"
    if isinstance(ty, dict) and "pair" in ty:
        held = [f"{v}[{i}]" for i in (0, 1)]
        given = [_handed(t, h, depth) for t, h in zip(ty["pair"], held)]
        return v if given == held else f"({', '.join(given)})"
    return v


def translate(task: dict, tests: list[str] | None = None, fn_name: str | None = None,
              versions: list | None = None) -> tuple[str, str]:
    """(Python source, the function's name). Raises Unsupported for what it does not write. With `versions`, a list, the
    source can be made wrong on purpose: `_t_wide` names the float32 operations done in binary64 (`_ONE`), and the list
    receives (number, words) for each one the body can reach (`_sizes_not_told_apart`)."""
    try:
        tshape.abstain_on_tables(task, task["body"], "python")   # SPEC.md "Memory (v1)"
    except NotImplementedError as e:
        raise Unsupported(str(e)) from None
    ops: list | None = None if versions is None else []
    w = _Writer(task, ops)
    name = _ident(fn_name or task["name"])
    ret = task["returns"][0]
    core = w.function("_t_core", task["params"], task["body"], ret)
    funs: list[str] = []
    for f in task.get("spec_funs", []):
        ps = ", ".join(_ident(p["name"]) for p in f["params"])
        w.here = f"_t_fn_{f['name']}"
        with w._own_scope(f["params"]):
            funs += [f"def {w.here}({ps}):", f"{INDENT}return {w.expr(f['body'])}", ""]
        w.here = None
    for m in task.get("methods", []):
        funs += w.function(f"_t_fn_{m['name']}", m["params"], m["body"], m["returns"][0]) + [""]
    ins, out = _boundary_kinds(task, tests or [])
    params = [_ident(p["name"]) for p in task["params"]]
    conv_in = []
    for p, decl, kind in zip(params, task["params"], ins):      # the declared types first: nothing was proved for another
        typed = _type_guard(decl["type"], kind, p)
        if typed:
            conv_in += [f"{INDENT}if not ({typed[0]}):",
                        f"{INDENT}{INDENT}raise TypeError({f'{name}: `{p}` must be {typed[1]}; nothing was proved for anything else'!r})"]
    for p, decl, kind in zip(params, task["params"], ins):
        if kind.startswith("form:"):
            said = f"{name}: `{p}` must be {_words(decl['type'])}; nothing was proved for anything else"
            conv_in += [f"{INDENT}try:", f"{INDENT}{INDENT}{p} = _t_in({p}, {json.loads(kind[5:])!r})",
                        f"{INDENT}except TypeError:", f"{INDENT}{INDENT}raise TypeError({said!r}) from None"]
        elif kind in _IN:
            conv_in.append(f"{INDENT}{p} = " + _IN[kind].format(v=p))
    with w._own_scope(task["params"]):
        requires = [w.expr(c) for c in task.get("requires", [])]
    if requires:                                                # then the `requires`, on the values the program will see
        said = "; ".join(surface.pexpr(c) for c in task["requires"])
        admitted = f"_t_requires({', '.join(params)})" if ops is None else f"_t_as_proved({', '.join(['_t_requires', *params])})"
        conv_in += [f"{INDENT}if not {admitted}:",
                    f"{INDENT}{INDENT}raise ValueError({f'{name}: this input is outside what was proved (requires {said})'!r})"]
        funs += [f"def _t_requires({', '.join(params)}):", f"{INDENT}try:",
                 f"{INDENT}{INDENT}return " + " and ".join(f"bool({r})" for r in requires),
                 f"{INDENT}except (IndexError, ZeroDivisionError):   # a `requires` with no value here admits nothing",
                 f"{INDENT}{INDENT}return False", ""]
    if out.startswith("form:"):
        result = f"_t_out(_t_result, {json.loads(out[5:])!r})"
    elif out.startswith("shape:"):
        result = f"_t_shape(_t_result, {tuple(out[6:].split(','))!r})"
    elif out == "strs-tuple":
        result = "tuple(''.join(chr(c) for c in x) for x in _t_result)"
    else:
        result = _OUT[out].format(v="_t_result")
        if out in ("list", "value") and '"pair"' in json.dumps(ret["type"]) or out == "list" and '"tuple"' in json.dumps(ret["type"]):
            result = _handed(ret["type"], "_t_result")
    spec = [surface.pexpr(c) for c in task.get("requires", [])], [surface.pexpr(c) for c in task.get("ensures", [])]
    doc = [f'{INDENT}"""The program proved in `t`, written in Python (checked against `t`, not itself proved).',
           ""]
    doc += [f"{INDENT}requires {r}" for r in spec[0]] + [f"{INDENT}ensures  {e}" for e in spec[1]]
    if spec[0]:
        doc += ["", f"{INDENT}Outside its `requires` it raises ValueError: nothing was proved there."]
    doc += [f'{INDENT}"""']
    lines = [f"def {name}({', '.join(params)}):"] + doc + conv_in
    lines += [f"{INDENT}_t_result = _t_core({', '.join(params)})", f"{INDENT}return {result}", ""]
    lines += core + [""] + funs
    if versions is not None:
        lines += _ONE.strip().splitlines() + [""]
        reached = w.reached()
        versions += [(k, f"`{surface.pexpr(e)}`" + ("" if f == "_t_core" else f" in `{f.removeprefix('_t_fn_')}`"))
                     for k, (f, e) in enumerate(ops) if f in reached]
    support: list[str] = []
    if any(h in l for l in lines for h in ("_t_r32(", "_t_r32div(", "_t_r32sqrt(", "_t_is32(")):
        # SPEC.md "Floats (v1): binary32": each operation rounds its exact result once to binary32 (round_fraction, copied
        # in above), and raises where t has no value. The value is given as Python's own float, not the interpreter's
        # F32: what the function returns is the caller's, and the sizes were settled when the operations were written
        w._need(["F32", "_wrap", "_fmt_of", "_floor_log2", "_largest", "round_fraction", "round_sqrt"])
        support += ["from fractions import Fraction", "",
                    "def _t_r32(q):", f"{INDENT}try:", f"{INDENT}{INDENT}return float(round_fraction(Fraction(q), 'float32'))",
                    f"{INDENT}except OverflowError:",
                    f"{INDENT}{INDENT}raise ArithmeticError('no finite binary32 result, undefined in t')", "",
                    "def _t_r32div(x, y):", f"{INDENT}if y == 0:",
                    f"{INDENT}{INDENT}raise ArithmeticError('division by zero, undefined in t')",
                    f"{INDENT}return _t_r32(Fraction(x) / Fraction(y))", "",
                    "def _t_r32sqrt(x):", f"{INDENT}if x < 0.0:",
                    f"{INDENT}{INDENT}raise ArithmeticError('sqrt of a negative, undefined in t')",
                    f"{INDENT}return float(round_sqrt(x, 'float32'))", "",
                    "def _t_is32(v):", f"{INDENT}try:", f"{INDENT}{INDENT}return _t_r32(v) == v",
                    f"{INDENT}except ArithmeticError:", f"{INDENT}{INDENT}return False", ""]
    if any(h in l for l in lines for h in ("_t_f(", "_t_fdiv(", "_t_sqrt(", "_t_tofloat(")):
        # SPEC.md "Floats (v1)": an operation with no finite result has no value in t, so it raises here
        support += ["def _t_f(v):", f"{INDENT}if isinstance(v, float) and not __import__('math').isfinite(v):",
                    f"{INDENT}{INDENT}raise ArithmeticError('no finite result, undefined in t')", f"{INDENT}return v", "",
                    "def _t_fdiv(x, y):", f"{INDENT}if isinstance(x, float):", f"{INDENT}{INDENT}if y == 0.0:",
                    f"{INDENT}{INDENT}{INDENT}raise ArithmeticError('division by zero, undefined in t')",
                    f"{INDENT}{INDENT}return _t_f(x / y)", f"{INDENT}if y == 0:",
                    f"{INDENT}{INDENT}raise ArithmeticError('division by zero, undefined in t')",
                    f"{INDENT}return (x - x % abs(y)) // y", "",
                    "def _t_sqrt(x):", f"{INDENT}if x < 0.0:", f"{INDENT}{INDENT}raise ArithmeticError('sqrt of a negative, undefined in t')",
                    f"{INDENT}return __import__('math').sqrt(x)", "",
                    "def _t_tofloat(n):", f"{INDENT}try:", f"{INDENT}{INDENT}return _t_f(float(n))",
                    f"{INDENT}except OverflowError:", f"{INDENT}{INDENT}raise ArithmeticError('float() overflows, undefined in t')", ""]
    if any("_t_par(" in l for l in lines):
        # SPEC.md "Concurrency (v1)": the iterations on a thread pool; where no thread can start (a sandbox), each one
        # not yet run runs in order, the same result by `par-race`, and none runs twice
        support += ["def _t_par(fn, lo, hi):", f"{INDENT}done = set()", "",
                    f"{INDENT}def run(i):", f"{INDENT}{INDENT}fn(i)", f"{INDENT}{INDENT}done.add(i)", "",
                    f"{INDENT}try:", f"{INDENT}{INDENT}import concurrent.futures",
                    f"{INDENT}{INDENT}with concurrent.futures.ThreadPoolExecutor() as pool:",
                    f"{INDENT}{INDENT}{INDENT}for f in [pool.submit(run, i) for i in range(lo, hi)]:",
                    f"{INDENT}{INDENT}{INDENT}{INDENT}f.result()",
                    f"{INDENT}except RuntimeError as e:",
                    f"{INDENT}{INDENT}if 'thread' not in str(e):", f"{INDENT}{INDENT}{INDENT}raise",
                    f"{INDENT}{INDENT}for i in range(lo, hi):", f"{INDENT}{INDENT}{INDENT}if i not in done:",
                    f"{INDENT}{INDENT}{INDENT}{INDENT}run(i)", ""]
    for helper in (_t_in, _t_out, _t_field):
        if any(f"{helper.__name__}(" in l for l in lines):
            support += inspect.getsource(helper).rstrip().splitlines() + [""]
    if any("_t_aset(" in l for l in lines):
        support += ["def _t_aset(a, i, v):", f"{INDENT}if not 0 <= i < len(a):",
                    f"{INDENT}{INDENT}raise IndexError('write outside the array, undefined in t')", f"{INDENT}a[i] = v", ""]
    if any("_t_update(" in l for l in lines):
        support += ["def _t_update(s, i, v):", f"{INDENT}if isinstance(s, dict):", f"{INDENT}{INDENT}return {{**s, i: v}}",
                    f"{INDENT}return s[:i] + (v,) + s[i + 1:]", ""]
    if any("_t_mapdel(" in l for l in lines):
        support += ["def _t_mapdel(m, k):", f"{INDENT}return {{kk: vv for kk, vv in m.items() if kk != k}}", ""]
    if any("_t_gcd(" in l for l in lines):
        support += ["def _t_gcd(a, b):", f"{INDENT}import math", f"{INDENT}return math.gcd(a, b)", ""]
    if any("_t_isqrt(" in l for l in lines):
        support += ["def _t_isqrt(n):", f"{INDENT}import math", f"{INDENT}return math.isqrt(n)", ""]
    if any("_t_tuple(" in l for l in lines):
        support += ["def _t_tuple(v):", f"{INDENT}return tuple(_t_tuple(x) for x in v) if isinstance(v, (list, tuple)) else v", ""]
    if any("_t_ints(" in l for l in lines):
        support += ["def _t_ints(v, depth):", f"{INDENT}if depth == 0:",
                    f"{INDENT}{INDENT}return isinstance(v, int) and not isinstance(v, bool)",
                    f"{INDENT}return isinstance(v, (list, tuple)) and all(_t_ints(x, depth - 1) for x in v)", ""]
    if any("_t_list(" in l for l in lines):
        support += ["def _t_list(v):", f"{INDENT}return [_t_list(x) for x in v] if isinstance(v, tuple) else v", ""]
    if any("_t_shape(" in l for l in lines):
        support += ["def _t_shape(v, kinds):", f"{INDENT}if not isinstance(v, tuple):", f"{INDENT}{INDENT}return v",
                    f"{INDENT}inner = [_t_shape(x, kinds[1:] or kinds[-1:]) for x in v]",
                    f"{INDENT}return tuple(inner) if kinds[0] == \"tuple\" else inner", ""]
    if w.need_divmod:
        support += ["def _t_mod(x, y):", f"{INDENT}return x % abs(y)          # Euclidean, as t defines it (SPEC.md)", "",
                    "def _t_div(x, y):", f"{INDENT}return (x - x % abs(y)) // y", ""]
    helper_src = [inspect.getsource(getattr(interp, h)).rstrip() for h in w.helpers]
    joined = "\n".join(helper_src)
    head = []
    if "FLOAT_FORMATS" in joined:
        head.append(f"FLOAT_FORMATS = {interp.FLOAT_FORMATS!r}")   # SPEC.md "Floats (v1): binary32": a constant, not a def
    if "math." in joined:
        head.append("import math")
    if "_WS" in joined:
        head.append(f"_WS = {interp._WS!r}")
    if "_LINEBREAKS" in joined:
        head.append(f"_LINEBREAKS = {interp._LINEBREAKS!r}")
    if "MAX_SEQ" in joined:
        head.append(f"MAX_SEQ = {interp.MAX_SEQ!r}")
    if "Budget" in joined:
        head += ["", "class Budget(Exception):", f"{INDENT}\"\"\"t's length cap: a sequence past MAX_SEQ decides nothing.\"\"\""]
    for src_h in helper_src:
        support += src_h.splitlines() + [""]
    if head:
        support = head + [""] + support
    return "\n".join(lines + support).rstrip() + "\n", name


# --------------------------------------------------------------------- the check --

def _shape(v, kinds: tuple[str, ...]):
    """A t sequence as the tests write it: a list or a tuple at each depth (the function the translation carries)."""
    if isinstance(v, interp.Pair):
        return (_shape(v.a, ()), _shape(v.b, ()))
    if not isinstance(v, tuple):
        return v
    inner = [_shape(x, kinds[1:] or kinds[-1:]) for x in v]
    return tuple(inner) if kinds and kinds[0] == "tuple" else inner


def _t_value_to_py(v, kind: str, native: bool = False):
    """An interpreter value as the question's own Python writes it (the boundary's form). With `native`, a map or a
    product that no form carries (one with a float in it) is written as the dict or the tuple the translation takes.
    `check` below asks for that. The probe archive (verify_probes) does not: it declines a value whose Python
    spelling the question has not shown, and must go on declining it."""
    if kind.startswith("form:"):
        return _t_out(_native(v), json.loads(kind[5:]))
    if kind == "str":
        return "".join(chr(c) for c in v)
    if kind == "strs":
        return ["".join(chr(c) for c in x) for x in v]
    if kind == "char":
        return chr(v)
    if kind == "set":
        return set(_native(v) if native else v)
    if kind == "strs-tuple":
        return tuple("".join(chr(c) for c in x) for x in v)
    if kind.startswith("shape:"):
        return _shape(v, tuple(kind[6:].split(",")))
    if isinstance(v, interp.Pair):
        return (_t_value_to_py(v.a, "value", native), _t_value_to_py(v.b, "value", native))
    if isinstance(v, tuple):
        return [_t_value_to_py(x, "value", native) for x in v]     # an "array" too: the caller's list
    if native and isinstance(v, (interp.MapV, interp.Tup, frozenset)):
        return _native(v)
    return v


def _interp_result(task: dict, env: dict, heap: dict | None = None):
    """The interpreter's return value (and, with `heap` a dict, the final contents of the modified arrays put in
    it: SPEC.md "Heap (v1)")."""
    funs = interp.funs_of(task, task["body"])
    st = interp.St()
    if not all(interp.ev(c, dict(env), funs, st) for c in task.get("requires", [])):
        return None, "requires"
    env2 = dict(env)
    ret = task["returns"][0]["name"]
    env2[ret] = None
    interp.exec_body(task["body"], env2, funs, st)
    if heap is not None:
        heap.update({a: env2[a] for a in interp.heap_mods(task)})
    return env2[ret], None


def _variants(v, ty, lad: dict, dts: dict, depth: int = 0):
    """`v`, a value of declared type `ty`, with one part of it replaced: a component, a value of a map, an element, a key
    added, a string made longer or shorter, the datatype's other values. What a function that is right on the
    tests and wrong in one place of the type is likely to differ on."""
    def ladder(t) -> list:
        try:
            return list(interp._ladder(lad, t)[:6])
        except Exception:                                       # noqa: BLE001 -- a type with no ladder has no replacement
            return []
    if depth > 3:
        return
    if ty == "seq" and isinstance(v, tuple):
        yield v[:-1]
        yield v + (v[-1] if v else 0,)
        yield v[::-1]
        yield tuple(x + 1 for x in v)
        for x in ladder("seq"):
            yield x
        return
    if not isinstance(ty, dict) or len(ty) != 1:
        return
    (k, inner), = ty.items()
    parts = types = rebuild = None
    if k == "pair" and isinstance(v, interp.Pair):
        parts, types, rebuild = [v.a, v.b], inner, lambda ps: interp.Pair(*ps)
    elif k == "tuple" and isinstance(v, interp.Tup):
        parts, types, rebuild = list(v.items), inner, lambda ps: interp.Tup(tuple(ps))
    elif k == "datatype" and isinstance(v, interp.Ctor):
        yield from lad.get(f"datatype:{inner}", ())
        c = next((c for d in dts.values() for c in d["ctors"] if d["name"] == inner and c["name"] == v.ctor), None)
        if c and c.get("fields") and len(c["fields"]) == len(v.args):
            parts, types, rebuild = list(v.args), [f["type"] for f in c["fields"]], lambda ps: interp.Ctor(v.dtype, v.ctor, tuple(ps))
    if parts is not None:
        for i, (x, t) in enumerate(zip(parts, types)):
            for alt in ladder(t) + list(_variants(x, t, lad, dts, depth + 1)):
                yield rebuild(parts[:i] + [alt] + parts[i + 1:])
        return
    if k == "map" and isinstance(v, interp.MapV):
        for j, (key, val) in enumerate(v.items):
            for alt in ladder(inner[1]) + list(_variants(val, inner[1], lad, dts, depth + 1)):
                yield interp.MapV.of(list(v.items[:j]) + [(key, alt)] + list(v.items[j + 1:]))
        for key in ladder(inner[0]):
            for val in ladder(inner[1])[:1]:
                yield v.put(key, val)
        return
    if k == "seq" and isinstance(v, tuple):
        for j, x in enumerate(v[:8]):
            for alt in ladder(inner) + list(_variants(x, inner, lad, dts, depth + 1)):
                yield v[:j] + (alt,) + v[j + 1:]
        for alt in ladder(inner)[:2]:
            yield v + (alt,)
        yield v[:-1]
        return
    if k == "set" and isinstance(v, frozenset):
        for alt in ladder(inner):
            yield v | {alt}
        for x in list(v)[:4]:
            yield v - {x}


def _example_inputs(task: dict, tests: list[str], ins: list[str], limit: int = 150) -> list[dict]:
    """The tests' own arguments, read at the declared types, and each with one typed parameter's value replaced by
    each of its `_variants`: inputs shaped like the examples, where a function that passes the examples is likely to
    be wrong. Only for a parameter written by a form; the rest keep the tests' values."""
    import ast
    params = task["params"]
    dts = typed_values.datatypes_of(task)
    lad = interp.ladders(task)
    out: list[dict] = []
    seen: set = set()

    def add(vals: list) -> None:
        key = repr([interp._tv(v) for v in vals])
        if key not in seen and len(out) < limit:
            seen.add(key)
            out.append({p["name"]: v for p, v in zip(params, vals)})
    for line in tests:
        try:
            node = ast.parse(line.strip()).body[0]
            args = node.test.left.args
            base = [typed_values.read_at(typed_values.literal(a), p["type"], dts) for a, p in zip(args, params)]
        except (SyntaxError, IndexError, AttributeError, typed_values.Unreadable):
            continue
        if len(base) != len(params):
            continue
        add(base)
        for i, kind in enumerate(ins):
            if kind.startswith("form:"):
                for alt in _variants(base[i], params[i]["type"], lad, dts):
                    add(base[:i] + [alt] + base[i + 1:])
    return out


def _rounding_inputs(task: dict, names: list, limit: int = 60):
    """Inputs on which an operation rounded at the wrong size gives another value: a few tenths at each float size, whose
    sums, products and roots differ between binary32 and binary64, and 2^24 + 1, the first int that binary32 does not
    hold. The interpreter's own domain puts 0, 1, -1 and the halves first, on which the two sizes agree, and a sequence
    or a map of floats reaches nothing else. `limit` of them; then, for a task with a `requires`, which may exclude them
    all, more drawn from the numbers it states (`_stated_ladders`). None for a task without a float."""
    if '"float' not in json.dumps(task):
        return
    tenths, big = (1, 2, 7, -3, 11), 2 ** 24 + 1
    lad = {**interp.ladders(task), "int": (1, big, 0, 2), "seq": interp._seq_ladder((big, 1, 0, 2)),
           "float": tuple(n / 10 for n in tenths),
           "float32": tuple(interp.round_fraction(Fraction(n, 10), "float32") for n in tenths)}
    combos = [interp._shell([interp._ladder(lad, t) for _p, t in names], limit)]
    if task.get("requires"):
        more = _stated_ladders(task, lad)
        combos += [interp._shell([_stated_column(lad, t, lengths) for _p, t in names],
                                 interp.MAX_POINTS if i == 0 else interp.MAX_POINTS // len(more))
                   for i, (lad, lengths) in enumerate(more)]
    seen = set()
    for combo in (c for shell in combos for c in shell):
        if repr(combo) not in seen:
            seen.add(repr(combo))
            yield dict(zip((p for p, _t in names), combo))


def _stated_ladders(task: dict, lad: dict) -> list[tuple[dict, list[int]]]:
    """(ladders, sequence lengths) for inputs a `requires` may admit where it excludes the usual ones, from the numbers it
    and the spec functions state: floats inside each gap between two of those numbers and past the last, at both signs
    (`abs(x) <= k`), the ints beside each, and each as a length. First every gap in one ladder, for parameters with bounds
    of their own; then each gap alone, for a sequence whose elements must all lie in one."""
    ints, marks, gaps = _gaps([task["requires"], task.get("spec_funs", [])])
    # 97ths, since a tenth of a gap between round numbers is round itself (170 between 100 and 200) and exact at both sizes
    inside = [[a + (b - a) * Fraction(n, 97) for n in (68, 29, 10, 87, 19)] for a, b in gaps]
    out = []
    half = len(inside) // 2                                     # those above zero, then those below
    mixed = [p for side in (inside[:half], inside[half:]) for at in zip(*side) for p in at]
    for points in [mixed + [sign * m for m in marks for sign in (1, -1)], *inside]:
        sizes = {}
        for fmt in ("float", "float32"):
            rounded = []
            for q in points:
                with contextlib.suppress(OverflowError):        # a number stated past the largest finite value
                    rounded.append(interp.round_fraction(q, fmt))
            sizes[fmt] = tuple(interp._dedup(rounded)) or lad[fmt]
        out.append(({**lad, **sizes, "int": tuple(interp._dedup([*lad["int"], *interp._around(ints)]))},
                    sorted({n for v in ints for n in (v, v + 1) if 0 < n <= 128})))
    return out


def _gaps(stated) -> tuple[list, list, list]:
    """(the ints stated, the size of every number stated and 0, the gaps between two of them and past the last, at both
    signs)."""
    ints = interp._dedup(interp.literals(stated))
    marks = sorted({Fraction(0), *(abs(Fraction(v)) for v in ints + interp.rat_literals(stated))})
    return ints, marks, [(sign * a, sign * b) for sign in (1, -1)
                         for a, b in zip(marks, marks[1:] + [marks[-1] + max(1, marks[-1])])]


def _drawn_inputs(task: dict, names: list, tries: int = interp.MAX_POINTS):
    """More inputs the `requires` admits, each parameter drawn on its own (the same ones every time): a float inside a gap
    between two numbers the task states, or of any exponent its size has, or one of its ends (the largest finite value, the
    smallest normal one, the subnormals); a sequence of them, in one gap or in any. For a check that is about to abstain,
    so that what is missing is not the input."""
    rng = random.Random(0)
    ints, marks, gaps = _gaps(task)
    lad, funs = interp.ladders(task), interp.funs_of(task, task["body"])
    lengths = sorted({0, 1, 2, 3, 4, *(n for v in ints for n in (v, v + 1) if 0 < n <= 128)})

    def number(ty, gap):
        low, high = gap or rng.choice(gaps)
        q = low + (high - low) * Fraction(rng.random())
        if ty == "int":
            return rng.choice([round(q), rng.choice(lad["int"])])
        _p, emin, emax = interp.FLOAT_FORMATS[ty]
        kind = rng.random()
        if kind < 0.1:
            q = rng.choice([1, -1]) * (1 + Fraction(rng.random())) * Fraction(2) ** rng.randint(emin - _p, emax - 1)
        elif kind < 0.2:
            q = rng.choice([1, -1]) * rng.choice([*marks, Fraction(interp._largest(ty)), Fraction(2) ** emin,
                                                  Fraction(2) ** emin - Fraction(2) ** (emin - _p + 1), Fraction(2) ** (emin - _p + 1)])
        return interp.round_fraction(q, ty)

    def value(ty, gap=None):
        if ty in ("int", *check_wf.FLOATS):
            return number(ty, gap)
        if check_wf._is_seq(ty):
            gap = gap or rng.choice([None, *gaps])
            return tuple(value(check_wf._elem(ty), gap) for _ in range(rng.choice(lengths)))
        if isinstance(ty, dict) and "pair" in ty:
            return interp.Pair(*(value(t, gap) for t in ty["pair"]))
        if isinstance(ty, dict) and "tuple" in ty:
            return interp.Tup(tuple(value(t, gap) for t in ty["tuple"]))
        return rng.choice(interp._ladder(lad, ty))
    seen = set()
    for _ in range(tries):
        try:
            env = {p: value(t) for p, t in names}
            if repr(env) in seen or not all(interp.ev(c, dict(env), funs, interp.St()) for c in task.get("requires", [])):
                continue
            seen.add(repr(env))
            yield env
        except (OverflowError, interp.Undef, interp.Budget, RecursionError, ZeroDivisionError):
            continue


def _edge_inputs(task: dict, names: list, envs: list, edges: int = 60):
    """Where the answer is not a float (a comparison, a count): the two neighbouring values of a float parameter between
    which it changes, found by halving between two of `envs` with different answers. An operation whose rounding shows
    only as a comparison that turns out otherwise shows there, and hardly ever at a value drawn at random."""
    if '"float' in json.dumps(task["returns"][0]["type"]):
        return
    sizes = {p: t for p, t in names if t in check_wf.FLOATS}

    def answer(env):
        try:
            got, refusal = _interp_result(task, env)
            return None if refusal else repr(got)
        except (interp.Undef, interp.Budget, RecursionError, ZeroDivisionError):
            return None

    def place(v, ty) -> int:                                    # the number of a float in the order of its size's values
        i = int.from_bytes(struct.pack(">f" if ty == "float32" else ">d", abs(v)), "big")
        return -i if v < 0 else i

    def at(i, ty):
        v = struct.unpack(">f" if ty == "float32" else ">d", abs(i).to_bytes(4 if ty == "float32" else 8, "big"))[0]
        return interp.round_fraction(Fraction(-v if i < 0 else v), ty)
    found = 0
    for a, b in zip(envs, envs[1:]):
        if found >= edges:
            return
        for p, ty in sizes.items():
            here, there = answer(a), answer({**a, p: b[p]})
            if None in (here, there) or here == there:
                continue
            low, high = place(a[p], ty), place(b[p], ty)
            while abs(high - low) > 1:
                mid = (low + high) // 2
                got = answer({**a, p: at(mid, ty)})
                if got is None:
                    break
                low, high = (mid, high) if got == here else (low, mid)
            found += 1
            yield {**a, p: at(low, ty)}
            yield {**a, p: at(high, ty)}


def _stated_column(lad: dict, ty, lengths: list[int]) -> list:
    """The ladder of one parameter: for a sequence, first those of the stated lengths, its elements' ladder repeated."""
    col = list(interp._ladder(lad, ty))
    if check_wf._is_seq(ty):
        alpha = interp._ladder(lad, check_wf._elem(ty))[:5]
        col = [tuple(alpha[(k + i) % len(alpha)] for i in range(n)) for k in range(2) for n in lengths] + col
    return col


DRAWN = 300                # more inputs, compared before a check abstains (`_drawn_inputs`)
MAX_VERSIONS = 60         # operations tried one at a time; past it nothing is agreed
_VERSIONS_SECONDS = 30     # for all versions of one task together; one not reached by then is not told apart

_TOLD = """
import time as _t_time
_t_lines = [compile(a, 'compared', 'exec') for a in _t_lines]
_t_end = None

def _t_run(line):
    try:
        exec(line, dict(globals()))
    except (RecursionError, MemoryError):
        return None                     # says nothing of a value
    except Exception:
        return False
    return True

def _t_ready():
    global _t_end
    _t_lines[:] = [a for a in _t_lines if _t_run(a)]
    _t_end = _t_time.monotonic() + %d

def _t_told(numbers):
    global _t_wide
    _t_wide = frozenset(numbers)
    for i, a in enumerate(_t_lines):
        if _t_time.monotonic() > _t_end:
            raise TimeoutError
        if _t_run(a) is False:
            _t_lines.insert(0, _t_lines.pop(i))      # what told one operation is tried first on the next
            return True
    return False
"""


def _sizes_not_told_apart(task: dict, fn: str, tests: list[str], asserts: list[str], per_test: int) -> str | None:
    """None where, for each float32 operation the task's body can reach, one of `asserts` fails when that operation alone
    keeps its binary64 result, and one fails when all do; else what was not told apart, in words. `requires` keeps its
    real sizes throughout. This is mutation adequacy (DeMillo, Lipton and Sayward 1978) for one kind of mutant. A mutant
    that survives may be an equivalent one (`x * float32(2)` is exact at both sizes); the two are not told apart here."""
    if '"float32' not in json.dumps(task):
        return None
    import py_sandbox
    ops: list = []
    try:
        text, _name = translate(task, tests, fn, versions=ops)
    except Unsupported as why:                                  # the function compared is not this translation's
        return f"the versions of its float32 operations cannot be written ({why})"
    if not ops:
        return None
    if len(ops) > MAX_VERSIONS:
        return f"it has {len(ops)} float32 operations, and at most {MAX_VERSIONS} are tried one at a time"
    versions = [([k], words) for k, words in ops]
    if len(ops) > 1:
        versions.append(([k for k, _words in ops], "all of them together"))
    # the last asserts first: the usual inputs, which come first in `asserts`, are the small round numbers
    text += _REFUSES + f"\n_t_lines = {asserts[::-1]!r}\n" + _TOLD % _VERSIONS_SECONDS
    r = py_sandbox.run_tests(text, ["_t_ready()"] + [f"assert _t_told({numbers!r})" for numbers, _words in versions],
                             per_test=4 * per_test)
    verdicts = (r.get("verdicts") or [])[1:] or ["timeout"] * len(versions)
    left = [(words, v) for (_numbers, words), v in zip(versions, verdicts) if v != "pass"]
    if not left:
        return None
    words, v = min(left, key=lambda x: x[1] != "fail")          # one that ran to its end, if there is one
    return (f"no input told the sizes apart: the {len(asserts)} compared "
            + (f"give the same answers with {words} done in binary64" if v == "fail"
               else f"did not all end in time with {words} done in binary64")
            + (f" (and {len(left) - 1} more of its {len(versions)} versions were not told apart)" if len(left) > 1 else ""))


def _t_same(a, b) -> bool:
    """`a == b` and the same type at every level: Python's `==` calls 1, True and 1.0 equal, a set and a frozenset, a dict
    and an OrderedDict or defaultdict, a str and a subclass of it, a tuple and a namedtuple, and a function that answers
    the one where the proved program answers the other has not answered as the program does. The type of each part of
    `b`, the reference, is the one the tests write it in (`_form` decides list or tuple, a set or the `{}` written for
    an empty one); only the order of a set's elements and a dict's keys is free."""
    if type(a) is not type(b):
        return False
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(_t_same(x, y) for x, y in zip(a, b))
    if isinstance(a, (set, frozenset)):
        return len(a) == len(b) and all(any(_t_same(x, y) for y in b) for x in a)
    if isinstance(a, dict):
        return len(a) == len(b) and all(any(_t_same(k, j) and _t_same(v, w) for j, w in b.items()) for k, v in a.items())
    return a == b


def _strict_example(line: str) -> str:
    """`assert f(x) == v` as `assert _t_same(f(x), v)`; any other line as it was written."""
    import ast
    try:
        node = ast.parse(line).body[0]
        t = node.test
        if (isinstance(node, ast.Assert) and isinstance(t, ast.Compare) and len(t.ops) == 1 and isinstance(t.ops[0], ast.Eq)
                and isinstance(t.left, ast.Call)):
            return f"assert _t_same({ast.unparse(t.left)}, {ast.unparse(t.comparators[0])})"
    except (SyntaxError, IndexError):
        pass
    return line


_REFUSES = "\n\n" + inspect.getsource(_t_same) + """
def _t_call_heap(f, args, idx):
    out = f(*args)
    return out, [args[i] for i in idx]

def _t_refuses(f, *args):
    try:
        f(*args)
    except ValueError:
        return True
    return False
"""


def check(task: dict, src: str, fn: str, tests: list[str] | None = None, n: int = 200,
          per_test: int = 3, outside: int = 50) -> dict:
    """Run the translation beside the interpreter, in the sandbox (t/py_sandbox.py), on the question's own tests,
    on up to `n` inputs from the interpreter's own domain that the program's `requires` admits, for a task with a float
    also on inputs that tell its two sizes apart (`_rounding_inputs`), and on up to
    `outside` that it excludes, which the Python must refuse with a ValueError. Where every input passes and one
    of its float32 operations could be done in binary64 with none of them failing, that is said (`abstained`) and
    nothing is agreed (`_sizes_not_told_apart`).
    {"agrees": bool, "inputs": N, "refused": M, "why"?, "first"?: the first assertion that did not pass}."""
    import py_sandbox
    try:
        ins, out = _boundary_kinds(task, tests or [])
    except Uncarried as why:                                    # nothing was written, so nothing is claimed
        return {"agrees": False, "abstained": True, "inputs": 0, "why": f"the comparison with your function cannot carry {why}"}
    names = [(p["name"], p["type"]) for p in task["params"]]
    asserts, strict, refusals = [], [], []         # `asserts` as they read (`==`); `strict` is what runs (`_t_same`)
    def one(env: dict) -> None:
        heap: dict = {}
        try:
            got, refusal = _interp_result(task, env, heap)
        except (interp.Undef, interp.Budget, RecursionError, ZeroDivisionError):
            return
        if refusal and len(refusals) < outside:
            try:
                refusals.append(f"assert _t_refuses({fn}, *{[_t_value_to_py(env[p], k, True) for (p, _t), k in zip(names, ins)]!r})")
            except (ValueError, TypeError, OverflowError):
                pass
        if refusal or got is None:
            return
        try:
            args = [_t_value_to_py(env[p], k, True) for (p, _t), k in zip(names, ins)]
            checked = typed_values.runtime_value(got, task["returns"][0]["type"], typed_values.datatypes_of(task))
            want = _t_value_to_py(checked, out, True)
        except (ValueError, TypeError, OverflowError, typed_values.Unreadable):
            return                                            # not a value a Python caller could pass (a bad code point)
        mods = interp.heap_mods(task)
        if mods:
            # SPEC.md "Heap (v1)": the call's result and each modified list's contents afterwards
            idx = [i for i, (p, _t) in enumerate(names) if p in mods]
            finals = [_t_value_to_py(heap[names[i][0]], "array", True) for i in idx]
            asserts.append(f"assert _t_call_heap({fn}, {args!r}, {idx!r}) == ({want!r}, {finals!r})")
            strict.append(f"assert _t_same(_t_call_heap({fn}, {args!r}, {idx!r}), ({want!r}, {finals!r}))")
            return
        asserts.append(f"assert {fn}(*{args!r}) == {want!r}")
        strict.append(f"assert _t_same({fn}(*{args!r}), {want!r})")

    for env in interp.domain(task, names, interp.MAX_POINTS):
        if len(asserts) >= n:
            break
        one(env)
    before = len(asserts)
    for env in _rounding_inputs(task, names):
        if len(asserts) - before >= 60:
            break
        one(env)
    if any(k.startswith("form:") for k in ins):
        # A tuple's, a map's or a datatype's own domain is a few dozen values of 0, 1 and -1 (interp._ladder caps a
        # product at PAIR_SHELL), so a function that differs where a component is 2, or a string is two long, would not
        # be met. The tests' own inputs, and each with one part replaced, are compared as well.
        for env in _example_inputs(task, tests or [], ins):
            one(env)
    if not asserts and any(k.startswith("form:") for k in ins + [out]):
        # the tests alone say nothing about a function that is the person's own: with no input of the program's domain
        # written as the function's Python values there is nothing to compare, and "agrees" would be a claim from nothing
        return {"agrees": False, "abstained": True, "inputs": 0,
                "why": "no input of the program's domain could be written as the values your function takes"}
    # The person's own examples are run in their written forms: `assert f(x) == v` runs as `assert _t_same(f(x), v)`, so
    # a function that passes its own example only because 1 == True (or 1 == 1.0, or a list for a tuple's subclass)
    # does not count as agreeing.
    own = [t.strip() for t in tests or [] if t.strip()]
    asserts += own
    strict += [_strict_example(t) for t in own]
    if not asserts:
        return {"agrees": False, "inputs": 0, "why": "no input to check on"}
    # a real is written as Fraction(1, 2): the name is the assertion's own, and not given to the function (each
    # assertion runs in a copy of its names), where it would hide a hand-back that does not load it
    named = "from fractions import Fraction; " if '"real"' in json.dumps(task) else ""
    strict, refusals = ([named + a for a in x] for x in (strict, refusals))
    def compare(lines: list) -> tuple[dict, bool, str | None]:
        r = py_sandbox.run_tests(src + _REFUSES, lines, per_test=per_test)
        ok = r.get("status") == "ran" and bool(r.get("all_pass"))
        return r, ok, _sizes_not_told_apart(task, fn, tests or [], strict, per_test) if ok else None
    shown = asserts + refusals
    r, ok, untold = compare(strict + refusals)
    if untold and untold.startswith("no input"):                # before that is said, more inputs than the first ones
        before = len(asserts)
        drawn = list(itertools.islice(_drawn_inputs(task, names), DRAWN))
        for env in itertools.chain(drawn, _edge_inputs(task, names, drawn)):
            one(env)
        if len(asserts) > before:
            shown = asserts[before:]
            strict[before:] = [named + a for a in strict[before:]]
            r, ok, untold = compare(strict[before:])
    if untold:
        return {"agrees": False, "abstained": True, "inputs": len(asserts), "refused": len(refusals), "why": untold}
    if ok:
        return {"agrees": True, "inputs": len(asserts), "refused": len(refusals)}
    first = next((a for a, v in zip(shown, r.get("verdicts") or []) if v != "pass"), None)
    return {"agrees": False, "inputs": len(asserts), "refused": len(refusals), "why": json.dumps(r)[:300],
            **({"first": first} if first else {})}
