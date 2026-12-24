"""Tasks check_wf accepts must lower to text the prover can read, or be refused by name. No prover runs here: each
test looks at the lowered text for one way it was unreadable (a definition used and not written, a public function
naming a private one, an empty literal of the wrong type, a length used and not bound)."""
import re

import check_wf
import surface
import tlib


def low(src: str, kernel: str) -> str:
    task = surface.parse(src)
    assert check_wf.check_wf(task) == []
    return tlib.lower(task, kernel)


def body_of(src: str) -> str:
    """A task text whose answer is the first parameter."""
    return src + "\n{\n  r := n;\n}\n"


# ---------------------------------- a library definition used only in a measure

MEASURES = {
    "spec_fun": body_of("""t 1
task f(n: int) returns (r: int)
  ensures r == n
spec fun g(k: int): int
  decreases abs(k)
= if k == 0 then 0 else g(k / 2)"""),
    "task": """t 1
task f(n: int) returns (r: int)
  requires n >= 0
  ensures r == 0
  decreases abs(n)
{
  if n == 0 {
    r := 0;
  } else {
    r := f(n - 1);
  }
}
""",
    "lemma": body_of("""t 1
task f(n: int) returns (r: int)
  ensures r == n
lemma down(k: int)
  requires k >= 0
  ensures k >= 0
  decreases abs(k)
{
  if k > 0 {
    down(k - 1);
  } else {
  }
}"""),
    "other_op": body_of("""t 1
task f(n: int) returns (r: int)
  ensures r == n
spec fun g(k: int): int
  decreases max(k, 0)
= if k <= 0 then 0 else g(k - 1)"""),
    "fold": """t 1
task f(n: int) returns (r: int)
  requires n >= 0
  ensures r == 0
  decreases fold((a, x) => a + x, 0, [n])
{
  if n == 0 {
    r := 0;
  } else {
    r := f(n - 1);
  }
}
""",
}


def test_every_library_call_is_defined():
    for name, src in MEASURES.items():
        text = low(src, "verus")
        used = set(re.findall(r"\b(t_(?:abs|max|min|sum|gcd|pow|isqrt|rev|fold\d+))\(", text))
        defined = set(re.findall(r"\bfn (t_\w+)[<(]", text))
        assert used <= defined, (name, used - defined)


# ---------------------------------- one visibility for every definition

def calling(clause: str, funs: str) -> str:
    return body_of(f"t 1\ntask f(n: int, s: seq) returns (r: int)\n  ensures r == n\n  ensures {clause}\n{funs}")


DOUBLE = "spec fun d(k: int): int = k * 2"
CALLERS = {
    "comprehension": calling("len([d(x) for x in s]) == len(s)", DOUBLE),
    "fold": calling("fold((a, x) => a + d(x), 0, s) == fold((a, x) => a + d(x), 0, s)", DOUBLE),
    "sort_by": calling("len(sort_by(s, x => d(x))) == len(s)", DOUBLE),
    "string_library": calling("len([x for x in s if len(w(s)) > 0]) <= len(s)",
                              "spec fun w(q: seq): seq<seq> = q.split()"),
}


def test_no_private_definition_beside_public_ones():
    for name, src in CALLERS.items():
        text = low(src, "verus")
        assert "pub open spec fn t_" in text or "pub broadcast proof fn t_" in text, name
        assert not re.findall(r"^(?:spec fn|enum) \w+", text, re.M), name


# ---------------------------------- an empty literal takes the type of its place

PAIRS = "seq<(int, int)>"
HEAD = "t 1\ntask f(n: int, p: seq<(int, int)>) returns (r: seq<(int, int)>)\n"


def pairs_task(ensures: str = "len(r) >= 0", funs: str = "", body: str = "r := p;") -> str:
    return f"{HEAD}  ensures {ensures}\n{funs}\n{{\n  {body}\n}}\n"


EMPTIES = {
    "spec_body_branch": pairs_task(funs=f"spec fun g(q: {PAIRS}): {PAIRS} = if len(q) == 0 then [] else q"),
    "argument": pairs_task("len(g([])) == 0", f"spec fun g(q: {PAIRS}): {PAIRS} = q"),
    "return": pairs_task(body="return [];"),
    "comparison": pairs_task("g(p) == [] or len(p) > 0", f"spec fun g(q: {PAIRS}): {PAIRS} = q"),
    "tuple_field": pairs_task("g(n).1 == n", f"spec fun g(k: int): ({PAIRS}, int) = ([], k)"),
    "if_branch": pairs_task(body="r := if n > 0 then p else [];"),
    "invariant": pairs_task(body="r := p;\n  var i: int := 0;\n  while i < n\n    invariant r != [] or len(r) == 0\n"
                                 "    decreases n - i\n  {\n    i := i + 1;\n  }"),
}


