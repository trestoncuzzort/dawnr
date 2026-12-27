"""The F* text means what the t program means, with no F* installed: a small evaluator runs the emitted
definitions and is compared with t's interpreter on every input below. It fails where an operation the text
evaluates is undefined, and where a loop helper is called with its `requires` false."""
import itertools
import re

import pytest

import interp
import surface
import tlib


# ------------------------------------------------------------ evaluator for the emitted F*

TOKEN = re.compile(r"\s+|//[^\n]*|(/\\|->|<=|>=|<>|==|&&|\|\||[A-Za-z_][\w.']*|\d+|[()\[\];,=<>+\-*/%#|~])")
LEVELS = [["/\\"], ["||"], ["&&"], ["=", "<>", "<", "<=", ">", ">=", "=="], ["+", "-"], ["*", "/", "%"]]
ENDS = {"then", "else", "in", "with", ")", "]", ",", ";", "|", "->", None}


class Undefined(Exception):
    pass


class Parser:
    def __init__(self, src):
        self.tokens = [m.group(1) for m in TOKEN.finditer(src) if m.group(1)]
        self.i = 0

    def peek(self):
        return self.tokens[self.i] if self.i < len(self.tokens) else None

    def eat(self, expected=None):
        token = self.peek()
        assert expected is None or token == expected, (expected, token)
        self.i += 1
        return token

    def names(self):
        if self.peek() != "(":
            return [self.eat()]
        self.eat()
        out = [self.eat()]
        while self.peek() == ",":
            self.eat()
            out.append(self.eat())
        self.eat(")")
        return out

    def sequence(self):
        first = self.expr()
        if self.peek() == ";":
            self.eat()
            return ("seq", first, self.sequence())
        return first

    def expr(self):
        token = self.peek()
        if token == "let":
            self.eat()
            names = self.names()
            self.eat("=")
            value = self.expr()
            self.eat("in")
            return ("let", names, value, self.sequence())
        if token == "if":
            self.eat()
            cond = self.expr()
            self.eat("then")
            then = self.expr()
            self.eat("else")
            return ("if", cond, then, self.expr())
        if token == "match":
            self.eat()
            value, arms = self.expr(), []
            self.eat("with")
            while self.peek() == "|":
                self.eat()
                ctor, names = self.eat(), self.names()
                self.eat("->")
                arms.append((ctor, names, self.expr()))
            return ("match", value, arms)
        return self.binary(0)

    def binary(self, level):
        if level == len(LEVELS):
            return self.application()
        e = self.binary(level + 1)
        while self.peek() in LEVELS[level]:
            op = self.eat()
            e = ("bin", op, e, self.binary(level + 1))
        return e

    def application(self):
        if self.peek() in ("-", "~"):
            return ("neg" if self.eat() == "-" else "not", self.application())
        head, args = self.atom(), []
        while self.peek() not in ENDS and not any(self.peek() in level for level in LEVELS):
            args.append(self.atom())
        return ("app", head, args) if args else head

    def atom(self):
        token = self.eat()
        if token == "(":
            if self.peek() == ")":
                self.eat()
                return ("lit", ())
            e = self.sequence()
            if self.peek() == ",":
                items = [e]
                while self.peek() == ",":
                    self.eat()
                    items.append(self.expr())
                self.eat(")")
                return ("tuple", items)
            self.eat(")")
            return e
        if token == "#":
            return ("lit", "#" + self.eat())
        if token.isdigit():
            return ("lit", int(token))
        if token in ("true", "false", "True", "False"):
            return ("lit", token.lower() == "true")
        return ("var", token)


def definitions(src):
    """name -> (parameters, requires or None, body), for every `let` of the file."""
    out = {}
    for block in re.split(r"\n(?=let |lemma |val |\[@@)", src):
        m = re.match(r"let (?:rec )?(\w+) (.*?)\n  : (.*?)\n= (.*)", block, re.S)
        if not m or m.group(1) == "t_contract_obligation":
            continue
        req = re.search(r"\(requires (.*)\)$", m.group(3), re.M)
        if req and re.search(r"\b(forall|exists)\b|==>", req.group(1)):
            req = None                                   # quantified facts are left to F*
        body = Parser(m.group(4).split("\n\n")[0])
        tree = body.sequence()
        assert body.peek() is None, (m.group(1), body.peek())
        out[m.group(1)] = (re.findall(r"\((\w+):", m.group(2)),
                           req and Parser(req.group(1)).sequence(), tree)
    return out


def run(defs, name, args):
    params, req, body = defs[name]
    env = dict(zip(params, args))
    if req is not None and not evaluate(defs, req, env):
        raise Undefined(f"requires of {name}")
    return evaluate(defs, body, env)


