#!/usr/bin/env python3
"""t/lift_check_rust.py -- the body check: a t program made by the rule-based reader from a plain Rust function, held
beside the function on many inputs.

    r = lift_check_rust.compare(task, function, subject, source)
    r["outcome"]        # "agrees", "disagrees", "too few answered" or "signature differs"

`task` is the t program (the reader's, parsed), `function` is what t/rust_read.py read from the file, `subject` answers
for the function (t/rust_subject.py's RustSubject, compiled once and run in the sandbox; a stand-in in tests) and
`source` is the file's text. The function is the oracle for what the program must do, as in VERT (arXiv:2404.18852),
which checks a candidate Rust translation against an oracle by property-based testing; two implementations, the same
inputs and any disagreement a bug is differential testing, as t/to_python.py uses it. This is the safety net under the
whole reader: a wrong reading of one construct must come out as a disagreement, so the check itself is tested on
planted wrong readings (t/test_lift_check_rust.py), as arXiv:2611.23839 asks of every check, and its inputs include the
ends of the integer widths, where a cast that wraps or an arithmetic that overflows tells a right reading from a wrong
one and where the small inputs of t/interp.py's domain never go.

The rule, per input:
  - Rust gives no answer (a panic, an overflow, a time out): the input is set aside and nothing is claimed. The program
    may hold any value there. A translation is free where the original has no defined behaviour, and a divergence
    only there is not counted, as arXiv:2611.23839 does it.
  - Rust answers and the program gives the same value (to_python._t_same: the same type at every level): answered.
  - Rust answers and the program gives another value, has no value (an undefined index or division, a result never
    set), or the program's `requires` does not hold: a disagreement. The first one, in the order below, is kept.
  - Rust answers and the interpreter runs out of steps or loop turns: counted apart, `t out of steps`; it decides nothing.
An input a parameter's Rust type cannot hold (a negative number for a u32, 300 for a u8) is never drawn: Rust cannot be
given it, and a draw of 200 would be mostly such inputs for a narrow type.

The outcome is `disagrees` on any disagreement; else `too few answered` when fewer than MIN_ANSWERED inputs were
answered; else `agrees`. A function that answers on too few inputs is refused, not shown: nothing is compared on nothing.

The inputs, in this order and without repeats:
  1. up to `n` from the interpreter's own domain (interp.domain), the ladders of small integers and short sequences
     that the rest of the toolchain compares on;
  2. the arguments of the file's own direct tests, when every argument is an integer, a bool or a list of them;
  3. the integers written in the source and their neighbours (python_seeds.additions, with the subject's `seeds`);
  4. the edges: for each integer parameter, the least and greatest value of every Rust integer width that lies inside the
     parameter's own Rust type, each with its two neighbours, and 0, 1 and -1; for each parameter that is a sequence
     of integers, a sequence of one element at each such edge of the element's type, then a 0 followed by it (the
     drawn sequences of a `&[u16]` hold 0 to 40 only, so a cast of an element that wraps at 256 is met nowhere
     else); one parameter at an edge at a time, the others at a drawn point; at most EDGE_LIMIT inputs, dealt out
     to the parameters in turn.
The domain's integers reach 2 ** 31 and its neighbours, 10 ** 6 and 40 either side of 0, so a cast to i32 is met; they
never reach 255 or 256, 65535 or 65536, 2 ** 32 or 2 ** 63, which a cast of a narrow parameter (u16 as u8) or of an
unsigned one (u64 as i64) is wrong at and nowhere else the first two sources go.

Rust's no answer is the subject's: `subject.NoAnswer`, the exceptions its `answer(args)` raises where the function
gives none (rust_subject.RustSubject: the sandbox's call error and time out).
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import interp                                                   # noqa: E402
import python_seeds                                             # noqa: E402
import rust_read                                                # noqa: E402
import to_python                                                # noqa: E402
import typed_values                                             # noqa: E402

MIN_ANSWERED = 10               # fewer answered inputs than this say too little to call a program the function's twin
EDGE_LIMIT = 128                # inputs from the edges of the integer widths, all parameters together: three 64-bit
                                # parameters, 34 edges each, are not cut
EDGE_BASES = 8                  # how many drawn points the other parameters are taken from, in turn
WIDTHS = (8, 16, 32, 64, 128)
KINDS = ("value", "list")       # the boundary forms this check carries: ints, bools and pairs as they are, sequences as lists


# ---------------------------------------------------------------- the signature

def _t_name(ty) -> str:
    if isinstance(ty, str):
        return ty
    (kind, inner), = ty.items()
    if kind == "pair":
        return "(" + ", ".join(_t_name(x) for x in inner) + ")"
    if kind == "seq":
        return f"seq<{_t_name(inner)}>"
    return kind


def _rust_name(ty: dict) -> str:
    k = ty["k"]
    if k == "int":
        return ty["name"]
    if k == "seq":
        return f"a Vec or slice of {_rust_name(ty['of'])}"
    if k == "tuple":
        return "(" + ", ".join(_rust_name(x) for x in ty["of"]) + ")"
    return {"str": "a text", "option": "an Option", "unit": "nothing"}.get(k, k)


def _lined(t, r: dict) -> bool:
    """Whether a t type and a Rust type of the function's answer or parameter stand for the same values."""
    k = r["k"]
    if t == "int":
        return k == "int"
    if t == "bool":
        return k == "bool"
    if t == "seq":
        return k == "seq" and r["of"]["k"] == "int"
    if isinstance(t, dict) and len(t) == 1:
        (kind, inner), = t.items()
        if kind == "seq":
            return k == "seq" and _lined(inner, r["of"])
        if kind == "pair":
            return k == "tuple" and len(r["of"]) == 2 and all(_lined(a, b) for a, b in zip(inner, r["of"]))
    return False


