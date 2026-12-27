"""The rule behind names.clashes, tested by the rule and not by the cases a review found: no identifier of a lowered text
has two meanings. vocabulary.py reads each lowering's own words out of its texts; here they are read again and compared
with t/vocabulary.json, each word is given to a task as a name, and whatever is derived from a task (the certificate, the
witness, the C call of build.py) is held to the names the text uses. Only the tests marked with a prover ask one."""
import collections
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_wf                                                 # noqa: E402
import harness                                                  # noqa: E402
import names                                                    # noqa: E402
import surface                                                  # noqa: E402
import tasks_io                                                 # noqa: E402
import tlib                                                     # noqa: E402
import vocabulary                                               # noqa: E402

HERE = Path(__file__).resolve().parent
KERNELS = vocabulary.KERNELS
SAID = vocabulary.recorded()


def lowered(kernel, task, body=None, witness=None):
    return importlib.import_module("lower_" + kernel).lower(task, task["body"] if body is None else body, witness)


@pytest.fixture(scope="module")
def read_again():
    """The words, by kernel, of the sample and of each task file that is newer than t/vocabulary.json."""
    out = {k: (set(), set(), set()) for k in KERNELS}
    for path in sorted(set(SAID["sample"]) | set(vocabulary.committed()) - set(SAID["read"])):
        try:
            got = vocabulary.words_of(tasks_io.load_task(HERE / path))
        except surface.SurfaceError:
            continue
        for kernel, three in got.items():
            for have, new in zip(out[kernel], three):
                have |= new
    return out


@pytest.mark.parametrize("kernel", KERNELS)
def test_a_text_has_no_word_that_is_not_recorded(kernel, read_again):
    """After a change to a lowering, `python3 t/vocabulary.py --write` records the words it added."""
    near, far, forms = read_again[kernel]
    have = SAID["kernels"][kernel]
    assert near - set(have["near"]) == set()
    assert far - set(have["near"]) - set(have["far"]) == set()
    assert forms - set(have["forms"]) == set()


@pytest.mark.parametrize("kernel, words", [("fstar", "fst snd of_int either"), ("lean", "hpre hinv# hfr#"), ("rocq", "O S Z"),
                                           ("framac", "L ghost"), ("dafny", "Count"), ("verus", "Seq vstd")])
def test_the_names_a_review_found_are_found_without_being_told(kernel, words, read_again):
    assert set(words.split()) <= read_again[kernel][0]


def one_of_each(kernel, word):
    """(kind, task) for each kind of name that this kernel writes as it is, with a name spelled `word`."""
    bare = {f.strip("{^}") for f in SAID["kernels"][kernel]["forms"] if re.fullmatch(r"\{\^?\w\}", f)}
    made = {
        "v": f"t 1\ntask zzt({word}: int) returns (zzr: int)\n  ensures zzr == {word}\n{{\n  zzr := {word};\n}}\n",
        "f": f"t 1\ntask zzt(zza: int) returns (zzr: int)\n  ensures zzr == {word}(zza)\nspec fun {word}(zzk: int): int\n= zzk\n"
             f"{{\n  zzr := {word}(zza);\n}}\n",
        "m": f"t 1\ntask zzt(zza: int) returns (zzr: int)\n  ensures zzr == zza\nmethod {word}(zzk: int) returns (zzq: int)\n"
             f"  ensures zzq == zzk\n{{\n  zzq := zzk;\n}}\n{{\n  zzr := {word}(zza);\n}}\n",
        "t": f"datatype {word} = Zzc | Zzd\nt 1\ntask zzt(zza: {word}) returns (zzr: {word})\n  ensures zzr == {word}.Zzc\n"
             f"{{\n  zzr := {word}.Zzc;\n}}\n",
        "c": f"datatype Zzt = {word} | Zzd\nt 1\ntask zzt(zza: Zzt) returns (zzr: Zzt)\n  ensures zzr == Zzt.{word}\n"
             f"{{\n  zzr := Zzt.{word};\n}}\n"}
    for kind in bare & set(made):
        if word in surface.KEYWORDS:                            # of t itself, so no task has it as a name
            continue
        task = surface.parse(made[kind])
        assert check_wf.check_wf(task) == [], (kind, word)
        yield kind, task


