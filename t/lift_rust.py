"""t/lift_rust.py: read the body of a plain Rust function as the Dafny text t/lifter.py lifts.

    python3 t/lift_rust.py FILE.rs --fn NAME [--out DIR]

It prints the Dafny text, or every refusal. With --out the text is written to DIR and taken on by t/lifter.py (this
needs Dafny), and the `t` program is printed.

Plain Rust has no contract, so the reading is a method with `ensures true`: the body alone. Nothing here is trusted
on its word. The reading is compared with the compiled function on drawn inputs (t/lift_check_rust.py), and the
facts in `Reading.claims` are for a second look by the compiler itself.

How it reads. t/rust_syntax.py gives the file's syntax tree as data (the `syn` parser's tree, as `syn-serde` writes
it: docs.rs/syn/latest/syn/enum.Expr.html, enum.Stmt.html, enum.Type.html, enum.Pat.html, enum.Item.html). The walk
is strict: every node kind has a handler, a handler names every key it reads, and a kind or a key with no rule is a
refusal by name (REFUSALS). The walk builds the tuple tree of t/lift_verus.py and its printer writes the text, so
plain Rust and Verus are printed by one printer. The rules, with the Rust Reference section each stands on
(doc.rust-lang.org/reference/):

  * Names. Each `let` opens a scope of its own (statements.html, "let statements"; names/scopes.html). Every binding
    gets a name no other binding of the function has, compared in its Dafny spelling, and every use is written as
    the binding in scope. A `mut` parameter is a local copy, as Dafny's parameters cannot be assigned.
  * Integers are mathematical; an unsigned type keeps `>= 0` (Dafny `nat`). Rust's overflow checks are on in the
    compile that answers for a function (expressions/operator-expr.html, "Overflow"), so where the mathematical
    value leaves the type Rust has no answer, and nothing is claimed there.
  * A number must fit the type it takes (expressions/literal-expr.html, "Integer literal expressions": "The final
    cast will truncate the value of the literal if it does not fit in the expression's type"; the lint that
    rejects such a number is capped in the compile that answers, so the number would wrap). A number with a
    suffix is checked against it; one without takes the type the place names (the other side of an operator, the
    declared type, the element type), and where nothing names one it must fit every integer type. `-N` is read
    as one number, as Rust gives `-128_i8` "the expected value of -128" (operator-expr.html, "Overflow").
  * `as` (expressions/operator-expr.html, "Type cast expressions": between integers a cast to a smaller type
    truncates, to a larger one zero-extends or sign-extends, and it never fails). A cast is read only when it
    cannot change the value: the source type lies inside the target type; or `X.len() as T` with T at least 64
    bits wide (types/numeric.html: "The theoretical upper bound on object and array size is the maximum isize
    value", and each element of a vector read here takes at least one byte); or `E as usize` written as the whole
    of an index, of a slice's start or of the end of `a..b`, where a negative E becomes a position past any length
    and Rust panics, which is t's own answer for a negative position. The end of `a..=b` is read one further, so
    this last rule is not used there.
  * `/` and `%` round toward zero in Rust (expressions/operator-expr.html, "Arithmetic and logical binary
    operators": "Integer division rounds towards zero"); Dafny's and t's are Euclidean
    (dafny.org/dafny/DafnyRef/DafnyRef, "Numeric Types": "Integer division and modulus are the Euclidean division
    and modulus"). The printer writes them as they are for unsigned operands, writes the rounding out for a
    positive number as the divisor, and refuses the rest (`exec-signed-div`). `div_euclid` and `rem_euclid` are
    Dafny's own (doc.rust-lang.org/std/primitive.i32.html, "Calculates the quotient of Euclidean division").
  * `<`, `<=`, `>`, `>=`, `min` and `max` are read on integers only: Rust orders vectors element by element
    (doc.rust-lang.org/std/vec/struct.Vec.html, "Implements comparison of vectors, lexicographically"), and Dafny's
    `<` on sequences is "proper prefix" (DafnyRef, "Sequence Relational Operators").
  * `for i in a..b` reads its bounds once (doc.rust-lang.org/std/ops/struct.Range.html; expressions/loop-expr.html,
    "Iterator loops"); the printer does the same when the body can change what the end mentions.
  * A method is read with its plain Rust meaning from a short list (METHODS). The printer knows more names, with
    their Verus meaning, and none of those gets past the walk. A name is only a spelling in the tree, so the file
    itself is checked first (the guard below): its own types, traits, macros and imports must not give another
    meaning to a name these rules rely on (names/preludes.html; items/use-declarations.html;
    expressions/method-call-expr.html: a method of a trait in scope is found before a method that needs a
    reference to the receiver).

Refusals are collected, not raised: `Reading.refusals` lists every one in source order, so a count over a collection
can say which single rule would unlock a function. A value or a name that was refused raises nothing more.

`lift` takes a reading on to a `t` program. t/lifter.py types it with Dafny's resolver and nothing is proved there, so
a loop measure in the program is one Dafny guessed ("if the user completely omits a decreases clause, then Dafny will
usually make a guess at one", dafny.org/dafny/DafnyRef/DafnyRef, "Termination"), not one that is known to hold. A loop
it finds none for is the lifter's refusal, `uninferable-decreases`.

Not read on purpose in these first rules: loops with `break` or `continue`, `loop`, `match`, closures, iterators,
structs, tuples but as a result, strings, floats, bit operations, calls to other functions.
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import check_wf
import lift_verus as lv
import lifter
import rust_syntax
import surface
from verifiers import dafny

ORIGIN = "Rust by t/lift_rust.py"
SELF_CHECK = False      # tests turn it on: the two ways of typing an expression must agree, and nothing is caught

REFUSALS = {
    # the file and the function
    "not-parsed": "The file is not Rust that the grammar helper parses.",
    "no-function": "The file has no function of that name at its top level.",
    "ambiguous-function": "The file has more than one function of that name.",
    "too-deep": "The function is nested more deeply than the reader follows.",
    "unread-syntax": "A piece of syntax, or a key of the helper's tree, that no rule reads.",
    "reader-fault": "The reader itself failed while it walked the function. A fault of the reader, not of the Rust.",
    "unread-item": "An item of the file that the guard on the whole file has no rule for.",
    "unread-type": "A type that no rule reads, such as a raw pointer or the never type.",
    "shadowed-macro": "The file defines a macro named as one the grammar helper opens as the standard one.",
    "shadowed-name": "The file gives its own meaning to a name these rules rely on, such as Vec or u8.",
    "own-trait": "The file has a trait of its own in scope, which can give a method another meaning.",
    "import": "The file imports a name from outside the standard library, or every name of a module.",
    "file-macro": "The file calls a macro where an item stands, and such a macro can define anything.",
    "file-attribute": "The file has an attribute of its own that can change how names are looked up.",
    "attribute": "An attribute that no rule reads, on the function or inside its body.",
    "fn-qualifier": "The function is async, has a foreign calling convention or takes a variable argument list.",
    "unsafe": "An unsafe function or an unsafe block.",
    "generics": "A type or const parameter, or an `impl Trait` type.",
    "identifier": "A name that cannot be written in Dafny as it is: raw, not ASCII, or one of Dafny's own tokens.",
    "pattern": "A pattern that is not one plain name, in a `let`, a loop or a parameter.",
    "zero-returns": "The function returns nothing, so there is no value to compare.",
    "mut-ref-param": "A parameter that is a mutable reference: the function answers by changing it.",
    # types and values
    "reference": "A mutable reference, or a `ref` binding.",
    "float": "A floating-point type or number.",
    "char": "The type char, or a character.",
    "string": "A string type or a string.",
    "fixed-array": "An array of fixed length.",
    "tuple": "A tuple anywhere but as a pair of integers or booleans that the function returns.",
    "datatype": "A struct, an enum, an Option, a Result, or something that returns or reads one.",
    "map": "A map type, such as HashMap or BTreeMap.",
    "set": "A set type, such as HashSet or BTreeSet.",
    "seq-of-bool": "A vector of booleans: t's sequences hold integers.",
    "nested-seq-depth": "A vector nested more than two deep.",
    "nested-unsigned": "A vector of vectors of unsigned numbers: no bound is stated for the inner elements.",
    "struct": "A struct written out as a value.",
    "closure": "A closure: a function written as a value.",
    "range": "A range used as a value, or a `for` over a range with an open end.",
    "const": "A name that is no variable in scope: a constant, a static, or an item the rules do not know.",
    "as-cast": "A cast that can change the value, or whose source type the reader does not know.",
    "literal-out-of-range": "A number that does not fit the type it takes; the compile that answers would wrap it.",
    "literal-type": "A number whose type nothing here names, and that does not fit every integer type.",
    "bitvector": "A bit operation, or `!` on a value not known to be a boolean.",
    "ordering": "An order comparison, `min` or `max` on values not known to be integers.",
    "exec-signed-div": "A `/` or `%` that may round toward zero where t's would not, with no exact form written.",
    # statements and control
    "macro": "A macro the grammar helper does not open.",
    "vec-repeat": "`vec![x; n]`: the lifter has no rule for a sequence built by repeating.",
    "assert": "An assertion: where it fails the function has no answer, and the rules do not write that yet.",
    "panic": "A macro that panics, such as panic! or unreachable!.",
    "loop": "A `loop`, which ends only by a `break` or a `return`.",
    "break": "A `break` out of a loop.",
    "continue": "A `continue` to the next round of a loop.",
    "label": "A labelled loop or block.",
    "match": "A `match` on a value, with its arms.",
    "if-let": "An `if let`, which tests a pattern.",
    "while-let": "A `while let`, which tests a pattern each round.",
    "try": "The `?` operator, which returns early on an error or a None.",
    "nested-item": "An item inside the function body, such as a function or a `use`.",
    "unused-value": "A value that is computed and thrown away.",
    "statement-as-value": "A statement where a value is needed, or a block used as a value that holds one.",
    "assign-target": "An assignment or a push to something other than a variable or one element of one.",
    # methods and calls
    "std-method": "A method that no rule reads, or one used in a way the rule does not cover.",
    "iterator": "An iterator method, or a `for` over something that is not a range.",
    "std-call": "A call to a function that no rule reads.",
    "calls-other-method": "A call to a function of the file, the function itself included.",
    "verus-unparsed": "The printer met something the walk should have refused. This is a fault of the reader.",
}

INTS = tuple(lv._RANGE)
BAD = "<refused>"       # the type of anything that was refused, or that holds something refused
UNK = "{integer}"       # an integer whose type nothing names here
LINTS = ("allow", "warn", "deny", "forbid", "expect", "doc")
# Attributes on the function that do not change what it computes (doc.rust-lang.org/reference/attributes/): its
# documentation, the inlining hint (codegen.html: "In every form the attribute is a hint"), `must_use` and the lint
# levels (diagnostics.html, "Lint check attributes").
FN_ATTRS = ("doc", "inline", "must_use", "allow", "expect", "warn", "deny", "forbid")
ROOTS = ("std", "core", "alloc")
RELIED = frozenset(INTS) | frozenset(rust_syntax.MACROS) | {"Vec", "vec", "bool", "std", "core", "alloc"}
# Dafny reserved words that t/lift_verus.py's `dn` does not rename (dafny.org/dafny/DafnyRef/DafnyRef, "Reserved
# Words": "bv0, bv1, bv2, etc. are reserved words that denote the types of bitvectors of given length", and the
# grammar's `reservedword`): the array and bit-vector type names, `allocated` and `ORDINAL`.
_DAFNY_TOKEN = re.compile(r"array([2-9]|[1-9][0-9]+)\??|bv(0|[1-9][0-9]*)|allocated|ORDINAL")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_SUFFIX = re.compile(r"(i8|i16|i32|i64|i128|isize|u8|u16|u32|u64|u128|usize)$")
_FLOAT_SUFFIX = re.compile(r"[0-9][0-9_]*f(32|64)")

# Methods read, with the number of arguments each takes. Every other name is refused under one of the three names
# below; `push` and `pop` are statements.
METHODS = {"len": 0, "is_empty": 0, "clone": 0, "to_owned": 0, "to_vec": 0, "min": 1, "max": 1, "abs": 0,
           "div_euclid": 1, "rem_euclid": 1, "push": 1, "pop": 0}
ITERATOR = frozenset("""iter iter_mut into_iter map filter filter_map flat_map fold sum product enumerate zip rev
    collect copied cloned count any all find position skip take skip_while take_while step_by chain for_each windows
    chunks peekable next""".split())
OPTION = frozenset("""unwrap expect unwrap_or unwrap_or_else unwrap_or_default is_some is_none is_ok is_err ok get
    get_mut first last pop checked_add checked_sub checked_mul checked_div checked_rem checked_neg checked_abs
    checked_pow""".split())
ASSERTS = ("assert", "assert_eq", "assert_ne", "debug_assert", "debug_assert_eq", "debug_assert_ne")
PANICS = ("panic", "unreachable", "unimplemented", "todo")


@dataclass
class Reading:
    """What reading one function gave. `dafny` is the text, or None with `refusal` the first of `refusals`, each a
    (name, what was seen) pair. `rewrites` names the rules that dropped or widened something. `params` and `returns`
    say the signature as it was written. `claims` holds what the reader took for granted that the compiler knows:
    the type of each binding, the type each number took, each cast it kept and each standard function it read."""
    fn: str
    dafny: Optional[str]
    refusal: Optional[tuple]
    refusals: list = field(default_factory=list)
    rewrites: list = field(default_factory=list)
    params: list = field(default_factory=list)
    returns: dict = field(default_factory=dict)
    claims: dict = field(default_factory=dict)


class _Malformed(Exception):
    """The tree is not what the grammar helper writes."""


def _named(t) -> Optional[str]:
    """The integer type's name, when the type is one."""
    return t if isinstance(t, str) and t in lv._RANGE else None


