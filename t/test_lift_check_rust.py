"""t/lift_check_rust.py: the body check. A t program made by the rule-based reader from a plain Rust function is run
beside the function on many inputs; a wrong reading must come out as a disagreement. The function is the oracle, as
in VERT (arXiv:2404.18852), and the check is itself tested on known-wrong readings, as arXiv:2611.23839 asks of every
check (only one of the 34 systems it surveyed does). The stand-in subject `Fake` answers with a Python function, so
nothing here needs a Rust compiler except the last test."""
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import interp                                                   # noqa: E402
import lift_check_rust as check                                 # noqa: E402
import python_seeds                                             # noqa: E402
import rust_read                                                # noqa: E402
import rust_sandbox                                             # noqa: E402
import surface                                                  # noqa: E402
import to_python                                                # noqa: E402

needs_rust = pytest.mark.skipif(not rust_sandbox.available(), reason="no sandbox for Rust here")
needs_dafny = pytest.mark.skipif(shutil.which("dafny") is None and not Path.home().joinpath(".local/dafny/dafny").exists(),
                                 reason="no Dafny here")


def task(text: str) -> dict:
    return surface.parse(text.strip() + "\n")


class Fake:
    """A subject whose answer is a Python function; every argument list it is asked about is kept."""
    NoAnswer = (ArithmeticError, LookupError)

    def __init__(self, fn):
        self.fn, self.asked = fn, []

    def answer(self, args):
        self.asked.append(list(args))
        return self.fn(*args)

    def seeds(self, src, fn):
        return rust_read.integer_seeds(src, fn)


def run(t, rust, fn, n=200):
    """(the result, the subject) of the check of a t program beside a Rust function and its Python stand-in."""
    subject = Fake(fn)
    return check.compare(task(t), rust_read.read_function(rust), subject, rust, n=n), subject


def t_add(body="r := a + b;", params="a: int, b: int", returns="int", extra=""):
    return f"t 1\ntask f({params}) returns (r: {returns})\n{extra}{{\n  {body}\n}}"


ADD = "pub fn f(a: i64, b: i64) -> i64 { a + b }"


def test_the_same_function_agrees():
    r, _ = run(t_add(), ADD, lambda a, b: a + b)
    assert r["outcome"] == "agrees" and r["answered"] >= 10 and r["set aside"] == 0 and r["first"] is None
    assert r["t out of steps"] == 0 and r["inputs"] == r["answered"]
    assert r["inputs"] == sum(r["from"].values()) and set(r["from"]) == {"drawn", "file tests", "integers", "edges"}


def test_another_value_is_a_disagreement_with_its_input():
    rust = "pub fn f(a: i64, b: i64) -> i64 { a + b + if a == 7 { 1 } else { 0 } }"
    r, _ = run(t_add(), rust, lambda a, b: a + b + (a == 7))
    assert r["outcome"] == "disagrees" and r["first"]["args"][0] == 7
    assert r["first"]["rust"] == r["first"]["t"] + 1
    # 7 is written in the Rust and is not among the first 200 drawn inputs: the integers written in the source reached it
    assert r["from"]["integers"] > 0 and r["why"]


def test_no_answer_from_rust_is_set_aside():
    def f(a, b):
        if a > 1000:
            raise OverflowError("too large")
        return a + b
    r, _ = run(t_add(), ADD, f)
    assert r["outcome"] == "agrees" and r["set aside"] > 0 and r["first"] is None
    assert r["inputs"] == r["answered"] + r["set aside"]


def test_t_without_an_answer_where_rust_answers_is_a_disagreement():
    rust = "pub fn f(s: &[i64], i: usize) -> i64 { if i < s.len() { s[i] } else { 0 } }"
    r, _ = run(t_add("r := s[i];", "s: seq, i: int"), rust, lambda s, i: s[i] if i < len(s) else 0)
    assert r["outcome"] == "disagrees" and r["first"]["t"].startswith("no answer")
    assert r["first"]["rust"] == 0


