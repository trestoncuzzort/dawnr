#!/usr/bin/env python3
r"""t/c_machine.py - one C function with an ACSL contract, as a `t` task that keeps C's integer limits.

    python3 t/c_machine.py FILE.c --function NAME [--sites] [-I DIR] [-D NAME[=VALUE]] [-std=STD]

The C compiler preprocesses the file: T_CC (split like a command line), else gcc, cc or clang on PATH. It must
target x86-64 Linux (LP64): char signed and 8 bits, short 16, int 32, long, long long and size_t 64. A C integer is
a t `int`. Each operation C can leave undefined is a call of a small t method whose `requires` is exactly the
defined case, so every prover owes it at the call. Unsigned arithmetic and conversions to unsigned are reductions
modulo 2^width. A conversion to a narrower signed type follows GCC (reduce modulo 2^width into range). Contracts
are read over mathematical integers; only the body is machine arithmetic. The task assumes only what the contract
says and what a parameter's type guarantees. A construct this file does not handle is refused by name, never
guessed.

A call that never returns (`__builtin_unreachable`, `__builtin_trap`, or a function that some declaration of the file
says noreturn) ends its path. The path becomes a call of the method `unreachable`, whose requires is false there, so the
provers must show the path impossible. Such a call is accepted only as a statement that ends a path: alone, after
calls, in an assert's expansion, or in an if branch. Anywhere else it is refused, as any other call is.

A call of a function whose body is in the file is proved from that body. The callee is translated by the same code as
the function itself, with its own contract, and each of its outputs (its value, and each place it may write through its
own calls too) becomes one method. The caller calls all of them on the values before the call, owes the callee's
`requires` there, and then assigns what was written. A call of anything else is refused. A callee that writes stands
alone or is a whole right side; one that writes nothing may also stand anywhere it is always evaluated.

Shifts take a constant count and `&`, `|`, `^` one constant operand; they become divisions, remainders and products
with constants. A file-scope integer, or a field of a file-scope struct, is one more input, and a result where it is
written; a pointer parameter must be declared apart from it when either is written. Of a union, one member only may be
named.

C's double and float are t's "float" and "float32": each operation rounds once and owes a finite result. They are
taken only where the compiler rounds each operation to its own size and fuses none. A float read from outside must be
shown finite by the requires. In a contract, whose numbers are real, floats are compared, and an operation on them is
taken only under the cast that rounds it.

A translated task must go through `tlib.verify`. A contradictory `requires` makes every `ensures` provable;
`tlib.verify` refuses such a task (`harness.twin_for`: `no-input`), lowering and verifying it alone does not.

The C statement and expression parser and the contract parser are t/lift_acsl.py's.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections import Counter, namedtuple
from dataclasses import dataclass, replace
from fractions import Fraction
from pathlib import Path

import interp
import surface
import tlib
from lift_acsl import (BOOLEAN, CONTRACT_WORDS, GLOBAL_WORDS, INTEGER, NUM_RE, AcslRefusal, CType, E, Func, LoopAnnot,
                       Parser, Program, Tok, Translator, declared_names, free_vars, merge_contracts, one_contract,
                       parse_contract, parse_logic_globals, scan, subst, type_shape, walk)

Refused = AcslRefusal

# ------------------------------------------------------------------- C types --

# An integer type; _Bool is the one-bit unsigned type, `bit` marks the other one-bit unsigned type (a bit-field,
# whose store reduces modulo 2 where _Bool's tests for nonzero).
IT = namedtuple("IT", "signed bits bit", defaults=(False,))
BOOL, INT, SIZE_T = IT(False, 1), IT(True, 32), IT(False, 64)
BITS = {"char": 8, "short": 16, "int": 32, "long": 64}

# C's double and float, t's "float" and "float32".
FT = namedtuple("FT", "bits")
F64, F32 = FT(64), FT(32)
FLOAT_NAMES = {F64: "float", F32: "float32"}


# A pointer to a struct in the memory form: t's "ref". `tag` is the struct's, None for the null constant.
Ref = namedtuple("Ref", "tag const")
NULL = {"null": True}


def ttype(t) -> str:
    """The t type of a variable of the C type t."""
    return FLOAT_NAMES[t] if isinstance(t, FT) else "ref" if isinstance(t, Ref) else "int"


def low(t: IT) -> int:
    return -(1 << (t.bits - 1)) if t.signed else 0


def high(t: IT) -> int:
    return (1 << (t.bits - 1)) - 1 if t.signed else (1 << t.bits) - 1


def tag(t: IT) -> str:
    return "ref" if isinstance(t, Ref) else ("i" if t.signed else "u") + str(t.bits)


def promote(t: IT) -> IT:
    if isinstance(t, Ref):
        raise Refused("pointer-arithmetic", "an operation on a pointer")
    return INT if t.bits < 32 else t


def common(a: IT, b: IT) -> IT:
    """The usual arithmetic conversions (ISO C 6.3.1.8). long and long long have one representation, so merging
    their ranks changes no value."""
    if isinstance(a, Ref) or isinstance(b, Ref):     # a comparison or `?:`; the other side is a pointer or 0
        return next((x for x in (a, b) if isinstance(x, Ref) and x.tag), Ref(None, False))
    if isinstance(a, FT) or isinstance(b, FT):
        return F64 if F64 in (a, b) else F32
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


def flit(t: FT, q):
    """The float of size t that has exactly the value q."""
    return op(FLOAT_NAMES[t], {"rat": list(Fraction(q).as_integer_ratio())})


def zero_of(t):
    return flit(t, 0) if isinstance(t, FT) else NULL if isinstance(t, Ref) else I(0)


def without_old(x):
    """A t term with its `old` wrappers removed."""
    if isinstance(x, dict):
        return without_old(x["old"]) if set(x) == {"old"} else {k: without_old(v) for k, v in x.items()}
    return [without_old(v) for v in x] if isinstance(x, list) else x


def rounded(t: FT, q):
    """The rational q rounded once to the nearest value of the size t, ties to even; Refused past the largest."""
    try:
        return Fraction(interp.round_fraction(q, FLOAT_NAMES[t]))
    except OverflowError:
        raise Refused("literal", "a value past the largest finite " + FLOAT_NAMES[t]) from None


def float_value(text: str) -> tuple:
    """(exact value, suffix) of a floating constant as written, decimal or hexadecimal."""
    suffix = text[-1].lower() if text[-1] in "fFlL" else ""
    body = text[:len(text) - len(suffix)].lower()
    exponent = re.search(r"[p]([+-]?\d+)$" if body.startswith("0x") else r"e([+-]?\d+)$", body)
    if exponent and abs(int(exponent.group(1))) > 20000:
        raise Refused("literal", text)
    if not body.startswith("0x"):
        return Fraction(body), suffix
    whole, _, part = body[2:exponent.start()].partition(".")
    return Fraction(int(whole + part, 16), 16 ** len(part)) * Fraction(2) ** int(exponent.group(1)), suffix


def is_bool(x) -> bool:
    if "ite" in x:
        return is_bool(x["ite"]["then"])
    return "bool" in x or "forall" in x or "exists" in x \
        or x.get("op") in ("==", "!=", "<", "<=", ">", ">=", "and", "or", "not", "implies")


def as_bool(x):
    """A contract term where a predicate is wanted: nonzero."""
    return x if is_bool(x) else op("!=", x, I(0))


def as_int(x):
    """A contract predicate where a term is wanted: 1 or 0."""
    return ite(x, I(1), I(0)) if is_bool(x) else x


def trunc_quotient(a, b):
    """C's quotient, truncated toward zero; t's div is Euclidean and agrees with it on a non-negative dividend."""
    return ite(op(">=", a, I(0)), op("div", a, b), op("neg", op("div", op("neg", a), b)))


def trunc_remainder(a, b):
    return ite(op(">=", a, I(0)), op("mod", a, b), op("neg", op("mod", op("neg", a), b)))


def masked(x, c: int):
    """x & c for any integer x and constant c, both read as two's complement of unbounded width, which gives C's
    result for every type once both are converted to it. Each run of set bits of c is cut out of x by a floor
    division and a remainder; a negative c is all ones but the bits of ~c."""
    if c < 0:
        return op("-", x, masked(x, ~c))
    total, first = None, 0
    while c >> first:
        if not c >> first & 1:
            first += 1
            continue
        end = first
        while c >> end & 1:
            end += 1
        part = op("mod", x if not first else op("div", x, I(1 << first)), I(1 << (end - first)))
        if first:
            part = op("*", part, I(1 << first))
        total = part if total is None else op("+", total, part)
        first = end
    return I(0) if total is None else total


def combined(o: str, x, c: int):
    """x & c, x | c or x ^ c."""
    both = masked(x, c)
    if o == "&":
        return both
    return op("-", op("+", x, I(c)), both if o == "|" else op("*", I(2), both))


def constant_term(x):
    """The value of a t term made of constants only, else None."""
    if "int" in x:
        return x["int"]
    values = [constant_term(y) for y in x.get("args", [])]
    if not values or None in values:
        return None
    if x["op"] == "neg":
        return -values[0]
    return FOLD[x["op"]](*values) if x["op"] in ("+", "-", "*") else None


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


# ------------------------------------------------------------- preprocessing --

# What the compiler predefines must say this; anything else is another data model.
TARGET = {"__x86_64__": "1", "__LP64__": "1", "__CHAR_BIT__": "8", "__SIZEOF_SHORT__": "2", "__SIZEOF_INT__": "4",
          "__SIZEOF_LONG__": "8", "__SIZEOF_LONG_LONG__": "8", "__SIZEOF_POINTER__": "8", "__SIZEOF_SIZE_T__": "8"}
OPTIONS = ("-D", "-U", "-I", "-std=", "-isystem")
# Pragmas that change neither what the code means nor the macro table: include guards, diagnostics, visibility of
# symbols, and the floating-point STDC pragmas, which refuse floats alone (float_ban).
PRAGMAS = {("once",), ("message",), ("STDC",), ("GCC", "diagnostic"), ("GCC", "system_header"),
           ("GCC", "visibility"), ("GCC", "poison"), ("GCC", "warning"), ("GCC", "error"), ("GCC", "dependency")}
LINEMARKER = re.compile(r'#\s*(\d+)\s+"((?:[^"\\]|\\.)*)"([\s\d]*)$')
DEFINE = re.compile(r"#\s*define\s+(\w+)(\([^)]*\))?\s*(.*)$", re.S)
UNDEF = re.compile(r"#\s*undef\s+(\w+)")
# The compiler consumes these without a trace in its output, so the macro table could not follow them.
INVISIBLE = re.compile(r"\b(push_macro|pop_macro|_Pragma)\b")
COMMENT_OR_STRING = re.compile(r"""//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'""", re.S)
# ACSL reads `-->` and `==>` as one operator; in C code they are two
SPLIT = {"-->": ("--", ">"), "==>": ("==", ">")}


def compiler() -> list:
    env = os.environ.get("T_CC")
    if env:
        return [w.strip('"') for w in shlex.split(env, posix=os.name != "nt")]
    for name in ("gcc", "cc", "clang"):
        if shutil.which(name):
            return [name]
    raise Refused("no-compiler", "set T_CC to a gcc or clang")


