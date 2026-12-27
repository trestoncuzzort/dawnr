#!/usr/bin/env python3
"""t/verify_py.py -- test a Python function against a t program proved against its specification.

    python3 t/verify_py.py --student HOST:PORT --file F.py [--fn NAME] [--test "assert f(1) == 2" ...]
        [--whole 5] [--specs 3] [--answers 3] [--ask-again 0] [--save-t OUT.t] [--save-python OUT.py]
        [--certificate OUT.json]

`dawnr verify F.py` is this.

Why. Most people who want a function checked already wrote it. The function is then the best oracle there is for
what it does: it can be run. VERT (Yang et al., arXiv:2404.18852) checks a model-written translation against an
oracle built from the source program by property-based testing and regenerates one that fails; CrossHair
(github.com/pschanely/CrossHair) searches a typed, contracted Python function for counterexamples with an SMT
solver. Here the model writes by two routes, and three things that did not write decide. Research receipt
6f200fb63ee1.

  whole answers first   as `dawnr ask` does: a program with its specification from the docstring and the examples,
                        the function not shown, five tries (`by_answers`)
  then SAFE's stages    when none of those is shown: a specification written from the function and its examples,
                        then a `t` body for it (arXiv:2410.15756 3.2 and 3.3, the `spec` and `proof-py` rows the
                        student was trained on, t/spec_first_rows.py; `by_specification`)

The second route was the whole command when it was first measured (V1 of t/PREDICT-2026-10-05-verify-python.md):
on 111 held-out functions it found a proved twin for 9, where `ask`, given the same words and examples and no
function, showed an answer for 12; the two sets shared 7. The registered consequence was to ask the whole-answer
question with the person's function standing where `ask`'s independently written Python stands, and that is the
first route; the specification route stays behind it because it reached two functions the other did not.

  asking again          off unless --ask-again N is given, and then only for a function both routes showed nothing
                        for: each reply the parser or the well-formed check refused is handed back to the model
                        with what was said of it, at most N times, and its correction goes through every check
                        below (t/ask_again.py). The model is told nothing of what an example, the function or a
                        prover said. Whatever is shown without it is shown the same with it. What it gains was
                        registered before it was measured, in t/PREDICT-2026-12-14-rust-ask-again.md.

  the function itself   run in the sandbox (t/py_sandbox.py): a specification is kept only if it holds at the
                        function's own answers on drawn inputs and rejects most wrong ones (t/spec_gate.py), and a
                        body only if it answers every drawn input inside its `requires` as the function does
  the provers           the body must be proved against that specification, its sabotaged twin refuted
  the person            the specification is printed to be read: the person judges whether it describes the intended function

What is established and what is not. The provers check the `t` program. The sandbox compares the Python function with it
on examples and bounded draws, including integers from the Python source and their neighbours.
The examples, when none is given with --test, are taken from the function itself on small inputs of its annotated
types, so they record what it does; a bug in it is recorded too, and shows in the specification.

Read: one plain top-level function with positional parameters. Without --test, each parameter needs an annotation
built from int, bool and str with list[...], tuple[...], dict[...] and set[...]: list[int], tuple[int, ...],
list[tuple[str, int]], dict[str, list[int]], set[tuple[int, int]] and the like, in any of the spellings in use
(List[int], typing.Tuple[int, int], Sequence[int], Mapping[str, int], a type variable).

The examples, given or taken from the function, are read at the types the model's task declares
(t/typed_values.py): a tuple mixing kinds is a pair or a tuple, a dict a map, a set a set, None beside a value an
option the task declares, a list mixing kinds a seq of a datatype. The comparison of the proved program with the
function (t/to_python.py) writes each as the Python value the test wrote; where it has no faithful writing (a dict
inside a set, a sequence written as a list in one test and a tuple in another, where the result is compared) verify
says so and shows nothing.
"""
from __future__ import annotations

import argparse
import ast
import copy
import json
import random
import sys
import tokenize
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import answer as gate                                           # noqa: E402
import ask_again                                                # noqa: E402
import fuzz_lower                                               # noqa: E402
import interp                                                   # noqa: E402
import loop_dataset                                             # noqa: E402
import proof_kind                                               # noqa: E402
import py_sandbox                                               # noqa: E402
import python_beside                                            # noqa: E402
import read_reply                                               # noqa: E402
import score_levels                                             # noqa: E402
import spec_check                                               # noqa: E402
import spec_experiment as se                                    # noqa: E402
import spec_first                                               # noqa: E402
import spec_first_rows                                          # noqa: E402
import spec_gate                                                # noqa: E402
import spec_given                                               # noqa: E402
import surface                                                  # noqa: E402
import to_python                                                # noqa: E402
import typed_values                                             # noqa: E402
import verify_probes                                            # noqa: E402

TEMPERATURE = 0.7
EXAMPLES = 6                   # examples taken from the function when the person gives none
# small values of each annotated type, a plain one first: the first example fixes the kinds the model is told
_DRAWS = {
    "int": [2, 0, 1, 5, -1, 10, 3, -4, 7, 12],
    "bool": [True, False],
    "str": ["ab", "", "a", "hello", "Hello World", "a1b2", "racecar"],
    "list[int]": [[1, 2, 3], [], [1], [3, 1, 2], [2, 2], [-1, 5, 0, 4], [10, -3, 7, 7, 0]],
    "list[str]": [["b", "a"], [], ["a"], ["hello", "world", "hi"]],
    "list[list[int]]": [[[1, 2], [3, 4]], [], [[1]], [[3], [], [1, 2]]],
    "tuple[int, int]": [(1, 2), (3, 4), (0, 0), (2, 5), (7, 7), (-1, 3)],
}
# Every other kind is built from these, as Hypothesis builds a strategy from an annotation (its
# strategies/_internal/types.py: a list of the element's values, a variadic tuple as such a list made a tuple, a
# fixed tuple as one value of each part, a type variable as one concrete type used throughout; receipt
# ca5ca66b9df4). What differs: the annotation is read as text, because the code it stands in only ever runs in the
# sandbox, and the values are few and plain, because a person reads them as examples.
_LISTS = {"list", "List", "Sequence", "Iterable", "Collection", "MutableSequence"}
_TUPLES = {"tuple", "Tuple"}
# A dict and a set: their values cross into the sandbox as literal text (t/typed_values.py), not JSON.
_DICTS = {"dict", "Dict", "Mapping", "MutableMapping"}
_SETS = {"set", "Set", "frozenset", "FrozenSet", "AbstractSet", "MutableSet"}
_ANY = {"Any", "object", "T", "S", "U", "K", "V"}              # a value of any type: numbers are drawn for it


def _kind(annotation, variables: frozenset = frozenset()) -> str | None:
    """An annotation as a kind, written one way: int, bool, str, list[KIND], tuple[KIND, ...], tuple[KIND, KIND];
    None when it is anything else (a float, a dict, a set, a class). `variables` are the file's type variables."""
    node = annotation
    if isinstance(node, ast.Constant) and isinstance(node.value, str):          # a quoted annotation
        try:
            node = ast.parse(node.value, mode="eval").body
        except SyntaxError:
            return None
    name = node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else None
    if name is not None:
        return (name if name in ("int", "bool", "str") else "int" if name in _ANY or name in variables
                else "list[int]" if name in _LISTS else "tuple[int, ...]" if name in _TUPLES
                else "dict[int, int]" if name in _DICTS else "set[int]" if name in _SETS else None)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):          # X | None
        sides = [x for x in (node.left, node.right) if not (isinstance(x, ast.Constant) and x.value is None)]
        return _kind(sides[0], variables) if len(sides) == 1 else None
    if not isinstance(node, ast.Subscript):
        return None
    base = node.value.attr if isinstance(node.value, ast.Attribute) else getattr(node.value, "id", None)
    items = list(node.slice.elts) if isinstance(node.slice, ast.Tuple) else [node.slice]
    variadic = len(items) == 2 and isinstance(items[1], ast.Constant) and items[1].value is Ellipsis
    inner = [_kind(i, variables) for i in (items[:1] if variadic else items)]
    if not inner or any(k is None for k in inner):
        return None
    if base == "Optional" and len(inner) == 1:
        return inner[0]
    if base in _LISTS and len(inner) == 1:
        return f"list[{inner[0]}]"
    if base in _TUPLES:                                         # `tuple[int]` is written for a tuple of numbers
        return f"tuple[{inner[0]}, ...]" if variadic or len(inner) == 1 else f"tuple[{', '.join(inner)}]"
    # a key or a set's element must be hashable: no list inside it
    if base in _DICTS and len(inner) == 2 and "list[" not in inner[0]:
        return f"dict[{inner[0]}, {inner[1]}]"
    if base in _SETS and len(inner) == 1 and "list[" not in inner[0]:
        return f"set[{inner[0]}]"
    return None