def test_a_result_never_set_is_a_disagreement():
    rust = "pub fn f(n: i64) -> i64 { if n > 0 { 1 } else { 0 } }"
    body = "if n > 0 {\n    r := 1;\n  } else {\n  }"
    r, _ = run(t_add(body, "n: int"), rust, lambda n: 1 if n > 0 else 0)
    assert r["outcome"] == "disagrees" and r["first"]["t"].startswith("no answer") and r["first"]["args"][0] <= 0


def test_outside_the_tasks_requires_where_rust_answers_is_a_disagreement():
    rust = "pub fn f(n: i64) -> i64 { n }"
    r, _ = run(t_add("r := n;", "n: int", extra="  requires n >= 0\n"), rust, lambda n: n)
    assert r["outcome"] == "disagrees" and r["first"]["t"] == "outside requires" and r["first"]["args"][0] < 0
    # where Rust has no answer the requires is not asked about
    def only_natural(n):
        if n < 0:
            raise ArithmeticError("negative")
        return n
    r, _ = run(t_add("r := n;", "n: int", extra="  requires n >= 0\n"), rust, only_natural)
    assert r["outcome"] == "agrees" and r["set aside"] > 0


COUNT = "pub fn f(n: usize) -> usize { n }"
COUNTS = "r := 0;\n  for i in [0, n) {\n    r := r + 1;\n  }"


def test_the_step_limit_is_counted_apart():
    r, _ = run(t_add(COUNTS, "n: int"), COUNT, lambda n: n)
    assert r["outcome"] == "agrees" and r["first"] is None
    assert r["t out of steps"] > 0 and r["answered"] >= 10
    assert r["inputs"] == r["answered"] + r["set aside"] + r["t out of steps"]


def test_an_input_where_rust_has_no_answer_is_never_run_in_t():
    # the program would run out of steps at 10 ** 6, but Rust gives no answer there: set aside, not out of steps
    def small(n):
        if n > 1000:
            raise OverflowError("too large")
        return n
    r, _ = run(t_add(COUNTS, "n: int"), COUNT, small)
    assert r["outcome"] == "agrees" and r["t out of steps"] == 0 and r["set aside"] > 0


def test_a_failed_reading_of_the_integers_in_the_source_is_said():
    class Broken(Fake):
        def seeds(self, src, fn):
            raise RuntimeError("no reading")
    r = check.compare(task(t_add()), rust_read.read_function(ADD), Broken(lambda a, b: a + b), ADD)
    assert r["outcome"] == "agrees" and r["from"]["integers"] == 0 and "could not be read" in r["why"]


def test_too_few_answers():
    def only_zero(n):
        if n != 0:
            raise ArithmeticError("only at zero")
        return 0
    r, _ = run(t_add("r := n;", "n: int"), "pub fn f(n: i64) -> i64 { n }", only_zero)
    assert r["outcome"] == "too few answered" and r["answered"] == 1 and r["set aside"] > 0 and r["first"] is None
    assert "10" in r["why"]


def test_the_signature_must_line_up():
    one = rust_read.read_function("pub fn f(n: i64) -> i64 { n }")
    two = rust_read.read_function(ADD)
    seq_param = task(t_add("r := len(s);", "s: seq"))
    cases = [(task(t_add()), one), (seq_param, one), (task(t_add("r := n;", "n: int")), two),
             (task(t_add("r := n > 0;", "n: int", "bool")), one),
             (task(t_add("r := (n, n);", "n: int", "(int, int)")), one),
             (task(t_add("r := n;", "n: int")), rust_read.read_function("pub fn f(n: bool) -> i64 { 1 }")),
             (seq_param, rust_read.read_function("pub fn f(s: &str) -> i64 { 1 }"))]
    for t, function in cases:
        subject = Fake(lambda *a: 1 / 0)
        r = check.compare(t, function, subject)
        assert r["outcome"] == "signature differs" and r["why"] and r["inputs"] == 0 and r["first"] is None
        assert r["why"] == check.signature(t, function) and subject.asked == []
    assert check.signature(task(t_add()), two) is None
    assert check.signature(seq_param, rust_read.read_function("pub fn f(s: &Vec<i64>) -> i64 { 1 }")) is None
    assert check.signature(seq_param, rust_read.read_function("pub fn f(s: &[i64]) -> i64 { 1 }")) is None


