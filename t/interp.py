"""t/interp.py: a reference interpreter for a t body over a FIXED bounded
input domain, and the witness search that makes a twin a measurement.

Why this file exists, measured: over 1395 tasks from fuzz_lower.py's
generator (7 seeds x 200, less the 5 its own well-formedness check rejects),
129 twins, 9.2% and 13 to 22 per seed, compute the same value as the real
body on every input the fuzzer sampled. On those tasks the twin is not a broken
program, so a REFUTED verdict is luck and a VERIFIED one cannot be told apart
from a vacuous spec.
harness.make_twin therefore accepts a mutation only with a WITNESS produced
here: an input where real and twin disagree (the value-changing operators) or
a loop state the surviving invariants no longer cover (INVARIANT-DROP, whose
mutation is to the proof and not to the computed value).

Not shared with fuzz_lower.py's interpreter: that module imports harness and
harness imports this one, so importing it back would be a cycle. What that
duplication is worth was OVER-STATED here until 2026-09-01, and the
correction matters because this file is being promoted to ground-truth
oracle: fuzz_lower.ev is a CLONE of `ev` below, not an independent reading of
SPEC.md: same dispatch order, same short-circuit idioms, same `not (0 <= i
< len(s))` guard, same forall accumulator; the diff is `args` renamed to `a`
plus formatting. Agreement between the two is therefore evidence of faithful
copying and NOT evidence against a shared misconception, which is exactly the
failure ROADMAP.md 10.1 exists to catch. The real independent check is
described under "Validation" below. One deliberate divergence from
fuzz_lower, stated because it is a semantic choice and not an accident: a
self-call inside a TWIN body resolves to the twin (SPEC.md gate 3, the
self-call denotes the task's own function, and in the twin lowering that
function is the twin), where fuzz_lower.twin_semantics resolves it to the
real body.

VALIDATION (2026-09-01, the oracle-validation wave). Three arms, because a
bounded search is a sound proof of FALSITY and never of TRUTH:
  - against SPEC.md by reading, clause by clause (see the citations inline);
  - against a from-scratch re-implementation written in a deliberately
    different style (option-typed definedness instead of exceptions,
    closure-compiled expressions, immutable state-passing): 263 664
    (task, input) triples over 248 tasks, the 11 committed plus 3 seeds of
    the generator, with 0 disagreements on value, on `requires` and on
    `ensures`, compared TYPE-AWARE so True and 1 do not pass for each other.
    That comparison was itself mutation-tested: ten seeded misconceptions
    (32-bit wraparound; `at` totalized three ways; non-short-circuit and /
    implies / ite; a short-circuiting forall; a closed quantifier range; an
    unassigned return reading 0) were all caught, so "0 disagreements" is a
    measurement and not a blind spot;
  - against all seven kernels on 20 probes whose verdict SPEC.md's text
    entails: no kernel VERIFIED any probe this file calls FALSE or
    UNDEFINED, and on 16 generated tasks where this file exhibits a concrete
    counterexample, dafny, verus, lean and rocq REFUTED all 16, 64 of 64
    cells. Every remaining disagreement ran the other way (this file says
    TRUE, a kernel says REFUTED) and every one of those diagnosed to the
    kernel side: a tactic or SMT call that could not discharge a true goal,
    reported as REFUTED rather than as incompleteness. That direction is
    ROADMAP.md 10.1's taxonomy bug, and it is why a kernel's REFUTED can
    never be used to correct this file.

The domain is enumerated, never sampled: the same task always yields the same
witness, because harness.make_twin's selection must stay deterministic and
content-derived like the operators it chooses between.

2026-09-11 (SPEC.md "The string library (v1)"): the 17 members (split,
join, tostr, count, find, strip, lstrip, rstrip, replace, lower, upper,
isdigit, isalpha, isupper, islower, startswith, endswith) landed here as
direct int-tuple transcriptions of Python's own str methods, not a
`chr()`-then-back call as first suggested: measured on the seq witness
ladder (`ladders()` below), a `chr()` implementation raises Python's own
ValueError (an escaping crash, not `Undef`) the first time the ladder's
existing small-negative alphabet entries (-1, -2, -3) reach a string-lib
op, since a code point is only ever 0..1114111 and `chr(-1)` is not one;
the int-tuple version is total on any int instead, matching SPEC.md's
"each total ... the library adds no undefined case". The witness alphabet
(`ALPHA`, `STR_ALPHA`) was widened from 8 to 13 entries, adding space,
'a', 'e', 'A', '0', so split has a whitespace run to separate on and
isdigit/isalpha/isupper/islower each see at least one witness that holds
and one that does not; without it every string-lib predicate was constant
(always False) across the whole witness domain of small ints. `word_count`,
`split_join` and `count_vowels` (tasks/) were run through
harness.twin_cached to get a measured twin and witness, which corrected
SPEC.md's three predicted twins to what the ladder actually finds.
"""
from __future__ import annotations

import math
from fractions import Fraction

import itertools
from copy import deepcopy
from dataclasses import dataclass

# Per-input caps. An input that exceeds one is DISCARDED (no verdict), never
# counted as agreement: a twin that merely runs out of budget has not been
# shown to compute the same value.
MAX_STEPS = 60_000
MAX_LOOP = 2_000
MAX_DEPTH = 40
MAX_RANGE = 5_000
MAX_BITS = 4096          # magnitude of any int an arithmetic op produces.
                         # Measured 2026-09-06 on DafnyBench mockExam2_p6,
                         # f(n) = n + f(n-1)*f(n-2): values grow doubly
                         # exponentially, the step cap never fires, and one
                         # multiplication on a far domain point ran for over
                         # an hour. The largest value any of the 87
                         # committed and lifted tasks computes is 621 bits,
                         # and their Reference points are identical with
                         # and without the cap (measured 2026-09-06).

# Domain caps. Points are enumerated in shell order (below) so the small,
# witness-dense corner of the product comes first and the cap trims the
# far corner, not the near one.
MAX_POINTS = 2048        # inputs per (real, twin) comparison
MAX_STATES = 20_000      # loop states per INVARIANT-DROP check;
                         # 4096 left fz_v1scan_085's first
                         # invariant unmeasurable at arity 4
                         # (s, x, i, r), which silently moved
                         # the twin to the second invariant.


class LamV:
    """SPEC.md "Higher-order calls (v1)" (2026-10-06): a lambda's value inside the call it is an argument of; it
    never escapes (check_wf's lambda-position), so it needs no equality or rendering."""
    __slots__ = ("vars", "body", "env", "funs", "st")

    def __init__(self, vars_, body, env, funs, st):
        self.vars, self.body, self.env, self.funs, self.st = vars_, body, env, funs, st

    def __call__(self, *vals):
        sub = dict(self.env)
        sub.update(zip(self.vars, vals))
        return ev(self.body, sub, self.funs, self.st)


OLD_KEY = "\x00old"     # SPEC.md "Heap (v1)": the entry contents of the arrays, for old(e)


def is_table_type(t) -> bool:
    """`table` or `table<ref>` (SPEC.md "Memory (v1)")."""
    return t == "table" or t == {"table": "ref"}


def heap_arrays(task: dict) -> list:
    """The parameters passed by reference, arrays (SPEC.md "Heap (v1)") and tables (SPEC.md "Memory (v1)"), in
    declaration order."""
    return [p["name"] for p in task["params"] if p["type"] == "array" or is_table_type(p["type"])]


def heap_mods(task: dict) -> list:
    """The arrays and tables a run's observable result includes: those named in `modifies`."""
    return list(task.get("modifies", []))


@dataclass(frozen=True)
class Ref:
    """A reference (SPEC.md "Memory (v1)"). Its number is never visible to a task: refs only compare for equality
    and address tables. It is not an int, so nothing can mix the two up."""
    n: int


NULL = Ref(0)


@dataclass(frozen=True)
class Table:
    """A total map from refs, as a default and the finitely many refs that hold something else. `items` is sorted
    by ref and never holds the default, so equal maps are equal values."""
    default: object
    items: tuple = ()

    @staticmethod
    def of(default, entries: dict) -> "Table":
        return Table(default, tuple(sorted(((k, v) for k, v in entries.items() if v != default),
                                           key=lambda kv: kv[0].n)))

    def get(self, k):
        for key, v in self.items:
            if key == k:
                return v
        return self.default

    def put(self, k, v) -> "Table":
        entries = dict(self.items)
        entries[k] = v
        return Table.of(self.default, entries)

    def same_outside(self, other: "Table", excluded) -> bool:
        """Whether the two hold the same at every ref outside `excluded`. There are unboundedly many refs, so two
        defaults that differ make them differ."""
        if self.default != other.default:
            return False
        keys = {k for k, _ in self.items} | {k for k, _ in other.items}
        return all(self.get(k) == other.get(k) for k in keys if k not in excluded)


class LoopExit(Exception):
    """SPEC.md "Early exits (v1)" (2026-10-06): a `break` or a `continue`, unwinding to the innermost enclosing
    loop's executor; never seen outside one, since check_wf places the statements."""
    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


class Undef(Exception):
    """SPEC.md "Definedness": `at` outside [0, len) has no value, and neither
    does a read of a return name before its first assignment. Never a Python
    IndexError or a None that compares, either of which would be the totalization
    SPEC.md calls wrong.

    2026-09-12 (ROADMAP 13.4, the harness column): `expr` names the AST
    node ev() was evaluating at the moment it raised -- the offending
    sub-expression itself (an `at`, `slice`, `update`, `fill`, `div`/`mod`,
    or unbound/unassigned `var`), in evaluation order since ev() raises at
    the first one it reaches and never continues past it. None only for a
    call-site Undef that names no single expression (there is none such
    left below; kept optional so a future raise site need not thread one
    through). harness.real_witness reads it to build the ensures-level
    undefined witness's `_expr`."""
    def __init__(self, msg, expr=None):
        super().__init__(msg)
        self.expr = expr


class Budget(Exception):
    """A cap above was hit; this input decides nothing."""


class MeasureViolation(Exception):
    """ROADMAP 13.4, framac-measure, 2026-09-11: the well-foundedness
    obligation SPEC.md's `decreases` carries, caught as a ground fact
    instead of an infinite descent. Raised ONLY when the caller opted in
    (`St(check_measures=True)`, harness.real_witness's own scans; every
    other caller, including interp.Reference's, keeps St()'s default and
    never sees this), so no existing behaviour changes for a body whose
    measures are fine or whose caller never asked.

    Two sites raise it, both against the SAME rule -- "the callee's
    measure is not strictly below the caller's, or the caller's measure
    is negative":
      - a spec function call, from within evaluating another call to the
        SAME function (`ev`'s "call" case): `site` is the function's
        name, `args` the callee's concrete argument dict.
      - a `while` loop carrying a `decreases`, between two consecutive
        iterations that both entered the loop body (`exec_body`'s
        "while" case): `site` is the loop's AST node (`w["while"]`,
        identity-comparable against `harness.real_witness`'s own
        `_loop_index` helper), `args` is None (a loop variant is not
        indexed by a call's arguments; the concrete input that exposes it
        is the witness's own top-level env).

    `caller_measure`/`callee_measure` are the two ground integers the
    rule compares: for a recursive call, the enclosing frame's measure
    and this call's; for a loop, the previous iteration's variant and
    this one's (or, when there is no previous iteration, this one's own
    value, when it alone is negative)."""
    def __init__(self, site, call_args, caller_measure, callee_measure):
        super().__init__(f"measure {callee_measure} not below "
                         f"{caller_measure} at {site}")
        self.site = site
        # NOT `self.args`: that name is BaseException's own (a tuple,
        # used by its __repr__/traceback machinery), and this class's
        # `call_args` is a dict or None -- overwriting `args` corrupted
        # exception printing (measured: raising this crashed inside
        # __init__ itself, "'NoneType' object is not iterable", before
        # this rename).
        self.call_args = call_args
        self.caller_measure = caller_measure
        self.callee_measure = callee_measure


@dataclass(frozen=True)
class Ctor:
    """SPEC.md "Datatypes (v1)" (2026-09-27): the runtime value of
    `{"ctor": {"dtype": D, "name": C, "args": [...]}}` -- a datatype value,
    tagged by its datatype's name and the constructor that built it, with
    its field values in declaration order (empty for an enum constructor,
    v1's only shape). `dtype` is part of the value (not just a type-checker
    fact) because `_tv` below tags every value by `type(v).__name__`, and
    two DIFFERENT datatypes could otherwise declare same-named
    constructors that would then collide under that tag; carrying `dtype`
    on the value itself, the same way `Pair` carries no type tag because a
    pair has only one Python type, keeps every datatype's own values
    distinct from every other's even when a constructor name is reused
    (SPEC.md requires constructor names be unique only WITHIN a datatype,
    Dafny's own rule, reference manual 5.14). `@dataclass(frozen=True)`
    gives structural equality and a hash for free, the same reasoning as
    `Pair`'s: `==`/`!=` on two datatype values (SPEC.md: "equality" is
    "structural, by constructor and fields") and hashability for the
    domain ladders below. No order: a datatype has no `< <= > >=`, so none
    is defined, and check_wf refuses the syntax before a Ctor value would
    ever reach one."""
    dtype: str
    ctor: str
    args: tuple


@dataclass(frozen=True)
class Pair:
    """SPEC.md "Pairs" (2026-09-10): the runtime value of `{"op": "pair",
    "args": [a, b]}`. Kept OUT of Python's tuple on purpose: seqs are Python
    tuples (SPEC.md "Sequences as values"), and `_tv` below tags a value by
    `type(v).__name__` so a value witness can never mistake one t type for
    another (gate 1's int/bool distinction is the same mechanism); a bare
    `(a, b)` tuple would collide with a length-2 seq under that tag, which is
    exactly the confusion `_tv` exists to rule out. `@dataclass(frozen=True)`
    gives a componentwise `__eq__` for free, which is `==`/`!=` on two pairs
    (SPEC.md: "the polymorphic `==` again, two ints, two bools, two seqs,
    two pairs") and never true against a tuple of the same two values since
    the generated `__eq__` first checks `other.__class__ is self.__class__`;
    and a hash derived from the same two fields, needed because the domain
    ladders below (`_ladder`) dedup pair values through a set. Pairs have no
    order (SPEC.md: "`< <= > >=` stay int-only"), so no `__lt__` etc. is
    defined, on purpose: check_wf refuses the syntax before a Pair would ever
    reach one."""
    a: object
    b: object


@dataclass(frozen=True)
class Tup:
    """SPEC.md "Compositional types (v1)" (2026-10-06): the runtime value of
    `{"op": "tuple", "args": [...]}`, three or more components, kept out of
    Python's tuple for the reason `Pair` is (a seq IS a Python tuple, and
    `_tv` tags a value by its class); frozen for the componentwise `==` and
    the hash the domain ladders need. No order, as for a pair."""
    items: tuple