def _is_int(t) -> bool:
    return t == UNK or _named(t) is not None


def _is_seq(t) -> bool:
    return isinstance(t, tuple) and len(t) == 2 and t[0] == "seq"


def _merge(a, b):
    """The type of `a op b` for an arithmetic operator: both sides have one type in Rust."""
    if a == BAD or b == BAD:
        return BAD
    if _named(a):
        return a
    if _named(b):
        return b
    return UNK if UNK in (a, b) else None


def _join(a, b):
    """One type for two values that must have the same one (the branches of an `if`, the elements of a vector)."""
    if a == BAD or b == BAD:
        return BAD
    if a is None or a == b:
        return b
    if b is None:
        return a
    if _is_seq(a) and _is_seq(b):
        return ("seq", _join(a[1], b[1]))
    if a == UNK and _named(b):
        return b
    return a


def _refines(got, natural) -> bool:
    """Whether the type found while reading says no less than, and nothing else than, the one found beforehand."""
    if natural is None or got == BAD or got == natural:
        return True
    if natural == UNK:
        return _named(got) is not None
    if _is_seq(natural) and _is_seq(got):
        return _refines(got[1], natural[1])
    return False


def _claim(t) -> Optional[str]:
    """A type as the compiler would spell it, or None when the reader does not know all of it."""
    if _named(t) or t == "bool":
        return t
    if _is_seq(t):
        inner = _claim(t[1])
        return None if inner is None else f"[{inner}]"
    return None


def _one(node, what: str) -> tuple:
    """The kind and the body of a one-key node."""
    if not isinstance(node, dict) or len(node) != 1:
        raise _Malformed(f"{what} is not a node with one kind")
    (kind, body), = node.items()
    if not isinstance(kind, str):
        raise _Malformed(f"{what} has a kind that is not a name")
    return kind, body


def _dict(x, what: str) -> dict:
    if not isinstance(x, dict):
        raise _Malformed(f"{what} is not an object")
    return x


def _list(x, what: str) -> list:
    if not isinstance(x, list):
        raise _Malformed(f"{what} is not a list")
    return x


def _str(x, what: str) -> str:
    if not isinstance(x, str):
        raise _Malformed(f"{what} is not a text")
    return x


def _segments(path, what: str = "a path") -> list:
    """The names of a path, each segment checked to be a name and nothing unread."""
    out = []
    for seg in _list(_dict(path, what).get("segments"), f"the segments of {what}"):
        out.append(_str(_dict(seg, "a path segment").get("ident"), "a path segment's name"))
    return out


def _attr_name(attr) -> str:
    """The name an attribute is written with: `allow` for #[allow(unused)], `doc` for a doc comment."""
    meta = _dict(_dict(attr, "an attribute").get("meta"), "an attribute's meta")
    kind, body = _one(meta, "an attribute's meta")
    path = body if kind == "path" else _dict(body, "an attribute's meta").get("path")
    return "::".join(_segments(path, "an attribute's path"))


def _int_literal(text: str) -> Optional[tuple]:
    """(value, suffix or None) of an integer token as rustc writes it, or None when it is not one of those."""
    if not text.isascii():
        return None
    m = _SUFFIX.search(text)
    suffix = m.group(1) if m else None
    body = (text[:m.start()] if m else text).replace("_", "")
    base = {"0x": 16, "0o": 8, "0b": 2}.get(body[:2], 10)
    digits = body[2:] if base != 10 else body
    try:
        return (int(digits, base), suffix) if digits and (base != 10 or digits.isdigit()) else None
    except ValueError:
        return None


def type_text(node) -> str:
    """A type as it was written, for messages and for `Reading.params`; never fails."""
    try:
        return _type_text(node)
    except (_Malformed, TypeError, KeyError, AttributeError, ValueError, IndexError):
        return "?"


def _type_text(node) -> str:
    if isinstance(node, str):
        return node
    kind, body = _one(node, "a type")
    if kind == "path":
        parts = []
        for seg in _list(body.get("segments"), "segments"):
            text, args = seg["ident"], seg.get("arguments")
            if isinstance(args, dict) and "angle_bracketed" in args:
                inner = []
                for arg in args["angle_bracketed"].get("args", []):
                    akind, abody = _one(arg, "a type argument")
                    if akind == "type":
                        inner.append(_type_text(abody))
                    elif akind == "lifetime":
                        inner.append("'" + str(abody))
                    elif akind == "assoc_type":
                        inner.append(f"{abody.get('ident')} = {_type_text(abody.get('ty'))}")
                    else:
                        inner.append("_")
                text += "<" + ", ".join(inner) + ">"
            elif args:
                text += "(..)"
            parts.append(text)
        return ("::" if body.get("leading_colon") else "") + "::".join(parts)
    if kind == "reference":
        life = "'" + str(body["lifetime"]) + " " if body.get("lifetime") else ""
        return "&" + life + ("mut " if body.get("mut") else "") + _type_text(body.get("elem"))
    if kind == "slice":
        return "[" + _type_text(body.get("elem")) + "]"
    if kind == "array":
        size = body.get("len")
        size = size["lit"]["int"] if isinstance(size, dict) and isinstance(size.get("lit"), dict) \
            and "int" in size["lit"] else "_"
        return "[" + _type_text(body.get("elem")) + "; " + str(size) + "]"
    if kind == "tuple":
        elems = [_type_text(e) for e in body.get("elems", [])]
        return "(" + ", ".join(elems) + ("," if len(elems) == 1 else "") + ")"
    if kind == "paren":
        return "(" + _type_text(body.get("elem")) + ")"
    if kind == "ptr":
        return ("*const " if body.get("const") else "*mut ") + _type_text(body.get("elem"))
    if kind == "impl_trait":
        return "impl Trait"
    if kind == "trait_object":
        return "dyn Trait"
    return kind


# ------------------------------------------------------------------------------ the guard on the whole file --
# The tree holds spellings, not meanings. Before any function is read, the file is checked for anything that
# could give a name these rules rely on another meaning.

class _File:
    """What the guard found: its refusals in the order of the file, the functions at the top level, and what each
    imported name stands for."""

    def __init__(self):
        self.refusals: list = []
        self.functions: list = []
        self.imports: dict = {}
        self.types: set = set()
        self.traits: set = set()

    def standard(self, name: str, *paths) -> bool:
        """Whether the file imports `name`, and only as one of these paths of the standard library."""
        found = self.imports.get(name)
        return bool(found) and all(p in paths for p in found)


def _honest(name: str, path: tuple) -> bool:
    """Whether a relied-on name, imported from this path, is still the standard thing of that name."""
    if name == "Vec":
        return path in (("std", "vec", "Vec"), ("alloc", "vec", "Vec"))
    if name == "vec":
        return path in (("std", "vec"), ("alloc", "vec"))
    if name in ROOTS:
        return path == (name,)
    if name in lv._RANGE or name == "bool":
        return len(path) == 3 and path[0] in ("std", "core") and path[1:] == ("primitive", name)
    return len(path) == 2 and path[0] in ("std", "core") and path[1] == name       # one of the macros


def _use(tree, prefix: tuple, out: _File) -> None:
    """One `use` tree: every name it brings in, checked and recorded."""
    if tree == "*":
        out.refusals.append(("import", "use " + "::".join(prefix + ("*",))))
        return
    kind, body = _one(tree, "a `use` tree")
    if kind == "path":
        body = _dict(body, "a `use` path")
        _use(body.get("tree"), prefix + (_str(body.get("ident"), "a `use` path's name"),), out)
        return
    if kind == "group":
        for part in _list(body, "a `use` group"):
            _use(part, prefix, out)
        return
    if kind == "ident":
        written, name = _str(body, "an imported name"), None
    elif kind == "rename":
        body = _dict(body, "a renamed import")
        written, name = _str(body.get("ident"), "an imported name"), _str(body.get("rename"), "an import's new name")
    elif kind == "glob":
        out.refusals.append(("import", "use " + "::".join(prefix + ("*",))))
        return
    else:
        out.refusals.append(("unread-item", f"a `use` tree of the kind {kind}"))
        return
    path = prefix if written == "self" else prefix + (written,)
    text = "use " + "::".join(prefix + (written,)) + (f" as {name}" if name else "")
    if not path:
        raise _Malformed("a `use` of nothing")
    name = name or path[-1]
    if path[0] not in ROOTS:
        out.refusals.append(("import", text))
    elif name in RELIED and not _honest(name, path):
        out.refusals.append(("shadowed-name", text))
    else:
        out.imports.setdefault(name, set()).add(path)


def _macro_item(body: dict):
    """(the name a `macro_rules!` item defines, or None; the path of the macro)."""
    names = _segments(body.get("path"), "a macro's path")
    defined = body.get("ident") if names == ["macro_rules"] and isinstance(body.get("ident"), str) else None
    return defined, "::".join(names)


def _attr_names(body: dict) -> list:
    return [_attr_name(a) for a in _list(body.get("attrs", []), "an item's attributes")]


def _macros_inside(items: list, out: _File) -> None:
    """Macro definitions inside a module, at any depth: one named as a macro the helper opens is refused wherever it
    is defined, because a macro can be exported to the whole file."""
    for item in items:
        kind, body = _one(item, "an item")
        if not isinstance(body, dict):
            continue
        if kind == "macro":
            defined, _ = _macro_item(body)
            if defined in rust_syntax.MACROS:
                out.refusals.append(("shadowed-macro", f"macro_rules! {defined}"))
        elif kind == "mod":
            if "macro_use" in _attr_names(body):
                out.refusals.append(("shadowed-macro", f"#[macro_use] mod {body.get('ident')}"))
            if body.get("content") is not None:
                _macros_inside(_list(body["content"], "a module's content"), out)


def _own_type(node, types: set) -> bool:
    """Whether a type is one the file defines, or a reference to one."""
    while isinstance(node, dict) and len(node) == 1 and next(iter(node)) in ("reference", "paren"):
        node = next(iter(node.values()))
        node = node.get("elem") if isinstance(node, dict) else None
    if not (isinstance(node, dict) and isinstance(node.get("path"), dict)):
        return False
    path = node["path"]
    names = _segments(path, "a type's path")
    return len(names) == 1 and names[0] in types and path.get("qself") is None