def _parts(kind: str) -> tuple[str, list[str], bool]:
    """(the head, the kinds inside, whether it is a tuple of any length) of a kind as _kind writes it."""
    node = ast.parse(kind, mode="eval").body
    if isinstance(node, ast.Name):
        return node.id, [], False
    items = list(node.slice.elts) if isinstance(node.slice, ast.Tuple) else [node.slice]
    variadic = len(items) == 2 and isinstance(items[1], ast.Constant) and items[1].value is Ellipsis
    return node.value.id, [ast.unparse(i) for i in (items[:1] if variadic else items)], variadic


def _pool(kind: str, inside: bool = False) -> list:
    """Small values of a kind, a plain one first. Inside a list or a tuple, a tuple of any length is drawn as a
    pair: a list of tuples is a list of pairs before it is anything else."""
    head, inner, variadic = _parts(kind)
    if head == "tuple" and variadic and inside:
        return _pool(f"tuple[{inner[0]}, {inner[0]}]", True)
    if kind in _DRAWS:
        return _DRAWS[kind]
    if head in ("dict", "set"):
        e = _pool(inner[0], True)
        v = _pool(inner[-1], True)
        # the walk a list's pool takes (two, none, one, three, a repeat, four), as keys and values or as elements
        shapes = [(0, 1), (), (0,), (2, 0, 1), (1, 1), (3, 4, 0, 2)]
        made = ([{e[i % len(e)]: v[i % len(v)] for i in idx} for idx in shapes] if head == "dict"
                else [{e[i % len(e)] for i in idx} for idx in shapes])
    elif head == "tuple" and not variadic:
        pools = [_pool(k, True) for k in inner]
        made = [tuple(pool[(i + j) % len(pool)] for j, pool in enumerate(pools)) for i in range(6)]
    else:
        e = _pool(inner[0], True)
        at = lambda *idx: [e[i % len(e)] for i in idx]          # noqa: E731
        made = [at(0, 1), [], at(0), at(2, 0, 1), at(1, 1), at(3, 4, 0, 2)]
        if head == "tuple":
            made = [tuple(v) for v in _pool(f"list[{inner[0]}]")] if f"list[{inner[0]}]" in _DRAWS else [tuple(v) for v in made]
    return _distinct(made)


def _distinct(values):
    seen, out = set(), []
    for value in values:
        key = verify_probes.value_key(value)
        if key not in seen:
            seen.add(key)
            out.append(value)
    return out


def _rebuilt(kind: str, a: str, depth: int = 0) -> str:
    """The expression that makes `a`, a value as the sandbox was handed it, the kind again: values cross into the
    sandbox as JSON, where every tuple is a list."""
    head, inner, variadic = _parts(kind)
    x = f"_x{depth}"
    if head == "list":
        e = _rebuilt(inner[0], x, depth + 1)
        return a if e == x else f"[{e} for {x} in {a}]"
    if head == "tuple" and variadic:
        e = _rebuilt(inner[0], x, depth + 1)
        return f"tuple({a})" if e == x else f"tuple({e} for {x} in {a})"
    if head == "tuple":                                         # of another length than annotated, it is still made a tuple
        parts = ", ".join(_rebuilt(k, f"{a}[{j}]", depth + 1) for j, k in enumerate(inner))
        return f"(({parts},) if len({a}) == {len(inner)} else tuple({a}))"
    return a


def fit(value, kind: str):
    """A value someone wrote with lists or with tuples, written as the kind writes it: what _rebuilt does inside
    the sandbox, done to the value that is shown."""
    head, inner, variadic = _parts(kind)
    if head == "dict" and isinstance(value, dict):
        return {fit(k, inner[0]): fit(x, inner[1]) for k, x in value.items()}
    if head == "set" and isinstance(value, (set, frozenset)):
        return {fit(x, inner[0]) for x in value}
    if head not in ("list", "tuple") or not isinstance(value, (list, tuple)):
        return value
    if head == "list" or variadic:
        return (list if head == "list" else tuple)(fit(v, inner[0]) for v in value)
    return tuple(fit(v, k) for v, k in zip(value, inner)) if len(value) == len(inner) else tuple(value)


def _literal_kinds(kinds: list) -> bool:
    """Whether some kind holds a dict or a set, which JSON cannot carry into the sandbox."""
    return any("dict[" in k or "set[" in k for k in kinds)


def _wrapper(fn: str, kinds: list) -> str:
    """The function called with one list of arguments, its result as text: appended to the code the sandbox loads.
    Where a kind holds a dict or a set the arguments arrive as one literal's text instead, every tuple, set and dict
    already itself (t/typed_values.py)."""
    if _literal_kinds(kinds):
        return (f"\n\ndef _t_repr_call(_t_text):\n    import ast as _t_ast\n"
                f"    return repr({fn}(*_t_ast.literal_eval(_t_text)))\n")
    args = ", ".join(_rebuilt(k, f"args[{i}]") for i, k in enumerate(kinds))
    return f"\n\ndef _t_repr_call(args):\n    return repr({fn}({args}))\n"


def _shown_literal(v) -> str:
    """A value as a test writes it: repr, with a set's elements in a fixed order (a set of strings prints in an order
    that changes from one run of Python to the next)."""
    if isinstance(v, (set, frozenset)):
        return "{" + ", ".join(sorted((_shown_literal(x) for x in v))) + "}" if v else "set()"
    if isinstance(v, dict):
        return "{" + ", ".join(f"{_shown_literal(k)}: {_shown_literal(x)}" for k, x in v.items()) + "}"
    if isinstance(v, tuple):
        inner = ", ".join(_shown_literal(x) for x in v)
        return f"({inner},)" if len(v) == 1 else f"({inner})"
    if isinstance(v, list):
        return "[" + ", ".join(_shown_literal(x) for x in v) + "]"
    return repr(v)


READ = "int, bool, str, list[...], tuple[...], dict[...] and set[...] of them"   # what a refusal tells the person to annotate with


class Refused(Exception):
    """The file cannot be taken as it is; the message says what to change."""


def source_text(path: Path) -> str:
    """The file as Python reads it: UTF-8, with or without the mark some editors put first, or the encoding a comment
    in its first two lines names (PEP 263, https://peps.python.org/pep-0263/)."""
    try:
        with tokenize.open(path) as file:
            return file.read()
    except (SyntaxError, UnicodeDecodeError) as error:          # an encoding Python does not know, or not the file's
        raise Refused(f"the file's text cannot be decoded: {error}") from None


