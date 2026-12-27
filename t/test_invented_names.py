"""A name a lowering makes up must not be one of the task's names: where the two meet, the prover text says something
else than the task does. Each test gives a task variable such a name and reads the lowered text, so no prover is needed."""
import json
import re
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import lower_verus  # noqa: E402
import names  # noqa: E402
import tasks_io  # noqa: E402
import tlib  # noqa: E402

KERNELS = ("dafny", "verus", "spark", "framac", "lean", "rocq", "fstar")
WORD = r"(?<![\w']){}(?![\w'])"


def renamed(task_name, old, new):
    """A committed task with one variable renamed."""
    task = json.loads(json.dumps(tasks_io.load_task(HERE / "tasks" / f"{task_name}.t")))
    out, mapping = names.sanitize(task, {old}, True, prefix="zq_")
    assert set(mapping) == {old}
    out = json.loads(json.dumps(out).replace(json.dumps(mapping[old]), json.dumps(new)))
    assert not tlib.check_task(out)
    return out


def lowered(task, kernel):
    """The lowered text without the comment that lists the renamed names."""
    return "\n".join(x for x in tlib.lower(task, kernel).splitlines() if "t renames:" not in x)


# (task, its variable, a name the lowering makes): the two met in one scope, with one type, before the change
CAPTURES = [
    ("framac", "has_elem", "x", "t_k"),               # \exists integer t_k; ... s[t_k] == (t_k)
    ("lean", "weighted_sum", "w", "t_init"),          # def t_fold1 (t_s) (t_init : Int) (t_init : Int)
    ("dafny", "weighted_sum", "w", "t_init"),
    ("verus", "weighted_sum", "w", "t_init"),
    ("verus", "count_matches", "x", "t_tmp0"),
    ("verus", "none_neg", "k", "t_q0"),
    ("verus", "count_matches", "x", "t_res"),
]


@pytest.mark.parametrize("kernel, task, old, new", CAPTURES)
def test_a_variable_named_like_a_name_of_the_lowering_is_renamed(kernel, task, old, new):
    text = lowered(renamed(task, old, new), kernel)
    other = lowered(renamed(task, old, "zq"), kernel)
    # the text is the one of any other variable name, with that name spelled t_<new>
    assert text.split() == re.sub(WORD.format("zq"), f"t_{new}", other).split()


@pytest.mark.parametrize("kernel", KERNELS)
def test_no_variable_keeps_a_name_from_the_lowerings_own_prefix(kernel):
    try:
        text = lowered(renamed("clamp", "x", "t_max"), kernel)
    except NotImplementedError:
        return
    assert not re.search(r"(?i)[(,] *t_max *:|\bint t_max\b(?! *\()", text), text


def test_the_names_the_lifter_gives_keep_their_spelling():
    for name in ("t_v", "t_v2", "t_method"):
        task = renamed("clamp", "x", name)
        assert names.like_invented(task, task["body"], "dafny") == set()
    task = renamed("clamp", "x", "t_v2")
    assert re.search(WORD.format("t_v2"), lowered(task, "dafny"))


def test_a_reserved_word_is_not_renamed_to_a_name_the_lowering_writes():
    """`sort` is reserved for Lean, whose text defines t_sort: the renaming itself made the two meet."""
    task = {"t": 1, "name": "f", "params": [{"name": "sort", "type": "seq"}], "returns": [{"name": "r", "type": "seq"}],
            "ensures": [{"op": "==", "args": [{"var": "r"}, {"op": "sort", "args": [{"var": "sort"}]}]}],
            "requires": [], "body": [{"assign": ["r", {"op": "sort", "args": [{"var": "sort"}]}]}]}
    text = lowered(task, "lean")
    assert "(t_sort t_t_sort)" in text and "(t_sort t_sort)" not in text


