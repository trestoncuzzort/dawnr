"""t/c_machine.py, a second review of control flow, calls and names: the C standard's rules against compiled C.

Two parts. A generator of C functions that declare one name again in nested blocks, loops and switch bodies: each is
translated, run in t/interp.py and compared with the same function compiled (`python3 test_review_cm2.py COUNT SEED`
for a larger run). Then tests for each wrong result the review found."""
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import c_machine  # noqa: E402
import interp  # noqa: E402
import tlib  # noqa: E402
from test_c_machine import UNDEFINED, false_ensures, pair, refusal, run, translate  # noqa: E402

COMPILERS = [found for names in (("gcc-13", "gcc"), ("clang-18", "clang"))
             if (found := next((cc for cc in names if shutil.which(cc)), None))]
needs_compiler = pytest.mark.skipif(sys.platform != "linux" or not COMPILERS, reason="no gcc or clang on Linux")

# ------------------------------------------------------------ one name in nested scopes

TYPES = ("int", "unsigned", "char", "unsigned char", "short", "unsigned short", "long", "unsigned long", "_Bool")
# parameters, the function's own name, its helper, a file-scope constant, words of t, and names the translator makes
POOL = ("a", "b", "x", "i", "c", "h", "f", "r", "len", "x_1")
FILE_NAMES = ("c", "h", "f")
SEEN = "seen"                                            # what the function returns; no declaration hides it
TOO_LONG = "too long"                                   # past the interpreter's own limit of steps


class Variable:
    def __init__(self, type_, fixed=False):
        self.type, self.fixed = type_, fixed           # fixed: a loop counter or a constant, never assigned