def signature(task: dict, function: dict) -> str | None:
    """None when the task's parameters and result line up with the Rust function's: the same count, an integer with an
    integer, a bool with a bool, a sequence with a Vec or a slice, a pair with a pair of two. Else one sentence saying
    what does not. A text, an Option, an array changed in place and a tuple of more than two are not compared here."""
    rust, fn = function["rust"], function["fn"]
    params = task["params"]
    if len(params) != len(rust["params"]):
        return f"the t program takes {len(params)} parameter(s) and the Rust function `{fn}` takes {len(rust['params'])}"
    if len(task["returns"]) != 1:
        return f"the t program has {len(task['returns'])} results and the Rust function `{fn}` has one answer"
    if task.get("modifies"):
        return "the t program changes an argument in place, which this check does not compare"
    for p, q in zip(params, rust["params"]):
        if not _lined(p["type"], q["type"]):
            return (f"the parameter `{p['name']}` is `{_t_name(p['type'])}` in the t program and `{q['written']}` in the "
                    f"Rust function `{fn}`")
    ret = task["returns"][0]["type"]
    if not _lined(ret, rust["answer"]):
        return f"the result is `{_t_name(ret)}` in the t program and {_rust_name(rust['answer'])} in the Rust function `{fn}`"
    return None


# ---------------------------------------------------------------- what a Rust type can hold

def bounds(name: str) -> tuple[int, int]:
    """The least and the greatest value of a Rust integer type (isize and usize as 64 bits)."""
    bits = 64 if name in ("isize", "usize") else int(name[1:])
    if name[0] == "i":
        return -(1 << (bits - 1)), (1 << (bits - 1)) - 1
    return 0, (1 << bits) - 1


def _holds(value, ty: dict) -> bool:
    """Whether the Rust type can hold this Python value (an int in range, a bool, lists and tuples of them)."""
    k = ty["k"]
    if k == "int":
        lo, hi = bounds(ty["name"])
        return type(value) is int and lo <= value <= hi
    if k == "bool":
        return type(value) is bool
    if k == "seq":
        return isinstance(value, (list, tuple)) and all(_holds(v, ty["of"]) for v in value)
    if k == "tuple":
        return isinstance(value, tuple) and len(value) == len(ty["of"]) and all(_holds(v, t) for v, t in zip(value, ty["of"]))
    return False


def edge_values(lo: int, hi: int) -> list[int]:
    """0, 1, -1, then for each integer width, narrow to wide, the least value of its signed type, the greatest of it and
    the greatest of its unsigned type, each followed by its two neighbours: those that lie in [lo, hi], the range of the
    parameter's own type, and only for an end that does. 255 and 256 are what a cast to u8 is wrong at, 128 a cast to i8."""
    out = [0, 1, -1]
    for bits in WIDTHS:
        for end in (-(1 << (bits - 1)), (1 << (bits - 1)) - 1, (1 << bits) - 1):
            if lo <= end <= hi:
                out += [end, end - 1, end + 1]
    return list(dict.fromkeys(v for v in out if lo <= v <= hi))


