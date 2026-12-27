"""The task in a model's reply: which block holds it, and its declarations in any order.

Both are about how an answer is written down and never about what it says. The language's own parser decides, here as
everywhere; this file only asks it about the text the model meant.

The block. A reply often thinks aloud: a fenced fragment first (a spec function being tried out), the whole task in a
later fence. Only the first fence was read. Of 2,130 recorded replies of five earlier runs (t/runs, t/out) 592 do
not parse, and in 43 of those a later fence holds a whole task. When the first block is no task, the last block that is
one is read; a first block that parses is read as before.

The order. `t` has one: datatypes, the format line, the gate, the task's head, its spec functions, the body (SPEC.md,
Task). The languages models learned from do not: "Items may be defined in any order" (Rust Reference, items.decl-order,
https://doc.rust-lang.org/reference/items.html). A spec function written above the task or below its body was refused as
text that does not parse: in three recorded runs of `dawnr verify` on Rust that is over 400 refusals. When the parser
refuses a text, its declarations are cut out, each as it was written, put in `t`'s order and given to the same parser.
Nothing is added, dropped or reworded, so no text can come to mean something it does not say; text that is wrong in any
other way is refused with the parser's first message, about the text as the model wrote it.

Two more of the same kind, in a text that parses, each of which the well-formed check always refuses and each with one
reading. A spec function may call itself and earlier ones (SPEC.md): one that stands above a function it calls is moved
below it. And a constructor written without its type is that constructor when one datatype has it and nothing else in the
task has the name, which is Dafny's own reading ("look for unambiguous datatype constructor", Dafny Reference Manual
4.8.3, https://dafny.org/dafny/DafnyRef/DafnyRef). Of 868 recorded specifications 274 broke a rule of the language, and
56 of them only the first of these. A task the check accepts is never touched."""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import spec_experiment as se                                    # noqa: E402
import surface                                                  # noqa: E402

FENCES = re.compile(r"^[ \t]*```[^\n`]*\n(.*?)^[ \t]*```", re.S | re.M)
ONCE = ("format", "gate", "head", "body")
ORDER = ("datatype", "format", "gate", "head", "helper", "body")


class _Pieces(surface.Parser):
    """The declarations of a text in the order they stand, as [(kind, text)]."""

    def pieces(self) -> list[tuple[str, str]]:
        out = []
        while not self.at("eof"):
            start = self.tok.pos
            kind = self._one()
            out.append((kind, self.source[start:self.tok.pos]))
        return out

    def _one(self) -> str:
        if self.at("kw", "datatype"):
            self.datatype_decl()
            return "datatype"
        if self.opt("kw", "t"):
            self.eat("nat")
            return "format"
        if self.opt("kw", "gate"):
            self.name()
            return "gate"
        if self.at("kw", "spec"):
            self.spec_fun()
            return "helper"
        if self.at_method():
            self.method()
            return "helper"
        if self.at_lemma():
            self.lemma()
            return "helper"
        if self.at_inline_fun():
            self.inline_fun()
            return "helper"
        if self.at("kw", "task"):
            self._head()
            return "head"
        self.block()
        return "body"

    def _head(self) -> None:
        """The task's line and its clauses, read as `Parser.program` reads them."""
        self.eat("kw", "task")
        self.name()
        self.params("Task")
        self.eat("kw", "returns")
        self.eat("sym", "(")
        self.ret_name = self.name()
        self.eat("sym", ":")
        self.ptype()
        self.eat("sym", ")")
        while True:
            if self.at("id", "modifies"):
                self.eat("id")
                self.name()
                while self.opt("sym", ","):
                    self.name()
            elif self.tok.kind == "kw" and self.tok.text in ("requires", "ensures", "decreases"):
                self.eat("kw")
                self.expr()
            else:
                return


def _datatypes_first(source: str) -> str:
    """The text with every `datatype` line moved to the front: a constructor is read as one only after it is declared."""
    tokens, cuts = surface.lex(source), []
    for i, token in enumerate(tokens):
        if token.kind == "kw" and token.text == "datatype":
            end = next(t for t in tokens[i + 1:] if t.kind == "eof" or t.text == "{"
                       or t.kind == "kw" and t.text in ("datatype", "t", "gate", "task", "spec"))
            cuts.append((token.pos, end.pos))
    rest, at = "", 0
    for a, b in cuts:
        rest, at = rest + source[at:a], b
    return "".join(source[a:b].rstrip() + "\n" for a, b in cuts) + rest + source[at:]