def test_the_files_own_tests_are_inputs():
    rust = ("pub fn f(a: i64) -> i64 { a + 1 }\n#[cfg(test)]\nmod tests {\n    use super::*;\n"
            "    #[test]\n    fn adds() {\n        assert_eq!(f(41), 42);\n        assert_eq!(f(-77), -76);\n    }\n}\n")
    subject = Fake(lambda a: a + 1)
    r = check.compare(task(t_add("r := a + 1;", "a: int")), rust_read.read_function(rust), subject, rust)
    assert r["outcome"] == "agrees" and r["from"]["file tests"] == 2 and [41] in subject.asked
    # an assertion that is not made of integers, bools and lists of them is not an input
    rust = "pub fn f(a: i64) -> i64 { a }\n#[test]\nfn t() { assert_eq!(f(1 + 1), 2); let x = 5; assert_eq!(f(x), 5); }\n"
    r = check.compare(task(t_add("r := a;", "a: int")), rust_read.read_function(rust), Fake(lambda a: a), rust)
    assert r["from"]["file tests"] == 0


def test_the_files_own_tests_with_a_list_and_a_bool():
    rust = ("pub fn f(s: &[i64], b: bool) -> i64 { s.len() as i64 }\n#[test]\nfn t() { assert_eq!(f(&[7, 8, 9], true), 3); "
            "assert_eq!(f(&[5, 5], false), 2); }\n")
    t = task(t_add("r := len(s);", "s: seq, b: bool"))
    subject = Fake(lambda s, b: len(s))
    r = check.compare(t, rust_read.read_function(rust), subject, rust)
    assert r["outcome"] == "agrees" and r["from"]["file tests"] == 2
    assert [[7, 8, 9], True] in subject.asked and [[5, 5], False] in subject.asked


def test_pairs_and_sequences_cross():
    rust = "pub fn f(p: (i64, i64), s: &[i64]) -> (Vec<i64>, i64) { (s.to_vec(), p.0) }"
    t = t_add("r := (s, p.0);", "p: (int, int), s: seq", "(seq, int)")
    r, subject = run(t, rust, lambda p, s: (list(s), p[0]))
    assert r["outcome"] == "agrees" and r["answered"] >= 10 and r["first"] is None
    assert any(isinstance(a[0], tuple) and isinstance(a[1], list) for a in subject.asked)
    # a Vec given back where a pair is, and a list where a tuple is, are other values
    r, _ = run(t, rust, lambda p, s: [list(s), p[0]])
    assert r["outcome"] == "disagrees"


def test_no_input_is_tried_twice_and_each_is_in_order_of_its_source():
    rust = "pub fn f(a: i64, b: i64) -> i64 { a + b }\n#[test]\nfn t() { assert_eq!(f(77, 1), 78); }\n"
    r, subject = run(t_add(), rust, lambda a, b: a + b)
    keys = [repr(a) for a in subject.asked]
    assert len(keys) == len(set(keys)) == r["inputs"]
    assert r["from"]["file tests"] == 1 and r["from"]["integers"] > 0 and r["from"]["drawn"] <= 200
    assert subject.asked[r["from"]["drawn"]] == [77, 1]                 # the file's own test comes right after the drawn
    assert all(rust_range(a) for a in subject.asked)


def rust_range(args):
    return all(-2 ** 63 <= x < 2 ** 63 for x in args)


def test_a_disagreement_keeps_the_first_and_counts_the_rest():
    r, _ = run(t_add(), ADD, lambda a, b: a + b + (a > 5))
    assert r["outcome"] == "disagrees" and r["first"]["args"][0] > 5
    assert r["answered"] > 0 and r["inputs"] > r["answered"]
    assert r["first"]["rust"] == r["first"]["args"][0] + r["first"]["args"][1] + 1


# ---------------------------------------------------------------- inputs at the edges of the integer widths