def _guard(file: dict) -> _File:
    out = _File()
    for key in file:
        if key not in ("items", "attrs", "shebang"):
            out.refusals.append(("unread-item", f"the key {key} of the file"))
    for attr in _list(file.get("attrs", []), "the file's attributes"):
        name = _attr_name(attr)
        if name not in LINTS:
            out.refusals.append(("file-attribute", f"#![{name}]"))
    items = [_one(item, "an item") for item in _list(file.get("items", []), "the file's items")]
    for kind, body in items:
        if kind in ("struct", "enum", "union") and isinstance(body, dict):
            out.types.add(body.get("ident"))
        if kind in ("trait", "trait_alias") and isinstance(body, dict):
            out.traits.add(body.get("ident"))
    for kind, body in items:
        if kind not in ("fn", "struct", "enum", "union", "type", "const", "static", "trait", "trait_alias", "mod",
                        "use", "impl", "macro"):
            out.refusals.append(("unread-item", kind))
            continue
        body = _dict(body, f"a {kind} item")
        name = body.get("ident")
        if kind not in ("use", "impl", "macro") and name in RELIED:
            out.refusals.append(("shadowed-name", f"{kind} {name}"))
        if kind == "fn":
            out.functions.append(name)
        elif kind in ("trait", "trait_alias"):
            out.refusals.append(("own-trait", f"trait {name}"))
        elif kind == "mod":
            _macros_inside([{"mod": body}], out)
        elif kind == "use":
            _use(body.get("tree"), (), out)
        elif kind == "impl" and body.get("trait") is not None:
            # A trait given to a type that is not the file's own could give a method or an operator of a type these
            # rules read another meaning. The orphan rule lets such an impl through with a trait of the file, and
            # with a trait from elsewhere that takes a type of the file as an argument
            # (doc.rust-lang.org/reference/items/implementations.html, "Orphan rules": "At least one of the types
            # T0..=Tn must be a local type"). Each is refused here, and so is a generic one.
            trait = _list(body["trait"], "an impl's trait")
            names = _segments(trait[-1] if trait else None, "an impl's trait")
            if not (len(names) == 1 and names[0] in out.traits) and not _own_type(body.get("self_ty"), out.types):
                out.refusals.append(("own-trait", f"impl {'::'.join(names)} for {type_text(body.get('self_ty'))}"))
        elif kind == "macro":
            defined, path = _macro_item(body)
            if defined is None:
                out.refusals.append(("file-macro", path + "!"))
            elif defined in rust_syntax.MACROS:
                out.refusals.append(("shadowed-macro", f"macro_rules! {defined}"))
    return out


# ------------------------------------------------------------------------------------------------ the walk --

COMPOUND = {"+=": "+", "-=": "-", "*=": "*", "/=": "/", "%=": "%"}
BIT_OPS = ("&", "|", "^", "<<", ">>", "&=", "|=", "^=", "<<=", ">>=")
VEC_PATHS = (("Vec",), ("std", "vec", "Vec"), ("alloc", "vec", "Vec"))


# usize and isize are at least 16 bits wide on every target (doc.rust-lang.org/reference/types/numeric.html,
# "Machine-dependent integer types"); a value outside this is read on the word of a 64-bit target.
_SIZE16 = {"usize": (0, 65535), "isize": (-32768, 32767)}
_EXPRESSIONS = {
    "paren": "e_paren", "lit": "e_lit", "path": "e_path", "unary": "e_unary", "reference": "e_reference",
    "binary": "e_binary", "cast": "e_cast", "index": "e_index", "method_call": "e_method_call", "call": "e_call",
    "if": "e_if", "block": "e_block", "tuple": "e_tuple", "field": "e_field", "macro": "e_macro",
    "closure": "e_closure", "match": "e_match", "struct": "e_struct", "unsafe": "e_unsafe", "let": "e_let",
    "try": "e_try", "array": "e_array", "repeat": "e_repeat", "range": "e_range", "loop": "e_loop",
    "assign": "e_statement", "return": "e_statement", "while": "e_statement", "for_loop": "e_statement",
    "break": "e_statement", "continue": "e_statement",
}
_STATEMENTS = {"assign": "s_assign", "return": "s_return", "while": "s_while", "for_loop": "s_for", "loop": "s_loop",
               "break": "s_break", "continue": "s_continue"}
_NOTHING = ("refused", "", "")      # stands where a value was refused; the printer never sees it


def _vtype(name: str) -> lv.VType:
    """The printer's type for a Rust integer type: unsigned keeps `>= 0`."""
    return lv.VType("nat" if name[0] == "u" else "int", name)


def _cast_type(name: str) -> lv.VType:
    """The type the printer's cast carries. The printer refuses a cast from a signed value to an unsigned machine
    type by its name; the walk has shown the value fits before it writes one, so the plain `nat` is written."""
    return lv.VType("nat", "nat") if name[0] == "u" else lv.VType("int", name)


def _plain_names(path) -> Optional[list]:
    """The names of a path written as plain names (`a`, `i64::MAX`), or None for any other path. Never fails."""
    if not isinstance(path, dict) or set(path) != {"segments"} or not isinstance(path["segments"], list):
        return None
    names = [seg.get("ident") if isinstance(seg, dict) and set(seg) == {"ident"} else None
             for seg in path["segments"]]
    return names if names and all(isinstance(n, str) for n in names) else None


def _path_text(path) -> str:
    """A path as it was written, for messages; never fails."""
    return type_text({"path": path})


def _is_let(node) -> bool:
    return isinstance(node, dict) and set(node) == {"let"}


def _unparen(node):
    """An expression without the parentheses around it."""
    while isinstance(node, dict) and set(node) == {"paren"} and isinstance(node["paren"], dict) \
            and set(node["paren"]) == {"expr"}:
        node = node["paren"]["expr"]
    return node


def _names_under(pat, out: set) -> None:
    """The names a pattern binds, wherever they stand in it."""
    if isinstance(pat, dict):
        inner = pat.get("ident")
        if isinstance(inner, dict) and isinstance(inner.get("ident"), str):
            out.add(inner["ident"])
        for part in pat.values():
            _names_under(part, out)
    elif isinstance(pat, list):
        for part in pat:
            _names_under(part, out)


def _leads_minus(tup) -> bool:
    """Whether the printed text starts with a minus sign, so that a minus in front of it needs parentheses."""
    if tup[0] == "cast":
        return _leads_minus(tup[1])
    return tup[0] == "neg" or (tup[0] == "int" and tup[1] < 0)


def _ends(stmts: list) -> bool:
    """Whether every path through the statements ends in the result's value or in a `return`."""
    if not stmts:
        return False
    last = stmts[-1]
    if last[0] == "return":
        return True
    if last[0] not in ("expr", "exprstmt"):
        return False
    inner = last[1]
    if inner[0] == "if":
        return inner[3] is not None and _ends(inner[2]) and _ends(inner[3])
    if inner[0] == "block":
        return _ends(inner[1])
    return last[0] == "expr" and inner[0] != "refused"