class Generator:
    """Random C function definitions. Every variable is set before it is read and every loop is bounded; a signed
    overflow may happen, and the comparison leaves such a run out."""

    def __init__(self, rng):
        self.rng, self.scopes, self.loops = rng, [], []
        self.redeclared = 0                             # declarations that hide a visible name

    def visible(self):
        out = {}
        for scope in self.scopes:
            out.update(scope)
        return {n: v for n, v in out.items() if isinstance(v, Variable)}

    def declare(self, name, variable):
        self.redeclared += any(name in s for s in self.scopes)
        self.scopes[-1][name] = variable

    def free_name(self):
        names = [n for n in POOL if n not in self.scopes[-1]]
        return self.rng.choice(names) if names else None

    def leaf(self, without=None):
        names = [n for n in self.visible() if n != without]
        if names and self.rng.random() < .75:
            return self.rng.choice(names)
        return str(self.rng.randrange(8))

    def expr(self, depth=2, without=None):
        rng = self.rng
        if depth == 0 or rng.random() < .2:
            return self.leaf(without)
        sub = lambda: self.expr(depth - 1, without)          # noqa: E731
        kind = rng.randrange(9)
        if kind < 3:
            return f"({sub()} {rng.choice('+-')} {sub()})"
        if kind == 3:
            return f"({sub()} * {rng.randrange(2, 5)})"
        if kind == 4:
            return f"({sub()} {rng.choice(['%', '/'])} {rng.randrange(3, 60)})"
        if kind == 5:
            return f"({sub()} {rng.choice('&|^')} {rng.randrange(1, 64)})"
        if kind == 6:
            return f"({self.cond(depth - 1, without)} ? {sub()} : {sub()})"
        if kind == 7:
            return f"(({rng.choice(TYPES)}){sub()})"
        names = [n for n in self.visible() if n not in FILE_NAMES]
        return f"sizeof({rng.choice(names)})" if names else sub()

    def cond(self, depth=1, without=None):
        rng = self.rng
        one = f"{self.expr(depth, without)} {rng.choice(['<', '<=', '>', '==', '!='])} {self.expr(depth, without)}"
        if rng.random() < .25:
            return f"({one} {rng.choice(['&&', '||'])} {self.leaf(without)})"
        return f"({one})"

    def block(self, depth, size=None, first=()):
        """`{ ... }` in a scope of its own; `first` are statements it starts with."""
        self.scopes.append({})
        out = ["{", *first]
        for _ in range(size or self.rng.randrange(1, 4)):
            out += self.stmt(depth)
        out.append(self.see())
        self.scopes.pop()
        return out + ["}"]

    def see(self):
        """Every visible name goes into the result, so that a wrong one shows."""
        parts = [f"{n} * {k + 2}ul" for k, n in enumerate(sorted(self.visible()))]
        return f"{SEEN} = {SEEN} * 31u + {' + '.join(parts)};"

    def declaration(self):
        name = self.free_name()
        if name is None:
            return []
        type_ = self.rng.choice(TYPES)
        kind = self.rng.randrange(5)
        if kind == 0:                                   # in scope in its own initializer (6.2.1p7), so only its size
            self.declare(name, Variable(type_))
            return [f"{type_} {name} = sizeof({name}) + {self.expr(1, name)};"]
        if kind == 1:                                   # set later, on both paths
            self.declare(name, Variable(type_))
            return [f"{type_} {name};", f"if {self.cond(1, name)} {name} = {self.expr(1, name)}; "
                                        f"else {name} = {self.expr(1, name)};"]
        if kind == 2:                                   # the second declarator sees the first
            text = f"{type_} {name} = {self.hiding(name)}"
            self.declare(name, Variable(type_))
            other = self.free_name()
            if other is None:
                return [text + ";"]
            text += f", {other} = {self.hiding(other)};"
            self.declare(other, Variable(type_))
            return [text]
        text = f"{type_} {name} = {self.hiding(name)};"
        self.declare(name, Variable(type_))
        return [text]

    def hiding(self, name):
        return self.expr(2, name)

    def assignment(self):
        names = [n for n, v in self.visible().items() if not v.fixed]
        if not names:
            return []
        name, rng = rng_choice(self.rng, names), self.rng
        kind = rng.randrange(6)
        if kind == 0:
            return [f"{name}{rng.choice(['++', '--'])};"]
        if kind == 1:
            return [f"{name} {rng.choice(['+=', '-=', '^=', '%='])} {rng.randrange(3, 30)};"]
        if kind == 2 and self.scopes[0].get("h") == "helper" and not any("h" in s for s in self.scopes[1:]):
            return [f"{name} = h({self.expr(1)}, {self.expr(1)});"]
        return [f"{name} = {self.expr()};"]

    def stmt(self, depth):
        rng = self.rng
        kind = rng.randrange(12 if len(self.loops) < 2 else 9) if depth else rng.randrange(6)
        if kind < 2:
            return self.declaration()
        if kind < 5:
            return self.assignment()
        if kind == 5:
            if self.loops and rng.random() < .5:
                exits = ["continue;", "break;"] if self.loops[-1] == "exits" else []
                if exits:
                    return [f"if {self.cond()} {rng.choice(exits)}"]
            return [f"if {self.cond()} return {SEEN} + {self.expr()};"] if rng.random() < .3 else self.assignment()
        if kind == 6:
            return self.block(depth - 1)
        if kind == 7:
            out = [f"if {self.cond()}", *self.block(depth - 1)]
            return out + ["else", *self.block(depth - 1)] if rng.random() < .6 else out
        if kind == 8:
            return self.switch(depth - 1)
        return self.loop(depth - 1, ("for", "while", "do")[kind - 9])

    def switch(self, depth):
        """The label values are distinct, `default` stands anywhere, and each list ends its path. A list's own
        declarations are in a block, for a declaration in the list itself is refused."""
        rng = self.rng
        out = [f"switch ({self.expr(1)} % 5) {{"]
        labels = [[f"case {v}:"] for v in rng.sample(range(-4, 5), rng.randrange(2, 5))]
        if rng.random() < .3:
            labels[0].append("case 7:")
        if rng.random() < .8:
            labels.insert(rng.randrange(len(labels) + 1), ["default:"])
        self.scopes.append({})
        self.loops.append("switch" if not self.loops or self.loops[-1] != "exits" else "switch in loop")
        inside = self.loops[-1] == "switch in loop"
        for k, label in enumerate(labels):
            out += [*label, *self.block(depth)]
            last = ["break;", "break;", f"return {SEEN} + {self.expr(1)};"] + ["continue;"] * 2 * inside
            out.append(rng.choice(last))
        self.loops.pop()
        self.scopes.pop()
        return out + ["}"]

    def loop(self, depth, kind):
        rng, bound = self.rng, self.rng.randrange(1, 5)
        type_ = rng.choice(("int", "unsigned", "long", "unsigned char"))
        self.scopes.append({})                          # of the for statement, or of a block round the loop
        name = rng.choice(POOL)
        if kind == "for":
            self.declare(name, Variable(type_, True))
            head = [f"/*@ loop variant {bound} - {name}; */", f"for ({type_} {name} = 0; {name} < {bound}; {name}++)"]
            self.loops.append("exits")
            first = [f"if {self.cond()} {rng.choice(['continue;', 'break;'])}"] if rng.random() < .3 else []
            body = self.block(depth, first=first)       # it may declare the counter's name again (6.8.5p5)
            if rng.random() < .5:                       # a continue where the counter is hidden: the step is not
                self.scopes.append({name: Variable("int")})
                self.redeclared += 1
                hidden = [f"long {name} = {rng.randrange(9)};", self.see(), f"if {self.cond()} continue;"]
                self.scopes.pop()
                body = ["{", *hidden, *body, "}"]
            out = head + body
        else:
            self.declare(name, Variable(type_, True))
            step = f"{name} = {name} + 1;"
            self.loops.append("exits" if kind == "while" else "do")
            body = self.block(depth, first=[step])      # after the step the body may hide the counter
            annot = f"/*@ loop variant {bound} - {name}; */"
            loop = [f"while ({name} < {bound})", *body] if kind == "while" \
                else ["do", *body, f"while ({name} < {bound});"]
            out = ["{", f"{type_} {name} = 0;", annot, *loop, "}"]
        self.loops.pop()
        self.scopes.pop()
        return out

    def function(self, name, helper):
        rng = self.rng
        types = [rng.choice(TYPES), rng.choice(TYPES), rng.choice(("int", "long", "unsigned long"))]
        names = rng.sample(POOL, 2)
        self.scopes = [{"c": Variable("short", True), **({"h": "helper"} if helper else {})}]
        # the parameters are in the scope of the function's outermost block (6.2.1p4)
        self.scopes.append({n: Variable(t) for n, t in zip(names, types)})
        self.redeclared += sum(n in FILE_NAMES for n in names)
        out = [f"unsigned long {SEEN} = 0;"]
        for _ in range(rng.randrange(3, 6)):
            out += self.stmt(3)
        out += [self.see(), f"return {SEEN} + {self.expr()};"]
        head = f"{types[2]} {name}({types[0]} {names[0]}, {types[1]} {names[1]})"
        return head, types, "\n".join(["{", *out, "}"])