def in_order(source: str) -> str | None:
    """The same declarations in `t`'s order, or None when the text is not one task and its declarations."""
    try:
        moved = _datatypes_first(source)
        reader = _Pieces(moved)
        reader.source = moved
        pieces = reader.pieces()
    except (surface.SurfaceError, RecursionError, ValueError, IndexError, KeyError):
        return None
    kinds = [kind for kind, _text in pieces]
    if any(kinds.count(kind) > 1 for kind in ONCE) or not {"format", "head", "body"} <= set(kinds):
        return None
    return "".join(text.rstrip() + "\n" for wanted in ORDER for kind, text in pieces if kind == wanted)


def parse(source: str) -> dict:
    """`surface.parse`, for the text as it stands or else for its declarations in order. Raises what the parser said
    of the text as it stands when neither is a task."""
    try:
        return _callees_first(_constructors(surface.parse(source)))
    except Exception:
        ordered = in_order(source)
        if ordered is not None and ordered != source:
            try:
                return _callees_first(_constructors(surface.parse(ordered)))
            except Exception:                                   # noqa: BLE001 -- the first message is about the model's own text
                pass
        raise


def _calls(node, out: set) -> set:
    """The names called anywhere in an expression."""
    if isinstance(node, dict):
        if isinstance(node.get("call"), dict):
            out.add(node["call"]["fun"])
        for value in node.values():
            _calls(value, out)
    elif isinstance(node, list):
        for value in node:
            _calls(value, out)
    return out


def _callees_first(task: dict) -> dict:
    """The task with each spec function below those it calls, otherwise in the order written. The task itself when
    that is how they stand, when two have one name, and when two call each other."""
    written = task.get("spec_funs") or []
    by_name, out, on_the_way = {f["name"]: f for f in written}, [], set()

    def place(f: dict) -> bool:
        if f in out:
            return True
        if f["name"] in on_the_way:
            return False
        on_the_way.add(f["name"])
        wanted = _calls([f.get("body"), f.get("decreases")], set()) - {f["name"]}
        if not all(place(g) for g in written if g["name"] in wanted):
            return False
        out.append(f)
        return True

    if len(by_name) != len(written) or not all(place(f) for f in written) or out == written:
        return task
    return dict(task, spec_funs=out)


def _constructors(task: dict) -> dict:
    """The task with a constructor named without its type written out in full, where the name can be nothing else."""
    owners: dict[str, list] = {}
    for declared in task.get("datatypes") or []:
        for c in declared["ctors"]:
            owners.setdefault(c["name"], []).append((declared["name"], len(c.get("fields") or [])))
    taken: set[str] = set()

    def names(node) -> None:
        """Every name the task uses for something else: all its words but a variable read, a function called, a
        constructor and a type."""
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "ctor":
                    names(value.get("args") if isinstance(value, dict) else None)
                elif key == "call" and isinstance(value, dict):
                    names(value.get("args"))
                elif not (key == "var" and len(node) == 1 and isinstance(value, str)) and key not in ("datatype", "datatypes"):
                    names(value)
        elif isinstance(node, list):
            for value in node:
                names(value)
        elif isinstance(node, str):
            taken.add(node)

    names(task)
    sole = {c: who[0] for c, who in owners.items() if len(who) == 1 and c not in taken}

    def full(node):
        if isinstance(node, list):
            return [full(value) for value in node]
        if not isinstance(node, dict):
            return node
        if len(node) == 1 and isinstance(node.get("var"), str) and sole.get(node["var"], ("", None))[1] == 0:
            return {"ctor": {"dtype": sole[node["var"]][0], "name": node["var"], "args": []}}
        call = node.get("call")
        if len(node) == 1 and isinstance(call, dict) and sole.get(call["fun"], ("", None))[1] == len(call["args"]):
            return {"ctor": {"dtype": sole[call["fun"]][0], "name": call["fun"], "args": full(call["args"])}}
        return {key: full(value) for key, value in node.items()}

    return full(task) if sole else task


def block(reply: str | None) -> str | None:
    """The text of the reply's task: its first block, or when that is no task the last fenced block that is one.
    None when the reply holds no block. A reply with no readable task gives its first block, which is then refused."""
    reply = reply or ""
    first = se.find_block(reply)
    if first is None or _is_task(first):
        return first
    return next((text for text in reversed(FENCES.findall(reply)) if text != first and _is_task(text)), first)


def _is_task(text: str) -> bool:
    try:
        parse(text)
        return True
    except Exception:                                           # noqa: BLE001 -- any refusal, and a nesting past Python's limit
        return False