class _Walk:
    """One function read into the printer's tree. `refusals` is every refusal in source order; `exec` is the
    function for the printer, set only when there is none."""

    def __init__(self, fn: str):
        self.fn = fn
        self.refusals: list = []
        self.rewrites: list = []
        self.params: list = []
        self.returns: dict = {"rust": None, "kind": None}
        self.claims: dict = {"bindings": [], "literals": [], "casts": [], "calls": []}
        self.exec = None
        self.file = _File()
        self.bad = 0                # how often something refused was met: a refusal, or a use of what one left
        self.quiet = 0              # inside the arguments of something refused: a number needs no type there
        self.scopes: list = [{}]    # source name -> (the binding's own name, its type)
        self.used: set = set()      # Dafny spellings taken
        self.spelled: set = set()   # Dafny spellings of every name the function writes
        self.local_fns: set = set()
        self.generic_types: set = set()
        self.result = None          # the result's type; ("pair", a, b) for a pair

    # --- bookkeeping ---
    def refuse(self, reason: str, detail: str) -> tuple:
        if SELF_CHECK:
            assert reason in REFUSALS, reason
        self.refusals.append((reason, detail))
        self.bad += 1
        return ("refused", reason, detail)

    def note(self, rewrite: str) -> None:
        self.rewrites.append(rewrite)

    def only(self, body: dict, what: str, *known) -> None:
        """Refuse every key of a node that the rule for it does not read."""
        for key in body:
            if key in known:
                continue
            if key == "attrs":
                self.refuse("attribute", f"on {what}")
            else:
                self.refuse("unread-syntax", f"the key {key} of {what}")

    def quietly(self, nodes: list) -> None:
        """Read expressions whose value is not used, for the refusals inside them."""
        self.quiet += 1
        try:
            for node in nodes:
                self.value(node)
        finally:
            self.quiet -= 1

    # --- names ---
    def lookup(self, name: str):
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        return None

    def ident_ok(self, name: str) -> bool:
        if _IDENT.fullmatch(name) and not _DAFNY_TOKEN.fullmatch(lv.dn(name)):
            return True
        self.refuse("identifier", name)
        return False

    def fresh(self, name: str, with_end: bool = False) -> str:
        """A name no other binding of the function has, in its Dafny spelling: the source name when it is free,
        else name_1, name_2, ..., never one the function writes anywhere. A `for` variable also takes NAME_end,
        which the printer may declare for the loop's end."""
        def free(n: str) -> bool:
            return lv.dn(n) not in self.used and not (with_end and lv.dn(n + "_end") in self.used)

        got, k = name, 0
        while not free(got) or (k and lv.dn(got) in self.spelled):
            k += 1
            got = f"{name}_{k}"
        self.used.add(lv.dn(got))
        if with_end:
            self.used.add(lv.dn(got + "_end"))
        return got

    def bind(self, name: str, ty, with_end: bool = False) -> str:
        """Bind a source name in the innermost scope; the binding's own name."""
        if ty == BAD:
            self.scopes[-1][name] = (name, BAD)
            self.claims["bindings"].append([name, None])
            return name
        got = self.fresh(name, with_end)
        if got != name:
            self.note("shadowing-let-renamed")
        self.scopes[-1][name] = (got, ty)
        self.claims["bindings"].append([name, _claim(ty)])
        return got

    def scan(self, node) -> None:
        """Every name the function writes, and the functions defined inside it."""
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "ident" and isinstance(value, str):
                    if _IDENT.fullmatch(value):
                        self.spelled.add(lv.dn(value))
                elif key == "item" and isinstance(value, dict) and isinstance(value.get("fn"), dict):
                    if isinstance(value["fn"].get("ident"), str):
                        self.local_fns.add(value["fn"]["ident"])
                self.scan(value)
        elif isinstance(node, list):
            for part in node:
                self.scan(part)

    def pattern(self, pat, what: str) -> tuple:
        """(name, mut, type node, refused names) of a pattern. `name` is None after a refusal, and then the names
        the pattern binds are in the last part, for the caller to bind as refused."""
        ty = None
        kind, body = _one(pat, f"the pattern of {what}")
        if kind == "type":
            body = _dict(body, "a typed pattern")
            self.only(body, "a typed pattern", "pat", "ty")
            ty = body.get("ty")
            pat = body.get("pat")
            kind, body = _one(pat, f"the pattern of {what}")
        if kind == "ident":
            body = _dict(body, "a name pattern")
            self.only(body, "a pattern", "ident", "mut", "ref", "subpat")
            name = _str(body.get("ident"), "a pattern's name")
            if body.get("ref"):
                self.refuse("reference", f"`ref {name}`")
            elif body.get("subpat") is not None:
                self.refuse("pattern", f"`{name} @ ...` in {what}")
            elif self.ident_ok(name):
                return name, bool(body.get("mut")), ty, []
            return None, False, ty, [name]
        self.refuse("pattern", f"a {kind} pattern in {what}")
        names: set = set()
        _names_under(pat, names)
        return None, False, ty, sorted(names)

    # --- the function ---
    def run(self, tree) -> None:
        file = _dict(_dict(tree, "the tree").get("file"), "the tree's file")
        items = _list(file.get("items", []), "the file's items")
        found = [item["fn"] for item in items
                 if isinstance(item, dict) and isinstance(item.get("fn"), dict) and item["fn"].get("ident") == self.fn]
        if not found:
            self.refuse("no-function", f"no function {self.fn} at the top of the file")
            return
        if len(found) > 1:
            self.refuse("ambiguous-function", f"{len(found)} functions are named {self.fn}")
            return
        self.file = _guard(file)
        for reason, detail in self.file.refusals:
            self.refuse(reason, detail)
        self.scan(found[0])
        self.function(found[0])

    def function(self, f: dict) -> None:
        self.only(f, "the function", "ident", "inputs", "output", "stmts", "vis", "attrs", "generics", "const",
                  "async", "unsafe", "abi", "variadic")
        self.ident_ok(self.fn)
        for attr in _list(f.get("attrs", []), "the function's attributes"):
            name = _attr_name(attr)
            if name not in FN_ATTRS:
                self.refuse("attribute", f"#[{name}] on the function")
        if f.get("async"):
            self.refuse("fn-qualifier", "async")
        if f.get("unsafe"):
            self.refuse("unsafe", "an unsafe function")
        if f.get("abi") is not None:
            abi = f["abi"].get("name") if isinstance(f["abi"], dict) else None
            self.refuse("fn-qualifier", "extern" + (f" {abi}" if abi else ""))
        if f.get("variadic") is not None:
            self.refuse("fn-qualifier", "a variable argument list")
        if f.get("generics") is not None:
            self.generics(_dict(f["generics"], "the function's generics"))
        if "output" not in f:
            raise _Malformed("the function has no output")
        params, copies = [], []
        for item in _list(f.get("inputs"), "the function's inputs"):
            kind, body = _one(item, "a parameter")
            if kind != "typed":
                self.refuse("unread-syntax", f"a parameter of the kind {kind}")
                continue
            body = _dict(body, "a parameter")
            self.only(body, "a parameter", "pat", "ty")
            before = self.bad
            name, mut, _, refused = self.pattern(body.get("pat"), "a parameter")
            wt, vt = self.type_(body.get("ty"), "param")
            shown = name if name is not None else refused[0] if refused else "_"
            self.params.append({"name": shown, "rust": type_text(body.get("ty")), "kind": vt.kind if vt else None})
            for other in refused:
                self.scopes[0][other] = (other, BAD)
            if name is None:
                continue
            if lv.dn(name) in self.used:
                self.refuse("identifier", f"two parameters are spelled {lv.dn(name)} in Dafny")
            self.used.add(lv.dn(name))
            if self.bad > before or vt is None:
                self.scopes[0][name] = (name, BAD)
                self.claims["bindings"].append([name, None])
                continue
            self.scopes[0][name] = (name, wt)
            self.claims["bindings"].append([name, _claim(wt)])
            params.append(lv.Param(name, vt, False, type_text(body.get("ty"))))
            if mut:
                copies.append(name)
        ret_vt = None
        if f["output"] is None:
            self.refuse("zero-returns", "the function returns nothing")
            self.returns = {"rust": "()", "kind": None}
            self.result = BAD
        else:
            self.result, ret_vt = self.type_(f["output"], "result")
            self.returns = {"rust": type_text(f["output"]), "kind": ret_vt.kind if ret_vt else None}
        pair = ret_vt is not None and ret_vt.kind == "pair"
        ret, k = "result", 0
        while ret in self.spelled or (pair and (ret + "_0" in self.spelled or ret + "_1" in self.spelled)):
            ret, k = ("result_r" if k == 0 else f"result_r{k}"), k + 1
        self.used |= {ret, ret + "_0", ret + "_1"} if pair else {ret}
        self.scopes.append({})
        body = []
        for name in copies:
            # Dafny's parameters cannot be assigned: the body works on a local that starts as the parameter
            _, wt = self.scopes[0][name]
            copy = self.fresh(name)
            self.note("mut-param-as-local")
            self.scopes[-1][name] = (copy, wt)
            body.append(("let", copy, None, ("var", name), True, False))
        stmts, _ = self.block(_list(f.get("stmts", []), "the function's body"), "result")
        body += stmts
        self.scopes.pop()
        if not self.refusals and not _ends(body):
            self.refuse("unread-syntax", "a path through the function ends without a value")
        if not self.refusals:
            self.exec = lv.ExecFn(name=self.fn, params=params, ret_name=ret, ret=ret_vt, requires=[], ensures=[],
                                  decreases=[], body=body, attrs=[], line=0, ret_src=self.returns["rust"])

    def generics(self, g: dict) -> None:
        self.only(g, "the function's generics", "params", "where_clause")
        for param in _list(g.get("params", []), "the generic parameters"):
            kind, body = _one(param, "a generic parameter")
            name = body.get("ident") if isinstance(body, dict) else None
            if kind == "lifetime":
                continue
            if kind == "type":
                self.refuse("generics", f"the type parameter {name}")
                self.generic_types.add(name)
            elif kind == "const":
                self.refuse("generics", f"the const parameter {name}")
                self.scopes[0][name] = (name, BAD)
            else:
                self.refuse("unread-syntax", f"a generic parameter of the kind {kind}")
        for clause in _list(g.get("where_clause", []), "the `where` clause"):
            kind, _ = _one(clause, "a `where` clause")
            if kind != "lifetime":
                self.refuse("generics", "a `where` clause on a type")

    # --- types ---
    def type_(self, node, where: str) -> tuple:
        """(the reader's type, the printer's type) of a written type; (BAD, None) when anything in it is refused.
        `where` is "param", "result", "let" or "elem"."""
        before = self.bad
        wt, vt = self._type(node, where)
        return (BAD, None) if self.bad > before else (wt, vt)

    def _type(self, node, where: str) -> tuple:
        text = type_text(node)
        if isinstance(node, str):
            self.refuse("unread-type", node)
            return BAD, None
        kind, body = _one(node, "a type")
        if kind in ("paren", "reference", "slice", "path", "tuple"):
            body = _dict(body, f"a {kind} type")
        if kind == "paren":
            self.only(body, "a type in parentheses", "elem")
            return self._type(body.get("elem"), where)
        if kind == "reference":
            # a shared reference to a value that is read is that value: nothing in these rules can tell them apart
            self.only(body, "a reference type", "elem", "lifetime", "mut")
            if body.get("mut"):
                self.refuse("mut-ref-param" if where == "param" else "reference", text)
                return BAD, None
            self.note("shared-ref-as-value")
            return self._type(body.get("elem"), where)
        if kind == "slice":
            self.only(body, "a slice type", "elem")
            return self.seq(body.get("elem"), text)
        if kind == "path":
            return self.path_type(body, text)
        if kind == "tuple":
            self.only(body, "a tuple type", "elems")
            elems = _list(body.get("elems", []), "a tuple type's parts")
            if where == "result" and not elems:
                self.refuse("zero-returns", "the function returns ()")
            elif where == "result" and len(elems) == 2:
                (ta, va), (tb, vb) = self.type_(elems[0], "elem"), self.type_(elems[1], "elem")
                if BAD in (ta, tb):
                    return BAD, None
                if all(_named(t) or t == "bool" for t in (ta, tb)):
                    return ("pair", ta, tb), lv.VType("pair", text, parts=(va, vb))
                self.refuse("tuple", text)
            else:
                self.refuse("tuple", text)
            return BAD, None
        reason = {"array": "fixed-array", "impl_trait": "generics"}.get(kind, "unread-type")
        self.refuse(reason, text if kind in ("array", "impl_trait", "ptr", "trait_object", "bare_fn") else kind)
        return BAD, None

    def path_type(self, body: dict, text: str) -> tuple:
        self.only(body, "a path type", "segments", "leading_colon", "qself")
        names, args = [], None
        segments = _list(body.get("segments"), "a type's path")
        for k, seg in enumerate(segments):
            seg = _dict(seg, "a path segment")
            self.only(seg, "a path segment", "ident", "arguments")
            names.append(_str(seg.get("ident"), "a path segment's name"))
            if seg.get("arguments") is not None:
                args = seg["arguments"]
                if k != len(segments) - 1:
                    names.append("")                # arguments in the middle of a path: no rule below fits
        if not names:
            raise _Malformed("a type's path is empty")
        last, plain = names[-1], len(names) == 1
        if body.get("qself") is not None:
            self.refuse("unread-type", text)
        elif args is None and plain and last in lv._RANGE:
            self.note("machine-int-widened")
            return last, _vtype(last)
        elif args is None and plain and last == "bool":
            return "bool", lv.VType("bool", "bool")
        elif args is None and plain and last in self.generic_types:
            self.bad += 1                           # the parameter itself was refused
        elif args is not None and tuple(names) in VEC_PATHS:
            elem = self.type_argument(args, text)
            if elem is not None:
                return self.seq(elem, text)
        else:
            reason = {"f32": "float", "f64": "float", "char": "char", "String": "string", "str": "string",
                      "HashMap": "map", "BTreeMap": "map", "HashSet": "set", "BTreeSet": "set"}.get(last, "datatype")
            self.refuse(reason, text)
        return BAD, None

    def type_argument(self, args, text: str):
        """The one type between the angle brackets, or None after a refusal."""
        kind, body = _one(args, "a path's arguments")
        if kind == "angle_bracketed":
            body = _dict(body, "a path's arguments")
            self.only(body, "type arguments", "args", "colon2_token")
            inner = _list(body.get("args", []), "type arguments")
            if len(inner) == 1:
                akind, abody = _one(inner[0], "a type argument")
                if akind == "type":
                    return abody
        self.refuse("unread-type", text)
        return None

    def seq(self, elem, text: str) -> tuple:
        """A vector or a slice of the element type. t's sequences hold integers, or sequences of integers."""
        et, ev = self.type_(elem, "elem")
        if et == BAD:
            return BAD, None
        if et == "bool":
            self.refuse("seq-of-bool", text)
        elif _is_seq(et) and _is_seq(et[1]):
            self.refuse("nested-seq-depth", text)
        elif _is_seq(et) and et[1][0] == "u":
            # the printer states `>= 0` for the elements of one level only
            self.refuse("nested-unsigned", text)
        else:
            return ("seq", et), lv.VType("seq", text, elem=ev)
        return BAD, None

    def int_type(self, node) -> Optional[str]:
        """The integer type a cast names, or None; nothing is recorded."""
        while isinstance(node, dict) and isinstance(node.get("paren"), dict) and set(node["paren"]) == {"elem"}:
            node = node["paren"]["elem"]
        path = node.get("path") if isinstance(node, dict) and len(node) == 1 else None
        if not isinstance(path, dict) or set(path) != {"segments"}:
            return None
        segs = path["segments"]
        if isinstance(segs, list) and len(segs) == 1 and isinstance(segs[0], dict) and set(segs[0]) == {"ident"}:
            return _named(segs[0]["ident"])
        return None

    # --- the type an expression has by its own text ---
    def natural(self, node):
        """The type of an expression as far as its own text gives it: an integer type, "bool", UNK for a number
        with no suffix, ("seq", element), or None when the text alone does not say. Nothing is recorded and nothing
        is refused: this is how a number learns its type from what stands beside it."""
        if not isinstance(node, dict) or len(node) != 1:
            return None
        (kind, b), = node.items()
        if not isinstance(b, dict):
            return None
        if kind == "paren":
            return self.natural(b.get("expr"))
        if kind == "lit":
            text = b.get("int", b.get("byte"))
            if isinstance(text, str):
                got = _int_literal(text)
                return (got[1] or UNK) if got else None
            return "bool" if isinstance(b.get("bool"), bool) else None
        if kind == "path":
            names = _plain_names(b)
            if names and len(names) == 1:
                found = self.lookup(names[0])
                return found[1] if found and found[1] != BAD else None
            if names and len(names) == 2 and names[0] in lv._RANGE and names[1] in ("MAX", "MIN"):
                return names[0]
            return None
        if kind == "unary":
            inner, op = self.natural(b.get("expr")), b.get("op")
            if op == "*":
                return inner
            if op == "-":
                return inner if _is_int(inner) else None
            return "bool" if op == "!" and inner == "bool" else None
        if kind == "reference":
            return None if b.get("mut") else self.natural(b.get("expr"))
        if kind == "cast":
            return self.int_type(b.get("ty"))
        if kind == "binary":
            op = b.get("op")
            if op in ("+", "-", "*", "/", "%"):
                return self.natural_pair(b.get("left"), b.get("right"))
            return "bool" if op in ("==", "!=", "<", "<=", ">", ">=", "&&", "||") else None
        if kind == "index":
            base, index = self.natural(b.get("expr")), b.get("index")
            if not _is_seq(base):
                return None
            return base if isinstance(index, dict) and "range" in index else base[1]
        if kind == "method_call":
            name, recv, args = b.get("method"), self.natural(b.get("receiver")), b.get("args")
            if name in ("len", "is_empty"):
                return None if not _is_seq(recv) else "usize" if name == "len" else "bool"
            if name in ("clone", "to_owned", "to_vec"):
                return recv
            if name == "abs":
                return recv if _is_int(recv) else None
            if name in ("min", "max", "div_euclid", "rem_euclid") and isinstance(args, list) and len(args) == 1:
                return self.natural_pair(b.get("receiver"), args[0])
        if kind == "call":
            func, args = b.get("func"), b.get("args")
            names = _plain_names(func.get("path")) if isinstance(func, dict) and set(func) == {"path"} else None
            if names and names[-1] in ("min", "max") and isinstance(args, list) and len(args) == 2:
                return self.natural_pair(args[0], args[1])
        return None

    def natural_pair(self, left, right):
        a, b = self.natural(left), self.natural(right)
        return _merge(a, b) if all(t is None or _is_int(t) for t in (a, b)) else None

    def beside(self, left, right, want=None):
        """The integer type two operands of one operator share, when the text of either names it, else the type
        the place wants."""
        return _named(self.natural(left)) or _named(self.natural(right)) or _named(want)

    # --- expressions ---
    def value(self, node, want=None) -> tuple:
        """(the printer's tuple, the type) of an expression used as a value. `want` is the type the place names, for
        a number with no suffix. After a refusal anywhere inside, the type is BAD and the tuple is not printed."""
        before = self.bad
        natural = self.natural(node) if SELF_CHECK else None
        tup, ty = self._value(node, want)
        if self.bad > before:
            return tup, BAD
        if SELF_CHECK:
            assert ty != BAD and _refines(ty, natural), (node, ty, natural)
        return tup, ty

    def _value(self, node, want) -> tuple:
        kind, body = _one(node, "an expression")
        handler = _EXPRESSIONS.get(kind)
        if handler is None:
            return self.refuse("unread-syntax", f"the expression kind {kind}"), BAD
        return getattr(self, handler)(_dict(body, f"a {kind} expression"), want)

    def quiet_bad(self) -> tuple:
        """Something refused before is met again: no new refusal."""
        self.bad += 1
        return ("refused", "", ""), BAD

    def e_paren(self, b, want):
        self.only(b, "a parenthesized expression", "expr")
        tup, ty = self.value(b.get("expr"), want)
        return ("paren", tup), ty

    def e_lit(self, b, want):
        kind, text = _one(b, "a literal")
        if kind in ("int", "byte"):
            got = _int_literal(_str(text, "a number"))
            if got is None:
                return self.odd_number(text), BAD
            return self.number(got[0], got[1], want)
        if kind == "bool" and isinstance(text, bool):
            return ("bool", text), "bool"
        reason = {"str": "string", "byte_str": "string", "c_str": "string", "float": "float", "char": "char"}.get(kind)
        if reason is None:
            return self.refuse("unread-syntax", f"a literal of the kind {kind}"), BAD
        return self.refuse(reason, str(text)), BAD

    def odd_number(self, text: str) -> tuple:
        """A number token that is no integer. One with a float's suffix is a float: "a single INTEGER_LITERAL token
        which has a suffix and no radix indicator" (expressions/literal-expr.html, "Floating-point literal
        expressions")."""
        if _FLOAT_SUFFIX.fullmatch(text):
            return self.refuse("float", text)
        return self.refuse("unread-syntax", f"the number {text}")

    def number(self, value: int, suffix, want) -> tuple:
        """A number takes the type its suffix names, else the type the place names. It must fit that type: the
        compile that answers for a function lets a number that does not fit wrap. With no type named, it must fit
        every integer type a place could give it later."""
        ty = suffix or _named(want)
        self.note("machine-int-widened")
        if ty:
            lo, hi = lv._RANGE[ty]
            if not lo <= value <= hi:
                return self.refuse("literal-out-of-range", f"{value} as {ty}"), BAD
            if ty in _SIZE16 and not _SIZE16[ty][0] <= value <= _SIZE16[ty][1]:
                self.note("usize-as-64-bits")
            self.claims["literals"].append([value, ty])
            return ("int", value), ty
        if not -128 <= value <= 127 and not self.quiet:
            return self.refuse("literal-type", f"{value}: nothing here names its type"), BAD
        self.claims["literals"].append([value, None])
        return ("int", value), UNK

    def e_path(self, b, want):
        self.only(b, "a path", "segments", "leading_colon", "qself")
        names = _plain_names(b)
        text = _path_text(b)
        if names and len(names) == 1:
            found = self.lookup(names[0])
            if found is None:
                return self.refuse("datatype" if text in ("None", "Some", "Ok", "Err") else "const", text), BAD
            if found[1] == BAD:
                return self.quiet_bad()
            return ("var", found[0]), found[1]
        if names and len(names) == 2 and names[0] in lv._RANGE and names[1] in ("MAX", "MIN"):
            self.note("machine-int-widened")
            if names[0] in ("usize", "isize"):
                self.note("usize-as-64-bits")
            return ("int", lv._RANGE[names[0]][names[1] == "MAX"]), names[0]
        return self.refuse("const", text), BAD

    def e_unary(self, b, want):
        self.only(b, "a unary expression", "op", "expr")
        op, inner = _str(b.get("op"), "an operator"), b.get("expr")
        if op == "-":
            lit = inner.get("lit") if isinstance(inner, dict) and len(inner) == 1 else None
            if isinstance(lit, dict) and set(lit) == {"int"}:
                # `-128` is one number: read apart, 128 would not fit an i8
                got = _int_literal(_str(lit["int"], "a number"))
                if got is None:
                    return self.odd_number(lit["int"]), BAD
                return self.number(-got[0], got[1], want)
            tup, ty = self.value(inner, want)
            if ty != BAD and _leads_minus(tup):
                tup = ("paren", tup)
            return ("neg", tup), ty
        if op == "!":
            tup, ty = self.value(inner, "bool")
            if ty == BAD:
                return tup, BAD
            if ty != "bool":
                # on an integer `!` flips every bit
                return self.refuse("bitvector", "`!` on a value not known to be a boolean"), BAD
            return ("not", tup), "bool"
        if op == "*":
            tup, ty = self.value(inner, want)
            self.note("shared-ref-as-value")
            return tup, ty
        return self.refuse("unread-syntax", f"the operator {op}"), BAD

    def e_reference(self, b, want):
        self.only(b, "a reference expression", "expr", "mut")
        if b.get("mut"):
            return self.refuse("reference", "`&mut`"), BAD
        tup, ty = self.value(b.get("expr"), want)
        self.note("shared-ref-as-value")
        return tup, ty

    def e_binary(self, b, want):
        self.only(b, "a binary expression", "left", "op", "right")
        op, left, right = _str(b.get("op"), "an operator"), b.get("left"), b.get("right")
        if op in COMPOUND or op in BIT_OPS and op.endswith("="):
            return self.refuse("statement-as-value", f"`{op}` where a value is needed"), BAD
        if op in BIT_OPS:
            self.refuse("bitvector", f"`{op}`")
            self.quietly([left, right])
            return _NOTHING, BAD
        if op in ("&&", "||"):
            # Rust reads the right side only when the left has not settled it (expressions/operator-expr.html, "Lazy
            # boolean operators"), and so do Dafny's `&&` and `||` (DafnyRef, "Conjunction and Disjunction": "These
            # operators are short circuiting (from left to right)")
            sides = [self.value(left, "bool")[0], self.value(right, "bool")[0]]
            return ("and" if op == "&&" else "or", sides), "bool"
        if op in ("+", "-", "*", "/", "%"):
            lt, lty, rt, rty = self.operands(left, right, self.beside(left, right, want))
            return ("bin", op, lt, rt), _merge(lty, rty)
        if op in ("==", "!=", "<", "<=", ">", ">="):
            w = self.beside(left, right)
            if w is None:                       # two vectors: the elements of one written out learn from the other
                w = next((t for t in (self.natural(left), self.natural(right)) if _is_seq(t)), None)
            lt, lty, rt, rty = self.operands(left, right, w)
            if BAD not in (lty, rty) and op not in ("==", "!=") and not (_is_int(lty) and _is_int(rty)):
                # Rust orders vectors element by element and false before true; Dafny's `<` on sequences is "is a
                # proper prefix of"
                return self.refuse("ordering", f"`{op}` on values not known to be integers"), BAD
            return ("chain", [op], [lt, rt]), "bool"
        return self.refuse("unread-syntax", f"the operator {op}"), BAD

    def operands(self, left, right, w) -> tuple:
        """Read two operands that have one type in Rust, the left first: (left, its type, right, its type). `w` is
        the type the text names for them, if it names one. A number takes its type from the other side, so beside
        something refused it needs none, and no second refusal is raised for it."""
        if w is None:
            bare = self.bare_number(_unparen(left))
            if bare is not None and not -128 <= bare <= 127:
                self.quiet += 1
                try:
                    lt, lty = self.value(left)
                finally:
                    self.quiet -= 1
                rt, rty = self.value(right)
                if rty != BAD and not self.quiet:
                    lt, lty = self.refuse("literal-type", f"{bare}: nothing here names its type"), BAD
                return lt, lty, rt, rty
        lt, lty = self.value(left, w)
        if lty != BAD or w is not None:
            return (lt, lty) + self.value(right, w)
        self.quiet += 1
        try:
            return (lt, lty) + self.value(right)
        finally:
            self.quiet -= 1

    def e_cast(self, b, want, direct: bool = False):
        """`E as T`. `direct` says the cast is the whole of an index or of a slice's bound."""
        self.only(b, "a cast", "expr", "ty")
        operand, target = b.get("expr"), self.int_type(b.get("ty"))
        shown = type_text(b.get("ty"))
        bare = self.bare_number(operand)
        if bare is not None and target is not None:
            # A number with no suffix under `as`. Whether the compiler gives it the type i32 or the cast's own
            # type, its value is the number written when it fits both.
            self.note("machine-int-widened")
            if not lv._RANGE["i32"][0] <= bare <= lv._RANGE["i32"][1]:
                return self.refuse("literal-type", f"{bare} under `as {target}`"), BAD
            if not lv._RANGE[target][0] <= bare <= lv._RANGE[target][1]:
                return self.refuse("literal-out-of-range", f"{bare} as {target}"), BAD
            self.claims["literals"].append([bare, None])
            return ("cast", ("int", bare), _cast_type(target)), target
        tup, ty = self.value(operand)
        if ty == BAD:
            return tup, BAD
        source = _named(ty)
        said = source or ("bool" if ty == "bool" else "source type not known")
        if target is None or source is None:
            return self.refuse("as-cast", f"{said} as {shown}"), BAD
        (lo, hi), (tlo, thi) = lv._RANGE[source], lv._RANGE[target]
        sized = source != target and "size" in source + target
        if tlo <= lo and hi <= thi:                             # every value of the source is a value of the target
            if sized:
                self.note("usize-as-64-bits")
            self.claims["casts"].append([source, target])
            return ("cast", tup, _cast_type(target)), target
        if self.is_len(operand) and tlo <= 0 and lv._RANGE["isize"][1] <= thi:
            # a length is at most isize::MAX
            self.note("usize-as-64-bits")
            self.claims["casts"].append([source, target])
            return ("cast", tup, _cast_type(target)), target
        if direct and target == "usize" and lv._BITS[source] <= 64:
            # A negative index becomes one past any length, and Rust panics: t's own answer for a negative index.
            # No cast is written, so the printer sees the index as it is.
            self.note("index-cast")
            self.note("usize-as-64-bits")
            self.claims["casts"].append([source, target])
            return tup, target
        return self.refuse("as-cast", f"{source} as {target}"), BAD

    def bare_number(self, node) -> Optional[int]:
        """The value of `N` or `-N` written with no suffix, else None."""
        sign = 1
        if isinstance(node, dict) and set(node) == {"unary"} and isinstance(node["unary"], dict) \
                and set(node["unary"]) == {"op", "expr"} and node["unary"]["op"] == "-":
            sign, node = -1, node["unary"]["expr"]
        lit = node.get("lit") if isinstance(node, dict) and len(node) == 1 else None
        if not (isinstance(lit, dict) and set(lit) == {"int"} and isinstance(lit["int"], str)):
            return None
        got = _int_literal(lit["int"])
        return sign * got[0] if got and got[1] is None else None

    def is_len(self, node) -> bool:
        """Whether an expression is `X.len()`, in parentheses or not."""
        while isinstance(node, dict) and set(node) == {"paren"} and isinstance(node["paren"], dict):
            node = node["paren"].get("expr")
        call = node.get("method_call") if isinstance(node, dict) and len(node) == 1 else None
        return isinstance(call, dict) and call.get("method") == "len" and call.get("args") == [] \
            and "turbofish" not in call

    def position(self, node) -> tuple:
        """An index, or a bound of a slice. `E as usize` written as the whole of it is read by the rule for that."""
        if isinstance(node, dict) and set(node) == {"paren"} and isinstance(node["paren"], dict) \
                and set(node["paren"]) == {"expr"}:
            tup, ty = self.position(node["paren"]["expr"])
            return ("paren", tup), ty
        if isinstance(node, dict) and set(node) == {"cast"} and isinstance(node["cast"], dict):
            before = self.bad
            tup, ty = self.e_cast(node["cast"], "usize", direct=True)
            return tup, BAD if self.bad > before else ty
        return self.value(node, "usize")

    def e_index(self, b, want):
        self.only(b, "an index expression", "expr", "index")
        base, bty = self.value(b.get("expr"))
        index = b.get("index")
        if isinstance(index, dict) and set(index) == {"range"}:
            r = _dict(index["range"], "a range")
            self.only(r, "a range", "start", "end", "limits")
            limits = _str(r.get("limits"), "a range's limits")
            lo = self.position(r["start"])[0] if r.get("start") is not None else None
            hi = None
            if r.get("end") is not None:
                # `..=E` ends one past E. With `E as usize` read as E itself, E = -1 would end the slice at 0 where
                # Rust panics, so the rule for a cast that is the whole bound is not used there.
                hi = self.position(r["end"])[0] if limits == ".." else self.value(r["end"], "usize")[0]
            if limits == "..=" and hi is not None:
                hi = ("bin", "+", hi, ("int", 1))
            elif limits != "..":
                return self.refuse("unread-syntax", f"a range written with {limits}"), BAD
            self.claims["calls"].append("slice")
            if lo is not None and hi is not None:
                return ("method", base, "subrange", [lo, hi]), bty
            if lo is not None:
                return ("method", base, "skip", [lo]), bty
            return (("method", base, "take", [hi]) if hi is not None else base), bty
        at, _ = self.position(index)
        return ("index", base, at), bty[1] if _is_seq(bty) else None

    def e_tuple(self, b, want):
        self.only(b, "a tuple", "elems")
        self.refuse("tuple", "a tuple that is not the function's result")
        self.quietly(_list(b.get("elems", []), "a tuple's parts"))
        return ("refused", "", ""), BAD

    def e_field(self, b, want):
        self.only(b, "a field access", "base", "ident", "index")
        tup, ty = self.value(b.get("base"))
        if ty == BAD:
            return tup, BAD
        if "index" in b:
            return self.refuse("tuple", f"the field .{b['index']}"), BAD
        return self.refuse("datatype", f"the field .{b.get('ident')}"), BAD

    def e_if(self, b, want):
        self.only(b, "an `if`", "cond", "then_branch", "else_branch")
        if "else_branch" not in b and not _is_let(b.get("cond")):
            return self.refuse("statement-as-value", "an `if` with no `else` where a value is needed"), BAD
        return self.if_(b, "value", want)

    def e_block(self, b, want):
        self.only(b, "a block", "stmts", "label")
        if "label" in b:
            return self.refuse("label", f"'{b['label']}"), BAD
        stmts, ty = self.block(_list(b.get("stmts", []), "a block's statements"), "value", want)
        return ("block", stmts), ty

    def e_statement(self, b, want):
        """A statement where a value is needed: `x = 1`, `return`, `while`, `for`, `break`, `continue`."""
        return self.refuse("statement-as-value", "a statement where a value is needed"), BAD

    def e_loop(self, b, want):
        self.s_loop(b)
        return ("refused", "", ""), BAD

    def e_macro(self, b, want):
        self.only(b, "a macro", "path", "delimiter", "tokens", "semi_token")
        return self.refuse("macro", "::".join(_segments(b.get("path"), "a macro's path")) + "!"), BAD

    def e_closure(self, b, want):
        return self.refuse("closure", "a closure"), BAD

    def e_match(self, b, want):
        return self.refuse("match", "a `match`"), BAD

    def e_struct(self, b, want):
        return self.refuse("struct", _path_text(b.get("path")) if isinstance(b.get("path"), dict) else "a struct"), BAD

    def e_unsafe(self, b, want):
        return self.refuse("unsafe", "an unsafe block"), BAD

    def e_let(self, b, want):
        return self.refuse("if-let", "a `let` in a condition"), BAD

    def e_try(self, b, want):
        self.only(b, "a `?` expression", "expr")
        self.value(b.get("expr"))
        return self.refuse("try", "`?`"), BAD

    def e_array(self, b, want):
        self.only(b, "an array", "elems")
        self.refuse("fixed-array", "an array written out")
        self.quietly(_list(b.get("elems", []), "an array's elements"))
        return ("refused", "", ""), BAD

    def e_repeat(self, b, want):
        self.only(b, "an array", "expr", "len")
        self.refuse("fixed-array", "an array written as [x; n]")
        self.quietly([b.get("expr"), b.get("len")])
        return ("refused", "", ""), BAD

    def e_range(self, b, want):
        self.only(b, "a range", "start", "end", "limits")
        self.refuse("range", "a range that is not the range of a `for` or an index")
        self.quietly([b[k] for k in ("start", "end") if b.get(k) is not None])
        return ("refused", "", ""), BAD

    # --- methods and calls ---
    def e_method_call(self, b, want):
        """A method with its plain Rust meaning. The receiver is read first, then the name is judged, then the
        arguments: that is the order of the text, and the refusals keep it."""
        self.only(b, "a method call", "receiver", "method", "args", "turbofish")
        name = _str(b.get("method"), "a method's name")
        args = _list(b.get("args"), "a method's arguments")
        over = _unparen(b.get("receiver"))
        if name in ITERATOR and isinstance(over, dict) and set(over) == {"range"} and isinstance(over["range"], dict):
            # `(a..b).rev()` and the like: one cause, so one refusal, and not a second one for the range
            self.refuse("iterator", f".{name}() on a range")
            self.quietly([over["range"][k] for k in ("start", "end") if over["range"].get(k) is not None] + args)
            return _NOTHING, BAD
        recv, rty = self.value(b.get("receiver"))
        if name not in METHODS:
            self.refuse("iterator" if name in ITERATOR else "datatype" if name in OPTION else "std-method", f".{name}()")
            self.quietly(args)
            return _NOTHING, BAD
        if rty == BAD:                                      # a name that is read, on something refused before
            self.quietly(args)
            return _NOTHING, BAD
        if "turbofish" in b or len(args) != METHODS[name]:
            self.refuse("std-method", f".{name}() with type arguments" if "turbofish" in b
                        else f".{name}() with {len(args)} arguments")
            self.quietly(args)
            return _NOTHING, BAD
        if name == "push":
            self.refuse("statement-as-value", ".push() where a value is needed")
            self.quietly(args)
            return _NOTHING, BAD
        if name == "pop":
            return self.refuse("datatype", ".pop() gives an Option"), BAD
        if name in ("len", "is_empty"):
            if not _is_seq(rty):
                return self.refuse("std-method", f".{name}() on a value not known to be a vector"), BAD
            self.claims["calls"].append(name)
            size = ("method", recv, "len", [])
            return (size, "usize") if name == "len" else (("chain", ["=="], [size, ("int", 0)]), "bool")
        if name in ("clone", "to_owned", "to_vec"):
            # a copy of an integer, a boolean or a vector of them is the same value
            self.claims["calls"].append(name)
            return recv, rty
        if name == "abs":
            self.claims["calls"].append(name)
            return ("method", recv, "abs", []), rty
        arg, aty = self.value(args[0], self.beside(b.get("receiver"), args[0], want))
        if aty == BAD:
            return _NOTHING, BAD
        if name in ("min", "max"):
            if not (_is_int(rty) and _is_int(aty)):
                return self.refuse("ordering", f".{name}() on values not known to be integers"), BAD
            self.claims["calls"].append(name)
            return ("call", f"std::cmp::{name}", [recv, arg]), _merge(rty, aty)
        self.claims["calls"].append(name)
        return ("euclid", "/" if name == "div_euclid" else "%", recv, arg), _merge(rty, aty)

    def e_call(self, b, want):
        self.only(b, "a call", "func", "args")
        args = _list(b.get("args"), "a call's arguments")
        func = b.get("func")
        path = func.get("path") if isinstance(func, dict) and set(func) == {"path"} else None
        if not isinstance(path, dict):
            before = self.bad
            self.value(func)
            if self.bad == before:
                self.refuse("std-call", "a call of a value")
            self.quietly(args)
            return _NOTHING, BAD
        self.only(path, "a path", "segments", "leading_colon", "qself")
        names, text = _plain_names(path), _path_text(path)
        if names and names[0] == rust_syntax.MARK:
            return self.opened(names, args, want)
        vec = self.vec_path(path)
        if vec is not None:
            return self.vec_call(vec[0], vec[1], args, want, text)
        if names and len(names) == 1:
            found = self.lookup(names[0])
            if found is not None and found[1] == BAD:           # a closure, or whatever it was, refused before
                self.bad += 1
                self.quietly(args)
                return _NOTHING, BAD
            if found is None and (names[0] in self.file.functions or names[0] in self.local_fns):
                self.refuse("calls-other-method", names[0])
                self.quietly(args)
                return _NOTHING, BAD
            if found is None and names[0] in ("Some", "Ok", "Err"):
                self.refuse("datatype", text)
                self.quietly(args)
                return _NOTHING, BAD
        if names and names[-1] in ("min", "max") and self.standard_order(names) and len(args) == 2:
            # std::cmp::min and max (doc.rust-lang.org/std/cmp/fn.min.html, fn.max.html) on integers
            first, fty, second, sty = self.operands(args[0], args[1], self.beside(args[0], args[1], want))
            if BAD in (fty, sty):
                return _NOTHING, BAD
            if not (_is_int(fty) and _is_int(sty)):
                return self.refuse("ordering", f"{text}() on values not known to be integers"), BAD
            self.claims["calls"].append("cmp::" + names[-1])
            return ("call", "std::cmp::" + names[-1], [first, second]), _merge(fty, sty)
        self.refuse("std-call", text)
        self.quietly(args)
        return _NOTHING, BAD

    def standard_order(self, names: list) -> bool:
        """Whether a path to `min` or `max` is the function of std::cmp: written whole, or through an import of the
        file that gives the first name no other meaning."""
        if len(names) == 3:
            return names[0] in ("std", "core") and names[1] == "cmp"
        if len(names) == 2:
            return names[0] == "cmp" and self.file.standard("cmp", ("std", "cmp"), ("core", "cmp"))
        return len(names) == 1 and self.lookup(names[0]) is None \
            and self.file.standard(names[0], ("std", "cmp", names[0]), ("core", "cmp", names[0]))

    def vec_path(self, path: dict) -> Optional[tuple]:
        """("new" or "with_capacity", the type arguments or None) when a path is Vec::new or Vec::with_capacity, as
        `Vec::new`, `Vec::<T>::new` or with the module written out."""
        if set(path) != {"segments"} or not isinstance(path["segments"], list):
            return None
        names, given, segments = [], None, path["segments"]
        for k, seg in enumerate(segments):
            if not isinstance(seg, dict) or not isinstance(seg.get("ident"), str):
                return None
            extra = set(seg) - {"ident"}
            if extra == {"arguments"} and seg["ident"] == "Vec" and k == len(segments) - 2:
                given = seg["arguments"]
            elif extra:
                return None
            names.append(seg["ident"])
        if tuple(names[:-1]) in VEC_PATHS and names[-1] in ("new", "with_capacity"):
            return names[-1], given
        return None

    def vec_call(self, which: str, given, args: list, want, text: str) -> tuple:
        """Vec::new() is the empty vector (doc.rust-lang.org/std/vec/struct.Vec.html, "Constructs a new, empty
        `Vec<T>`"), and so is Vec::with_capacity(n): the capacity is room set aside, not a length."""
        elem = want[1] if _is_seq(want) else None
        if given is not None:
            node = self.type_argument(given, text)
            if node is None:
                return _NOTHING, BAD
            read, _ = self.seq(node, text)
            if read == BAD:
                return _NOTHING, BAD
            elem = read[1]
        if len(args) != (0 if which == "new" else 1):
            self.refuse("std-call", f"{text}() with {len(args)} arguments")
            self.quietly(args)
            return _NOTHING, BAD
        if which == "with_capacity":
            self.value(args[0], "usize")
            self.note("capacity-dropped")
        self.claims["calls"].append("Vec::" + which)
        return ("call", "Vec::new", []), ("seq", elem)

    def opened(self, names: list, args: list, want) -> tuple:
        """A standard macro the grammar helper opened: a call to the reserved path with the macro's arguments."""
        which = names[1] if len(names) == 2 else None
        if which not in rust_syntax.OPENED:
            raise _Malformed("a call to the reserved name that the grammar helper does not write")
        if which in ASSERTS:
            # Where it fails the function has no answer; its text and its arguments are not read
            return self.refuse("assert", which + "!"), BAD
        if which in PANICS:
            return self.refuse("panic", which + "!"), BAD
        if which == "vec_repeat":
            self.refuse("vec-repeat", "vec![x; n]")
            self.quietly(args)
            return _NOTHING, BAD
        elem = want[1] if _is_seq(want) else None
        if not (_named(elem) or _is_seq(elem)):
            elem = next((t for t in map(self.natural, args) if _named(t) or _is_seq(t)), None)
        parts, ety = [], None
        for arg in args:
            tup, ty = self.value(arg, elem)
            parts.append(tup)
            ety = _join(ety, ty)
        if ety == BAD:
            return _NOTHING, BAD
        if not args and _is_seq(want):
            ety = want[1]
        if ety == "bool":
            return self.refuse("seq-of-bool", "vec! of booleans"), BAD
        if _is_seq(ety) and _is_seq(ety[1]):
            return self.refuse("nested-seq-depth", "vec! nested more than two deep"), BAD
        self.claims["calls"].append("vec!")
        return ("seqlit", parts), ("seq", ety)

    # --- statements ---
    def block(self, stmts: list, mode: str, want=None) -> tuple:
        """The statements of one block, in a scope of their own. `mode` says what the block is for: "result" (its
        last expression is the function's answer), "unit" (nothing is left over), or "value" (its last expression
        is the block's value, and only `let`s may stand before it). The printer's statements, and the type of the
        value when there is one."""
        out, ty, valued, before = [], None, False, self.bad
        self.scopes.append({})
        try:
            for k, stmt in enumerate(stmts):
                kind, body = _one(stmt, "a statement")
                if kind == "let":
                    out += self.s_let(_dict(body, "a `let`"), mode)
                elif kind == "macro":
                    self.e_macro(_dict(body, "a macro"), None)
                elif kind == "item":
                    ikind, ibody = _one(body, "an item")
                    name = ibody.get("ident") if isinstance(ibody, dict) else None
                    self.refuse("nested-item", f"{ikind} {name}" if isinstance(name, str) else ikind)
                elif kind == "expr":
                    pair = _list(body, "an expression statement")
                    if len(pair) != 2 or not isinstance(pair[1], bool):
                        raise _Malformed("an expression statement is not an expression and a mark")
                    tail = k == len(stmts) - 1 and not pair[1]
                    got, t = self.statement(pair[0], pair[1], tail, mode, want)
                    out += got
                    if tail:
                        ty, valued = t, True
                else:
                    self.refuse("unread-syntax", f"the statement kind {kind}")
        finally:
            self.scopes.pop()
        if mode == "value" and not valued and self.bad == before:
            self.refuse("statement-as-value", "a block with no value at its end where a value is needed")
        return out, ty

    def statement(self, node, semi: bool, tail: bool, mode: str, want) -> tuple:
        """One expression standing as a statement. `tail` says it is the block's last and has no semicolon."""
        kind, body = _one(node, "an expression")
        if mode == "value":
            if not tail:
                self.refuse("statement-as-value", "a statement in a block that is used as a value")
                return [], BAD
            tup, ty = self.value(node, want)
            return [("expr", tup)], ty
        if kind in _STATEMENTS:
            return getattr(self, _STATEMENTS[kind])(_dict(body, f"a {kind} expression")), None
        if kind == "binary" and isinstance(body, dict) and (body.get("op") in COMPOUND
                                                            or body.get("op") in BIT_OPS and body["op"].endswith("=")):
            return self.s_compound(body), None
        if kind == "method_call" and isinstance(body, dict) and (body.get("method") == "push"
                                                                 or body.get("method") == "pop" and semi):
            return self.s_push(body), None
        if kind == "if":
            b = _dict(body, "an `if`")
            if mode == "result" and tail and "else_branch" in b:
                return [("expr", self.if_(b, "result", None)[0])], None
            return [("exprstmt", self.if_(b, "unit", None)[0])], None
        if kind == "block":
            b = _dict(body, "a block")
            self.only(b, "a block", "stmts", "label")
            if "label" in b:
                self.refuse("label", f"'{b['label']}")
            inner = _list(b.get("stmts", []), "a block's statements")
            if mode == "result" and tail:
                return [("expr", ("block", self.block(inner, "result")[0]))], None
            return [("exprstmt", ("block", self.block(inner, "unit")[0]))], None
        if mode == "result" and tail:
            return [("expr", self.result_value(node))], None
        before = self.bad
        self.value(node)
        if self.bad == before:
            self.refuse("unused-value", f"a {kind} expression whose value is not used")
        return [], None

    def result_value(self, node):
        """The value the function answers with, read against the result's type."""
        result = self.result
        if result == BAD:                           # the result's type was refused: a number here needs no type
            self.quietly([node])
            return _NOTHING
        if isinstance(result, tuple) and result[0] == "pair":
            inner = _unparen(node)
            pair = inner.get("tuple") if isinstance(inner, dict) and set(inner) == {"tuple"} else None
            elems = pair.get("elems") if isinstance(pair, dict) else None
            if isinstance(elems, list) and len(elems) == 2:
                self.only(pair, "a tuple", "elems")
                return ("tuple", [self.value(elems[0], result[1])[0], self.value(elems[1], result[2])[0]])
            before = self.bad
            tup, _ = self.value(node)
            if self.bad == before:
                self.refuse("tuple", "a pair that is not written out as (a, b)")
            return tup
        return self.value(node, result)[0]

    def if_(self, b, mode: str, want) -> tuple:
        self.only(b, "an `if`", "cond", "then_branch", "else_branch")
        if _is_let(b.get("cond")):
            return self.refuse("if-let", "an `if let`"), BAD
        cond, _ = self.value(b.get("cond"), "bool")
        then, tty = self.block(_list(b.get("then_branch"), "an `if`'s branch"), mode, want)
        other, oty = None, None
        if "else_branch" in b:
            kind, body = _one(b["else_branch"], "an `else`")
            body = _dict(body, "an `else`")
            if kind == "block":
                self.only(body, "a block", "stmts")
                other, oty = self.block(_list(body.get("stmts", []), "a block's statements"), mode, want)
            elif kind == "if":
                inner, oty = self.if_(body, mode, want)
                other = [("exprstmt" if mode == "unit" else "expr", inner)]
            else:
                raise _Malformed("an `else` that is neither a block nor an `if`")
        return ("if", cond, then, other), _join(tty, oty) if mode == "value" else None

    def s_let(self, b, mode: str) -> list:
        """`let`: the value is read before the name is bound, so `let x = x + 1` reads the outer x."""
        before = self.bad
        self.only(b, "a `let`", "pat", "init")
        name, mut, ty_node, others = self.pattern(b.get("pat"), "a `let`")
        wt, vt = self.type_(ty_node, "let") if ty_node is not None else (None, None)
        tup, ity, init = None, None, b.get("init")
        if init is not None:
            init = _dict(init, "a `let`'s value")
            self.only(init, "a `let`'s value", "expr", "diverge")
            if "diverge" in init and self.bad == before:
                self.refuse("pattern", "`let ... else`")
            if wt == BAD:                                   # the declared type was refused: a number needs none
                self.quietly([init.get("expr")])
            else:
                tup, ity = self.value(init.get("expr"), wt)
        elif mode == "value" and self.bad == before:
            self.refuse("statement-as-value", "a `let` with no value in a block that is used as a value")
        if name is None or self.bad > before:
            for other in ([name] if name is not None else others):
                self.bind(other, BAD)
            return []
        if ty_node is None and _named(ity) and tup[0] != "cast":
            # No type is written and none is printed, but the printer must know an unsigned value from a signed one
            # for `/` and `%`: the type found for the value goes with it as a cast that changes nothing.
            tup = ("cast", tup, _cast_type(ity))
        return [("let", self.bind(name, wt if ty_node is not None else ity), vt, tup, mut, False)]

    def target(self, node) -> tuple:
        """(the printer's place, the type of its value) for what is assigned to: a variable, or one element of a
        variable. (None, BAD) after a refusal, and for a variable that was refused before."""
        kind, body = _one(node, "an assignment's target")
        body = _dict(body, "an assignment's target")
        path = body if kind == "path" else None
        if kind == "index":
            self.only(body, "an index expression", "expr", "index")
            inner = body.get("expr")
            path = inner.get("path") if isinstance(inner, dict) and set(inner) == {"path"} else None
        names = _plain_names(path)
        found = self.lookup(names[0]) if names and len(names) == 1 else None
        sliced = kind == "index" and isinstance(body.get("index"), dict) and set(body["index"]) == {"range"}
        if kind not in ("path", "index") or found is None or sliced:
            before = self.bad
            self.value(node)                                # for what is refused inside it
            if self.bad == before:
                self.refuse("assign-target", "a slice" if sliced else "an element of something that is not a variable"
                            if kind == "index" else f"the {kind} expression")
            return None, BAD
        if found[1] == BAD:
            self.bad += 1
            if kind == "index":
                self.quietly([body.get("index")])
            return None, BAD
        if kind == "path":
            return ("var", found[0]), found[1]
        at, _ = self.position(body.get("index"))
        return ("index", ("var", found[0]), at), found[1][1] if _is_seq(found[1]) else None

    def s_assign(self, b) -> list:
        self.only(b, "an assignment", "left", "right")
        before = self.bad
        place, ty = self.target(b.get("left"))
        if place is None:
            self.quietly([b.get("right")])
            return []
        tup, _ = self.value(b.get("right"), ty)
        return [("assign", place, tup)] if self.bad == before else []

    def s_compound(self, b) -> list:
        """`x += e` is `x = x + e`: the place is read once here and written twice in the text, and reading it has
        no effect."""
        self.only(b, "a compound assignment", "left", "op", "right")
        op, before = b["op"], self.bad
        if op not in COMPOUND:
            self.refuse("bitvector", f"`{op}`")
            self.quietly([b.get("left"), b.get("right")])
            return []
        place, ty = self.target(b.get("left"))
        if place is None:
            self.quietly([b.get("right")])
            return []
        tup, _ = self.value(b.get("right"), ty)
        return [("assign", place, ("bin", COMPOUND[op], place, tup))] if self.bad == before else []

    def s_push(self, b) -> list:
        """`v.push(x);` and `v.pop();` on a variable. A pop on an empty vector changes nothing
        (doc.rust-lang.org/std/vec/struct.Vec.html, "Removes the last element from a vector and returns it, or
        `None` if it is empty")."""
        self.only(b, "a method call", "receiver", "method", "args", "turbofish")
        name, args, before = b["method"], _list(b.get("args"), "a method's arguments"), self.bad
        place, ty = self.target(b.get("receiver"))
        if place is None:
            self.quietly(args)
            return []
        if place[0] != "var" or not (ty is None or _is_seq(ty)):
            self.refuse("assign-target", f".{name}() on something that is not a variable holding a vector")
            self.quietly(args)
            return []
        if "turbofish" in b or len(args) != METHODS[name]:
            self.refuse("std-method", f".{name}() with type arguments" if "turbofish" in b
                        else f".{name}() with {len(args)} arguments")
            self.quietly(args)
            return []
        self.claims["calls"].append(name)
        if name == "pop":
            return [("exprstmt", ("method", place, "pop", []))]
        tup, aty = self.value(args[0], ty[1] if _is_seq(ty) else None)
        if aty == "bool":
            self.refuse("seq-of-bool", "a boolean pushed to a vector")
        elif _is_seq(aty) and _is_seq(aty[1]):
            self.refuse("nested-seq-depth", "a vector of vectors pushed to a vector")
        return [("exprstmt", ("method", place, "push", [tup]))] if self.bad == before else []

    def s_return(self, b) -> list:
        self.only(b, "a `return`", "expr")
        if b.get("expr") is None:
            if self.result == BAD:                          # the function returns nothing, and that was refused
                self.bad += 1
            else:
                self.refuse("unread-syntax", "a `return` with no value")
            return []
        return [("return", self.result_value(b["expr"]))]

    def s_while(self, b) -> list:
        self.only(b, "a `while`", "cond", "body", "label")
        if "label" in b:
            self.refuse("label", f"'{b['label']}")
        if _is_let(b.get("cond")):
            self.refuse("while-let", "a `while let`")
            return []
        cond, _ = self.value(b.get("cond"), "bool")
        body, _ = self.block(_list(b.get("body"), "a loop's body"), "unit")
        return [("while", cond, {"invariant": [], "decreases": []}, body, 0)]

    def s_for(self, b) -> list:
        """`for i in a..b`: the two ends are read once, before the loop, and `i` counts up from the first while it
        is below the second. The printer writes it as a `while`."""
        self.only(b, "a `for`", "pat", "expr", "body", "label")
        before = self.bad
        if "label" in b:
            self.refuse("label", f"'{b['label']}")
        name, mut, ty_node, others = self.pattern(b.get("pat"), "a `for`")
        if name is not None and (mut or ty_node is not None):
            self.refuse("pattern", f"`mut {name}` in a `for`" if mut else "a typed pattern in a `for`")
            name, others = None, [name]
        lo = hi = vty = None
        over = _unparen(b.get("expr"))
        r = over.get("range") if isinstance(over, dict) and set(over) == {"range"} else None
        if isinstance(r, dict) and r.get("start") is not None and r.get("end") is not None \
                and r.get("limits") in ("..", "..="):
            self.only(r, "a range", "start", "end", "limits")
            lo, lot, hi, hit = self.operands(r["start"], r["end"], self.beside(r["start"], r["end"]))
            vty = _merge(lot, hit)
            if r["limits"] == "..=":
                hi = ("bin", "+", hi, ("int", 1))
        elif isinstance(r, dict):
            self.refuse("range", "a `for` over a range with an open end")
            self.quietly([r[k] for k in ("start", "end") if r.get(k) is not None])
        else:
            mark = self.bad
            self.value(b.get("expr"))
            if self.bad == mark:
                self.refuse("iterator", "a `for` over something that is not a range")
        self.scopes.append({})
        try:
            own = None
            if name is None or self.bad > before:
                for other in ([name] if name is not None else others):
                    self.bind(other, BAD)
            else:
                own = self.bind(name, vty, with_end=True)
            body, _ = self.block(_list(b.get("body"), "a loop's body"), "unit")
        finally:
            self.scopes.pop()
        if own is None or self.bad > before:
            return []
        spec = {"invariant": [], "decreases": [], "no_head_invariant": True}
        if _named(vty):
            spec["var_type"] = _vtype(vty)
        return [("for", own, lo, hi, spec, body, 0)]

    def s_loop(self, b) -> list:
        self.only(b, "a `loop`", "body", "label")
        self.refuse("loop", "a `loop`")
        self.block(_list(b.get("body"), "a loop's body"), "unit")
        return []

    def s_break(self, b) -> list:
        self.refuse("break", "a `break`")
        return []

    def s_continue(self, b) -> list:
        self.refuse("continue", "a `continue`")
        return []