def rng_choice(rng, names):
    return names[rng.randrange(len(names))]


def program(rng):
    """(source, the types of f's parameters and result, how many declarations hide a name)."""
    g = Generator(rng)
    helper = rng.random() < .5
    source = f"static const short c = {rng.randrange(-9, 10)};\n"
    if helper:
        head, _, body = g.function("h", False)
        source += f"/*@ requires \\true; */\nstatic {head}\n{body}\n"
    head, types, body = g.function("f", helper)
    return source + f"{head}\n{body}\n", types, g.redeclared


def bits_of(type_):
    size = {"char": 8, "short": 16, "int": 32, "unsigned": 32, "long": 64, "_Bool": 1}[type_.split()[-1]]
    return size, not (type_.startswith("unsigned") or type_ == "_Bool")


def inputs(rng, types, count=6):
    def one(type_):
        size, signed = bits_of(type_)
        low, high = (-(1 << size - 1), (1 << size - 1) - 1) if signed else (0, (1 << size) - 1)
        return max(low, min(high, rng.choice([low, high, 0, 1, 2, 3, rng.randrange(-9, 10), rng.randrange(-99, 100)])))
    return [tuple(one(t) for t in types[:2]) for _ in range(count)]


def number(value, type_):
    return f"(({type_})({value % (1 << 64)}ull))"