def evaluate(defs, node, env):
    kind, *a = node
    ev = lambda n: evaluate(defs, n, env)
    if kind == "lit":
        return a[0]
    if kind == "var":
        return env[a[0]]
    if kind == "seq":
        ev(a[0])
        return ev(a[1])
    if kind == "let":
        value = ev(a[1])
        bound = dict(zip(a[0], value)) if len(a[0]) > 1 else {a[0][0]: value}
        return evaluate(defs, a[2], {**env, **bound})
    if kind == "if":
        return ev(a[1] if ev(a[0]) else a[2])
    if kind == "match":
        ctor, value = ev(a[0])
        for name, names, body in a[1]:
            if name == ctor:
                bound = dict(zip(names, value)) if len(names) > 1 else {names[0]: value}
                return evaluate(defs, body, {**env, **bound})
    if kind == "tuple":
        return tuple(ev(x) for x in a[0])
    if kind == "neg":
        return -ev(a[0])
    if kind == "not":
        return not ev(a[0])
    if kind == "bin":
        op, x = a[0], ev(a[1])
        if op in ("&&", "/\\"):
            return x and ev(a[2])
        if op == "||":
            return x or ev(a[2])
        y = ev(a[2])
        if op in ("/", "%"):
            if y == 0:
                raise Undefined("division")
            q = x // y if y > 0 else -(x // -y)
            return q if op == "/" else x - y * q
        return {"=": lambda: x == y, "==": lambda: x == y, "<>": lambda: x != y, "<": lambda: x < y,
                "<=": lambda: x <= y, ">": lambda: x > y, ">=": lambda: x >= y, "+": lambda: x + y,
                "-": lambda: x - y, "*": lambda: x * y}[op]()
    head, args = a[0][1], a[1]
    if head == "assert":
        return ()
    values = [ev(x) for x in args]
    if head == "not":
        return not values[0]
    if head in ("Inl", "Inr"):
        return (head, values[0])
    if head == "Seq.length":
        return len(values[0])
    if head == "Seq.index":
        s, i = values
        if not 0 <= i < len(s):
            raise Undefined("index")
        return s[i]
    if head in ("t_maxs", "t_mins"):
        s, n = values
        if not 0 < n <= len(s):
            raise Undefined("extremum of nothing")
        return (max if head == "t_maxs" else min)(s[:n])
    return run(defs, head, values)


# ------------------------------------------------------------ comparison with t

INPUTS = list(itertools.product([(), (4,), (1, 2), (3, 0, 5)], [-1, 0, 1, 3], [0, 1, 2], [False, True]))
LEMMA = "lemma lm(a: int)\n  ensures true\n{\n}\n"


def program(body, extra="", params="s: seq, i: int, j: int, b: bool"):
    task = surface.parse(f"t 1\ntask probe({params}) returns (r: int)\n  ensures true\n{extra}{{\n{body}\n}}\n")
    assert tlib.check_task(task) == []
    return task


def lowered(body, extra=""):
    task = program(body, extra)
    return task, tlib.lower(task, "fstar")


def without_lemma_calls(statements):
    """t's interpreter skips a lemma call; its arguments are evaluated all the same, so give them a variable."""
    out = []
    for s in statements:
        if "lemma" in s:
            out += [{"var": {"name": f"arg{id(a)}", "type": "int", "init": a}} for a in s["lemma"]["args"]]
        else:
            out.append(s)
    return out


def assert_same_meaning(task, src):
    defs = definitions(src)
    body = without_lemma_calls(task["body"])
    funs = interp.funs_of(task, body)
    for s, i, j, b in INPUTS:
        env = {"s": s, "i": i, "j": j, "b": b, "r": None}
        try:
            interp.exec_body(body, env, funs, interp.St())
            expected = env["r"]
        except interp.Undef:
            expected = "undefined"
        try:
            found = run(defs, "probe", (s, i, j, b))
        except Undefined:
            found = "undefined"
        assert found == expected, f"s={s} i={i} j={j} b={b}: t gives {expected}, the F* text {found}"


def loop(counter, body, times=1):
    return (f"var {counter}: int := 0; while {counter} < {times} invariant 0 <= {counter} "
            f"decreases {times} - {counter} {{ {body} {counter} := {counter} + 1; }}")


DEAD = "var w: int := s[i]; w := 0;"
TWO = "var x: int := i; var y: int := j; var q: int := 0; r := 0;"


def nested(before, inner, after):
    return f"{TWO} {loop('c', f'{before} {loop(chr(100), inner)} {after}')} r := q;"