# ---------------------------------------------------------------- the inputs

class _Inputs:
    """The inputs of one comparison, as t values keyed by parameter name, and what Rust is given for each."""

    def __init__(self, task: dict, function: dict):
        self.task, self.function, self.notes = task, function, []
        self.names = [(p["name"], p["type"]) for p in task["params"]]
        self.types = [q["type"] for q in function["rust"]["params"]]
        self.ins, self.out = to_python._boundary_kinds(task, [])

    def key(self, env: dict) -> tuple:
        return tuple(env[n] for n, _ in self.names)

    def args(self, env: dict) -> list:
        """What Rust is given: the parameters as the boundary writes them (a sequence a list, a pair a tuple)."""
        return [to_python._t_value_to_py(env[n], kind) for (n, _), kind in zip(self.names, self.ins)]

    def fits(self, args: list) -> bool:
        return all(_holds(v, ty) for v, ty in zip(args, self.types))

    def drawn(self, n: int) -> list[dict]:
        out = []
        for env in interp.domain(self.task, self.names, interp.MAX_POINTS):
            if len(out) >= n:
                break
            if self.fits(self.args(env)):
                out.append(env)
        return out

    def from_file(self, source: str, seen: set) -> list[dict]:
        """The arguments of the file's direct tests that are integers, bools and lists of them, at the parameters' types."""
        out = []
        for line in rust_read.file_examples(source, self.function["fn"]):
            try:
                call = ast.parse(line).body[0].test.left
                values = [ast.literal_eval(a) for a in call.args]
            except (SyntaxError, ValueError, AttributeError, IndexError, TypeError, RecursionError):
                continue
            env = self._env(values)
            if env is not None and self.key(env) not in seen and self.fits(self.args(env)):
                seen.add(self.key(env))
                out.append(env)
        return out

    def _env(self, values: list) -> dict | None:
        if len(values) != len(self.names):
            return None
        env = {}
        for value, (name, ty) in zip(values, self.names):
            if ty == "int" and type(value) is int:
                env[name] = value
            elif ty == "bool" and type(value) is bool:
                env[name] = value
            elif (ty == "seq" or ty == {"seq": "bool"}) and isinstance(value, list):
                want = int if ty == "seq" else bool
                if not all(type(v) is want for v in value):
                    return None
                env[name] = tuple(value)
            else:
                return None
        return env

    def integers(self, source: str, seen: set, subject, n: int) -> list[dict]:
        """The integers written in the source and their neighbours, set into the drawn inputs (python_seeds.additions)."""
        def make_probe(env, maximum, remaining):
            args = self.args(env)
            if not self.fits(args):
                raise ValueError("outside the Rust types")
            size = remaining - python_seeds._seed_value_budget(env.values(), maximum, remaining)
            return self.key(env), env, size, args
        tried = set()
        extra, report = python_seeds.additions(self.task, source, self.function["fn"], self.names, seen, tried, n, make_probe,
                                               seeds=subject.seeds)
        for env in extra:
            seen.add(self.key(env))
        if report.get("mining error"):          # the third source is lost: say so rather than agree on less, unsaid
            self.notes.append(f"the integers written in the source could not be read ({report['mining error']})")
        return extra

    def edges(self, bases: list[dict], seen: set) -> list[dict]:
        """One parameter at a time at an edge of an integer width, the others at a drawn point: an integer parameter at
        the edge itself, a sequence of integers as one element at the edge and then as a 0 followed by it. Dealt out
        to the parameters in turn so a cap cuts the widest widths of all of them alike."""
        columns = []
        for i, (name, ty) in enumerate(self.names):
            rust = self.types[i]
            if ty == "int" and rust["k"] == "int":
                columns.append((name, edge_values(*bounds(rust["name"]))))
            elif ty == "seq" and rust["k"] == "seq" and rust["of"]["k"] == "int":
                ends = edge_values(*bounds(rust["of"]["name"]))
                columns.append((name, [(v,) for v in ends] + [(0, v) for v in ends]))
        out = []
        if not bases:
            return out
        for turn in range(max((len(c) for _, c in columns), default=0)):
            for name, values in columns:
                if turn < len(values) and len(out) < EDGE_LIMIT:
                    env = {**bases[len(out) % len(bases)], name: values[turn]}
                    if self.key(env) not in seen:
                        seen.add(self.key(env))
                        out.append(env)
        return out