def compiled(programs, compiler, options, folder):
    """What the compiled functions return: programs is [(source, types, inputs)], the answer one list for each. A
    program's file-scope names are made its own by macros, which rename its local ones alike."""
    text, calls = "#include <stdio.h>\n", ""
    for k, (source, types, given) in enumerate(programs):
        text += "".join(f"#define {n} {n}_{k}_\n" for n in FILE_NAMES) + source
        text += "".join(f"#undef {n}\n" for n in FILE_NAMES)
        for args in given:
            show = ", ".join(number(v, t) for v, t in zip(args, types))
            calls += f'  printf("{k} %lld\\n", (long long)f_{k}_({show})); fflush(stdout);\n'
    path = Path(folder) / "all.c"
    path.write_text(text + "int main(void) {\n" + calls + "  return 0;\n}\n")
    exe = Path(folder) / "all"
    subprocess.run([compiler, "-w", *options, str(path), "-o", str(exe)], check=True, timeout=300)
    done = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0 and not done.stderr, (compiler, options, done.returncode, done.stderr[:400])
    out = [[] for _ in programs]
    for line in done.stdout.splitlines():
        k, value = line.split()
        out[int(k)].append(int(value))
    return out


def bounded(out, args):
    try:
        return run(out, *args)
    except interp.Budget:
        return TOO_LONG


def compare(count, seed, compilers=None):
    """Translates `count` random programs and compares each run that t defines with compiled C, with the undefined
    behaviour sanitizer and optimized: ({what happened: how many}, the differences, [(source, input)] t left out)."""
    rng = random.Random(seed)
    tally = {"programs": count, "translated": 0, "refused": 0, "hiding declarations": 0, "runs": 0, "too long": 0,
             "undefined": 0}
    kept, wrong, left = [], [], []
    for _ in range(count):
        source, types, redeclared = program(rng)
        given = inputs(rng, types)
        try:
            out = translate(*pair(source))
        except c_machine.Refused as r:
            tally["refused"] += 1
            tally[f"refused: {r.reason}"] = tally.get(f"refused: {r.reason}", 0) + 1
            continue
        tally["translated"] += 1
        tally["hiding declarations"] += redeclared
        answers = [bounded(out, args) for args in given]
        tally["too long"] += answers.count(TOO_LONG)
        left += [(source, types, args) for args, r in zip(given, answers) if r == UNDEFINED]
        defined = [(args, r % (1 << 64)) for args, r in zip(given, answers) if r not in (UNDEFINED, TOO_LONG)]
        tally["undefined"] += answers.count(UNDEFINED)
        tally["runs"] += len(defined)
        if defined:
            kept.append((source, types, [a for a, _ in defined], [r for _, r in defined]))
    for compiler in compilers or COMPILERS:
        for options in (["-O0", "-fsanitize=undefined"], ["-O2"]):
            for start in range(0, len(kept), 50):
                part = kept[start:start + 50]
                with tempfile.TemporaryDirectory() as folder:
                    got = compiled([x[:3] for x in part], compiler, options, folder)
                for (source, _, given, expected), values in zip(part, got):
                    wrong += [(compiler, options, args, r, v, source) for args, r, v in zip(given, expected, values)
                              if r != v % (1 << 64)]
    return tally, wrong, left


@needs_compiler
def test_one_name_in_nested_scopes_against_compiled_c():
    tally, wrong, _ = compare(40, 20261227, COMPILERS[:1])
    assert not wrong, wrong[0]
    assert tally["translated"] >= 25 and tally["hiding declarations"] >= 60 and tally["runs"] >= 100 and not tally["too long"], tally


# ------------------------------------------------------------------------------ findings

COUNTS = r"""
/*@ requires \valid_read(s + (0..n-1)); requires n > 0; requires s[n-1] == 0;
    ensures 0 <= \result < n; ensures s[\result] == 0; */
unsigned long f(const char *s, unsigned long n);
STRLEN
unsigned long f(const char *s, unsigned long n) {
    unsigned long i = 0;
    /*@ loop invariant 0 <= i < n; loop variant n - i; */
    while (s[i] != 0) i++;
    return i;
}
"""
OWN_STRLEN = """static unsigned long strlen(const char *s) { return s[0] == 'q' ? 100 : 200; }
unsigned long (*volatile keep)(const char *) = strlen;"""