@pytest.mark.parametrize("kernel", KERNELS)
def test_no_name_of_a_task_is_a_word_of_the_text(kernel):
    """Each word as a variable, a spec function, a method, a datatype and a constructor: it is respelled, or it is one
    of the words beside a variable that cannot be read in its place, and the new name is no word either."""
    have, tried = SAID["kernels"][kernel], 0
    near, every, _ = names._words(kernel)
    reserved = {k.lower() for k in names.KEYWORDS[kernel] | set(getattr(importlib.import_module("lower_" + kernel), "RESERVED", ()))}
    for said in have["near"] + have["far"]:
        word = said.replace("#", "7")
        for kind, task in one_of_each(kernel, word):
            clash = names.clashes(task, kernel)
            if kind == "v" and (said not in have["near"] or said in names._HARMLESS.get(kernel, ())):
                continue
            tried += 1
            assert word.lower() in reserved or word in clash or (kind, word) in clash, (kind, word)
            done, renames = names.sanitize(task, reserved, kernel != "fstar", kernel=kernel, clash=clash,
                                           prefix="tn_" if kernel == "rocq" else "t_")
            new = renames[(kind, word) if kind in "tc" else word]
            assert not names._is_word(new, kernel) and check_wf.check_wf(done) == [], (kind, word, new)
            assert not re.search(rf'"{word}"', json.dumps(done)), (kind, word)
    assert tried > 20


@pytest.mark.parametrize("kernel", KERNELS)
def test_a_word_as_a_name_gives_the_text_of_a_plain_name(kernel):
    """The whole text, for the words beside a variable: apart from the spelling it is the text of a name like `zzq`."""
    def undo(text):
        renames = dict(pair.split(" -> ") for line in re.findall(r"t renames: ([^*\n]*)", text) for pair in line.strip().split(", "))
        text = "\n".join(x for x in text.splitlines() if "t renames:" not in x)
        for new in renames.values():
            text = re.sub(re.escape(new), "zzq", text, flags=re.I)
        return " ".join(text.lower().split())
    compared = 0
    for said in SAID["kernels"][kernel]["near"]:
        word = said.replace("#", "7")
        plain = {kind: task for kind, task in one_of_each(kernel, "Zzq" if word[0].isupper() else "zzq")}
        for kind, task in one_of_each(kernel, word):
            if kind in "vf" and not (kind == "v" and said in names._HARMLESS.get(kernel, ())):
                assert undo(lowered(kernel, task)) == undo(lowered(kernel, plain[kind])), (kind, word)
                compared += 1
    assert compared > 5


def test_a_harmless_word_is_still_a_word():
    for kernel, words in names._HARMLESS.items():
        assert words <= set(SAID["kernels"][kernel]["near"]), kernel


def test_a_datatype_does_not_declare_a_name_of_leans_library_again():
    """`inductive Seq` was refused by Lean, whose own `Seq` no text of ours writes: a right task read malformed."""
    for name in ("Seq", "Monad", "Id", "Task"):
        task = surface.parse(f"datatype {name} = Red | Green\nt 1\ntask pick(x: {name}) returns (r: {name})\n  ensures r == {name}.Red\n"
                             f"{{\n  r := {name}.Red;\n}}\n")
        assert names.clashes(task, "lean") == {("t", name)}
        assert f"inductive t_{name} where" in lowered("lean", task)


@pytest.mark.skipif(shutil.which("lean") is None, reason="Lean is not installed")
def test_the_names_of_leans_library_are_the_ones_lean_declares():
    assert vocabulary.lean_library() == SAID["kernels"]["lean"]["library"]


