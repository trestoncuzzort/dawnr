"""Read a Rust file far enough to pose one free function, without a compiler.

`dawnr verify FILE.rs` needs, before anything runs, the function's name, its parameters and their types, what it
returns, its doc comment and its text. This scanner finds them. It follows the Rust Reference's lexical rules
(doc.rust-lang.org/reference/tokens.html) for everything that can hide the word `fn`: line comments, nested block
comments, strings, byte and C strings, raw strings with any number of `#`, and character literals told apart from
lifetimes. Function items follow doc.rust-lang.org/reference/items/functions.html.

A misread cannot produce a false result. The caller written from what is read here (t/rust_harness.py) is compiled
against the real signature, so a type read wrongly is a compile error, never a wrong answer.

Only some types are carried (see READ). Everything else is refused by name, with a short fixed `reason` that a count
over many files can add up (t/verify_rs_census.py)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

INTS = ("i8", "i16", "i32", "i64", "i128", "isize", "u8", "u16", "u32", "u64", "u128", "usize")
FLOATS = ("f16", "f32", "f64", "f128")
READ = "integers, bool, String and &str, Vec and slices of them, tuples"
I64 = {"k": "int", "name": "i64"}


class Refused(Exception):
    """A function that is not posed. str() is the sentence for the person; `reason` is a short fixed label."""

    def __init__(self, message: str, reason: str):
        super().__init__(message)
        self.reason = reason


# ---------------------------------------------------------------- tokens

@dataclass(frozen=True)
class Tok:
    kind: str       # "id", "life", "char", "str", "num", "punct", "doc"
    text: str
    start: int
    end: int


_IDENT = re.compile(r"[^\W\d]\w*")
_NUM = re.compile(r"(?:0x[0-9a-fA-F_]+|0o[0-7_]+|0b[01_]+|[0-9][0-9_]*(?:\.[0-9][0-9_]*)?(?:[eE][+-]?[0-9_]+)?)\w*")
_RAW = re.compile(r'(?:br|cr|r)(#*)"')
_PUNCT = ("...", "..=", "::", "->", "=>", "==", "!=", "<=", ">=", "..")
_OPEN, _CLOSE = "([{", ")]}"


def _norm(source: str) -> str:
    """The text the scanner reads: no byte-order mark, and Unix line endings."""
    return source.lstrip("﻿").replace("\r\n", "\n")


def tokenize(src: str) -> list[Tok]:
    """Tokens of a Rust file. Comments are dropped, except outer doc comments (`///`, `/** */`), kept as "doc"."""
    toks: list[Tok] = []
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        if c.isspace():
            i += 1
            continue
        if src.startswith("//", i):
            j = src.find("\n", i)
            j = n if j < 0 else j
            if src.startswith("///", i) and not src.startswith("////", i):
                toks.append(Tok("doc", src[i + 3:j], i, j))
            i = j
            continue
        if src.startswith("/*", i):
            depth, j = 1, i + 2
            while j < n and depth:
                if src.startswith("/*", j):
                    depth, j = depth + 1, j + 2
                elif src.startswith("*/", j):
                    depth, j = depth - 1, j + 2
                else:
                    j += 1
            if src.startswith("/**", i) and not src.startswith("/***", i) and not src.startswith("/**/", i):
                toks.append(Tok("doc", src[i + 3:j - 2], i, j))
            i = j
            continue
        m = _RAW.match(src, i)
        if m:
            close = '"' + m.group(1)
            j = src.find(close, m.end())
            j = n if j < 0 else j + len(close)
            toks.append(Tok("str", src[i:j], i, j))
            i = j
            continue
        if c == '"' or (c in "bc" and src.startswith('"', i + 1)):
            j = i + (1 if c == '"' else 2)
            while j < n and src[j] != '"':
                j += 2 if src[j] == "\\" else 1
            j = min(j + 1, n)
            toks.append(Tok("str", src[i:j], i, j))
            i = j
            continue
        if c == "'" or (c == "b" and src.startswith("'", i + 1)):
            k = i + (1 if c == "'" else 2)
            if k < n and src[k] == "\\":
                j = src.find("'", k + 2)
                j = n if j < 0 else j + 1
                toks.append(Tok("char", src[i:j], i, j))
                i = j
                continue
            if k + 1 < n and src[k + 1] == "'" and src[k] != "\n":
                toks.append(Tok("char", src[i:k + 2], i, k + 2))
                i = k + 2
                continue
            m = _IDENT.match(src, k)
            if c == "'" and m:
                toks.append(Tok("life", src[i:m.end()], i, m.end()))
                i = m.end()
                continue
        if c.isdigit():
            m = _NUM.match(src, i)
            toks.append(Tok("num", m.group(0), i, m.end()))
            i = m.end()
            continue
        if src.startswith("r#", i) and _IDENT.match(src, i + 2):
            m = _IDENT.match(src, i + 2)
            toks.append(Tok("id", m.group(0), i, m.end()))
            i = m.end()
            continue
        m = _IDENT.match(src, i)
        if m:
            toks.append(Tok("id", m.group(0), i, m.end()))
            i = m.end()
            continue
        p = next((p for p in _PUNCT if src.startswith(p, i)), c)
        toks.append(Tok("punct", p, i, i + len(p)))
        i += len(p)
    return toks


def _group_end(toks: list[Tok], i: int) -> int:
    """Index just past the bracket group that opens at toks[i]."""
    depth = 0
    for j in range(i, len(toks)):
        t = toks[j]
        if t.kind == "punct":
            if t.text in _OPEN:
                depth += 1
            elif t.text in _CLOSE:
                depth -= 1
                if depth <= 0:
                    return j + 1
    return len(toks)


# ---------------------------------------------------------------- items

_QUALS = {"const", "async", "unsafe", "safe", "extern", "default"}
_BLOCK_ITEMS = {"impl", "trait", "mod", "struct", "enum", "union", "macro_rules", "auto", "{"}


@dataclass
class _Fn:
    name: str
    public: bool
    quals: list[str]
    docs: list[str]
    first: int              # token index of the item's first token after its doc comment
    at: int                 # token index of `fn`
    end: int                # token index just past the item
    calls: list[str] = field(default_factory=list)


def _skip_item(toks: list[Tok], k: int) -> int:
    """Index just past the item (not a function) whose first keyword is toks[k]."""
    n = len(toks)
    kw = toks[k].text if k < n else ""
    braces_end = kw in _BLOCK_ITEMS or (k + 1 < n and toks[k + 1].text == "!")
    m = k
    while m < n:
        t = toks[m]
        if t.kind == "punct":
            if t.text == ";":
                return m + 1
            if t.text in "([":
                m = _group_end(toks, m)
                continue
            if t.text == "{":
                e = _group_end(toks, m)
                if braces_end:
                    return e
                m = e
                continue
            if t.text in _CLOSE:
                return m + 1
        m += 1
    return n


def _fn_end(toks: list[Tok], k: int) -> int:
    """Index just past the function whose `fn` is toks[k]: its body, or the `;` of a declaration."""
    n, angle, m = len(toks), 0, k + 2
    while m < n:
        t = toks[m]
        if t.kind == "punct":
            if t.text == "<":
                angle += 1
            elif t.text == ">":
                angle = max(0, angle - 1)
            elif t.text in "([":
                m = _group_end(toks, m)
                continue
            elif t.text == "{" and angle == 0:
                return _group_end(toks, m)
            elif t.text == ";" and angle == 0:
                return m + 1
        m += 1
    return n


def _attribute(toks: list[Tok]) -> str:
    return "".join(t.text for t in toks)


def _scan(src: str) -> tuple[list[Tok], list[_Fn], set[str]]:
    """The file's tokens, its free functions outside tests (in file order), and the names of methods."""
    toks = tokenize(src)
    funcs: list[_Fn] = []
    methods: set[str] = set()
    n, i = len(toks), 0
    docs: list[str] = []
    attrs: list[str] = []
    first = None
    while i < n:
        t = toks[i]
        if t.kind == "doc":
            docs.append(t.text)
            i += 1
            continue
        if t.text == "#" and i + 1 < n and toks[i + 1].text == "!":
            i = _group_end(toks, i + 2) if i + 2 < n and toks[i + 2].text == "[" else i + 2
            continue
        if t.text == "#" and i + 1 < n and toks[i + 1].text == "[":
            end = _group_end(toks, i + 1)
            attrs.append(_attribute(toks[i + 2:end - 1]))
            first = i if first is None else first
            i = end
            continue
        start = i if first is None else first
        j, public = i, False
        if toks[j].text == "pub":
            public, j = True, j + 1
            if j < n and toks[j].text == "(":
                j = _group_end(toks, j)
        k, quals = j, []
        while k < n and (toks[k].text in _QUALS and toks[k].kind == "id"
                         or (toks[k].kind == "str" and quals and quals[-1] == "extern")):
            quals.append(toks[k].text)
            k += 1
        test = any(a in ("test", "cfg(test)") for a in attrs)
        if k + 1 < n and toks[k].text == "fn" and toks[k + 1].kind == "id":
            end = _fn_end(toks, k)
            if not test:
                funcs.append(_Fn(toks[k + 1].text, public, quals, docs, start, k, end))
        else:
            end = _skip_item(toks, k)
            if k < n and toks[k].text in ("impl", "trait"):
                depth = 0
                for m in range(k, end):
                    if toks[m].kind == "punct" and toks[m].text in _OPEN:
                        depth += 1
                    elif toks[m].kind == "punct" and toks[m].text in _CLOSE:
                        depth -= 1
                    elif depth == 1 and toks[m].text == "fn" and m + 1 < end and toks[m + 1].kind == "id":
                        methods.add(toks[m + 1].text)
        i = max(end, i + 1)
        docs, attrs, first = [], [], None
    names = {f.name for f in funcs}
    for f in funcs:
        body = _body_start(toks, f)
        calls = []
        for m in range(body, f.end):
            t = toks[m]
            if (t.kind == "id" and t.text in names and t.text != f.name and t.text not in calls
                    and not (m > 0 and toks[m - 1].text == ".")
                    and not (m + 1 < len(toks) and toks[m + 1].text == "!")):
                calls.append(t.text)
        f.calls = calls
    return toks, funcs, methods