def read_function(source: str, fn: str | None = None, entry: bool = False) -> dict:
    """{"fn", "kinds": [kind | None per parameter], "doc", "shown": the function and the file's functions it calls,
    "code": the file}. Refused with what to change when the file holds no function this reads. With `entry`, a
    file of several functions is read as the one of them that none of the others calls, when there is one such."""
    try:
        tree = ast.parse(source)
    except SyntaxError as error:
        raise Refused(f"the file is not Python: {error.msg} (line {error.lineno})") from None
    except Exception as error:
        raise Refused(f"the Python reader raised {type(error).__name__}") from None
    defs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    if fn is None:
        public = [n for n in defs if not n.startswith("_")]
        if entry and len(public) > 1:
            called = {n.id for name, d in defs.items() for n in ast.walk(d) if isinstance(n, ast.Name) and n.id != name}
            public = [n for n in public if n not in called] if len([n for n in public if n not in called]) == 1 else public
        if len(public) != 1:
            raise Refused("the file has no top-level function" if not defs else
                          f"the file has more than one function; say which with --fn ({', '.join(sorted(defs))})")
        fn = public[0]
    if fn not in defs:
        raise Refused(f"the file has no top-level function `{fn}`")
    node = defs[fn]
    a = node.args
    if a.vararg or a.kwarg or a.kwonlyargs:
        raise Refused(f"`{fn}` takes *args, **kwargs or keyword-only parameters; only positional parameters are read")
    if any(isinstance(n, (ast.Yield, ast.YieldFrom, ast.Await)) for n in ast.walk(node)):
        raise Refused(f"`{fn}` is a generator or awaits; only a function that returns a value is read")
    params = a.posonlyargs + a.args
    if not params:
        raise Refused(f"`{fn}` takes no parameter; there is nothing to specify")
    used, order = {fn}, [fn]
    for name in order:                                          # the file's own functions it calls, in call order
        for n in ast.walk(defs[name]):
            if isinstance(n, ast.Name) and n.id in defs and n.id not in used:
                used.add(n.id)
                order.append(n.id)
    shown = "\n\n".join(ast.get_source_segment(source, defs[name]) or "" for name in order)
    # the file's type variables: `T = TypeVar("T")`, and the function's own (`def f[T](...)`, Python 3.12)
    variables = frozenset([t.id for n in tree.body if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call)
                           and getattr(n.value.func, "attr", getattr(n.value.func, "id", None)) == "TypeVar"
                           for t in n.targets if isinstance(t, ast.Name)]
                          + [t.name for t in getattr(node, "type_params", [])])
    return {"fn": fn, "kinds": [None if p.annotation is None else _kind(p.annotation, variables) for p in params],
            "params": [p.arg for p in params], "written": [None if p.annotation is None else ast.unparse(p.annotation) for p in params],
            "definition": ast.get_source_segment(source, node), "doc": ast.get_docstring(node) or "", "shown": shown, "code": source}


def unread(function: dict) -> str | None:
    """What to say of the first parameter whose annotation is missing or not read, or None when all are read."""
    for name, kind, written in zip(function["params"], function["kinds"], function["written"]):
        if kind is None:
            return f"`{name}` has no annotation" if written is None else f"`{name}: {written}` is not an annotation this reads"
    return None


def drawn_inputs(kinds: list[str], want: int = EXAMPLES, seed: int = 0) -> list[tuple]:
    """Small inputs for parameters of these kinds, each once: first the pools walked in step (the plainest values
    come first), then 4 * `want` drawn at random."""
    pools = [_pool(k) for k in kinds]
    rng = random.Random(seed)
    tried = [tuple(pool[i % len(pool)] for pool in pools) for i in range(max(len(pool) for pool in pools))]
    tried += [tuple(rng.choice(pool) for pool in pools) for _ in range(4 * want)]
    return _distinct(tried)


def drawn_tests(function: dict, want: int = EXAMPLES, seed: int = 0, subject=None) -> list[str]:
    """`assert f(arguments) == value` lines taken from the function itself in the sandbox, on small inputs of its
    annotated types; an input it raises on is passed over. Refused when a parameter has no annotation this reads.
    With a `subject` (t/rust_subject.py) the function in that language answers, and an input it gives no answer
    at is passed over."""
    if unread(function):
        raise Refused(f"no --test was given and {unread(function)}; annotate each parameter ({READ}) or give an "
                      f"example with --test \"assert {function['fn']}(...) == ...\"")
    if subject is not None:
        out = []
        for args in subject.more_inputs(function, drawn_inputs(function["kinds"], want, seed)):
            try:
                value = subject.answer(list(args))
            except subject.NoAnswer:
                continue
            out.append(f"assert {function['fn']}({', '.join(repr(a) for a in args)}) == {value!r}")
            if len(out) >= want:
                break
        return out
    out = []
    literal = _literal_kinds(function["kinds"])
    with py_sandbox.Session(function["code"] + _wrapper(function["fn"], function["kinds"]), "_t_repr_call") as session:
        for args in drawn_inputs(function["kinds"], want, seed):
            try:
                value = session.call(typed_values.encode(list(args)) if literal else [list(args)])
            except (py_sandbox.CallError, py_sandbox.CallTimeout, py_sandbox.Unrepresentable):
                continue
            if isinstance(value, str):
                shown = _shown_literal if literal else repr
                out.append(f"assert {function['fn']}({', '.join(shown(a) for a in args)}) == {value}")
            if len(out) >= want:
                break
    return out


def entry_for(function: dict, tests: list[str], subject=None) -> tuple[dict, bool]:
    """(the entry the gate reads, whether the examples were taken from the function). Refused when the function
    fails an example the person gave, or its examples are not values `t` holds. With a `subject`, the function in
    that language runs the examples."""
    drawn = not tests
    if drawn:
        tests = drawn_tests(function, subject=subject)
        if len(tests) < 2:
            raise Refused(f"`{function['fn']}` answered fewer than two of the small inputs tried; give examples with --test")
    else:
        if subject is None:
            r = py_sandbox.run_tests(function["code"], [t.strip() for t in tests])
            if r.get("status") != "ran":
                raise Refused(f"the file could not be run in the sandbox ({r.get('why') or r.get('status')})")
        else:
            r = subject.run_examples([t.strip() for t in tests])
        failed = [t for t, v in zip(tests, r["verdicts"]) if v != "pass"]
        if failed:
            raise Refused(f"your function fails your own example `{failed[0].strip()}`; nothing was asked of the model")
    if subject is not None:
        tests = subject.more_examples(function, tests)         # e.g. one on text that is not plain ASCII
    language = "Python" if subject is None else subject.language
    text = function["doc"].strip() or f"Write `{function['fn']}`, the function the {language} solution below computes."
    try:
        entry = gate.entry_of(text, tests, typed=True)
    except ValueError as error:
        raise Refused(("the examples taken from the function are not values t holds: " if drawn else "") + str(error)) from None
    if entry["fn"] != function["fn"]:
        raise Refused(f"the examples call `{entry['fn']}`, and the function is `{function['fn']}`")
    if subject is None:
        arity = [_arity(kind, point_kind) for kind, (point_kind, _v) in zip(function["kinds"], entry["points"][0]["args"])]
        if any(a != (None, None) for a in arity):
            entry["arity"] = arity
    return entry, drawn


def _arity(kind: str | None, read_as) -> tuple[int | None, int | None]:
    """(the length, the length of each row) that an annotation fixes for a value read as a plain sequence: a
    `tuple[int, int]` is a pair, and a sequence of any other length is no value of the function's."""
    if kind is None or read_as not in ("seq", "seq-of-seq"):
        return None, None
    head, inner, variadic = _parts(kind)
    length = len(inner) if head == "tuple" and not variadic else None
    if read_as == "seq":
        return length, None
    rows = {len(i) if h == "tuple" and not v else None for h, i, v in map(_parts, inner)}
    return length, rows.pop() if len(rows) == 1 else None


def _not_compared(task: dict, entry: dict) -> str | None:
    """The first position, in t's words, that the reader typed (t/typed_values.py) and whose values the comparison with
    the person's function cannot carry, with why (`to_python.uncarried`); None when it carries them all, as it does
    every value read before. Read from what t/to_python.py's boundary writes, a map as a dict, a tuple of any arity
    as a tuple, a datatype value as the Python value it was read from, a string inside any of them as a str."""
    if not typed_values.entry_is_typed(entry):
        return None
    dts = typed_values.datatypes_of(task)
    sides = [(p["type"], i) for i, p in enumerate(task["params"])] + [(task["returns"][0]["type"], None)]
    for ty, i in sides:
        cells = [pt["expected"] if i is None else pt["args"][i] for pt in entry["points"]]
        if any(typed_values.is_typed(k) for k, _v in cells):
            try:
                why = to_python.uncarried(ty, [v for _k, v in cells], dts, result=i is None)
            except RecursionError:
                why = "the Python boundary recurses too deeply"
            if why:
                return f"{se._type_words(ty)}: {why}"
    return None