def test_the_drawn_integers_reach_the_wrap_of_32_bits_and_not_the_wrap_of_8_bits():
    # what interp.domain draws: the ladder's 10 ** 6, 2 ** 31 and its neighbours, and nothing between 41 and 10 ** 6
    ints = set()
    for env in interp.domain(task(t_add()), [("a", "int"), ("b", "int")], interp.MAX_POINTS):
        ints.update(env.values())
    assert {2 ** 31, 2 ** 31 - 1, -2 ** 31 - 1, 10 ** 6, -1} <= ints
    assert not ({255, 256, 128, 127, 65535, 65536, 2 ** 15, 2 ** 63, 2 ** 32} & ints)
    # and python_seeds.additions adds only the integers written in the function and their neighbours: with none
    # written, nothing, so a cast at 256 is reached by neither of the first two sources
    extra, report = python_seeds.additions(task(t_add()), "pub fn f(a: i64) -> i64 { a }", "f", [("a", "int"), ("b", "int")],
                                           set(), set(), 50, lambda *a: 1 / 0, seeds=Fake(None).seeds)
    assert extra == [] and report["mined literals"] == 0
    # with 255 written (as `x & 255` would), the neighbours 254 and 256 are what it adds
    keys = []
    python_seeds.additions(task(t_add()), "pub fn f(a: i64) -> i64 { a & 255 }", "f", [("a", "int"), ("b", "int")],
                           set(), set(), 50, lambda env, *a: (keys.append(env["a"]), 1 / 0)[1], seeds=Fake(None).seeds)
    assert {254, 255, 256} <= set(keys)


def test_an_edge_of_a_narrower_width_is_tried_where_the_drawn_inputs_do_not_reach_it():
    rust = "pub fn f(x: u16) -> u8 { x as u8 }"
    r, subject = run(t_add("r := x;", "x: int"), rust, lambda x: x & 0xFF)
    assert r["outcome"] == "disagrees" and r["first"]["args"] == [256] and r["first"]["rust"] == 0 and r["first"]["t"] == 256
    assert r["from"]["edges"] > 0 and r["from"]["integers"] == 0 and r["from"]["file tests"] == 0
    # the edges are the ends of the widths, each with its two neighbours, and only values the u16 parameter can hold
    asked = {a[0] for a in subject.asked}
    assert {0, 1, 126, 127, 128, 254, 255, 256, 32766, 32767, 32768, 65534, 65535} <= asked
    assert all(0 <= v <= 65535 for v in asked)
    assert not any(v in asked for v in (-1, -128, 65536, 2 ** 31))


def test_edges_for_a_signed_64_bit_parameter_and_one_at_a_time():
    rust = "pub fn f(a: i64, b: i64) -> i64 { a }"
    r, subject = run(t_add("r := a;", "a: int, b: int"), rust, lambda a, b: a)
    assert r["outcome"] == "agrees" and 0 < r["from"]["edges"] <= check.EDGE_LIMIT
    edges = subject.asked[-r["from"]["edges"]:]
    # one parameter at an edge at a time: the other is a drawn point, never an edge of a wide width
    assert all(not (a[0] > 255 or a[0] < -129) or a[1] in range(-40, 41) for a in edges)
    values = {v for a in edges for v in a}
    assert {-128, -129, 127, 128, 255, 256, 65536, 2 ** 31 - 2, 2 ** 32} <= values
    assert {2 ** 63 - 1, 2 ** 63 - 2, -2 ** 63, -2 ** 63 + 1} <= values      # the cap cuts no edge of two parameters
    many = rust_read.read_function("pub fn f(a: i64, b: i64, c: i64, d: i64, e: i64) -> i64 { a }")
    five = task(t_add("r := a;", "a: int, b: int, c: int, d: int, e: int"))
    r = check.compare(five, many, Fake(lambda a, b, c, d, e: a))
    assert r["from"]["edges"] == check.EDGE_LIMIT == 128


def test_no_edges_without_an_integer_or_a_sequence_of_integers():
    r, _ = run(t_add("r := not b;", "b: bool", "bool"), "pub fn f(b: bool) -> bool { !b }", lambda b: not b)
    assert r["from"]["edges"] == 0 and r["inputs"] == 2