# -------------------------------------------------------- two names of one task --

def test_a_name_like_a_word_made_of_another_name_is_respelled():
    """Lean's `x_1`, Frama-C's length `s_n`, Dafny's method for the task: each beside the name it is made of."""
    text = "t 1\ntask double(s: seq, {0}: int) returns (r: int)\n  requires len(s) > 0\n  ensures r == s[0] + {0}\n{{\n  r := s[0] + {0};\n}}\n"
    for kernel, name in (("framac", "s_n"), ("framac", "double_t"), ("lean", "double_t"), ("lean", "s_1"), ("dafny", "Double"),
                         ("rocq", "s_len"), ("rocq", "double_t"), ("fstar", "double_loop")):
        task = surface.parse(text.format(name))
        assert names.clashes(task, kernel) == {name}, (kernel, name)
        alone = surface.parse(text.format(name).replace("double(s: seq", "other(q: seq").replace("(s)", "(q)").replace("s[0]", "q[0]"))
        assert names.clashes(alone, kernel) == set(), (kernel, name)


@pytest.mark.parametrize("kernel", ["dafny", "verus", "lean"])
def test_a_variable_named_like_a_constructor_is_respelled_alone(kernel):
    task = surface.parse("datatype Color = Red | Green\nt 1\ntask pick(Red: Color) returns (r: Color)\n  ensures r == Color.Red\n"
                         "{\n  r := Red;\n}\n")
    assert ("v", "Red") in names.clashes(task, kernel) or "Red" in names.clashes(task, kernel)
    done, _ = names.sanitize(task, set(), True, kernel=kernel, clash=names.clashes(task, kernel))
    assert done["params"][0]["name"] == done["body"][0]["assign"][1]["var"] == "t_Red"
    assert done["datatypes"] == task["datatypes"] and done["ensures"][0]["args"][1]["ctor"]["name"] == "Red"


@pytest.mark.parametrize("kernel", KERNELS)
def test_two_names_do_not_become_one(kernel):
    """The new spelling is one the task has already, with and without regard to case."""
    prefix, word = "tn_" if kernel == "rocq" else "t_", {"dafny": "refines", "verus": "crate", "framac": "register",
                                                       "spark": "digits", "lean": "section", "rocq": "match", "fstar": "friend"}[kernel]
    for other in (prefix + word, prefix + prefix + word, (prefix + word).upper() if kernel != "fstar" else prefix + word + "1"):
        task = surface.parse(f"t 1\ntask wanted({word}: int, {other}: int) returns (r: int)\n  ensures r == {word} - {other}\n"
                             f"{{\n  r := {word} - {other};\n}}\n")
        done, _ = names.sanitize(task, names.KEYWORDS[kernel], True, kernel=kernel, clash=names.clashes(task, kernel), prefix=prefix)
        left, right = (p["name"] for p in done["params"])
        assert (left.lower() != right.lower()) if kernel == "spark" else left != right, (left, right)
        assert done["body"][0]["assign"][1]["args"] == [{"var": left}, {"var": right}]


@pytest.mark.parametrize("kernel", KERNELS)
def test_a_parameter_with_its_functions_name_gets_a_spelling_of_its_own(kernel):
    """Both are respelled in F*, Verus and SPARK, and both came out as `t_{name}`, which was then refused."""
    for name in ("FStar", "vstd", "SPARK", "Seq", "fst", "zzq"):
        task = surface.parse(f"t 1\ntask wanted({name}: int) returns (r: int)\n  ensures r == {name}({name})\n"
                             f"spec fun {name}({name}: int): int\n= {name} + 1\n{{\n  r := {name} + 1;\n}}\n")
        clash = names.clashes(task, kernel)
        done, _ = names.sanitize(task, names.KEYWORDS[kernel], True, kernel=kernel, clash=clash,
                                 prefix="tn_" if kernel == "rocq" else "t_")
        assert names._meets(names._kinds(done), kernel) == set(), (kernel, name)
        assert lowered(kernel, task)