def _compared(task: dict, code: str, fn: str, tests: list[str], entry: dict, subject=None) -> dict:
    """Compare the recorded calls with the person's function and name any type the boundary cannot carry."""
    cannot = _not_compared(task, entry)
    if cannot:
        return {"agrees": False, "abstained": True,
                "why": f"the comparison with your function cannot carry {cannot} (t/to_python.py writes no Python "
                       "value of it as the tests do); the program was not compared with your function"}
    return verify_probes.check(task, code, fn, tests, outside=0, subject=subject)


# The stages a function can stop at, in the order it goes through them. A refusal line names its attempt (`answer 2`,
# `specification 1, body 3`) and why. Each refusal is also kept as a record of its route, its stage and what it was
# tried on, so that a panel run can say afterwards which function stopped where (t/verify_panel.py).
STAGES = ("entry", "reply", "parse", "well formed", "examples", "other", "specification check", "same as the function",
          "prover", "error")
_GATE_STAGE = (("no reply from the model", "reply"), ("no task block", "reply"), ("does not parse", "parse"),
               ("not well formed", "well formed"), ("specification changed", "well formed"), ("fails a test", "examples"))


def _gate_stage(reason: str) -> str:
    """The stage a cheap gate's refusal reason names (t/answer.py `candidates`, t/spec_first.py `accept`). A reason that
    is not listed is "other", never a guess."""
    return next((stage for start, stage in _GATE_STAGE if reason.startswith(start)), "other")


def _refuse(out: dict, route: str, source: str, stage: str, reason: str, **detail) -> None:
    """Keep one refusal twice: as its line in `refused`, and as a record with its details in `stages`."""
    out["refused"].append(f"{source}: {reason}")
    out["stages"].append({"route": route, "source": source, "stage": stage, "reason": reason, **detail})


def _held(v: dict) -> dict:
    """What spec_gate.judge found when it held a specification against the function, for the record."""
    return spec_gate.export_result({"passes": v.get("passes"), "why": v.get("why"), "agreement": v.get("agreement"),
                                    **({"larger": v["larger"]} if "larger" in v else {})})


def _ensures(spec: dict) -> str:
    """A specification's `ensures` clauses on one line, for a refusal a person can read."""
    return "`" + "; ".join(surface.pexpr(e) for e in spec.get("ensures", [])) + "`"


# What was found of a specification at an example where it does not hold of the function's own answer. Only the first says
# anything against the function: the interpreter's limits decide nothing (t/interp.py, "An input that exceeds one is
# DISCARDED (no verdict)"), and neither does a clause that has no value there.
UNMET = {"false": "is false at", "undefined": "has no value at", "unfinished": "could not be worked out at"}


def _unmet(spec: dict, entry: dict) -> tuple[str, str] | None:
    """(which of UNMET, the example) for a specification that does not hold at every example, or None. An example at
    which it is false comes before one that says less."""
    found: dict = {}
    try:
        funs = interp.funs_of(spec, [])
        ret = spec["returns"][0]["name"]
        for source, point in zip(entry["rec"]["test_list"], entry["points"]):
            env, refusal = se.bind_point(spec, point)
            if refusal is not None:
                break
            env[ret] = se.expected_value(spec, point)
            for part in ("requires", "ensures"):
                said, _at, no_value = spec_check.judge(spec.get(part, []), env, funs)
                if said is not True:
                    break
            if said is True or part == "requires" and said is False:
                continue                                        # it holds there, or does not speak of this input
            found.setdefault("false" if said is False else "undefined" if no_value else "unfinished", source.strip()[7:])
    except Exception:                                           # noqa: BLE001 -- the example is advice for the refusal line
        pass
    return next(((how, found[how]) for how in UNMET if how in found), None)


def _match_verdict(fn: str, proved: int, inputs: int, language: str = "Python") -> str:
    return f"t program proved by {proved} of 7 provers. {language} `{fn}` matched it on {inputs} compared inputs."


def _shown(text: str, task: dict, row: dict, proved: int, stage: dict, same: dict, entry: dict, subject=None) -> dict:
    a = stage.get("agreement", {})
    language = "Python" if subject is None else subject.language
    shown = {"program": text, "proved by": proved, "verdict": _match_verdict(entry["fn"], proved, same["inputs"], language),
             "provers": sorted(k for k, cell in row.items() if cell == score_levels.VERIFIED),
             "undecided": sorted(k for k, cell in row.items() if cell != score_levels.VERIFIED), "cells": dict(row),
             "specification": [l.strip() for l in text.splitlines() if l.strip().startswith(("requires ", "ensures "))],
             "behind the specification": {"tests passed": len(entry["points"]), f"agrees with the {language} on": a.get("draws"),
                                          "drawn inputs outside its requires": a.get("outside_requires", 0),
                                          "mutated outputs rejected": a.get("completeness"),
                                          "cross outputs rejected": a.get("cross_completeness")},
             "specification calls": stage.get("specification calls", []),
             "same as yours on": same["inputs"], "probes": same["probes"], "seeding": same.get("seeding", {}), "python": gate.python_of(task, entry, compare=verify_probes.ordinary)}
    if subject is not None:
        # "python" stays the tested Python translation of the proved t program; these say what it was compared with
        shown.update({"language": subject.language, "adapters": list(subject.adapters), "set aside": same.get("set aside", 0)})
    return shown


def _reached(error: Exception, out: dict, before: dict | None = None) -> None:
    """Keep on `error`, as `reached`, the refusals and stages a route had gone through when `error` stopped it.

    `before` holds the same for the route that ran first, when this is the second; those come first. Whoever catches
    the error can then still say how far the function got (see t/verify_panel.py)."""
    first = before or {}
    error.reached = {"refused": list(first.get("refused", [])) + list(out["refused"]),
                     "stages": list(first.get("stages", [])) + list(out["stages"])}


def _language(out: dict, subject) -> dict:
    """A result for a function in another language says which, and the adapters it was posed with."""
    if subject is not None:
        out.update(language=subject.language, adapters=list(subject.adapters))
    return out


def by_answers(entry: dict, function: dict, student, answers: int = 5, max_new: int = 1024, prover=gate.prove, jobs: int = 2,
               subject=None, pending: dict | None = None) -> dict:
    """Run the whole-answers route (`_by_answers`). An error it raises carries the refusals and stages reached so far
    (`_reached`). With a `subject` (t/rust_subject.py) the function in that language stands where the Python does.
    `pending`, when given, receives the replies the parser or the well-formed check refused (`verify`'s `again`)."""
    out = _language({"fn": entry["fn"], "tests": entry["rec"]["test_list"], "refused": [], "stages": [], "candidates": [],
                     "shown": None, "answers asked": 0}, subject)
    try:
        return _by_answers(out, entry, function, student, answers, max_new, prover, jobs, subject, pending)
    except Exception as error:
        _reached(error, out)
        raise