def _body_start(toks: list[Tok], f: _Fn) -> int:
    """Token index of the `{` that opens the function's body (its end when it has none)."""
    angle, m = 0, f.at + 2
    while m < f.end:
        t = toks[m]
        if t.kind == "punct":
            if t.text == "<":
                angle += 1
            elif t.text == ">":
                angle = max(0, angle - 1)
            elif t.text in "([":
                m = _group_end(toks, m)
                continue
            elif t.text == "{" and angle == 0:
                return m
        m += 1
    return f.end


def _doc(docs: list[str]) -> str:
    lines = []
    for d in docs:
        for line in d.split("\n"):
            line = line.strip()
            lines.append(line[1:].strip() if line.startswith("*") else line)
    return "\n".join(lines).strip()


def _text(src: str, toks: list[Tok], a: int, b: int) -> str:
    return src[toks[a].start:toks[b - 1].end] if b > a else ""


def functions(source: str) -> list[dict]:
    """The file's free functions outside tests, in file order: name, whether public, the item without its doc comment,
    its doc comment, and the names of the file's other functions it calls."""
    src = _norm(source)
    toks, funcs, _ = _scan(src)
    return [{"name": f.name, "public": f.public, "text": _text(src, toks, f.first, f.end), "doc": _doc(f.docs),
             "calls": list(f.calls)} for f in funcs]