def test_a_spec_function_may_not_have_the_tasks_name():
    """In `ensures`, nothing said which of the two a call meant; two lowerings ended in an exception."""
    task = surface.parse("t 1\ntask f(x: int) returns (r: int)\n  requires f(x) > 0\n  ensures r == x\nspec fun f(y: int): int\n= y\n"
                         "{\n  r := x;\n}\n")
    assert [check_wf.RULES["name-twice"] in e for e in check_wf.check_wf(task)] == [True]


# ----------------------------------------- what is derived from the task is written under the text's names --

def respell(task, twin, witness, kind, old, new):
    """The task, its twin and its witness with one name spelled another way."""
    key = {(kind, old) if kind in "vtc" else old: new}
    return names._renamed(task, key), names.rename_body(twin, key), names.remap_witness(witness, key)


CERTIFICATE = {"fstar": ("t_refutation_certificate", "friend"), "dafny": ("lemma t_refutation_certificate", "refines"),
               "verus": ("t_refutation_certificate", "crate"), "lean": ("t_refutation_certificate", "section"),
               "framac": ("t_refutation_certificate", "register"), "rocq": ("t_refutation_certificate", "match"),
               "spark": ("t_refutation_certificate", "digits")}


@pytest.mark.parametrize("kernel", KERNELS)
def test_a_rename_reaches_the_certificate(kernel):
    """Each name of every third task of the sample (two minutes for all of it), spelled as a word that has to be respelled: the twin keeps its certificate,
    and the old name stands nowhere but in the line that says what was renamed."""
    mark, word = CERTIFICATE[kernel]
    seen = collections.Counter()
    for path in SAID["sample"][::3]:
        task = tasks_io.load_task(HERE / path)
        twin, _, witness = harness.twin_cached(task)
        if twin is None:
            continue
        for kind, given in names._kinds(task, twin).items():
            for n in sorted(given) if kind != "k" else ():
                texts = []
                for new in ("zzq", word):
                    try:
                        texts.append(lowered(kernel, *respell(task, twin, witness, kind, n, new)))
                    except NotImplementedError:
                        texts.append(None)
                if texts[0] is None or mark not in texts[0].lower():
                    seen["none to keep"] += 1
                    continue
                if kernel == "framac" and texts[1] is None:      # refs and tables: refused by name, not respelled
                    seen["refused"] += 1
                    continue
                assert texts[1] is not None and mark in texts[1].lower(), (path, kind, n)
                body = "\n".join(x for x in texts[1].splitlines() if "t renames:" not in x)
                assert not re.search(rf"(?i)(?<![\w.]){word}(?!\w)", body) or re.search(rf"(?i)(?<![\w.]){word}(?!\w)", texts[0]), (path, kind, n)
                seen["kept"] += 1
    assert seen["kept"] > 20, seen


@pytest.mark.parametrize("name", ["register", "match", "L"])
def test_a_rename_reaches_the_function_whose_measure_breaks(name):
    """The witness of a broken measure says which function breaks it; under the old name Frama-C's lowering found none."""
    task = surface.parse(f"t 1\ntask q(n: int) returns (r: int)\n  requires n >= 0\n  ensures {name}(n) == {name}(n)\n"
                         f"spec fun {name}(n: int): int\n  decreases n\n= if n <= 0 then 0 else {name}(n + 1)\n{{\n  r := 0;\n}}\n")
    witness = harness.real_witness(task)
    assert witness["_site"] == name
    text = lowered("framac", task, None, witness)
    assert "t_refutation_certificate" in text and f"logic integer t_{name}(integer n);" in text


SEEDS = """import sys; sys.path.insert(0, "."); import surface, build, re
class Reference:
    mods = []
    def _start(self, env): return env
task = surface.parse("t 1\\ntask wanted(axiom: int, a_xiom: int) returns (r: int)\\n  ensures r == axiom - a_xiom\\n{\\n  r := axiom - a_xiom;\\n}\\n")
print(re.search(r"wanted_t\\((-?\\d+, -?\\d+)\\)", build.c_program(task, Reference(), [(0, ({"axiom": 7, "a_xiom": 2}, 5))])[0])[1])
"""