def _by_answers(out: dict, entry: dict, function: dict, student, answers: int, max_new: int, prover, jobs: int,
                subject=None, pending: dict | None = None) -> dict:
    """`dawnr ask`'s route with the person's function standing where the independently written Python stands: the
    model is asked for whole answers (a program with its specification) from the docstring and the examples,
    without being shown the function; an answer's specification must hold at the function's answers and pin them
    down, the program must answer as the function does, and it must be proved. Taken up after V1
    (t/PREDICT-2026-10-05-verify-python.md): three specifications written first found fewer twins than five whole
    answers did."""
    question = se.build_prompt(entry, "s2")
    replies = [student([question], 0.0, 0, "q", max_new)[0][0]]
    for seed in range(1, answers):
        replies.append(student([question], TEMPERATURE, seed, "q", max_new)[0][0])
    out["answers asked"] = len(replies)
    kept, lines = gate.candidates(replies, entry)
    for line in lines:
        source, reason = line.split(": ", 1)
        stage = _gate_stage(reason)
        _refuse(out, "answers", source, stage, reason)
        if pending is not None and stage in ask_again.STAGES:
            pending["answers"].append((source, stage, question, replies[int(source.rsplit(" ", 1)[1]) - 1]))
    if pending is not None:
        pending["answer texts"].update(c["text"] for c in kept)
    for c in kept:
        if _answer(out, c, f"answer {c['n']}", f"answer_{c['n']}", entry, function, prover, jobs, subject):
            return out
    return dict(out, why="no whole answer the model wrote held at your function's answers, answered as it does and was proved")


def _of_yours(why: str) -> str:
    """A reason of t/spec_gate.py, whose Python is here the person's own function, in whatever language."""
    return why.replace("the Python's answer", "your function's answer")


def _answer(out: dict, c: dict, label: str, name: str, entry: dict, function: dict, prover, jobs: int, subject=None,
            **mark) -> bool:
    """One whole answer the cheap gate took: its specification held to the function's answers, the program compared
    with the function, then proved under `name`. True when it is shown; else it is refused with the stage. `mark`
    goes on everything recorded of it (`again`, for an answer that came from asking again)."""
    fn, code, tests = entry["fn"], function["code"], entry["rec"]["test_list"]
    v = verify_probes.measure(c["task"], entry, code, subject=subject)
    out["candidates"].append({"source": label, "function": _held(v), **mark})
    if not v["passes"]:
        a = v.get("agreement") or {}
        if a.get("status") == "disagrees" and a.get("args") is not None:
            call = f"{fn}({', '.join(map(_shown_literal, a['args']))}) == {_shown_literal(a.get('reference_said'))}"
            _refuse(out, "answers", label, "specification check",
                    f"{_ensures(c['task'])} is false at your function's own answer `{call}`", at=call, **_held(v), **mark)
        else:
            _refuse(out, "answers", label, "specification check", f"{_ensures(c['task'])}: {_of_yours(v['why'])}", **_held(v), **mark)
        return False
    same = _compared(c["task"], code, fn, tests, entry, subject)
    if not same.get("agrees"):
        where = f" (`{same['first'][7:]}` is the program's answer, not yours)" if same.get("first") else ""
        _refuse(out, "answers", label, "same as the function",
                same["why"] if same.get("abstained") else f"it does not answer as your function does{where}",
                inputs=same.get("inputs"), first=same.get("first"), seeding=same.get("seeding", {}), **mark)
        return False
    named = se.rename_task(copy.deepcopy(c["task"]), f"{name}__{fn}")
    row = prover([named], jobs).get(named["name"])
    _level, proved = score_levels.answer_level("pass", row, None)
    if not proved:
        refuting = [k for k, cell in (row or {}).items() if str(cell).split(" / ")[0] == "refuted"]
        _refuse(out, "answers", label, "prover", f"refuted by {', '.join(refuting)}" if refuting else "no prover proved it",
                cells=dict(row or {}), **mark)
        return False
    out["shown"] = _shown(c["text"], c["task"], row, proved, v, same, entry, subject)
    if mark:
        out["asked again"].update(source=label, **mark)
    return True


def verify(entry: dict, function: dict, student, specs: int = 3, answers: int = 3, max_new: int = 1024,
           prover=gate.prove, jobs: int = 2, whole: int = 5, subject=None, again: int = 0, reader=None) -> dict:
    """The whole of `verify` for one function: `by_answers` first, and `by_specification` when that shows nothing.
    `student` is a `decode` (python_beside.api_decode's shape). {"shown": {...} | None, "refused": [...], "why"?,
    "route": which of the two showed the twin}. With a `subject`, the function is in that language. `reader` gives a
    body read from the function by rule, for `by_specification`.

    `again`, when not 0, adds a last step for a function both routes showed nothing for: each reply the parser or
    the well-formed check refused is handed back to the model with what was said of it, at most `again` times, and
    its correction goes through every check a first reply goes through (`_asked_again`, t/ask_again.py). Because
    the step comes last, whatever is shown without it is shown the same with it. The result then carries
    "asked again": {"rounds": `again`, "questions": how often the model was asked again, "bodies asked": first
    bodies asked for specifications that came of it, "chains": one entry per reply asked about, "shown": whether
    the twin came of it, and then "source": the candidate shown, "again": how often the model had been asked again
    on the way to it, and "without": the reason the result would give had nothing been asked again}; and every
    refusal, candidate and specification that came of it is marked `again` in the same way. A chain is {"source",
    "kind": "answer" | "specification" | "body", "first": the stage that refused the reply, "then": what came of
    each question in turn}: "taken" (the question's cheap gate took the correction), "already tried" (it took it,
    and the program is one tried before), "same" (the task came back unchanged), or the stage that refused it."""
    if again < 0:
        raise ValueError(f"again is how often a refused reply may be asked about, 0 or more, not {again}")
    pending = ({"answers": [], "answer texts": set(), "specifications": [], "bodies": [], "body texts": set(), "told": set()}
               if again else None)
    first = by_answers(entry, function, student, whole, max_new, prover, jobs, subject, pending) if whole else None
    if first and first["shown"]:
        return _unasked(dict(first, route="answers"), again)
    try:
        second = by_specification(entry, function, student, specs, answers, max_new, prover, jobs, subject, pending, reader)
    except Exception as error:
        if first:                                               # the first route's refusals come first
            error.reached = {"refused": first["refused"] + error.reached["refused"],
                             "stages": first["stages"] + error.reached["stages"]}
        raise
    if first:
        second["refused"] = first["refused"] + second["refused"]
        second["stages"] = first["stages"] + second["stages"]
        second["candidates"] = first["candidates"]
        second["answers asked"] = first["answers asked"]
    result = _unasked(dict(second, **({"route": "specification"} if second["shown"] else {})), again)
    if not again or result["shown"]:
        return result
    try:
        route = _asked_again(result, pending, entry, function, student, again, specs, answers, max_new, prover, jobs, subject)
    except Exception as error:
        _reached(error, result)
        raise
    if route:
        result["asked again"].update(shown=True, without=result.pop("why"))
        result["route"] = route
    return result


def _unasked(result: dict, again: int) -> dict:
    """A result of the two routes, with the record of asking again begun when it was asked for: nothing asked yet."""
    if again:
        result["asked again"] = {"rounds": again, "questions": 0, "bodies asked": 0, "shown": False, "chains": []}
    return result


def _whole(reply: str, entry: dict) -> tuple[dict | None, str]:
    """One reply to the whole-answer question through the cheap gate: (its task, "") or (None, the reason
    `gate.candidates` gives a refused reply)."""
    kept, lines = gate.candidates([reply], entry)
    return (kept[0]["task"], "") if kept else (None, lines[0].split(": ", 1)[1])


def _specification_in(reply: str | None) -> tuple[dict | None, str]:
    """(the task in a reply to the specification question, "") or (None, why it is not read)."""
    block = read_reply.block(reply)
    if block is None:
        return None, "no t task in the reply"
    try:
        task = read_reply.parse(block)
    except Exception as error:                                  # noqa: BLE001 -- the parser's message is the reason
        return None, f"it does not parse ({str(error).split(': ', 1)[-1][:90]})"
    broken = _rule_broken(task)
    return (None, f"it is not well formed ({broken})") if broken else (task, "")


def _rule_broken(spec: dict) -> str | None:
    """The first rule of the language a specification breaks by itself, with no body: no program written for it can be
    taken. Of 868 recorded ones 215 do. They were judged on the examples all the same, where a comparison of unlike
    types reads as false and the length of a number as a crash, and for nine of them bodies were asked for."""
    try:
        errors = fuzz_lower.check_wf(dict(spec_given.without_idle_measure(dict(spec, body=[])), t=1),
                                     task_body_pending=True)
    except Exception as error:                                  # noqa: BLE001 -- a check that cannot finish has not taken it
        errors = [f"{type(error).__name__}: {error}"]
    return errors[0].split(" [SPEC:")[0][:110] if errors else None