# ------------------------------------------------------------------------------------------------ reading --

def _walk(tree, fn: str) -> _Walk:
    """Read one function of a tree. Nothing is raised for a tree of any shape: what is not read is a refusal."""
    walk = _Walk(fn)
    try:
        walk.run(tree)
    except RecursionError:
        walk.refusals = [("too-deep", "the function is nested more deeply than the reader follows")]
    except _Malformed as e:
        walk.refusals.append(("unread-syntax", f"the tree is not in the grammar helper's format: {e}"))
    except (TypeError, KeyError, AttributeError, IndexError, ValueError) as e:
        if SELF_CHECK:
            raise
        walk.refusals.append(("reader-fault", f"the walk failed ({type(e).__name__})"))
    if walk.refusals:
        walk.exec = None
    return walk


def read(tree, fn: str) -> Reading:
    """Read the function `fn` of a tree that t/rust_syntax.py gave."""
    walk = _walk(tree, fn)
    refusals, rewrites, text = list(walk.refusals), set(walk.rewrites), None
    if not refusals:
        vf = lv.VerusFile({}, {fn: walk.exec}, set(), set(), {}, [])
        try:
            done = lv._render_file(vf, fn, origin=ORIGIN, contract_free=True)
            text, rewrites = done.dafny, rewrites | set(done.rewrites)
        except lv.VerusRefusal as e:
            # `/` and `%` are the printer's to judge: it knows which operands are unsigned. Any other refusal of
            # its own means the walk let something through that it should have refused.
            if e.reason != "exec-signed-div" and SELF_CHECK:
                raise
            refusals.append((e.reason, e.detail) if e.reason == "exec-signed-div"
                            else ("verus-unparsed", f"{e.reason}: {e.detail}"))
        except RecursionError:
            refusals.append(("too-deep", "the function is nested more deeply than the printer follows"))
        except (TypeError, KeyError, AttributeError, IndexError, ValueError, AssertionError) as e:
            if SELF_CHECK:
                raise
            refusals.append(("verus-unparsed", f"the printer failed ({type(e).__name__})"))
    return Reading(fn, text, refusals[0] if refusals else None, refusals, sorted(rewrites), walk.params,
                   walk.returns, walk.claims)