# ---------------------------------------------------------------- types

class _No(Exception):
    """A type that is not carried; `what` says which rule refused it."""

    def __init__(self, what: str):
        super().__init__(what)
        self.what = what


_PATHS = {"String": {(), ("std", "string"), ("alloc", "string")},
          "Vec": {(), ("std", "vec"), ("alloc", "vec")},
          "Option": {(), ("std", "option"), ("core", "option")},
          "Result": {(), ("std", "result"), ("core", "result")}}


class _Types:
    """A small reader of one type's tokens. `where` is "param" (a reference only at the top) or "return" (references
    are dropped wherever they are); `generics` are the type parameters, each posed as i64."""

    def __init__(self, toks: list[Tok], where: str, generics: list[str]):
        self.toks, self.where, self.generics, self.pos = toks, where, generics, 0

    def peek(self, k: int = 0) -> str:
        return self.toks[self.pos + k].text if self.pos + k < len(self.toks) else ""

    def take(self) -> str:
        t = self.peek()
        self.pos += 1
        return t

    def expect(self, text: str) -> None:
        if self.take() != text:
            raise _No("type")

    def done(self) -> None:
        if self.pos != len(self.toks):
            raise _No("type")

    def top(self) -> tuple[dict, str]:
        """The whole type of a parameter, and how it is passed: "value", "ref" or "mut"."""
        by = "value"
        if self.peek() == "&":
            self.take()
            if self.pos < len(self.toks) and self.toks[self.pos].kind == "life":
                self.take()
            by = "mut" if self.peek() == "mut" else "ref"
            if by == "mut":
                self.take()
            ty = self.behind_reference()
        else:
            ty = self.one()
        self.done()
        return ty, by

    def unit(self) -> bool:
        if self.peek() == "(" and self.peek(1) == ")":
            self.pos += 2
            return True
        return False

    def returned(self) -> dict:
        """The whole type a function returns: `()`, a Result (only here, and its error type is not read), or a
        type `one` reads."""
        if self.unit():
            self.done()
            return {"k": "unit"}
        start = self.pos
        if self.peek() == "::" or self.toks[self.pos].kind == "id":
            path = self.path()
            if path[-1] == "Result" and tuple(path[:-1]) in _PATHS["Result"]:
                self.expect("<")
                value = {"k": "unit"} if self.unit() else self.one()
                self.expect(",")
                depth = 1
                while depth and self.pos < len(self.toks):
                    depth += {"<": 1, ">": -1}.get(self.take(), 0)
                if depth:
                    raise _No("type")
                self.done()
                return {"k": "result", "of": value}
        self.pos = start
        ty = self.one()
        self.done()
        return ty

    def behind_reference(self) -> dict:
        if self.peek() == "str":
            self.take()
            return {"k": "str"}
        if self.peek() == "[":
            return self.brackets()
        return self.one()

    def brackets(self) -> dict:
        self.expect("[")
        of = self.one()
        if self.peek() == ";":
            raise _No("array")
        self.expect("]")
        return {"k": "seq", "of": of}

    def path(self) -> list[str]:
        if self.peek() == "::":
            self.take()
        parts = [self.take()]
        while self.peek() == "::" and self.peek(1) != "<":
            self.take()
            parts.append(self.take())
        return parts

    def one(self) -> dict:
        """One type below the top of a parameter's type, or anywhere in a returned type. A reference here is refused
        in a parameter and dropped in a return; `()` and Result are read only by `returned`."""
        t = self.peek()
        if t == "&":
            if self.where == "param":
                raise _No("ref")
            self.take()
            if self.pos < len(self.toks) and self.toks[self.pos].kind == "life":
                self.take()
            if self.peek() == "mut":
                self.take()
            return self.behind_reference()
        if t == "(":
            self.take()
            parts, trailing = [], False
            while self.peek() != ")":
                if not self.peek():
                    raise _No("type")
                parts.append(self.one())
                trailing = self.peek() == ","
                if trailing:
                    self.take()
                elif self.peek() != ")":
                    raise _No("type")
            self.take()
            if not parts or not 1 <= len(parts) <= 6:
                raise _No("type")
            if len(parts) == 1 and not trailing:
                return parts[0]
            return {"k": "tuple", "of": parts}
        if t == "[":
            self.take()
            self.one()
            raise _No("array" if self.peek() == ";" else "type")
        if not t or not (t == "::" or self.toks[self.pos].kind == "id"):
            raise _No("type")
        path = self.path()
        name, prefix = path[-1], tuple(path[:-1])
        if name in FLOATS and not prefix:
            raise _No("float")
        if name in INTS and not prefix:
            return {"k": "int", "name": name}
        if name == "bool" and not prefix:
            return {"k": "bool"}
        if name in self.generics and not prefix:
            return dict(I64)
        if name not in _PATHS or prefix not in _PATHS[name]:
            raise _No("type")
        if name == "String":
            return {"k": "str"}
        if name == "Result":
            raise _No("type")
        self.expect("<")
        of = self.one()
        self.expect(">")
        if name == "Vec":
            return {"k": "seq", "of": of}
        if self.where == "param":
            raise _No("option")
        if of["k"] == "option":
            raise _No("option inside option")
        return {"k": "option", "of": of}