FIRST_AS_U8 = "pub fn f(s: &[u16]) -> u8 { if s.is_empty() { 0 } else { s[0] as u8 } }"
FIRST_KEPT = "if len(s) == 0 {\n    r := 0;\n  } else {\n    r := s[0];\n  }"


def first_as_u8(s):
    return s[0] & 0xFF if s else 0


def test_an_edge_of_the_element_width_is_tried_in_a_sequence_parameter():
    # the drawn sequences of a &[u16] hold 0 to 40 only: a cast of an element that wraps at 256 is met at an edge alone
    r, subject = run(t_add(FIRST_KEPT, "s: seq"), FIRST_AS_U8, first_as_u8)
    assert r["outcome"] == "disagrees" and r["first"]["args"] == [[256]] and r["first"]["rust"] == 0
    assert r["first"]["t"] == 256 and r["from"]["edges"] > 0
    asked = [a[0] for a in subject.asked]
    assert [255] in asked and [65535] in asked and [0, 65535] in asked and [0, 32768] in asked
    assert all(0 <= v <= 65535 for a in asked for v in a)          # an element its type cannot hold is never given
    # a sequence of 64-bit elements gets both ends of the width, alone and after a 0
    r, subject = run(t_add("r := len(s);", "s: seq"), "pub fn f(s: &[i64]) -> usize { s.len() }", lambda s: len(s))
    asked = [a[0] for a in subject.asked]
    assert r["outcome"] == "agrees" and r["from"]["edges"] > 0
    assert [2 ** 63 - 1] in asked and [-2 ** 63] in asked and [0, 2 ** 63 - 1] in asked and [0, -2 ** 63] in asked


# ---------------------------------------------------------------- known-wrong readings

def trunc_div(a, b):
    if b == 0:
        raise ZeroDivisionError("division by zero")
    q = abs(a) // abs(b)
    q = -q if (a < 0) != (b < 0) else q
    if q >= 2 ** 63:
        raise OverflowError("overflow")
    return q


def trunc_rem(a, b):
    return a - b * trunc_div(a, b)


def wrap32(x):
    return (x + 2 ** 31) % 2 ** 32 - 2 ** 31


def checked(x, bits=64):
    if not -2 ** (bits - 1) <= x < 2 ** (bits - 1):
        raise OverflowError("overflow")
    return x


def first_negative(s):
    return next((i for i, x in enumerate(s) if x < 0), -1)


def grown(s):
    v = list(s)
    for i in range(len(v)):
        if len(v) < 4:
            v.append(i)
    return len(v)


GROWN_T = """t 1
gate loops
task f(s: seq) returns (r: int)
{
  var v: seq := s;
  var i: int := 0;
  while i < len(v)
    decreases 100 - i
  {
    if len(v) < 4 {
      v := v + [i];
    } else {
    }
    i := i + 1;
  }
  r := len(v);
}"""