def test_a_loop_the_compiler_may_replace_by_a_call_of_the_files_own_function():
    """gcc 13.3 -O2 compiles the loop as `strlen(s + 1) + 1`, and the assembler binds that name to the static function:
    f("abc") returns 201, not 3. The file is valid C (7.1.3p1 reserves the name with external linkage only)."""
    assert run(translate(*pair(COUNTS.replace("STRLEN", ""))), (97, 98, 99, 0), 4) == 3
    source = COUNTS.replace("STRLEN", OWN_STRLEN.replace("'q'", "113"))
    assert refusal(*pair(source)) == "builtin-name"


# (a declaration at file scope, whether it gives strlen a symbol). gcc 13.3 -O2 was asked about each kind: 201, or a
# crash for a variable, where the answer is True, and 3 where it is False; clang 18 gives 3 for all.
SYMBOLS = [
    ("static unsigned long ((strlen)(const char *s)) { return 1; }", True),
    ("size_t (strlen(const char *s)) { return 1; }", True),
    ("static unsigned long (__attribute__((noinline)) strlen)(const char *s) { return 1; }", True),
    ("static unsigned long strlen(const char *s) <% return 1; %>", True),
    ("static int g(a) int a; { return a; } static unsigned long strlen(s) const char *s; { return 1; }", True),
    ("static int g(a) int a; { return a; } static unsigned long (strlen)(const char *s) { return 1; }", True),
    ("void (*strlen(p))(int) void *p; { return 0; }", True),
    ("struct S { int a; } strlen(void) { struct S s; return s; }", True),
    ("extern __typeof__(own) strlen __attribute__((__alias__(\"own\")));", True),
    ("unsigned long strlen(const char *) __attribute__((ifunc(\"pick\")));", True),
    ("[[gnu::weakref(\"own\")]] static unsigned long strlen(const char *);", True),
    ("static int a = 1, strlen[4];", True),
    ("static unsigned long (*volatile strlen)(const char *) = own;", True),
    ("struct { int a; } strlen;", True),
    ("extern unsigned long (strlen)(const char *) __attribute__((nonnull(1), weak));", False),
    ("unsigned long g(const char *s) { return strlen(s); }", False),
    ("unsigned long (*tab[])(const char *) = { strlen, strlen }; int a = sizeof(strlen(\"abc\")), b;", False),
    ("int g(int (*strlen)(int), int n) { return strlen(n); }", False),
    ("struct strlen { unsigned long (*strlen)(const char *); }; struct strlen *h(struct strlen *p) { return p; }", False),
    ("typedef unsigned long strlen(const char *);", False),
    ("int g(void) { static int strlen; return ++strlen; }", False),
    ("void g(void) { extern unsigned long strlen(const char *) __attribute__((alias(\"own\"))); }", False),
    ("extern int strlen[];", False),
    ("static unsigned long mine(const char *) __attribute__((alias(\"strlen\")));", False),
]


@pytest.mark.parametrize("text, mine", SYMBOLS)
def test_which_declarations_give_a_library_name_a_symbol(text, mine):
    assert c_machine.own_symbols(c_machine.c_scan(text), c_machine.IMPLIED_CALLS) == ({"strlen"} if mine else set())


def test_a_variable_with_the_name_of_an_implied_call_is_refused():
    """`static int strlen[4];` is valid C too, and gcc 13.3 -O2 calls into it: the program dies."""
    assert refusal(*pair(COUNTS.replace("STRLEN", "static int strlen[4]; int *volatile keep = strlen;"))) == "builtin-name"
    for harmless in ("unsigned long strlen(const char *s);", "int g(int strlen) { return strlen; }"):
        assert run(translate(*pair(COUNTS.replace("STRLEN", harmless))), (97, 98, 99, 0), 4) == 3


OWN_MEMSET = "static void *memset(void *p, int c, unsigned long n) { ((char *)p)[0] = 9; return p; }\n"


def test_stores_the_compiler_may_replace_by_a_call_of_the_files_own_function():
    """No loop: clang-18 -O2 compiles 60 adjacent stores of 0 as one call of the file's static memset, and the fields
    keep other values."""
    fields = [f"m{i}" for i in range(60)]
    source = "struct S { long " + ", ".join(fields) + "; };\n%s/*@ requires \\valid(p); assigns *p; " \
        "ensures p->m59 == 0; */ void f(struct S *p) { " + " ".join(f"p->{m} = 0;" for m in fields) + " }"
    source = source.replace("assigns *p", "assigns " + ", ".join(f"p->{m}" for m in fields))
    translate(*pair(source % ""))
    assert refusal(*pair(source % OWN_MEMSET)) == "builtin-name"