def kind_of(ty: dict) -> str:
    """The kind verify_py draws inputs for: "int", "bool", "str", "list[int]", "tuple[int, bool]"."""
    k = ty["k"]
    if k in ("int", "bool", "str"):
        return k
    if k == "seq":
        return f"list[{kind_of(ty['of'])}]"
    if k == "tuple":
        return "tuple[" + ", ".join(kind_of(p) for p in ty["of"]) + "]"
    if k in ("option", "result"):
        return kind_of(ty["of"])
    return "None"


def owned(ty: dict) -> str:
    """The owned Rust type, as text with full paths."""
    k = ty["k"]
    if k == "int":
        return ty["name"]
    if k == "bool":
        return "bool"
    if k == "str":
        return "::std::string::String"
    if k == "seq":
        return f"::std::vec::Vec<{owned(ty['of'])}>"
    if k == "tuple":
        parts = [owned(p) for p in ty["of"]]
        return "(" + ", ".join(parts) + ("," if len(parts) == 1 else "") + ")"
    if k == "option":
        return f"::std::option::Option<{owned(ty['of'])}>"
    return "()"


def _written(src: str, toks: list[Tok]) -> str:
    return re.sub(r"\s+", " ", src[toks[0].start:toks[-1].end]) if toks else ""


def _split(toks: list[Tok], sep: str = ",") -> list[list[Tok]]:
    """Split at `sep` outside brackets and angle brackets."""
    parts, cur, depth = [], [], 0
    for t in toks:
        if t.kind == "punct" and t.text in "([{<":
            depth += 1
        elif t.kind == "punct" and t.text in ")]}>":
            depth -= 1
        if t.text == sep and depth == 0 and t.kind == "punct":
            parts.append(cur)
            cur = []
        else:
            cur.append(t)
    if cur:
        parts.append(cur)
    return parts


def _param_refusal(name: str, written: str, what: str) -> Refused:
    plain = written.lstrip("&").strip()
    if what == "float":
        verb = "is" if plain in FLOATS else "holds"
        return Refused(f"`{name}: {written}` {verb} a float; floats are not read yet", "float")
    if what == "ref":
        return Refused(f"`{name}: {written}` holds a reference inside a collection; that is not carried yet",
                       "reference inside a collection")
    if what == "option":
        if plain.startswith(("Option<", "std::option::Option<", "core::option::Option<")):
            return Refused(f"`{name}: {written}` is an optional argument; those are not posed yet", "optional argument")
        return Refused(f"`{name}: {written}` holds an Option; those are not posed yet", "optional argument")
    if what == "array":
        verb = "is" if plain.startswith("[") else "holds"
        return Refused(f"`{name}: {written}` {verb} a fixed-size array; arrays are not posed yet", "fixed-size array")
    return Refused(f"`{name}: {written}` is not a type this reads ({READ})", "type not read")


def _return_refusal(fn: str, written: str, what: str) -> Refused:
    if what == "float":
        verb = ", a float;" if written.lstrip("&").strip() in FLOATS else ", which holds a float;"
        return Refused(f"`{fn}` returns `{written}`{verb} floats are not read yet", "float")
    if what == "option inside option":
        return Refused(f"`{fn}` returns `{written}`: an Option inside an Option cannot cross", "option inside option")
    if what == "array":
        return Refused(f"`{fn}` returns `{written}`, a fixed-size array; arrays are not posed yet", "fixed-size array")
    return Refused(f"`{fn}` returns `{written}`, which is not a type this reads ({READ}, an Option of them, "
                   f"or a Result as the whole return)", "type not read")


def _names(names: list[str]) -> str:
    quoted = [f"`{n}`" for n in names]
    return quoted[0] if len(quoted) == 1 else ", ".join(quoted[:-1]) + " and " + quoted[-1]


# ---------------------------------------------------------------- one function