def render(source: str, fn: str) -> Reading:
    """Read the function `fn` of a Rust file's text. Raises rust_syntax.Unavailable when the grammar helper is not
    built here."""
    try:
        tree = rust_syntax.parse(source)
    except rust_syntax.NotParsed as e:
        refusal = ("not-parsed", str(e))
        return Reading(fn, None, refusal, [refusal])
    return read(tree, fn)


def _lifted(path: Path, out_dir: Path, timeout_s: float) -> tuple:
    """(the task, the lifter's rule names, None) for a text the reader wrote, or (None, [], (reason, detail))."""
    done = lifter.lift_file(path, out_dir, timeout_s=timeout_s, force=True, skip_check=True)
    stopped = done.resolve_refusal or done.parse_refusal or next((m.refusal for m in done.methods if m.refusal), None)
    if stopped:
        return None, [], (stopped.reason, f"{stopped.token} (line {stopped.line} of the Dafny text)")
    if len(done.methods) != 1:
        return None, [], ("error", f"the lifter gave {len(done.methods)} programs for one function")
    (method,) = done.methods
    faults = check_wf.check_wf(method.task)
    if faults:
        return None, [], ("check-wf-failed", "; ".join(map(str, faults)))
    return method.task, [r.rule for r in method.record.rewrites] if method.record else [], None