def test_verus_empty_literal_types():
    for name, src in EMPTIES.items():
        text = low(src, "verus")
        assert "Seq::<(int, int)>::empty()" in text, name
        assert "Seq::<int>::empty()" not in text, name


def test_verus_empty_row_in_a_seq_of_seqs():
    text = low("""t 1
task f(s: seq<seq>) returns (r: seq<seq>)
  ensures r == g(s)
spec fun g(q: seq<seq>): seq<seq> = if len(q) == 0 then [] else q
{
  r := g(s);
}
""", "verus")
    assert "Seq::<Seq<int>>::empty()" in text and "Seq::<int>::empty()" not in text


# ---------------------------------- Lean: the same for seq<seq>

def rows_task(ensures: str = "len(r) >= 0", funs: str = "", body: str = "r := s;") -> str:
    return (f"t 1\ntask f(n: int, s: seq<seq>) returns (r: seq<seq>)\n  ensures {ensures}\n{funs}\n"
            f"{{\n  {body}\n}}\n")


ROWS = {
    "before_loop": rows_task(body="r := [];\n  var i: int := 0;\n  while i < n\n    invariant len(r) >= 0\n"
                                  "    decreases n - i\n  {\n    i := i + 1;\n  }"),
    "local": rows_task(body="var a: seq<seq> := [];\n  r := a;"),
    "if_branch": rows_task(body="r := if n > 0 then s else [];"),
    "argument": rows_task("len(g([])) == 0", "spec fun g(q: seq<seq>): seq<seq> = q"),
    "comparison": rows_task("r == [] or len(r) > 0"),
    "invariant": rows_task(body="r := s;\n  var i: int := 0;\n  while i < n\n    invariant r != [] or len(r) == 0\n"
                                "    decreases n - i\n  {\n    i := i + 1;\n  }"),
}


def test_lean_empty_literal_types():
    for name, src in ROWS.items():
        text = low(src, "lean")
        assert "([] : List (List Int))" in text, name
        assert "([] : List Int)" not in text, name


# ---------------------------------- Rocq: a spec function over a seq of seqs has its length

def over_rows(fun: str, clause: str) -> str:
    return (f"t 1\ntask f(s: seq<seq>, n: int) returns (r: int)\n  requires n >= 0\n  ensures r == n\n"
            f"  ensures {clause}\n{fun}\n{{\n  r := n;\n}}\n")


ROW_FUNS = {
    "recursive_seq": over_rows("spec fun g(v: seq<seq>, k: int): seq decreases k = "
                               "if k <= 0 or k > len(v) then [] else g(v, k - 1) + v[k - 1]", "len(g(s, n)) >= 0"),
    "recursive_int": over_rows("spec fun g(v: seq<seq>, k: int): int decreases k = "
                               "if k <= 0 or k > len(v) then 0 else g(v, k - 1) + len(v[k - 1])", "g(s, n) >= 0"),
    "recursive_bool": over_rows("spec fun g(v: seq<seq>, k: int): bool decreases k = "
                                "if k <= 0 or k > len(v) then true else g(v, k - 1)", "g(s, n)"),
    "plain": over_rows("spec fun g(v: seq<seq>): int = len(v)", "g(s) >= 0"),
}


def test_rocq_nested_parameter_binds_its_length():
    for name, src in ROW_FUNS.items():
        text = low(src, "rocq")
        heads = re.findall(r"^(?:Fixpoint|Definition) (sf_g\w*) (.*)$", text, re.M)
        assert heads, name
        for fn, binders in heads:
            assert "(v_len : Z)" in binders, (name, fn, binders)
        assert re.search(r"sf_g\w* (?:fu )?s s_len", text), name


# ---------------------------------- Rocq: a plain definition is unfolded, it has no equation lemma