@dataclass(frozen=True)
class MapV:
    """SPEC.md "Maps (v1)" (2026-10-06): the runtime value of a map, kept out of Python's dict so that it is
    hashable (the domain ladders dedup through sets) and `_tv` tags it by its class, never as a seq of pairs.
    `items` is the tuple of (key, value) pairs sorted by the key's tagged rendering, so two equal maps are equal
    tuples and `==` is extensional for free."""
    items: tuple

    @staticmethod
    def of(pairs) -> "MapV":
        d: dict = {}
        for k, v in pairs:            # the rightmost of two equal keys wins (SPEC.md "Maps (v1)")
            d[_tv(k)] = (k, v)
        return MapV(tuple(d[key] for key in sorted(d, key=_order_key)))

    def has(self, k) -> bool:
        tk = _tv(k)
        return any(_tv(kk) == tk for kk, _ in self.items)

    def get(self, k):
        tk = _tv(k)
        for kk, vv in self.items:
            if _tv(kk) == tk:
                return vv
        raise KeyError(k)

    def put(self, k, v) -> "MapV":
        return MapV.of(list(self.items) + [(k, v)])

    def drop(self, k) -> "MapV":
        tk = _tv(k)
        return MapV(tuple((kk, vv) for kk, vv in self.items if _tv(kk) != tk))

    def __contains__(self, k) -> bool:
        return self.has(k)

    def __len__(self) -> int:
        return len(self.items)


MAX_SEQ = 1 << 16          # fill length cap, the seq analogue of MAX_BITS


# ---------------------------------------------------------------------------
# SPEC.md "The string library (v1)" (2026-09-11): 17 polymorphic seq
# operators, semantics Python's own str methods on the code-point sequence.
# Measured 2026-09-11: a `chr()`/`str()`-then-back implementation, the
# strategy the wave's own instructions suggested, crashes with a Python
# ValueError on any element outside [0, 1114111] -- and t's `seq` type
# carries any int, so a witness search over the ordinary seq ladder (which
# includes small negatives, `_around`'s literal neighbours, and so on) WILL
# feed one to a string-lib op sooner or later; SPEC.md says these ops are
# "each total ... the library adds no undefined case", which a crash
# obviously violates. Every member below is instead worked directly on the
# tuple of ints, a transcription of what the matching Python str method
# does (checked member by member against CPython's own behaviour on ASCII
# input, which is what the corpus is and what the domain below is built
# from): this is total for ANY int, never calls chr(), and is byte-for-byte
# what `chr()`-then-Python-method would compute whenever every element
# genuinely is a code point. `lower`/`upper`/`isdigit`/`isalpha`/`isupper`/
# `islower` follow SPEC.md's explicit ASCII-only tables (65-90, 97-122,
# 48-57) rather than Python's own Unicode-aware casing, exactly as SPEC.md
# states ("the Unicode case tables are not in v1, by name") -- delegating
# to Python's real `str.lower()` etc. would in fact do MORE than SPEC.md
# describes for a non-ASCII code point, which is the one place "call
# Python's method" and "read SPEC.md's own words" would disagree.
# ---------------------------------------------------------------------------
_WS = (9, 10, 11, 12, 13, 28, 29, 30, 31, 32)     # SPEC.md's split/strip
                                  # text names "9, 10, 11, 12, 13, 32";
                                  # measured 2026-09-11 against real
                                  # Python (test_strlib.py's parity test,
                                  # ASCII domain) that Python's own
                                  # str.split()/str.isspace() also treat
                                  # 28-31 (FS/GS/RS/US) as whitespace in
                                  # ASCII, so a strict 6-point set is not
                                  # "Python's s.split()" as SPEC.md's
                                  # primary sentence names it; corrected
                                  # here to the 10 ASCII code points
                                  # `chr(c).isspace()` actually holds for.
                                  # Full Unicode has 29 (SPEC.md's own
                                  # ASCII-corpus stance for lower/upper/
                                  # isX applies here too, by name).


def _str_split_ws(s: tuple) -> tuple:
    out, cur = [], []
    for c in s:
        if c in _WS:
            if cur:
                out.append(tuple(cur))
                cur = []
        else:
            cur.append(c)
    if cur:
        out.append(tuple(cur))
    return tuple(out)


def _str_split_sep(s: tuple, c: int) -> tuple:
    out, cur = [], []
    for x in s:
        if x == c:
            out.append(tuple(cur))
            cur = []
        else:
            cur.append(x)
    out.append(tuple(cur))
    return tuple(out)


def _str_join(rows: tuple, sep: tuple) -> tuple:
    if not rows:
        return ()
    # MAX_SEQ, as `fill` and seq `+` already refuse past it (2026-10-04): join and replace were the two
    # operations whose result can outgrow their arguments, so a spec function joining a sequence with
    # itself doubled it at every step and ran a scoring process out of memory inside the step budget.
    if sum(len(r) for r in rows) + len(sep) * (len(rows) - 1) > MAX_SEQ:
        raise Budget("seq length cap")
    out = list(rows[0])
    for r in rows[1:]:
        out += list(sep) + list(r)
    return tuple(out)


def _str_tostr(n: int) -> tuple:
    return tuple(ord(c) for c in str(n))


def _str_count(s: tuple, t: tuple) -> int:
    if not t:
        return len(s) + 1
    n, i, lt, ls = 0, 0, len(t), len(s)
    while i <= ls - lt:
        if s[i:i + lt] == t:
            n += 1
            i += lt
        else:
            i += 1
    return n


def _str_find(s: tuple, t: tuple) -> int:
    if not t:
        return 0
    lt, ls = len(t), len(s)
    for i in range(ls - lt + 1):
        if s[i:i + lt] == t:
            return i
    return -1


def _str_strip(s: tuple, left: bool, right: bool) -> tuple:
    lo, hi = 0, len(s)
    if left:
        while lo < hi and s[lo] in _WS:
            lo += 1
    if right:
        while hi > lo and s[hi - 1] in _WS:
            hi -= 1
    return s[lo:hi]


def _str_replace(s: tuple, t: tuple, u: tuple) -> tuple:
    if not t:
        # SPEC.md: "t == [] inserts u before every code point and at the
        # end, as Python does."
        if len(s) + (len(s) + 1) * len(u) > MAX_SEQ:
            raise Budget("seq length cap")                  # see _str_join
        out = []
        for c in s:
            out += list(u) + [c]
        return tuple(out + list(u))
    out, i, lt, ls = [], 0, len(t), len(s)
    while i <= ls - lt:
        if s[i:i + lt] == t:
            out += list(u)
            i += lt
            if len(out) > MAX_SEQ:
                raise Budget("seq length cap")              # see _str_join
        else:
            out.append(s[i])
            i += 1
    out += list(s[i:])
    if len(out) > MAX_SEQ:
        raise Budget("seq length cap")
    return tuple(out)


def _is_upper_letter(c: int) -> bool:
    return 65 <= c <= 90


def _is_lower_letter(c: int) -> bool:
    return 97 <= c <= 122


def _str_lower(s: tuple) -> tuple:
    return tuple(c + 32 if _is_upper_letter(c) else c for c in s)


def _str_upper(s: tuple) -> tuple:
    return tuple(c - 32 if _is_lower_letter(c) else c for c in s)


def _str_isdigit(s: tuple) -> bool:
    return len(s) > 0 and all(48 <= c <= 57 for c in s)


def _str_isalpha(s: tuple) -> bool:
    return len(s) > 0 and all(_is_upper_letter(c) or _is_lower_letter(c)
                              for c in s)


def _str_isupper(s: tuple) -> bool:
    has = any(_is_upper_letter(c) or _is_lower_letter(c) for c in s)
    return has and not any(_is_lower_letter(c) for c in s)


def _str_islower(s: tuple) -> bool:
    has = any(_is_upper_letter(c) or _is_lower_letter(c) for c in s)
    return has and not any(_is_upper_letter(c) for c in s)


# SPEC.md "The string library (v2)" (2026-10-06): the second wave, Python's methods transcribed over tuples as above.
_LINEBREAKS = (10, 13, 11, 12, 28, 29, 30, 133, 8232, 8233)   # str.splitlines's boundaries; 13 10 is one


def _str_split_str(s: tuple, t: tuple) -> tuple:
    """s.split(t) on a non-empty sequence separator (the caller owes len(t) > 0)."""
    out, cur, i, lt, ls = [], [], 0, len(t), len(s)
    while i < ls:
        if i + lt <= ls and s[i:i + lt] == t:
            out.append(tuple(cur))
            cur = []
            i += lt
        else:
            cur.append(s[i])
            i += 1
    out.append(tuple(cur))
    return tuple(out)


def _str_strip_chars(s: tuple, t: tuple, left: bool, right: bool) -> tuple:
    lo, hi = 0, len(s)
    if left:
        while lo < hi and s[lo] in t:
            lo += 1
    if right:
        while hi > lo and s[hi - 1] in t:
            hi -= 1
    return s[lo:hi]


def _str_rfind(s: tuple, t: tuple) -> int:
    if not t:
        return len(s)
    lt = len(t)
    for i in range(len(s) - lt, -1, -1):
        if s[i:i + lt] == t:
            return i
    return -1


def _str_index(s: tuple, t: tuple) -> int:
    i = _str_find(s, t)
    if i < 0:
        raise ValueError("substring not found")      # Python's own; interp.ev reads it as Undef
    return i


def _str_zfill(s: tuple, w: int) -> tuple:
    n = len(s)
    if n >= w:
        return s
    if w > MAX_SEQ:
        # the padded result is w long; past MAX_SEQ it decides nothing, as for fill and join (2026-10-06: the witness
        # ladder tries widths up to 2**31, and an uncapped pad built a 2-billion-element tuple and OOM-killed the session)
        raise Budget("seq length cap")
    pad = (48,) * (w - n)
    if n and s[0] in (43, 45):
        return (s[0],) + pad + s[1:]
    return pad + s


def _str_just(s: tuple, w: int, f: int, kind: str) -> tuple:
    """ljust ("l"), rjust ("r") and center ("c") with fill f; center's split is CPython's own."""
    n = len(s)
    if n >= w:
        return s
    if w > MAX_SEQ:
        raise Budget("seq length cap")                      # see _str_zfill
    marg = w - n
    if kind == "l":
        return s + (f,) * marg
    if kind == "r":
        return (f,) * marg + s
    left = marg // 2 + (marg & w & 1)
    return (f,) * left + s + (f,) * (marg - left)


def _str_capitalize(s: tuple) -> tuple:
    return (_str_upper(s[:1]) + _str_lower(s[1:])) if s else ()


def _str_swapcase(s: tuple) -> tuple:
    return tuple(c + 32 if _is_upper_letter(c) else (c - 32 if _is_lower_letter(c) else c) for c in s)


def _str_title(s: tuple) -> tuple:
    out, prev = [], False
    for c in s:
        letter = _is_upper_letter(c) or _is_lower_letter(c)
        if prev:
            out.append(c + 32 if _is_upper_letter(c) else c)
        else:
            out.append(c - 32 if _is_lower_letter(c) else c)
        prev = letter
    return tuple(out)


def _str_isspace(s: tuple) -> bool:
    return len(s) > 0 and all(c in _WS for c in s)


def _str_isalnum(s: tuple) -> bool:
    return len(s) > 0 and all(_is_upper_letter(c) or _is_lower_letter(c) or 48 <= c <= 57 for c in s)


def _str_splitlines(s: tuple) -> tuple:
    out, cur, i, n = [], [], 0, len(s)
    while i < n:
        c = s[i]
        if c == 13 and i + 1 < n and s[i + 1] == 10:
            out.append(tuple(cur))
            cur = []
            i += 2
        elif c in _LINEBREAKS:
            out.append(tuple(cur))
            cur = []
            i += 1
        else:
            cur.append(c)
            i += 1
    if cur:
        out.append(tuple(cur))
    return tuple(out)


def _str_partition3(s: tuple, t: tuple) -> tuple:
    """(head, sep, tail) as a plain triple of tuples (the caller owes len(t) > 0; interp.ev wraps it in a Tup)."""
    i = _str_find(s, t)
    return (s, (), ()) if i < 0 else (s[:i], t, s[i + len(t):])


def _str_isint(s: tuple) -> bool:
    body = s[1:] if s and s[0] in (43, 45) else s
    return len(body) > 0 and all(48 <= c <= 57 for c in body)


def _str_toint(s: tuple) -> int:
    """The integer an isint sequence writes (the caller owes isint(s))."""
    sign = -1 if s and s[0] == 45 else 1
    body = s[1:] if s and s[0] in (43, 45) else s
    v = 0
    for c in body:
        v = v * 10 + (c - 48)
    return sign * v


def _str_startswith(s: tuple, t: tuple) -> bool:
    return s[:len(t)] == t


def _str_endswith(s: tuple, t: tuple) -> bool:
    return len(t) <= len(s) and (len(t) == 0 or s[len(s) - len(t):] == t)


def _bounded(v):
    """The magnitude cap, applied to every arithmetic result: an int past
    MAX_BITS decides nothing, like a step past MAX_STEPS."""
    if type(v) is int and v.bit_length() > MAX_BITS:
        raise Budget("magnitude cap")
    return v


class St:
    __slots__ = ("n", "d", "check_measures", "_measure_stack", "_memo")

    def __init__(self, check_measures: bool = False, memo: bool = False):
        self.n = 0
        self.d = 0
        # ROADMAP 13.4, framac-measure, 2026-09-11: opt-in only (default
        # False keeps every existing caller, interp.Reference included,
        # byte-for-byte unaffected). True makes `ev`'s "call" case and
        # `exec_body`'s "while" case raise MeasureViolation instead of
        # silently ignoring a broken `decreases`/variant -- see that
        # class's docstring. harness.real_witness is the only caller
        # that sets it.
        self.check_measures = check_measures
        self._measure_stack: list[tuple[str, object]] = []
        # 2026-12-19, opt-in like check_measures: remember what a spec_fun gave for its arguments ("Memo" functions,
        # Michie, Nature 218, 1968, https://doi.org/10.1038/218019a0). A spec_fun reads its parameters and nothing
        # else, and a task's own body sees only its parameters and its variables, so a remembered value is the value.
        # `fib(n - 1) + fib(n - 2)` as written takes more than MAX_STEPS at
        # n = 20, and a right specification had no verdict there. Not with check_measures, which wants to see every
        # call. One St serves one table of functions, so the function's name is enough of a key.
        self._memo: dict | None = {} if memo and not check_measures else None

    def tick(self):
        self.n += 1
        if self.n > MAX_STEPS:
            raise Budget("step cap")