def lift(source: str, fn: str, out_dir: Path, timeout_s: float = 120.0, tree: Optional[dict] = None) -> dict:
    """Read the function `fn` of a Rust file's text and take the reading on to a `t` program. `tree` is the file's tree
    for a caller that has it. The Dafny text and what t/lifter.py writes go to `out_dir`; a result from an earlier run
    there is not used again. `timeout_s` is the time each run of Dafny gets.

    `outcome` is "lifted", with `task`, or "refused", with `reason`, `detail` and the `stage` that refused: "syntax" (the
    file does not parse), "reader" or "lifter". `refusals` holds all of the reader's. A refusal of the lifter keeps the
    lifter's own reason; "no-dafny" says nothing of the function, only that Dafny is not installed here. `rewrites` are
    the reader's rule names and then the lifter's. Raises rust_syntax.Unavailable as `render` does."""
    reading = render(source, fn) if tree is None else read(tree, fn)
    result = {"fn": fn, "outcome": "refused", "stage": None, "reason": None, "detail": None,
              "refusals": [list(pair) for pair in reading.refusals], "rewrites": list(reading.rewrites),
              "dafny": reading.dafny, "task": None, "params": reading.params, "returns": reading.returns}
    if reading.dafny is None:
        reason, detail = reading.refusal
        return dict(result, stage="syntax" if reason == "not-parsed" else "reader", reason=reason, detail=detail)
    if not dafny.DAFNY:
        return dict(result, stage="lifter", reason="no-dafny", detail=dafny._DAFNY_WHY)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{fn}.dfy"
    path.write_text(reading.dafny, encoding="utf-8", newline="\n")
    task, rules, stopped = _lifted(path, out_dir, timeout_s)
    if stopped:
        return dict(result, stage="lifter", reason=stopped[0], detail=stopped[1])
    return dict(result, outcome="lifted", task=task, rewrites=list(dict.fromkeys(result["rewrites"] + rules)))