def _specification_stage(reason: str) -> str:
    """The stage of a reason `_specification_in` gives."""
    return "parse" if reason.startswith("it does not parse") else "well formed" if "not well formed" in reason else "reply"


def _again(out: dict, info: dict, student, route: str, kind: str, label: str, stage: str, conversation: list[dict],
           reply: str, gate_of, said_of, stage_of, limit: int, max_new: int, told: set, base: int = 0) -> tuple[object, int]:
    """Hand `reply`, refused at `stage` by the parser or the well-formed check, back to the model with what was said
    of it (`said_of(reply)`, t/ask_again.py), at most `limit` times. Each question is the one before with the reply
    and what was said of it added; it is asked at temperature 0, for one corrected reply and not a sample.

    `gate_of(reply)` is the cheap gate of the question, (value | None, reason), and `stage_of(reason)` the stage of
    its refusal. Returns (the value of the first correction the gate takes, how often the model was asked), or
    (None, 0). A correction the gate refuses is recorded like any refusal, marked `again`, and is asked about in
    turn only when the parser or the well-formed check refused it too: a reply that fails an example is never
    handed back. A reply that holds the same task as the one before ends the asking. `base` is how often the model
    had been asked again before this reply was written (a body for a specification that came of asking again).

    `told` holds the (question, reply) pairs already asked about: the same text in reply to the same question would
    get the same words and, at temperature 0, the same correction, so it is asked about once."""
    asked = (repr(conversation), reply)
    if asked in told:
        return None, 0
    told.add(asked)
    chain = {"source": label, "kind": kind, "first": stage, "then": []}
    info["chains"].append(chain)
    for k in range(1, limit + 1):
        said = said_of(reply)
        if said is None:
            break
        conversation = ask_again.question(conversation, reply, said)
        new = student([conversation], 0.0, k, "q", max_new)[0][0] or ""
        info["questions"] += 1
        source = f"{label}, {ask_again.times(k)}"
        if new.strip() and ask_again.same(new, reply):
            chain["then"].append("same")
            _refuse(out, route, source, stage, "the same task came back", again=base + k)
            break
        value, reason = gate_of(new)
        if value is not None:
            chain["then"].append("taken")
            return value, k
        stage = stage_of(reason)
        chain["then"].append(stage)
        _refuse(out, route, source, stage, reason, again=base + k)
        if stage not in ask_again.STAGES:
            break
        reply = new
    return None, 0


def _asked_again(out: dict, pending: dict, entry: dict, function: dict, student, limit: int, specs: int, answers: int,
                 max_new: int, prover, jobs: int, subject=None) -> str | None:
    """The last step of `verify(..., again=limit)`, taken when both routes have shown nothing: the replies they left
    in `pending` are asked about again (`_again`), whole answers first, then bodies of the specifications the
    function supports, then specifications, for which bodies are then asked as for any other. The route of the twin
    it shows, or None.

    The loop that mends a reply sees only the parser and the well-formed check; what decides whether a program is
    shown is as it was. That is the rule of the translate stage in Microsoft's neuro-formal-verification
    (arXiv:2608.21516, nfv/agent/translate.py), and handing an attempt back with the checker's words is SAFE's
    repair step (arXiv:2410.15756)."""
    info, told = out["asked again"], pending["told"]
    for label, stage, conversation, reply in pending["answers"]:
        task, k = _again(out, info, student, "answers", "answer", label, stage, conversation, reply,
                         lambda r: _whole(r, entry), ask_again.complaint, _gate_stage, limit, max_new, told)
        if task is None:
            continue
        text = surface.print_task(task)
        if text in pending["answer texts"]:
            info["chains"][-1]["then"][-1] = "already tried"
            continue
        pending["answer texts"].add(text)
        c = {"n": int(label.rsplit(" ", 1)[1]), "task": task, "text": text}
        if _answer(out, c, f"{label}, {ask_again.times(k)}", f"again_{info['questions']}", entry, function, prover, jobs,
                   subject, again=k):
            return "answers"
    for label, stage, s, conversation, reply in pending["bodies"]:
        text, k = _again(out, info, student, "specification", "body", label, stage, conversation, reply,
                         lambda r: spec_first.accept(r, s["spec"], entry), lambda r: ask_again.complaint(r, s["spec"]),
                         _gate_stage, limit, max_new, told)
        if text is None:
            continue
        if text in pending["body texts"]:
            info["chains"][-1]["then"][-1] = "already tried"
            continue
        pending["body texts"].add(text)
        if _body(out, s, text, f"{label}, {ask_again.times(k)}", f"again_{info['questions']}", entry, function, prover,
                 jobs, subject, again=k):
            return "specification"
    written, marks = [], {}
    for label, conversation, reply in pending["specifications"]:
        stage = _specification_stage(_specification_in(reply)[1])
        task, k = _again(out, info, student, "specification", "specification", label, stage, conversation, reply,
                         _specification_in, ask_again.complaint, _specification_stage, limit, max_new, told)
        if task is not None:
            source = f"{label}, {ask_again.times(k)}"
            written.append((source, task))
            marks[source] = {"again": k}
    supported, _false_at = _supported(out, written, entry, function, specs, subject, marks)
    if _bodies(out, supported, pending["body texts"], entry, function, student, answers, max_new, prover, jobs, subject,
               again=limit, marks=marks, told=told):
        return "specification"
    return None


def by_specification(entry: dict, function: dict, student, specs: int = 3, answers: int = 3, max_new: int = 1024,
                     prover=gate.prove, jobs: int = 2, subject=None, pending: dict | None = None, reader=None) -> dict:
    """Run the specification-first route (`_by_specification`). An error it raises carries the refusals and stages
    reached so far (`_reached`). With a `subject` the model is shown the function in that language. `pending`, when
    given, receives the replies the parser or the well-formed check refused (`verify`'s `again`).

    `reader`, when given, is called once there is a specification the function supports and gives t/reader_body.read's
    result. The body it read is tried under each such specification before the model is asked for one, and the result
    carries "reader": {"read": whether there was a body, "why": what stopped the reader, "shown": whether the twin has
    that body}."""
    out = _language({"fn": entry["fn"], "tests": entry["rec"]["test_list"], "refused": [], "stages": [], "specifications": [],
                     "shown": None, "specifications asked": specs, "bodies asked": 0}, subject)
    try:
        return _by_specification(out, entry, function, student, specs, answers, max_new, prover, jobs, subject, pending,
                                 reader)
    except Exception as error:
        _reached(error, out)
        raise


def _by_specification(out: dict, entry: dict, function: dict, student, specs: int, answers: int, max_new: int, prover, jobs: int,
                      subject=None, pending: dict | None = None, reader=None) -> dict:
    """SAFE's two stages with the function shown (arXiv:2410.15756): specifications written from the function and
    its docstring, each held against the function, then bodies for a supported one, each proved.
    {"shown": {...} | None, "refused": [...], "why"?}."""
    shown_code = function["shown"]
    language = "python" if subject is None else subject.fence
    written = []
    for attempt in range(specs):
        conversation = spec_first_rows.spec_question(entry, shown_code, language=language)
        reply = student([conversation], 0.0 if attempt == 0 else TEMPERATURE, 100 + attempt, "q", max_new)[0][0]
        label = f"specification {attempt + 1}"
        task, reason = _specification_in(reply)
        if task is None:
            stage = _specification_stage(reason)
            _refuse(out, "specification", label, stage, reason)
            if pending is not None and stage in ask_again.STAGES:
                pending["specifications"].append((label, conversation, reply))
            continue
        written.append((label, task))
    supported, false_at = _supported(out, written, entry, function, specs, subject)
    if not supported:
        why = "no specification the model wrote holds at your function's answers and pins them down"
        if false_at and function.get("doc") and len(false_at) == len([x for x in out["refused"] if "is false at your function's own answer" in x]) == len(written):
            # written from the docstring and the code, and false of what the code does: one of the two is not what was meant
            why += (f". Every one it wrote from your docstring is false at an answer your function gives (`{false_at[0]}`): "
                    "either the model misread the docstring, or the function does not do what it says")
        return dict(out, why=why)
    seen = set() if pending is None else pending["body texts"]
    if reader is not None and _read_body(out, supported, seen, reader(), entry, function, prover, jobs, subject):
        return out
    if _bodies(out, supported, seen, entry, function, student, answers, max_new, prover, jobs, subject, pending=pending):
        return out
    return dict(out, why="no body the model wrote answered as your function does and was proved")