# (name, the wrong t reading, the Rust function, what Rust does, the exposing input's own test)
WRONG = [
    ("division read as Euclidean", t_add("r := a / b;"), "pub fn f(a: i64, b: i64) -> i64 { a / b }", trunc_div,
     lambda args: args[0] < 0),
    ("remainder read as Euclidean", t_add("r := a % b;"), "pub fn f(a: i64, b: i64) -> i64 { a % b }", trunc_rem,
     lambda args: args[0] < 0),
    ("a wrapping cast to u8 kept as the value", t_add("r := x;", "x: int"), "pub fn f(x: i64) -> u8 { x as u8 }",
     lambda x: x & 0xFF, lambda args: not 0 <= args[0] < 256),
    ("a wrapping cast to i32 kept as the value", t_add("r := x;", "x: int"), "pub fn f(x: i64) -> i32 { x as i32 }",
     wrap32, lambda args: not -2 ** 31 <= args[0] < 2 ** 31),
    ("a wrapping cast from u16 to u8 kept as the value", t_add("r := x;", "x: int"), "pub fn f(x: u16) -> u8 { x as u8 }",
     lambda x: x & 0xFF, lambda args: args[0] >= 256),
    ("a number written out of range", t_add("r := n + 300;", "n: int"),
     "pub fn f(n: i64) -> i64 { n + (300_i32 as u8) as i64 }", lambda n: checked(n + 44), lambda args: True),
    ("an inclusive range read as exclusive", t_add(COUNTS, "n: int"),
     "pub fn f(n: i64) -> i64 { let mut c = 0; for _ in 0..=n { c += 1; } c }", lambda n: max(n + 1, 0),
     lambda args: args[0] >= 0),
    ("< read as <=", t_add("r := a <= b;", returns="bool"), "pub fn f(a: i64, b: i64) -> bool { a < b }", lambda a, b: a < b,
     lambda args: args[0] == args[1]),
    ("a sequence result with its last element dropped",
     t_add("r := [];\n  for i in [0, len(s) - 1) {\n    r := r + [s[i]];\n  }", "s: seq", "seq"),
     "pub fn f(s: &[i64]) -> Vec<i64> { s.to_vec() }", lambda s: list(s), lambda args: len(args[0]) >= 1),
    ("a pair result with its parts swapped", t_add("r := (b, a);", returns="(int, int)"),
     "pub fn f(a: i64, b: i64) -> (i64, i64) { (a, b) }", lambda a, b: (a, b), lambda args: args[0] != args[1]),
    ("an inner binding read as the outer one", t_add("r := a;", "a: int"), "pub fn f(a: i64) -> i64 { let a = a + 1; a }",
     lambda a: checked(a + 1), lambda args: True),
    ("a loop end read again each round",
     GROWN_T, "pub fn f(s: &[i64]) -> usize {\n    let mut v = s.to_vec();\n    for i in 0..v.len() {\n"
     "        if v.len() < 4 {\n            v.push(i as i64);\n        }\n    }\n    v.len()\n}", grown,
     lambda args: len(args[0]) >= 1),
    ("a return inside a loop missed",
     t_add("r := -1;\n  for i in [0, len(s)) {\n    if s[i] < 0 {\n      r := i;\n    } else {\n    }\n  }", "s: seq"),
     "pub fn f(s: &[i64]) -> i64 {\n    for (i, x) in s.iter().enumerate() {\n        if *x < 0 { return i as i64; }\n    }\n"
     "    -1\n}", first_negative, lambda args: sum(x < 0 for x in args[0]) >= 2),
    ("a wrapping product kept as the product", t_add("r := a * b;"), "pub fn f(a: i32, b: i32) -> i32 { a.wrapping_mul(b) }",
     lambda a, b: wrap32(a * b), lambda args: not -2 ** 31 <= args[0] * args[1] < 2 ** 31),
    ("an absolute difference read as a difference", t_add("r := a - b;"), "pub fn f(a: i64, b: i64) -> u64 { a.abs_diff(b) }",
     lambda a, b: abs(a - b), lambda args: args[0] < args[1]),
    ("a sum that leaves out the first element",
     t_add("r := 0;\n  for i in [1, len(s)) {\n    r := r + s[i];\n  }", "s: seq"),
     "pub fn f(s: &[i64]) -> i64 { s.iter().sum() }", lambda s: checked(sum(s)),
     lambda args: len(args[0]) >= 1 and args[0][0] != 0),
]


def refused(case):
    """None when the wrong reading comes out as a disagreement at an input that exposes it, else what went wrong."""
    name, t, rust, fn, exposes = case
    r, _ = run(t, rust, fn)
    if r["outcome"] != "disagrees":
        return f"{name}: {r['outcome']} ({r['why']})"
    first = r["first"]
    if not first or fn(*first["args"]) != first["rust"] or to_python._t_same(first["rust"], first["t"]):
        return f"{name}: the first input {first} does not show the two values differ"
    if not exposes(first["args"]):
        return f"{name}: the first input {first['args']} is not the kind that exposes it"
    return None


@pytest.mark.parametrize("case", WRONG, ids=[c[0] for c in WRONG])
def test_a_planted_wrong_reading_is_refused_at_an_input_that_exposes_it(case):
    assert refused(case) is None


def test_every_planted_wrong_reading_is_refused():
    missed = [m for m in (refused(case) for case in WRONG) if m]
    assert not missed, "not refused: " + "; ".join(missed)
    assert len(WRONG) >= 16