def test_build_passes_each_parameter_its_own_value_whatever_the_hash_seed():
    runs = [subprocess.Popen([sys.executable, "-c", SEEDS], cwd=HERE, env={**os.environ, "PYTHONHASHSEED": str(seed)},
                             stdout=subprocess.PIPE, text=True) for seed in range(8)]
    assert [run.communicate(timeout=120)[0].strip() for run in runs] == ["7, 2"] * 8


# ----------------------------------------------------------------------------- too-deep --

def nested(shape, levels):
    """A task whose tree is `levels` deep, built as a tree so that no parser stands in the way."""
    x = {"var": "x"}
    wrap = {"sum": lambda e: {"op": "+", "args": [e, x]}, "right": lambda e: {"op": "+", "args": [x, e]},
            "neg": lambda e: {"op": "neg", "args": [e]}, "call": lambda e: {"call": {"fun": "g", "args": [e]}},
            "ite": lambda e: {"ite": {"cond": {"op": "==", "args": [x, x]}, "then": x, "else": e}}}[shape]
    task = surface.parse("t 1\ntask f(x: int) returns (r: int)\n  ensures r == x\nspec fun g(y: int): int\n= y\n{\n  r := x;\n}\n")
    inner = x
    while True:
        task["ensures"] = [{"op": "==", "args": [{"var": "r"}, wrap(inner)]}]
        if check_wf.nesting(task) > levels:
            task["ensures"] = [{"op": "==", "args": [{"var": "r"}, inner]}]
            return task
        inner = wrap(inner)


@pytest.mark.parametrize("shape", ["sum", "right", "neg", "call", "ite"])
def test_every_lowering_follows_a_task_at_the_limit(shape):
    task = nested(shape, check_wf.DEPTH)
    assert check_wf.nesting(task) >= check_wf.DEPTH - 1 and check_wf.check_wf(task) == []
    for kernel in KERNELS:
        assert "zv" not in lowered(kernel, task), kernel         # a text, and no RecursionError
    over = nested(shape, check_wf.DEPTH + 2)
    assert [check_wf.RULES["too-deep"] in e for e in check_wf.check_wf(over)] == [True]


def test_the_parser_reads_what_the_check_allows():
    """Its own limit was the stack left to it: some 90 parentheses, fewer on Python 3.11 or in a deep caller."""
    def parsed(levels):
        return surface.parse(f"t 1\ntask f(x: int) returns (r: int)\n  ensures r == {'-(' * levels}x{')' * levels}\n{{\n  r := x;\n}}\n")
    assert check_wf.check_wf(parsed(check_wf.DEPTH - 3)) == []
    assert [check_wf.RULES["too-deep"] in e for e in check_wf.check_wf(parsed(check_wf.DEPTH + 1))] == [True]


# ------------------------------------------------------------------------------ provers --

@pytest.mark.skipif(shutil.which("coqc") is None, reason="Rocq is not installed")
def test_rocq_verifies_a_task_with_a_result_named_o(tmp_path):
    """Rocq reads a bound `O` as the constructor of nat, and said malformed for a right task."""
    text = surface.print_task(tasks_io.load_task(HERE / "tasks" / "abs.t"))
    task = names._renamed(surface.parse(text), {("v", tasks_io.load_task(HERE / "tasks" / "abs.t")["returns"][0]["name"]): "O"})
    assert check_wf.check_wf(task) == [] and "tn_O" in lowered("rocq", task)
    cell = tlib.verify(task, ["rocq"], flake=1, out_dir=tmp_path, cache_dir=tmp_path)["rocq"]
    assert (cell["real"], cell["twin"]) == ("verified", "refuted"), cell