def chained(first, between, second, after=""):
    return f"{TWO} {loop('c', first)} {between} {loop('d', second)} {after}"


ROWS = {
    # a check must not move past a new value of a name it mentions
    "nested_frame_check": nested("var z: int := s[x]; z := 0; x := y;", "", "q := 0;"),
    "nested_assigned_check": nested("var z: int := s[x]; z := 0;", "x := y;", "q := 0;"),
    "chain_frame_check": chained("x := i;", "var z: int := s[x]; z := 0; x := y;", "q := 1;", "r := q;"),
    "chain_assigned_check": chained("x := i;", "var z: int := s[x]; z := 0;", "x := y;", "r := x;"),
    # a check is not met by a term that says the same words about a later value
    "nested_frame_credit": nested("var z: int := s[x]; z := 0; x := y;", "", "q := s[x];"),
    "nested_assigned_credit": nested("var z: int := s[x]; z := 0;", "x := y;", "q := s[x];"),
    "chain_frame_credit": chained("x := i;", "var z: int := s[x]; x := y;", "q := 1;", "r := z * 0;"),
    "chain_assigned_credit": chained("x := i;", "var z: int := s[x]; z := 0;", "x := y;", "r := s[x];"),
    # a value taken before a name gets a new value keeps the old one
    "nested_frame_value": nested("q := x; x := y + 1;", "", ""),
    "nested_assigned_value": nested("q := x;", "x := x + 1;", ""),
    "chain_frame_value": chained("x := i;", "var z: int := x; x := y + 1;", "q := 1;", "r := z;"),
    "chain_assigned_value": chained("x := i;", "var z: int := x;", "x := x + 1;", "r := z;"),
    "nested_swap": nested("var u: int := x; x := y; y := u;", "", "q := x - y;"),
    "chain_swap": chained("x := i;", "var u: int := x; x := y; y := u;", "q := 1;", "r := x - y;"),
    # a frame fact about a value the helper's own names cannot say is left out
    "frame_fact_over_a_new_value": nested("x := x + 1;", "", "q := x;"),
    "frame_fact_over_an_earlier_result": chained("x := i;", "x := x + 1;", "q := 1;", "r := x;"),
    # one loop: the frame and the result keep their own values after it
    "single_loop_frame_and_result": f"{TWO} x := y + 1; {loop('c', 'q := q + x;')} r := q + x;",
    "single_returning_loop": f"{TWO} x := y + 1; {loop('c', 'if x > 1 { return x; }')} r := x;",
    # each place that owes a check
    "operand_of_and_is_not_certain": f"{DEAD} r := 0; if b and s[i] > 0 {{ r := 1; }}",
    "operand_of_or_is_not_certain": f"{DEAD} r := 0; if b or s[i] > 0 {{ r := 1; }}",
    "quantifier_body_is_not_certain": "var w: int := 100 / i; w := 0; r := 0; if forall k in [0, j) . 100 / i > 0 { r := 1; }",
    "loop_entry": f"{DEAD} {loop('c', '')} r := 0;",
    "single_loop_step": f"{loop('c', DEAD)} r := 0;",
    "single_loop_suffix": f"{loop('c', '')} {DEAD} r := 0;",
    "nested_step": f"{loop('c', loop('d', DEAD))} r := 0;",
    "chain_step": f"{loop('c', DEAD)} {loop('d', '')} r := 0;",
    "chain_entry": f"{DEAD} {loop('c', '')} {loop('d', '')} r := 0;",
    "chain_suffix": f"{loop('c', '')} {loop('d', '')} {DEAD} r := 0;",
    "returning_prefix": f"r := 0; {DEAD} if true {{ return 1; }} {loop('c', 'r := 0;')}",
    "max_of_one_is_partial": "var w: int := max(s); w := 0; r := 0;",
    "min_of_one_is_partial": "var w: int := min(s); w := 0; r := 0;",
}

CARRIED = chained("x := i;", "var m: int := x + 1;", "q := m + x;", "r := q;")
QUANTIFIER_OVER_R = "r := 1; if exists k in [0, len(s)) . s[k] == r { r := 2; }"
MAP_OVER_T_N = "var t_n: int := i; r := sum([t_n for k in [0, j)]);"
FILTER_OVER_T_S = "var t_s: int := i; r := len([k for k in s if k > t_s]);"
DIVISOR = """t 1
task probe(n: int) returns (r: bool)
  requires n >= 2
  ensures r == (forall k in [2, n) . n % k != 0)
{
  r := true;
  var k: int := 2;
  while k <= n / 2
    invariant 2 <= k
    invariant r == (forall v in [2, k) . n % v != 0)
    decreases n - k
  {
    if n % k == 0 { r := false; return r; }
    k := k + 1;
  }
}
"""