def _supported(out: dict, written: list[tuple[str, dict]], entry: dict, function: dict, specs: int, subject=None,
               marks: dict | None = None) -> tuple[list[dict], list[str]]:
    """Score the specifications written and hold the kept ones against the function. Every one goes on record with
    its verdict and every refusal with its stage. Returns (the ones the function supports, each with what holding it
    to the function found; the function's own answers at which a refused one is false). `marks` gives, by source,
    what goes on everything recorded of a specification (`again`)."""
    fn, code, marks = entry["fn"], function["code"], marks or {}
    record: list = []
    kept, _counts = spec_first.kept_specifications(written, entry, specs, record)
    tasks, false_at = dict(written), []
    scored = {r["source"] for r in record}
    # every specification written, with its verdict; one that does not survive its own printing is "not scored"
    judged_now = ([{"source": r["source"], "verdict": r["verdict"], "scores": r["scores"], "spec": r["spec"],
                    **marks.get(r["source"], {})} for r in record]
                  + [{"source": s, "verdict": "not scored", **marks.get(s, {})} for s, _t in written if s not in scored])
    out["specifications"] = out["specifications"] + judged_now
    for r in record:
        mark = marks.get(r["source"], {})
        if r["verdict"] in ("dropped", "unscorable"):
            said, unmet = _ensures(tasks[r["source"]]), _unmet(tasks[r["source"]], entry)
            if "unscorable" in r["scores"]:
                _refuse(out, "specification", r["source"], "examples",
                        f"{said} cannot be judged on your examples ({r['scores']['unscorable']})", scores=r["scores"], **mark)
            elif unmet:
                how, example = unmet
                if how == "false":
                    false_at.append(example)
                _refuse(out, "specification", r["source"], "examples",
                        f"{said} {UNMET[how]} your function's own answer `{example}`", at=example, scores=r["scores"], **mark)
            else:
                c = r["scores"].get("completeness")
                _refuse(out, "specification", r["source"], "examples", f"{said} says too little"
                        + (f": it accepts {100 * (1 - c):.0f}% of the wrong results tried on your examples" if c is not None else ""),
                        scores=r["scores"], **mark)
    supported = []
    for k in kept:                                              # the function itself decides what a specification is worth
        mark = marks.get(k["source"], {})
        v = verify_probes.measure(k["task"], entry, code, subject=subject)
        for judged in judged_now:
            if judged["source"] == k["source"] and judged["verdict"] == "kept":
                judged["function"] = _held(v)
        if v["passes"]:
            supported.append({"label": k["source"], "spec": k["task"], "stage": v})
            continue
        a = v.get("agreement") or {}
        if a.get("status") == "disagrees" and a.get("args") is not None:
            call = f"{fn}({', '.join(map(_shown_literal, a['args']))}) == {_shown_literal(a.get('reference_said'))}"
            false_at.append(call)
            _refuse(out, "specification", k["source"], "specification check",
                    f"{_ensures(k['task'])} is false at your function's own answer `{call}`", at=call, **_held(v), **mark)
        else:
            _refuse(out, "specification", k["source"], "specification check", f"{_ensures(k['task'])}: {_of_yours(v['why'])}", **_held(v),
                    **mark)
    return supported, false_at


def _read_body(out: dict, supported: list[dict], seen: set, read: dict, entry: dict, function: dict, prover, jobs: int,
               subject=None) -> bool:
    """The body a reader took from the function by rule (t/reader_body.py), tried under each supported specification
    the way a model's is: the cheap gate, then `_body`. True when it is shown. No model is asked."""
    import reader_body                                          # and the lifter with it, for Rust only
    out["reader"] = {"read": read["task"] is not None, "why": read["why"], "shown": False}
    if read["task"] is None:
        return False
    language = "Python" if subject is None else subject.language
    for n, s in enumerate(supported, 1):
        label = f"{s['label']}, body read from your {language}"
        task, why = reader_body.under(s["spec"], read["task"])
        if task is None:
            _refuse(out, "specification", label, "other", why)
            continue
        text, why = spec_first.accept(loop_dataset.fence(surface.print_task(task).strip()), s["spec"], entry)
        if text is None:
            _refuse(out, "specification", label, _gate_stage(why), why)
            continue
        seen.add(text)
        if _body(out, s, text, label, f"read_{n}", entry, function, prover, jobs, subject,
                 unless=reader_body.not_worth_proving):
            out["shown"]["body"] = f"read from your {language}"
            out["reader"]["shown"] = True
            return True
    return False


def _bodies(out: dict, supported: list[dict], seen: set, entry: dict, function: dict, student, answers: int, max_new: int,
            prover, jobs: int, subject=None, pending: dict | None = None, again: int = 0, marks: dict | None = None,
            told: set | None = None) -> bool:
    """Ask for `answers` bodies for each supported specification, and put each one the cheap gate takes through
    `_body`. True when one is shown. `seen` holds the bodies already tried, so that none is tried twice.

    A body the parser or the well-formed check refuses is left in `pending` when that is given (the routes: it is
    asked about only if both end with nothing shown), or asked about at once, at most `again` times, when this is
    already the step that asks again."""
    shown_code, marks = function["shown"], marks or {}
    language = "python" if subject is None else subject.fence
    for s in supported:
        mark = marks.get(s["label"], {})
        for attempt in range(answers):
            conversation = spec_first_rows.proof_question(s["spec"], shown_code, language=language)
            reply = student([conversation], 0.0 if attempt == 0 else TEMPERATURE, attempt, "q", max_new)[0][0]
            out["bodies asked"] += 1
            if again:
                out["asked again"]["bodies asked"] += 1
            label, own, mended = f"{s['label']}, body {attempt + 1}", mark, False
            text, why = spec_first.accept(reply or "", s["spec"], entry)
            if text is None:
                stage = _gate_stage(why)
                _refuse(out, "specification", label, stage, why, **mark)
                if stage not in ask_again.STAGES:
                    continue
                if pending is not None:
                    pending["bodies"].append((label, stage, s, conversation, reply))
                    continue
                if not again:
                    continue
                before = mark.get("again", 0)
                text, k = _again(out, out["asked again"], student, "specification", "body", label, stage, conversation, reply,
                                 lambda r: spec_first.accept(r, s["spec"], entry),
                                 lambda r: ask_again.complaint(r, s["spec"]), _gate_stage, again, max_new, told, base=before)
                if text is None:
                    continue
                label, own, mended = f"{label}, {ask_again.times(k)}", {"again": before + k}, True
            if text in seen:
                if mended:
                    out["asked again"]["chains"][-1]["then"][-1] = "already tried"
                continue
            seen.add(text)
            if _body(out, s, text, label, f"answer_{out['bodies asked']}", entry, function, prover, jobs, subject, **own):
                return True
    return False