# SPEC.md "Floats (v1)" and "Floats (v1): binary32": the two IEEE sizes as (precision in bits, least normal exponent,
# largest exponent). Each size's values are the binary64 numbers that the size holds exactly.
FLOAT_FORMATS = {"float": (53, -1022, 1023), "float32": (24, -126, 127)}


class F32(float):
    """A float32 value: a binary64 holding a binary32 value. It is a float to every check that asks for one, and
    its class is what tells the interpreter to round to binary32, so a value keeps its size without a type tag."""


def _wrap(v: float, fmt: str) -> float:
    return F32(v) if fmt == "float32" else float(v)


def _fmt_of(v) -> str:
    return "float32" if isinstance(v, F32) else "float"


def _floor_log2(a: Fraction) -> int:
    """floor(log2 a) for a positive rational a: the exponent e with 2^e <= a < 2^(e+1)."""
    e = a.numerator.bit_length() - a.denominator.bit_length()
    while Fraction(2) ** e > a:
        e -= 1
    while Fraction(2) ** (e + 1) <= a:
        e += 1
    return e


def _largest(fmt: str) -> Fraction:
    p, _, emax = FLOAT_FORMATS[fmt]
    return Fraction(2 ** p - 1) * Fraction(2) ** (emax - p + 1)


def round_fraction(q, fmt: str) -> float:
    """The exact rational q rounded ONCE to the nearest value of the format, ties to even, subnormals included.
    Raises OverflowError when the rounded value is past the largest finite one. A float32 result is an F32."""
    p, emin, _ = FLOAT_FORMATS[fmt]
    q = Fraction(q)
    if q == 0:
        return _wrap(0.0, fmt)
    a = abs(q)
    # the quantum of the result's last place: 2^(e - (p - 1)) for a normal result, 2^(emin - (p - 1)) below that
    quantum = Fraction(2) ** (max(_floor_log2(a), emin) - (p - 1))
    v = round(a / quantum) * quantum            # Fraction's round is ties to even
    if v > _largest(fmt):
        raise OverflowError(fmt)
    r = float(v)                                 # exact: at most p significant bits, an exponent in range
    return _wrap(-r if q < 0 else r, fmt)