def result_binder_task():
    task = surface.parse("t 1\ntask probe(res: int) returns (r: int)\n  ensures r <= res or res < 0\n{\n  r := 0; "
                         + loop("c", "if res > 0 { return res; }") + "\n}\n")
    assert tlib.check_task(task) == []
    return task


def divisor_task():
    task = surface.parse(DIVISOR)
    assert tlib.check_task(task) == []
    return task


@pytest.mark.parametrize("body", ROWS.values(), ids=ROWS.keys())
def test_same_meaning(body):
    assert_same_meaning(*lowered(body))


def test_lemma_argument_is_owed():
    assert_same_meaning(*lowered("lm(s[i]); r := 0;", LEMMA))


def test_frame_fact_names_the_frame_variable_that_carries_an_earlier_result():
    task, src = lowered(CARRIED)
    second = src[src.index("let rec probe_loop1 "):].split("\n\n")[0]
    assert re.search(r"requires .*\(m == \(x \+ 1\)\)", second)
    assert_same_meaning(task, src)


def test_the_returning_loop_result_binder_is_not_a_task_name():
    src = tlib.lower(result_binder_task(), "fstar")
    binder = re.search(r"\(ensures \(fun (\w+) -> match \1 with", src).group(1)
    assert binder not in ("res", "r", "c")


def test_the_quantifier_helper_result_binder_is_not_a_free_variable():
    _, src = lowered(QUANTIFIER_OVER_R)
    binder = re.search(r"let rec t_exists_at.*?\(ensures \(fun (\w+) ->", src, re.S).group(1)
    assert binder != "r"


def test_the_divisor_lemma_does_not_take_the_loop_counters_name():
    src = tlib.lower(divisor_task(), "fstar")
    names = re.findall(r"\((\w+):", re.search(r"let t_divisor_bound_probe (.*)", src).group(1))
    assert len(names) == 3 and "k" not in names


@pytest.mark.parametrize("body", [MAP_OVER_T_N, FILTER_OVER_T_S], ids=["map", "filter"])
def test_a_comprehension_over_a_helper_parameter_name_is_renamed(body):
    _, src = lowered(body)
    head = re.search(r"let (?:rec )?t_comp1 (.*)", src).group(1)
    names = re.findall(r"\((\w+):", head)
    assert len(names) == len(set(names)) == 3, head


def every_program():
    yield from ((name, lambda body=body: lowered(body)[1]) for name, body in ROWS.items())
    yield "lemma_argument", lambda: lowered("lm(s[i]); r := 0;", LEMMA)[1]
    yield "carried_frame_fact", lambda: lowered(CARRIED)[1]
    yield "quantifier_over_r", lambda: lowered(QUANTIFIER_OVER_R)[1]
    yield "map_over_t_n", lambda: lowered(MAP_OVER_T_N)[1]
    yield "filter_over_t_s", lambda: lowered(FILTER_OVER_T_S)[1]
    yield "result_binder", lambda: tlib.lower(result_binder_task(), "fstar")
    yield "divisor", lambda: tlib.lower(divisor_task(), "fstar")


@pytest.mark.parametrize("lower", [f for _, f in every_program()], ids=[n for n, _ in every_program()])
def test_no_let_binds_a_name_already_bound(lower):
    for definition in re.split(r"\n(?=let |lemma |val |\[@@)", lower()):
        head, _, body = definition.partition("\n= ")
        if not body:
            continue
        bound = re.findall(r"\((\w+):", head.split("\n")[0])
        for pattern in re.findall(r"\blet (?:rec )?(\([^()=:]*\)|\w+)", body):
            bound += [name for name in re.findall(r"\w+", pattern) if name != "_"]
        assert len(bound) == len(set(bound)), (head.split("\n")[0], bound)


@pytest.mark.parametrize("text", [
    "datatype L = Nil | One(h: int)\nt 1\ntask probe(l: L, h: int) returns (r: int)\n  ensures true\n"
    "{ r := case l { Nil => 0, One(h) => h }; }\n",
    "t 1\ntask probe(s: seq, k: int) returns (r: int)\n  ensures true\n"
    "{ r := 0; if forall k in [0, len(s)) . s[k] > 0 { r := 1; } }\n",
], ids=["match_binder", "quantified_name"])
def test_a_bound_name_may_not_shadow_a_variable(text):
    """The lowering relies on this: a term about a variable is never captured by a binder of the same name."""
    errors = tlib.check_task(surface.parse(text), positions={})
    assert "quant-shadow" in [e.rule for e in errors]