@pytest.mark.parametrize("kernel", sorted(set(KERNELS) - {"rocq"}))
def test_no_renaming_of_a_reserved_word_meets_the_lowerings_own_text(kernel):
    """Every reserved word as a parameter, and every name the lowering writes. Rocq's renaming has a prefix of its own."""
    module = __import__(f"lower_{kernel}")
    fold = str.lower if kernel == "spark" else str
    made = names.written(kernel)
    assert {"t_pow", "t_gcd"} <= made and not any(re.fullmatch(r"t_v\d*", n) for n in made)
    reserved = names.KEYWORDS[kernel] | getattr(module, "RESERVED", frozenset())
    task = json.loads(json.dumps(tasks_io.load_task(HERE / "tasks" / "clamp.t")))
    task["params"] = [{"name": w, "type": "int"} for w in sorted(reserved | {n for n in made if n.isidentifier()})]
    own = names.like_invented(task, task["body"], kernel)
    _, renames = names.sanitize(task, reserved | own, True, check_task_name=False, kernel=kernel)
    assert {fold(p["name"]) for p in task["params"]} >= made
    assert not {fold(new) for new in renames.values()} & made
    assert not {fold(p["name"]) for p in task["params"] if p["name"] not in renames} & made


def test_a_twin_is_renamed_with_its_task():
    task = renamed("count_matches", "i", "t_tmp0")
    twin = json.loads(json.dumps(task["body"]).replace('{"int": 1}', '{"int": 2}'))
    assert twin != task["body"]
    text = lower_verus.lower(task, twin)
    assert "t_t_tmp0" in text and len(re.findall(r"\blet (?:mut )?t_tmp0\b", text)) == 1


def test_a_table_named_like_leans_name_of_a_spec_function():
    """Lean's name of the spec function g is g_s. A table parameter of that name took its place: `r = g(x)` was stated
    as `r = g_s x`, the entry of the table, which is what this body returns."""
    text = lowered(TABLE_LIKE_G, "lean")
    params = re.search(r"theorem look_t_spec \((\w+) :", text)[1]
    assert params != "g_s" and re.search(r"\(look_t \w+ p x\) = \(g_s x\)", text), text


INT = {"int": 1}
TABLE_LIKE_G = {
    "t": 1, "name": "look", "returns": [{"name": "r", "type": "int"}],
    "params": [{"name": "g_s", "type": "table"}, {"name": "p", "type": "ref"}, {"name": "x", "type": "int"}],
    "spec_funs": [{"name": "g", "params": [{"name": "y", "type": "int"}], "result": "int",
                   "body": {"op": "+", "args": [{"var": "y"}, INT]}}],
    "requires": [{"op": "!=", "args": [{"var": "p"}, {"null": True}]}],
    "ensures": [{"op": "==", "args": [{"var": "r"}, {"call": {"fun": "g", "args": [{"var": "x"}]}}]}],
    "body": [{"assign": ["r", {"op": "+", "args": [{"var": "x"}, INT]}]}]}


def test_a_table_named_like_leans_name_of_a_method():
    """The same for a method g, whose definition is g_t: the call g(x) was the entry of a table g_t."""
    task = json.loads(json.dumps(TABLE_LIKE_G).replace('"g_s"', '"g_t"'))
    del task["spec_funs"]
    task["methods"] = [{"name": "g", "params": [{"name": "y", "type": "ref"}], "returns": [{"name": "z", "type": "int"}],
                        "requires": [], "ensures": [{"op": "==", "args": [{"var": "z"}, INT]}],
                        "body": [{"assign": ["z", INT]}]}]
    task["params"][2]["type"] = "ref"
    task["ensures"] = [{"op": "==", "args": [{"var": "r"}, {"op": "at", "args": [{"var": "g_t"}, {"var": "x"}]}]}]
    task["requires"].append({"op": "!=", "args": [{"var": "x"}, {"null": True}]})
    task["body"] = [{"var": {"name": "c", "type": "int", "init": {"call": {"fun": "g", "args": [{"var": "x"}]}}}},
                    {"assign": ["r", {"var": "c"}]}]
    assert not tlib.check_task(task)
    text = lowered(task, "lean")
    params = re.search(r"theorem look_t_spec \((\w+) :", text)[1]
    assert params != "g_t" and "(g_t x)" in text, text