def round_sqrt(a, fmt: str) -> float:
    """The square root of a non-negative rational, correctly rounded ONCE to the format (ties to even)."""
    p, emin, _ = FLOAT_FORMATS[fmt]
    a = Fraction(a)
    if a == 0:
        return _wrap(0.0, fmt)
    # floor(log2 sqrt a) is floor(floor(log2 a) / 2); the result's last place is 2^(that - (p - 1)), or the subnormal one
    quantum_exp = max(_floor_log2(a) // 2, emin) - (p - 1)
    x = a * Fraction(4) ** (-quantum_exp)        # sqrt(a) in units of the last place is sqrt(x)
    f = math.isqrt(x.numerator // x.denominator)  # floor(sqrt x) = isqrt(floor x)
    half = Fraction((2 * f + 1) ** 2, 4)         # the midpoint between f and f + 1, squared
    if x < half:
        n = f
    elif x > half:
        n = f + 1
    else:
        n = f if f % 2 == 0 else f + 1           # an exact tie: even
    return _wrap(float(n * Fraction(2) ** quantum_exp), fmt)


class FloatSize(ValueError):
    """A float32 operation met a binary64 value, or the reverse. Not an undefined t operation: a value reached the
    interpreter at the wrong size, which is a fault of the caller, so it is never caught as Undef."""


def _check_sizes(op: str, x, y) -> None:
    """Raise FloatSize, naming both sizes, when two floats of different sizes meet in one operation."""
    if isinstance(x, float) and isinstance(y, float) and _fmt_of(x) != _fmt_of(y):
        raise FloatSize(f"{op}: a {_fmt_of(x)} met a {_fmt_of(y)} value (binary64 and binary32 never mix; the value "
                        f"reached the interpreter at the wrong size)")


def _float_arith(op: str, x: float, y: float, e) -> float:
    """x op y for two floats of one size: the exact result rounded once to that size, and Undef unless finite."""
    _check_sizes(op, x, y)
    fmt = _fmt_of(x)
    if op == "div" and y == 0.0:
        raise Undef("float division by zero", expr=e)
    q = {"+": Fraction(x) + Fraction(y), "-": Fraction(x) - Fraction(y),
         "*": Fraction(x) * Fraction(y), "div": Fraction(x) / Fraction(y) if y != 0 else None}[op]
    try:
        return round_fraction(q, fmt)
    except OverflowError:
        raise Undef(f"{fmt} {op} overflows", expr=e) from None


# ---------------------------------------------------------------------------
# SPEC.md semantics.
# ---------------------------------------------------------------------------

def ev(e: dict, env: dict, funs: dict, st: St):
    st.tick()
    if "rat" in e:
        # SPEC.md "Exact rationals (v1)" (2026-10-06): an exact rational, Python's Fraction.
        return Fraction(e["rat"][0], e["rat"][1])
    if "int" in e:
        return e["int"]
    if "bool" in e:
        return e["bool"]
    if "var" in e:
        if e["var"] not in env:
            raise Undef(f"unbound {e['var']}", expr=e)
        v = env[e["var"]]
        if v is None:
            raise Undef(f"{e['var']} read before assignment", expr=e)
        return v
    if "old" in e:
        # SPEC.md "Heap (v1)" (PREDICT T46): e in the task's entry state, which the run that set OLD_KEY recorded
        o = env.get(OLD_KEY)
        if o is None:
            raise Budget("old(...) outside a task run that recorded its entry state")
        return ev(e["old"], {**env, **o}, funs, st)
    if "null" in e:
        return NULL
    if "unchanged" in e:
        # SPEC.md "Memory (v1)": the table equals its entry contents outside the exceptions, which read every table
        # at entry and every other name as it is now
        u = e["unchanged"]
        o = env.get(OLD_KEY)
        if o is None:
            raise Budget("unchanged outside a task run that recorded its entry state")
        entry = {**env, **o}
        if "in" in u:
            excluded = set(ev(u["in"], entry, funs, st))
        else:
            excluded = {ev(x, entry, funs, st) for x in u["except"]}
        return env[u["table"]].same_outside(o[u["table"]], excluded)
    if "ite" in e:
        c = e["ite"]
        return ev(c["then" if ev(c["cond"], env, funs, st) else "else"],
                  env, funs, st)
    if "ctor" in e:
        # SPEC.md "Datatypes (v1)" (2026-09-27): {"ctor": {"dtype", "name",
        # "args"}}, a value defined iff every field argument is (every v1
        # constructor is nullary, so `args` is always empty this landing,
        # but the field loop already works for the record case ahead).
        c = e["ctor"]
        args = tuple(ev(a, env, funs, st) for a in c.get("args", []))
        return Ctor(c["dtype"], c["name"], args)
    if "field" in e:
        # SPEC.md "Datatypes (v2): fields" (2026-10-07): Dafny's destructor, defined iff the value was built by a
        # constructor carrying the field (reference manual 5.14.1: its use requires the discriminator)
        fld = e["field"]
        v = ev(fld["of"], env, funs, st)
        names = (funs.get("$fields") or {}).get(v.dtype, {}).get(v.ctor)
        if names is None:
            raise ValueError(f"field {fld['name']!r}: no declaration of {v.dtype}.{v.ctor} in scope")
        if fld["name"] not in names:
            raise Undef(f"{v.dtype}.{v.ctor} has no field {fld['name']}", expr=e)
        return v.args[names.index(fld["name"])]
    if "match" in e:
        # {"match": {"scrutinee", "arms": [{"ctor", "binders", "body"}]}}:
        # non-strict like `ite` -- only the chosen arm's body is evaluated
        # (SPEC.md gate 1's definedness rule: a match is defined iff the
        # scrutinee is and the CHOSEN arm's body is; check_wf already
        # proved every constructor has exactly one arm, so the loop below
        # always finds one).
        m = e["match"]
        v = ev(m["scrutinee"], env, funs, st)
        for arm in m["arms"]:
            if arm["ctor"] == v.ctor:
                sub = dict(env)
                for name, fv in zip(arm.get("binders", []), v.args):
                    sub[name] = fv
                return ev(arm["body"], sub, funs, st)
        raise ValueError(f"match: no arm for constructor {v.ctor!r} "
                         f"(check_wf should have refused this)")
    if "lam" in e:
        return LamV(e["lam"]["vars"], e["lam"]["body"], env, funs, st)
    if "comp" in e:
        # SPEC.md "Comprehensions (v1)" (2026-10-06): the elements (or ints) in order where cond holds, through body
        c = e["comp"]
        if "seq" in c:
            src = ev(c["seq"], env, funs, st)
        else:
            lo, hi = ev(c["lo"], env, funs, st), ev(c["hi"], env, funs, st)
            if hi - lo > MAX_RANGE:
                raise Budget("comprehension range")
            src = tuple(range(lo, hi))
        out = []
        for x in src:
            sub = dict(env)
            sub[c["var"]] = x
            if ev(c["cond"], sub, funs, st) is True:
                out.append(ev(c["body"], sub, funs, st))
        return tuple(out)
    if "forall" in e or "exists" in e:
        kind = "forall" if "forall" in e else "exists"
        q = e[kind]
        if "in" in q:
            # SPEC.md "Quantifiers over a collection" (2026-10-07): the elements of a set (in order) or of a seq
            # (in order, repeats included), the body defined at every one, as over a range
            coll = ev(q["in"], env, funs, st)
            points = _in_order(coll) if isinstance(coll, frozenset) else list(coll)
        else:
            lo = ev(q["lo"], env, funs, st)
            hi = ev(q["hi"], env, funs, st)
            if hi - lo > MAX_RANGE:
                raise Budget("quantifier range")
            points = range(lo, hi)
        acc = kind == "forall"
        # SPEC.md: the body must be defined for EVERY value in [lo, hi), so
        # every point is evaluated even after the result is decided; an empty
        # range decides without the body and is therefore defined.
        for i in points:
            sub = dict(env)
            sub[q["var"]] = i
            v = ev(q["body"], sub, funs, st)
            acc = (acc and v) if kind == "forall" else (acc or v)
        # SPEC.md gate 1: a quantifier denotes a BOOLEAN. Without the cast the
        # accumulator returns the body's own last value, so an int-bodied
        # quantifier would yield an int that Python's == then compares equal
        # to True, the bool/int conflation this oracle must not have.
        return bool(acc)
    if "call" in e:
        c = e["call"]
        f = funs.get(c["fun"])
        if f is None:
            raise Undef(f"no spec_fun {c['fun']}", expr=e)
        args = [ev(a, env, funs, st) for a in c["args"]]
        if len(args) != len(f["params"]):
            # zip() would truncate and return a value for a call t has no
            # meaning for; an oracle must refuse instead of guessing.
            raise ValueError(f"{c['fun']}: {len(args)} args for "
                             f"{len(f['params'])} params")
        sub = {p["name"]: a for p, a in zip(f["params"], args)}
        if "_exec" in f:
            key = None
            if st._memo is not None:
                key = (c["fun"], tuple(map(type, args)), tuple(args))   # the types, because True == 1
                try:
                    if key in st._memo:
                        return st._memo[key]
                except TypeError:                               # an argument Python cannot hash: worked out again
                    key = None
            body, ret = f["_exec"]
            if ret in sub:
                # `sub[ret] = None` below would destroy a parameter of the
                # same name, silently changing what the call computes.
                raise ValueError(f"{c['fun']}: return name {ret!r} collides "
                                 f"with a parameter")
            for rq in f.get("_requires", ()):
                if not ev(rq, dict(sub), funs, st):
                    raise Undef(f"call of {c['fun']} violates its requires",
                                expr=e)
            st.d += 1
            if st.d > MAX_DEPTH:
                st.d -= 1
                raise Budget("self-call depth")
            try:
                sub[ret] = None
                exec_body(body, sub, funs, st)
                if sub[ret] is None:
                    raise Undef("self-call returned no value", expr=e)
                if key is not None:
                    st._memo[key] = sub[ret]
                return sub[ret]
            finally:
                st.d -= 1
        # ROADMAP 13.4, framac-measure, 2026-09-11: a spec_fun's own
        # `decreases`, checked ONLY when the caller opted in
        # (st.check_measures; see St's and MeasureViolation's docstrings).
        # Not covering the "_exec" branch above (a TASK's own body
        # self-recursing, gate 3): no committed task or probe in scope
        # here reaches it through a `decreases`-bearing self-call, and
        # closing it is a separate, unmeasured gap, named rather than
        # silently assumed away.
        if st._memo is not None:
            key = (c["fun"], tuple(map(type, args)), tuple(args))       # the types, because True == 1
            try:
                if key in st._memo:
                    return st._memo[key]
            except TypeError:                                   # an argument Python cannot hash: worked out again
                return ev(f["body"], sub, funs, st)
            st._memo[key] = value = ev(f["body"], sub, funs, st)
            return value
        dec = f.get("decreases")
        if st.check_measures and dec is not None:
            callee_m = _measure_value(ev(dec, sub, funs, st))
            stack = st._measure_stack
            if stack and stack[-1][0] == c["fun"]:
                caller_m = stack[-1][1]
                if caller_m < 0 or not (callee_m < caller_m):
                    raise MeasureViolation(c["fun"], dict(sub),
                                           caller_m, callee_m)
            stack.append((c["fun"], callee_m))
            try:
                return ev(f["body"], sub, funs, st)
            finally:
                stack.pop()
        return ev(f["body"], sub, funs, st)
    op = e["op"]
    if op == "and":
        for a in e["args"]:
            if not ev(a, env, funs, st):
                return False
        return True
    if op == "or":
        for a in e["args"]:
            if ev(a, env, funs, st):
                return True
        return False
    if op == "implies":
        return (not ev(e["args"][0], env, funs, st)
                or bool(ev(e["args"][1], env, funs, st)))
    a = [ev(x, env, funs, st) for x in e["args"]]
    if op == "neg":
        return F32(-a[0]) if isinstance(a[0], F32) else -a[0]    # a float32 stays one: negation is exact
    if op == "not":
        return not a[0]
    if op == "len":
        return len(a[0])
    if op == "at":
        s, i = a
        if isinstance(s, Table):
            # SPEC.md "Memory (v1)": f[p], DEFINED IFF p != null
            if i == NULL:
                raise Undef("read through null", expr=e)
            return s.get(i)
        if isinstance(s, MapV):
            # SPEC.md "Maps (v1)" (2026-10-06): m[k], DEFINED IFF k in m
            if not s.has(i):
                raise Undef(f"key {_j(i)!r} not in the map", expr=e)
            return s.get(i)
        if not (0 <= i < len(s)):
            raise Undef(f"at index {i} outside [0,{len(s)})", expr=e)
        return s[i]
    if op == "update":
        # SPEC.md "Sequences as values" (2026-09-09): s[i := v], the same
        # definedness as `at`; a fresh tuple, never a mutation in place.
        s, i, v = a
        if isinstance(s, MapV):
            return s.put(i, v)     # SPEC.md "Maps (v1)": total
        if not (0 <= i < len(s)):
            raise Undef(f"update index {i} outside [0,{len(s)})", expr=e)
        return s[:i] + (v,) + s[i + 1:]
    if op == "fill":
        # seq(n, v): DEFINED IFF n >= 0. A length past MAX_SEQ decides
        # nothing, like an int past MAX_BITS.
        n, v = a
        if n < 0:
            raise Undef(f"fill length {n} < 0", expr=e)
        if n > MAX_SEQ:
            raise Budget("seq length cap")
        return (v,) * n
    if op == "seq":
        # SPEC.md "Sequences: literals, concatenation, slices" (2026-09-09):
        # [e1, ..., en], every element evaluated, so defined iff all are.
        return tuple(a)
    if op == "slice":
        # s[a..b]: DEFINED IFF 0 <= a <= b <= len(s); the elements a..b-1.
        s, lo, hi = a
        if not (0 <= lo <= hi <= len(s)):
            raise Undef(f"slice bounds [{lo}..{hi}] outside 0 <= a <= b <= {len(s)}", expr=e)
        return tuple(s[lo:hi])
    if op == "pair":
        # SPEC.md "Pairs" (2026-09-10): (a, b), a value defined iff both
        # components are (every argument above is already evaluated).
        return Pair(a[0], a[1])
    if op == "tuple":
        # SPEC.md "Compositional types (v1)" (2026-10-06): (e1, ..., en).
        return Tup(tuple(a))
    if op == "proj":
        # e.k, k >= 2, always defined on a tuple (the index is a literal).
        return a[0].items[a[1]]
    if op == "mapdisp":
        # SPEC.md "Maps (v1)" (2026-10-06): map[k1 := v1, ...], the rightmost of two equal keys wins
        return MapV.of(list(zip(a[0::2], a[1::2])))
    if op == "keys":
        return frozenset(k for k, _ in a[0].items)
    if op == "remove":
        return a[0].drop(a[1])
    if op == "set":
        # SPEC.md "Finite sets" (2026-09-27): {e1, ..., en}, the set of the
        # values (duplicates collapse), every element evaluated above so the
        # display is defined iff all are. A frozenset: hashable (the domain
        # ladders dedup through a set) and `type(v).__name__` is
        # "frozenset", so `_tv` never confuses a set with a seq (a tuple).
        return frozenset(a)
    if op == "in":
        return a[0] in a[1]
    if op == "card":
        return len(a[0])
    if op == "union":
        return a[0] | a[1]
    if op == "inter":
        return a[0] & a[1]
    if op == "diff":
        return a[0] - a[1]
    if op == "fst":
        # p.0: always defined on a pair, or the first component of a tuple
        # (check_wf refuses any other operand before this ever runs).
        return a[0].a if isinstance(a[0], Pair) else a[0].items[0]
    if op == "snd":
        return a[0].b if isinstance(a[0], Pair) else a[0].items[1]
    if op == "split":
        # SPEC.md "The string library" (2026-09-11): split(s) on whitespace
        # runs, split(s, c) on one code point, two arities of one op.
        if len(a) == 1:
            return _str_split_ws(a[0])
        if isinstance(a[1], tuple):
            # SPEC.md "The string library (v2)" (2026-10-06): a sequence separator, DEFINED IFF non-empty
            if not a[1]:
                raise Undef("split with an empty separator", expr=e)
            return _str_split_str(a[0], a[1])
        return _str_split_sep(a[0], a[1])
    if op == "join":
        return _str_join(a[0], a[1])
    if op == "tostr":
        return _str_tostr(a[0])
    if op == "count":
        return _str_count(a[0], a[1])
    if op == "find":
        return _str_find(a[0], a[1])
    if op in ("strip", "lstrip", "rstrip"):
        left, right = op != "rstrip", op != "lstrip"
        if len(a) == 2:
            return _str_strip_chars(a[0], a[1], left, right)   # SPEC.md "The string library (v2)"
        return _str_strip(a[0], left, right)
    if op == "index":
        i = _str_find(a[0], a[1])
        if i < 0:
            raise Undef("index of a part that does not occur", expr=e)
        return i
    if op == "rfind":
        return _str_rfind(a[0], a[1])
    if op == "zfill":
        return _str_zfill(a[0], a[1])
    if op in ("center", "ljust", "rjust"):
        return _str_just(a[0], a[1], a[2] if len(a) == 3 else 32, op[0])
    if op == "capitalize":
        return _str_capitalize(a[0])
    if op == "swapcase":
        return _str_swapcase(a[0])
    if op == "title":
        return _str_title(a[0])
    if op == "isspace":
        return _str_isspace(a[0])
    if op == "isalnum":
        return _str_isalnum(a[0])
    if op == "splitlines":
        return _str_splitlines(a[0])
    if op == "partition":
        if not a[1]:
            raise Undef("partition with an empty separator", expr=e)
        return Tup(_str_partition3(a[0], a[1]))
    if op == "isint":
        return _str_isint(a[0])
    if op == "toint":
        if not _str_isint(a[0]):
            raise Undef("toint of a sequence that is not an integer", expr=e)
        return _str_toint(a[0])
    if op == "replace":
        return _str_replace(a[0], a[1], a[2])
    if op == "lower":
        return _str_lower(a[0])
    if op == "upper":
        return _str_upper(a[0])
    if op == "isdigit":
        return _str_isdigit(a[0])
    if op == "isalpha":
        return _str_isalpha(a[0])
    if op == "isupper":
        return _str_isupper(a[0])
    if op == "islower":
        return _str_islower(a[0])
    if op == "startswith":
        return _str_startswith(a[0], a[1])
    if op == "endswith":
        return _str_endswith(a[0], a[1])
    if op in ("+", "-", "*", "div") and isinstance(a[0], float):
        # SPEC.md "Floats (v1)" and "Floats (v1): binary32": each float operation rounds its exact result once, to
        # the size of its operands (binary64 or binary32), and is DEFINED IFF that result is finite; a zero divisor,
        # an overflow or a NaN has no value, as SPARK makes each a check
        return _float_arith(op, a[0], a[1], e)
    if op == "float":
        # binary64: an int, a real or a float32 (exact), rounded once
        try:
            return round_fraction(a[0], "float")
        except OverflowError:
            raise Undef("float() overflows", expr=e) from None
    if op == "float32":
        # SPEC.md "Floats (v1): binary32": an int, a real or a binary64 rounded once to binary32, undefined past it
        try:
            return round_fraction(a[0], "float32")
        except OverflowError:
            raise Undef("float32() overflows", expr=e) from None
    if op == "sqrt":
        if a[0] < 0.0:
            raise Undef("sqrt of a negative", expr=e)
        return round_sqrt(a[0], _fmt_of(a[0]))   # correctly rounded, to the operand's size
    if op == "+":
        if isinstance(a[0], tuple):
            # s + t on two seqs is concatenation (SPEC.md "Sequences:
            # literals, concatenation, slices"): always defined, the
            # length cap the only limit, as for fill.
            if len(a[0]) + len(a[1]) > MAX_SEQ:
                raise Budget("seq length cap")
            return a[0] + tuple(a[1])
        return _bounded(a[0] + a[1])
    if op == "-":
        return _bounded(a[0] - a[1])
    if op == "*":
        return _bounded(a[0] * a[1])
    if op == "div" and (isinstance(a[0], Fraction) or isinstance(a[1], Fraction)):
        # SPEC.md "Exact rationals (v1)" (2026-10-06): exact division, undefined at a zero divisor as div is.
        if a[1] == 0:
            raise Undef("div by zero", expr=e)
        return Fraction(a[0]) / Fraction(a[1])
    if op in ("min", "max"):
        # SPEC.md "The library (v1)" (2026-10-06): Python's own, exact on ints and Fractions alike; SPEC.md
        # "Reductions (v1)" (2026-10-06): of one argument, the extremum of a non-empty seq
        if len(a) == 1:
            if not a[0]:
                raise Undef(f"{op} of an empty seq", expr=e)
            return (min if op == "min" else max)(a[0])
        _check_sizes(op, a[0], a[1])
        return (min if op == "min" else max)(a[0], a[1])
    if op == "fold":
        # SPEC.md "Higher-order calls (v1)" (2026-10-06): functools.reduce(f, s, init), left to right
        f, acc, s = a
        for x in s:
            st.tick()
            acc = f(acc, x)
        return acc
    if op == "sort_by":
        return tuple(sorted(a[0], key=a[1]))            # Python's sorted: stable
    if op in ("max_by", "min_by"):
        if not a[0]:
            raise Undef(f"{op} of an empty seq", expr=e)
        return (max if op == "max_by" else min)(a[0], key=a[1])   # the first extreme item, as Python's
    if op in ("any", "all"):
        return (any if op == "any" else all)(a[0])   # SPEC.md "Reductions (v1)": Python's own
    if op == "toset":
        return frozenset(a[0])
    if op == "abs":
        return F32(abs(a[0])) if isinstance(a[0], F32) else abs(a[0])
    if op == "sum":
        xs = a[0]
        return sum(xs, Fraction(0)) if any(isinstance(x, Fraction) for x in xs) else sum(xs)
    if op == "gcd":
        return math.gcd(a[0], a[1])       # Euclid on absolute values; gcd(0, 0) == 0, never negative
    if op == "pow":
        if a[1] < 0:
            raise Undef("pow with a negative exponent", expr=e)
        if type(a[0]) is int and abs(a[0]) > 1 and a[1] * (abs(a[0]).bit_length() - 1) > MAX_BITS:
            raise Budget("magnitude cap")    # |b|^e has at least e*(bits(|b|)-1) bits: past the cap before it is built
        return _bounded(a[0] ** a[1])
    if op == "isqrt":
        if a[0] < 0:
            raise Undef("isqrt of a negative", expr=e)
        return math.isqrt(a[0])
    if op == "rev":
        return tuple(reversed(a[0]))
    if op == "sort":
        return tuple(sorted(a[0]))   # SPEC.md "Sorting (v1)" (2026-10-06): Python's own, exact on ints and Fractions
    if op == "toreal":
        return Fraction(a[0])
    if op == "floor":
        return math.floor(a[0])
    if op == "ceil":
        return math.ceil(a[0])
    if op in ("div", "mod"):
        # SPEC.md "Division and modulo" (2026-09-08): Euclidean, the
        # convention SMT-LIB, Dafny, Boogie, Verus, Lean 4 and F* share and
        # the one DafnyBench's own `/` and `%` mean, so the lifter maps them
        # one to one. q = x div y and r = x mod y are the unique integers
        # with x == q * y + r and 0 <= r < |y|. y == 0 is undefined, a
        # definedness obligation every lowering owes, exactly like `at`
        # outside [0, len). Python's % with |y| gives the Euclidean r
        # directly, and the quotient is then exact.
        x, y = a
        if y == 0:
            raise Undef(f"{op} by zero", expr=e)
        r = x % abs(y)
        return r if op == "mod" else _bounded((x - r) // y)
    if op in ("==", "!=", "<", "<=", ">", ">="):
        _check_sizes(op, a[0], a[1])
    if op == "==":
        return a[0] == a[1]
    if op == "!=":
        return a[0] != a[1]
    if op == "<":
        return a[0] < a[1]
    if op == "<=":
        return a[0] <= a[1]
    if op == ">":
        return a[0] > a[1]
    if op == ">=":
        return a[0] >= a[1]
    raise ValueError(f"t has no operator {op!r}")


def exec_body(body: list, env: dict, funs: dict, st: St, hook=None,
              *, trace=None, path=()) -> bool:
    """Run statements for their VALUE only. Invariants and `decreases` are not
    checked here: this interpreter answers "what does the twin compute", and a
    twin whose annotations are broken is exactly what the kernel is asked to
    detect.

    `hook(stmt, env)` fires once on entering a `while` statement, before the
    first guard. invariant_witness needs it to learn what an actual execution puts
    in the variables the loop does not assign; default None leaves behaviour
    unchanged for every other caller.

    Optional `trace(event)` receives copied statement-entry/exit and guard
    states with AST paths. A failed statement has no exit event. Function
    bodies evaluated inside expressions are opaque to this callback; events
    describe this body's statements, not a complete interprocedural trace.
    The callback must not modify interpreter globals or raise exceptions.

    Returns True when a `return` statement (SPEC.md "Early exit",
    2026-09-08) ended the run: the value is in env under the return name,
    and every enclosing block stops. Callers that run a whole body may
    ignore the flag; the nested calls below propagate it."""
    def emit(kind, location, **details):
        if trace is not None:
            trace(dict(kind=kind, path=list(location), state=deepcopy(env),
                       **details))

    for index, s in enumerate(body):
        location = (*path, index)
        st.tick()
        emit("enter", location)
        if "assign" in s:
            name, e = s["assign"]
            env[name] = ev(e, env, funs, st)
        elif "par" in s:
            # SPEC.md "Concurrency (v1)" (PREDICT T47): the iterations in REVERSE order, a second schedule beside the
            # kernels' sequential one; `par-race` makes every schedule compute the same thing, so a disagreement
            # with a kernel would expose a gap in the rule
            w = s["par"]
            lo = ev(w["lo"], env, funs, st)
            hi = ev(w["hi"], env, funs, st)
            for i in reversed(range(lo, hi)):
                env[w["var"]] = i
                exec_body(w["body"], env, funs, st, hook, trace=trace, path=(*location, "par", "body"))
            env.pop(w["var"], None)
        elif "aset" in s:
            # SPEC.md "Heap (v1)" (PREDICT T46): one element written; the array is a seq value replaced whole, which
            # is the same program as writing in place because nothing aliases it
            name, ie, ve = s["aset"]
            cur = env[name]
            i = ev(ie, env, funs, st)
            v = ev(ve, env, funs, st)
            if isinstance(cur, Table):
                # SPEC.md "Memory (v1)": f[p] := v, DEFINED IFF p != null
                if i == NULL:
                    raise Undef("write through null", expr=s)
                env[name] = cur.put(i, v)
                emit("exit", location, returned=False)
                continue
            if not 0 <= i < len(cur):
                raise Undef(f"{name}[{i}] := outside [0,{len(cur)})", expr=s)
            env[name] = tuple(cur[:i]) + (v,) + tuple(cur[i + 1:])
        elif "return" in s:
            name, e = s["return"]
            env[name] = ev(e, env, funs, st)
            emit("exit", location, returned=True)
            return True
        elif "var" in s:
            d = s["var"]
            env[d["name"]] = ev(d["init"], env, funs, st)
        elif "break" in s or "continue" in s:
            kind = "break" if "break" in s else "continue"
            emit("exit", location, loop_exit=kind)
            raise LoopExit(kind)
        elif "if" in s:
            c = s["if"]
            branch = "then" if ev(c["cond"], env, funs, st) else "else"
            emit("guard", location, taken=branch)
            if exec_body(c[branch], env, funs, st, hook,
                         trace=trace, path=(*location, branch)):
                emit("exit", location, returned=True)
                return True
        elif "while" in s:
            w = s["while"]
            if hook is not None:
                hook(s, env)
            it = 0
            dec = w.get("decreases")
            prev_m = None
            # ROADMAP 13.4, framac-measure, 2026-09-11: the loop's OWN
            # variant, checked ONLY when the caller opted in
            # (st.check_measures). The module docstring above still
            # holds for every other caller (default False): "invariants
            # and decreases are not checked here". At each arrival that
            # is about to run the body again, the variant just computed
            # must be non-negative, and (from the second arrival on)
            # strictly below the PREVIOUS arrival's variant -- the same
            # rule ev()'s spec_fun case checks for a recursive call,
            # restated for a loop's iterations instead of a call chain.
            while True:
                guard = ev(w["cond"], env, funs, st)
                emit("guard", location, taken=bool(guard), iteration=it)
                if not guard:
                    break
                if st.check_measures and dec is not None:
                    m = ev(dec, env, funs, st)
                    if m < 0 or (prev_m is not None and not (m < prev_m)):
                        raise MeasureViolation(w, None,
                                               prev_m if prev_m is not None
                                               else m, m)
                    prev_m = m
                try:
                    if exec_body(w["body"], env, funs, st, hook,
                                 trace=trace, path=(*location, "body")):
                        emit("exit", location, returned=True)
                        return True
                except LoopExit as exc:
                    # SPEC.md "Early exits (v1)" (2026-10-06): a break leaves, a continue goes back to the guard
                    if exc.kind == "break":
                        break
                it += 1
                if it > MAX_LOOP:
                    raise Budget("loop cap")
        elif "lemma" in s:
            # SPEC.md "Lemmas (v1)": a lemma call is erased at run time
            # (Dafny reference manual 6.3.3: lemmas are ghost), a no-op.
            pass
        else:
            raise ValueError(f"t has no statement {s!r}")
        emit("exit", location, returned=False)
    return False


def assigned(body: list, out: set | None = None) -> set:
    """Every name `body` assigns, at any depth. This is exactly the set a
    kernel's while rule HAVOCS at the loop header: SPEC.md gate 2 states the
    standard partial-correctness package, under which a variable the loop
    does not assign keeps whatever the straight-line code before the loop
    gave it, and the kernel keeps that fact for free."""
    out = set() if out is None else out
    for s in body:
        if "assign" in s:
            out.add(s["assign"][0])
        elif "aset" in s:
            out.add(s["aset"][0])          # SPEC.md "Heap (v1)": a write changes the array
        elif "par" in s:
            assigned(s["par"]["body"], out)   # SPEC.md "Concurrency (v1)"
        elif "return" in s:
            out.add(s["return"][0])
        elif "var" in s and isinstance(s["var"], dict):
            out.add(s["var"]["name"])
        elif "if" in s:
            assigned(s["if"]["then"], out)
            assigned(s["if"]["else"], out)
        elif "while" in s:
            assigned(s["while"]["body"], out)
    return out


def self_calls(node, name: str) -> bool:
    """Does `node` (any JSON subtree of a task) call `name`?"""
    if isinstance(node, dict):
        c = node.get("call")
        if isinstance(c, dict) and c.get("fun") == name:
            return True
        return any(self_calls(v, name) for v in node.values())
    if isinstance(node, list):
        return any(self_calls(v, name) for v in node)
    return False


def funs_of(task: dict, body: list) -> dict:
    """spec_funs, plus the task itself when `body` self-calls (gate 3). The
    body passed in is the one that DEFINES the function: a twin's self-calls
    resolve to the twin."""
    funs = {f["name"]: f for f in task.get("spec_funs", [])}
    # SPEC.md "Methods (v1)": a method call runs the callee's body by value,
    # after its `requires` is checked at the arguments (Dafny's call rule;
    # a call whose requires is false is undefined, as `at` out of range is).
    # A twin never mutates a method, so the real and the twin share them.
    for m in task.get("methods", []):
        funs[m["name"]] = {"params": m["params"],
                           "_exec": (m["body"], m["returns"][0]["name"]),
                           "_requires": m["requires"]}
    if self_calls(body, task["name"]):
        funs[task["name"]] = {"params": task["params"],
                              "_exec": (body, task["returns"][0]["name"]),
                              "_requires": task.get("requires", [])}
    if task.get("datatypes"):
        # SPEC.md "Datatypes (v2): fields" (2026-10-07): each constructor's field names in order, for `e.f` (ev's
        # "field" case); `$` is not a t name, so the key cannot collide with a spec_fun or method
        funs["$fields"] = {d["name"]: {c["name"]: [f["name"] for f in c.get("fields", [])]
                                       for c in d.get("ctors", [])}
                           for d in task["datatypes"]}
    return funs


def _loops(body: list) -> list:
    """Every `while` node under `body`, pre-order (the same order source
    reads top to bottom): the fixed enumeration `loop_index` below numbers
    against, so a MeasureViolation's `site` (the raw AST node, identity
    matters, not content -- two loops can look alike) turns into a small,
    stable integer for a witness to carry."""
    out = []
    for s in body:
        if "while" in s:
            out.append(s["while"])
            out.extend(_loops(s["while"]["body"]))
        elif "if" in s:
            out.extend(_loops(s["if"]["then"]))
            out.extend(_loops(s["if"]["else"]))
    return out


def loop_index(task: dict, loop: dict) -> int:
    """`loop`'s 0-based position among `task["body"]`'s `while` nodes
    (`_loops`'s pre-order), identity-matched (`is`, not `==`: two
    syntactically identical loops must not collide)."""
    for i, w in enumerate(_loops(task["body"])):
        if w is loop:
            return i
    raise ValueError("loop not found in task body")


# ---------------------------------------------------------------------------
# The bounded domain. Ladders ordered so index 0 is the most witness-dense
# value, because the arity cap trims the tail; CONTENT-DERIVED, because a
# generic ladder misses the constants the task itself talks about (measured:
# with a fixed [-3..5] alphabet, fz_v1scan_085's exit witness needs a sequence
# containing -3, the literal its own ensures compares against, and no
# reachable point of a task-independent seq ladder had one).
# ---------------------------------------------------------------------------

# [-40, 40] as the task report's domain, with +/-10^6 and the 32-bit
# boundaries at index 5-9 rather than after +/-5: an arity-3 task reaches
# only ladder index ~11 within MAX_POINTS, and with the boundaries at 11-15
# fz_v0if_144's collapse-if witness (z = -10^6) was outside the domain and
# the ladder fell through to a weaker operator. Small values are not lost by
# this: `ladders` puts the task's OWN literals in front of the whole list.
INTS = ((0, 1, -1, 2, -2)
        + (10 ** 6, -10 ** 6, 2 ** 31, -2 ** 31 - 1, 2 ** 31 - 1)
        + (3, -3, 4, -4, 5, -5)
        + tuple(v for k in range(6, 41) for v in (k, -k)))

BOOLS = (False, True)

ALPHA = 13              # sequence element alphabet size; 8 through
                        # 2026-09-10, raised to 13 on 2026-09-11 (SPEC.md
                        # "The string library") to fit STR_ALPHA's five
                        # code points ahead of the truncation below without
                        # crowding out the literal-derived witnesses a
                        # non-string seq task still needs.


def rat_literals(node) -> list:
    """Every real literal in a task, as Fractions."""
    out = []
    if isinstance(node, dict):
        if "rat" in node and isinstance(node["rat"], list) and len(node["rat"]) == 2:
            out.append(Fraction(node["rat"][0], node["rat"][1]))
        for v in node.values():
            out += rat_literals(v)
    elif isinstance(node, list):
        for v in node:
            out += rat_literals(v)
    return out


def _real_ladder(ints: tuple, lits: list) -> tuple:
    """SPEC.md "Exact rationals (v1)" (2026-10-06): the witness domain for a real parameter, near first."""
    out = [Fraction(0), Fraction(1), Fraction(-1), Fraction(1, 2), Fraction(-1, 2), Fraction(2), Fraction(-2),
           Fraction(3, 2), Fraction(-3, 2), Fraction(1, 4), Fraction(1, 3), Fraction(2, 3), Fraction(-1, 3)]
    for f in lits:
        out += [f, f + 1, f - 1, f + Fraction(1, 2), f - Fraction(1, 2), f * 2, f / 2]
    out += [Fraction(i) for i in ints]
    return tuple(_dedup(out))


def _dedup(vs):
    out, seen = [], set()
    for v in vs:
        if v not in seen:
            seen.add(v)
            out.append(v)
    return out


def literals(node) -> list[int]:
    """Every integer literal in the task, in pre-order of first appearance,
    the constants the spec and the body actually compare against."""
    out = []
    if isinstance(node, dict):
        if "int" in node and isinstance(node["int"], int):
            out.append(node["int"])
        for v in node.values():
            out += literals(v)
    elif isinstance(node, list):
        for v in node:
            out += literals(v)
    return out


def _seq_ladder(alpha: tuple) -> tuple:
    """Sequences over the task's own alphabet, short first: every length-0 and
    length-1 sequence, then lengths 2-5 in shell order under a per-length cap,
    so the near corner (small indices in every position) comes first."""
    out = [()] + [(a,) for a in alpha]
    out += [c for c in _shell([alpha, alpha], 24)]
    out += [c for c in _shell([alpha, alpha, alpha], 32)]
    quad = [alpha[:4]] * 4
    out += [c for c in _shell(quad, 16)]
    out += [tuple(alpha[:1]) * 5, tuple(alpha[:5])]
    return tuple(_dedup(out))


def _around(lits: list[int]) -> list[int]:
    """Each literal and its two neighbours. A spec that compares against k
    needs k-1, k, k+1 in the domain or `<` and `<=` are indistinguishable;
    measured on fz_v1scan_154, whose exit witness needs a sequence element
    ABOVE the literal 4 and whose alphabet contained no such value."""
    out = []
    for v in lits:
        out += [v, v + 1, v - 1]
    return out


NESTED_ROWS = 8          # row-alphabet size for the outer ladder, the seq
                         # analogue of ALPHA: a nested seq's outer positions
                         # draw from this many distinct small rows.


def _nested_seq_ladder(rows: tuple) -> tuple:
    """SPEC.md "Nested sequences" (2026-09-10): `{"seq": "seq"}`, a finite
    seq whose elements are seqs of ints. Built by calling `_seq_ladder`
    ITSELF with `rows` (already-enumerated small seqs) standing in for the
    int alphabet it usually takes: that function's short-first, shell-
    ordered construction does not care what its alphabet's elements ARE,
    only that they are hashable and few, so it gives small outer lengths
    over small rows for exactly the reason it gives small lengths over
    small ints, with no new algorithm. `rows[:NESTED_ROWS]` caps the row
    alphabet the same way `ALPHA` caps the int one, so the outer ladder's
    own internal shell caps (24, 32, 16) stay meaningful rather than
    building a product over dozens of rows most of which are redundant at
    this domain's size."""
    return _seq_ladder(rows[:NESTED_ROWS])


STR_ALPHA = (32, 97, 101, 65, 48)   # space, 'a', 'e', 'A', '0': added
                                     # 2026-09-11 for SPEC.md "The string
                                     # library" so split (needs a
                                     # whitespace run to separate on) and
                                     # the predicates isdigit/isalpha/
                                     # isupper/islower (each need a
                                     # witness that is one and one that
                                     # is not) have inputs where the
                                     # answer is not vacuous; without
                                     # this the seq alphabet was only
                                     # small ints and every string-lib
                                     # predicate was constant on the
                                     # whole witness domain.


def ladders(task: dict) -> dict:
    lits = literals(task)
    ints = tuple(_dedup([0, 1, -1] + _around(lits) + list(INTS)))
    # STR_ALPHA is appended LAST, not spliced in earlier: _seq_ladder builds
    # combinations by ALPHABET INDEX (shell order over positions), so
    # inserting new entries before the literal-derived ones would shift
    # every existing task's alphabet indices and could silently change
    # which witness a pre-2026-09-11 task's twin ladder finds first --
    # exactly the kind of regression this file has no test for except by
    # re-deriving it. Appending after `[2, -2, 3, -3]` keeps the first 8
    # dedup'd entries BYTE-IDENTICAL to ALPHA's old value of 8, so every
    # committed task's already-documented witness (divmod_pair, min_max,
    # swap_rows, row_max_len) is unchanged; verified 2026-09-11 by
    # re-running harness.twin_cached on each and comparing to SPEC.md's
    # committed witness text.
    alpha = tuple(_dedup([0, 1, -1] + _around(lits)
                         + [2, -2, 3, -3] + list(STR_ALPHA))[:ALPHA])
    seqs = _seq_ladder(alpha)
    lad = {"int": ints, "seq": seqs, "bool": BOOLS,
          # SPEC.md "Exact rationals (v1)" (2026-10-06): the ints as reals, the halves, thirds and quarters
          # between the small ones, and each real literal with its neighbours at a half, near first.
          "real": _real_ladder(ints, rat_literals(task)),
          # SPEC.md "Floats (v1)" (2026-10-07): small values and halves first, then a value that needs rounding,
          # the largest finite doubles (an overflow twin's witness) and a subnormal-scale one
          "float": (0.0, 1.0, -1.0, 0.5, 2.0, -0.5, -2.0, 3.0, 0.1, 1.5, 10.0, 1e308, -1e308, 1e-300),
          # SPEC.md "Floats (v1): binary32": binary32 values only (each a float32 by its class): small values and
          # halves, 0.1 as binary32, 2^24 with the next binary32 step above it, the largest finite value and its
          # negation (an overflow's witness), the smallest normal and the smallest subnormal
          "float32": tuple(F32(v) for v in (0.0, 1.0, -1.0, 0.5, 2.0, -0.5, -2.0, 3.0, 0.100000001490116119384765625,
                                             1.5, 10.0, 16777216.0, 16777218.0, (2 ** 24 - 1) * 2.0 ** 104,
                                             -(2 ** 24 - 1) * 2.0 ** 104, 2.0 ** -126, 2.0 ** -149)),
          "nested_seq": _nested_seq_ladder(seqs),
          # SPEC.md "Finite sets" (2026-09-27): the seq ladder's tuples
          # read as sets, duplicates collapsed, so the near corner (the
          # empty set, then the singletons) comes first as it does for seqs.
          "set": tuple(_dedup([frozenset(t) for t in seqs])),
          # SPEC.md "Memory (v1)": null and a few refs; a few tables of each row type, for a name that no built
          # world covers
          "ref": (NULL, Ref(1), Ref(2), Ref(3)),
          "table": (Table(0), Table(1), Table.of(0, {Ref(1): 1, Ref(2): 2})),
          "table<ref>": (Table(NULL), Table.of(NULL, {Ref(1): Ref(2)}), Table.of(NULL, {Ref(1): Ref(1)}))}
    # SPEC.md "Datatypes (v1)" (2026-09-27): a datatype's domain is finite
    # and small by construction (it is exactly its declared constructors,
    # v1's enum shape carrying no fields), so, unlike int/seq/set, the
    # WHOLE domain is the ladder -- declaration order, not a near-to-far
    # search, since there is no such thing as one enum value being
    # "closer" to another. Keyed by name (not by a single "datatype" slot,
    # the way "int"/"seq" are): a task may declare more than one datatype,
    # each with its own domain.
    for d in task.get("datatypes", []):
        ctors = d.get("ctors", [])
        if isinstance(d.get("name"), str) and isinstance(ctors, list):
            vals = []
            for c in ctors:
                if not (isinstance(c, dict) and isinstance(c.get("name"), str)):
                    continue
                fields = c.get("fields") or []
                if not fields:
                    vals.append(Ctor(d["name"], c["name"], ()))
                    continue
                if any(isinstance(f["type"], dict) for f in fields):
                    continue   # a constructor with a datatype field: the rounds below
                # SPEC.md "Datatypes (v2): fields" (2026-10-07): a constructor with fields enters the ladder with
                # its fields drawn from the near corner of their own ladders (the first few ints, both bools, the
                # first few seqs), combined in shell order and capped, as a pair's ladder combines its components
                vals.extend(_ctor_values(d["name"], c["name"], [tuple(lad[f["type"]][:DT_FIELD_NEAR]) for f in fields]))
            # SPEC.md "Datatypes (v3): recursion" (2026-10-07): a constructor with a datatype field enters in rounds,
            # each drawing that field from the values so far (this datatype's, or an earlier one's whole ladder),
            # so the ladder holds every value up to depth DT_DEPTH near the corner, smallest first
            rec = [c for c in ctors if isinstance(c, dict) and any(isinstance(f["type"], dict) for f in c.get("fields") or [])]
            for _ in range(DT_DEPTH if rec else 0):
                so_far = tuple(vals)
                for c in rec:
                    cols = [tuple((so_far if f["type"] == {"datatype": d["name"]}
                                   else lad[f"datatype:{f['type']['datatype']}"] if isinstance(f["type"], dict)
                                   else lad[f["type"]])[:DT_FIELD_NEAR]) for f in c["fields"]]
                    vals.extend(v for v in _ctor_values(d["name"], c["name"], cols) if v not in vals)
            if rec:
                # SPEC.md "Datatypes (v3): recursion": after the near corner, every shape of up to DT_SHAPE_NODES
                # recursive constructors, its int fields labelled 0, 1, 2, ... in order (the first datatype field's
                # subtree, the node's own ints, then the rest): a binary tree so labelled is a search tree with
                # distinct keys, the input a BST contract's requires asks for and the near corner almost never has
                vals.extend(v for v in _labelled_shapes(d, ctors, lad) if v not in vals)
            lad[f"datatype:{d['name']}"] = tuple(vals)
    return lad


DT_FIELD_NEAR = 3        # values per field drawn from its own ladder (SPEC.md "Datatypes (v2): fields")
DT_CTOR_CAP = 12         # values per constructor with fields, the near corner first
DT_DEPTH = 2             # rounds of a recursive constructor over the values so far (SPEC.md "Datatypes (v3)")


DT_SHAPE_NODES = 5       # the labelled shapes' size bound, in recursive constructors (SPEC.md "Datatypes (v3)")
DT_SHAPE_CAP = 80        # labelled shapes per datatype, smallest first


def _labelled_shapes(d: dict, ctors: list, lad: dict) -> list:
    """Every shape of up to DT_SHAPE_NODES recursive constructors over the first base constructor, int fields
    labelled in order (see the ladder's note), other non-datatype fields at their ladder's first value; at most
    DT_SHAPE_CAP, fewest nodes first."""
    name = d["name"]
    base = next((c for c in ctors if isinstance(c, dict)
                 and not any(f["type"] == {"datatype": name} for f in c.get("fields") or [])), None)
    recs = [c for c in ctors if isinstance(c, dict) and any(f["type"] == {"datatype": name} for f in c.get("fields") or [])]
    if base is None or not recs or any(isinstance(f["type"], dict) and f["type"] != {"datatype": name}
                                       for c in [base] + recs for f in c.get("fields") or []):
        return []

    def first(t):
        col = lad.get(t) if isinstance(t, str) else None
        return col[0] if col else None

    def base_val():
        return Ctor(name, base["name"], tuple(first(f["type"]) for f in base.get("fields") or []))

    def shapes(n):
        """Unlabelled shapes with exactly n recursive nodes, as nested (ctor, [children]) tuples."""
        if n == 0:
            return [None]
        out = []
        for c in recs:
            k = sum(1 for f in c["fields"] if f["type"] == {"datatype": name})
            for split in _compositions(n - 1, k):
                for kids in _product([shapes(m) for m in split]):
                    out.append((c, kids))
                    if len(out) > DT_SHAPE_CAP:
                        return out
        return out

    def label(sh, nxt):
        if sh is None:
            return base_val()
        c, kids = sh
        kids = list(kids)
        args, first_dt, fields = [], True, c["fields"]
        built = {}
        # in order: the first datatype field's subtree, then the ints, then the remaining subtrees
        dt_idx = [i for i, f in enumerate(fields) if f["type"] == {"datatype": name}]
        if dt_idx:
            built[dt_idx[0]] = label(kids[0], nxt)
        for i, f in enumerate(fields):
            if f["type"] == "int":
                built[i] = nxt[0]
                nxt[0] += 1
            elif f["type"] != {"datatype": name}:
                built[i] = first(f["type"])
        for j, i in enumerate(dt_idx[1:], start=1):
            built[i] = label(kids[j], nxt)
        return Ctor(name, c["name"], tuple(built[i] for i in range(len(fields))))

    out = []
    for n in range(1, DT_SHAPE_NODES + 1):
        for sh in shapes(n):
            out.append(label(sh, [0]))
            if len(out) >= DT_SHAPE_CAP:
                return out + _bool_variants(out, name, recs)
    return out + _bool_variants(out, name, recs)


DT_BOOL_VARIANTS_CAP = 3 * DT_SHAPE_CAP   # bool variants of the labelled shapes (_bool_variants)


def _bool_variants(shapes: list, name: str, recs: list) -> list:
    """SPEC.md "Datatypes (v3): recursion" (PREDICT T38): a labelled shape fixes every bool field at its ladder's first
    value, so a red-black node is always black and no shape meets a red-child precondition (measured on
    llrbt_rotate_left: no input satisfied `requires`). For a recursive constructor with a bool field, each shape
    also enters with one node's bools flipped, every node in turn, then with all of them flipped; after the plain
    shapes, so their order is unchanged, and capped. Empty for every other datatype."""
    if not any(f["type"] == "bool" for c in recs for f in c.get("fields") or []):
        return []

    def flip(v, k, cnt, every):
        if not isinstance(v, Ctor) or v.dtype != name:
            return v
        mine = cnt[0]
        cnt[0] += 1
        fields = next(c for c in recs if c["name"] == v.ctor)["fields"] if any(c["name"] == v.ctor for c in recs) \
            else []
        args = []
        for i, a in enumerate(v.args):
            ty = fields[i]["type"] if i < len(fields) else None
            if ty == "bool" and (every or mine == k):
                args.append(not a)
            elif ty == {"datatype": name}:
                args.append(flip(a, k, cnt, every))
            else:
                args.append(a)
        return Ctor(v.dtype, v.ctor, tuple(args))

    def nodes(v) -> int:
        if not isinstance(v, Ctor) or v.dtype != name:
            return 0
        return (1 if any(c["name"] == v.ctor for c in recs) else 0) + sum(nodes(a) for a in v.args)

    out = []
    for v in shapes:
        for k in range(nodes(v)):
            out.append(flip(v, k, [0], False))
        out.append(flip(v, -1, [0], True))
        if len(out) >= DT_BOOL_VARIANTS_CAP:
            break
    seen = set(shapes)
    return [v for v in dict.fromkeys(out) if v not in seen][:DT_BOOL_VARIANTS_CAP]


def _compositions(total: int, parts: int):
    """Every way to write `total` as an ordered sum of `parts` non-negative ints."""
    if parts == 0:
        if total == 0:
            yield ()
        return
    for i in range(total + 1):
        for rest in _compositions(total - i, parts - 1):
            yield (i,) + rest


def _product(cols: list):
    out = [()]
    for col in cols:
        out = [p + (x,) for p in out for x in col]
    return out


def ctor_size(v) -> int:
    """The number of constructors in a datatype value (SPEC.md "Datatypes (v3): recursion"): a structural descent
    lowers it, so it is the interpreter's measure for a datatype `decreases`."""
    if isinstance(v, Ctor):
        return 1 + sum(ctor_size(a) for a in v.args)
    return 0


def _measure_value(m):
    return ctor_size(m) if isinstance(m, Ctor) else m


def _ctor_values(dtype: str, cname: str, cols: list) -> list:
    """Constructor values over the given field columns, in shell order, capped at DT_CTOR_CAP."""
    combos = [()]
    for col in cols:
        combos = [cmb + (x,) for cmb in combos for x in col]
    combos.sort(key=lambda cmb: sum(_shell_rank(x, cols[i]) for i, x in enumerate(cmb)))
    return [Ctor(dtype, cname, cmb) for cmb in combos[:DT_CTOR_CAP]]


def _shell_rank(x, col: tuple) -> int:
    """A field value's position in its own ladder column, the shell order a combination is ranked by."""
    return col.index(x)


PAIR_SHELL = 24          # 2-argument shell cap, the same magnitude
                         # _seq_ladder gives its own 2-tuples.


def _ladder(lad: dict, ty) -> tuple:
    """The value ladder for type `ty`: "int"/"bool"/"seq" index `lad`
    directly; a pair type `{"pair": [T1, T2]}` (SPEC.md "Pairs", 2026-09-10)
    is built by combining the two component ladders in shell order, so the
    near corner (both components small) comes first, exactly as
    `_seq_ladder` orders sequences and for the same reason: the arity cap
    below trims the far corner of the product, not the near one. T1 and T2
    are always base types (no pair of pairs), so this does not recurse.

    SPEC.md "Nested sequences" (2026-09-10) adds the other dict-shaped
    type, `{"seq": "seq"}`: `lad["nested_seq"]` is precomputed once in
    `ladders()` above rather than rebuilt per lookup, since (unlike a pair,
    whose two component types vary task to task) there is exactly one
    nested-seq type in v1, so one ladder serves every param, return and
    local of it in a task."""
    if isinstance(ty, dict):
        if "table" in ty:
            return lad["table<ref>"]
        if "pair" in ty:
            t1, t2 = ty["pair"]
            return tuple(_dedup([Pair(a, b) for a, b in
                                 _shell([_ladder(lad, t1), _ladder(lad, t2)], PAIR_SHELL)]))
        if "tuple" in ty:
            # SPEC.md "Compositional types (v1)" (2026-10-06): the components'
            # ladders in shell order, as the pair's, under the same cap.
            comps = [_ladder(lad, t) for t in ty["tuple"]]
            return tuple(_dedup([Tup(tuple(c)) for c in _shell(comps, PAIR_SHELL)]))
        if "datatype" in ty:
            # SPEC.md "Datatypes (v1)": the whole (small, finite) domain,
            # precomputed once per task in `ladders()` above.
            return lad[f"datatype:{ty['datatype']}"]
        if ty == {"seq": "seq"}:
            return lad["nested_seq"]
        if "seq" in ty:
            # SPEC.md "Compositional types (v1)": the seq ladder over the
            # element type's own ladder, short first, the element alphabet
            # capped as the nested seq's row alphabet is (NESTED_ROWS).
            return _seq_ladder(tuple(_ladder(lad, ty["seq"])[:NESTED_ROWS]))
        if "set" in ty:
            # the same seqs read as sets, duplicates collapsed, as for ints.
            return tuple(_dedup([frozenset(t) for t in
                                 _seq_ladder(tuple(_ladder(lad, ty["set"])[:NESTED_ROWS]))]))
        if "map" in ty:
            # SPEC.md "Maps (v1)" (2026-10-06): every map over the first three keys of K's ladder and the first
            # two values of V's, the empty map first, then by the number of keys.
            import itertools
            ks = list(_ladder(lad, ty["map"][0])[:3])
            vs = list(_ladder(lad, ty["map"][1])[:2])
            out = []
            for n in range(0, len(ks) + 1):
                for keys in itertools.combinations(ks, n):
                    for vals in itertools.product(vs, repeat=n):
                        out.append(MapV.of(list(zip(keys, vals))))
            return tuple(_dedup(out))
    if ty == "array":
        return lad["seq"]                  # SPEC.md "Heap (v1)": an array's input is a seq of ints
    return lad[ty]


def _shell(lists: list, limit: int):
    """Cartesian product in shell order: every tuple whose largest ladder
    index is d, for d ascending. Lexicographic order would hold the first
    parameter at its first value for the whole cap and never reach a witness
    that needs two parameters to move."""
    if not lists:
        yield ()
        return
    n = 0
    for d in range(max(len(x) for x in lists)):
        for combo in itertools.product(*[range(min(d + 1, len(x)))
                                         for x in lists]):
            if max(combo) != d:
                continue
            yield tuple(lists[k][c] for k, c in enumerate(combo))
            n += 1
            if n >= limit:
                return


# The paths the worlds of a task with tables are built from: distinct refs, shortest first.
WORLD_PATHS = ((Ref(1), Ref(2)), (Ref(1), Ref(2), Ref(3)), (Ref(1),), (), (Ref(3), Ref(1), Ref(2)),
               (Ref(1), Ref(2), Ref(3), Ref(4)))
FRESH_REF = Ref(9)           # on none of the paths


def _links(path: tuple, end) -> Table:
    """The table<ref> that chains `path` and ends in `end`."""
    return Table.of(NULL, {p: q for p, q in zip(path, path[1:] + (end,))})


def _world_column(lad: dict, ty, path: tuple) -> tuple:
    """The values a name of type ty takes in the world built on `path`. The first is the one a contract about a
    linked path expects; the rest hold aliasing, null and cycles."""
    head = path[0] if path else NULL
    if ty == {"table": "ref"}:
        tables = [_links(path, NULL), Table(NULL)]
        if path:
            tables += [_links(path, head), _links(path, path[-1]), _links(path, FRESH_REF),
                       _links(tuple(reversed(path)), NULL), Table(head)]
        return tuple(_dedup(tables))
    if ty == "table":
        lits = [v for v in lad["int"][:6]]
        return tuple(_dedup([Table.of(0, {p: k + 1 for k, p in enumerate(path)}), Table(0),
                             Table.of(-9, {p: -40 - k for k, p in enumerate(path)}),
                             Table.of(0, {p: -(k + 1) for k, p in enumerate(path)}), Table(1),
                             Table.of(7, {p: 3 * k - 4 for k, p in enumerate(path)})]
                            + [Table.of(0, {p: v for p in path}) for v in lits]))
    if ty == "ref":
        return tuple(_dedup([head, NULL] + list(path[1:]) + [FRESH_REF, Ref(1)]))
    if ty == {"seq": "ref"}:
        return tuple(_dedup([path, (), path[:1] + (NULL,) + path[1:], path[1:], path[:-1], tuple(reversed(path)),
                             path + path[:1]]))
    return tuple(_ladder(lad, ty)[:8])


def _worlds(task: dict, names: list, limit: int):
    """Points for names among which there are tables: a path first, the tables, refs and ref sequences built from
    it, one point of each world in turn. `requires` is checked by the caller, as written."""
    lad = ladders(task)

    def one(path):
        yield from _shell([_world_column(lad, ty, path) for _, ty in names], limit)
    worlds = [one(path) for path in WORLD_PATHS]
    seen: set = set()
    given = 0
    while worlds and given < limit:
        for w in list(worlds):
            combo = next(w, None)
            if combo is None:
                worlds.remove(w)
                continue
            key = tuple(_tv(v) for v in combo)
            if key in seen:
                continue
            seen.add(key)
            yield {n: v for (n, _), v in zip(names, combo)}
            given += 1
            if given >= limit:
                return


def domain(task: dict, names: list[tuple[str, str]],
           limit: int = MAX_POINTS):
    """All assignments to `names` (a list of (name, type)) from `task`'s
    ladders, capped at `limit` points in shell order."""
    if any(is_table_type(ty) for _, ty in names):
        yield from _worlds(task, names, limit)
        return
    lad = ladders(task)
    lists = [_ladder(lad, ty) for _, ty in names]
    for combo in _shell(lists, limit):
        yield {n: v for (n, _), v in zip(names, combo)}


def _names(task: dict) -> list[tuple[str, str]]:
    return [(p["name"], p["type"]) for p in task["params"]]


def _t_text(x) -> str:
    """A shown value (_j's output) in t's surface notation: bools as `true`/`false`, lists as `[a, b]`."""
    if isinstance(x, bool):
        return "true" if x else "false"
    if isinstance(x, list):
        return "[%s]" % ", ".join(_t_text(y) for y in x)
    return str(x)


def _j(v):
    if isinstance(v, Ref):
        return "null" if v == NULL else f"ref{v.n}"
    if isinstance(v, Table):
        # the default, then each ref that holds something else
        return [["default", _j(v.default)]] + [[_j(k), _j(x)] for k, x in v.items]
    if isinstance(v, Fraction):
        # SPEC.md "Exact rationals (v1)": shown as n/d in lowest terms.
        return f"{v.numerator}/{v.denominator}"
    if isinstance(v, Ctor):
        # SPEC.md "Datatypes (v1)": shown as "Dtype.Ctor(field, ...)", the
        # surface notation for the value (empty parens omitted, v1's enum
        # shape); recursing on fields the same way Pair recurses on its
        # two components, for the record case ahead.
        if v.args:
            # SPEC.md "Datatypes (v2): fields": each field in t's own notation (`true`, not Python's `True`), so
            # that surface.parse_expr reads the shown value back, as every certificate does
            return f"{v.dtype}.{v.ctor}(%s)" % ", ".join(_t_text(_j(a)) for a in v.args)
        return f"{v.dtype}.{v.ctor}"
    if isinstance(v, Pair):
        # SPEC.md "Pairs": shown as a 2-list, recursing so a seq component
        # (itself a tuple) prints as a list too rather than as a raw tuple.
        return [_j(v.a), _j(v.b)]
    if isinstance(v, Tup):
        # SPEC.md "Compositional types (v1)": a tuple is shown as the list of its components.
        return [_j(x) for x in v.items]
    if isinstance(v, MapV):
        # SPEC.md "Maps (v1)" (2026-10-06): shown as its list of [key, value] pairs, in the map's own key order
        return [[_j(k), _j(x)] for k, x in v.items]
    if isinstance(v, frozenset):
        # SPEC.md "Finite sets" (2026-09-27): shown as its sorted list; the
        # declared type says it is a set, as it says a pair's 2-list is a pair.
        # Elements of a compound type are shown as `_j` shows them and sorted
        # by that rendering, so the order is deterministic.
        return sorted((_j(x) for x in v), key=repr)
    if isinstance(v, tuple):
        # SPEC.md "Nested sequences" (2026-09-10): a row is itself a tuple,
        # so a bare `list(v)` here would print a nested seq as a list of
        # TUPLES, not the list of lists its own type is shown as elsewhere
        # (a pair's seq component, just above). Recursing one call per
        # element costs nothing extra for a plain (unnested) seq, since
        # `_j` on an int or bool falls straight through to the line below.
        return [_j(x) for x in v]
    return v


def _no_signed_zero(tv):
    """A tagged value with every float -0.0 read as 0.0 (the two are one key, so their renderings must agree) and
    every frozenset rendered in a fixed order; for ordering only, never for equality."""
    if isinstance(tv, tuple):
        return tuple(_no_signed_zero(x) for x in tv)
    if isinstance(tv, frozenset):
        return ("frozenset", tuple(sorted((_no_signed_zero(x) for x in tv), key=repr)))
    if isinstance(tv, float) and tv == 0.0:
        return 0.0
    return tv


def _order_key(tv) -> str:
    """A total order on tagged values, for the orderings of maps and sets: the rendering of the tagged value."""
    return repr(_no_signed_zero(tv))


def _in_order(s: frozenset) -> list:
    """A set's elements in order: Python's own order when every element has one, else (pairs, tuples, maps, mixed
    shapes, which have no `<`) the order of their tagged renderings, total over every t value."""
    try:
        return sorted(s)
    except TypeError:
        return sorted(s, key=lambda v: _order_key(_tv(v)))


def as_declared(v, ty):
    """`v` read at the declared t type `ty`: an int where the type says real is that real (Python's `sum` of an
    empty seq is the int 0 whatever the seq's element type), recursively through seqs, sets, pairs, tuples and
    maps. Anything else is returned as it is; `_tv` then keeps int and bool and the shapes apart."""
    try:
        if ty == "real":
            return Fraction(v) if type(v) is int else v
        if ty == "float32" and isinstance(v, float) and not isinstance(v, F32):
            return F32(v)                      # a binary32 read at its declared size keeps that size
        if isinstance(ty, dict):
            if "seq" in ty and isinstance(v, tuple):
                return tuple(as_declared(x, ty["seq"]) for x in v)
            if "set" in ty and isinstance(v, frozenset):
                return frozenset(as_declared(x, ty["set"]) for x in v)
            if "pair" in ty and isinstance(v, Pair):
                return Pair(as_declared(v.a, ty["pair"][0]), as_declared(v.b, ty["pair"][1]))
            if "tuple" in ty and isinstance(v, Tup):
                return Tup(tuple(as_declared(x, t) for x, t in zip(v.items, ty["tuple"])))
            if "map" in ty and isinstance(v, MapV):
                return MapV.of((as_declared(k, ty["map"][0]), as_declared(x, ty["map"][1])) for k, x in v.items)
    except (TypeError, ValueError, IndexError, KeyError):
        pass
    return v


def _tv(v):
    """A value tagged with its t TYPE. Python makes True == 1, so a bare `!=`
    would call a bool-returning twin and an int-returning real body equal and
    silently drop the witness; SPEC.md gate 1 keeps int and bool distinct.
    A Pair's `type(v).__name__` is "Pair", never "tuple", so this keeps a
    pair distinct from a same-shaped seq for the same reason (SPEC.md
    "Pairs": "the runtime value of a pair must be DISTINCT from a seq")."""
    if isinstance(v, bool):
        return ("bool", v)
    # SPEC.md "Compositional types (v1)" (2026-10-06): the tag reaches every
    # depth, so a seq of bools and a seq of ints (True == 1 in Python) or a
    # set of pairs and a set of same-shaped seqs never compare equal.
    if isinstance(v, tuple):
        return ("tuple", tuple(_tv(x) for x in v))
    if isinstance(v, Pair):
        return ("Pair", _tv(v.a), _tv(v.b))
    if isinstance(v, Tup):
        return ("Tup", tuple(_tv(x) for x in v.items))
    if isinstance(v, frozenset):
        return ("frozenset", frozenset(_tv(x) for x in v))
    if isinstance(v, MapV):
        return ("MapV", tuple((_tv(k), _tv(x)) for k, x in v.items))
    return (type(v).__name__, v)


def _shown(env: dict) -> dict:
    return {k: _j(v) for k, v in env.items()}


# ---------------------------------------------------------------------------
# Witnesses.
# ---------------------------------------------------------------------------

class Reference:
    """The real body's value on each domain point, computed once and reused
    for every candidate twin: harness.make_twin walks a ladder of operators
    and re-running the real body per candidate dominated the search."""

    def __init__(self, task: dict, limit: int = MAX_POINTS):
        self.task = task
        self.ret = task["returns"][0]["name"]
        self.funs = funs_of(task, task["body"])
        self.points: list[tuple[dict, object]] = []
        self.arrays = heap_arrays(task)      # SPEC.md "Heap (v1)"
        self.mods = heap_mods(task)
        self.heaps: list[dict] = []          # each point's final contents of the modified arrays
        self.n_req = 0        # points satisfying `requires`; 0 separates a
                              # vacuous precondition from a body that never
                              # returns a value (probes fz_p_vac_unsat and
                              # fz_p_at_body respectively).
        self.n_domain = 0     # every point tried, whatever `requires` did
                              # with it; the denominator `req_undef` below
                              # is measured against.
        self.req_undef = 0    # points where `requires` ITSELF raised Undef
                              # (e.g. a `div`/`mod` by zero inside requires,
                              # ROADMAP 13.4, 2026-09-11): distinct from a
                              # point where requires evaluated cleanly to
                              # False. `req_undef == n_domain > 0` (and
                              # n_req == 0) means requires is undefined at
                              # EVERY type-correct input tried, not merely
                              # narrowed to nothing -- SPEC.md's "Undefined
                              # requires (normative)" DEFECTIVE case, a
                              # different refusal from a well-defined but
                              # unsatisfiable requires (fz_p_vac_unsat,
                              # fz_p_vac_range).
        req = task.get("requires", [])
        for env0 in domain(task, _names(task), limit):
            self.n_domain += 1
            st = St()
            try:
                sat = all(ev(c, env0, self.funs, st) for c in req)
            except Undef:
                self.req_undef += 1
                continue          # requires itself has no value here
            except (Budget, RecursionError):
                continue          # undecided, so it witnesses nothing
            if not sat:
                continue
            self.n_req += 1
            env = self._start(env0)
            try:
                exec_body(task["body"], env, self.funs, st)
                v = env[self.ret]
                if v is None:
                    continue          # a path that assigns nothing: no value
            except (Undef, Budget, RecursionError):
                continue              # undecided, so it witnesses nothing
            self.points.append((env0, v))
            self.heaps.append(self._heap(env))

    def _start(self, env0: dict) -> dict:
        """The env a run starts from: the inputs, the return unassigned and, for a task with arrays (SPEC.md "Heap
        (v1)"), their entry contents for old(e)."""
        env = dict(env0)
        env[self.ret] = None
        if self.arrays:
            env[OLD_KEY] = {a: env0[a] for a in self.arrays}
        return env

    def _heap(self, env: dict) -> dict:
        return {a: env[a] for a in self.mods}

    def _breaks_ensures(self, env0: dict, got, heap: dict | None = None) -> bool | None:
        """Does the twin's value actually FALSIFY `ensures` here? True is the
        only thing that forces a sound kernel to refute; a value that merely
        DIFFERS may still satisfy a loose spec (abs's twin returns -x, which
        is a different value at x=1 and also violates `r >= 0`; a spec of
        `r == x or r == -x` alone it would not violate). None when the
        question could not be decided within budget."""
        env = dict(env0)
        env[self.ret] = got
        if self.arrays:
            env[OLD_KEY] = {a: env0[a] for a in self.arrays}   # SPEC.md "Heap (v1)"
            env.update(heap or {})
        st = St()
        try:
            for c in self.task["ensures"]:
                if not ev(c, env, self.funs, st):
                    return True
            return False
        except Undef:
            return True           # an ensures with no value is not satisfied
        except (Budget, RecursionError):
            return None

    def witness(self, twin_body: list) -> dict | None:
        """First domain point where the twin disagrees with the real body,
        or None. A twin that is UNDEFINED where the real body has a value
        counts: SPEC.md makes every lowering discharge definedness or
        abstain, so that difference is one a kernel must see.

        SPEC.md "The twins" defines the witness as a VALUE DIFFERENCE, and
        that is what this returns, unchanged. `_ens` records separately
        whether the twin's value also falsifies `ensures` at that point,
        because only that is grounds for saying a kernel MUST refute; see
        refuting_witness, which searches for one."""
        funs = funs_of(self.task, twin_body)
        for k, (env0, real) in enumerate(self.points):
            st = St()
            env = self._start(env0)
            try:
                exec_body(twin_body, env, funs, st)
                got = env[self.ret]
            except Undef as u:
                w = _shown(env0)
                w.update(_kind="undefined", _real=_j(real), _twin=str(u),
                         _ens=True)   # no value at all cannot satisfy ensures
                self._heap_fields(w, k, None)
                return w
            except (Budget, RecursionError):
                continue
            gh = self._heap(env)
            rty = self.task["returns"][0]["type"]
            if got is None or _tv(as_declared(got, rty)) != _tv(as_declared(real, rty)) or self._heap_differs(gh, k):
                w = _shown(env0)
                w.update(_kind="value", _real=_j(real),
                         _twin="no value" if got is None else _j(got),
                         _ens=(True if got is None
                               else self._breaks_ensures(env0, got, gh)))
                self._heap_fields(w, k, gh)
                return w
        return None

    def _heap_differs(self, gh: dict, k: int) -> bool:
        return bool(self.mods) and {a: _tv(v) for a, v in gh.items()} != {a: _tv(v) for a, v in self.heaps[k].items()}

    def _heap_fields(self, w: dict, k: int, gh: dict | None) -> None:
        """SPEC.md "Heap (v1)": a witness of a task with modified arrays records their final contents, the real
        body's and (when it has a value) the twin's, beside the return values; nothing for any other task."""
        if self.mods:
            w["_real_heap"] = {a: _j(v) for a, v in self.heaps[k].items()}
            if gh is not None:
                w["_twin_heap"] = {a: _j(v) for a, v in gh.items()}

    def refuting_witness(self, twin_body: list) -> dict | None:
        """The first domain point where the twin's value FALSIFIES `ensures`
        the only kind of witness that entails a sound kernel must refute
        the twin. Separate from `witness` and never called by the twin
        ladder, because SPEC.md defines twin acceptance by value difference
        and changing that would move every published measurement. This is
        what a ground-truth grader (ROADMAP.md 10.1) should ask for, since a
        REFUTED it does not predict is a finding about the kernel."""
        funs = funs_of(self.task, twin_body)
        for k, (env0, real) in enumerate(self.points):
            st = St()
            env = self._start(env0)
            try:
                exec_body(twin_body, env, funs, st)
                got = env[self.ret]
            except Undef as u:
                w = _shown(env0)
                w.update(_kind="undefined", _real=_j(real), _twin=str(u),
                         _ens=True)
                self._heap_fields(w, k, None)
                return w
            except (Budget, RecursionError):
                continue
            if got is None:
                w = _shown(env0)
                w.update(_kind="value", _real=_j(real), _twin="no value",
                         _ens=True)
                self._heap_fields(w, k, None)
                return w
            gh = self._heap(env)
            if self._breaks_ensures(env0, got, gh) is True:
                w = _shown(env0)
                w.update(_kind="value", _real=_j(real), _twin=_j(got),
                         _ens=True)
                self._heap_fields(w, k, gh)
                return w
        return None


class _Admissible:
    """Which loop states a SOUND kernel cannot rule out.

    A kernel's while rule havocs the variables the loop body assigns and
    keeps everything else. So a candidate state that moves an UNMODIFIED
    local off the value the code before the loop gave it is a state the
    kernel refutes on sight, and a "witness" standing on one is not evidence
    the kernel must refute the twin; it is a false accusation of vacuity.

    MEASURED 2026-09-01 on the smallest task with that shape (a local `m :=
    n` never assigned in the loop, invariant `m == n` dropped): the old
    unfiltered search returned `exit at n=0, m=1, r=1`, and dafny and verus
    both VERIFIED that twin, because neither can reach m != n.

    The filter is: params and modified names range freely (a kernel knows
    nothing about the modified ones beyond the invariants, and nothing about
    params beyond `requires`); an unmodified local or return must carry a
    value some ACTUAL execution puts there at this loop's header, since a
    state a real run reaches is one no sound kernel can exclude.

    Measured on the 407-task corpus (11 committed + 4 seeds x 80 generated),
    NO invariant-carrying loop has an unmodified non-param name in scope, so
    `fixed` is empty everywhere and this filter is a no-op there: the repair
    closes a latent hole and moves no existing measurement.

    TWIN-PRESERVATION, 2026-09-11 -- investigated, NOT extended to modified
    names, and here is why by measurement, so the next pass does not retry
    the same two dead ends. ROADMAP 16.2's wave-G finding is real: on
    dafny_synthesis 3 isNonPrime, 605 isPrime and 126 sumOfCommonDivisors
    the invariant-drop witness stands on a MODIFIED loop counter (`i`/`d`,
    initialised to a literal, stepped by a fixed `+1`) at a value no
    execution ever reaches (i=1 when `var i := 2` and the loop only ever
    does `i := i + 1`; i=-1 when `var i := 1` likewise) -- by hand, and by
    dafny (`dafny verify` on a standalone `while` with NO invariant at all
    still proves `assert i >= 2` inside the body, from nothing but the
    literal init and the one `+1` step: dafny auto-infers a monotone
    counter's own floor, a fact independent of whatever invariant is
    stated or dropped). Both a JOINT reachable-state-tuple filter and a
    MARGINAL per-name one (each requiring `exec_body`'s hook to fire on
    EVERY loop-header arrival, not just the first, itself a separate
    latent gap this pass found and would have had to fix) were built and
    measured against the 34 committed tasks: EITHER one, once broadened
    past unmodified names, silently changes is_prime's own witness (same
    counter shape, same early-return body) from its committed
    invariant-drop#1 (exit, d=4, n=4) to invariant-drop (return, d=1,
    n=2) -- and GRADED, that new twin reads verified/verified in dafny,
    breaking is_prime's committed verified/refuted row. Worse, the
    marginal filter (needed so sum_upto's own two committed invariant-drop
    witnesses, which stand on a run-time-UNREACHABLE (i, r) pair by
    design -- the pair the DROPPED invariant exists to rule out, not one
    any execution visits -- keep finding their forcing witness) still
    fails sum_upto's SECOND rung: dropping `i >= 0 and i <= n` (keeping
    only the accumulator relation `2*r == i*(i+1)`) is ALSO refuted by
    dafny (measured directly, hand-built .dfy), because without that
    bound an abstract, invariant-satisfying `i` may exceed `n` at the
    natural exit -- exactly the shape of excursion a reachability filter
    would also have to exclude, and doing so kills this genuine, dafny-
    confirmed witness too. So dafny's own automatic inference is
    ASYMMETRIC (a monotone counter's floor, free; the same counter's
    ceiling against a DIFFERENT invariant's own bound, not free) in a way
    no reachability model built from the interpreter's OWN semantics can
    honestly reproduce without asking dafny itself -- which witness
    computation, by design, never does. No fix shipped here for the three
    rows above (or for is_prime's shared exposure, currently avoided
    only because its ladder happens to land on a different, unaffected
    rung first): they are named honestly as dafny VERIFYING a twin whose
    witness respects every fact this class's stated frame rule checks
    (unmodified names' defining equations, `requires`) -- see the
    reproductions this wave's note names -- and nothing here is changed
    for them, per this task's own instruction for that case.

    A SEPARATE, independently real bug was also found and, for the same
    reason, NOT shipped: invariant_witness's own preservation check ran
    the trial iteration and asked whether `kept` still held regardless of
    whether that iteration took a `return` path (SPEC.md "Early exit") --
    a return never reaches "next iteration", so the obligation there is
    `ensures`, exactly what "exit" already judges at the loop's NATURAL
    exit, never "kept survives one more step" (a fact about the
    fall-through path a return never takes). MEASURED on
    dafny_synthesis 414 anyValueExists, 808 containsK, 69
    containsSequence and 809 isSmaller (their own k=0 invariant-drop
    candidate): the trial iteration returns, and `ensures` actually HOLDS
    at that return -- these are not forcing witnesses by
    invariant_witness's own stated standard at all, spurious "preservation"
    hits the harness should never have minted. Correcting just this,
    alone, with `_Admissible` untouched, ALSO changes is_prime's witness
    (its own k=0 candidate returns too, and the correction lets its
    genuine-per-the-interpreter, unreachable-per-dafny d=1 witness through
    for the reason above) -- the two bugs are entangled on this one
    committed task, and fixing the return-vs-preservation confusion alone
    cannot be shipped independently of the counter-reachability question
    without the same regression. Left unfixed here, named rather than
    silently patched, per this task's "stop and report" rule on a
    committed witness change; whoever picks this up next needs BOTH
    solved together, or a way to keep is_prime's ladder landing on its
    current (unaffected) rung on purpose."""

    def __init__(self, task, loop, names, funs):
        mod = assigned(loop["body"])
        params = {p["name"] for p in task["params"]}
        self.fixed = [n for n, _ in names if n not in mod and n not in params]
        self.params = [p["name"] for p in task["params"]]
        self.task, self.loop, self.funs = task, loop, funs
        self.cache: dict = {}

    def __bool__(self):
        return True                   # the filter always has something to say: whether the header is reached at all

    def _reachable(self, key: tuple) -> set:
        """The tuples of `fixed` values an actual run leaves at the header,
        for one assignment to the params."""
        if key in self.cache:
            return self.cache[key]
        seen: set = set()
        env0 = dict(zip(self.params, key))
        env = dict(env0)
        env[self.task["returns"][0]["name"]] = None
        target = self.loop

        def hook(stmt, e):
            if stmt["while"] is target:
                v = tuple(e.get(n) for n in self.fixed)
                if all(x is not None for x in v):
                    seen.add(v)

        try:
            exec_body(self.task["body"], env, self.funs, St(), hook)
        except (Undef, Budget, RecursionError, ValueError):
            pass                      # a run that dies still yields what it
                                      # reached before dying
        self.cache[key] = seen
        return seen

    def ok(self, env: dict) -> bool:
        key = tuple(env[n] for n in self.params)
        reached = self._reachable(key)
        if not self.fixed:
            # nothing but the params decides the state, and an enclosing branch may keep the loop from running at
            # all for them: a state at a header no run reaches is one a kernel can rule out
            return bool(reached)
        return tuple(env.get(n) for n in self.fixed) in reached


def continuation(body: list, loop: dict) -> list | None:
    """The statements that run after `loop` exits, in order: the rest of its
    own block, then the rest of each enclosing `if`'s block, outward to the
    method's end. None when `loop` is not in `body`, or sits under an
    enclosing `while`: that loop's exit re-enters the outer one, whose
    invariant is the obligation there, so there is no straight run to the
    return to state. Identity, not equality: `loop` is the very dict
    `harness._invariant_candidates` yielded (or a lowering's `_twin_loop`
    found), because a body may hold two equal loops."""
    for i, s in enumerate(body):
        if "while" in s:
            if s["while"] is loop:
                return body[i + 1:]
            if _holds(s["while"]["body"], loop):
                return None
        elif "if" in s:
            for branch in (s["if"]["then"], s["if"]["else"]):
                if _holds(branch, loop):
                    inner = continuation(branch, loop)
                    return None if inner is None else inner + body[i + 1:]
    return None


def _holds(body: list, loop: dict) -> bool:
    for s in body:
        if "while" in s:
            if s["while"] is loop or _holds(s["while"]["body"], loop):
                return True
        elif "if" in s:
            if _holds(s["if"]["then"], loop) or _holds(s["if"]["else"], loop):
                return True
    return False


def exit_env(task: dict, body: list, loop: dict, state: dict) -> dict | None:
    """The environment at the method's return when `loop` (a dict inside
    `body`) exits in `state`: the continuation, run from that state. `state`
    maps every name in scope at the loop, params included, to a value. None
    when the loop has no continuation (under an enclosing while) or the run
    is undefined or over budget; a tail loop runs nothing and returns
    `state` unchanged.

    This is where the exit obligation lives. A kernel judges `ensures` at
    the return, and when statements follow the loop the loop-exit state is
    not the return state: slow_max (DafnyBench) assigns its result after
    its loop, and an exit witness judged at the loop's own `z` read REFUTED
    in three columns on a twin every kernel proves (measured 2026-09-07,
    ROADMAP 12.5). Every certificate builder that restates an exit witness
    goes through here, so the witness and its certificate name the same
    obligation."""
    cont = continuation(body, loop)
    if cont is None:
        return None
    env = dict(state)
    try:
        exec_body(cont, env, funs_of(task, body), St())
    except (Undef, Budget, RecursionError, ValueError):
        return None
    return env


def invariant_witness(task: dict, loop: dict, kept: list,
                      names: list[tuple[str, str]],
                      limit: int = MAX_STATES) -> dict | None:
    """INVARIANT-DROP leaves a body that computes the same value, so
    Reference.witness cannot see it. What is measurable is whether the
    SURVIVING invariants still carry the two obligations the dropped one was
    there for: a state satisfying requires and the survivors with the guard
    false but `ensures` false (exit entailment), or one satisfying them with
    the guard true whose single iteration breaks a survivor (preservation).
    Either means a kernel MUST refute the twin. Neither means a twin that
    verifies says nothing, and harness.make_twin moves on.

    The state must also be one the kernel cannot rule out; see _Admissible,
    without which this returns witnesses dafny and verus were measured to
    verify straight through.

    Exit entailment is judged at the RETURN, not at the loop: the state is
    run through whatever follows the loop first (exit_env), because that is
    where a kernel judges `ensures`. A loop under an enclosing while yields
    no exit witness at all (no straight run to the return; its exit
    obligation is the outer invariant), and the ladder moves on.

    2026-09-12 (ROADMAP 16.2, "twin-order"): the preservation check runs
    ONE iteration of the loop body and used to demand a surviving invariant
    hold at whatever state that iteration reaches. But `exec_body` returns
    True when that iteration itself executed a `return` (SPEC.md "Early
    exit") -- and a return never comes back to the loop header, so an
    invariant is not the obligation at that state; `ensures` is, exactly
    as at a normal loop exit above (this is `exit_env`'s own rule, restated
    for the return statement's own environment rather than a run through
    the continuation). Checking `kept` there instead minted a spurious
    witness on every task whose loop can return mid-iteration
    (anyValueExists, containsK, containsSequence, isSmaller): a survivor
    need not hold at a state the loop never revisits, so the ONLY question
    at a return is whether `ensures` holds there, the same as any other
    exit."""
    funs = funs_of(task, task["body"])
    cont = continuation(task["body"], loop)
    req = task.get("requires", [])
    ens = task["ensures"]
    adm = _Admissible(task, loop, names, funs)
    for env in domain(task, names, limit):
        st = St()
        try:
            if not all(ev(c, env, funs, st) for c in req):
                continue
            if not adm.ok(env):
                continue
            if not all(ev(c, env, funs, st) for c in kept):
                continue
            if not ev(loop["cond"], env, funs, st):
                if cont is None:
                    continue
                post = dict(env)
                exec_body(cont, post, funs, st)
                if not all(ev(c, post, funs, st) for c in ens):
                    w = _shown(env)
                    w["_kind"] = "exit"
                    return w
                continue
            nxt = dict(env)
            try:
                returned = exec_body(loop["body"], nxt, funs, st)
            except LoopExit as exc:
                if exc.kind == "break":
                    # the loop is left: the obligation is `ensures` after the continuation, as at the natural exit
                    if cont is None:
                        continue
                    post = dict(nxt)
                    exec_body(cont, post, funs, st)
                    if not all(ev(c, post, funs, st) for c in ens):
                        w = _shown(env)
                        w["_kind"] = "exit"
                        return w
                    continue
                returned = False      # a continue goes back to the guard: the survivors must hold there
            if returned:
                if not all(ev(c, nxt, funs, st) for c in ens):
                    w = _shown(env)
                    w["_kind"] = "exit"
                    return w
                continue
            if not all(ev(c, nxt, funs, st) for c in kept):
                w = _shown(env)
                w["_kind"] = "preservation"
                return w
        except (Undef, Budget, RecursionError):
            continue
    return None