def rust_abs(x):
    if x == -128:
        raise OverflowError("attempt to negate with overflow")
    return abs(x)


def rust_sub(a, b):
    if a < b:
        raise OverflowError("attempt to subtract with overflow")
    return a - b


# (a reading that is right, the Rust function, what Rust does)
RIGHT = [
    (t_add("r := a - b;"), "pub fn f(a: i64, b: i64) -> i64 { a - b }", lambda a, b: checked(a - b)),
    (t_add("r := (a, b);", returns="(int, int)"), "pub fn f(a: i64, b: i64) -> (i64, i64) { (a, b) }",
     lambda a, b: (a, b)),
    (t_add("r := a <= b;", returns="bool"), "pub fn f(a: i64, b: i64) -> bool { a <= b }", lambda a, b: a <= b),
    (t_add("r := x;", "x: int"), "pub fn f(x: u8) -> u8 { x as u8 }", lambda x: x & 0xFF),
    (t_add("r := x;", "x: int"), "pub fn f(x: i16) -> i64 { x as i64 }", lambda x: x),
    # the two controls: right wherever Rust answers, and Rust gives no answer at an input that is asked
    (t_add("r := if x < 0 then -x else x;", "x: int"), "pub fn f(x: i8) -> i8 { x.abs() }", rust_abs),
    (t_add("r := a - b;"), "pub fn f(a: u32, b: u32) -> u32 { a - b }", rust_sub),
]


def test_a_correct_reading_of_each_planted_function_agrees():
    # the stand-ins are sound: the same Rust beside a reading that is right is never a disagreement
    for t, rust, fn in RIGHT:
        r, _ = run(t, rust, fn)
        assert r["outcome"] == "agrees", (rust, r)


def test_the_wrap_of_32_bits_is_found_by_the_drawn_inputs_already():
    rust = "pub fn f(x: i64) -> i32 { x as i32 }"
    r, _ = run(t_add("r := x;", "x: int"), rust, wrap32)
    assert r["outcome"] == "disagrees" and r["first"]["args"] == [2 ** 31] and r["first"]["rust"] == -2 ** 31


def test_where_rust_has_no_answer_nothing_is_claimed_the_absolute_value_of_the_least_number():
    r, subject = run(t_add("r := if x < 0 then -x else x;", "x: int"), "pub fn f(x: i8) -> i8 { x.abs() }", rust_abs)
    assert r["outcome"] == "agrees" and r["set aside"] > 0 and r["first"] is None
    assert [-128] in subject.asked          # the least value was tried, and the reading's 128 was not held against Rust


def test_where_rust_has_no_answer_nothing_is_claimed_unsigned_subtraction_below_zero():
    r, subject = run(t_add("r := a - b;"), "pub fn f(a: u32, b: u32) -> u32 { a - b }", rust_sub)
    assert r["outcome"] == "agrees" and r["set aside"] > 0 and r["first"] is None
    assert any(a[0] < a[1] for a in subject.asked)
    assert all(a[0] >= 0 and a[1] >= 0 for a in subject.asked)      # a negative number is never given to a u32


# ---------------------------------------------------------------- the compiled function

class Beside:
    """The compiled function as the subject, with its stand-in asked at every input too. `differ` keeps each input
    where the stand-in says something else than Rust does: there the stand-in, and with it a test above, is wrong
    about Rust. An input where Rust runs out of time is left out, since a stand-in has no clock."""

    def __init__(self, subject, fn):
        self.subject, self.fn, self.NoAnswer, self.differ, self.asked = subject, fn, subject.NoAnswer, [], 0

    def answer(self, args):
        self.asked += 1
        try:
            want = ("value", self.fn(*args))
        except Fake.NoAnswer:
            want = ("none", None)
        try:
            got = self.subject.answer(args)
        except rust_sandbox.CallTimeout:
            raise
        except self.NoAnswer:
            if want[0] == "value":
                self.differ.append((list(args), "no answer", want[1]))
            raise
        if want[0] == "none" or not to_python._t_same(got, want[1]):
            self.differ.append((list(args), got, want[1]))
        return got

    def seeds(self, src, fn):
        return self.subject.seeds(src, fn)