PLAIN_BESIDE = {
    "plain_after_recursive": "spec fun h(k: int): int decreases k = if k <= 0 then 0 else h(k - 1)\n"
                             "spec fun g(k: int): int = k + 1",
    "plain_before_recursive": "spec fun g(k: int): int = k + 1\n"
                              "spec fun h(k: int): int decreases k = if k <= 0 then 0 else h(k - 1)",
    "plain_caller_and_recursive": "spec fun g(k: int): int = k + 1\n"
                                  "spec fun m(k: int): int = g(k) * 2\n"
                                  "spec fun h(k: int): int decreases k = if k <= 0 then 0 else h(k - 1)",
}


def test_rocq_plain_definition_is_unfolded_not_rewritten():
    for name, funs in PLAIN_BESIDE.items():
        text = low(f"t 1\ntask f(n: int) returns (r: int)\n  ensures r == g(n)\n{funs}\n{{\n  r := n + 1;\n}}\n",
                   "rocq")
        assert "progress unfold sf_g in *" in text, name
        for lemma in re.findall(r"rewrite sf_(\w+)_eq", text):
            assert f"Lemma sf_{lemma}_eq" in text, (name, lemma)


def test_rocq_recursive_task_opens_a_plain_definition():
    text = low("""t 1
task f(n: int) returns (r: int)
  requires n >= 0
  ensures r == g(n)
  decreases n
spec fun g(k: int): int = k + 0
{
  if n == 0 {
    r := 0;
  } else {
    var q: int := f(n - 1);
    r := q + 1;
  }
}
""", "rocq")
    assert "sf_g_eq" not in text and "try unfold sf_g in *." in text


# ---------------------------------- Verus: an empty entry takes the type of its display when the place gives none

# seq and set displays whose elements differ in type are refused by check_wf before lowering, so the map shape is the
# one an accepted task can reach
UNTYPED_PLACE = {
    "value_first": "len(map[1 := [], 2 := p]) == 2",
    "value_last": "len(map[1 := p, 2 := []]) == 2",
    "three_entries": "len(map[1 := p, 2 := [], 3 := p]) == 2",
}


def test_verus_empty_entry_takes_its_display_type():
    for name, clause in UNTYPED_PLACE.items():
        text = low(f"t 1\ntask f(n: int, p: seq<(int, int)>) returns (r: int)\n  ensures {clause}\n"
                   f"{{\n  r := n;\n}}\n", "verus")
        assert "Seq::<(int, int)>::empty()" in text, name
        assert "Seq::<int>::empty()" not in text, name


# ---------------------------------- Verus: two comprehensions of one shape over different element types

SAME_SHAPE = {
    "empty_seq_test": "len([1 for x in s if x == []]) + len([1 for x in u if x == []]) >= 0",
    "length_test": "len([1 for x in s if len(x) == 0]) + len([1 for x in u if len(x) == 0]) >= 0",
    "body_is_element": "len([x for x in s if len(x) == 0]) + len([x for x in u if len(x) == 0]) >= 0",
}


def test_verus_comprehensions_over_different_element_types_get_two_functions():
    for name, clause in SAME_SHAPE.items():
        text = low(f"t 1\ntask f(n: int, s: seq<seq<(int, int)>>, u: seq<seq>) returns (r: int)\n"
                   f"  ensures {clause}\n{{\n  r := n;\n}}\n", "verus")
        assert len(re.findall(r"^pub open spec fn t_comp\d+\(", text, re.M)) == 2, name


# ---------------------------------- Verus: a filter whose condition does not name its element still has a trigger

FILTERS = {
    "one_condition": "len([x for x in s if n > 0]) <= len(s)",
    "two_conditions": "len([x for x in s if n > 0 and n < 5]) <= len(s)",
    "equal": "len([x for x in s if n == 3]) <= len(s)",
}


def test_verus_filter_without_its_variable_names_the_element_as_trigger():
    for name, clause in FILTERS.items():
        text = low(f"t 1\ntask f(n: int, s: seq) returns (r: int)\n  ensures {clause}\n{{\n  r := n;\n}}\n",
                   "verus")
        assert re.search(r"#!\[trigger t_comp\d+\([^\n]*\)\[t_i\]\] 0 <= t_i", text), name


# ---------------------------------- Verus substitution: only the displays keep their node

def test_verus_subst_returns_a_display_itself_but_copies_other_argument_free_nodes():
    import lower_verus
    for op in ("seq", "set", "mapdisp"):
        display = {"op": op, "args": []}
        assert lower_verus.subst(display, {}) is display, op
    for op in ("unknown_nullary", "tuple"):
        node = {"op": op, "args": []}
        assert lower_verus.subst(node, {}) is not node, op