def main(argv: list) -> int:
    ap = argparse.ArgumentParser(prog="python3 t/lift_rust.py", description=__doc__.split("\n\n")[0])
    ap.add_argument("file", type=Path, metavar="FILE.rs")
    ap.add_argument("--fn", required=True, metavar="NAME", help="the function to read")
    ap.add_argument("--out", type=Path, metavar="DIR", help="take the reading on through Dafny, keep the files here, "
                                                            "and print the t program")
    a = ap.parse_args(argv)
    try:
        source = a.file.read_text(encoding="utf-8")
        if a.out is None:
            reading = render(source, a.fn)
            text, refusals = reading.dafny, reading.refusals
        else:
            r = lift(source, a.fn, a.out)
            if r["reason"] == "no-dafny":
                print(f"lift_rust: {r['detail']}", file=sys.stderr)
                return 2
            text = surface.print_task(r["task"]) if r["task"] else None
            refusals = r["refusals"] or [(r["reason"], r["detail"])]
    except (OSError, UnicodeDecodeError, rust_syntax.Unavailable) as e:
        print(f"lift_rust: {e}", file=sys.stderr)
        return 2
    if text is None:
        for reason, detail in refusals:
            print(f"refused: {reason}: {detail}", file=sys.stderr)
        return 1
    print(text.rstrip("\n"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