def _choose(funcs: list[_Fn], methods: set[str], fn: str | None) -> _Fn:
    if fn is not None:
        for f in funcs:
            if f.name == fn:
                return f
        if fn in methods:
            raise Refused(f"`{fn}` is a method; only free functions are read", "method")
        raise Refused(f"the file has no free function `{fn}`", "no free function")
    cands = [f for f in funcs if f.name != "main"]
    if not cands:
        raise Refused("the file has no free function", "no free function")
    public = [f for f in cands if f.public]
    if len(public) == 1:
        return public[0]
    pool = public or cands
    called = {c for f in cands for c in f.calls}
    uncalled = [f for f in pool if f.name not in called]
    if len(uncalled) == 1:
        return uncalled[0]
    names = ", ".join(f.name for f in (uncalled or pool))
    raise Refused(f"the file has more than one function; say which with --fn ({names})", "more than one function")


def _generics(toks: list[Tok], f: _Fn) -> tuple[list[str], int]:
    """The type parameters' names, and the token index after the generics."""
    m = f.at + 2
    if m >= len(toks) or toks[m].text != "<":
        return [], m
    depth, j = 0, m
    while j < f.end:
        t = toks[j].text
        depth += {"<": 1, ">": -1}.get(t, 0) if toks[j].kind == "punct" else 0
        j += 1
        if depth == 0:
            break
    names = []
    for part in _split(toks[m + 1:j - 1]):
        if not part or part[0].kind == "life":
            continue
        if part[0].text == "const":
            raise Refused(f"`{f.name}` has a const generic; those are not posed yet", "const generic")
        names.append(part[0].text)
    return names, j


def read_function(source: str, fn: str | None = None) -> dict:
    """One free function of a Rust file, read as verify_py.read_function reads a Python one, plus "language" and
    "rust": its parameters as passed, what it returns, its type parameters, what a call hands back after the
    adapters, and one sentence per adapter. Refused, with its reason, when it cannot be posed."""
    src = _norm(source)
    toks, funcs, methods = _scan(src)
    f = _choose(funcs, methods, fn)
    for q in ("unsafe", "async"):
        if q in f.quals:
            raise Refused(f"`{f.name}` is {q}; only a plain function is read", "not a plain function")
    generics, m = _generics(toks, f)
    if m >= f.end or toks[m].text != "(":
        raise Refused(f"`{f.name}` could not be read", "type not read")
    close = _group_end(toks, m)
    raw = [p for p in _split(toks[m + 1:close - 1]) if p]
    if not raw:
        raise Refused(f"`{f.name}` takes no parameter", "no parameter")
    params = []
    for i, part in enumerate(raw):
        while len(part) > 1 and part[0].text == "#" and part[1].text == "[":
            part = part[_group_end(part, 1):]
        colon = next((j for j, t in enumerate(part) if t.kind == "punct" and t.text == ":"), None)
        if colon is None:
            raise Refused(f"`{f.name}` is a method; only free functions are read", "method")
        pattern, typed = part[:colon], part[colon + 1:]
        plain = [t.text for t in pattern if t.text != "mut"]
        name = plain[0] if len(plain) == 1 and pattern[-1].kind == "id" and plain[0] != "_" else f"arg{i}"
        written = _written(src, typed)
        try:
            ty, by = _Types(typed, "param", generics).top()
        except _No as no:
            raise _param_refusal(name, written, no.what) from None
        params.append({"name": name, "type": ty, "by": by, "written": written})
    body = _body_start(toks, f)
    after = close
    ret_toks: list[Tok] = []
    if after < body and toks[after].text == "->":
        j = after + 1
        while j < body and toks[j].text != "where":
            ret_toks.append(toks[j])
            j += 1
    written_ret = _written(src, ret_toks)
    try:
        returns = _Types(ret_toks, "return", generics).returned() if ret_toks else {"k": "unit"}
    except _No as no:
        raise _return_refusal(f.name, written_ret, no.what) from None
    adapters = []
    if generics:
        adapters.append(f"posed with `i64` for {_names(generics)}")
    value = returns
    if returns["k"] == "result":
        value = returns["of"]
        adapters.append("inputs where it returns an error are not covered")
    changed = [p for p in params if p["by"] == "mut"]
    if value["k"] == "unit":
        if not changed:
            raise Refused(f"`{f.name}` returns nothing and changes none of its arguments, so there is nothing to "
                          f"compare", "returns nothing")
        answer = changed[0]["type"] if len(changed) == 1 else {"k": "tuple", "of": [p["type"] for p in changed]}
        word = "argument" if len(changed) == 1 else "arguments"
        verb = "is" if len(changed) == 1 else "are"
        adapters.append(f"the changed {word} {_names([p['name'] for p in changed])} {verb} returned as the answer")
    elif changed:
        answer = {"k": "tuple", "of": [value] + [p["type"] for p in changed]}
        word = "argument" if len(changed) == 1 else "arguments"
        adapters.append(f"the answer is the returned value with the changed {word} {_names([p['name'] for p in changed])}")
    else:
        answer = value
    text = _text(src, toks, f.first, f.end)
    by_name = {g.name: g for g in funcs}
    seen, todo = {f.name}, list(f.calls)
    while todo:
        c = todo.pop(0)
        if c not in seen:
            seen.add(c)
            todo.extend(by_name[c].calls)
    shown = "\n\n".join([text] + [_text(src, toks, g.first, g.end) for g in funcs if g.name in seen and g is not f])
    return {"fn": f.name, "params": [p["name"] for p in params], "kinds": [kind_of(p["type"]) for p in params],
            "written": [p["written"] for p in params], "definition": text, "doc": _doc(f.docs), "shown": shown,
            "code": source, "language": "Rust",
            "rust": {"params": params, "returns": returns, "generics": generics, "answer": answer,
                     "adapters": adapters}}