def preprocess(c_file, includes=(), defines=(), std=None, options=()) -> tuple:
    """(plain, commented, sources, about): the file as the compiler preprocesses it; again keeping comments and the
    #define and #undef lines; the text of each file read; and which compiler and language mode did it. `options`
    may only be -D, -U, -I, -std= and -isystem."""
    if Path(c_file).suffix != ".c":
        raise Refused("not-c", Path(c_file).name, Path(c_file).name)
    path = Path(c_file).resolve()
    cwd = path.parent

    def place(d):
        d = str(Path(d).resolve())
        # a compiler behind a wrapper takes only relative paths from a Windows caller
        return os.path.relpath(d, cwd).replace(os.sep, "/") if os.name == "nt" else d
    command = compiler()
    for o in command[1:]:
        if o.startswith(("-f", "-m")):
            raise Refused("compiler-option", o)
        # a mode option would switch the compile check off, or change what the -E runs print
        if o in ("-E", "-S", "-c", "-fsyntax-only") or o.startswith(("-x", "-M")):
            raise Refused("compiler-option", o)
    args = []
    for o in options:
        if not o.startswith(OPTIONS):
            raise Refused("compiler-option", o)
        args.append(o)
    args += ["-I" + place(d) for d in includes] + ["-D" + d for d in defines] + (["-std=" + std] if std else [])
    for a in args:
        if INVISIBLE.search(a):
            raise Refused("pragma", a)

    def run(words, reason="preprocessor"):
        try:
            done = subprocess.run(command + words, cwd=cwd, capture_output=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise Refused("preprocessor", f"{command[0]}: {e}") from None
        if done.returncode:
            lines = done.stderr.decode("utf-8", "replace").splitlines()
            raise Refused(reason, next((x for x in lines if "error" in x), lines[0] if lines else "failed"))
        return done.stdout.decode("utf-8", "replace")
    # gcc prints a `pch_preprocess` pragma when it takes a header from a precompiled one, wherever on the search path
    # that one was found; the check on the pragma (read_preprocessed) refuses it
    gcc = any(Path(w).name == "gcc" or Path(w).name.endswith("-gcc") for w in command)
    pch = ["-fpch-preprocess"] if gcc else []
    plain, commented = run(["-E", *pch, *args, path.name]), run(["-E", "-C", "-dD", *pch, *args, path.name])
    if re.search(r"#\s*pragma\s+GCC\s+pch_preprocess\b", plain):
        raise Refused("precompiled-header", "the compiler used a precompiled header", path.name)
    # the compiler's own checks: a file it rejects is not a program t can say anything about; warnings pass
    run(["-fsyntax-only", *args, path.name], "does-not-compile")
    sources = {}
    for line in commented.splitlines():
        m = LINEMARKER.match(line)
        if m and (cwd / m.group(2)).is_file():
            sources[m.group(2)] = (cwd / m.group(2)).read_text(encoding="utf-8", errors="replace")
    for name in sources:                                    # a `<file>.gch` beside any file read is a precompiled one
        p = cwd / name
        if (p.parent / (p.name + ".gch")).exists():
            raise Refused("precompiled-header", f"{p.name}.gch", name)
    cc_std = " ".join(w for w in command[1:] if w.startswith("-std"))
    mode = " ".join(a for a in args if a.startswith("-std=")) \
        or (f"{cc_std} from the compiler command" if cc_std else "the compiler's default -std")
    about = f"preprocessed by {run(['--version']).splitlines()[0]} with {mode}"
    return plain, commented, sources, about


def check_sources(files: set, sources: dict) -> None:
    """No file read, system headers aside, may hold `push_macro`, `pop_macro` or `_Pragma`."""
    for name in sorted(files):
        if name not in sources:
            raise Refused("preprocessor", f"no source text for {name}")
        text = sources[name].replace("??/", "\\").replace("\\\r\n", "").replace("\\\n", "")
        m = INVISIBLE.search(COMMENT_OR_STRING.sub(" ", text))
        if m:
            raise Refused("pragma", m.group(1), name)


def pragma_words(text: str) -> str:
    """The line without its comments, which the compiler keeps there when it is told to keep comments."""
    text = COMMENT_OR_STRING.sub(lambda m: " " if m.group().startswith("/") else m.group(), text)
    return " ".join(text.lstrip("# ").split())


# lift_acsl's scanner knows integer constants only, so a floating one is hidden in a name while it scans. Comments,
# strings, directive lines and other words are passed over; `0..n` is a range.
HIDDEN = "__tfloat__"
NUMBER = re.compile(r"""(?P<skip>//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'"""
                    r"""|^[ \t]*\#(?:\\\n|[^\n])*|[A-Za-z_]\w*)"""
                    r"""|(?P<number>(?:(?<!\.)\.)?\d(?:[eEpP][+-]|\w|\.(?!\.))*)""", re.S | re.M)
FLOATING = re.compile(r"(?:(?:\d+\.\d*|\.\d+)(?:[eE][+-]?\d+)?|\d+[eE][+-]?\d+"
                      r"|0[xX](?:[0-9a-fA-F]+\.?[0-9a-fA-F]*|\.[0-9a-fA-F]+)[pP][+-]?\d+)[fFlL]?")
ESCAPES = ((".", "_D"), ("+", "_P"), ("-", "_M"))


def hide(m) -> str:
    text = m.group("number")
    if text is None or not FLOATING.fullmatch(text):
        return m.group()
    for plain, escape in ESCAPES:
        text = text.replace(plain, escape)
    return HIDDEN + text


def c_scan(text: str, *args, **kwargs) -> list:
    """lift_acsl's tokens, a floating constant being one `fnum` token."""
    toks = scan(NUMBER.sub(hide, text), *args, **kwargs)
    for t in toks:
        if t.kind == "id" and t.text.startswith(HIDDEN):
            t.kind, t.text = "fnum", t.text[len(HIDDEN):]
            for plain, escape in ESCAPES:
                t.text = t.text.replace(escape, plain)
    return toks


# What a build must be for t's floats to be its floats: each operation in its own size, rounded once, no two fused.
FLOAT_TARGET = {"__FLT_EVAL_METHOD__": "0", "__FINITE_MATH_ONLY__": "0", "__DBL_MANT_DIG__": "53",
                "__FLT_MANT_DIG__": "24"}
FLOAT_UNWANTED = ("__FMA__", "__FP_FAST_FMA", "__FP_FAST_FMAF", "__FAST_MATH__")
# The names of <fenv.h>, and of the other ways to change how the machine rounds.
FLOAT_ENVIRONMENT = {"fesetround", "fegetround", "fesetenv", "fegetenv", "feholdexcept", "feupdateenv", "fenv_t",
                     "fexcept_t", "feclearexcept", "feraiseexcept", "fetestexcept", "fegetexceptflag",
                     "fesetexceptflag", "feenableexcept", "fedisableexcept", "_mm_setcsr", "__builtin_ia32_ldmxcsr",
                     "__builtin_set_flt_rounds"}
NARROWED = "implementation-defined: a conversion to a narrower signed type reduces modulo 2^width (GCC)"
FLOAT_NOTE = "floating point: the result holds for round to nearest and a build with the same options and no " \
             "fused operations; a range that requires gives a float is read as excluding NaN"


def float_ban(toks: list, predefined: dict):
    """Why this file's floats are not t's, or None."""
    for name, value in FLOAT_TARGET.items():
        if predefined.get(name) != value:
            return f"{name} is {predefined.get(name, 'not defined')}, not {value}"
    for name in FLOAT_UNWANTED:
        if name in predefined:
            return f"{name} is defined"
    named = next((t.text for t in toks if t.kind == "id" and t.text in FLOAT_ENVIRONMENT), None)
    return f"the file names {named}" if named else predefined.get("#pragma")


def stream(text: str) -> tuple:
    """(tokens, predefined macros, files that are not system headers) of preprocessor output. Each token gets its
    source file, line and system-header flag from the linemarkers; each annotation also the macro table live at its
    place."""
    out, table, predefined, files = [], {}, {}, set()
    file, offset, system = "", 0, False
    if HIDDEN in text:
        raise Refused("literal", f"the file holds the name {HIDDEN}")
    for t in c_scan(text):
        if t.kind == "dir":
            m = LINEMARKER.match(t.text)
            if m:
                file, system = m.group(2), "3" in m.group(3).split()
                offset = int(m.group(1)) - (t.line + 1)
                if not system and not file.startswith("<"):
                    files.add(file)
                continue
            d = DEFINE.match(t.text)
            u = UNDEF.match(t.text)
            if d:
                table[d.group(1)] = (d.group(2), d.group(3))
                if file == "<built-in>":
                    predefined[d.group(1)] = d.group(3).strip()
            elif u:
                table.pop(u.group(1), None)
            elif pragma_words(t.text).startswith("pragma"):
                out.append(Tok("pragma", pragma_words(t.text), file, t.line + offset))
            continue
        t.file, t.line, t.system = file, t.line + offset, system
        if t.kind == "annot":
            t.macros = dict(table)
            out.append(t)
        elif t.text in SPLIT:
            for part in SPLIT[t.text]:
                s = Tok("op", part, file, t.line)
                s.system = system
                out.append(s)
        else:
            out.append(t)
    return out, predefined, files


def read_preprocessed(plain: str, commented: str, sources: dict) -> tuple:
    """The two preprocessor outputs, checked: (code and annotation tokens, predefined macros)."""
    bare = [t.text for t in stream(plain)[0] if t.kind != "annot"]
    toks, predefined, files = stream(commented)
    kept = [t.text for t in toks if t.kind != "annot"]
    if bare != kept:
        i = next((i for i, (a, b) in enumerate(zip(bare, kept)) if a != b), min(len(bare), len(kept)))
        raise Refused("preprocessor-comments", f"keeping comments changes the code at `{' '.join(kept[i:i + 6])}`")
    for name, value in TARGET.items():
        if predefined.get(name) != value:
            raise Refused("target", f"{name} is {predefined.get(name, 'not defined')}, not {value}")
    if "__CHAR_UNSIGNED__" in predefined:
        raise Refused("target", "char is unsigned")
    for t in toks:
        if t.kind == "pragma":
            words = tuple(t.text.split()[1:3])
            if words == ("GCC", "pch_preprocess"):
                raise Refused("precompiled-header", t.text, t.at())
            if words[:1] not in PRAGMAS and words not in PRAGMAS:
                raise Refused("pragma", t.text, t.at())
            if words[:1] == ("STDC",) and t.text.split()[-1] != "OFF":      # FP_CONTRACT, FENV_ACCESS, FENV_ROUND
                predefined["#pragma"] = t.text       # refuses floats, not the file (float_ban)
    check_sources(files, sources)
    return [t for t in toks if t.kind != "pragma"], predefined


def expand(toks: list, macros: dict, active: frozenset = frozenset()) -> list:
    """An annotation's tokens with the macros live at its place, as cpp expands them."""
    out = []
    for i, t in enumerate(toks):
        if t.kind != "id" or t.text not in macros or t.text in active:
            out.append(t)
            continue
        params, body = macros[t.text]
        if params is not None:
            if i + 1 >= len(toks) or toks[i + 1].text != "(":
                out.append(t)
            # <stdint.h>'s constant macros only add a suffix, which a mathematical integer does not have
            elif not re.fullmatch(r"__U?INT(8|16|32|64|MAX)_C", t.text):
                raise Refused("macro-function", t.text, t.at())
            continue
        out.extend(expand([Tok(b.kind, b.text, t.file, t.line) for b in c_scan(body)], macros, active | {t.text}))
    return out


# ------------------------------------------------------------------- parser --

QUALIFIERS = {"const": "const", "__const": "const", "__const__": "const", "volatile": "volatile",
              "__volatile": "volatile", "__volatile__": "volatile", "restrict": "restrict", "__restrict": "restrict",
              "__restrict__": "restrict", "static": "static", "extern": "extern", "inline": "inline", "__inline": "inline",
              "__inline__": "inline", "register": "", "auto": "", "_Noreturn": "noreturn", "__extension__": "",
              "_Atomic": "atomic", "__thread": "thread", "_Thread_local": "thread"}
ANNOTATING = {"__attribute__": "attribute", "__attribute": "attribute", "_Alignas": "attribute",
              "__asm__": "asm", "__asm": "asm", "asm": "asm"}
TYPE_WORDS = {"void", "char", "short", "int", "long", "signed", "__signed__", "__signed", "unsigned", "_Bool",
              "float", "double"}
POISON = ("volatile", "atomic", "attribute", "asm", "thread")     # what makes a type unusable
OTHER_FLOATS = re.compile(r"_Float\d+x?|_Decimal\d+|__float128|__float80|__fp16|__bf16")     # not t's two sizes
INT_WORDS = {(): "int", ("int",): "int", ("char",): "char", ("short",): "short", ("int", "short"): "short",
             ("long",): "long", ("int", "long"): "long", ("long", "long"): "long", ("int", "long", "long"): "long"}


def opaque(why: str) -> CType:
    return CType("opaque", name=why)


class RestrictPtr(CType):
    """A pointer declared restrict. CType is frozen and has no such field, so the flag is its class; the copies
    that replace() makes keep it."""


@dataclass
class Member:
    name: str              # None for an anonymous struct or union
    type: CType
    width: int = None      # of a bit-field
    why: str = None        # why using the member is refused
    const: bool = False    # lent by an unnamed member that is const
    at: str = None         # where the reason is, when it is an enumeration's own refusal


@dataclass
class Record:
    """A struct or union tag. `members` is None while only the tag has been declared."""
    union: bool
    members: list = None
    bad: str = None
    may_alias: bool = False    # its objects may be those of any other type, for this tag or a typedef name of it


FOLD = {"+": int.__add__, "-": int.__sub__, "*": int.__mul__, "&": int.__and__, "|": int.__or__, "^": int.__xor__}


def constant_value(e, refuse, named=None):
    """(value, type) of an integer constant expression; `refuse()` for anything else. `named` gives the value and
    type of a name that stands for a constant, or None."""
    lit = literal_of(e)
    if lit:
        return lit[1], literal_type(*lit)
    if e.k == "bool":
        return int(e.a[0]), INT
    if e.k == "sizeof" and e.a[0] is not None and e.a[0].kind == "int":
        return BITS[e.a[0].width] // 8, SIZE_T
    if e.k == "var" and named:
        return named(e.a[0]) or refuse()
    if e.k == "cast" and e.a[0].kind == "int":
        v, src = constant_value(e.a[1], refuse, named)
        t = IT(e.a[0].signed, BITS[e.a[0].width])
        if t.signed and not low(t) <= v <= high(t):
            refuse()
        return convert_expr(I(v), src, t)["int"], t
    if e.k == "un" and e.a[0] in ("-", "+", "~"):
        v, t = constant_value(e.a[1], refuse, named)
        t = promote(t)
        v = -v if e.a[0] == "-" else ~v if e.a[0] == "~" else v
    elif e.k == "bin" and e.a[0] in ("<<", ">>"):
        (a, ta), (b, _) = constant_value(e.a[1], refuse, named), constant_value(e.a[2], refuse, named)
        t = promote(ta)
        if a < 0 or not 0 <= b < t.bits:
            refuse()
        v = a << b if e.a[0] == "<<" else a >> b
    elif e.k == "bin" and e.a[0] in FOLD:
        (a, ta), (b, tb) = constant_value(e.a[1], refuse, named), constant_value(e.a[2], refuse, named)
        t = common(ta, tb)
        a, b = (convert_expr(I(x), None, t)["int"] for x in (a, b))
        v = FOLD[e.a[0]](a, b)
    else:
        refuse()
    if not t.signed:
        v %= 1 << t.bits
    if not low(t) <= v <= high(t):
        refuse()
    return v, t


class CParser(Parser):
    """lift_acsl's parser over real compiler output: full type specifiers, struct and union members, a literal's
    spelling, `sizeof`, and the names of what it does not take."""

    def __init__(self, toks, typedefs, macros=None, logic_mode=False, c23=False, tags=None):
        super().__init__(toks, typedefs, macros, logic_mode)
        self.c23 = c23
        self.tags = {} if tags is None else tags       # tag -> Record, at file scope
        self.prototype = False                         # in a parameter list, whose new tags are its own
        self.owner = None                              # the CProgram whose enumerations this reads
        self.file_scope = False                        # at file scope, where an enumeration may be defined

    # -- types
    def at_type(self, k: int = 0) -> bool:
        t = self.peek(k)
        if t.kind != "id":
            return False
        return t.text in TYPE_WORDS or t.text in QUALIFIERS or t.text in ANNOTATING and t.text != "asm" \
            or t.text in ("struct", "union", "enum") or t.text in self.typedefs \
            or OTHER_FLOATS.fullmatch(t.text) is not None or self.logic_mode and t.text in ("integer", "boolean", "real")

    def attribute(self, flags: set) -> None:
        """Past the parentheses of an attribute whose word was read. may_alias is kept: it changes which objects are
        apart, and not only this declaration."""
        first = self.i
        if self.is_("("):
            self.group()
        if any(t.text in ("may_alias", "__may_alias__") for t in self.toks[first:self.i]):
            flags.add("may-alias")

    def group(self) -> None:
        """Past one balanced (), [] or {}."""
        depth = 0
        while True:
            t = self.next()
            if t.kind == "eof":
                raise Refused("source-unparseable", "unbalanced", t.at())
            depth += (t.text in ("(", "[", "{")) - (t.text in (")", "]", "}"))
            if depth == 0:
                return

    def annotations(self, flags: set) -> None:
        """Qualifiers and attributes wherever C allows them."""
        while self.peek().kind == "id" and (self.peek().text in QUALIFIERS or self.peek().text in ANNOTATING):
            word = self.next().text
            if word in ANNOTATING:
                flags.add(ANNOTATING[word])
                self.attribute(flags)
            elif QUALIFIERS[word]:
                flags.add(QUALIFIERS[word])

    def specifiers(self) -> tuple:
        """(type, flags) of a declaration's specifiers."""
        flags, words, named = set(), [], None
        while True:
            self.annotations(flags)
            t = self.peek()
            if t.kind != "id":
                break
            if t.text in ("_Complex", "__complex__", "_Imaginary"):
                raise Refused("complex", t.text, t.at())
            if t.text not in self.typedefs and OTHER_FLOATS.fullmatch(t.text):
                raise Refused("float-type", t.text, t.at())
            if t.text in TYPE_WORDS:
                words.append(self.next().text.replace("__signed__", "signed").replace("__signed", "signed"))
            elif t.text in ("struct", "union", "enum") and not words and named is None:
                self.next()
                # an attribute of the type itself (packed, aligned) changes its bytes, which t does not model
                while self.peek().text in ANNOTATING:
                    self.next()
                    flags.add("type-attribute")
                    self.attribute(flags)
                name = self.next().text if self.peek().kind == "id" else ""
                if t.text == "enum":
                    named = self.enum_type(name, flags, t)
                else:
                    if not name and self.is_("{"):
                        flags.add("unnamed")          # only a struct or union spelled out here can lend its members
                    named = self.record(t.text == "union", name)
            elif t.text in self.typedefs and not words and named is None:
                self.next()
                named = self.typedefs[t.text]
            elif self.owner is not None and t.text in self.owner.poison_types and not words and named is None:
                raise self.owner.poison_types[t.text]         # a typedef name of an item that cannot be taken
            else:
                break
        if named is None:
            named = self.from_words(words)
        elif words:
            raise Refused("c-type", " ".join(words), self.peek().at())
        if "const" in flags:
            # on a pointer this is the pointer object's own const; the const of what it points to is on its elem
            named = replace(named, const=True)
        if "restrict" in flags and named.kind == "ptr":       # `SP restrict p`, SP a typedef name of a pointer
            named = RestrictPtr(**vars(named))
        if named.kind == "struct":
            if flags & {"attribute", "type-attribute"}:
                flags.add("unnamed-attribute")        # refused where the struct is an unnamed member
            flags.discard("attribute")
            self.aliasing(named, flags)
        return named, flags

    def aliasing(self, ty: CType, flags: set) -> None:
        """Marks the struct that an attribute lets overlap any other object."""
        if ty.kind == "struct" and "may-alias" in flags:
            self.tags[ty.name].may_alias = True

    def record(self, union: bool, name: str) -> CType:
        """The type of `struct name` or `union name`, reading its members when they follow."""
        if not self.is_("{"):
            if not name:
                raise Refused("source-unparseable", "a struct with no tag and no members", self.peek().at())
            if name not in self.tags:
                if self.prototype:
                    return opaque("prototype-struct")
                self.tags[name] = Record(union)
            elif self.tags[name].union != union:
                self.tags[name].bad = "redefined-tag"
            return CType("struct", name=name)
        if self.prototype:
            self.group()
            return opaque("prototype-struct")
        key = name or f"#{len(self.tags)}"
        rec = self.tags.get(key)
        if rec is not None and (rec.members is not None or rec.union != union):
            rec.bad = "redefined-tag"
            self.group()
            return CType("struct", name=key)
        rec = self.tags.setdefault(key, Record(union))
        if union and self.owner is not None:
            self.owner.read_unions.add(id(self.peek()))      # this body is read as a record
        rec.members = []                        # the tag exists inside its own members
        rec.members = self.members()
        return CType("struct", name=key)

    def enum_type(self, name: str, flags: set, t: Tok) -> CType:
        """The type of `enum name`, or of an enum spelled out here, which only file scope may define. The type's
        `signed` is whether one of its constants is negative: the compiler's underlying type is then int, else
        unsigned int (see Machine.enum_type). Before C23 only; a fixed underlying type and attributes are refused."""
        if self.owner is not None and self.owner.c23:
            raise Refused("enum-c23", "enumerations are not read under C23", t.at())
        if "type-attribute" in flags:
            raise Refused("enum-attribute", "an attribute on the enum", t.at())
        if self.is_(":"):
            raise Refused("enum-fixed-type", "a fixed underlying type", self.peek().at())
        if not self.is_("{"):
            if self.owner is not None and name in self.owner.poison_types:
                raise self.owner.poison_types[name]
            if self.owner is not None and name in self.owner.enum_tags:
                return self.owner.enum_tags[name]
            raise Refused("enum", f"enum {name or '{...}'} is not defined before this use", t.at())
        if not self.file_scope or self.prototype or self.owner is None:
            raise Refused("enum-scope", "an enumeration is defined only at file scope", t.at())
        items = self.enum_items()
        if self.peek().text in ANNOTATING or self.peek().text == "__declspec" \
                or self.is_("[") and self.is_("[", 1):
            raise Refused("enum-attribute", "an attribute after the enum's brace", self.peek().at())
        return self.owner.define_enum(name, items, t.at())

    def switch(self, stmt) -> tuple:
        """`switch (e) { ... }` as ("switch", e, lists, line). Each list is (labels, statements): its labels are constant
        expressions, with None for `default`, and its statements are those up to the next label. `stmt` reads one
        statement. A statement before the first label, and a label inside a nested statement (refused by the statement
        reader), are not in any list."""
        head = self.next()
        self.expect("(")
        e = self.expr()
        self.expect(")")
        self.expect("{")
        lists, labels, body = [], None, []
        while not self.is_("}"):
            if self.peek().kind == "eof":
                raise Refused("source-unparseable", "unterminated switch", self.peek().at())
            if self.peek().text in ("case", "default"):
                kw = self.next()
                value = self.ternary() if kw.text == "case" else None
                self.expect(":")
                if labels is not None and body:
                    lists.append((labels, body))
                    labels, body = [], []
                labels = [] if labels is None else labels
                labels.append(value)
                continue
            if labels is None:
                raise Refused("switch-before-label", "a statement before the first label", self.peek().at())
            body.extend(stmt(self))
        if labels is not None:
            lists.append((labels, body))
        self.expect("}")
        return ("switch", e, lists, head.line)

    def enum_items(self) -> list:
        """(name token, value expression or None) for each enumerator of a `{...}`."""
        out = []
        self.expect("{")
        while not self.is_("}"):
            name = self.ident()
            out.append((name, self.ternary() if self.accept("=") else None))
            if not self.accept(","):
                break
        self.expect("}")
        return out

    def members(self) -> list:
        """The members of a `{...}`, in order. One that cannot be read is kept by name with the reason. An enumeration
        spelled out in a member is refused (its scope is not modelled)."""
        out = []
        saved, self.file_scope = self.file_scope, False
        self.expect("{")
        while not self.is_("}"):
            if self.peek().kind == "eof":
                raise Refused("source-unparseable", "unterminated struct", self.peek().at())
            if self.accept(";"):
                continue
            start = self.i
            try:
                out.extend(self.member())
            except Refused as r:
                self.i = start
                at = r.where if r.reason.startswith("enum") else None   # an enumeration's own place, for its use
                names = self.skip_member()
                out.extend(Member(n, opaque(r.reason), None, r.reason, at=at) for n in names)
                if not names:                          # a declaration that names nothing may hold anything
                    out.append(Member(f"(unread member at {start})", opaque("unread-member"), None, "unread-member"))
        self.expect("}")
        self.file_scope = saved
        return out

    def member(self) -> list:
        base, flags = self.specifiers()
        out = []
        if self.accept(";"):
            # C11: an unnamed struct or union member lends its members to this one
            # `T;` by a typedef name, and `struct T;`, declare no member
            if base.kind != "struct" or "unnamed" not in flags:
                return []
            why = next((f for f in POISON if f in flags), None) or ("attribute" if "unnamed-attribute" in flags else None)
            return [Member(None, base, None, why)]
        while True:
            more = set(flags)
            ty = self.pointers(base, more)
            name, why, width = None, None, None
            if self.is_("("):                                   # `(*name)(...)`, a function pointer
                self.next()
                self.expect("*")
                own = set()
                self.annotations(own)
                more |= own
                name = self.next().text
                while self.is_("["):
                    self.group()
                    why = "array-field"
                self.expect(")")
                if not self.is_("("):                           # only parentheses around a pointer
                    raise Refused("declarator", name, self.peek().at())
                first = self.i
                self.group()
                signature = " ".join(t.text for t in self.toks[first:self.i])
                ty = CType("ptr", elem=opaque(f"function {c_show(ty)} {signature}"), const="const" in own)
            elif not self.is_(":"):
                name = self.ident().text
            while self.is_("["):
                self.group()
                why = "array-field"
            if self.accept(":"):
                size = self.ternary()

                def unknown():
                    raise Refused("bit-field-width", name or "", self.peek().at())
                try:
                    width = constant_value(size, unknown)[0]
                except Refused:
                    why, width = "bit-field-width", 0
            self.annotations(more)
            why = next((f for f in POISON if f in more), why)
            if name is not None:                                # an unnamed bit-field is only padding
                out.append(Member(name, ty, width, why))
            if not self.accept(","):
                break
        self.expect(";")
        return out

    def skip_member(self) -> list:
        """Past one member declaration; the names it may declare: each word outside brackets that ends a
        declarator, and the `name` of `(*name ...)`. The names of a signature's parameters are not members."""
        names, depth, before = [], 0, ["", ""]
        while self.peek().kind != "eof":
            t = self.peek()
            if depth == 0 and t.text == "}":
                break
            self.next()
            follower = self.peek().text
            if t.kind == "id" and (depth == 0 and follower in (";", ",", "[", ":", "(", "__attribute__")
                                   or depth == 1 and before == ["(", "*"]):
                if t.text not in QUALIFIERS and t.text not in ANNOTATING \
                        and not (follower == "(" and (t.text in TYPE_WORDS or t.text in self.typedefs)):   # `int (`
                    names.append(t.text)
            depth += (t.text in ("(", "[", "{")) - (t.text in (")", "]", "}"))
            before = [before[1], t.text]
            if t.text == ";" and depth == 0:
                break
        return names

    def from_words(self, words: list) -> CType:
        count = Counter(words)
        if words in (["float"], ["double"]):
            return CType("float", width=words[0], name=words[0])
        if count["float"] or count["double"]:
            return opaque("long-double")
        if words == ["void"]:
            return CType("void")
        if words == ["_Bool"]:
            return CType("bool", name="_Bool")
        sign = count["signed"] + count["unsigned"]
        key = tuple(sorted(w for w in words if w not in ("signed", "unsigned")))
        if not words or sign > 1 or key not in INT_WORDS:
            raise Refused("c-type", " ".join(words) or self.peek().text, self.peek().at())
        return CType("int", not count["unsigned"], INT_WORDS[key], name=" ".join(words))

    def ctype(self, stars: bool = True, allow_static: bool = True) -> CType:
        t = self.peek()
        if self.logic_mode and t.text in ("integer", "boolean", "real"):
            self.next()
            if t.text == "real":
                raise Refused("float", "real", t.at())
            return INTEGER if t.text == "integer" else BOOLEAN
        ty, flags = self.specifiers()
        if "static" in flags and not allow_static:
            raise Refused("static-local", "static storage in a local declaration", t.at())
        for f in POISON:
            if f in flags:
                ty = replace(opaque(f), const=ty.const)
        return self.pointers(ty, flags) if stars else ty

    def pointers(self, ty: CType, flags: set) -> CType:
        """Each `*` makes a pointer; a qualifier after it is that pointer object's own (`char *const p`)."""
        while self.accept("*"):
            own = set()
            self.annotations(own)
            flags |= own
            ty = (RestrictPtr if "restrict" in own else CType)("ptr", elem=ty, const="const" in own)
            for f in POISON:                       # a volatile or atomic pointer object, however it is spelled
                if f in own:
                    ty = replace(opaque(f), const=ty.const)
        return ty

    def parameters(self):
        """A declarator's parameter list: ([(type, name)], the names declared as arrays, whether it is variadic);
        the list is None for the unspecified `()`."""
        arrays, variadic, out = set(), False, []
        self.promised = False
        self.expect("(")
        if self.accept(")"):
            return None, arrays, variadic
        if self.is_("void") and self.is_(")", 1):
            self.next()
        while not self.is_(")"):
            if self.accept("..."):
                variadic = True
                break
            self.prototype = True
            try:
                ty, flags = self.specifiers()
            finally:
                self.prototype = False
            for f in POISON:
                if f in flags:
                    ty = opaque(f)
            ty = self.pointers(ty, flags)
            name = self.next().text if self.peek().kind == "id" else f"_{len(out)}"
            if self.is_("["):
                first = self.i
                self.group()
                # between these brackets `static` can only be the promise of at least that many elements
                self.promised = self.promised or any(t.text == "static" for t in self.toks[first:self.i])
                arrays.add(name)
                ty = CType("ptr", elem=ty)                  # the pointer is not const; its elements may be
            if self.is_("("):
                raise Refused("declarator", name, self.peek().at())
            self.annotations(flags)
            out.append((ty, name))
            if not self.accept(","):
                break
        self.expect(")")
        return out, arrays, variadic

    # -- expressions
    def primary(self) -> E:
        first = self.peek()
        if self.logic_mode and first.text == "\\null":
            self.next()
            return E("int", (0,), first.line)
        if first.kind == "fnum":
            self.next()
            if self.is_(".") or self.peek().kind in ("id", "fnum"):
                raise Refused("literal", first.text + self.peek().text, first.at())
            return E("float", (first.text,), first.line)
        if self.logic_mode and first.text == "\\is_finite":
            self.next()
            self.expect("(")
            x = self.expr()
            self.expect(")")
            return E("finite", (x,), first.line)
        if first.kind == "str" and first.text.startswith("'"):
            raise Refused("character-constant", first.text, first.at())
        x = super().primary()
        if first.kind == "num":
            follow = self.peek()
            if follow.text == "." or follow.kind == "id":
                raise Refused("literal", first.text + follow.text, first.at())
            if self.logic_mode:                      # a mathematical integer, whatever its suffix
                return E("int", (x.a[1].a[0] if x.k == "cast" else x.a[0],), x.line)
            x.text = first.text                      # the suffix and base decide the type
        if x.k == "bool" and first.text in ("true", "false") and not self.c23 and not self.logic_mode:
            return E("var", (first.text,), x.line)   # an ordinary name before C23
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
        if text == ";" and self.is_("\\from"):
            raise Refused("assigns-from", "assigns ... \\from", self.peek().at())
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

@dataclass
class Declaration:
    ret: CType
    params: list           # [(type, name)], or None for the unspecified `()`
    contract: object
    toks: list
    body: int              # where the body starts in toks, or None for a prototype
    arrays: set
    variadic: bool
    storage: frozenset = frozenset()   # static, extern and inline among its own specifiers
    promises: bool = False             # a parameter says `[static n]`: the caller passes at least n elements


# A declaration of any function of the file: the index of its top-level item, whether a system header declares it, and
# the arguments of its Declaration.
Found = namedtuple("Found", "item system parts")


def split(toks: list):
    """The top-level items: each annotation alone, and each declaration's tokens up to its `;` or its function
    body's closing brace (annotations inside it stay)."""
    i, n = 0, len(toks)
    while i < n:
        if toks[i].kind == "annot":
            yield toks[i]
            i += 1
            continue
        depth, j, previous, initialized, body = 0, i, "", False, False
        while j < n:
            t = toks[j]
            if t.kind != "annot":
                if t.text == "{" and depth == 0 and previous == ")" and not initialized:
                    body = True
                depth += (t.text in ("(", "[", "{")) - (t.text in (")", "]", "}"))
                initialized = initialized or depth == 0 and t.text == "="
                if depth == 0 and (t.text == ";" or body and t.text == "}"):
                    break
                previous = t.text
            j += 1
        yield toks[i:j + 1]
        i = j + 1


# Words whose parentheses hold no part of the declarator beside them, and the digraphs, which the scanner splits.
ASIDE = {"__attribute__", "__attribute", "asm", "__asm", "__asm__", "typeof", "__typeof__", "__typeof",
         "typeof_unqual", "_Atomic", "_Alignas", "alignas", "_BitInt", "_Static_assert", "static_assert"}
DIGRAPHS = {("<", "%"): "{", ("%", ">"): "}", ("<", ":"): "[", (":", ">"): "]"}


def closing(words: list, i: int) -> int:
    """The index of the bracket that closes the one at words[i], or the last index."""
    depth = 0
    for j in range(i, len(words)):
        depth += (words[j] in ("(", "[", "{")) - (words[j] in (")", "]", "}"))
        if depth == 0:
            return j
    return len(words) - 1


def own_symbols(toks: list, names) -> set:
    """Those of `names` that the tokens of a file define at file scope: as a function, as a variable, or as a second
    name of something else. A call the compiler makes up reaches whatever has the name in the assembler, so this asks
    for the declared name alone and reads every declarator, the ones CProgram skips too: a name in parentheses, a
    typeof, old-style parameters. A prototype, an `extern` variable, a typedef, a tag, a member, a parameter and
    anything inside a body define no such symbol."""
    code: list = []
    for t in toks:
        if t.kind != "annot":
            pair = DIGRAPHS.get((code[-1], t.text)) if code else None
            code[len(code) - bool(pair):] = [pair or t.text]
    if not set(names) & set(code):
        return set()
    words, second, i = [], [], 0          # without attributes, typeof and array sizes; where an alias was named
    while i < len(code):
        group = i + (code[i] in ASIDE)
        if group < len(code) and code[group] == ("(" if group > i else "["):
            end = closing(code, group)
            if (ALIASES | {"ifunc", "__ifunc__"}) & set(code[i:end]):         # a symbol with no body beside it
                second.append(len(words))
            i = end + 1
        else:
            words.append(code[i])
            i += 1
    found, head, start, i = set(), [], 0, 0             # head: the declaration so far, `{}` for a list of members
    while i < len(words):
        end = closing(words, i) if words[i] in ("(", "{") else i
        if words[i] == "{":
            tag = max((k for k, w in enumerate(head) if w in ("struct", "union", "enum")), default=len(head))
            if "=" in head or tag < len(head) and all(w == ":" or w.isidentifier() for w in head[tag:]):
                head.append("{}")
            else:                                       # a function's body; an old-style one has no head left
                found |= declared_symbols(head, True, names)
                head, start = [], end + 1
        elif words[i] == ";":
            alias = any(start <= k <= i for k in second)
            found |= declared_symbols(head, alias, names)
            head, start = [], i + 1
        else:
            head += words[i:end + 1]
        i = end + 1
    return found


def declared_symbols(head: list, defined: bool, names) -> set:
    """own_symbols for one declaration, from its words; `defined` says that it has a body or an alias attribute."""
    found = set()
    for k, name in enumerate(head):
        if name not in names or "typedef" in head or k and head[k - 1] in ("struct", "union", "enum"):
            continue
        initializer, around = False, []                 # around: the parentheses open at the name
        for j, w in enumerate(head[:k]):
            if w == "(":
                around.append(j)
            elif w == ")" and around:
                around.pop()
            elif not around and w in ("=", ","):
                initializer = w == "="
        # parentheses of a declarator begin with `*`, `(` or the name; those of a parameter list with a type
        if initializer or any(head[j + 1] not in ("*", "^", "(") and j + 1 != k for j in around):
            continue
        a, b = k - 1, k + 1
        while a >= 0 and head[a] == "(" and head[b:b + 1] == [")"]:
            a, b = a - 1, b + 1
        if head[b:b + 1] == ["("]:                      # a function; a word after its parameters declares one of them
            while b < len(head) and head[b] in ("(", ")"):
                b = closing(head, b) + 1 if head[b] == "(" else b + 1
            mine = b < len(head) and head[b].isidentifier()
        else:                                           # a variable
            mine = "extern" not in head or "=" in head
        if mine or defined:
            found.add(name)
    return found


class CProgram(Program):
    """The declarations of one preprocessed file, as far as one function needs them: its own declarations and
    contracts, the types, the constant globals and the logic definitions. lift_acsl's statement parser reads the
    function's body."""

    def __init__(self, toks: list, predefined: dict, function: str):
        self.function = function
        self.c23 = int(predefined.get("__STDC_VERSION__", "0").rstrip("Ll") or 0) >= 202000
        self.typedefs = {"bool": CType("bool", name="_Bool")} if self.c23 else {}
        self.logic, self.globals, self.spans, self.unreadable = {}, {}, {}, {}
        self.enum_values: dict = {}        # enumeration constant -> value, at file scope
        self.enum_tags: dict = {}          # enumeration tag -> its CType, as an enum type
        self.poison: dict = {}             # a constant of an enumeration that cannot be taken -> its Refused
        self.poison_types: dict = {}       # such an enumeration's tag, or a name its item declares -> its Refused
        self.tags: dict = {}               # struct and union tags -> Record
        self.read_unions: set = set()      # the `{` token of each union body that a record was read from
        self.data: dict = {}               # file-scope variable that is no constant and no array -> its type
        self.system_data: set = set()      # the file-scope variables a system header declares
        self.declarations: list = []       # of the target function
        self.found: dict = {}              # function name -> Found, of every declaration read
        pending = None
        self.float_ban = float_ban(toks, predefined)
        self.memory = False                # reading for the memory form, where `struct S *` may declare a local
        self.items = list(split(toks))         # every top-level item, kept for the mentions of the function
        self.noreturn = noreturn_names(self.items)     # the functions that some declaration says noreturn
        for self.item, item in enumerate(self.items):
            if isinstance(item, Tok):
                pending = self._annotation(item, pending)
            else:
                pending = self._declaration(item, pending)
        self._orphan(pending)
        self.unread_unions = self.unread_union_bodies(toks)

    def parser(self, code: list) -> CParser:
        p = CParser(code, self.typedefs, c23=self.c23, tags=self.tags)
        p.owner, p.file_scope = self, True
        return p

    def unread_union_bodies(self, toks: list) -> int:
        """How many union bodies of the tokens no record was read from and that may hold a struct. A body that names
        no struct, union or enumeration and whose members all read as scalars holds no struct and is not counted."""
        count = 0
        for i, t in enumerate(toks):
            if t.kind != "id" or t.text != "union":
                continue
            j = i + 1
            while j < len(toks) and (toks[j].kind == "annot" or toks[j].text in ("[", "]", "(", ")")
                                     or toks[j].kind == "id" and toks[j].text != "union"):
                j += 1
            if j >= len(toks) or toks[j].text != "{" or id(toks[j]) in self.read_unions:
                continue
            end, depth = j, 0
            while end < len(toks) and (depth := depth + (toks[end].text == "{") - (toks[end].text == "}")) > 0:
                end += 1
            body = [x for x in toks[j:end + 1] if x.kind != "annot"]
            if any(x.text in ("struct", "union", "enum") for x in body):
                count += 1
                continue
            try:
                members = self.parser(body + [Tok("eof", "")]).members()
            except Refused:
                count += 1
                continue
            count += not all(m.why is None and m.type.kind in ("int", "bool", "float", "ptr") for m in members)
        return count

    def define_enum(self, tag: str, items: list, at: str) -> CType:
        """The constants of an enumeration defined at file scope. Each value is the written constant expression, or one
        more than the previous constant (the first is 0). Each must be an int and no name may be declared twice. The
        type is `signed` when a constant is negative."""
        if tag and tag in self.enum_tags:
            raise Refused("enum", f"enum {tag} is defined twice", at)
        value, negative = -1, False
        for name, e in items:
            if not self.c23 and name.text in ("true", "false"):
                raise Refused("enum-constant", f"{name.text} is a constant word before C23", name.at())
            if e is None:
                value += 1
            else:
                def refuse(name=name):
                    raise Refused("enum-constant", f"{name.text} is not a constant this reader evaluates", name.at())
                value = constant_value(e, refuse, self.enum_named)[0]
            if not low(INT) <= value <= high(INT):
                raise Refused("enum-constant", f"{name.text} is outside int", name.at())
            if name.text in self.enum_values or name.text in self.typedefs \
                    or name.text in self.globals or name.text in self.found:
                raise Refused("enum-constant", f"{name.text} is declared twice", name.at())
            self.enum_values[name.text] = value      # visible to the next constant's expression at once
            negative = negative or value < 0
        ty = CType("enum", signed=negative, name=tag or f"#enum{len(self.enum_tags)}")
        if tag:
            self.enum_tags[tag] = ty
        return ty

    def poison_enum(self, code: list, r: Refused) -> None:
        """Remembers what an item that cannot be taken declares, with its reason: each enumeration's tag and constants
        (the words in its braces after `{` or `,`), and each name the item declares, such as a typedef. A use of one of
        them raises r, with its place; nothing else in the file is refused for it."""
        depth = 0
        for t in code:                               # every name outside the braces: a tag, a typedef, a declarator
            if t.text == "{":
                depth += 1
            elif t.text == "}":
                depth -= 1
            elif t.kind == "id" and depth == 0 and t.text not in RESERVED_WORDS:
                self.poison_types[t.text] = r
                if t.text in self.enum_values:       # a declaration of a constant's name: neither is usable
                    self.poison[t.text] = r
                    del self.enum_values[t.text]
        depth = 0
        for i, t in enumerate(code):                 # the constants of each enumeration written here
            if t.text == "enum":
                depth, previous, opened = 0, "", False
                for x in code[i + 1:]:
                    if x.text == "{":
                        opened = True
                    depth += (x.text == "{") - (x.text == "}")
                    if depth == 1 and x.kind == "id" and previous in ("{", ","):
                        self.poison[x.text] = r
                        self.enum_values.pop(x.text, None)
                    if opened and depth == 0:
                        break
                    previous = x.text

    def enum_named(self, name: str):
        """(value, int) of an enumeration constant, for constant_value; raises the reason of one that cannot be taken."""
        if name in self.poison:
            raise self.poison[name]
        return (self.enum_values[name], INT) if name in self.enum_values else None

    def _annot_parser(self, tok: Tok) -> CParser:
        toks = c_scan(tok.text, tok.file, tok.line, annot_mode=True)
        return CParser(expand(toks, tok.macros), self.typedefs, {}, logic_mode=True)

    def _annotation(self, t: Tok, pending):
        if t.system:
            return pending
        p = self._annot_parser(t)
        first = p.peek().text
        if first in CONTRACT_WORDS:
            parsed = parse_contract(p, t.at())
            return merge_contracts(pending, parsed) if pending is not None else parsed
        if first in GLOBAL_WORDS:
            try:
                parse_logic_globals(p, self.logic)
            except Refused:
                pass              # a definition this contract may not use; using it is refused as unknown
        elif p.peek().kind != "eof":
            raise Refused("global-annotation", first, t.at())
        return pending

    def _declaration(self, toks: list, pending):
        """Reads one declaration; returns None, since any declaration takes the pending contract."""
        inside = next((i for i, t in enumerate(toks) if t.text == "{"), len(toks))
        misplaced = [t for i, t in enumerate(toks) if t.kind == "annot" and not t.system
                     and (i < inside or toks[-1].text != "}")]
        if misplaced:
            raise Refused("contract-placement", "an annotation inside a declaration", misplaced[0].at())
        code = [t for t in toks if t.kind != "annot" and t.text != "__extension__"]
        if not code or [t.text for t in code] == [";"]:
            return pending
        try:
            if any(a.text == "[" and b.text == "[" for a, b in zip(code, code[1:])):
                raise Refused("attribute", "[[...]]", code[0].at())      # refused by name, not read
            first_brace = next((i for i, t in enumerate(code) if t.text == "{"), len(code))
            if "typedef" in [t.text for t in code[:first_brace]]:
                self._orphan(pending)
                self._typedef(code)
                return None
            p = self.parser(code)
            base, flags = p.specifiers()
            if p.is_(";"):                        # a struct, union or enum alone
                self._orphan(pending)
                return None
            declared = []
            while True:
                more = set(flags)
                ty = p.pointers(base, more)
                p.annotations(more)
                if p.is_("("):
                    raise Refused("declarator", "a parenthesized declarator", p.peek().at())
                word = p.ident()
                name = word.text
                if p.is_("("):
                    params, arrays, variadic = p.parameters()
                    promises = p.promised
                    p.annotations(more)
                    storage = frozenset(more & {"static", "extern", "inline"})
                    body = None
                    if p.is_("{"):
                        body = next(i for i, t in enumerate(toks) if t is code[p.i])
                    elif not (p.is_(";") or p.is_(",")):
                        raise Refused("declarator", name, p.peek().at())
                    declared.append(name)
                    self.found.setdefault(name, []).append(Found(
                        self.item, word.system,
                        (ty, params, pending, toks, body, arrays, variadic, storage, promises)))
                    if name == self.function:
                        # the name's own place: a system header's macro used in the body is flagged too
                        if word.system:
                            raise Refused("system-header", f"{name} is declared in a system header", word.at())
                        self.declarations.append(Declaration(
                            ty, params, pending, toks, body, arrays, variadic, storage, promises))
                    if body is not None:
                        break
                else:
                    self._orphan(pending)
                    if word.system:
                        self.system_data.add(name)
                    self._global(p, name, ty, more)
                if not p.accept(","):
                    p.expect(";")
                    break
            if pending is not None and len(declared) > 1:
                raise Refused("contract-placement", "a contract before several declarators", pending.where)
            return None
        except Refused as r:
            if r.reason in ("contract-placement", "system-header"):
                raise
            if r.reason.startswith("enum"):
                self.poison_enum(code, r)
            names = declared_names(code)
            if not names:
                self._orphan(pending)
            for name in names:
                self.unreadable[name] = r
            return None

    def _typedef(self, code: list) -> None:
        p = self.parser([t for t in code if t.text != "typedef"])
        base, flags = p.specifiers()
        while True:
            more = set(flags)
            ty = p.pointers(base, more)
            derived = p.is_("(")
            if derived:                               # a function pointer: `(*name)(...)`
                p.next()
                while p.accept("*"):
                    pass
            name = p.ident().text
            array = False
            while p.is_(")") or p.is_("(") or p.is_("["):
                derived, array = True, array or p.is_("[")
                p.next() if p.is_(")") else p.group()
            p.annotations(more)
            p.aliasing(ty, more)
            if derived:
                # an array typedef may hold structs by value, which the memory form must know (Memory.held)
                ty = opaque("function-or-array-typedef")
                if array:
                    ty = replace(ty, width="array")
            for f in POISON:
                if f in more and not (ty.kind == "struct" and f == "attribute"):
                    ty = opaque(f)
            if name in self.enum_values:
                raise Refused("enum-constant", f"{name} is an enumeration constant", p.peek().at())
            self.typedefs[name] = ty
            if not p.accept(","):
                break
        p.expect(";")

    def _global(self, p: CParser, name: str, ty: CType, flags: set) -> None:
        if not self.c23 and name in ("true", "false"):      # a constant of that name is unusable where it is named
            self.poison[name] = Refused("enum-constant", f"{name} is a constant word before C23", p.peek().at())
            return
        if name in self.enum_values:
            raise Refused("enum-constant", f"{name} is an enumeration constant", p.peek().at())
        refused = self.globals.get(name)
        refused = refused if isinstance(refused, str) else None     # one declaration's qualifier holds for all
        self.globals[name] = refused
        self.data.pop(name, None)
        array, size, init = p.accept("["), None, None
        if array:
            size = None if p.is_("]") else p.expr()
            p.expect("]")
        p.annotations(flags)
        if p.accept("="):
            if array:
                p.expect("{")
                init = []
                while not p.is_("}"):
                    init.append(p.expr())
                    if not p.accept(","):
                        break
                p.expect("}")
            elif p.is_("{"):
                p.group()                  # the initial value of a struct, which a function may not rely on
            else:
                init = p.expr()
        poison = next((f for f in POISON if f in flags or ty.kind == "opaque" and ty.name == f), refused)
        if poison:
            self.globals[name] = poison
        elif (not array or "static" in flags) and ty.const and ty.kind in ("int", "bool", "float") and init is not None:
            self.globals[name] = (ty, array, size, init)
        elif not array:
            self.data[name] = ty

    def weakened(self, name: str) -> bool:
        """Whether some declaration in the file may make `name` a weak symbol, one the reader skips or one inside a
        function's body too. The head of a function definition is a declaration of its own: a weak function that only
        reads `name` in its body says nothing about it."""
        for item in self.items:
            if isinstance(item, Tok) or not any(t.text in WEAK for t in item):
                continue
            code = [t for t in item if t.kind != "annot"]
            body = next((i for i, t in enumerate(code) if i and t.text == "{" and code[i - 1].text == ")"), len(code))
            if not any(t.text in WEAK for t in code[body:]):
                code = code[:body]
            if any(t.kind == "id" and t.text == name for t in code):
                return True
        return False

    def own_symbols(self, names) -> set:
        """Those of `names` that this file gives a symbol of its own, however the reader took the declaration."""
        return own_symbols([t for item in self.items for t in ([item] if isinstance(item, Tok) else item)], names)

    def has_body(self, name: str) -> bool:
        return any(d.parts[4] is not None for d in self.found.get(name, []))

    def callee(self, name: str) -> "CProgram":
        """This program with `name` as the function to translate."""
        out = copy.copy(self)
        out.function = name
        out.declarations = [Declaration(*d.parts) for d in self.found[name]]
        return out

    def function_of(self) -> Func:
        """The target function, from all its declarations."""
        name = self.function
        if name in self.unreadable:
            raise self.unreadable[name]
        if not self.declarations:
            raise Refused("no-function", name)
        bad = self.builtin_redefined()
        if bad is not None:
            raise Refused("builtin-redefined", bad.text, bad.at())
        for d in self.declarations:
            end = len(d.toks) if d.body is None else d.body
            function_attributes(d.toks, end)
            for i, t in enumerate(d.toks):
                banned = BANNED.get(t.text) if t.kind == "id" else None
                if banned and not (banned in ("extern", "struct", "union") and i < end):
                    # the memory form takes `struct S *p` in a body; a struct defined there is still refused
                    if not (self.memory and banned == "struct" and d.toks[i + 2].text != "{"):
                        raise Refused(banned, t.text, t.at())
            if d.variadic:
                raise Refused("variadic", name, d.toks[0].at())
        definitions = [d for d in self.declarations if d.body is not None]
        if not definitions:
            raise Refused("no-body", name, self.declarations[0].toks[0].at())
        if len(definitions) > 1:
            raise Refused("redefinition", name, definitions[1].toks[0].at())
        d = definitions[0]
        if d.arrays:
            raise Refused("array-parameter", sorted(d.arrays)[0], d.toks[0].at())
        for x in self.declarations:
            if x.promises:         # every caller owes it, and nothing here would make a caller show it
                raise Refused("array-static", f"a declaration of {name} says `[static n]`", x.toks[0].at())
        params = d.params or []
        if any(x.params is None and x.contract is not None for x in self.declarations):
            raise Refused("declaration-mismatch", f"a contract on `{name}()`, which names no parameter")
        declared = [(x.ret, x.params, x.contract) for x in self.declarations if x.params is not None]
        agree = {(declared_shape(ret), tuple(declared_shape(t) for t, _ in ps))
                 for ret, ps, _ in declared or [(d.ret, params, None)]}
        if len(agree) > 1:
            raise Refused("declaration-mismatch", f"the declarations of {name} disagree in type")
        # one_contract compares lift_acsl's type_shape, which reads a pointer's own const; the check above has the
        # right comparison, so one_contract gets the types without those consts
        shapes = [(unqualified(ret), [(unqualified(t), p) for t, p in ps], c) for ret, ps, c in declared]
        contract = one_contract(name, shapes or [(unqualified(d.ret), [(unqualified(t), p) for t, p in params], d.contract)], params)
        # a struct parameter named like its type (`quicklist *quicklist`) hides the typedef in the body
        hidden = {p for ty, p in params if (ty.elem if ty.kind == "ptr" else ty).kind == "struct"}
        reader = self.parser(d.toks[d.body:])
        reader.file_scope = False                       # an enumeration in the body is not at file scope
        reader.typedefs = {k: v for k, v in self.typedefs.items() if k not in hidden}
        body = self._block(reader)
        self.spans[name] = [t for x in self.declarations for t in x.toks]
        self.file = Path(d.toks[0].file).name
        line = next((t.line for t in d.toks if t.text == name), d.toks[0].line)
        return Func(name, d.ret, params, body, contract, f"{self.file}:{line}")

    def _orphan(self, pending) -> None:
        if pending is not None:
            raise Refused("contract-placement", "a contract is not followed by a function", pending.where)

    # -- statements that end a path in a call that never returns; the rest is lift_acsl's reader
    def _never_returns(self, name: str) -> bool:
        return name in NEVER_RETURNS or name in self.noreturn

    def _decl(self, p: CParser) -> list:
        """In the memory form each declarator takes its own `*`: in `struct S *a, b;` only a is a pointer."""
        if not self.memory:
            return super()._decl(p)
        line, out = p.peek().line, []
        base = p.ctype(stars=False, allow_static=False)
        while True:
            ty = p.pointers(base, set())
            name = p.ident().text
            if p.is_("["):
                raise Refused("local-array", name, p.peek().at())
            out.append(("decl", ty, name, p.expr() if p.accept("=") else None, line))
            if not p.accept(","):
                break
        p.expect(";")
        return out

    def _block(self, p: CParser) -> list:
        """A block, where calls before a call that never returns make up one path with it."""
        p.expect("{")
        out = []
        while not p.is_("}"):
            if p.peek().kind == "eof":
                raise Refused("source-unparseable", "unterminated block", p.peek().at())
            path = self._calls_then_end(p)
            out.extend([path] if path is not None else self._stmt(p))
        p.expect("}")
        return out

    def _stmt(self, p: CParser, annot=None) -> list:
        t = p.peek()
        if annot is None and t.kind == "id" and t.text == "switch":
            return [p.switch(self._stmt)]
        if annot is None and (is_op(t, "(") or t.kind == "id" and t.text not in STATEMENT_WORDS and p.is_("(", 1)):
            stmts = self._expression_statement(p)
            if stmts is not None:
                return stmts
        return super()._stmt(p, annot)

    def _calls_then_end(self, p: CParser):
        """The statements at p as one path, when calls come before a call that never returns (then consumed); else
        None. The calls before it are not translated, so none of their arguments may change anything."""
        toks, i = p.toks, p.i
        while True:
            call = call_statement(toks, i)
            if call is None or not clean(call[1]):
                return None
            if self._never_returns(call[0].text):
                p.i = call[2] + 1
                return terminal_path(call[0])
            i = call[2] + 1

    def _expression_statement(self, p: CParser):
        """The expression statement at p, read by _expression: consumed, with the statements it gives, when it is a
        path that ends in a call that never returns, or does nothing; else None."""
        toks, i = p.toks, p.i
        depth, j = 0, i
        while True:
            if j >= len(toks) or toks[j].kind in ("annot", "eof"):
                return None
            t = toks[j]
            if t.kind == "op" and t.text in OPENING:
                depth += 1
            elif t.kind == "op" and t.text in CLOSING:
                if depth == 0:
                    return None
                depth -= 1
            elif is_op(t, ";") and depth == 0:
                break
            j += 1
        expr = toks[i:j]
        if not expr:
            return None
        if is_noop(expr):
            stmts = []
        else:
            stmts = self._expression(expr, toks[i].line)
            if stmts is None or not has_unreachable(stmts):
                return None
        p.i = j + 1
        return stmts

    def _expression(self, toks: list, line: int):
        """The statements of an expression, which is a comma list read in C's order. Every operand before the last
        does nothing that can end a path; the last is a path or one of the shapes of an assert. None otherwise. A call
        before the last operand is dropped, which is sound only when every path through the last one ends."""
        parts = split_commas(toks)
        pending = None                       # the condition of a sizeof part, whose statement expression follows
        dropped = False
        for part in parts[:-1]:
            got = self._passive(part)
            if got is None or pending is not None:
                return None
            if got[0] == "sizeof":
                pending = got[1]
            dropped = dropped or got[0] == "call"
        stmts = self._active(parts[-1], pending, line)
        return None if stmts is not None and dropped and not ends(stmts) else stmts

    def _passive(self, part: list):
        """An operand that ends no path: `(void)0` in any spelling, the sizeof part of an assert, or a call that does not
        end the path with no effect in its arguments. (kind, the sizeof condition's texts or None), or None."""
        if not part:
            return None
        if is_noop(part):
            return ("void", None)
        cond = sizeof_condition(part)
        if cond is not None:
            return ("sizeof", cond)
        call = whole_call(part)
        if call is not None and not self._never_returns(call[0].text) and clean(call[1]):
            return ("call", None)
        return None

    def _active(self, part: list, pending, line: int):
        """The last operand of a comma list: the statements of a path, or None."""
        if not part:
            return None
        if pending is not None:
            return self._statement_expression(part, pending)
        if is_noop(part):
            return None
        if self._is_statement_expression(part):
            return self._statement_expression(part, None)
        call = whole_call(part)
        if call is not None:
            if self._never_returns(call[0].text) and clean(call[1]):
                return [terminal_path(call[0])]
            return None
        if is_op(part[0], "(") and matching(part, 0) == len(part) - 1:
            return self._expression(part[1:-1], line) if len(part) > 2 else None
        q = find_top(part, "?")
        if q >= 0:
            return self._conditional(part, q, line)
        return None

    def _conditional(self, part: list, q: int, line: int):
        """`(cond) ? (void)0 : PATH`, which the assert expansion has: the same as `if (cond) ; else PATH`. The middle
        arm must be `(void)0`, and the else arm must hold a path."""
        c = find_top(part, ":", q + 1)
        if c < 0 or [x.text for x in part[q + 1:c]] not in VOID_ARMS:
            return None
        cond = self._condition(part[:q])
        els = self._expression(part[c + 1:], line) if cond is not None else None
        if cond is None or els is None or not has_unreachable(els):
            return None
        return [("if", cond, [("skip",)], els, line)]

    def _is_statement_expression(self, part: list) -> bool:
        toks = part[1:] if part and part[0].kind == "id" and part[0].text == "__extension__" else part
        return len(toks) >= 2 and is_op(toks[0], "(") and is_op(toks[1], "{")

    def _statement_expression(self, part: list, pending):
        """`({ if (cond) ; else PATH })`, with or without `__extension__`: exactly one if with an empty then branch whose
        else holds a path that ends. With pending, the sizeof condition's texts, cond must have the same texts."""
        toks = part[1:] if part and part[0].kind == "id" and part[0].text == "__extension__" else part
        if len(toks) < 4 or not is_op(toks[0], "(") or matching(toks, 0) != len(toks) - 1:
            return None
        block = toks[1:-1]
        if len(block) < 5 or matching(block, 0) != len(block) - 1 or block[1].text != "if" \
                or not is_op(block[2], "("):
            return None
        close = matching(block, 2)
        if close < 0 or (pending is not None and [x.text for x in block[3:close]] != pending):
            return None
        p = self.parser(list(block))
        stmts = self._block(p)
        if p.peek().kind != "eof" or len(stmts) != 1 or stmts[0][0] != "if" or stmts[0][2] != [("skip",)]:
            return None
        els = stmts[0][3]
        if not has_unreachable(els) or not ends(els):
            return None
        return [stmts[0]]

    def _condition(self, toks: list):
        """The condition of an assert as an expression, with `__builtin_expect(x, constant)` read as x. None when it
        holds a call: the statement then stays refused the way any other call is refused."""
        if not toks:
            return None
        p = self.parser(list(toks))
        e = p.expr()
        if p.peek().kind != "eof":
            return None
        if e.k == "call" and e.a[0] == EXPECT:
            if len(e.a[2]) != 2 or literal_of(e.a[2][1]) is None:
                return None
            e = e.a[2][0]
        return None if has_call(e) else e

    def builtin_redefined(self):
        """The first token of a builtin the translator reads that the file declares, defines or uses otherwise than as a
        call in a function body, on any top-level item, system headers included; else None. The translator would read
        such a name as the builtin, which the file does not mean."""
        for item in self.items:
            if isinstance(item, Tok):
                continue
            code = [t for t in item if t.kind != "annot"]
            depth = 0
            for i, t in enumerate(code):
                if t.kind == "op":
                    depth += (t.text == "{") - (t.text == "}")
                    continue
                if t.kind != "id" or t.text not in BUILTIN_MEANINGS:
                    continue
                before = code[i - 1] if i else None
                declarator = before is not None and (before.kind == "id" and before.text not in STATEMENT_WORDS
                                                     or is_op(before, "*"))
                used = depth > 0 and i + 1 < len(code) and is_op(code[i + 1], "(") and not declarator
                if not used:
                    return t
        return None


# -------------------------------------------------------------- translation --

@dataclass
class Var:
    name: str                  # the t name
    type: IT                   # for a seq, the element's; a Ptr for a pointer field
    kind: str                  # local | out | seq | struct


@dataclass(frozen=True)
class Ptr:
    """The type of a pointer field: an opaque unsigned 64-bit value that is only copied or compared with null."""
    shape: tuple


@dataclass
class Struct:
    """A struct parameter."""
    pointer: bool
    tag: str
    const: bool


@dataclass
class Leaf:
    """One field of a struct parameter, `p->a.b`: a t parameter, and a result when the body stores to it."""
    param: str
    names: tuple
    order: tuple               # its place in the declaration
    type: object               # IT or Ptr
    const: bool
    written: bool = False
    entry: Var = None          # the parameter: the value at entry
    var: Var = None            # the current value


U64 = IT(False, 64)


def c_type(ty: CType) -> tuple:
    """Which C type this is, qualifiers aside, however it is spelled. long and long long are two types with one
    representation, as are char and signed char, and each enum is a type of its own."""
    if ty.kind == "ptr":
        return ("ptr", c_type(ty.elem))
    if ty.kind != "int":
        return (ty.kind, ty.width, ty.name)          # width: an enum's tag
    words = Counter(ty.name.split())
    base = "char" if words["char"] else "short" if words["short"] else ("int", "long", "long long")[words["long"]]
    sign = "unsigned " if words["unsigned"] else "signed " if words["signed"] and base == "char" else ""
    return ("int", sign + base)


def pointee_shape(ty: CType) -> tuple:
    """A type as a copy between pointers must agree on it: its own const, at every level, and which C type it is.
    Copying a pointer to const data into a pointer to data changes the type, so the const of the pointed-to type
    counts."""
    base = ("ptr", pointee_shape(ty.elem)) if ty.kind == "ptr" else c_type(ty)
    return (ty.const, base)


def pointer_shape(ty: CType) -> tuple:
    """What a pointer field points to. The pointer's own const is left out: a const pointer copies like any other."""
    return ("ptr", pointee_shape(ty.elem))


def declared_shape(ty: CType) -> tuple:
    """A parameter's or result's type as the declarations of one function must agree on it: the pointed-to type with
    its const at every level. A parameter's own qualifier does not count, so `int *const p` agrees with `int *p`."""
    return pointer_shape(ty) if ty.kind == "ptr" else type_shape(ty)


def unqualified(ty: CType) -> CType:
    """ty with the own const of each pointer dropped, at every level. lift_acsl's type_shape reads a pointer's const
    as its pointed-to const, so the comparison it makes is left to declared_shape."""
    if ty.kind == "ptr":
        return CType("ptr", elem=unqualified(ty.elem))
    return ty


def c_show(ty: CType) -> str:
    """A C type as text, with the const of every level. lift_acsl's show prints a pointer's own const as the
    pointed-to const, so this one is used wherever the text matters."""
    if ty.kind == "ptr":
        base = c_show(ty.elem) + "*"
    else:
        base = ty.name or (ty.width if ty.kind == "int" else ty.kind)
    return ("const " if ty.const else "") + base


def is_null(e) -> bool:
    """A null pointer constant: 0, possibly cast to a pointer type."""
    lit = literal_of(e)
    return lit[1] == 0 if lit else e.k == "cast" and e.a[0].kind == "ptr" and is_null(e.a[1])


@dataclass
class Translated:
    text: str
    task: dict
    sites: list
    notes: list


# Attributes a function may carry. Each changes only how the compiler emits or checks the function: the inlining
# and placement hints (noinline, always_inline, cold, hot), the symbol visibility, the warnings (unused, used,
# format, deprecated, warn_unused_result) and the sanitizer switches, which only choose the runtime checks the
# compiler adds. None of them changes the value a call returns. Every other attribute can change the code or what
# the function may be assumed to do, so it is refused.
ATTRIBUTES = frozenset({"visibility", "unused", "used", "format", "noinline", "always_inline", "cold", "hot",
                        "deprecated", "warn_unused_result", "no_sanitize", "no_sanitize_address",
                        "no_sanitize_undefined"})
ATTRIBUTE_WORDS = {"__attribute__", "__attribute"}


def function_attributes(toks: list, end: int) -> None:
    """Refuses the attributes a function declaration may not have. `toks` are one declaration's tokens and `end` is
    where its body starts (len(toks) for a prototype). An attribute may name only ATTRIBUTES. It must stand outside
    the parameter list, and may not follow a `*`, a comma or a tag, where it would belong to a parameter or to the
    type and not to the function. In a body any attribute is refused."""
    for t in toks[end:]:
        if t.kind == "id" and t.text in ATTRIBUTE_WORDS:
            raise Refused("attribute", t.text, t.at())
    head = [t for t in toks[:end] if t.kind != "annot"]
    depth = 0
    for k, t in enumerate(head):
        if t.kind == "id" and t.text in ATTRIBUTE_WORDS:
            if depth or k and head[k - 1].text in ("*", ",", "struct", "union", "enum"):
                raise Refused("attribute", t.text, t.at())
            attribute_names(head, k)
        depth += (t.text in ("(", "[")) - (t.text in (")", "]"))


def attribute_names(toks: list, k: int) -> None:
    """The names in the attribute at toks[k], `__attribute__((name, name(args), ...))`. Each must be on ATTRIBUTES,
    spelled with or without its underscores (`noinline` or `__noinline__`)."""
    at = toks[k]
    end, depth = k + 1, 0
    while True:
        if end >= len(toks):
            raise Refused("attribute", at.text, at.at())
        depth += (toks[end].text == "(") - (toks[end].text == ")")
        end += 1
        if depth == 0:
            break
    group = toks[k + 1:end]
    if len(group) < 4 or [t.text for t in group[:2]] != ["(", "("] or [t.text for t in group[-2:]] != [")", ")"]:
        raise Refused("attribute", at.text, at.at())
    parts, part, depth = [], [], 0
    for t in group[2:-2]:
        depth += (t.text == "(") - (t.text == ")")
        if depth == 0 and t.text == ",":
            parts.append(part)
            part = []
        else:
            part.append(t)
    parts.append(part)
    for part in parts:
        if not part:
            continue                                    # an empty item, which GCC accepts
        name = part[0]
        if name.kind != "id" or len(part) > 1 and (part[1].text != "(" or part[-1].text != ")"):
            raise Refused("attribute", name.text, name.at())
        core = name.text[2:-2] if len(name.text) > 4 and name.text.startswith("__") and name.text.endswith("__") \
            else name.text
        if core not in ATTRIBUTES:
            raise Refused("attribute", name.text, name.at())


# Assembly can redefine the instructions the compiler emits for the function, so it is refused wherever it is.
ASSEMBLY = {"asm", "__asm", "__asm__"}
# The words that add an annotation to a declaration: the reader's annotating words, `_Noreturn`, and the `noreturn`
# of an attribute list. typeof can carry a function type with such a word, and `[[...]]` is an attribute list.
ANNOTATING_WORDS = set(ANNOTATING) | {"_Noreturn", "noreturn"}
TYPEOF_WORDS = {"typeof", "__typeof__", "__typeof"}
# Words of the language, which are never the name a typedef declares.
RESERVED_WORDS = TYPE_WORDS | set(QUALIFIERS) | ANNOTATING_WORDS | TYPEOF_WORDS | {"struct", "union", "enum", "typedef"}


def carries(toks: list) -> bool:
    """Whether tokens add something to a declaration that the reader must see: an annotating word, typeof, `[[` (also
    `<:<:`), or `static` between brackets, a parameter's promise of at least that many elements."""
    if any(t.kind == "id" and t.text in ANNOTATING_WORDS | TYPEOF_WORDS for t in toks):
        return True
    depth = 0
    for t in toks:
        depth += (t.text in ("[", "<:")) - (t.text in ("]", ":>"))
        if depth and t.text == "static":
            return True
    spelled = " " + " ".join(t.text for t in toks) + " "
    return " [ [ " in spelled or " < : < : " in spelled


def carrier_names(items: list) -> set:
    """The typedef names that can carry an annotation. Which word of a typedef statement is the name it declares takes
    a full reading of C declarators, so every word of a statement that carries an annotation counts, and every word of
    one that uses such a word, followed to a fixed point. The members of a struct, union or enum written in the
    statement are left out. Typedefs of system headers count too."""
    stmts = []
    for item in items:
        if isinstance(item, Tok) or not any(t.text == "typedef" for t in item):
            continue
        part, opened, inner = [], False, 0
        for t in [t for t in item if t.kind != "annot"] + [Tok("op", ";")]:
            if opened and t.text in ("{", "}"):
                inner += 1 if t.text == "{" else -1
            elif inner:
                continue
            elif t.text in (";", "{", "}"):
                if opened:
                    stmts.append((carries(part), {w.text for w in part if w.kind == "id"} - RESERVED_WORDS))
                part, opened = [], False
            else:
                part.append(t)
                opened = opened or t.text == "typedef"
    names, grown = set(), True
    while grown:
        grown = False
        for carrying, words in stmts:
            if (carrying or words & names) and words - names:
                names |= words
                grown = True
    return names


def mentions(items: list, name: str, typedefs: dict, own: list) -> None:
    """The name of the function may be mentioned anywhere, but a declaration the reader did not read may add an
    annotation to it. So an item outside the reader's own declarations that mentions the name is refused when the
    same item carries an annotation, or a typedef name that can carry one, and a mention is harmless otherwise. The
    assembler is refused anywhere in the file. The caller runs this after the function's own checks."""
    carriers = carrier_names(items)
    for item in items:
        if isinstance(item, Tok):
            continue
        for t in item:
            if t.kind == "id" and t.text in ASSEMBLY and not getattr(t, "system", False):
                raise Refused("inline-assembly", t.text, t.at())
        if any(item is o for o in own):
            continue
        toks = [t for t in item if t.kind != "annot"]
        site = next((t for i, t in enumerate(toks) if t.kind == "id" and t.text == name and not getattr(t, "system", False)
                     and not (i and toks[i - 1].text in (".", "->", "struct", "union", "enum"))), None)
        if site is not None and (carries(toks) or any(t.kind == "id" and t.text in carriers for t in toks)):
            raise Refused("declaration-mismatch", f"{name} is declared with an annotation", site.at())


BANNED = {"goto": "goto", "union": "union", "struct": "struct",
          "typedef": "local-typedef", "volatile": "volatile", "__volatile__": "volatile",
          "asm": "inline-assembly", "__asm__": "inline-assembly", "__asm": "inline-assembly",
          "extern": "extern", "_Atomic": "atomic", "_Noreturn": "noreturn"}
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
    if k == "call":
        return f"{a[0]}(...)"
    if k == "bool":
        return "true" if a[0] else "false"
    if k == "float":
        return a[0]
    if k == "finite":
        return f"\\is_finite({ctext(a[0])})"
    if k == "result":
        return "\\result"
    if k == "old":
        return f"\\old({ctext(a[0])})"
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
    if k == "range":
        return f"{ctext(a[0])}..{ctext(a[1])}"
    if k == "ite":
        return f"{wrap(a[0])} ? {wrap(a[1])} : {wrap(a[2])}"
    if k == "cast":
        return f"({c_show(a[0])}){wrap(a[1])}"
    if k == "sizeof":
        return f"sizeof({c_show(a[0]) if a[0] else ctext(a[1])})"
    if k == "member":
        base = f"({ctext(a[0])})" if a[0].k == "un" else wrap(a[0])
        return f"{base}{'->' if a[2] else '.'}{a[1]}"
    return k


def conjuncts(x: E) -> list:
    return conjuncts(x.a[1]) + conjuncts(x.a[2]) if x.k == "bin" and x.a[0] == "&&" else [x]


# ----------------------------------------------- calls that never return --

# The calls the compiler defines to never return. Any other callee must be declared noreturn in the file.
NEVER_RETURNS = frozenset({"__builtin_unreachable", "__builtin_trap"})
# The builtins the translator gives a meaning to. A file that declares or defines one of them is refused.
EXPECT = "__builtin_expect"                 # read as its first argument in a condition
BUILTIN_MEANINGS = NEVER_RETURNS | {EXPECT}
NORETURN_ATTRIBUTE = frozenset({"noreturn", "__noreturn__"})
# Assignments, compound assignments, ++ and --. A call that never returns is not translated, so none may hold them.
EFFECTS = frozenset({"=", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "<<=", ">>=", "++", "--"})
STATEMENT_WORDS = frozenset({"if", "else", "while", "for", "do", "return", "switch", "case", "default", "goto",
                             "break", "continue", "sizeof"})
NOT_CALLEES = RESERVED_WORDS | STATEMENT_WORDS
# The two spellings of `(void)0` that assert expands to.
VOID_ARMS = (["(", "void", ")", "0"], ["(", "void", ")", "(", "0", ")"])
OPENING, CLOSING = ("(", "[", "{"), (")", "]", "}")


def is_op(t: Tok, text: str) -> bool:
    return t.kind == "op" and t.text == text


def matching(toks: list, k: int) -> int:
    """The index of the bracket that closes the one at toks[k], or -1."""
    depth = 0
    for j in range(k, len(toks)):
        t = toks[j]
        if t.kind != "op":
            continue
        if t.text in OPENING:
            depth += 1
        elif t.text in CLOSING:
            depth -= 1
            if depth == 0:
                return j
    return -1


def split_commas(toks: list) -> list:
    """The parts of a list, split at its commas that are not inside brackets."""
    parts, cur, depth = [], [], 0
    for t in toks:
        if t.kind == "op":
            if t.text in OPENING:
                depth += 1
            elif t.text in CLOSING:
                depth -= 1
            elif t.text == "," and depth == 0:
                parts.append(cur)
                cur = []
                continue
        cur.append(t)
    parts.append(cur)
    return parts


def find_top(toks: list, text: str, start: int = 0) -> int:
    """The index of the first `text` at the top level of toks from start on, or -1."""
    depth = 0
    for j in range(start, len(toks)):
        t = toks[j]
        if t.kind != "op":
            continue
        if t.text in OPENING:
            depth += 1
        elif t.text in CLOSING:
            depth -= 1
        elif t.text == text and depth == 0:
            return j
    return -1


def clean(args: list) -> bool:
    """Whether no token of a call's arguments changes a variable."""
    return not any(t.kind == "op" and t.text in EFFECTS for t in args)


def is_noop(toks: list) -> bool:
    """`(void)0` in either spelling, with any brackets round it: what assert is when NDEBUG is defined."""
    if [t.text for t in toks] in VOID_ARMS:
        return True
    return len(toks) > 2 and is_op(toks[0], "(") and matching(toks, 0) == len(toks) - 1 and is_noop(toks[1:-1])


def whole_call(part: list):
    """(name, arguments) when part is one call `name(arguments)` and nothing else; else None."""
    if len(part) >= 3 and part[0].kind == "id" and part[0].text not in NOT_CALLEES and is_op(part[1], "(") \
            and matching(part, 1) == len(part) - 1:
        return part[0], part[2:-1]
    return None


def sizeof_condition(part: list):
    """The texts of the condition in the sizeof part of an assert: `(void) sizeof ((cond) ? 1 : 0)` or
    `(void) sizeof (__assert_single_arg (cond))`. None for any other operand."""
    if [t.text for t in part[:4]] != ["(", "void", ")", "sizeof"] or len(part) < 6 or not is_op(part[4], "(") \
            or matching(part, 4) != len(part) - 1:
        return None
    x = part[5:-1]
    if len(x) >= 2 and is_op(x[0], "(") and matching(x, 0) >= 0:
        k = matching(x, 0)
        if [t.text for t in x[k + 1:]] == ["?", "1", ":", "0"]:
            return [t.text for t in x[1:k]]
    if len(x) >= 4 and x[0].text == "__assert_single_arg" and is_op(x[1], "(") and matching(x, 1) == len(x) - 1:
        return [t.text for t in x[2:-1]]
    return None


def has_unreachable(x) -> bool:
    """Whether a statement tree holds a path that ends in a call that never returns."""
    if isinstance(x, tuple) and x and x[0] == "unreachable":
        return True
    if isinstance(x, (list, tuple)):
        return any(has_unreachable(y) for y in x)
    return False


def has_call(x) -> bool:
    if isinstance(x, E):
        return x.k == "call" or any(has_call(y) for y in x.a)
    if isinstance(x, (list, tuple)):
        return any(has_call(y) for y in x)
    return False


def call_statement(toks: list, i: int):
    """(name, arguments, index of the `;`) when toks[i:] starts with the statement `name(arguments);`, else None."""
    if i + 1 >= len(toks) or toks[i].kind != "id" or toks[i].text in NOT_CALLEES or not is_op(toks[i + 1], "("):
        return None
    close = matching(toks, i + 1)
    if close < 0 or close + 1 >= len(toks) or not is_op(toks[close + 1], ";") \
            or any(t.kind == "annot" for t in toks[i:close + 2]):
        return None
    return toks[i], toks[i + 2:close], close + 1


def terminal_path(name: Tok):
    """The statement of a path that ends in the call of `name`, which never returns."""
    return ("unreachable", E("call", (name.text, (), ()), name.line), name.line)


def declares_noreturn(head: list) -> bool:
    """Whether a declaration's head says noreturn: the keyword, or the attribute with or without underscores, in
    `__attribute__((...))` or in `[[...]]`."""
    names = set()
    for k, t in enumerate(head):
        if t.kind == "id" and t.text == "_Noreturn":
            return True
        if t.kind == "id" and t.text in ("__attribute__", "__attribute") and k + 1 < len(head) \
                and is_op(head[k + 1], "("):
            end = matching(head, k + 1)
            if end > k + 3:
                names |= {attribute_name(part) for part in split_commas(head[k + 3:end - 1])}
        if is_op(t, "[") and k + 1 < len(head) and is_op(head[k + 1], "["):
            end = matching(head, k)
            if end > k + 2 and is_op(head[end - 1], "]"):
                names |= {attribute_name(part) for part in split_commas(head[k + 2:end - 1])}
    return bool(names & NORETURN_ATTRIBUTE)


def attribute_name(part: list) -> str:
    """The name of one attribute: `name`, or `gnu::name`."""
    if len(part) >= 4 and is_op(part[1], ":") and is_op(part[2], ":"):
        part = part[3:]
    return part[0].text if part and part[0].kind == "id" else ""


def noreturn_names(items: list) -> set:
    """The functions some declaration in the file says noreturn. A declaration names a function when a name in its head
    is followed by `(` at the top level, and it says noreturn when its head does. One such declaration is enough.

    A wrong reading cannot make a wrong proof. A call read as never returning becomes an obligation that its path is
    impossible: nothing after the call is relied on, and the obligation can only fail to verify, never pass."""
    out = set()
    for item in items:
        if isinstance(item, Tok):
            continue
        code = [t for t in item if t.kind != "annot"]
        cut = next((i for i, t in enumerate(code) if is_op(t, "{")), len(code))
        head = code[:cut]
        if not declares_noreturn(head):
            continue
        depth = 0
        for i, t in enumerate(head):
            if t.kind == "op":
                depth += (t.text in OPENING) - (t.text in CLOSING)
            elif depth == 0 and t.kind == "id" and t.text not in NOT_CALLEES and i + 1 < len(head) \
                    and is_op(head[i + 1], "("):
                out.add(t.text)
    return out


def falls(stmts: list) -> bool:
    """Whether control can reach the end of a t statement list."""
    for s in stmts:
        if "return" in s or "break" in s or "continue" in s:
            return False
        if "if" in s and not (falls(s["if"]["then"]) or falls(s["if"]["else"])):
            return False
    return True


def ends(stmts: list) -> bool:
    """Whether every path through these C statements ends, in a return or in a call that never returns."""
    return any(ends_one(s) for s in stmts)


def ends_one(s: tuple) -> bool:
    kind = s[0]
    if kind in ("return", "unreachable"):
        return True
    if kind in ("block", "do"):
        return ends(s[1])
    if kind == "if":
        return ends(s[2]) and ends(s[3])
    return False


def has_return(x) -> bool:
    if isinstance(x, tuple) and x and x[0] == "return":
        return True
    if isinstance(x, (list, tuple)):
        return any(has_return(y) for y in x)
    return False


# ----------------------------------------------- functions the file defines --

# A function that the compiler knows by name may be compiled from that knowledge, the body in the file never running,
# whether it is `static` or not: clang computes a `static long labs(long)` itself. The compiler is asked which names it
# knows. It does not say all of them: clang's optimizer has a list of its own. clang 18 and 21 did not run the external
# body of each of these, and report none of them as built in:
UNREPORTED_NAMES = frozenset({
    "atoi",        # a call is rewritten as strtol, or computed from a constant string
    "atol",        # as atoi
    "atoll",       # as atoi
    "fputs",       # a call with a constant string is rewritten as fwrite
    "isascii",     # computed in place
    "memrchr",     # computed in place from constants
    "puts",        # puts("") is rewritten as putchar
    "toascii",     # computed in place
    "strnlen",     # computed in place from a constant string or bound
    "strlcpy",     # computed in place from a constant string
})
# Library functions a compiler may call where the C names none: gcc for a loop that copies, clears or counts
# (-ftree-loop-distribute-patterns), clang 18 also for adjacent stores with no loop. The call reaches the
# file's own function of that name, a `static` one too.
IMPLIED_CALLS = ("bcmp", "memcmp", "memcpy", "memmove", "memset", "strlen", "wcslen")


def may_imply_call(x) -> bool:
    """Whether C statements hold a loop or reach an object in memory, which a compiler may turn into such a call."""
    if isinstance(x, tuple) and x and x[0] in ("while", "for", "do"):
        return True
    if isinstance(x, E):
        return x.k in ("member", "index") or x.k == "un" and x.a[0] == "*" or any(may_imply_call(y) for y in x.a)
    return isinstance(x, (list, tuple)) and any(may_imply_call(y) for y in x)


# No generated name may hold one of these words.
BANNED_IN_NAMES = ("assume", "admit", "axiom", "magic", "external")
# The names of the methods for C's operations (tag and operation) and for a path that never returns.
OPERATION_METHODS = re.compile(r"[iu](32|64)_(add|sub|mul|div|rem|neg|shl)|unreachable|mem_(read|write)")
# Attributes that give one object a second name.
ALIASES = {"alias", "__alias__", "weakref", "__weakref__"}
# The attribute that lets another file's definition replace this one.
WEAK = {"weak", "__weak__"}
# Where today's form stops at one of these, the memory form's refusal says more. valid-shape is the one for a
# pointer to a struct named in \valid, \valid_read or \separated: today's form has no table for it.
POINTER_REASONS = {"pointer", "pointer-field-deref", "pointer-comparison", "pointer-value", "pointer-type", "struct",
                   "argument", "separation-missing", "valid-shape"}
# The size of any pointer in the target: the translator models pointers as 8 bytes, like long.
POINTER_BYTES = 8
# The connectives of a contract that take a pointer as a condition: a pointer is true when it is not null.
TRUTH_OPS = {"&&": "and", "||": "or", "==>": "implies", "<==>": "=="}


class Unit:
    """What the translation of one function shares with those of the functions it calls."""

    def __init__(self, prog: CProgram, knows=None, enum_ask=None):
        self.knows, self.asked, self.known = knows, False, None      # the compiler, asked at most once
        self.enum_ask, self.rule_asked, self.rule = enum_ask, False, None   # the enum rule, asked at most once
        self.methods: dict = {}               # the t methods, each after those its body calls
        self.sites: list = []
        self.notes: list = []                 # what the callees' translations have to say
        self.taken: set = set()               # variable names of every translation
        self.named: set = set()               # method names
        self.stack: list = []                 # the functions whose callees are being translated
        self.done: dict = {}                  # function name -> Callee
        self.c_bodies: list = []              # the C statements of the function and of its callees
        self.literals: set = set()            # (floating constant of the code, its value in hexadecimal)
        # the memory form: (struct tag, place of the field) -> (table name, t type, type); place () is `tag_live`
        self.tables: dict = {}
        self.follows = False                  # a pointer is followed, compared, held or returned
        # every name the C of the function and of the functions it can reach uses; no method may take one
        self.cnames, todo, seen = set(), [prog.function], set()
        while todo:
            for d in prog.found.get(todo.pop(), []):
                for t in d.parts[3]:
                    if t.kind == "id":
                        self.cnames.add(t.text)
                        if t.text in prog.found and t.text not in seen:
                            seen.add(t.text)
                            todo.append(t.text)
        # every function it could call
        self.bodies = frozenset(n for n in seen if n != prog.function and prog.has_body(n))

    def enum_rule(self):
        """Whether the compiler gives enumerations the unsigned int rule (True), or it is not so or cannot be asked
        (False or None). Asked when an enumeration type is first needed."""
        if not self.rule_asked:
            self.rule_asked = True
            self.rule = self.enum_ask() if self.enum_ask else None
        return self.rule

    def builtin(self, name: str):
        """Whether the compiler knows `name`, or None when it cannot be asked. It is asked about every function the
        translation could call."""
        if not self.asked:
            self.asked, self.known = True, self.knows(self.bodies) if self.knows else None
        return None if self.known is None or name not in self.bodies else name in self.known


@dataclass
class Callee:
    """A translated function, as a call of it needs it."""
    params: list          # per C parameter: (name, Var, its Struct or None)
    fields: dict          # struct parameter -> [(member names, whether the body may write it)]
    inputs: list          # per method parameter: (C parameter, member names, or None for the parameter itself)
    outputs: list         # ("value", None, None), ("out", parameter, None) or ("field", parameter, member names)
    types: list           # the t type of each output
    methods: list         # the method of each output, in the same order
    ret: IT               # None for a void function
    valid: dict           # pointer parameter -> (\valid or \valid_read, extent), from its requires
    apart: set            # the pairs its requires says are separated
    ctypes: dict          # C parameter -> its C type
    statics: list         # the file-scope variables it reads or writes

    def written(self) -> set:
        """The pointer parameters and file-scope variables whose objects the function may write."""
        return {p for kind, p, _ in self.outputs if kind != "value"}


def pick(x, i: int):
    """x with every list of results replaced by its i-th."""
    if isinstance(x, dict):
        return pick(x["outs"][i], i) if "outs" in x else {k: pick(v, i) for k, v in x.items()}
    return [pick(v, i) for v in x] if isinstance(x, list) else x


def results_named(x) -> set:
    """The results, `?0`, `?1` and so on, that a clause of a callee mentions."""
    if isinstance(x, dict):
        if set(x) == {"var"} and isinstance(x["var"], str):
            return {x["var"]} if x["var"].startswith("?") else set()
        x = list(x.values())
    return set().union(*map(results_named, x)) if isinstance(x, list) else set()


def names_object(e: E, name: str) -> bool:
    """Whether an expression reads through the parameter `name`: `name->f`, `name.f`, `*name` or `name[i]`."""
    if not isinstance(e, E):
        return isinstance(e, (list, tuple)) and any(names_object(x, name) for x in e)
    base = e.a[0] if e.k in ("member", "index") else e.a[1] if e.k == "un" and e.a[0] == "*" else None
    if base is not None and base.k == "un" and base.a[0] == "*":
        base = base.a[1]
    return base is not None and base.k == "var" and base.a[0] == name or any(names_object(x, name) for x in e.a)


def called(e: E):
    """The call that e is, under any casts, or None."""
    while e.k == "cast" and literal_of(e) is None:
        e = e.a[1]
    return e if e.k == "call" else None


class Machine:
    def __init__(self, prog: CProgram, unit: Unit = None, knows=None, enum_ask=None):
        self.func = prog.function_of()
        self.prog, self.fname, self.file = prog, prog.function, prog.file
        self.line = 0
        self.scopes: list[dict] = []
        self.da: set = set()                  # t names assigned on every path to here
        self.writes: set = set()              # t names of the C variables assigned
        self.inner = unit is not None         # translating a callee, into methods
        self.unit = unit or Unit(prog, knows, enum_ask)
        self.unit.c_bodies.append(self.func.body)
        # the top-level item of the definition: a callee must be declared before it
        self.at = next(d.item for d in prog.found.get(self.fname, []) if d.parts[4] is not None)
        self.cnames = self.unit.cnames | {p for _, p in self.func.params}
        self.taken: set = set()               # t names in use
        self.methods = self.unit.methods
        self.pure: dict = {}                  # temporary -> the expression it stands for when nothing is undefined
        self.sites = self.unit.sites
        self.notes: list = []
        self.conditional = 0                  # inside an operand that is not always evaluated once
        self.structs: dict = {}               # parameter -> Struct
        self.leaves: dict = {}                # (parameter, member names) -> Leaf
        self.fold = False                     # names must differ in more than letter case (SPARK, with fields)
        self.loops: list = []                 # the enclosing loops, innermost last: (a for loop's step or None, scopes)
        # the file-scope variables in use. Each is also in `structs`, as an object reached through a pointer: its
        # value, or each of its fields, is a Leaf
        self.statics: dict = {}               # name -> Var
        self.local_names: set = set()         # the parameters and every local of the body

    # -- helpers
    def refuse(self, reason: str, detail: str = ""):
        raise Refused(reason, detail, f"{self.file}:{self.line}" if self.line else self.file)

    def note(self, text: str) -> None:
        if text not in self.notes:
            self.notes.append(text)

    def used(self, name: str, names: set) -> bool:
        return name.casefold() in {x.casefold() for x in names} if self.fold else name in names

    def fresh(self, base: str) -> str:
        """A t name for something this file introduces: no name of the C function, none already taken."""
        k = 1
        while any(self.used(f"{base}_{k}", names) for names in (self.taken, self.cnames, self.unit.named)):
            k += 1
        self.taken.add(f"{base}_{k}")
        self.unit.taken.add(f"{base}_{k}")
        return f"{base}_{k}"

    def method_name(self, base: str) -> str:
        """A name for a method: no C name, no variable, no other method, and no forbidden word."""
        base = re.sub(r"^[^A-Za-z]+", "", base) or "call"
        if any(w in base.casefold() for w in BANNED_IN_NAMES):
            base = "call"
        used = {x.casefold() for x in self.unit.named | self.unit.taken | self.taken | self.cnames}
        name, k = base, 0
        # an operation's method is made when first needed, maybe after this one, so all their names are taken
        while name.casefold() in used or name in RESERVED or OPERATION_METHODS.fullmatch(name.casefold()):
            k += 1
            name = f"{base}_{k}"
        self.unit.named.add(name)
        return name

    def keep(self, cname: str) -> str:
        """The t name of a C name: itself unless t cannot spell it or it is already taken."""
        base = cname.lstrip("_") or "v"
        if not base[0].isalpha():
            base = "v" + base
        if base == cname and not self.used(base, self.taken) and not self.used(base, self.unit.named) \
                and base not in RESERVED:
            self.taken.add(base)
            self.unit.taken.add(base)
            return base
        return self.fresh(base)

    def variable(self, cname: str, type_: IT, kind: str) -> Var:
        if cname in self.prog.typedefs:
            self.refuse("type-name-reused", cname)        # `(name)x` would read as a cast
        if cname in self.prog.enum_values:
            self.refuse("enum-constant", f"{cname} is an enumeration constant")
        return Var(self.keep(cname), type_, kind)

    def itype(self, ty: CType, what: str = "") -> IT:
        if ty.kind == "int":
            return IT(ty.signed, BITS[ty.width])
        if ty.kind == "bool":
            return BOOL
        if ty.kind == "enum":
            return self.enum_type(ty, what)
        if ty.kind == "float":
            self.floats()
            return F32 if ty.width == "float" else F64
        self.refuse(ty.name if ty.kind == "opaque" else {"ptr": "pointer"}.get(ty.kind, ty.kind), what)

    def enum_type(self, ty: CType, what: str) -> IT:
        """The integer type the compiler gives an enumeration: unsigned int, or int when one constant is negative. The
        compiler is asked once (Unit.enum_rule); when it does not give the rule, the enumeration is refused."""
        if self.unit.enum_rule() is not True:
            self.refuse("enum-type", f"the compiler's type for {what or ty.name} is not shown")
        return INT if ty.signed else IT(False, 32)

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

    # -- floats
    def floats(self) -> None:
        """Called wherever a float is met: the build must be one whose floats are t's."""
        if self.prog.float_ban:
            self.refuse("float-environment", self.prog.float_ban)
        self.note(FLOAT_NOTE)

    def literal(self, e: E) -> tuple:
        """(value, size) of a floating constant of the code, which the compiler is later asked to confirm."""
        self.floats()
        value, suffix = float_value(e.a[0])
        if suffix == "l":
            self.refuse("long-double", e.a[0])
        t = F32 if suffix else F64
        value = rounded(t, value)
        self.unit.literals.add((e.a[0], float(value).hex() + suffix))
        return value, t

    def convert(self, x, src: IT, dst: IT, e: E):
        """x, the value of the expression e, converted from src to dst."""
        if isinstance(dst, Ref):
            if isinstance(src, Ref):
                if src.tag and dst.tag and src.tag != dst.tag:
                    self.refuse("pointer-type", ctext(e))
                return x
            if x == I(0) and is_null(e):
                return NULL
            self.refuse("pointer-value", ctext(e))
        if isinstance(src, Ref):
            if dst != BOOL:
                self.refuse("pointer-value", ctext(e))
            self.unit.follows = True
            return ite(op("!=", x, NULL), I(1), I(0))
        if isinstance(dst, FT):
            if src == dst:
                return x
            if isinstance(src, FT):
                if dst == F32:                        # one rounding; t owes a finite result
                    self.site("float-finite", e, "")
                return op(FLOAT_NAMES[dst], x)
            constant = x["int"] if "int" in x else self.integer_constant(e)
            if constant is None:
                self.refuse("int-to-float", ctext(e))
            return flit(dst, rounded(dst, constant))
        if isinstance(src, FT):
            self.refuse("float-to-int", ctext(e))
        out = convert_expr(x, src, dst)
        if out is not x and dst.signed and dst != BOOL and high(src) > high(dst):
            self.site("implementation-defined-conversion", e, "")
            self.note(NARROWED)
        return out

    # -- struct fields
    def lent(self, tag_: str) -> list:
        """Every member name of the struct `tag_`, those of its unnamed members too, repeats kept."""
        rec = self.prog.tags.get(tag_)
        return [n for m in (rec.members or [] if rec else [])
                for n in (self.lent(m.type.name) if m.name is None else [m.name])]

    def member(self, tag_: str, name: str):
        """(member, its place) of `name` in the struct `tag_`, looking through unnamed members."""
        rec = self.prog.tags.get(tag_)
        if rec is None or rec.members is None:
            self.refuse("incomplete-struct", tag_)
        if rec.bad:
            self.refuse(rec.bad, tag_)
        twice = [n for n, count in Counter(self.lent(tag_)).items() if count > 1]
        if twice:
            self.refuse("duplicate-member", twice[0])
        for i, m in enumerate(rec.members):
            if m.name == name:
                return m, (i,)
            if m.name is None and name in self.lent(m.type.name):
                if m.why:                          # volatile, _Atomic or an attribute on it holds for all it lends
                    self.refuse(m.why, name)
                found, order = self.member(m.type.name, name)
                if m.type.const or m.const:        # and so does const
                    found = replace(found, const=True)
                return found, (i,) + order
        self.refuse("unknown-member", name)

    def place(self, e: E):
        """What an access `p->a.b`, `s.a` or `(*p).a` names: (parameter, member names, place, Member, const)."""
        self.line = e.line or self.line
        base, name, arrow = e.a
        outer = base.a[1] if base.k == "un" else base
        shared = outer.k == "var" and outer.a[0] not in {p for _, p in self.func.params} \
            and self.lookup(outer.a[0]) is None and outer.a[0] in self.prog.globals
        if shared:                                      # only `g.f`: a variable that is itself the struct
            if arrow or base is not outer or outer.a[0] not in self.prog.data:
                self.refuse(self.prog.globals[outer.a[0]] if isinstance(self.prog.globals[outer.a[0]], str)
                            else "global", outer.a[0])
            if self.shared(outer.a[0]).kind != "struct":
                self.refuse("struct", ctext(e))
            struct = self.structs[outer.a[0]]
            param, names, order, tag_, const = outer.a[0], (), (), struct.tag, struct.const
        elif arrow:
            struct = self.structs.get(base.a[0]) if base.k == "var" else None
            if struct is None or not struct.pointer:
                self.refuse("pointer-field-deref" if base.k in ("member", "un") else "pointer", ctext(e))
            param, names, order, tag_, const = base.a[0], (), (), struct.tag, struct.const
        elif base.k == "member":
            param, names, order, outer, const = self.place(base)
            if outer.why or outer.type.kind != "struct":
                poisoned = outer.type.name if outer.type.kind == "opaque" else None       # a volatile typedef
                self.refuse(outer.why or poisoned or ("pointer-field-deref" if outer.type.kind == "ptr" else "struct"),
                            ctext(e))
            tag_ = outer.type.name
        else:
            star = base.k == "un" and base.a[0] == "*"
            root = base.a[1] if star else base
            struct = self.structs.get(root.a[0]) if root.k == "var" else None
            if struct is None or struct.pointer != star:
                if base.k == "index":
                    self.refuse("array-field" if base.a[0].k == "member" else "pointer", ctext(e))
                self.refuse("pointer-field-deref" if star and root.k == "member" else "struct", ctext(e))
            param, names, order, tag_, const = root.a[0], (), (), struct.tag, struct.const
        m, at = self.member(tag_, name)
        return param, names + (name,), order + at, m, const or m.type.const or m.const

    def leaf_type(self, m: Member, what: str):
        if m.why:
            if m.at:
                raise Refused(m.why, what, m.at)
            self.refuse(m.why, what)
        if m.type.kind == "ptr":
            if m.type.elem.kind == "enum":
                self.refuse("enum-pointer", what)     # the pointed-to type is not told apart from another enumeration
            return Ptr(pointer_shape(m.type))
        if m.type.kind == "struct":
            rec = self.prog.tags.get(m.type.name)
            self.refuse("union" if rec and rec.union else "whole-struct", what)
        t = self.itype(m.type, what)
        if m.width is None:
            return t
        if m.type.kind == "enum":
            self.refuse("bit-field-type", what)         # how it promotes depends on the compiler's enum type
        if m.type.kind == "int" and m.type.width == "long":
            self.refuse("bit-field-type", what)         # how it promotes is the compiler's own choice
        if not 1 <= m.width <= t.bits:
            self.refuse("bit-field-width", what)
        return BOOL if t == BOOL else IT(t.signed, m.width, m.width == 1 and not t.signed)

    def leaf(self, e: E) -> Leaf:
        param, names, order, m, const = self.place(e)
        if (param, names) not in self.leaves:
            leaf = Leaf(param, names, order, self.leaf_type(m, ctext(e)), const)
            self.one_member(leaf, ctext(e))
            if leaf.type == BOOL or isinstance(leaf.type, FT):
                self.no_union_above(leaf, ctext(e), "union-bool" if leaf.type == BOOL else "union-float")
            self.leaves[param, names] = leaf
        return self.leaves[param, names]

    def one_member(self, leaf: Leaf, what: str) -> None:
        """Of a union, one member only may be named: two share their bytes, which t does not have. The place where
        two fields of one object part ways must therefore be a struct."""
        for other in self.fields_of(leaf.param):
            tag_ = self.structs[leaf.param].tag
            for a, b in zip(leaf.order, other.order):
                if a != b:
                    if self.prog.tags[tag_].union:
                        self.refuse("union", f"{what} and another member of the same union")
                    break
                tag_ = self.prog.tags[tag_].members[a].type.name

    def no_union_above(self, leaf: Leaf, what: str, reason: str) -> None:
        """A _Bool in a union may hold a byte that was stored through another member, a value that is neither 0 nor
        1, so its type gives no range. A float there may likewise hold another member's bytes, a NaN for one."""
        tag_ = self.structs[leaf.param].tag
        for i in leaf.order:
            record = self.prog.tags[tag_]
            if record.union:
                self.refuse(reason, what)
            tag_ = record.members[i].type.name

    # -- file-scope variables
    def shared(self, name: str) -> CType:
        """Takes the file-scope variable `name` into the task; its type."""
        if name in self.prog.unreadable:
            raise self.prog.unreadable[name]
        if name in self.local_names:
            self.refuse("hidden-global", f"{name} is also a local or a parameter")
        # the library may write it, also under a second name (`timezone` and `__timezone` are one object)
        if name in self.prog.system_data:
            self.refuse("system-header", f"{name} is declared in a system header")
        ty = self.prog.data[name]
        if name not in self.statics:
            for item in self.prog.items:
                if not isinstance(item, Tok):
                    for t, u in zip(item, item[1:]):
                        if t.text in ALIASES and u.text == "(" and not getattr(t, "system", False):
                            self.refuse("attribute", f"{t.text}: an object of the file has two names")
            record = self.prog.tags.get(ty.name) if ty.kind == "struct" else None
            if record is not None and record.union:
                self.refuse("union", name)
            self.statics[name] = Var(name, None, "struct")
            self.structs[name] = Struct(True, ty.name if ty.kind == "struct" else None, ty.const)
        return ty

    def scalar(self, name: str) -> Leaf:
        """The value of a file-scope integer."""
        ty = self.shared(name)
        if (name, ()) not in self.leaves:
            self.leaves[name, ()] = Leaf(name, (), (), self.itype(ty, name), ty.const)
        return self.leaves[name, ()]

    def spelled(self, x: Leaf) -> str:
        if x.param in self.statics:
            return ".".join((x.param,) + x.names)
        return x.param + ("->" if self.structs[x.param].pointer else ".") + ".".join(x.names)

    def collect(self, body, contract) -> None:
        """Every field the body or the contract names, or a callee reads through a struct passed to it, and which of
        them the body or a callee stores to."""
        def visit(x, code=True):
            if isinstance(x, E):
                if x.k == "call" and code:
                    self.through_call(x)
                if x.k == "member":
                    self.leaf(x)
                    return
                if x.k in ("sizeof", "sep"):
                    return
                if x.k == "var" and x.a[0] in self.prog.data and x.a[0] not in self.local_names:
                    self.scalar(x.a[0])
                    return
                if x.k in ("assign", "incr") and (x.a[1].k == "member" or x.a[1].k == "var"
                                                  and x.a[1].a[0] in self.prog.data
                                                  and x.a[1].a[0] not in self.local_names):
                    leaf = self.leaf(x.a[1]) if x.a[1].k == "member" else self.scalar(x.a[1].a[0])
                    if leaf.const:
                        self.refuse("const-write", ctext(x.a[1]))
                    leaf.written = True
                    if x.k == "assign":
                        visit(x.a[2], code)
                    return
                for y in x.a:
                    visit(y, code)
            elif isinstance(x, (list, tuple)):
                for y in x:
                    visit(y, code)
            elif isinstance(x, LoopAnnot):
                visit(x.invariants, False)           # a call in a contract is of a logic function
                visit(x.variant, False)
        visit(body)
        if contract:
            visit(contract.requires + contract.ensures, False)
            for b in contract.behaviors:
                visit(b.assumes + b.requires + b.ensures, False)
        self.line = 0

    def through_call(self, e: E) -> None:
        """What a callee reads or writes is read or written here too: the file-scope variables it uses, and the
        fields it reaches through a struct parameter passed on to it."""
        name, _, args = e.a
        passed = [(i, x.a[0]) for i, x in enumerate(args)
                  if x.k == "var" and x.a[0] in self.structs and x.a[0] not in self.statics]
        if not (passed or self.prog.data) or not self.may_call(name):
            return
        self.line = e.line or self.line
        callee = self.summary(name)
        for g in callee.statics:
            self.shared(g)
            for names, written in callee.fields[g]:
                if names:
                    at = E("var", (g,), e.line)
                    for member in names:
                        at = E("member", (at, member, False), e.line)
                    leaf = self.leaf(at)
                else:
                    leaf = self.scalar(g)
                leaf.written = leaf.written or written
        for i, mine in passed:
            if i >= len(callee.params):
                continue                             # the call itself is refused
            theirs, _, struct = callee.params[i]
            if struct is None or not (struct.pointer and self.structs[mine].pointer) \
                    or struct.tag != self.structs[mine].tag:
                continue
            for names, written in callee.fields.get(theirs, []):
                at = E("member", (E("var", (mine,), e.line), names[0], True), e.line)
                for member in names[1:]:
                    at = E("member", (at, member, False), e.line)
                leaf = self.leaf(at)
                if written:
                    if leaf.const:
                        self.refuse("const-write", f"{name} writes {ctext(at)}")
                    leaf.written = True

    # -- calls
    def may_call(self, name: str) -> bool:
        """Whether a call of `name` can be translated from a body in the file: no recursion, and it returns."""
        return name != self.fname and name not in self.unit.stack and self.prog.has_body(name) \
            and not self.prog._never_returns(name)

    def summary(self, name: str) -> Callee:
        """The callee, translated once. Whatever would refuse it as a function of its own refuses the call, with its
        reason and place."""
        if name not in self.unit.done:
            self.unit.stack.append(self.fname)
            try:
                if any(d.system for d in self.prog.found[name]):
                    raise Refused("system-header", f"{name} is declared in a system header")
                machine = type(self)(self.prog.callee(name), self.unit)        # the same form as the caller
                if machine.func.contract is None:
                    self.refuse("callee-contract", name)
                machine.linkage()
                self.unit.done[name] = machine.run()
                self.unit.notes += [n for n in machine.notes
                                    if n.startswith(("implementation-defined", "dropped at calls", "external linkage",
                                                     "floating point"))]
            except Refused as r:
                if r.reason == "callee-contract" and r.detail == name:
                    raise
                raise Refused("callee", f"{name}: {r.reason}: {r.detail}", r.where) from None
            finally:
                self.unit.stack.pop()
        return self.unit.done[name]

    def linkage(self) -> None:
        """The body in the file is the one a call runs. Static or not, the compiler must not know the name; and the
        definition is a `static` one or an ordinary external one, for an inline definition with external linkage need
        not be what runs. weak, alias and gnu_inline are refused as attributes."""
        storage = frozenset().union(*(d.storage for d in self.prog.declarations))
        name = self.fname
        if "static" not in storage and "inline" in storage:
            self.refuse("inline", f"{name} is inline and not static, so another body may run")
        # a reserved name is the implementation's: clang also replaces __strdup, __strndup and operator new's symbols
        if name in UNREPORTED_NAMES or name.startswith("__") or re.match(r"_[A-Z]", name):
            self.refuse("builtin-name", f"the compiler may replace {name}")
        known = self.unit.builtin(name)
        if known is None:
            self.refuse("builtin-name", f"the compiler cannot be asked whether it knows {name}")
        if known:
            self.refuse("builtin-name", f"the compiler knows {name} and may not run its body")
        if "static" not in storage:
            self.note(f"external linkage: the body of {name} in this file is taken to be the one that runs")

    def invoke(self, e: E, out: list, whole: bool):
        """A call, as calls of the callee's methods on the values before it and then the writes: (value, type), both
        None for a void function. `whole` is true where the call may write: alone, or a whole right side."""
        name, _, args = e.a
        self.line = e.line or self.line
        if name == self.fname or name in self.unit.stack:
            self.refuse("recursion", name)
        if self.lookup(name) is not None or not self.may_call(name):
            self.refuse("call", name)
        if self.conditional:
            self.refuse("call-position", f"{name} is not always evaluated here, or is in a loop condition")
        callee = self.summary(name)
        if not whole and callee.written():
            self.refuse("call-position", f"{name} writes, so it stands alone or is a whole right side")
        if not any(d.item < self.at and (d.parts[1] is not None or not args) for d in self.prog.found[name]):
            self.refuse("call", f"{name} is not declared with its parameters before the call")
        if len(args) != len(callee.params):
            self.refuse("call", f"{name} takes {len(callee.params)} arguments")
        values, passed = {}, {}
        for (theirs, var, struct), x in zip(callee.params, args):
            if var.kind == "local":
                v, t = self.value(x, out)
                values[theirs] = self.convert(v, t, var.type, x)
            else:
                passed[theirs] = self.object_argument(name, var, struct, callee.ctypes[theirs], x)
        passed.update((g, g) for g in callee.statics)
        self.check_objects(name, callee, args, passed)

        call_args = []
        for theirs, member_names in callee.inputs:
            if member_names is not None:
                call_args.append(self.read(self.leaves[passed[theirs], member_names].var))
            elif theirs in passed:
                call_args.append(V(self.params[passed[theirs]].name))       # an array
            else:
                call_args.append(values[theirs])
        temps = []
        for method, type_ in zip(callee.methods, callee.types):
            temps.append(self.fresh(method))
            out.append(declare(temps[-1], type_, {"call": {"fun": method, "args": call_args}}))
            self.site("callee-requires", e, method)
        result = None
        for temp, (kind, theirs, member_names) in zip(temps, callee.outputs):
            if kind == "value":
                result = V(temp)
                continue
            var = self.params[passed[theirs]] if kind == "out" else self.leaves[passed[theirs], member_names].var
            out.append(assign(var.name, V(temp)))
            self.da.add(var.name)
            self.writes.add(var.name)
        return result, callee.ret

    def object_argument(self, name: str, var: Var, struct: Struct, pointed: CType, x: E) -> str:
        """The caller's parameter passed to a pointer parameter: whole, and pointing to the same C type, by name, apart
        from const. Writing a long through a long long * is undefined though the two look alike."""
        mine = self.params.get(x.a[0]) if x.k == "var" else None
        same = mine is not None and self.lookup(x.a[0]) is mine and mine.kind == var.kind
        if same and var.kind == "struct":
            have = self.structs[x.a[0]]
            same = struct.pointer and have.pointer and have.tag == struct.tag
        elif same:
            same = c_type(pointed.elem) == c_type(self.ctypes[x.a[0]].elem)
        if not same:
            self.refuse("argument", f"{ctext(x)} is not a pointer parameter of this function that {name} can take")
        return x.a[0]

    def check_objects(self, name: str, callee: Callee, args: list, passed: dict) -> None:
        """An object the callee writes is passed once and no argument reads it; and the validity and separation the
        callee requires follow from this function's requires."""
        objects = list(passed.values())
        for theirs in sorted(callee.written() - set(callee.statics)):
            mine = passed[theirs]
            if objects.count(mine) > 1:
                self.refuse("aliased-argument", f"{name} writes {theirs} and is passed {mine} twice")
            if any(names_object(x, mine) for x in args):
                self.refuse("aliased-argument", f"{name} writes {theirs} and is passed a value read from {mine}")

        def single(extent):
            return extent in (None, 0)
        for theirs, (kind, extent) in callee.valid.items():
            mine = passed[theirs]
            have = self.valid.get(mine)
            follows = have is not None and (kind == "valid_read" or have[0] == "valid")
            if follows and single(extent):
                follows = single(have[1])
            elif follows:                       # an array: its length must be this function's, by name and unchanged
                at = next(i for i, p in enumerate(callee.params) if p[0] == extent)
                length, their_type = args[at], callee.params[at][1].type
                follows = length.k == "var" and length.a[0] == have[1] \
                    and self.lookup(have[1]) is self.params.get(have[1]) \
                    and low(their_type) <= low(self.params[have[1]].type) \
                    and high(their_type) >= high(self.params[have[1]].type)
            if not follows:
                self.refuse("validity", f"{name} requires \\{kind} of {theirs}, which the requires on {mine} "
                                        "does not give")

        def covers(mine, extent):
            need = self.valid.get(mine, (None, None))[1]
            return extent == need or single(extent) and single(need)
        for (a, _), (b, _) in sorted(callee.apart, key=repr):
            first, second = passed.get(a, a), passed.get(b, b)         # `&g` is the same object for both
            if not any(p == first and q == second and covers(p, x) and covers(q, y)
                       for (p, x), (q, y) in self.apart):
                self.refuse("separation-missing", f"{name} requires \\separated({a}, {b}), which needs "
                                                  f"\\separated({first}, {second})")

    def fields_of(self, param: str) -> list:
        return sorted((x for x in self.leaves.values() if x.param == param), key=lambda x: x.order)

    def under(self, e: E) -> list:
        """The fields a `modifies` location `p->a` covers: the field itself, or all those of an embedded struct."""
        param, names, *_ = self.place(e)
        return [x for x in self.fields_of(param) if x.names[:len(names)] == names]

    def pointer(self, e: E):
        """(shape, t term) when e is a pointer field or a cast null pointer constant (shape None), else None."""
        if e.k == "member":
            leaf = self.leaf(e)
            if isinstance(leaf.type, Ptr):
                return leaf.type.shape, self.read(leaf.var)
        if e.k == "cast" and e.a[0].kind == "ptr" and is_null(e):    # `0u` is a cast too, to unsigned
            return None, I(0)
        return None

    def pointer_side(self, found, e: E):
        """The other side of a pointer comparison or copy: a pointer, or the constant 0."""
        if found:
            return found
        if is_null(e):
            return None, I(0)
        self.refuse("address-of" if e.k == "un" and e.a[0] == "&" else "pointer-value", ctext(e))

    def size_of(self, e: E):
        ty, x = e.a
        if ty is not None:
            return POINTER_BYTES if ty.kind == "ptr" else max(1, self.itype(ty, "sizeof").bits // 8)
        count = 1
        if x.k == "var" and self.lookup(x.a[0]) is None and self.prog.globals.get(x.a[0]):
            t, values = self.constant(x.a[0])
            count = len(values) if isinstance(values, list) else 1
        elif x.k == "var" and self.lookup(x.a[0]) is not None and self.lookup(x.a[0]).kind == "local":
            t = self.lookup(x.a[0]).type
        elif x.k == "index" or x.k == "un" and x.a[0] == "*":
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
        if name in self.prog.poison:
            raise self.prog.poison[name]
        if name in self.prog.enum_values:
            return INT, self.prog.enum_values[name]
        entry = self.prog.globals.get(name)
        if isinstance(entry, str):
            self.refuse(entry, name)
        if entry is None:
            self.refuse("global" if name in self.prog.globals else "unknown-name", name)
        if self.prog.weakened(name):
            self.refuse("attribute", f"weak: another definition of {name} may be the one linked")
        ctype, array, size, init = entry
        t = self.itype(ctype, name)
        if isinstance(t, FT):
            if array:
                self.refuse("float-array", name)
            sign, x = 1, init
            while x.k == "un" and x.a[0] in ("-", "+"):
                sign, x = sign * (-1 if x.a[0] == "-" else 1), x.a[1]
            if x.k == "float":
                return t, rounded(t, sign * self.literal(x)[0])
            return t, rounded(t, self.const_value(init)[0])        # an integer is negated in its own type

        def value(x):
            return self.narrowed(*self.const_value(x), t)
        if not array:
            return t, value(init)
        values = [value(x) for x in init]
        if size is not None:
            n = self.const_value(size)[0]
            if not len(values) <= n <= 1000:
                self.refuse("global-initializer", f"{name}[{n}]")
            values += [0] * (n - len(values))
        return t, values

    def narrowed(self, v: int, src: IT, dst: IT) -> int:
        """The constant v of type src converted to dst, with the note the same conversion has in code."""
        out = convert_expr(I(v), src, dst)["int"]
        if dst.signed and dst != BOOL and out != v:
            self.note(NARROWED)
        return out

    def const_value(self, e: E):
        return constant_value(e, lambda: self.refuse("global-initializer", ctext(e)), self.prog.enum_named)

    # -- obligations
    def call(self, kind: str, t: IT, args: list, e: E, out: list):
        """A temporary holding the result of the method for operation `kind` in type t, called before the statement
        that needs it. The method's requires is the operation's defined case."""
        key = f"{tag(t)}_{kind}"
        if key not in self.methods:
            name = key if key not in self.cnames and key not in self.taken else self.fresh(key)
            self.taken.add(name)
            a, b = V("a"), V("b")
            if kind == "neg":
                pure = op("neg", a)
                requires = [in_range(pure, t)]
            elif kind in ("add", "sub", "mul"):
                pure = op({"add": "+", "sub": "-", "mul": "*"}[kind], a, b)
                requires = [in_range(pure, t)]
            elif kind == "shl":                      # b is the power of two: a signed left shift (ISO C 6.5.7)
                pure = op("*", a, b)
                requires = [op(">=", a, I(0)), in_range(pure, t)]
            elif t.signed:
                quotient = trunc_quotient(a, b)
                pure = quotient if kind == "div" else trunc_remainder(a, b)
                requires = [op("!=", b, I(0)), in_range(quotient, t)]
            else:
                pure = op("div" if kind == "div" else "mod", a, b)
                requires = [op("!=", b, I(0))]
            self.methods[key] = {
                "name": name, "params": [{"name": p, "type": "int"} for p in ("a", "b")[:len(args)]],
                "returns": [{"name": "z", "type": "int"}], "requires": requires,
                "ensures": [op("==", V("z"), pure)], "body": [assign("z", pure)]}
        method = self.methods[key]
        temp = self.fresh(key)
        out.append(declare(temp, "int", {"call": {"fun": method["name"], "args": args}}))
        self.pure[temp] = self.substitute(method["ensures"][0]["args"][1],
                                          {p["name"]: self.expand(x) for p, x in zip(method["params"], args)})
        self.site({"div": "division", "rem": "division", "shl": "signed-shift"}.get(kind, "signed-overflow"), e,
                  method["name"])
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
        if isinstance(t, Ref):
            self.refuse("pointer-arithmetic", ctext(e))
        if isinstance(t, FT):                        # t owes a finite result, and a divisor that is not zero
            if o == "%":
                self.refuse("float-remainder", ctext(e))
            self.site("float-finite", e, "")
            return op("div" if o == "/" else o, a, b)
        if t.signed or o in ("/", "%"):
            return self.call(ARITH[o], t, [a, b], e, out)
        return op("mod", op(o, a, b), I(1 << t.bits))

    # -- shifts and bit operations, with a constant count or mask
    def folded(self, e: E):
        """(value, type) of an integer constant expression, else None."""
        def named(name):
            if name in self.prog.enum_values:
                return self.prog.enum_values[name], INT
            if self.lookup(name) is None and isinstance(self.prog.globals.get(name), tuple):
                if self.prog.globals[name][0].kind != "float":
                    t, v = self.constant(name)
                    return None if isinstance(v, list) else (v, t)

        def no():
            raise Refused("not-constant")
        try:
            return constant_value(e, no, named)
        except Refused:
            return None

    def integer_constant(self, e: E):
        found = self.folded(e)
        return None if found is None else found[0]

    def operand(self, e: E, out: list):
        """An operand of a shift or bit operation, a constant expression folded to its value."""
        found = self.folded(e)
        return self.value(e, out) if found is None else (I(found[0]), found[1])

    def bits(self, o: str, a, ta: IT, b, tb: IT, e: E, out: list):
        """`a o b` for <<, >>, &, | and ^ on evaluated operands: (value, type)."""
        if isinstance(ta, FT) or isinstance(tb, FT):
            self.refuse("float-bit-operation", ctext(e))
        if o in ("<<", ">>"):
            t = promote(ta)                              # the left operand alone (ISO C 6.5.7)
            if "int" not in b:
                self.refuse("shift", ctext(e))
            n = b["int"]
            if not 0 <= n < t.bits:
                self.refuse("shift-count", ctext(e))
            a = self.convert(a, ta, t, e)
            if o == "<<":
                if t.signed:
                    return self.call("shl", t, [a, I(1 << n)], e, out), t
                return op("mod", op("*", a, I(1 << n)), I(1 << t.bits)), t
            if low(ta) < 0:
                self.site("implementation-defined-shift", e, "")
                self.note("implementation-defined: a right shift of a negative value is a floor division (GCC)")
            return op("div", a, I(1 << n)), t
        t = common(ta, tb)
        a, b = self.convert(a, ta, t, e), self.convert(b, tb, t, e)
        if "int" in a:
            a, b = b, a
        if "int" not in b:
            self.refuse("bit-operation", ctext(e))
        if "int" in a:
            return I(FOLD[o](a["int"], b["int"])), t
        if "var" not in a:                               # the operation names it several times
            temp = self.fresh(f"bits_{tag(t)}")
            out.append(declare(temp, "int", a))
            self.pure[temp] = self.expand(a)
            a = V(temp)
        return combined(o, a, b["int"]), t

    # -- expressions: (t expression, C type), obligations appended to `out`
    def value(self, e: E, out: list, whole: bool = False):
        """`whole` is true when e is a whole right side, where a call that writes may stand, casts or not."""
        lit = literal_of(e)
        if lit:
            return I(lit[1]), literal_type(*lit)
        k = e.k
        if k == "bool":
            return I(int(e.a[0])), INT
        if k == "float":
            v, t = self.literal(e)
            return flit(t, v), t
        if k == "var":
            var = self.lookup(e.a[0])
            if var is not None:
                if var.kind == "struct" and not self.structs[e.a[0]].pointer:
                    self.refuse("whole-struct", f"{e.a[0]} used as a value")
                if var.kind != "local":
                    self.refuse("pointer", f"{e.a[0]} used as a value")
                return self.read(var), var.type
            if e.a[0] in self.prog.data:
                leaf = self.scalar(e.a[0])
                return self.read(leaf.var), leaf.type
            t, values = self.constant(e.a[0])
            if isinstance(values, list):
                self.refuse("pointer", f"array {e.a[0]} used as a value")
            return (flit(t, values) if isinstance(t, FT) else I(values)), t
        if k == "un":
            o, x = e.a
            if o == "!":
                return ite(self.test(e, out), I(1), I(0)), INT
            if o == "*":
                return self.element(x, I(0), e, out)
            if o == "~":
                v, t = self.operand(x, out)
                if isinstance(t, FT):
                    self.refuse("float-bit-operation", ctext(e))
                p = promote(t)
                v = self.convert(v, t, p, x)
                return op("-", I(-1 if p.signed else high(p)), v), p
            if o in ("-", "+"):
                v, t = self.value(x, out)
                if isinstance(t, FT):                 # exact, so nothing is owed
                    if o == "+":
                        return v, t
                    if v.get("op") == FLOAT_NAMES[t] and "rat" in v["args"][0]:
                        return flit(t, -Fraction(*v["args"][0]["rat"])), t
                    return op("neg", v), t
                p = promote(t)
                v = self.convert(v, t, p, x)
                if o == "+":
                    return v, p
                if p.signed:
                    return self.call("neg", p, [v], e, out), p
                return op("mod", op("-", I(0), v), I(1 << p.bits)), p
            self.refuse("address-of" if o == "&" else "operator", ctext(e))
        if k == "bin":
            o, x, y = e.a
            if o in COMPARE or o in ("&&", "||"):
                return ite(self.test(e, out), I(1), I(0)), INT
            if o not in ARITH and o not in SHIFTS_AND_BITS:
                self.refuse("operator", o)
            if self.pointer(x) or self.pointer(y):
                self.refuse("pointer-arithmetic", ctext(e))
            if o in SHIFTS_AND_BITS:
                a, ta = self.operand(x, out)
                b, tb = self.operand(y, out)
                return self.bits(o, a, ta, b, tb, e, out)
            a, ta = self.value(x, out)
            b, tb = self.value(y, out)
            t = common(ta, tb)
            return self.arithmetic(o, self.convert(a, ta, t, x), self.convert(b, tb, t, y), t, e, out), t
        if k == "ite":
            c = self.test(e.a[0], out)
            pre_a, pre_b = [], []
            self.conditional += 1
            a, ta = self.value(e.a[1], pre_a)
            b, tb = self.value(e.a[2], pre_b)
            self.conditional -= 1
            t = common(ta, tb)
            a, b = self.convert(a, ta, t, e.a[1]), self.convert(b, tb, t, e.a[2])
            if not pre_a and not pre_b:
                return ite(c, a, b), t
            temp = self.fresh(f"cond_{ttype(t) if isinstance(t, FT) else tag(t)}")
            out.append(declare(temp, ttype(t), zero_of(t)))
            out.append(if_(c, pre_a + [assign(temp, a)], pre_b + [assign(temp, b)]))
            self.pure[temp] = ite(self.expand(c), self.expand(a), self.expand(b))
            return V(temp), t
        if k == "index":
            i, _ = self.value(e.a[1], out)
            return self.element(e.a[0], i, e, out)
        if k == "cast":
            ty, x = e.a
            if ty.kind == "ptr" or x.k == "member" and self.pointer(x):
                self.refuse("pointer-cast", ctext(e))
            t = self.itype(ty, ctext(e))
            v, src = self.value(x, out, whole)
            return self.convert(v, src, t, x if isinstance(t, FT) else e), t
        if k == "sizeof":
            return I(self.size_of(e)), SIZE_T
        if k in ("assign", "incr"):
            self.refuse("assignment-in-expression", ctext(e))
        if k == "call":
            result, t = self.invoke(e, out, whole)
            if result is None:
                self.refuse("call", f"{e.a[0]} returns nothing")
            return result, t
        if k == "member":
            leaf = self.leaf(e)
            if isinstance(leaf.type, Ptr):
                self.refuse("pointer-value", ctext(e))
            return self.read(leaf.var), leaf.type
        self.refuse("expression", k)

    def element(self, base: E, index, e: E, out: list):
        """base[index] for an array parameter or a constant table; t's `at` carries the bounds obligation."""
        if base.k != "var":
            self.refuse("pointer-field-deref" if base.k == "member" else "pointer", ctext(e))
        var = self.lookup(base.a[0])
        if var is not None and var.kind == "out" and e.k == "un":
            return self.read(var), var.type
        if var is not None:
            if var.kind == "struct" and e.k == "un":
                self.refuse("whole-struct", ctext(e))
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
            self.conditional += 1
            right = self.test(e.a[2], pre)          # C evaluates this only when the left part does not decide
            self.conditional -= 1
            both = op("and" if o == "&&" else "or", left, right)
            if not pre:
                return both
            flag = self.fresh("and" if o == "&&" else "or")
            out.append(declare(flag, "bool", {"bool": o == "||"}))
            out.append(if_(left if o == "&&" else op("not", left), pre + [assign(flag, right)], []))
            self.pure[flag] = self.expand(both)
            return V(flag)
        if e.k == "bin" and e.a[0] in COMPARE:
            left, right = self.pointer(e.a[1]), self.pointer(e.a[2])
            if left or right:
                left, right = self.pointer_side(left, e.a[1]), self.pointer_side(right, e.a[2])
                if e.a[0] not in ("==", "!=") or left[0] and right[0]:
                    self.refuse("pointer-comparison", ctext(e))
                return op(e.a[0], left[1], right[1])
            a, ta = self.value(e.a[1], out)
            b, tb = self.value(e.a[2], out)
            t = common(ta, tb)
            if isinstance(t, Ref):
                if e.a[0] not in ("==", "!="):
                    self.refuse("pointer-comparison", ctext(e))
                self.unit.follows = True
            return op(e.a[0], self.convert(a, ta, t, e.a[1]), self.convert(b, tb, t, e.a[2]))
        found = self.pointer(e) if e.k == "member" else None
        if found:
            return op("!=", found[1], I(0))
        v, t = self.value(e, out)
        self.unit.follows = self.unit.follows or isinstance(t, Ref)
        return op("!=", v, zero_of(t))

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
        if lhs.k == "member":
            return self.leaf(lhs).var
        if lhs.k == "var":
            var = self.lookup(lhs.a[0])
            if var is None and lhs.a[0] in self.prog.data:
                return self.scalar(lhs.a[0]).var
            if var is None:
                self.refuse("global" if lhs.a[0] in self.prog.globals else "unknown-name", lhs.a[0])
            if var.kind == "struct" and not self.structs[lhs.a[0]].pointer:
                self.refuse("whole-struct", f"assignment to {lhs.a[0]}")
            if var.kind != "local":
                self.refuse("pointer", f"assignment to {lhs.a[0]}")
            return var
        if lhs.k == "un" and lhs.a[0] == "*" and lhs.a[1].k == "var":
            var = self.lookup(lhs.a[1].a[0])
            if var is not None and var.kind == "out":
                return var
            if var is not None and var.kind == "struct":
                self.refuse("whole-struct", ctext(lhs))
        if lhs.k == "un" and lhs.a[1].k == "member" or lhs.k == "index" and lhs.a[0].k == "member":
            self.refuse("pointer-field-deref", ctext(lhs))
        self.refuse("array-write" if lhs.k == "index" else "pointer" if lhs.k == "un" else "assignment-target",
                    ctext(lhs))

    def effect(self, e: E, out: list) -> None:
        """An assignment, compound assignment, ++ or -- as a statement."""
        self.line = e.line or self.line
        if e.k == "assign":
            o, lhs, rhs = e.a
        elif e.k == "incr":
            o, lhs, rhs = e.a[0][0] + "=", e.a[1], E("int", (1,), e.line)
        elif e.k == "call":
            self.invoke(e, out, True)
            return
        elif called(e) is not None and self.prog.has_body(called(e).a[0]):
            if e.a[0].kind == "void":                # `(void) g(x);`
                self.effect(e.a[1], out)
            else:
                self.value(e, out, True)
            return
        else:
            self.refuse("expression-statement", ctext(e))
        var = self.target(lhs)
        if e.k == "incr" and isinstance(var.type, FT):
            self.refuse("float-increment", ctext(e))
        source = rhs if o == "=" else e               # whose constant value a conversion to a float may take
        if isinstance(var.type, Ptr):
            if o != "=":
                self.refuse("pointer-arithmetic", ctext(e))
            shape, v = self.pointer_side(self.pointer(rhs), rhs)
            if shape and shape != var.type.shape:
                self.refuse("pointer-type", ctext(e))
            out.append(assign(var.name, v))
            self.writes.add(var.name)
            return
        if o == "=":
            v, t = self.value(rhs, out, True)
        else:
            o = o[:-1]
            old = self.read(var)
            if o in SHIFTS_AND_BITS:
                b, tb = self.operand(rhs, out)
                v, t = self.bits(o, old, var.type, b, tb, e, out)
            else:
                v, tr = self.value(rhs, out)
                t = common(var.type, tr)
                v = self.arithmetic(o, self.convert(old, var.type, t, lhs), self.convert(v, tr, t, rhs), t, e, out)
        out.append(assign(var.name, self.convert(v, t, var.type, source)))
        self.da.add(var.name)
        self.writes.add(var.name)

    def stmt(self, s: tuple, out: list) -> bool:
        kind = s[0]
        if kind == "block":
            return self.block(s[1], out)
        if kind == "skip":
            return False
        if kind == "assert":
            self.refuse("assert-annotation", "")
        if kind == "unreachable":
            return self.terminal(s[1], out)
        self.line = s[-1]
        if kind == "decl":
            _, ty, name, init, _ = s
            t = self.itype(ty, name)
            var = self.variable(name, t, "local")
            self.scopes[-1][name] = var            # in scope in its own initializer (ISO C 6.2.1)
            self.da.discard(var.name)
            if init is None:
                out.append(declare(var.name, ttype(t), zero_of(t)))       # never read before an assignment
            else:
                v, src = self.value(init, out, True)
                out.append(declare(var.name, ttype(t), self.convert(v, src, t, init)))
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
            ra, wa = self.branch(then, a)
            da_a, self.da = self.da, set(before)
            rb, wb = self.branch(else_, b)
            self.da = self.da if ra else da_a if rb else da_a & self.da
            if self.zero_return(a, ra, wa, b, rb, wb):
                a.append({"return": [self.result, self.zero()]})
            if self.zero_return(b, rb, wb, a, ra, wa):
                b.append({"return": [self.result, self.zero()]})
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
        if kind == "switch":
            return self.switch(s, out)
        if kind in ("break", "continue"):
            if not self.loops:
                self.refuse("exit-outside-loop", kind)
            step, depth = self.loops[-1]
            if kind == "continue" and step is not None:
                # a for loop's step runs before the next test, in the scope of the loop and not of this block
                saved, self.scopes = self.scopes, self.scopes[:depth]
                try:
                    self.effect(step, out)
                finally:
                    self.scopes = saved
            out.append({kind: True})
            return True
        if kind == "do":
            _, body, c, annot, line = s
            if own_exit(body, "break") or own_exit(body, "continue"):
                self.refuse("do-while-exit", "a break or continue in a do ... while loop is not lowered yet")
            if self.block(body, out):                 # the first iteration, then the rest as a while loop
                return True
            self.line = line
            return self.loop(c, body, None, annot, out)
        if kind == "return":
            out.append({"return": [self.result, self.result_value(s[1], out)]})
            return True
        self.refuse(kind, kind)

    def branch(self, stmts: list, out: list):
        """One branch of an if, into `out`: whether every path through it ends, and the C variables it assigns."""
        saved, self.writes = self.writes, set()
        ended = self.block(stmts, out)
        wrote = self.writes
        self.writes = saved | wrote
        return ended, wrote

    def zero_return(self, mine: list, ended: bool, wrote: set, other: list, other_ended: bool, other_wrote: set) -> bool:
        """Whether a branch that ends in a call that never returns must end with zeros. It must when it can fall off
        the end of its statements and the other branch does not fall through as well, or sets a variable this one
        does not; else the path falls through, which is sound because the path is impossible."""
        return ended and falls(mine) and (other_ended or not wrote <= other_wrote)

    def terminal(self, e: E, out: list) -> bool:
        """A call that never returns ends the path. It is a call of the method `unreachable`, whose requires is false,
        so the provers must show the path impossible. Its arguments are not translated. A call wrongly read as never
        returning cannot make a wrong proof: the obligation can only fail, and nothing after the call is relied on."""
        self.line = e.line or self.line
        key = "unreachable"
        if key not in self.methods:
            name = key if key not in self.cnames and key not in self.taken else self.fresh(key)
            self.taken.add(name)
            self.methods[key] = {
                "name": name, "params": [{"name": "a", "type": "int"}], "returns": [{"name": "z", "type": "int"}],
                "requires": [op("!=", V("a"), I(0))], "ensures": [op("==", V("z"), I(0))],
                "body": [assign("z", I(0))]}
        method = self.methods[key]
        temp = self.fresh(key)
        out.append(declare(temp, "int", {"call": {"fun": method["name"], "args": [I(0)]}}))
        self.site("unreachable", e, method["name"])
        return True

    def switch(self, s: tuple, out: list) -> bool:
        """A switch as an if chain on its controlling value, which is evaluated once and converted to its promoted
        type. A list is taken when its label matches (its `default` covers the values no label matches), and its own
        `break` at the end leaves the switch. A list that does not end its path must be the last one, since C would
        run the next list. True when every list ends its path and there is a default."""
        _, e, lists, line = s
        self.line = line
        v, t = self.value(e, out)
        if isinstance(t, FT):
            self.refuse("float-switch", ctext(e))
        pt = promote(t)
        temp = self.fresh("switch")
        out.append(declare(temp, "int", self.convert(v, t, pt, e)))
        seen, values_of, bodies, broke, default = set(), [], [], [], False
        for labels, stmts in lists:
            body = list(stmts)
            broke.append(bool(body) and body[-1][0] == "break")
            if broke[-1]:
                body = body[:-1]
            if own_exit(body, "break"):
                self.refuse("switch-break-placement", "a break of the switch is not at the end of its list")
            if any(x[0] == "decl" for x in body):
                self.refuse("switch-declaration", "a declaration in a switch list")
            values = []
            for x in labels:
                if x is None:
                    if default:
                        self.refuse("switch-default", "a second default")
                    default = True
                    continue
                try:
                    cv, ct = self.const_value(x)
                except Refused:
                    self.refuse("switch-label", f"case {ctext(x)} is not a constant")
                cv = self.narrowed(cv, ct, pt)                # the label has the controlling value's promoted type
                if cv in seen:
                    self.refuse("switch-duplicate-case", f"case {cv}")
                seen.add(cv)
                values.append(cv)
            values_of.append(values)
            bodies.append(body)
        before = set(self.da)
        outs, arms, endeds = [], [], []
        for k, body in enumerate(bodies):
            sub: list = []
            self.da = set(before)
            ended, _ = self.branch(body, sub)
            if k < len(bodies) - 1 and not (broke[k] or ended):
                self.refuse("switch-fallthrough", "a list that does not end its path runs into the next one")
            endeds.append(ended and not broke[k])
            if not ended:                                 # a list that breaks, or falls off, leaves the switch
                outs.append(set(self.da))
            arms.append(sub)
        if not default:
            outs.append(before)
        self.da = set.intersection(*outs) if outs else before
        eq = lambda vs: [op("==", V(temp), I(x)) for x in vs]          # noqa: E731
        disj = lambda xs: xs[0] if len(xs) == 1 else op("or", *xs) if xs else {"bool": False}   # noqa: E731
        every = eq([x for vs in values_of for x in vs])
        conds = []
        for k, vs in enumerate(values_of):
            c = disj(eq(vs))
            if k < len(values_of) and default and self.is_default_list(lists[k][0]):
                c = disj([c, op("not", disj(every))])
            conds.append(c)
        els: list = []
        for k in reversed(range(len(arms))):
            els = [if_(conds[k], arms[k], els)]
        out.extend(els)
        return default and all(endeds)

    def is_default_list(self, labels: list) -> bool:
        return any(x is None for x in labels)

    def loop(self, c, body, step, annot, out: list) -> bool:
        """A loop. Without a `break` or `continue` of its own, the test is t's while condition, and its obligations
        are owed before the loop and at the end of each iteration. With either, the loop is `while true` with the test
        first in its body and `if (!c) break;`: a continue skips the end of the body, so the test must come first, and
        a break leaves the loop with the state it has, so nothing after the loop may rely on the negated test."""
        line = self.line
        if annot is None or annot.variant is None:
            self.refuse("loop-variant-missing", "a loop needs an ACSL `loop variant`")
        invariants = [self.predicate(x, "invariant") for x in annot.invariants]
        if self.floating(annot.variant, "invariant"):
            self.refuse("real-arithmetic", "a float loop variant")
        variant = as_int(self.spec(annot.variant, "invariant"))
        assigns = self.loop_assigns(annot) if annot.assigns else None
        known = {v.name: v for scope in self.scopes for v in scope.values()}
        known.update((x.var.name, x.var) for x in self.leaves.values())
        outside = set(known)
        breaks = own_exit(body, "break")
        # a continue skips the end of the body, where the test's obligations are otherwise owed, so the test goes
        # first in the body, as it does for a break
        exits = breaks or own_exit(body, "continue")
        if c is None and not breaks and not _returns(body):
            self.refuse("infinite-loop", "no return or break in a loop without a condition")
        pre: list = []
        if not exits:
            self.conditional += 1
            cond = {"bool": True} if c is None else self.test(c, pre)
            self.conditional -= 1
            out.extend(pre)                              # obligations of the first test
        before = set(self.da)
        written, self.writes = self.writes, set()
        inner: list = []
        if exits:
            self.conditional += 1
            cond = {"bool": True} if c is None else self.test(c, inner)
            self.conditional -= 1
            if c is not None:
                inner.append(if_(op("not", cond), [{"break": True}], []))
            cond = {"bool": True}
        self.loops.append((step, len(self.scopes)))
        try:
            if not self.block(body, inner):
                if step is not None:
                    self.effect(step, inner)
                if pre:                                  # and of every later test
                    self.line = line
                    self.conditional += 1
                    self.test(c, inner)
                    self.conditional -= 1
        finally:
            self.loops.pop()
        if assigns is not None and (self.writes & outside) - assigns:
            self.line = line
            self.refuse("loop-assigns", ", ".join(sorted((self.writes & outside) - assigns)) + " is assigned")
        ranges = self.loop_ranges(known, self.writes, before)
        self.writes |= written
        self.da = before
        out.append({"while": {"cond": self.expand(cond), "invariants": ranges + invariants, "decreases": variant,
                              "body": inner}})
        if c is None and not breaks:
            out.append(assign(self.result, self.zero()))     # unreachable; t wants the result assigned
            return True
        return False

    def loop_ranges(self, known: dict, written: set, before: set) -> list:
        """The type range of each integer the loop assigns that was in scope before it and was assigned before it.
        Every assignment converts to the variable's type, so the range holds at every test of the loop. A variable
        that may still be unassigned at the loop gets none."""
        return [in_range(V(name), v.type) for name, v in known.items()
                if name in written and name in before and isinstance(v.type, IT) and v.kind in ("local", "out")]

    def loop_assigns(self, annot) -> set:
        """The t names a `loop assigns` clause lists."""
        names = set()
        for x in [x for clause in annot.assigns for x in clause]:
            if x.k == "member":
                names |= {leaf.var.name for leaf in self.under(x)}
                continue
            base, what = self.location(x, "loop-assigns")
            if base is None:
                continue
            var = self.lookup(base)
            if var is None and base in self.prog.data and what == "value":
                names |= {leaf.var.name for leaf in self.fields_of(base)}
                continue
            if var is None:
                self.refuse("loop-assigns", ctext(x))
            if var.kind == "struct" and what == ("target" if self.structs[base].pointer else "value"):
                names |= {leaf.var.name for leaf in self.fields_of(base)}       # `*p`, or `s`: every field
            if (var.kind, what) in (("local", "value"), ("out", "target")):
                names.add(var.name)
        return names

    def location(self, x: E, reason: str):
        """An assigns location as (base name, what of it): `value` the variable, `target` exactly what it points
        at, `part` other elements; (None, None) for `\\nothing`."""
        def zero(y):
            lit = literal_of(y)
            return lit is not None and lit[1] == 0

        def what(i):
            return "target" if zero(i) or i.k == "range" and zero(i.a[0]) and zero(i.a[1]) else "part"
        if x.k == "var":
            return (None, None) if x.a[0] == "\\nothing" else (x.a[0], "value")
        if x.k == "un" and x.a[0] == "*" and x.a[1].k == "var":
            return x.a[1].a[0], "target"
        if x.k == "index" and x.a[0].k == "var":
            return x.a[0].a[0], what(x.a[1])
        if x.k == "bin" and x.a[0] == "+" and x.a[1].k == "var" and x.a[2].k == "range":
            return x.a[1].a[0], what(x.a[2])
        self.refuse(reason, ctext(x))

    # -- results
    def pack(self, values: list):
        """The result holding these values: one int, a pair, or a one-constructor datatype. A callee keeps the list,
        for each of its methods to take its own from."""
        if self.inner:
            return {"outs": values}
        if len(self.outputs) == 1:
            return values[0]
        if len(self.outputs) == 2:
            return op("pair", *values)
        return {"ctor": {"dtype": self.datatype, "name": self.datatype, "args": values}}

    def zero(self):
        return self.pack([zero_of(t) for t in self.outputs])

    def result_value(self, x, out: list):
        values = []
        if self.ret is None:
            if x is not None:
                self.refuse("return-value", "return with a value in a void function")
        else:
            if x is None:
                self.refuse("return-value", "return without a value")
            v, t = self.value(x, out, True)
            values.append(self.convert(v, t, self.ret, x))
        for var in self.results:                       # out-pointers and stored fields, in declaration order
            if var.name not in self.da:
                self.refuse("out-pointer-not-written", var.name)
            values.append(V(var.name))
        return self.pack(values)

    # -- contract
    def spec(self, e: E, mode: str, bound: dict | None = None, old: bool = False):
        """An ACSL expression over mathematical integers. mode: requires | ensures | invariant."""
        bound = bound or {}

        def go(x, o=old):
            return self.spec(x, mode, bound, o)
        self.line = e.line or self.line
        lit = literal_of(e)
        if lit:
            return I(lit[1])
        k, a = e.k, e.a
        if k == "bool":
            word = "true" if a[0] else "false"
            if word in self.prog.poison:              # the file gives the word a value of its own
                raise self.prog.poison[word]
            # an ordinary name before C23, so a parameter or a local of that name is what it means (C11 6.2.1p4); the
            # contract may stand on a prototype, whose parameters have names of their own
            if word in self.local_names or any(word == p for d in self.prog.declarations for _, p in d.params or []):
                self.refuse("contract-names", f"{word} is a constant here and a variable of the function")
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
            if name in self.prog.data:
                self.shared(name)
                if (name, ()) not in self.leaves:
                    self.refuse("global", f"{name} in a contract")
                return self.field_term(self.leaves[name, ()], mode, old)
            t, value = self.constant(name)
            if isinstance(value, list):
                self.refuse("pointer", f"array {name} in a contract")
            return flit(t, value) if isinstance(t, FT) else I(value)
        if k == "float":
            self.refuse("real-arithmetic", f"the decimal {a[0]} stands only beside a float in a comparison or a cast")
        if k == "finite":
            x = a[0]
            while x.k in ("old", "at"):
                x = x.a[0]
            if not self.ftype(a[0], mode, bound, old) or x.k not in ("var", "member", "result", "un") \
                    or x.k == "un" and x.a[0] != "*":
                self.refuse("real-arithmetic", f"{ctext(e)}: \\is_finite of a float variable only")
            go(a[0])
            return {"bool": True}                         # every float of t is finite
        if k == "result":
            if mode != "ensures" or old or self.ret is None:
                self.refuse("contract-result", "\\result")
            return self.output(0)
        if k == "member":
            leaf = self.leaf(e)
            if isinstance(leaf.type, Ptr):
                self.refuse("pointer-value", ctext(e))
            return self.field_term(leaf, mode, old)
        if k == "un" and a[0] == "*":
            if a[1].k == "var" and a[1].a[0] not in bound:
                var = self.lookup(a[1].a[0]) if mode == "invariant" else self.params.get(a[1].a[0])
                if var is not None and var.kind == "struct":
                    self.refuse("whole-struct", ctext(e))
                if var is not None and var.kind == "out":
                    if old or mode == "requires":
                        self.refuse("contract-old-out", f"*{a[1].a[0]} before it is written")
                    if mode == "invariant":
                        return V(var.name)
                    return self.output(self.index[var.name])
            return self.spec_at(a[1], I(0), mode, old)
        if k == "un":
            if self.floating(a[1], mode, bound, old):
                self.refuse("real-arithmetic", ctext(e))
            if a[0] == "!":
                return op("not", as_bool(go(a[1])))
            if a[0] in ("-", "+"):
                x = as_int(go(a[1]))
                return x if a[0] == "+" else op("neg", x)
            if a[0] == "~":                               # over unbounded integers
                return op("-", I(-1), self.bit_operand(go(a[1]), e))
            self.refuse("contract-expression", a[0])
        if k == "bin":
            o = a[0]
            left, right = self.spec_pointer(a[1], mode, old), self.spec_pointer(a[2], mode, old)
            if left or right:
                if o not in ("==", "!="):
                    self.refuse("pointer-comparison", ctext(e))
                left, right = self.pointer_side(left, a[1]), self.pointer_side(right, a[2])
                if left[0] and right[0] and left[0] != right[0]:
                    self.refuse("pointer-type", ctext(e))
                return op(o, left[1], right[1])
            if self.floating(a[1], mode, bound, old) or self.floating(a[2], mode, bound, old):
                if o not in COMPARE:
                    self.refuse("real-arithmetic", ctext(e))
                return self.float_compare(o, a[1], a[2], mode, bound, old)
            x, y = go(a[1]), go(a[2])
            logic = {"&&": "and", "||": "or", "==>": "implies", "<==>": "=="}
            if o in logic:
                return op(logic[o], as_bool(x), as_bool(y))
            if o in SHIFTS_AND_BITS:
                x, y = self.bit_operand(x, e), self.bit_operand(y, e)
            x, y = as_int(x), as_int(y)
            if o in ("+", "-", "*") or o in COMPARE:
                return op(o, x, y)
            if o == "/":
                return trunc_quotient(x, y)
            if o == "%":
                return trunc_remainder(x, y)
            if o in SHIFTS_AND_BITS:
                # ACSL's operators are over unbounded two's complement integers: a shift by n is a product with
                # 2^n or a floor division by it
                c, d = constant_term(x), constant_term(y)
                if o in ("<<", ">>"):
                    if d is None or not 0 <= d <= 64:
                        self.refuse("shift", ctext(e))
                    return op("*" if o == "<<" else "div", x, I(1 << d))
                if d is None:
                    x, c, d = y, d, c
                if d is None:
                    self.refuse("bit-operation", ctext(e))
                return combined(o, x, d) if c is None else I(FOLD[o](c, d))
            self.refuse("contract-expression", o)
        if k == "chain":
            ops, xs = a
            if any(self.floating(x, mode, bound, old) for x in xs):
                return op("and", *[self.float_compare(o, p, q, mode, bound, old)
                                   for o, p, q in zip(ops, xs, xs[1:])])
            parts = [as_int(go(x)) for x in xs]
            return op("and", *[op(o, p, q) for o, p, q in zip(ops, parts, parts[1:])])
        if k == "ite":
            if self.floating(a[0], mode, bound, old) \
                    or self.ftype(a[1], mode, bound, old) != self.ftype(a[2], mode, bound, old) \
                    or any(self.floating(x, mode, bound, old) and not self.ftype(x, mode, bound, old) for x in a[1:]):
                self.refuse("real-arithmetic", ctext(e))
            c, x, y = as_bool(go(a[0])), go(a[1]), go(a[2])
            if is_bool(x) != is_bool(y):
                x, y = as_int(x), as_int(y)
            return ite(c, x, y)
        if k == "old":
            return go(a[0], True)
        if k == "at":
            if a[1] not in ("Here", "Pre", "Old"):
                self.refuse("logic-label", a[1])
            return go(a[0], a[1] != "Here")          # of nested labels the innermost decides
        if k == "index":
            return self.spec_at(a[0], as_int(go(a[1])), mode, old, bound)
        if k == "cast":
            t = None if a[0].kind == "integer" else self.itype(a[0], "cast")
            if isinstance(t, FT):
                return self.float_cast(t, a[1], mode, bound, old)
            if self.floating(a[1], mode, bound, old):
                self.refuse("float-to-int", ctext(e))
            return as_int(go(a[1])) if t is None else convert_expr(as_int(go(a[1])), None, t)
        if k == "quant":
            return self.quantifier(e, mode, bound, old)
        if k == "call":
            return go(self.logic(e))
        self.refuse("contract-expression", k)

    # -- floats in a contract, which ACSL reads as real numbers
    def ftype(self, e: E, mode: str, bound=(), old: bool = False):
        """The size of a contract term that is a float, else None. A float there is a variable, a field, a result, a
        constant or a cast, never an operation on floats."""
        k, a = e.k, e.a
        t = None
        if k == "var" and a[0] not in bound:
            var = self.lookup(a[0]) if mode == "invariant" and not old else self.params.get(a[0])
            entry = self.prog.globals.get(a[0])
            if var is not None:
                t = var.type
            elif (a[0], ()) in self.leaves:
                t = self.leaves[a[0], ()].type
            elif isinstance(entry, tuple) and entry[0].kind == "float":
                t = self.itype(entry[0], a[0])
            elif a[0] in self.prog.data:
                self.shared(a[0])                      # not collected: refused for its own reason
        elif k == "member":
            t = self.leaf(e).type
        elif k == "result" and mode == "ensures":
            t = self.ret
        elif k == "un" and a[0] == "*" and a[1].k == "var" and a[1].a[0] not in bound:
            var = self.lookup(a[1].a[0]) if mode == "invariant" else self.params.get(a[1].a[0])
            t = var.type if var is not None and var.kind == "out" else None
        elif k == "cast" and a[0].kind == "float":
            t = self.itype(a[0], "cast")
        elif k == "old":
            return self.ftype(a[0], mode, bound, True)
        elif k == "at":
            return self.ftype(a[0], mode, bound, a[1] != "Here")
        elif k == "ite":
            t = self.ftype(a[1], mode, bound, old) or self.ftype(a[2], mode, bound, old)
        return t if isinstance(t, FT) else None

    def floating(self, e: E, mode: str, bound=(), old: bool = False) -> bool:
        """Whether a contract term is a float or a decimal, signed or not."""
        while e.k == "un" and e.a[0] in ("-", "+"):
            e = e.a[1]
        return e.k == "float" or self.ftype(e, mode, bound, old) is not None

    def real_constant(self, e: E, mode: str, bound, old: bool):
        """The exact real a contract constant stands for, a decimal or an integer constant; else None."""
        if e.k == "un" and e.a[0] in ("-", "+"):
            value = self.real_constant(e.a[1], mode, bound, old)
            return None if value is None else -value if e.a[0] == "-" else value
        if e.k == "float":
            value, suffix = float_value(e.a[0])
            if suffix == "l" or suffix == "f" and rounded(F32, value) != value \
                    or suffix == "d" and rounded(F64, value) != value:
                self.refuse("inexact-constant", e.a[0])
            return value
        value = constant_term(as_int(self.spec(e, mode, bound, old)))
        return None if value is None else Fraction(value)

    def exact(self, t: FT, e: E, mode: str, bound, old: bool):
        """The constant e as a float of size t, which must hold exactly its value."""
        value = self.real_constant(e, mode, bound, old)
        if value is None:
            self.refuse("int-to-float", ctext(e))
        if rounded(t, value) != value:
            self.refuse("inexact-constant", f"{ctext(e)} is no {FLOAT_NAMES[t]}")
        return flit(t, value)

    def float_compare(self, o: str, x: E, y: E, mode: str, bound, old: bool):
        """A comparison in a contract with a float on a side. The reals compared are the floats' own values, so the
        narrower one is widened, which is exact."""
        sizes = [self.ftype(z, mode, bound, old) for z in (x, y)]
        if not any(sizes):
            self.refuse("real-arithmetic", f"{ctext(x)} {o} {ctext(y)} compares no float")
        t = F64 if F64 in sizes else F32
        terms = []
        for z, size in zip((x, y), sizes):
            if size is None:
                terms.append(self.exact(t, z, mode, bound, old))
            else:
                term = self.spec(z, mode, bound, old)
                terms.append(term if size == t else op("float", term))
        return op(o, *terms)

    def float_cast(self, t: FT, x: E, mode: str, bound, old: bool):
        """`(double)x` or `(float)x` in a contract: x rounded once. x is a float, a constant, or one operation on
        floats of that size and exact constants, which is what t's own operation computes."""
        size = self.ftype(x, mode, bound, old)
        if size is not None:
            term = self.spec(x, mode, bound, old)
            return term if size == t else op(FLOAT_NAMES[t], term)
        operands = list(x.a[1:]) if x.k == "bin" and x.a[0] in ("+", "-", "*", "/") or x.k == "un" and x.a[0] == "-" \
            else []
        sizes = [self.ftype(y, mode, bound, old) for y in operands]
        if not any(sizes):
            value = self.real_constant(x, mode, bound, old)
            if value is None:
                self.refuse("int-to-float", ctext(x))
            return flit(t, rounded(t, value))
        if any(s not in (None, t) for s in sizes):
            self.refuse("real-arithmetic", f"{ctext(x)} is not an operation in the size of its cast")
        terms = [self.exact(t, y, mode, bound, old) if s is None else self.spec(y, mode, bound, old)
                 for y, s in zip(operands, sizes)]
        if x.k == "un":
            return op("neg", *terms)
        return op("div" if x.a[0] == "/" else x.a[0], *terms)

    def predicate(self, x: E, mode: str):
        """A clause, or a part of one, that is a predicate: a float by itself is none."""
        if self.floating(x, mode):
            self.refuse("real-arithmetic", f"{ctext(x)} is a float, not a predicate")
        return as_bool(self.spec(x, mode))

    def not_finite(self, params: list, plain: list, pre: list) -> None:
        """A float of t is finite, and one of C may be a NaN or an infinity. So each float that comes from outside must
        be shown finite by the requires: `\\is_finite(x)`, or both ends of a range with finite constants."""
        below, above = set(), set()

        def constant(y):
            return "rat" in y["args"][0] or constant(y["args"][0]) if y.get("op") in ("float", "float32") else False

        def name(y):
            return name(y["args"][0]) if y.get("op") == "float" else y.get("var")

        def visit(x):
            o = x.get("op")
            if o == "and":
                for y in x["args"]:
                    visit(y)
            elif o in ("<", "<=", ">", ">=", "=="):
                a, b = x["args"]
                for v, c, less in ((a, b, o in ("<", "<=")), (b, a, o in (">", ">="))):
                    if name(v) and constant(c):
                        (above if less or o == "==" else below).add(name(v))
                        if o == "==":
                            below.add(name(v))
        for x, term in zip(plain, pre):
            visit(term)
            if x.k == "finite":
                v = name(self.spec(x.a[0], "requires"))
                below.add(v)
                above.add(v)
        for p in params:
            if p["type"] in ("float", "float32") and p["name"] not in below & above:
                self.refuse("float-may-be-nan", f"the requires does not show {p['name']} finite")

    def bit_operand(self, x, e: E):
        """A term under a bit operator. A truth value there is most often a missing bracket, `x & 1 == 1`, which ACSL
        groups as C does and Frama-C rejects."""
        if is_bool(x):
            self.refuse("contract-expression", f"a truth value under a bit operator: {ctext(e)}")
        return x

    def field_term(self, leaf: Leaf, mode: str, old: bool):
        """A field in a contract: its value now in an invariant; at exit in an ensures, when it is stored through a
        pointer; otherwise the value at entry (a by-value struct is a parameter, so an ensures names that)."""
        if mode == "invariant" and not old:
            return V(leaf.var.name)
        if mode == "ensures" and not old and leaf.written and self.structs[leaf.param].pointer:
            return self.output(self.index[leaf.var.name])
        return V(leaf.entry.name)

    def spec_pointer(self, e: E, mode: str, old: bool):
        """(shape, term) when a contract expression is a pointer field, at entry or now; else None."""
        if e.k == "old":
            return self.spec_pointer(e.a[0], mode, True)
        if e.k == "at" and e.a[1] in ("Here", "Pre", "Old"):
            return self.spec_pointer(e.a[0], mode, e.a[1] != "Here")
        if e.k == "member":
            leaf = self.leaf(e)
            if isinstance(leaf.type, Ptr):
                return leaf.type.shape, self.field_term(leaf, mode, old)
        return None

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
            left, right = guard.a[1], guard.a[2]
            if left.k == right.k == "bin" and ctext(left.a[2]) == ctext(right.a[1]):
                guard = E("chain", ((left.a[0], right.a[0]), (left.a[1], left.a[2], right.a[2])), e.line)
        if guard.k != "chain" or len(guard.a[0]) != 2 or not set(guard.a[0]) <= {"<", "<="} \
                or guard.a[1][1].k != "var" or guard.a[1][1].a[0] != name:
            self.refuse("quantifier", f"expected lo <= {name} < hi {join} ...")
        (first, second), (lo, _, hi) = guard.a
        if name in free_vars([lo, hi]):
            self.refuse("quantifier", f"a bound of {name} mentions {name}")
        lo, hi = (as_int(self.spec(x, mode, bound, old)) for x in (lo, hi))
        lo = op("+", lo, I(1)) if first == "<" else lo
        hi = op("+", hi, I(1)) if second == "<=" else hi
        var = self.keep(name)
        return {kind: {"var": var, "lo": lo, "hi": hi,
                       "body": as_bool(self.spec(inner, mode, {**bound, name: var}, old))}}

    def logic(self, e: E) -> E:
        """A predicate or logic function over integers that is not recursive, expanded at its use."""
        name, labels, args = e.a
        d = self.prog.logic.get((name, "v" * len(args)))
        if d is None or d.body is None or d.labels or labels or d.result.kind not in ("integer", "boolean") \
                or any(t.kind != "integer" for t, _ in d.params) or len(d.params) != len(args) \
                or not free_vars(d.body) <= {p for _, p in d.params}:
            self.refuse("logic-function", name)
        if any(self.floating(x, "ensures") for x in args):
            self.refuse("logic-function", f"{name} is over integers and is given a float")
        if any(p in ("true", "false") for _, p in d.params):       # its body would read the constant
            self.refuse("contract-names", f"{name} has a parameter named like a constant")
        calls = []
        walk(d.body, lambda x: calls.append(x.a[0]) if x.k == "call" else None)
        if calls:
            self.refuse("logic-function", f"{name} calls another")
        return subst(d.body, {p: x for (_, p), x in zip(d.params, args)})

    def output(self, i: int):
        if self.inner:
            return V(f"?{i}")
        r = V(self.result)
        if len(self.outputs) <= 2:
            return r if len(self.outputs) == 1 else op("fst" if i == 0 else "snd", r)
        return {"field": {"of": r, "name": self.names[i]}}

    # -- what the contract assumes about pointers
    def span(self, x: E):
        """(pointer, extent) of a \\valid or \\separated location: extent None for `p` itself, the length parameter
        of `p + (0..n-1)` or `p[0..n-1]`, 0 for `p + (0..0)`."""
        if x.k == "var":
            return x.a[0], None
        if x.k == "un" and x.a[0] == "&" and x.a[1].k == "var" and x.a[1].a[0] in self.prog.globals:
            return "&" + x.a[1].a[0], None
        if x.k == "index" and x.a[0].k == "var" and x.a[1].k == "range":
            x = E("bin", ("+", x.a[0], x.a[1]), x.line)
        shape = Translator._range_shape(None, x)
        if shape:
            return shape
        if x.k == "bin" and x.a[0] == "+" and x.a[1].k == "var" and x.a[2].k == "range" \
                and [(literal_of(y) or (None, None))[1] for y in x.a[2].a] == [0, 0]:
            return x.a[1].a[0], 0
        self.refuse("valid-shape", ctext(x))

    def assumptions(self, requires: list):
        """(pointer -> (\\valid or \\valid_read, extent), the separated pairs, the other clauses)."""
        valid, apart, plain = {}, set(), []
        for x in [y for r in requires for y in conjuncts(r)]:
            if x.k == "valid":
                name, extent = self.span(x.a[1])
                if name in valid:
                    self.refuse("valid-shape", f"{name} has two \\valid clauses")
                valid[name] = (x.a[0], extent)
            elif x.k == "sep":
                places = [self.span(y) for y in x.a]
                if len({n for n, _ in places}) != len(places):
                    self.refuse("separated-shape", "\\separated names one pointer twice")
                apart |= {(a, b) for a in places for b in places if a != b}
            else:
                plain.append(x)
        return valid, apart, plain

    def separation(self, names: list, valid: dict, apart: set) -> None:
        """Every pointer that is written must be declared apart from every other pointer parameter."""
        def covers(name, extent):
            need = valid.get(name, (None, None))[1]      # a struct nobody reads needs no \valid: one object
            return extent == need or {need, extent} == {None, 0}
        for pair in apart:
            for name, _ in pair:
                if name not in names and not name.startswith("&"):
                    self.refuse("separated-shape", f"{name} is not a pointer parameter")
        stored = {x.param for x in self.leaves.values() if x.written}
        # a pointer parameter may point at a file-scope variable: apart from it when either is written
        for p in names:
            for g in self.statics:
                if (self.params[p].kind == "out" or p in stored or g in stored) and not any(
                        a == p and b == "&" + g and covers(a, x) for (a, x), (b, _) in apart):
                    self.refuse("separation-missing", f"\\separated({p}, &{g}) is not required")
        for out in [n for n in names if self.params[n].kind == "out" or n in stored]:
            for other in names:
                if other != out and not any(a == out and b == other and covers(a, x) and covers(b, y)
                                            for (a, x), (b, y) in apart):
                    self.refuse("separation-missing", f"\\separated({out}, {other}) is not required")

    def assigns(self, contract) -> None:
        """Every out-pointer is written on every path, so each assigns clause set must list it, and every field
        the body stores to through a pointer on any path. For such a field the contract must have the clause."""
        sets = [("assigns", contract.assigns if contract else [])] \
            + [(f"behavior {b.name} assigns", b.assigns) for b in (contract.behaviors if contract else [])]
        stored = [x for x in self.leaves.values() if x.written and self.structs[x.param].pointer]
        if stored and not sets[0][1]:
            self.refuse("assigns-missing", f"{self.spelled(stored[0])} is written")
        for what, clauses in sets:
            if not clauses:
                continue
            listed, fields = set(), []
            for x in [x for clause in clauses for x in clause]:
                if x.k == "member":
                    fields += self.under(x)
                    continue
                base, part = self.location(x, "assigns")
                if base is None:
                    continue
                if base in self.prog.data and base not in self.params:
                    if part == "value":
                        fields += self.fields_of(base)
                    continue
                if base in self.structs:
                    if part == ("target" if self.structs[base].pointer else "value"):
                        fields += self.fields_of(base)
                    continue
                if base not in self.params or self.params[base].kind == "local":
                    self.refuse("assigns", f"{ctext(x)} cannot be checked")
                if part == "target":
                    listed.add(base)
            for name, var in self.params.items():
                if var.kind == "out" and name not in listed:
                    self.refuse("assigns", f"*{name} is written but {what} does not list it")
            for x in stored:
                if x not in fields:
                    self.refuse("assigns", f"{self.spelled(x)} is written but {what} does not list it")

    def field_inputs(self, p: str) -> None:
        """The t parameters for the fields of `p`, or for the value of the file-scope variable `p`."""
        for x in self.fields_of(p):
            if not x.names:
                base = self.keep(p)
            else:
                base = "_".join((p,) + x.names)
                if any(self.used(base, names) for names in (self.taken, self.cnames, self.unit.named)) \
                        or base in RESERVED:
                    base = self.fresh(base)
                else:
                    self.taken.add(base)
                    self.unit.taken.add(base)
            x.entry = x.var = Var(base, x.type, "local")
            self.da.add(base)
            self.note(f"{base} is {'the file-scope ' if p in self.statics else ''}{self.spelled(x)}")

    def roots(self) -> list:
        """(name, Var) of each parameter, then of each file-scope variable in the order declared."""
        return [*self.params.items(), *((g, self.statics[g]) for g in self.prog.data if g in self.statics)]

    # -- the whole function
    def run(self) -> Translated:
        f = self.func
        if ends(f.body) and not has_return(f.body):
            self.refuse("never-returns", self.fname)
        self.scopes = [{}]
        for ty, p in f.params:
            record = ty.elem if ty.kind == "ptr" else ty
            if record.kind == "struct":
                self.structs[p] = Struct(ty.kind == "ptr", record.name, record.const)
        self.fold = bool(self.structs)
        name = self.keep(self.fname)
        self.ret = None if f.ret.kind == "void" else self.itype(f.ret, "return type")
        contract = f.contract
        requires, ensures, behaviors = (contract.requires, contract.ensures, contract.behaviors) \
            if contract else ([], [], [])
        sets = []                                                   # complete/disjoint behaviors
        for word, payload in (contract.other if contract else []):
            if word not in ("complete behaviors", "disjoint behaviors"):
                self.refuse("contract-clause", word)
            sets.append((word, [n for n in payload if n != ","]))
        valid, apart, plain = self.assumptions(requires)
        self.valid, self.apart = valid, apart                       # what a call here may rely on
        self.ctypes = {p: ty for ty, p in f.params}
        self.local_names = {p for _, p in f.params} | declared_locals(f.body)
        if self.structs or self.prog.data:
            self.collect(f.body, contract)
            self.fold = bool(self.structs)

        ranges, pointers, self.params, self.outs = [], [], {}, []
        for ty, p in f.params:
            if p in self.structs:
                struct, fields = self.structs[p], self.fields_of(p)
                record = self.prog.tags.get(struct.tag)
                if record is not None and record.union:
                    self.refuse("union", p)
                var = Var(p, None, "struct")
                if struct.pointer:
                    stored = any(x.written for x in fields)
                    have = valid.get(p)
                    if have is not None and have[1] not in (None, 0):
                        self.refuse("valid-shape", f"{p} points to one struct")
                    if stored and (have is None or have[0] != "valid"):
                        self.refuse("pointer", f"writable pointer {p} needs \\valid({p})")
                    if fields and have is None:
                        self.refuse("pointer", f"reading {p}-> needs \\valid_read({p})")
                    pointers.append(p)
                self.field_inputs(p)
            elif ty.kind == "ptr":
                if ty.elem.kind == "enum":
                    self.refuse("enum-pointer", f"parameter {p}")
                t = self.itype(ty.elem, f"parameter {p}")
                if ty.elem.const:                       # the data is const: a read-only sequence
                    if isinstance(t, FT):
                        self.refuse("float-array", f"parameter {p}")
                    if valid.get(p, (None, None))[1] in (None, 0):
                        self.refuse("pointer", f"const pointer {p} needs \\valid_read({p} + (0..n-1))")
                    var = self.variable(p, t, "seq")
                else:
                    if valid.get(p) not in (("valid", None), ("valid", 0)):
                        self.refuse("pointer", f"writable pointer {p} needs \\valid({p})")
                    var = self.variable(p, t, "out")
                    self.outs.append(var)
                pointers.append(p)
            else:
                var = self.variable(p, self.itype(ty, f"parameter {p}"), "local")
                self.da.add(var.name)
            self.params[p] = var
            self.scopes[0][p] = var
        for g in [g for g in self.prog.data if g in self.statics]:
            self.field_inputs(g)
        if set(valid) - set(pointers):
            self.refuse("valid-shape", "\\valid of something that is not a pointer parameter")
        self.separation(pointers, valid, apart)
        # results: the return value, then each out-pointer and each field stored through a pointer, in the order
        # declared. A stored field, of a by-value struct too, gets a local copy the body changes.
        self.results, copies = [], []
        for p, var in self.roots():
            if var.kind == "out":
                self.results.append(var)
            elif var.kind == "struct":
                for x in self.fields_of(p):
                    if x.written:
                        x.var = Var(self.fresh(x.entry.name), x.type, "local")
                        copies.append(declare(x.var.name, ttype(x.type), V(x.entry.name)))
                        self.da.add(x.var.name)
                        if self.structs[p].pointer:
                            self.results.append(x.var)
        stored = [x for x in self.leaves.values() if x.written and self.structs[x.param].pointer]
        self.outputs = ([self.ret] if self.ret else []) + [v.type for v in self.results]
        if not self.outputs or len(self.outputs) > 2 and not stored:
            self.refuse("result-count", f"{len(self.outputs)} results (return value and out-pointers); one or two")
        if len(self.outputs) > 2 and not self.inner and any(isinstance(t, FT) for t in self.outputs):
            self.refuse("float-results", "three or more results with a float among them: t has no such datatype")
        self.index = {v.name: i + (self.ret is not None) for i, v in enumerate(self.results)}
        self.result = self.keep("r")
        if len(self.outputs) > 2:
            # the fields of the result are named like the parameters they come from
            entry = {x.var.name: x.entry.name for x in stored}
            self.names = ([self.keep("ret")] if self.ret else []) \
                + [entry.get(v.name, v.name) for v in self.results]
            self.datatype = self.keep("Out")
        self.assigns(contract)

        task_params = []
        for p, var in self.roots():
            if var.kind == "struct":
                for x in self.fields_of(p):
                    task_params.append({"name": x.entry.name, "type": ttype(x.type)})
                    if not isinstance(x.type, FT):
                        ranges.append(in_range(V(x.entry.name), U64 if isinstance(x.type, Ptr) else x.type))
            elif var.kind != "out":
                task_params.append({"name": var.name, "type": "seq" if var.kind == "seq" else ttype(var.type)})
                if var.kind == "local" and not isinstance(var.type, FT):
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

        pre = [self.predicate(x, "requires") for x in plain]
        self.not_finite(task_params, plain, pre)
        post, _ = self.postconditions(ensures, behaviors, sets, pre)

        self.line = 0
        body: list = []
        self.parameter_copies(body)
        for var in self.outs:
            body.append(declare(var.name, ttype(var.type), zero_of(var.type)))       # never read before a write
        body += copies
        if stored or self.structs:
            self.note("assumed: every field read holds a value of its type (a bit-field its width), and nothing but "
                      "this function writes these objects while it runs")
        self.whole_body(body)
        if self.inner:
            return self.as_callee(task_params, ranges + pre, post, body)

        types = [ttype(t) for t in self.outputs]
        type_ = types[0] if len(types) == 1 else {"pair": types} if len(types) == 2 else {"datatype": self.datatype}
        task = {"t": 1, "name": name, "params": task_params, "returns": [{"name": self.result, "type": type_}],
                "requires": ranges + pre, "ensures": [c for c, _ in post], "body": body}
        if len(self.outputs) > 2:
            task["datatypes"] = [{"name": self.datatype, "ctors": [
                {"name": self.datatype, "fields": [{"name": n, "type": t} for n, t in zip(self.names, types)]}]}]
        return self.emit(task)

    def postconditions(self, ensures: list, behaviors: list, sets: list, pre: list) -> tuple:
        """((ensures clause, what the contract wrote) for each, what each behavior assumes); the requires of the
        behaviors are added to pre."""
        clause = self.predicate
        post = [(clause(x, "ensures"), ctext(x)) for x in ensures]
        assumed = {}
        for b in behaviors:
            assumes = None
            for x in b.assumes:
                y = clause(x, "requires")
                assumes = y if assumes is None else op("and", assumes, y)
            assumed[b.name] = self.at_entry(assumes or {"bool": True})     # as an ensures reads it
            guarded = (lambda y, a: y) if assumes is None else (lambda y, a: op("implies", a, y))
            pre += [guarded(clause(x, "requires"), assumes) for x in b.requires]
            post += [(guarded(clause(x, "ensures"), assumed[b.name]), ctext(x)) for x in b.ensures]
        for word, listed in sets:
            listed = listed or list(assumed)
            if not listed or any(n not in assumed for n in listed):
                self.refuse("contract-clause", f"{word} {', '.join(listed)}")
            cases = [assumed[n] for n in listed]
            text = f"{word} {', '.join(listed)}"
            if word == "complete behaviors":
                post.append((cases[0] if len(cases) == 1 else op("or", *cases), text))
            else:
                post += [(op("not", op("and", a, b)), text) for i, a in enumerate(cases) for b in cases[i + 1:]]
        if not post and not self.inner:
            post = [({"bool": True} if isinstance(t, (FT, Ref))
                     else in_range(self.output(i), U64 if isinstance(t, Ptr) else t), "")
                    for i, t in enumerate(self.outputs)]
            self.note("no contract to prove: the task checks definedness only")
        return post, assumed

    def at_entry(self, assumes: dict) -> dict:
        """A behavior's `assumes`, which speaks of the state at entry, as a clause about the exit may hold it. Here
        every name it reads keeps its entry value already."""
        return assumes

    def parameter_copies(self, body: list) -> None:
        """A parameter the body assigns gets a local copy, for t parameters cannot be assigned."""
        written = set()
        walk_all(self.func.body, lambda x: written.add(x.a[1].a[0]) if x.k in ("assign", "incr") and x.a[1].k == "var"
                 else None)
        for p, var in self.params.items():
            if var.kind == "local" and p in written:
                copy = Var(self.fresh(var.name), var.type, "local")
                body.append(declare(copy.name, ttype(var.type), V(var.name)))
                self.scopes[0][p] = copy
                self.da.add(copy.name)

    def whole_body(self, body: list) -> None:
        f = self.func
        if not self.block(f.body, body):
            if self.ret is not None:
                self.refuse("missing-return", "a path reaches the end of the function")
            body.append({"return": [self.result, self.result_value(None, body)]})
        elif falls(body):
            # a path that ends in a call that never returns can fall off the end: it returns zeros there
            body.append({"return": [self.result, self.zero()]})
        if "return" in body[-1]:
            body[-1] = assign(*body[-1]["return"])

    def emit(self, task: dict) -> Translated:
        """The task with the methods it calls, printed, read back and checked."""
        if self.methods:
            task["methods"] = list(self.methods.values())
        self.notes += [n for n in self.unit.notes if n not in self.notes]
        text = surface.print_task(task)
        task = surface.parse(text)
        errors = tlib.check_task(task)
        if errors:
            self.line = 0
            self.refuse("ill-formed", "; ".join(map(str, errors)))
        return Translated(text, task, self.sites, self.notes)

    def as_callee(self, task_params: list, requires: list, post: list, body: list) -> Callee:
        """One method for each result: the body returning that result, and the ensures clauses that are about it and
        the inputs alone. A clause about two results says nothing at a call."""
        for clause, text in post:
            if len(results_named(clause)) > 1:
                self.note(f"dropped at calls: `ensures {text}` of {self.fname} is over two outputs")
        params, fields, inputs, outputs = [], {}, [], []
        if self.ret:
            outputs.append(("value", None, None))
        of_var = {var.name: ("out", p, None) for p, var in self.params.items() if var.kind == "out"}
        of_var.update({x.var.name: ("field", x.param, x.names) for x in self.leaves.values()})
        outputs += [of_var[var.name] for var in self.results]
        for p, var in self.roots():
            if p in self.params:
                params.append((p, var, self.structs.get(p)))
            if var.kind == "struct":
                fields[p] = [(x.names, x.written and self.structs[p].pointer) for x in self.fields_of(p)]
                inputs += [(p, x.names) for x in self.fields_of(p)]
            elif var.kind != "out":
                inputs.append((p, None))
        methods = []
        for i, (kind, p, member_names) in enumerate(outputs):
            label = "value" if kind == "value" else p if kind == "out" else self.leaves[p, member_names].entry.name
            name = self.method_name(f"{self.fname}_{label}")
            type_ = U64 if isinstance(self.outputs[i], Ptr) else self.outputs[i]
            # what the C type of the result guarantees
            ensures = [] if isinstance(type_, FT) else [in_range(V(self.result), type_)]
            ensures += [self.substitute(clause, {f"?{i}": V(self.result)})
                        for clause, _ in post if results_named(clause) <= {f"?{i}"}]
            self.methods[self.fname, i] = {
                "name": name, "params": task_params,
                "returns": [{"name": self.result, "type": ttype(self.outputs[i])}],
                "requires": requires, "ensures": ensures or [{"bool": True}], "body": pick(body, i)}
            methods.append(name)
        return Callee(params, fields, inputs, outputs, [ttype(t) for t in self.outputs], methods, self.ret, self.valid, self.apart, self.ctypes,
                      [p for p, _ in self.roots() if p in self.statics])


# ----------------------------------------------------------- the memory form --

# What a call of a function in the memory form needs: (name, type) of each parameter, the tables it takes, its method
# and the type it returns (None for void).
MemoryCallee = namedtuple("MemoryCallee", "params keys method ret")


class Memory(Machine):
    """The form over t's memory (SPEC.md "Memory (v1)"), taken when a function follows, compares, holds or returns a
    pointer to a struct. A field f of struct S is the table S_f, a map from refs, so two pointers are one object
    exactly when they are equal. Nothing else may be a second name for what a table holds (one_memory).

    Every dereference in the code owes that the object is live: S_live, never written, is 1 where `\\valid` holds and
    not 0 where `\\valid_read` does. A contract's dereference owes only what t does, a pointer that is not null.

    An integer field is read converted to its C type. In every real memory the entry is in that range already and
    the conversion changes nothing, and what is proved over all tables holds for those; nothing is assumed of an
    entry, so nothing follows about any other one."""

    def __init__(self, prog: CProgram, unit: Unit = None, knows=None, enum_ask=None):
        super().__init__(prog, unit, knows, enum_ask)
        self.taking: dict = {}                # the keys of the tables this function takes
        self.written: set = set()             # and of those it stores to
        self.loops_made: list = []            # its t loops, which keep the frame as an invariant

    def itype(self, ty: CType, what: str = "", cast: bool = False) -> IT:
        if ty.kind != "ptr":
            return super().itype(ty, what)
        if ty.elem.kind != "struct":
            self.refuse("pointer-to-pointer" if ty.elem.kind == "ptr" else "scalar-pointer", what)
        if isinstance(ty, RestrictPtr) and not cast and what != "return type":
            self.refuse("restrict", what)              # a parameter, a local or a field; a cast or a result has no effect
        record = self.prog.tags.get(ty.elem.name)
        if record is not None and record.union:
            self.refuse("union", what)
        return Ref(ty.elem.name, ty.elem.const)

    def pointer(self, e: E):
        return None                            # no opaque pointer fields here

    def spec_pointer(self, e: E, mode: str, old: bool):
        return None

    # -- tables
    def field(self, tag_: str, names: list) -> tuple:
        """(place, member, const) of the field `names` of the struct tag_. No union may lie on the way."""
        place, const = (), False
        for k, name in enumerate(names):
            m, at = self.member(tag_, name)
            cur = tag_
            for i in at:                                   # `at` passes through unnamed members
                if self.prog.tags[cur].union:
                    self.refuse("union", name)
                cur = self.prog.tags[cur].members[i].type.name
            place, const = place + at, const or m.const or m.type.const
            if k + 1 < len(names):
                if m.why or m.type.kind != "struct":
                    self.refuse(m.why or ("pointer" if m.type.kind == "ptr" else "struct"), name)
                tag_ = m.type.name
        return place, m, const

    def table_name(self, base: str) -> str:
        """A name for a table: no C name and no name of the task."""
        base = re.sub(r"[^A-Za-z0-9_]", "", base.replace("#", "anon")).lstrip("_0123456789") or "t"
        name, k = base, 0
        while any(self.used_name(name, names) for names in (self.cnames, self.unit.taken, self.unit.named)) \
                or name in RESERVED or OPERATION_METHODS.fullmatch(name.casefold()):
            k += 1
            name = f"{base}_{k}"
        self.unit.named.add(name)
        return name

    def used_name(self, name: str, names: set) -> bool:
        return name.casefold() in {x.casefold() for x in names}

    def table(self, tag_: str, names: list) -> tuple:
        """(key, t name, type of a row) of the table of a field."""
        place, m, const = self.field(tag_, names)
        key = (tag_, place)
        if key not in self.unit.tables:
            what = f"struct {tag_}: {'.'.join(names)}"
            if m.why:
                self.refuse(m.why if m.why != "array-field" else "table-field", what)
            if m.width is not None or m.type.kind == "float" or m.type.kind == "ptr" and m.type.elem.kind != "struct":
                self.refuse("table-field", what)
            if m.type.kind == "struct":
                self.refuse("whole-struct", what)
            type_ = self.itype(m.type, what)
            name = self.table_name("_".join([tag_, *names]))
            self.unit.tables[key] = (name, {"table": "ref"} if isinstance(type_, Ref) else "table", type_)
        self.taking[key] = True
        name, _, type_ = self.unit.tables[key]
        return key, name, type_

    def live_table(self, tag_: str) -> str:
        key = (tag_, ())
        if key not in self.unit.tables:
            self.unit.tables[key] = (self.table_name(f"{tag_}_live"), "table", INT)
        self.taking[key] = True
        return self.unit.tables[key][0]

    def path(self, e: E) -> tuple:
        """(pointer expression, member names) of `p->a.b` or `(*p).a`."""
        base, name, arrow = e.a
        if arrow:
            return base, [name]
        if base.k == "un" and base.a[0] == "*":
            return base.a[1], [name]
        if base.k == "member":
            pointer, names = self.path(base)
            return pointer, names + [name]
        if base.k == "var" and self.lookup(base.a[0]) is None and base.a[0] in self.prog.globals:
            self.refuse("global-with-memory", base.a[0])
        self.refuse("pointer-arithmetic" if base.k == "index" else "by-value-struct", ctext(e))

    def held(self, tag_: str) -> tuple:
        """(the structs that a struct holds by value at any depth, a member whose type is not known or None)."""
        out, todo, unknown = set(), [tag_], None
        while todo:
            record = self.prog.tags.get(todo.pop())
            for m in (record.members or []) if record else []:
                ty = m.type
                if ty.kind == "struct":
                    inner = self.prog.tags.get(ty.name)
                    if inner is None or inner.members is None or inner.bad:
                        unknown = f"struct {ty.name}"          # declared and not read: what it holds is not known
                    if ty.name not in out:
                        out.add(ty.name)
                        todo.append(ty.name)
                elif ty.kind == "opaque" and ty.name not in ("float", "long-double", "enum") \
                        and not (ty.name == "function-or-array-typedef" and ty.width != "array"):
                    unknown = m.name or "unnamed member"
        return out, unknown

    def copies(self, tag_: str, seen: tuple = ()) -> Counter:
        """How many places each struct has by value in the bytes of the struct or union tag_: a member is one place,
        an array member two, and the places inside each struct count too. The members of a union all start at its
        first byte, so those of one struct type are one place."""
        out, record, first = Counter(), self.prog.tags.get(tag_), set()
        for m in (record.members or []) if record and tag_ not in seen else []:
            if m.type.kind == "struct":
                n = 2 if m.why == "array-field" else 1
                if record.union and m.why is None:
                    if m.type.name in first:
                        continue
                    first.add(m.type.name)
                out[m.type.name] += n
                for k, v in self.copies(m.type.name, seen + (tag_,)).items():
                    out[k] += n * v
        return out

    def one_memory(self) -> None:
        """Two tables are two memories in t, so nothing may make them one in C. A struct held by value in another, or
        two sharing a union, is such a way when both have tables. A union that is not fully read, or whose members
        may hold one of the tables more than once or at a place not read, is refused too. The other ways are refused
        where they appear: a cast between pointers, a scalar pointer, a file-scope variable and the address of
        anything. That two struct types are apart is C's own rule for the types an object is accessed by (C11 6.5p7),
        so a struct with the attribute may_alias, or one that holds such a struct, may have the only tables."""
        kinds = {tag_ for tag_, _ in self.unit.tables}
        if len(kinds) > 1:
            for tag_ in sorted(kinds.union(*(self.held(k)[0] for k in kinds))):
                if tag_ in self.prog.tags and self.prog.tags[tag_].may_alias:
                    self.refuse("attribute", f"may_alias: a struct {tag_} may be the same object as another struct")
        if kinds and self.prog.unread_unions > 0:
            self.refuse("union", f"{self.prog.unread_unions} union body in this file is not read as a record")
        for tag_, record in self.prog.tags.items():
            if record.members is None:
                continue
            held, unknown = self.held(tag_)
            both = held & kinds
            if tag_ in kinds and both:
                self.refuse("embedded-object", f"struct {tag_} holds a struct {sorted(both)[0]}, and both have tables")
            if record.union and (len(both) > 1 or unknown and (len(kinds) > 1 or both)
                                 or any(self.copies(tag_)[k] > 1 for k in kinds)):
                self.refuse("union", f"union {tag_} shares the bytes of structs that have tables")
            if unknown and len(kinds) > 1 and (tag_ in kinds or both):
                self.refuse("embedded-unknown", f"struct {tag_}: what its member {unknown} holds is not known")

    # -- dereferences
    def owe(self, write: bool, tag_: str, address: dict, e: E, out: list) -> None:
        """The object at address is live, and writable for a store; t itself owes that the address is not null."""
        key = "mem_write" if write else "mem_read"
        if key not in self.methods:
            live = op("at", V("l"), V("p"))
            self.methods[key] = {
                "name": key if key not in self.cnames else self.fresh(key),
                "params": [{"name": "l", "type": "table"}, {"name": "p", "type": "ref"}],
                "returns": [{"name": "z", "type": "int"}],
                "requires": [op("!=", V("p"), NULL), op("==", live, I(1)) if write else op("!=", live, I(0))],
                "ensures": [op("==", V("z"), I(0))], "body": [assign("z", I(0))]}
        temp = self.fresh(key)
        args = [V(self.live_table(tag_)), address]
        out.append(declare(temp, "int", {"call": {"fun": self.methods[key]["name"], "args": args}}))
        self.site("dead-object", e, self.methods[key]["name"])

    def address(self, e: E, out: list) -> tuple:
        """(term, Ref) of a pointer that is dereferenced."""
        v, t = self.value(e, out)
        if not isinstance(t, Ref) or t.tag is None:
            self.refuse("pointer", f"{ctext(e)} is dereferenced and is no pointer to a struct")
        return v, t

    @staticmethod
    def typed(term: dict, t) -> dict:
        """A table's entry as a value of the field's type (the class's last paragraph)."""
        return term if isinstance(t, Ref) else convert_expr(term, None, t)

    def value(self, e: E, out: list, whole: bool = False):
        k = e.k
        if k == "cast" and e.a[0].kind == "ptr" and literal_of(e) is None:
            if is_null(e):
                return NULL, Ref(None, False)
            t = self.itype(e.a[0], ctext(e), cast=True)
            v, src = self.value(e.a[1], out, whole)
            if not isinstance(src, Ref) or src.tag not in (None, t.tag):
                self.refuse("pointer-cast", ctext(e))
            return v, t
        if k == "member":
            pointer, names = self.path(e)
            address, rt = self.address(pointer, out)
            _, name, t = self.table(rt.tag, names)
            self.owe(False, rt.tag, address, e, out)
            self.unit.follows = self.unit.follows or isinstance(t, Ref)
            return self.typed(op("at", V(name), address), t), t
        if k == "var" and self.lookup(e.a[0]) is None and e.a[0] in self.prog.globals \
                and not isinstance(self.prog.globals[e.a[0]], tuple):
            self.refuse("global-with-memory", e.a[0])
        if k == "un" and e.a[0] == "*":
            self.refuse("pointer-field-deref" if e.a[1].k == "member" else "whole-struct", ctext(e))
        if k == "index":
            self.refuse("pointer-field-deref" if e.a[0].k == "member" else "pointer-arithmetic", ctext(e))
        return super().value(e, out, whole)

    def size_of(self, e: E):
        if e.a[0] is None:
            # the size of a variable is taken only when it is a pointer; any other operand is refused
            var = self.lookup(e.a[1].a[0]) if e.a[1].k == "var" else None
            if var is None or not isinstance(var.type, Ref):
                self.refuse("sizeof", ctext(e))
            return POINTER_BYTES
        return super().size_of(e)

    # -- stores
    def target(self, lhs: E) -> Var:
        if lhs.k != "var":
            through = lhs.k in ("un", "index") and lhs.a[1 if lhs.k == "un" else 0].k == "member"
            self.refuse("pointer-field-deref" if through else "whole-struct" if lhs.k == "un" else "array-write",
                        ctext(lhs))
        if self.lookup(lhs.a[0]) is None and lhs.a[0] in self.prog.globals:
            self.refuse("global-with-memory", lhs.a[0])
        return super().target(lhs)

    def effect(self, e: E, out: list) -> None:
        if e.k not in ("assign", "incr") or e.a[1].k != "member":
            if e.k in ("assign", "incr") and e.a[1].k == "var":
                var = self.lookup(e.a[1].a[0])
                if var is not None and isinstance(var.type, Ref):
                    if e.a[0] != "=":
                        self.refuse("pointer-arithmetic", ctext(e))
                    self.unit.follows = True
            return super().effect(e, out)
        self.line = e.line or self.line
        if e.k == "assign":
            o, lhs, rhs = e.a
        else:
            o, lhs, rhs = e.a[0][0] + "=", e.a[1], E("int", (1,), e.line)
        pointer, names = self.path(lhs)
        address, rt = self.address(pointer, out)
        key, name, t = self.table(rt.tag, names)
        if rt.const or self.field(rt.tag, names)[2]:
            self.refuse("const-write", ctext(lhs))
        self.owe(True, rt.tag, address, e, out)
        if o == "=":
            v, src = self.value(rhs, out, True)
            v = self.convert(v, src, t, rhs)
        else:
            o = o[:-1]
            if isinstance(t, Ref):
                self.refuse("pointer-arithmetic", ctext(e))
            old = self.typed(op("at", V(name), address), t)
            if o in SHIFTS_AND_BITS:
                b, tb = self.operand(rhs, out)
                v, src = self.bits(o, old, t, b, tb, e, out)
            else:
                b, tb = self.value(rhs, out)
                src = common(t, tb)
                v = self.arithmetic(o, self.convert(old, t, src, lhs), self.convert(b, tb, src, rhs), src, e, out)
            v = self.convert(v, src, t, e)
        out.append({"aset": [name, address, v]})
        self.written.add(key)
        self.writes.add(name)

    def variable(self, cname: str, type_: IT, kind: str) -> Var:
        if isinstance(type_, Ref) and cname not in {p for _, p in self.func.params}:
            self.unit.follows = True               # a pointer held in a local
        return super().variable(cname, type_, kind)

    def result_value(self, x, out: list):
        if self.ret is None:
            if x is not None:
                self.refuse("return-value", "return with a value in a void function")
            return self.pack([I(0)])
        return super().result_value(x, out)

    @staticmethod
    def reads_now(x) -> bool:
        """Whether a term reads a table outside every \\old around it."""
        if isinstance(x, dict):
            if set(x) == {"old"}:
                return False
            return x.get("op") == "at" or any(Memory.reads_now(v) for v in x.values())
        return isinstance(x, list) and any(Memory.reads_now(v) for v in x)

    def at_entry(self, assumes: dict) -> dict:
        """The tables it reads are those at entry: at exit they may have changed."""
        def reads(x):
            if isinstance(x, dict):
                return x.get("op") == "at" or any(map(reads, x.values()))
            return isinstance(x, list) and any(map(reads, x))
        return {"old": assumes} if reads(assumes) else assumes

    # -- loops
    def loop(self, c, body, step, annot, out: list) -> bool:
        ended = super().loop(c, body, step, annot, out)
        self.loops_made.append(next(s["while"] for s in reversed(out) if "while" in s))
        return ended

    def loop_assigns(self, annot) -> set:
        """A loop's `assigns` of locals is checked as ever. What it says of fields is not: the loop keeps the
        function's own frame as an invariant, which the provers check."""
        kept = [[x for x in clause if x.k != "member"] for clause in annot.assigns]
        return super().loop_assigns(replace(annot, assigns=kept))

    # -- calls
    def invoke(self, e: E, out: list, whole: bool):
        name, _, args = e.a
        self.line = e.line or self.line
        if name == self.fname or name in self.unit.stack:
            self.refuse("recursion", name)
        if self.lookup(name) is not None or not self.may_call(name):
            self.refuse("call", name)
        if self.conditional:
            self.refuse("call-position", f"{name} is not always evaluated here, or is in a loop condition")
        for d in self.prog.found[name]:              # a pointer that is followed or held, and passed on
            if any(struct_pointer(ty) and x.k == "member" for (ty, _), x in zip(d.parts[1] or [], args)):
                self.unit.follows = True
        callee = self.summary(name)
        if not any(d.item < self.at and (d.parts[1] is not None or not args) for d in self.prog.found[name]):
            self.refuse("call", f"{name} is not declared with its parameters before the call")
        if len(args) != len(callee.params):
            self.refuse("call", f"{name} takes {len(callee.params)} arguments")
        values = []
        for (_, type_), x in zip(callee.params, args):
            v, t = self.value(x, out)
            values.append(self.convert(v, t, type_, x))
        for key in callee.keys:                      # the same tables: the callee only reads them
            self.taking[key] = True
            values.append(V(self.unit.tables[key][0]))
        temp = self.fresh(callee.method)
        type_ = ttype(callee.ret or INT)
        out.append(declare(temp, type_, {"call": {"fun": callee.method, "args": values}}))
        self.site("callee-requires", e, callee.method)
        return (None, None) if callee.ret is None else (V(temp), callee.ret)

    # -- contract
    def rtype(self, e: E, mode: str, bound=(), old: bool = False):
        """The Ref of a contract term that is a pointer, else None."""
        k, a = e.k, e.a
        t = None
        if k == "var" and a[0] not in bound:
            var = self.lookup(a[0]) if mode == "invariant" and not old else self.params.get(a[0])
            t = var.type if var is not None else None
        elif k == "member":
            pointer, names = self.path(e)
            base = self.rtype(pointer, mode, bound, old)
            if base is not None and base.tag is not None:
                m = self.field(base.tag, names)[1]
                t = self.itype(m.type) if m.type.kind == "ptr" and m.type.elem.kind == "struct" else None
        elif k == "result" and mode == "ensures":
            t = self.ret
        elif k == "old":
            return self.rtype(a[0], mode, bound, True)
        elif k == "at":
            return self.rtype(a[0], mode, bound, a[1] != "Here")
        elif k == "ite":
            t = self.rtype(a[1], mode, bound, old) or self.rtype(a[2], mode, bound, old)
        elif k == "cast" and a[0].kind == "ptr" and not is_null(e):
            t = self.itype(a[0], cast=True)
        return t if isinstance(t, Ref) else None

    def refterm(self, e: E, mode: str, bound=(), old: bool = False) -> tuple:
        if is_null(e):
            return NULL, Ref(None, False)
        t = self.rtype(e, mode, bound, old)
        if t is None:
            self.refuse("pointer-value", ctext(e))
        return self.spec(e, mode, bound or None, old), t

    def ftype(self, e: E, mode: str, bound=(), old: bool = False):
        return None if e.k == "member" else super().ftype(e, mode, bound, old)      # no table holds a float

    def truth(self, x: E, mode: str, bound=(), old: bool = False):
        """A condition in a contract. A pointer is true when it is not null, as C reads it; a float is refused; any
        other term is a predicate."""
        if self.floating(x, mode, bound, old):
            self.refuse("real-arithmetic", f"{ctext(x)} is a float, not a predicate")
        if self.rtype(x, mode, bound, old):
            return op("!=", self.spec(x, mode, bound or None, old), NULL)
        return as_bool(self.spec(x, mode, bound or None, old))

    def predicate(self, x: E, mode: str):
        if self.rtype(x, mode):
            return self.truth(x, mode)
        return super().predicate(x, mode)

    def separated(self, e: E, mode: str, bound, old: bool, conjunct: bool = False):
        """\\separated of pointers to structs. Two of one struct type are apart; of different types, or with the null
        pointer, nothing is claimed about them, so as a conjunct of a requires they are taken as true and anywhere
        else they are refused."""
        places = [self.refterm(x, mode, bound or {}, old) for x in e.a]
        apart = []
        for i, (p, s) in enumerate(places):
            for q, t in places[i + 1:]:
                if s.tag is None or t.tag is None or s.tag != t.tag:
                    if not conjunct:
                        self.refuse("separated", ctext(e))
                    continue
                apart.append(op("!=", p, q))
        return {"bool": True} if not apart else apart[0] if len(apart) == 1 else op("and", *apart)

    def logic(self, e: E) -> E:
        if any(self.rtype(x, "ensures") for x in e.a[2]):
            self.refuse("logic-function", f"{e.a[0]} is over integers and is given a pointer")
        return super().logic(e)

    def spec(self, e: E, mode: str, bound: dict | None = None, old: bool = False):
        bound = bound or {}
        k, a = e.k, e.a
        self.line = e.line or self.line
        if k == "member":
            pointer, names = self.path(e)
            address, base = self.refterm(pointer, mode, bound, old)
            if base.tag is None:
                self.refuse("pointer", ctext(e))
            _, name, t = self.table(base.tag, names)
            self.unit.follows = self.unit.follows or isinstance(t, Ref)
            term = op("at", V(name), address)
            if old:                                  # the table at entry, read at the address as it was then
                if self.reads_now(address):          # an address read now, under \at(.., Here), is not an entry value
                    self.refuse("label", ctext(e))
                term = {"old": without_old(term)}
            return self.typed(term, t)
        if k == "var" and a[0] not in bound and self.lookup(a[0]) is None and a[0] not in self.params \
                and a[0] in self.prog.data:
            self.refuse("global-with-memory", a[0])
        if k == "valid":
            kind, x = a
            if x.k in ("index", "bin", "range"):
                self.refuse("valid-shape", ctext(x))
            address, t = self.refterm(x, mode, bound, old)
            if t.tag is None:
                self.refuse("valid-shape", ctext(x))
            live = op("at", V(self.live_table(t.tag)), address)
            return op("and", op("!=", address, NULL),
                      op("==", live, I(1)) if kind == "valid" else op("!=", live, I(0)))
        if k == "sep":
            return self.separated(e, mode, bound, old)
        if k == "bin" and a[0] in TRUTH_OPS \
                and (self.rtype(a[1], mode, bound, old) or self.rtype(a[2], mode, bound, old)):
            return op(TRUTH_OPS[a[0]], self.truth(a[1], mode, bound, old), self.truth(a[2], mode, bound, old))
        if k == "ite" and self.rtype(a[0], mode, bound, old):
            if self.floating(a[1], mode, bound, old) or self.floating(a[2], mode, bound, old):
                self.refuse("real-arithmetic", ctext(e))
            x, y = self.spec(a[1], mode, bound, old), self.spec(a[2], mode, bound, old)
            if is_bool(x) != is_bool(y):
                x, y = as_int(x), as_int(y)
            return ite(self.truth(a[0], mode, bound, old), x, y)
        if k == "bin" and (self.rtype(a[1], mode, bound, old) or self.rtype(a[2], mode, bound, old)):
            if a[0] not in ("==", "!="):
                self.refuse("pointer-comparison", ctext(e))
            (x, s), (y, t) = self.refterm(a[1], mode, bound, old), self.refterm(a[2], mode, bound, old)
            if s.tag and t.tag and s.tag != t.tag:
                self.refuse("pointer-type", ctext(e))
            self.unit.follows = True
            return op(a[0], x, y)
        if k == "chain" and any(self.rtype(x, mode, bound, old) for x in a[1]):
            self.refuse("pointer-comparison", ctext(e))
        if k == "un" and a[0] == "!" and self.rtype(a[1], mode, bound, old):
            return op("==", self.spec(a[1], mode, bound, old), NULL)
        if k == "un" and a[0] == "*":
            self.refuse("whole-struct", ctext(e))
        return super().spec(e, mode, bound, old)

    # -- the frame
    def locations(self, clauses: list) -> list:
        """(struct tag, place, address at entry) of each location an assigns clause set lists."""
        out = []
        for x in [x for clause in clauses for x in clause]:
            if x.k == "var" and x.a[0] == "\\nothing":
                continue
            if x.k == "member":
                pointer, names = self.path(x)
            elif x.k == "un" and x.a[0] == "*":
                pointer, names = x.a[1], []
            else:
                self.refuse("assigns", f"{ctext(x)} cannot be checked")
            address, t = self.refterm(pointer, "requires")
            if t.tag is None:
                self.refuse("assigns", ctext(x))
            out.append((t.tag, self.field(t.tag, names)[0] if names else (), address))
        return out

    def frame(self, contract, assumed: dict) -> tuple:
        """(the tables written, the ensures clauses that keep every other address of theirs): each assigns clause set
        must cover each table written."""
        written = [key for key in self.unit.tables if key in self.written]
        sets = [("assigns", contract.assigns if contract else [], None)] \
            + [(f"behavior {b.name} assigns", b.assigns, b.name) for b in (contract.behaviors if contract else [])]
        if written and not sets[0][1]:
            self.refuse("assigns-missing", f"{self.unit.tables[written[0]][0]} is written")
        clauses = []
        for what, listed, behavior in sets:
            if not listed:
                continue
            locations = self.locations(listed)
            for tag_, place in written:
                name = self.unit.tables[tag_, place][0]
                kept = [a for t, p, a in locations if t == tag_ and place[:len(p)] == p]
                if not kept:
                    self.refuse("assigns", f"{name} is written but {what} does not list it")
                kept = [a for i, a in enumerate(kept) if a not in kept[:i]]
                clause = {"unchanged": {"table": name, "except": kept}}
                clauses.append(clause if behavior is None else op("implies", assumed[behavior], clause))
        return [self.unit.tables[key][0] for key in written], clauses

    # -- the whole function
    def run(self):
        f = self.func
        if ends(f.body) and not has_return(f.body):
            self.refuse("never-returns", self.fname)
        self.scopes = [{}]
        name = self.keep(self.fname)
        self.unit.follows = self.unit.follows or follows_in_text(f)
        self.ret = None if f.ret.kind == "void" else self.itype(f.ret, "return type")
        contract = f.contract
        requires, ensures, behaviors = (contract.requires, contract.ensures, contract.behaviors) \
            if contract else ([], [], [])
        sets = []
        for word, payload in (contract.other if contract else []):
            if word not in ("complete behaviors", "disjoint behaviors"):
                self.refuse("contract-clause", word)
            sets.append((word, [n for n in payload if n != ","]))
        self.local_names = {p for _, p in f.params} | declared_locals(f.body)
        self.params, self.outs, task_params = {}, [], []
        for ty, p in f.params:
            if ty.kind == "struct":
                self.refuse("by-value-struct", p)
            var = self.variable(p, self.itype(ty, f"parameter {p}"), "local")
            self.da.add(var.name)
            self.params[p] = self.scopes[0][p] = var
            task_params.append({"name": var.name, "type": ttype(var.type)})
        self.outputs, self.results = [self.ret or INT], []
        self.result = self.keep("r")
        ranges = [in_range(V(v.name), v.type) for v in self.params.values() if isinstance(v.type, IT)]
        plain = [y for r in requires for y in conjuncts(r)]
        # a whole conjunct of a requires that separates two different types or the null pointer is an assumption
        pre = [as_bool(self.separated(x, "requires", {}, False, conjunct=True)) if x.k == "sep"
               else self.predicate(x, "requires") for x in plain]
        self.not_finite(task_params, plain, pre)
        post, assumed = self.postconditions(ensures, behaviors, sets, pre)

        self.line = 0
        body: list = []
        self.parameter_copies(body)
        self.whole_body(body)
        modifies, kept = self.frame(contract, assumed)
        for loop in self.loops_made:
            loop["invariants"] = kept + loop["invariants"]
        if not self.inner:
            self.one_memory()
        keys = [key for key in self.unit.tables if key in self.taking]
        task_params += [{"name": self.unit.tables[key][0], "type": self.unit.tables[key][1]} for key in keys]
        if keys:
            self.note("memory: a field f of struct S is the table S_f, and S_live is 1 for a writable object; "
                      "nothing but this function writes these objects while it runs; assumed: two pointers to one "
                      "struct type are to the same object or to objects that do not overlap, "
                      + ("objects of two struct types do not overlap, "
                         if len({tag_ for tag_, _ in self.unit.tables}) > 1 else "") + "pointers that are "
                      "compared are null or point to objects that exist, and a field's stored bytes are a value of "
                      "its type")
        type_ = ttype(self.ret or INT)
        if self.inner:
            return self.as_method(task_params, keys, ranges + pre, post, body, modifies)
        task = {"t": 1, "name": name, "params": task_params, "returns": [{"name": self.result, "type": type_}],
                "requires": ranges + pre, "ensures": kept + [c for c, _ in post], "body": body}
        if modifies:
            task["modifies"] = modifies
        return self.emit(task)

    def as_method(self, task_params, keys, requires, post, body, modifies) -> MemoryCallee:
        """The one method of a callee, which reads tables and writes none: t has no method that writes one."""
        if modifies:
            self.refuse("callee-writes", f"{self.fname} stores to {modifies[0]}")
        name = self.method_name(f"{self.fname}_value")
        ensures = [in_range(V(self.result), self.ret)] if isinstance(self.ret, IT) else []
        ensures += [without_old(self.substitute(clause, {"?0": V(self.result)})) for clause, _ in post]
        self.methods[self.fname, 0] = {
            "name": name, "params": task_params, "returns": [{"name": self.result, "type": ttype(self.ret or INT)}],
            "requires": requires, "ensures": ensures or [{"bool": True}], "body": pick(body, 0)}
        return MemoryCallee([(p, var.type) for p, var in self.params.items()], keys, name, self.ret)


def struct_pointer(ty: CType) -> bool:
    return ty.kind == "ptr" and ty.elem.kind == "struct"


def follows_in_text(f: Func) -> bool:
    """Whether the text of a function shows that it follows, compares, holds or returns a pointer to a struct: its
    result or a local is one, something is read through a field reached by `->`, or a pointer parameter is compared."""
    params = {p for ty, p in f.params if struct_pointer(ty)}
    found = [struct_pointer(f.ret)]

    def through(x):
        return isinstance(x, E) and x.k == "member" and x.a[2]

    def visit(x):
        if isinstance(x, E):
            k, a = x.k, x.a
            found[0] = found[0] or k in ("member", "index") and through(a[0]) or k == "un" and through(a[1]) \
                and a[0] == "*" or k == "member" and a[0].k == "un" and through(a[0].a[1]) \
                or k == "bin" and a[0] in ("==", "!=") and any(y.k == "var" and y.a[0] in params for y in a[1:]) \
                or k == "un" and a[0] == "!" and a[1].k == "var" and a[1].a[0] in params
            for y in a:
                visit(y)
        elif isinstance(x, tuple) and x and x[0] == "decl" and struct_pointer(x[1]):
            found[0] = True
        elif isinstance(x, (list, tuple)):
            for y in x:
                visit(y)
    visit(f.body)
    if f.contract:
        visit(f.contract.requires + f.contract.ensures)
    return found[0]


def points(prog: CProgram, function: str) -> bool:
    """Whether the function, or one it can call, takes or returns a pointer to a struct."""
    return any(struct_pointer(d.parts[0]) or any(struct_pointer(t) for t, _ in d.parts[1] or [])
               for n in Unit(prog).bodies | {function} for d in prog.found.get(n, []))


def declared_locals(body) -> set:
    """The names that the statements of a body declare."""
    if isinstance(body, tuple) and body and body[0] == "decl":
        return {body[2]}
    if isinstance(body, (list, tuple)):
        return set().union(*map(declared_locals, body))
    return set()


def walk_all(body, fn) -> None:
    """fn on every expression node in a statement tree."""
    if isinstance(body, E):
        walk(body, fn)
    elif isinstance(body, (list, tuple)):
        for x in body:
            walk_all(x, fn)


def own_exit(x, kind: str) -> bool:
    """Whether a C statement tree holds a `kind` ("break" or "continue") that belongs to the loop around it: one not
    inside a nested loop."""
    if isinstance(x, tuple) and x and x[0] in ("while", "for", "do"):
        return False
    if isinstance(x, tuple) and x and x[0] == "switch":
        return kind == "continue" and own_exit(x[2], kind)     # a switch takes the breaks in its lists
    if isinstance(x, tuple) and x and x[0] == kind:
        return True
    if isinstance(x, (list, tuple)):
        return any(own_exit(y, kind) for y in x)
    return False


def _returns(body) -> bool:
    if isinstance(body, tuple) and body and body[0] == "return":
        return True
    return isinstance(body, (list, tuple)) and any(_returns(x) for x in body)


# ---------------------------------------------------------------------- API --

def known_names(names, std=None, options=()):
    """Those of `names` that the compiler which preprocesses the file knows as built-in functions, or None when it
    cannot be asked (no `__has_builtin`: gcc before 10)."""
    mode = [o for o in options if o.startswith("-std=")] + (["-std=" + std] if std else [])
    source = "#ifndef __has_builtin\n#error no __has_builtin\n#endif\n" + "".join(
        f'#if __has_builtin({n}) || __has_builtin(__builtin_{n})\n"{n}" 1\n#else\n"{n}" 0\n#endif\n'
        for n in sorted(names))
    try:
        done = subprocess.run(compiler() + mode + ["-E", "-P", "-x", "c", "-"], input=source.encode(),
                              capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    answers = dict(re.findall(r'"(\w+)" ([01])', done.stdout.decode("utf-8", "replace")))
    if done.returncode or set(answers) != set(names):
        return None
    return {name for name, answer in answers.items() if answer == "1"}


# The compiler's rule for an enumeration's type (ISO C 6.7.2.2 leaves it to the implementation): unsigned int when no
# constant is negative, int when one is. Both static assertions must hold, and each constant is an int.
ENUM_PROBE = """enum probe_unsigned { probe_u = 0, probe_v = 1 };
enum probe_signed { probe_n = -1, probe_p = 1 };
_Static_assert(__builtin_types_compatible_p(enum probe_unsigned, unsigned int), "");
_Static_assert(__builtin_types_compatible_p(enum probe_signed, int), "");
_Static_assert(__builtin_types_compatible_p(__typeof__(probe_u), int), "");
"""


def enum_rule(std=None, options=(), includes=(), defines=()):
    """True when the compiler that reads the file gives enumerations the rule above with the same options; False when
    it does not; None when it cannot be asked. It compiles ENUM_PROBE with -fsyntax-only."""
    mode = [o for o in options if o.startswith("-std=")] + (["-std=" + std] if std else [])
    args = list(options) + [f"-I{Path(d).resolve()}" for d in includes] + [f"-D{d}" for d in defines] + mode
    try:
        done = subprocess.run(compiler() + args + ["-fsyntax-only", "-x", "c", "-"], input=ENUM_PROBE.encode(),
                              capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.returncode == 0


def literal_values(pairs, std=None, options=(), includes=(), defines=()):
    """Whether the compiler gives each floating constant the value beside it; None when it cannot be asked."""
    mode = [o for o in options if o.startswith("-std=")] + (["-std=" + std] if std else [])
    args = list(options) + [f"-I{Path(d).resolve()}" for d in includes] + [f"-D{d}" for d in defines] + mode
    source = "".join(f'_Static_assert({text} == {value}, "");\n' for text, value in sorted(pairs))
    try:
        done = subprocess.run(compiler() + args + ["-fsyntax-only", "-x", "c", "-"], input=source.encode(),
                              capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.returncode == 0


def translate_preprocessed(plain: str, commented: str, function: str, sources: dict, knows=None,
                           enum_rule=None, literals=None) -> Translated:
    """The t task of one function from the compiler's two outputs, `-E` and `-E -C -dD`, and the text of each file
    they name (system headers aside), or Refused. `knows` answers, for a set of function names, which of them that
    compiler knows as built in (known_names); without it no callee with external linkage is accepted. `enum_rule`
    answers whether the compiler gives enumerations the rule (enum_rule above); without it no enumeration type is
    accepted. `literals` answers whether the compiler gives floating constants the values read here (literal_values);
    without it no floating constant in the code is accepted."""
    def form(kind):
        machines.append(machine := kind(prog, knows=knows, enum_ask=enum_rule))
        out = machine.run()
        if machine.unit.literals and (literals is None or literals(machine.unit.literals) is not True):
            raise Refused("literal", "the compiler's value of a floating constant is not shown to be the one read")
        # after the function's own checks, so their reasons stand; a function that translates is checked here
        mentions(prog.items, function, prog.typedefs, [d.toks for d in prog.declarations])
        own = [d.parts[3] for name in (function, *machine.unit.done) for d in prog.found[name]]
        if may_imply_call(machine.unit.c_bodies):
            for name in sorted(prog.own_symbols(IMPLIED_CALLS)):
                raise Refused("builtin-name", f"the compiler may call {name} for a loop or for memory accesses, and "
                                              "the file defines it")
        for name in machine.unit.done:
            try:
                mentions(prog.items, name, prog.typedefs, own)
            except Refused as r:
                raise Refused("callee", f"{name}: {r.reason}: {r.detail}", r.where) from None
        return out, machine.unit.follows

    machines: list = []
    try:
        toks, predefined = read_preprocessed(plain, commented, sources)
        prog = CProgram(toks, predefined, function)
        try:
            return form(Machine)[0]
        except Refused as first:
            # the memory form is for a function that follows, compares, holds or returns a pointer to a struct. Its
            # refusal is reported when the function does one of these; otherwise today's refusal is reported.
            if not points(prog, function):
                raise
            prog.memory = True
            count = len(machines)
            try:
                out, follows = form(Memory)
            except Refused as second:
                reasons = {first.reason, *(first.detail.split(": ") if first.reason == "callee" else [])}
                seen = len(machines) > count and machines[count].unit.follows
                raise second if seen and reasons & POINTER_REASONS or second.reason == "separated" else first
            if not follows:
                raise first
            return out
    except Refused as r:
        if r.reason == "real":
            raise Refused("float", r.detail, r.where) from None
        raise


def translate(c_file, function: str, includes=(), defines=(), std=None, options=()) -> Translated:
    """The t task of one C function, or Refused (an AcslRefusal) naming what is not handled."""
    plain, commented, sources, about = preprocess(c_file, includes, defines, std, options)
    out = translate_preprocessed(plain, commented, function, sources,
                                 knows=lambda names: known_names(names, std, options),
                                 enum_rule=lambda: enum_rule(std, options, includes, defines),
                                 literals=lambda pairs: literal_values(pairs, std, options, includes, defines))
    out.notes.insert(0, about)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0], allow_abbrev=False)
    ap.add_argument("file", type=Path)
    ap.add_argument("--function", required=True)
    ap.add_argument("-I", "--include", action="append", default=[], help="an include directory for the compiler")
    ap.add_argument("-D", dest="define", action="append", default=[], help="a macro for the compiler")
    ap.add_argument("-std", dest="std", help="the C standard for the compiler")
    ap.add_argument("--sites", action="store_true", help="print the obligation site map instead of the task")
    a, unknown = ap.parse_known_args(argv)
    try:
        out = translate(a.file, a.function, a.include, a.define, a.std, unknown)
    except Refused as r:
        print(f"refused: {r.reason}: {r.detail} {r.where}")
        return 1
    print(json.dumps(out.sites, indent=2) if a.sites else out.text)
    for note in out.notes:
        print(note, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