def test_a_loop_in_a_callee_counts_and_plain_arithmetic_does_not():
    loop = """/*@ requires 0 <= x <= 9; */ static int g(int x) { int i = 0;
        /*@ loop invariant 0 <= i <= x; loop variant x - i; */ while (i < x) i++; return i; }
        /*@ requires 0 <= x <= 9; */ int f(int x) { return g(x); }"""
    assert refusal(*pair(OWN_MEMSET + loop)) == "builtin-name"
    assert run(translate(*pair(OWN_MEMSET + "/*@ requires x < 9; */ int f(int x) { return x + 1; }")), 4) == 5


@pytest.mark.parametrize("word, value", [("true", 1), ("false", 0)])
def test_a_parameter_named_true_or_false_in_a_contract(word, value):
    """Before C23 both are ordinary names (6.4.1p1), and the parameter's scope hides any other meaning (6.2.1p4)."""
    try:
        out = translate(*pair(f"/*@ ensures \\result == {word}; */ int f(int {word}) {{ return {value}; }}"))
    except c_machine.Refused:
        return                                           # a refusal is right too
    assert run(out, value) == value
    false_ensures(out, 5)                                # f(5) returns the constant, and the parameter is 5


@pytest.mark.parametrize("source", [
    # the contract stands on a prototype, whose own parameter has the name
    "/*@ ensures \\result == true; */ int f(int true); int f(int x) { return 1; }",
    "/*@ requires false; ensures \\result == 1; */ int f(int false); int f(int x) { return 2; }",
    # a parameter of a logic definition, which the definition's body names
    "/*@ predicate P(integer true) = true == 1; */ /*@ ensures P(x); */ int f(int x) { return x; }",
    "/*@ logic integer g(integer true) = true; */ /*@ ensures \\result == g(7); */ int f(int x) { return 1; }",
])
def test_a_contract_that_names_a_parameter_true_or_false_of_its_own(source):
    assert refusal(*pair(source)) == "contract-names"


def test_true_and_false_stay_the_constants_where_no_variable_has_the_name():
    out = translate(*pair("/*@ ensures \\result == true; */ int f(int x) { return 1; }"))
    assert run(out, 5) == 1


def test_a_local_named_like_the_temporary_of_the_verus_lowering():
    """f returns 5. The Verus text returns i, so Verus proves `\\result == x` and not `\\result == 5`."""
    out = translate(*pair("""/*@ requires 0 <= x <= 9; ensures \\result == 5; */
        int f(int x) { int t_tmp0 = 5; int i = 0;
          /*@ loop invariant 0 <= i <= x; loop variant x - i; */
          while (i < x) i = i + 1;
          return t_tmp0; }"""))
    assert run(out, 3) == 5
    text = tlib.lower(out.task, "verus")
    assert len(re.findall(r"\blet (?:mut )?t_tmp0\b", text)) <= 1, text


def test_a_parameter_named_like_the_definedness_binder_of_the_framac_lowering():
    """The clause reads s[k] for every k < k_d, past the array when n < k_d. The obligation that it does not is written
    `\\forall integer k_d; 0 <= k_d && k_d < k_d ==> ...`, which holds of nothing."""
    out = translate(*pair("""/*@ requires 0 <= n <= 4 && 0 <= k_d <= 9; requires \\valid_read(s + (0..n-1));
        ensures \\forall integer k; 0 <= k < k_d ==> s[k] == s[k]; */
        int f(const int *s, int n, int k_d) { return 0; }"""))
    text = tlib.lower(out.task, "framac")
    assert not re.search(r"\\forall integer (\w+); \(\(0\) <= \1 && \1 < \(\1\)\)", text), text


if __name__ == "__main__":
    tally_, wrong_, left_ = compare(int(sys.argv[1]), int(sys.argv[2]))
    print(COMPILERS, tally_)
    print(len(wrong_), "differences")
    for w in wrong_[:3]:
        print(*w[:5], w[5], sep="\n")