def _body(out: dict, s: dict, text: str, label: str, name: str, entry: dict, function: dict, prover, jobs: int,
          subject=None, unless=None, **mark) -> bool:
    """One body the cheap gate took for the supported specification `s`: compared with the function, then proved
    under `name`. True when it is shown; else it is refused with the stage. `unless`, asked between the two, gives a
    reason not to start the provers, or None. `mark` goes on the refusal."""
    fn, code, tests = entry["fn"], function["code"], entry["rec"]["test_list"]
    task = surface.parse(text)
    same = _compared(task, code, fn, tests, entry, subject)
    if not same.get("agrees"):
        where = f" (`{same['first'][7:]}` is the t program's answer, not yours)" if same.get("first") else ""
        _refuse(out, "specification", label, "same as the function",
                same["why"] if same.get("abstained") else f"it does not answer as your function does{where}",
                inputs=same.get("inputs"), first=same.get("first"), seeding=same.get("seeding", {}), **mark)
        return False
    why = unless(task) if unless else None
    if why:
        _refuse(out, "specification", label, "prover", why, **mark)
        return False
    named = se.rename_task(copy.deepcopy(task), f"{name}__{fn}")
    row = prover([named], jobs).get(named["name"])
    _level, proved = score_levels.answer_level("pass", row, None)
    if not proved:
        refuting = [k for k, cell in (row or {}).items() if str(cell).split(" / ")[0] == "refuted"]
        _refuse(out, "specification", label, "prover", f"refuted by {', '.join(refuting)}" if refuting else "no prover proved it",
                cells=dict(row or {}), **mark)
        return False
    out["shown"] = _shown(text, task, row, proved, s["stage"], same, entry, subject)
    if mark:
        out["asked again"].update(source=label, **mark)
    return True


def times(text: str) -> int:
    """The number `--ask-again` takes: how often a refused reply may be asked about, 0 or more."""
    n = int(text)
    if n < 0:
        raise argparse.ArgumentTypeError("a reply can be asked about 0 times or more")
    return n


def _asked_line(r: dict) -> list[str]:
    """What a person is told when the model was asked again (`verify`'s `again`): how often, and what came of it."""
    info = r.get("asked again") or {}
    n = info.get("questions")
    if not n:
        return []
    about = "a reply" if n == 1 else "replies"
    said = f"The model was asked again {n} time{'' if n == 1 else 's'} about {about} the parser or the well-formed check refused"
    return [said + (", and this program came of it." if info.get("shown") else ". Nothing came of it.")]


def render(r: dict, drawn: bool = False) -> str:
    lines = []
    if drawn:
        lines += ["No example was given, so these were taken from your function itself:"] + ["  " + t for t in r["tests"]] + [""]
    s = r["shown"]
    language = r.get("language", "Python")
    if s is None:
        lines.append("NO MATCH SHOWN: " + r["why"] + ".")
        lines += _asked_line(r)
    else:
        b = s["behind the specification"]
        mutants = spec_gate.mutant_report(b.get("mutated outputs rejected"), b.get("cross outputs rejected"))
        outside = b.get("drawn inputs outside its requires") or 0
        lines += ["MATCH: " + _match_verdict(r["fn"], s["proved by"], s["same as yours on"], language),
                  f"Provers that proved the t program: {', '.join(s['provers'])}."
                  + (f" Undecided: {', '.join(s['undecided'])}." if s["undecided"] else ""),
                  f"The sandbox comparison includes {b['tests passed']} example(s).",
                  f"Its specification holds at your function's answers on {b[f'agrees with the {language} on']} drawn inputs and "
                  f"{mutants}."
                  + (f" Its `requires` leaves out {outside} of the inputs drawn that your function answers." if outside else "")]
        if s.get("set aside"):
            lines.append(f"Your function gave no answer on {s['set aside']} more inputs (a panic, an overflow, an error result, "
                         "a value its parameter type cannot hold, or the time limit); those were set aside.")
        if s.get("body"):
            lines.append(f"Its body was {s['body']} by rule; the model wrote only the specification.")
        lines += [f"Posed with an adapter: {sentence}." for sentence in s.get("adapters", [])]
        lines += [x for x in [proof_kind.said(s["program"], "verify")] if x]
        lines += _asked_line(r)
        lines += ["", s["program"].rstrip(), "",
                  "Read the specification to decide whether it describes the function you intended. "
                  f"The {language} function can differ on other inputs."]
    for record in ([s] if s else []) + r.get("stages", []):
        seeding = record.get("seeding") or {}
        if seeding.get("mining error"):
            lines.append(f"{language} seed mining failed ({seeding['mining error']}).")
        if seeding.get("no preferred function"):
            lines.append(f"{language} seed placement: {seeding['no preferred function']}.")
        for key in ("skipped literals", "skipped boundaries", "skipped inputs"):
            for reason, count in seeding.get(key, {}).items():
                lines.append(f"{language} comparison {key}: {count} ({reason}).")
    if r["refused"]:
        lines += ["", "Not used:"] + ["  " + x for x in r["refused"]]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--student", required=True, help="host:port of the server holding the model")
    ap.add_argument("--student-name", default="student")
    ap.add_argument("--file", type=Path, required=True, help="a Python file with the function")
    ap.add_argument("--fn", help="the function's name, when the file has more than one")
    ap.add_argument("--test", action="append", default=[], help="your own example, an `assert f(arguments) == value` line; repeat")
    ap.add_argument("--whole", type=int, default=5, help="whole answers asked for first (0: write the specification first, as V1 measured)")
    ap.add_argument("--specs", type=int, default=3, help="specifications asked for")
    ap.add_argument("--answers", type=int, default=3, help="bodies asked for a specification")
    ap.add_argument("--ask-again", type=times, default=0, metavar="N",
                    help="when nothing is shown: hand each reply the parser or the well-formed check refused back to "
                         "the model with what was said of it, at most N times (0: never)")
    ap.add_argument("--jobs", type=int, default=2, help="provers at once")
    ap.add_argument("--reference", action="store_true",
                    help="the writer has never seen t: put the language's reference before each question")
    ap.add_argument("--max-new", type=int, default=1024, help="tokens an answer may take")
    ap.add_argument("--save-t", type=Path, metavar="FILE", help="write the proved t program here")
    ap.add_argument("--save-python", type=Path, metavar="FILE", help="write the tested Python translation of the proved t program here")
    ap.add_argument("--certificate", type=Path, metavar="FILE", help="write the certificate here, for `dawnr check`")
    ap.add_argument("--json", type=Path)
    a = ap.parse_args(argv)
    try:
        function = read_function(source_text(a.file), a.fn)
        entry, drawn = entry_for(function, a.test)
    except OSError as error:
        raise SystemExit(f"verify: cannot read {a.file}: {error.strerror}")
    except Refused as refused:
        raise SystemExit(f"verify: {refused}")
    student = python_beside.api_decode("openai", [a.student], a.student_name)
    r = verify(entry, function, python_beside.referenced(student) if a.reference else student, a.specs, a.answers, max_new=a.max_new, jobs=a.jobs,
               whole=a.whole, again=a.ask_again)
    print(render(r, drawn))
    if a.json:
        a.json.write_text(json.dumps(r, indent=1, default=str) + "\n", encoding="utf-8")
    shown = r["shown"] or {}
    if a.save_t and shown:
        a.save_t.write_text(shown["program"].rstrip() + "\n", encoding="utf-8")
        print(f"\nt program written to {a.save_t}")
    if a.save_python:
        source = (shown.get("python") or {}).get("source")
        if source:
            a.save_python.write_text(source if source.endswith("\n") else source + "\n", encoding="utf-8")
            print(f"\nTested Python translation of the proved t program written to {a.save_python}")
        else:
            print(f"\nNothing written to {a.save_python}: no tested Python translation is available.", file=sys.stderr)
    if a.certificate:
        import certificate
        made = certificate.from_verify(r, function)
        if made:
            certificate.write(a.certificate, made)
            print(f"\nCertificate written to {a.certificate}; `dawnr check` replays it on any machine, without the model.")
        else:
            print(f"\nNothing written to {a.certificate}: no proved t program with a matching Python comparison.", file=sys.stderr)
    return 0 if r["shown"] else 1


if __name__ == "__main__":                                      # pragma: no cover
    raise SystemExit(main())