def beside(t, rust, fn):
    """(the result, the subject) of the check of a t program beside the Rust function itself, compiled and run in the
    sandbox, with the stand-in `fn` asked beside it."""
    import rust_subject
    function = rust_read.read_function(rust)
    with rust_subject.RustSubject(function) as subject:
        both = Beside(subject, fn)
        return check.compare(task(t), function, both, rust), both


@needs_rust
@pytest.mark.parametrize("case", WRONG, ids=[c[0] for c in WRONG])
def test_a_planted_wrong_reading_is_refused_beside_the_compiled_function(case):
    name, t, rust, fn, exposes = case
    r, both = beside(t, rust, fn)
    assert both.differ == [], both.differ[:3]           # the stand-in says what Rust says at every input asked
    assert r["outcome"] == "disagrees" and exposes(r["first"]["args"]), r
    assert both.asked == r["inputs"] and r["answered"] + r["set aside"] < r["inputs"]


@needs_rust
def test_a_right_reading_agrees_beside_the_compiled_function():
    for t, rust, fn in RIGHT:
        r, both = beside(t, rust, fn)
        assert both.differ == [], (rust, both.differ[:3])
        assert r["outcome"] == "agrees" and r["answered"] >= check.MIN_ANSWERED, (rust, r)


@needs_rust
def test_the_cast_of_an_element_is_refused_beside_the_compiled_function():
    r, both = beside(t_add(FIRST_KEPT, "s: seq"), FIRST_AS_U8, first_as_u8)
    assert both.differ == [], both.differ[:3]
    assert r["outcome"] == "disagrees" and r["first"]["args"] == [[256]] and r["first"]["rust"] == 0, r


@needs_rust
@needs_dafny
def test_a_compiled_function_agrees_with_its_own_body(tmp_path):
    import lift_rust
    import rust_subject
    source = (Path(__file__).resolve().parent / "rust_syntax_cases" / "basics.rs").read_text(encoding="utf-8")
    lifted = lift_rust.lift(source, "count_up", tmp_path)
    assert lifted["outcome"] == "lifted"
    function = rust_read.read_function(source, "count_up")
    with rust_subject.RustSubject(function) as subject:
        r = check.compare(lifted["task"], function, subject, source)
    assert r["outcome"] == "agrees", r


# Read by the rules, with too few answers to compare: three booleans, one boolean, and an index past any vector drawn.
FEW_ANSWERS = {("basics", "logic"), ("types", "boolean"), ("literals", "index_literal")}


@needs_rust
@needs_dafny
def test_every_function_the_reader_reads_agrees_with_the_compiled_function(tmp_path):
    """Each rule of the reader beside Rust itself: a rule that reads a case another way than rustc compiles it fails
    here. A function without a parameter is not posed, and a loop Dafny finds no measure for is not lifted."""
    from concurrent.futures import ThreadPoolExecutor

    import lift_rust
    import rust_subject
    import rust_syntax
    from test_lift_rust import READ

    def outcome(pair):
        case, fn = pair
        source = (rust_syntax.CASES / f"{case}.rs").read_text(encoding="utf-8")
        lifted = lift_rust.lift(source, fn, tmp_path / case, tree=rust_syntax.recorded(case))
        if lifted["outcome"] != "lifted":
            return lifted["reason"]
        try:
            function = rust_read.read_function(source, fn)
        except rust_read.Refused as refused:
            return str(refused).rpartition("` ")[2]
        with rust_subject.RustSubject(function) as subject:
            return check.compare(lifted["task"], function, subject, source)["outcome"]

    with ThreadPoolExecutor(4) as pool:
        got = dict(zip(READ, pool.map(outcome, READ)))
    other = {pair: said for pair, said in got.items() if said not in ("agrees", "takes no parameter")}
    assert other == {**dict.fromkeys(FEW_ANSWERS, "too few answered"), ("basics", "flag_loop"): "uninferable-decreases"}
    assert sum(said == "agrees" for said in got.values()) >= 100