# ---------------------------------------------------------------- examples and integers

_CMP = {"<", ">", "<=", ">=", "==", "!="}
_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", "0": "\0", "'": "'", '"': '"'}


class _NotPlain(Exception):
    """A Rust expression that is not a plain value."""


def _integer(text: str) -> int:
    """The value of an integer literal (underscores, a base prefix and an integer suffix allowed); _NotPlain for a
    float, which has a point, an exponent or a float suffix."""
    t = text.replace("_", "")
    for prefix, digits, base in (("0x", "0123456789abcdefABCDEF", 16), ("0o", "01234567", 8), ("0b", "01", 2)):
        if t[:2] == prefix:
            j = 2
            while j < len(t) and t[j] in digits:
                j += 1
            if j == 2 or t[j:] not in ("",) + INTS:
                raise _NotPlain
            return int(t[2:j], base)
    j = 0
    while j < len(t) and t[j].isdigit():
        j += 1
    if j == 0 or t[j:] not in ("",) + INTS:
        raise _NotPlain
    return int(t[:j])


def _string(text: str) -> str:
    """The text a Rust string literal stands for; _NotPlain for byte and C strings and unknown escapes."""
    if text[0] in "bc":
        raise _NotPlain
    if text[0] == "r":
        m = _RAW.match(text)
        return text[m.end():len(text) - 1 - len(m.group(1))]
    body, out, i = text[1:-1], [], 0
    while i < len(body):
        c = body[i]
        if c != "\\":
            out.append(c)
            i += 1
            continue
        e = body[i + 1] if i + 1 < len(body) else ""
        if e in _ESCAPES:
            out.append(_ESCAPES[e])
            i += 2
        elif e == "x":
            v = int(body[i + 2:i + 4], 16)
            if v > 0x7F:
                raise _NotPlain
            out.append(chr(v))
            i += 4
        elif e == "u":
            j = body.index("}", i)
            out.append(chr(int(body[i + 3:j].replace("_", ""), 16)))
            i = j + 1
        elif e == "\n":
            i += 2
            while i < len(body) and body[i] in " \t\n\r":
                i += 1
        else:
            raise _NotPlain
    return "".join(out)


class _Values:
    """Plain Rust values in tokens, read as the Python values they cross as: integers, bool, text, lists, tuples,
    and `Some(x)` / `Ok(x)` as x, `None` as None. `&` and `&mut` before a value are dropped."""

    def __init__(self, toks: list[Tok]):
        self.toks, self.pos = toks, 0

    def peek(self, k: int = 0) -> str:
        return self.toks[self.pos + k].text if self.pos + k < len(self.toks) else ""

    def kind(self, k: int = 0) -> str:
        return self.toks[self.pos + k].kind if self.pos + k < len(self.toks) else ""

    def take(self) -> str:
        t = self.peek()
        self.pos += 1
        return t

    def expect(self, text: str) -> None:
        if self.take() != text:
            raise _NotPlain

    def value(self) -> object:
        t, kind = self.peek(), self.kind()
        if t == "&":
            self.take()
            if self.peek() == "mut":
                self.take()
            return self.value()
        if t == "-" and self.kind(1) == "num":
            self.take()
            return -_integer(self.take())
        if kind == "num":
            return _integer(self.take())
        if kind == "str":
            s = _string(self.take())
            if self.peek() == "." and self.peek(1) in ("to_string", "to_owned") and self.peek(2) == "(" and self.peek(3) == ")":
                self.pos += 4
            return s
        if t in ("true", "false"):
            return self.take() == "true"
        if t == "None":
            self.take()
            return None
        if t in ("Some", "Ok"):
            self.take()
            self.expect("(")
            v = self.value()
            self.expect(")")
            return v
        if t == "String" and self.peek(1) == "::":
            self.pos += 2
            how = self.take()
            self.expect("(")
            s = "" if how == "new" else _string(self.take()) if how == "from" and self.kind() == "str" else None
            if s is None:
                raise _NotPlain
            self.expect(")")
            return s
        if t == "Vec" and self.peek(1) == "::" and self.peek(2) == "new":
            self.pos += 3
            self.expect("(")
            self.expect(")")
            return []
        if t == "vec" and self.peek(1) == "!" and self.peek(2) in ("[", "("):
            self.pos += 2
            return self.items({"[": "]", "(": ")"}[self.take()])
        if t == "[":
            self.take()
            return self.items("]")
        if t == "(":
            self.take()
            first = self.value()
            if self.peek() == ")":
                self.take()
                return first
            out = [first]
            while self.peek() == ",":
                self.take()
                if self.peek() == ")":
                    break
                out.append(self.value())
            self.expect(")")
            return tuple(out)
        raise _NotPlain

    def items(self, close: str) -> list:
        out = []
        while self.peek() != close:
            out.append(self.value())
            if self.peek() == ",":
                self.take()
            elif self.peek() != close:
                raise _NotPlain
        self.take()
        return out

    def call(self, fn: str) -> list | None:
        """The arguments of a call of `fn` (written `fn(..)`, `super::fn(..)`, `self::fn(..)`, `crate::fn(..)`),
        or None when what follows is not such a call."""
        start = self.pos
        while self.peek() in ("super", "self", "crate") and self.peek(1) == "::":
            self.pos += 2
        if self.peek() != fn:
            self.pos = start
            return None
        self.take()
        if self.peek() == "::" and self.peek(1) == "<":
            self.take()
            depth = 0
            while self.pos < len(self.toks):
                depth += {"<": 1, ">": -1}.get(self.take(), 0)
                if depth == 0:
                    break
        if self.peek() != "(":
            self.pos = start
            return None
        self.take()
        return self.items(")")