# ---------------------------------------------------------------- the comparison

def _t_gives(task: dict, env: dict, ret_type, out: str, dts: dict) -> tuple[str, object]:
    """What the program gives at an input: ("value", v) as Python writes it, ("steps", None) when the interpreter ran out
    of steps, or ("none", why) with the words to show."""
    try:
        got, refusal = to_python._interp_result(task, env)
    except (interp.Budget, RecursionError):
        return "steps", None
    except (interp.Undef, ZeroDivisionError) as why:
        return "none", f"no answer: {why}"
    if refusal:
        return "none", "outside requires"
    if got is None:
        return "none", "no answer: the result was never set"
    try:
        return "value", to_python._t_value_to_py(typed_values.runtime_value(got, ret_type, dts), out)
    except (ValueError, TypeError, OverflowError, typed_values.Unreadable) as why:
        return "none", f"no answer: the result is not a value of its type ({why})"


def compare(task: dict, function: dict, subject, source: str = "", n: int = 200) -> dict:
    """The program held beside the function: see the module's text for the rule and for the inputs. The result:
    outcome, inputs (tried), answered, set aside, t out of steps, from ({drawn, file tests, integers, edges}), first (the
    first disagreement, {args, rust, t}, or None) and why."""
    result = {"outcome": "signature differs", "inputs": 0, "answered": 0, "set aside": 0, "t out of steps": 0,
              "from": {"drawn": 0, "file tests": 0, "integers": 0, "edges": 0}, "first": None, "why": ""}
    why = signature(task, function)
    if why is None:
        try:
            inputs = _Inputs(task, function)
        except to_python.Uncarried as uncarried:
            why = f"the comparison cannot carry {uncarried}"
        else:
            if any(k not in KINDS for k in [*inputs.ins, inputs.out]):
                why = "the comparison does not carry a parameter or the result written as this one is"
    if why is not None:
        return {**result, "why": why}
    ret_type = task["returns"][0]["type"]
    dts = typed_values.datatypes_of(task)
    drawn = inputs.drawn(n)
    seen = {inputs.key(env) for env in drawn}
    files = inputs.from_file(source, seen)
    integers = inputs.integers(source, seen, subject, n)
    edges = inputs.edges(drawn[:EDGE_BASES], seen)
    result["from"] = {"drawn": len(drawn), "file tests": len(files), "integers": len(integers), "edges": len(edges)}
    first = None
    for env in [*drawn, *files, *integers, *edges]:
        result["inputs"] += 1
        try:
            rust = subject.answer(inputs.args(env))
        except subject.NoAnswer:
            result["set aside"] += 1
            continue
        state, value = _t_gives(task, env, ret_type, inputs.out, dts)
        if state == "steps":
            result["t out of steps"] += 1
        elif state == "value" and to_python._t_same(rust, value):
            result["answered"] += 1
        elif first is None:
            first = {"args": inputs.args(env), "rust": rust, "t": value}
    result["first"] = first
    if first is not None:
        result["outcome"] = "disagrees"
        shown = first["t"] if isinstance(first["t"], str) and not isinstance(first["rust"], str) else repr(first["t"])
        result["why"] = f"at {first['args']!r} the Rust function answers {first['rust']!r} and the t program gives {shown}"
    elif result["answered"] < MIN_ANSWERED:
        result["outcome"] = "too few answered"
        result["why"] = (f"the Rust function answered and the program agreed on {result['answered']} of {result['inputs']} "
                         f"inputs; at least {MIN_ANSWERED} are needed ({result['set aside']} set aside, "
                         f"{result['t out of steps']} out of steps)")
    else:
        result["outcome"] = "agrees"
        result["why"] = (f"the program gave the Rust function's answer on {result['answered']} of {result['inputs']} inputs; "
                         f"{result['set aside']} set aside where Rust gave none, {result['t out of steps']} out of steps")
    if inputs.notes:
        result["why"] += "; " + "; ".join(inputs.notes)
    return result