def _assertion(toks: list[Tok], fn: str) -> str | None:
    """The gate's line for one Rust assertion macro in `toks`, or None when it is not a direct one."""
    v = _Values(toks)
    head = v.peek()
    if head not in ("assert_eq", "assert") or v.peek(1) != "!" or v.peek(2) not in ("(", "["):
        return None
    close = ")" if v.peek(2) == "(" else "]"
    v.pos = 3
    try:
        if head == "assert_eq":
            args = v.call(fn)
            if args is not None:
                v.expect(",")
                value = v.value()
            else:
                value = v.value()
                v.expect(",")
                args = v.call(fn)
        else:
            negate = v.peek() == "!"
            if negate:
                v.take()
            args = v.call(fn)
            if args is not None and v.peek() == "==" and not negate:
                v.take()
                value = v.value()
            elif args is not None:
                value = not negate
            elif not negate:
                value = v.value()
                v.expect("==")
                args = v.call(fn)
        if args is None or v.peek() not in (",", close):
            return None
    except (_NotPlain, ValueError, IndexError):
        return None
    return f"assert {fn}({', '.join(repr(a) for a in args)}) == {value!r}"


def as_assert(line: str, fn: str) -> str | None:
    """A direct Rust assertion on `fn` (`assert_eq!(fn(..), value)`, either way round, or `assert!(fn(..))`,
    `assert!(!fn(..))`, `assert!(fn(..) == value)`) as the gate's line `assert fn(..) == value`, or None. A message
    after the compared values is dropped."""
    return _assertion(tokenize(_norm(line)), fn)


def _group_start(toks: list[Tok], j: int) -> int:
    """Index of the bracket that opens the group closing at toks[j]."""
    depth = 0
    for m in range(j, -1, -1):
        t = toks[m]
        if t.kind == "punct" and t.text in _CLOSE:
            depth += 1
        elif t.kind == "punct" and t.text in _OPEN:
            depth -= 1
            if depth == 0:
                return m
    return -1


def _attrs_before(toks: list[Tok], k: int) -> list[str]:
    """The attributes written before the item whose `fn` is toks[k]."""
    attrs, m = [], k - 1
    while m >= 0:
        t = toks[m]
        if t.kind in ("doc", "str") or (t.kind == "id" and (t.text in _QUALS or t.text == "pub")):
            m -= 1
        elif t.text == ")" and t.kind == "punct":
            o = _group_start(toks, m)
            if o < 1 or toks[o - 1].text != "pub":
                break
            m = o - 1
        elif t.text == "]" and t.kind == "punct":
            o = _group_start(toks, m)
            if o < 1 or toks[o - 1].text != "#":
                break
            attrs.append(_attribute(toks[o + 1:m]))
            m = o - 2
        else:
            break
    return attrs


def file_examples(source: str, fn: str, limit: int = 12) -> list[str]:
    """The direct assertions on `fn` inside the file's `#[test]` functions, in file order, each once. A test marked
    `#[should_panic]` or `#[ignore]` is passed over whole."""
    toks = tokenize(_norm(source))
    out: list[str] = []
    for k, t in enumerate(toks):
        if t.text != "fn" or t.kind != "id" or k + 1 >= len(toks) or toks[k + 1].kind != "id":
            continue
        attrs = _attrs_before(toks, k)
        if "test" not in attrs or any(a.startswith(("should_panic", "ignore")) for a in attrs):
            continue
        end = _fn_end(toks, k)
        m = k + 2
        while m < end:
            if toks[m].text in ("assert_eq", "assert") and m + 2 < end and toks[m + 1].text == "!" and toks[m + 2].text in "([":
                stop = _group_end(toks, m + 2)
                line = _assertion(toks[m:stop], fn)
                if line and line not in out:
                    out.append(line)
                    if len(out) >= limit:
                        return out
                m = stop
            else:
                m += 1
    return out


def _param_names(toks: list[Tok], f: _Fn) -> list[str | None]:
    """The function's parameter names by position (None for a pattern that is not a plain name)."""
    m = f.at + 2
    if m < f.end and toks[m].text == "<":
        depth = 0
        while m < f.end:
            depth += {"<": 1, ">": -1}.get(toks[m].text, 0) if toks[m].kind == "punct" else 0
            m += 1
            if depth == 0:
                break
    if m >= f.end or toks[m].text != "(":
        return []
    names = []
    for part in _split(toks[m + 1:_group_end(toks, m) - 1]):
        colon = next((j for j, t in enumerate(part) if t.kind == "punct" and t.text == ":"), len(part))
        plain = [t.text for t in part[:colon] if t.text != "mut"]
        names.append(plain[0] if len(plain) == 1 and colon and part[colon - 1].kind == "id" else None)
    return names


def integer_seeds(source: str, fn: str) -> tuple[dict, dict, str | None]:
    """Integers written in the file, in the shape python_seeds._python_seeds gives: ({value: None},
    {parameter index: {value: None}}, why the function was not found). Within the function, the integers beside a
    comparison come first, then its other integers, then the rest of the file. An integer compared directly with a
    parameter is preferred for that parameter."""
    src = _norm(source)
    toks, funcs, _ = _scan(src)
    f = next((g for g in funcs if g.name == fn), None)
    if f is None:
        return {}, {}, f"the file has no free function `{fn}`"
    names = _param_names(toks, f)
    groups: tuple[dict, dict, dict] = ({}, {}, {})
    preferred: dict[int, dict] = {}
    for m, t in enumerate(toks):
        if t.kind != "num" or (m > 0 and toks[m - 1].text == "."):
            continue
        try:
            value = _integer(t.text)
        except _NotPlain:
            continue
        left = m - 1
        if m > 0 and toks[m - 1].text == "-" and (m < 2 or (toks[m - 2].kind == "punct" and toks[m - 2].text not in ")]")):
            value, left = -value, m - 2
        before = toks[left] if left >= 0 else None
        after = toks[m + 1] if m + 1 < len(toks) else None
        inside = f.first <= m < f.end
        compared = (before is not None and before.text in _CMP) or (after is not None and after.text in _CMP)
        if inside and compared:
            groups[0][value] = None
            other = (toks[left - 1] if before is not None and before.text in _CMP and left >= 1
                     else toks[m + 2] if after is not None and after.text in _CMP and m + 2 < len(toks) else None)
            if other is not None and other.kind == "id" and other.text in names:
                preferred.setdefault(names.index(other.text), {})[value] = None
        else:
            groups[1 if inside else 2][value] = None
    values: dict = {}
    for group in groups:
        for value in group:
            values.setdefault(value, None)
    return values, preferred, None


CHARACTERS, TEXTS, TEXT_LENGTH = 16, 48, 64
_ORDER = {"<", ">", "<=", ">=", "..", "..="}


def _character(text: str) -> str:
    """The character a Rust character or byte literal stands for; _NotPlain when it is not one character."""
    value = _string('"' + (text[2:-1] if text[0] == "b" else text[1:-1]) + '"')
    if len(value) != 1:
        raise _NotPlain
    return value


def text_seeds(source: str, fn: str) -> tuple[list[str], list[str], str | None]:
    """Characters and texts written in the file, to try as text arguments: (characters, texts, why the function was
    not found). The characters, at most CHARACTERS: the function's character literals; the two neighbours of a
    character literal it compares by order or holds as an end of a range; then, by turns, the characters of its text
    literals that are neither letters nor digits (many of them the punctuation of a message) and the character
    literals of the rest of the file. The texts, at most TEXTS, none empty and none over TEXT_LENGTH characters: the
    function's text literals, then those of the rest of the file, which are mostly its tests. Byte strings and doc
    comments are not read."""
    toks, funcs, _ = _scan(_norm(source))
    f = next((g for g in funcs if g.name == fn), None)
    if f is None:
        return [], [], f"the file has no free function `{fn}`"
    own, signs, near, others, mine, rest = {}, {}, {}, {}, {}, {}
    for m, t in enumerate(toks):
        inside = f.first <= m < f.end
        try:
            if t.kind == "char":
                c = _character(t.text)
                (own if inside else others)[c] = None
                beside = [toks[j] for j in (m - 1, m + 1) if 0 <= j < len(toks)]
                if inside and any(b.kind == "punct" and b.text in _ORDER for b in beside):
                    for code in (ord(c) + 1, ord(c) - 1):
                        if 0 <= code <= 0x10FFFF and not 0xD800 <= code <= 0xDFFF:
                            near[chr(code)] = None
            elif t.kind == "str":
                text = _string(t.text)
                if text and len(text) <= TEXT_LENGTH:
                    (mine if inside else rest)[text] = None
                    if inside:
                        signs.update((c, None) for c in text if not c.isalnum())
        except (_NotPlain, ValueError, IndexError, OverflowError):      # a literal this does not read is not tried
            continue
    signs, others = list(signs), list(others)
    turns = [c for i in range(max(len(signs), len(others))) for c in (signs[i:i + 1] + others[i:i + 1])]
    return list(dict.fromkeys([*own, *near, *turns]))[:CHARACTERS], list({**mine, **rest})[:TEXTS], None
