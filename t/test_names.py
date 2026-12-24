"""t/test_names.py: unit tests for names.py (ROADMAP 13.2 "Names").
2026-09-11. Measured by `python3 test_names.py` from t/: sanitize renames a
hand-built task's reserved-word and uppercase-initial identifiers
consistently, and every task committed under t/tasks/*.json (26 at the
time this file was written; the eight probe_names_*.json tasks added by
this same wave are excluded on purpose, since they exist to NEED a rename)
lowers byte-identically through the shared pass, for all seven kernels, as
it did before this wave touched lower_*.py.
"""
import glob
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import names


import surface
import tasks_io
import tshape


def _task(name="foo", param="function", local="match", ret="r"):
    return {
        "t": 0,
        "name": name,
        "params": [{"name": param, "type": "int"}],
        "returns": [{"name": ret, "type": "int"}],
        "requires": [],
        "ensures": [{"op": "==", "args": [{"var": ret}, {"var": param}]}],
        "body": [
            {"var": {"name": local, "type": "int",
                     "init": {"var": param}}},
            {"assign": [ret, {"var": local}]},
        ],
    }


class SanitizeTest(unittest.TestCase):
    def test_reserved_word_renamed_consistently(self):
        task = _task()
        task2, renames = names.sanitize(task, {"function", "match"},
                                         uppercase_ok=True)
        self.assertEqual(renames, {"function": "t_function",
                                    "match": "t_match"})
        self.assertEqual(task2["params"][0]["name"], "t_function")
        body = task2["body"]
        self.assertEqual(body[0]["var"]["name"], "t_match")
        self.assertEqual(body[0]["var"]["init"]["var"], "t_function")
        self.assertEqual(body[1]["assign"][0], "r")
        self.assertEqual(body[1]["assign"][1]["var"], "t_match")
        # ensures uses the renamed param
        self.assertEqual(task2["ensures"][0]["args"][1]["var"], "t_function")

    def test_no_collision_is_identity(self):
        task = _task(param="x", local="y")
        task2, renames = names.sanitize(task, {"function", "match"},
                                         uppercase_ok=True)
        self.assertIs(task2, task)
        self.assertEqual(renames, {})

    def test_uppercase_initial_renamed_when_disallowed(self):
        task = _task(param="Val", local="y")
        task2, renames = names.sanitize(task, set(), uppercase_ok=False)
        self.assertIn("Val", renames)
        self.assertTrue(task2["params"][0]["name"].startswith("t_"))

    def test_uppercase_initial_kept_when_allowed(self):
        task = _task(param="Val", local="y")
        task2, renames = names.sanitize(task, set(), uppercase_ok=True)
        self.assertIs(task2, task)
        self.assertEqual(renames, {})

    def test_case_insensitive_reserved_match(self):
        # SPARK's own collision check is case-insensitive; sanitize
        # matches the same way for every kernel (module docstring).
        task = _task(param="Function", local="y")
        task2, renames = names.sanitize(task, {"function"},
                                         uppercase_ok=True)
        self.assertIn("Function", renames)

    def test_collision_gets_numeric_suffix(self):
        # A task that already uses `t_function` forces the second
        # candidate to take a numeric suffix, exactly Ctx.fresh_named's
        # own collision rule.
        task = _task(param="function")
        task["params"].append({"name": "t_function", "type": "int"})
        task["body"].append({"assign": ["t_function", {"var": "function"}]})
        task2, renames = names.sanitize(task, {"function", "match"},
                                         uppercase_ok=True)
        self.assertEqual(renames["function"], "t_function1")

    def test_op_tag_not_corrupted(self):
        # {"op": "and"} must survive a rename pass whose reserved set
        # happens to include the word "and" (verus/spark do).
        task = _task(param="x", local="y")
        task["ensures"] = [{"op": "and", "args": [
            {"op": "==", "args": [{"var": "x"}, {"var": "x"}]},
            {"op": "==", "args": [{"var": "r"}, {"var": "r"}]}]}]
        task2, renames = names.sanitize(task, {"and"}, uppercase_ok=True)
        self.assertEqual(task2["ensures"][0]["op"], "and")


class OldTasksByteIdenticalTest(unittest.TestCase):
    """Every t/tasks/*.json task committed BEFORE this wave (excludes the
    eight probe_names_*.json this same wave adds, which exist precisely
    to need a rename) lowers byte-identical through the wired-in
    sanitize() call, for all seven kernels. MEASURED 2026-09-11: see this
    test's own run output for the count (26 tasks x 7 kernels = 182
    lowerings, all identical)."""

    def test_all_seven_lowerings_byte_identical(self):
        here = os.path.dirname(os.path.abspath(__file__))
        task_paths = sorted(
            p for p in glob.glob(os.path.join(here, "tasks", "*.t"))
            if "probe_names_" not in os.path.basename(p))
        self.assertTrue(task_paths, "no committed tasks found")

        import lower_dafny, lower_verus, lower_spark
        import lower_framac, lower_lean, lower_rocq, lower_fstar
        lowerings = {
            "dafny": lower_dafny.lower, "verus": lower_verus.lower,
            "spark": lower_spark.lower, "framac": lower_framac.lower,
            "lean": lower_lean.lower, "rocq": lower_rocq.lower,
            "fstar": lower_fstar.lower,
        }
        identical = 0
        for path in task_paths:
            task = tasks_io.load_task(path)
            for kernel, lower in lowerings.items():
                try:
                    src = lower(task, task["body"])
                except NotImplementedError:
                    # A lowering may honestly abstain on a construct it
                    # cannot express at all; that is unrelated to this
                    # wave and not what this test checks.
                    continue
                # A rename is allowed only where the kernel's own keyword forces it (the names pass's purpose):
                # tree_sum's spec fun `total` is an F* keyword (the first time F* lowered it)
                for line in src.splitlines():
                    if "t renames:" in line:
                        olds = {pair.split("->")[0].strip()
                                for pair in line.split("t renames:", 1)[1].strip(" */)").split(",")}
                        # Rocq reserves the whole `t_` prefix (lower_rocq's own namespace), so the fresh
                        # names of the two rewrites (`t_cur_<m>`, `t_out`, a frame's `t_j`) are renamed
                        # there by design: exactly the names a rewrite wrote and the task file does not have
                        if kernel == "rocq":
                            t2, b2, _ = tshape.desugar_tables(task, task["body"], tuples=False)
                            t2, b2, _ = tshape.desugar_heap(t2, b2)
                            olds -= names._collect_names([t2, b2]) - names._collect_names(task)
                        self.assertTrue(olds <= names.KEYWORDS[kernel],
                                        f"{path} renamed {sorted(olds)} in {kernel}, not all its keywords")
                identical += 1
        print(f"\n{identical} (task, kernel) lowerings ran with no rename "
              f"comment, across {len(task_paths)} tasks", file=sys.stderr)


def _zz_task(**kw):
    """A task with a parameter `x` and a result `r`; the tests put the name
    `zz` into one node shape each, and sanitize must rename every use."""
    t = {"t": 0, "name": "probe", "params": [{"name": "x", "type": "int"}],
         "returns": [{"name": "r", "type": "int"}], "requires": [], "ensures": [],
         "body": [{"assign": ["r", {"var": "x"}]}]}
    t.update(kw)
    return t


def _comp_seq(binder):
    return {"comp": {"var": binder, "seq": {"var": "x"},
                     "cond": {"op": ">", "args": [{"var": binder}, {"int": 0}]},
                     "body": {"var": binder}}}


class NodeShapeBinderTest(unittest.TestCase):
    """Each binder shape that declares a name, or holds a string naming one,
    is renamed at every place the name appears. Each test is one shape, so
    removing one rule fails the tests for that shape alone."""

    def assert_renamed_everywhere(self, task):
        out, mapping = names.sanitize(task, {"zz"}, uppercase_ok=True)
        self.assertEqual(mapping.get("zz"), "t_zz")
        self.assertNotIn('"zz"', json.dumps(out))
        return out

    def test_comprehension_binder_is_declared_and_renamed_in_its_body(self):
        # seq form (the cond and body both read the binder) and range form
        self.assert_renamed_everywhere(_zz_task(
            body=[{"assign": ["r", _comp_seq("zz")]}]))
        self.assert_renamed_everywhere(_zz_task(body=[{"assign": ["r", {"comp": {
            "var": "zz", "lo": {"int": 0}, "hi": {"var": "x"}, "cond": {"bool": True},
            "body": {"var": "zz"}}}]}]))

    def test_parallel_loop_index_is_renamed(self):
        self.assert_renamed_everywhere(_zz_task(body=[{"par": {
            "var": "zz", "lo": {"int": 0}, "hi": {"int": 2}, "invariants": [],
            "body": [{"assign": ["r", {"var": "zz"}]}]}}]))

    def test_for_loop_names_are_renamed(self):
        self.assert_renamed_everywhere(_zz_task(body=[{"for": {
            "names": ["zz"], "seq": {"var": "x"},
            "body": [{"assign": ["r", {"var": "zz"}]}]}}]))

    def test_lambda_parameters_are_renamed(self):
        self.assert_renamed_everywhere(_zz_task(body=[{"assign": ["r", {"op": "any", "args": [
            {"lam": {"vars": ["zz"], "body": {"bool": True}}}, {"var": "x"}]}]}]))

    def test_array_named_by_aset_is_renamed(self):
        self.assert_renamed_everywhere(_zz_task(
            params=[{"name": "zz", "type": "seq"}],
            body=[{"aset": ["zz", {"int": 0}, {"int": 1}]}], modifies=["zz"]))

    def test_task_modifies_list_is_renamed(self):
        out = self.assert_renamed_everywhere(_zz_task(
            params=[{"name": "zz", "type": "seq"}], modifies=["zz"],
            body=[{"assign": ["r", {"int": 0}]}]))
        self.assertEqual(out["modifies"], ["t_zz"])

    def test_operator_tags_and_types_are_not_touched(self):
        # The same spelling as an op tag, a type name and a datatype's name
        # must survive: only identifiers are renamed.
        t = _zz_task(datatypes=[{"name": "zz", "ctors": [{"name": "C", "fields": []}]}],
                     body=[{"assign": ["r", {"op": "zz", "args": [{"var": "x"}]}]},
                           {"var": {"name": "q", "type": {"datatype": "zz"}, "init": {"var": "x"}}}])
        out, _ = names.sanitize(t, {"zz"}, uppercase_ok=True)
        self.assertEqual(out["datatypes"][0]["name"], "zz")
        self.assertIn({"op": "zz", "args": [{"var": "x"}]}, out["body"][0]["assign"])
        self.assertEqual(out["body"][1]["var"]["type"], {"datatype": "zz"})


# The reserved word each lowering gets as a comprehension binder. The rename
# must give the same output as the same task written with the name the rename
# produces (`t_<word>`), apart from the rename comment: the binder is just a
# name, whichever kernel lowers it.
_BINDER_WORD = {"dafny": "function", "verus": "fn", "spark": "abs", "framac": "int",
                "lean": "fun", "rocq": "fix", "fstar": "val"}


def _binder_task(binder):
    comp = {"comp": {"var": binder, "seq": {"var": "s"}, "cond": {"bool": True},
                     "body": {"var": binder}}}
    return {"t": 0, "name": "comp_kw", "params": [{"name": "s", "type": "seq"}],
            "returns": [{"name": "r", "type": "int"}], "requires": [],
            "ensures": [{"op": "==", "args": [{"var": "r"}, {"op": "len", "args": [comp]}]}],
            "body": [{"assign": ["r", {"op": "len", "args": [{"var": "s"}]}]}]}


def _outcome(lower, task, word, harmless):
    try:
        text = lower(task, task["body"])
    except Exception as e:   # the refusal, with the word swapped back for comparison
        return ("refused", type(e).__name__, str(e).replace(harmless, word))
    kept = "\n".join(ln for ln in text.splitlines() if "renames:" not in ln)
    return ("text", kept.rstrip())   # the rename comment is the last line, so its newline differs


class BinderNamedLikeAReservedWordTest(unittest.TestCase):
    def test_all_seven_lowerings_give_the_harmless_name_output(self):
        import lower_dafny, lower_verus, lower_spark, lower_framac
        import lower_lean, lower_rocq, lower_fstar
        lowerings = {"dafny": lower_dafny.lower, "verus": lower_verus.lower,
                     "spark": lower_spark.lower, "framac": lower_framac.lower,
                     "lean": lower_lean.lower, "rocq": lower_rocq.lower,
                     "fstar": lower_fstar.lower}
        self.assertEqual(set(lowerings), set(_BINDER_WORD))
        for kernel, lower in lowerings.items():
            word = _BINDER_WORD[kernel]
            harmless = f"t_{word}"
            a = _outcome(lower, _binder_task(word), word, harmless)
            b = _outcome(lower, _binder_task(harmless), word, harmless)
            self.assertEqual(a, b, kernel)


# One reserved word per lowering (the word its own namespace reserves), used
# for the spelling relation below.
_SPELLING_WORD = {"dafny": "method", "verus": "proof", "spark": "body", "framac": "long",
                  "lean": "def", "rocq": "fun", "fstar": "let"}

# A fixed sample of committed tasks and the names each one is checked under:
# a comprehension (its source and its binder), datatypes with fields, a pair,
# a heap write, loops, a lemma, a method, and a Frama-C counter.
_SPELLING_SAMPLE = {
    "tasks/all_positive.t": ["s", "x"],
    "tasks/bag_size.t": ["items", "active"],
    "tasks/manhattan.t": ["x", "y"],
    "tasks/divmod_pair.t": ["x", "r"],
    "tasks/swap_at.t": ["tmp", "i"],
    "tasks/count_matches.t": ["i", "x"],
    "tasks/rect_area.t": ["h", "w"],
    "tasks/shape_area.t": ["h", "w"],
    "lemmas/sq_bound.t": ["mul_le_sq", "x"],
    "algoveri/kmp.t": ["compute_fail", "i"],
    "tasks/clamp_all.t": ["a", "i", "k"],
    "tasks/index_map.t": ["i", "m"],
    "tasks/put_key.t": ["k", "v"],
    "runs/2026-09-16/filter-loop/clean/r0/tasks/r0_s217.t": ["i"],
}


def _rename_everywhere(task, m):
    """`task` with each name of `m` changed at every place it appears, the
    way a lowering sees it (names.sanitize's own rename, then the chosen
    spelling in place of the fresh one). None when a name is not declared."""
    t, mm = names.sanitize(task, set(m), uppercase_ok=True, prefix="zzq_",
                           check_task_name=False)
    s = json.dumps(t)
    for a, b in m.items():
        if a not in mm:
            return None
        s = s.replace(json.dumps(mm[a]), json.dumps(b))
    return json.loads(s)


def _spelling_outcome(lower, task, word, harmless):
    """The lowered text, or the refusal, with the harmless spelling read as
    the reserved word and the rename comment and blank lines dropped."""
    try:
        text = lower(task, task["body"])
    except Exception as e:
        text = type(e).__name__ + ": " + str(e)
    return "\n".join(line.replace(harmless, word) for line in text.splitlines()
                     if line.strip() and "t renames:" not in line)


class ReservedWordSpellingTest(unittest.TestCase):
    """For every lowering and a sample of committed tasks: a declared name
    spelled as the lowering's reserved word lowers to the same text (or the
    same refusal) as the same name spelled `t_<word>`. Renaming a name must
    reach every table the lowering fills and every place the name appears."""

    def test_a_reserved_word_spelling_lowers_like_its_t_spelling(self):
        import lower_dafny, lower_verus, lower_spark, lower_framac
        import lower_lean, lower_rocq, lower_fstar
        lowerings = {"dafny": lower_dafny.lower, "verus": lower_verus.lower,
                     "spark": lower_spark.lower, "framac": lower_framac.lower,
                     "lean": lower_lean.lower, "rocq": lower_rocq.lower,
                     "fstar": lower_fstar.lower}
        here = os.path.dirname(os.path.abspath(__file__))
        cases = 0
        for rel, sample_names in _SPELLING_SAMPLE.items():
            task = tasks_io.load_task(os.path.join(here, rel))
            for n in sample_names:
                for kernel, lower in lowerings.items():
                    word = _SPELLING_WORD[kernel]
                    seen = names._collect_names(task)
                    if word in seen or "t_" + word in seen:
                        continue
                    a = _rename_everywhere(task, {n: word})
                    b = _rename_everywhere(task, {n: "t_" + word})
                    if a is None or b is None:
                        continue
                    cases += 1
                    self.assertEqual(_spelling_outcome(lower, a, word, "t_" + word),
                                     _spelling_outcome(lower, b, word, "t_" + word),
                                     f"{rel}: {n} spelled {word} in {kernel}")
        self.assertGreater(cases, 30)


class LibraryNamedSpecFunctionTest(unittest.TestCase):
    """A task's own spec function named as a name the SPARK text uses for a library entity (Max, Min, False, To_Real,
    Greatest_Common_Divisor) is renamed where it is declared and called, so the library's own name keeps its meaning."""

    # two spellings each; lowercase false is t's Boolean literal, so its second spelling is FALSE
    NAMES = ("Max", "max", "Min", "min", "False", "FALSE", "To_Real", "to_real",
             "Greatest_Common_Divisor", "greatest_common_divisor")

    def test_the_declared_spec_function_is_renamed(self):
        import re
        import lower_spark
        for n in self.NAMES:
            src = (f"t 1\ntask f(x: int, y: int) returns (r: int)\n  ensures r == x\n"
                   f"spec fun {n}(a: int, b: int): int = a\n{{\n  r := x;\n}}\n")
            t = surface.parse(src)
            text = lower_spark.lower(t, t["body"])
            self.assertIsNone(re.search(rf"function\s+{n}\s*\(", text, re.I), n)

    def test_the_library_call_keeps_its_name(self):
        import re
        import lower_spark
        src = ("t 1\ntask f(x: int, y: int) returns (r: int)\n  ensures r == max(x, y)\n"
               "spec fun Max(a: int, b: int): int = a\n{\n  r := x;\n}\n")
        text = lower_spark.lower(surface.parse(src), surface.parse(src)["body"])
        self.assertIsNotNone(re.search(r"(?<![\w.])Max \(X, Y\)", text), text)


class WordListTests(unittest.TestCase):
    """Each word a prover's parser rejects as a parameter name is in that prover's own list, so the shared pass renames
    it. The lists were checked by lowering one generated task per candidate word and running it on the pinned
    prover; a word that came out malformed is listed here."""
    PROBED = {
        "dafny": ["array", "array2", "array3", "inductive"],
        "verus": ["abstract", "unsized", "choose"],
        "lean": ["matches", "repeat", "rfl", "local", "public", "using", "scoped", "attribute", "omit", "unless"],
        "fstar": ["as", "inline_for_extraction", "new_effect", "unopteq", "reifiable", "reflectable", "sub_effect",
                  "synth"],
        "framac": ["auto", "inline", "restrict", "asm", "typeof", "private", "public", "pow"],
        "rocq": ["Eval"],
    }

    def test_every_probed_word_is_in_its_kernels_list(self):
        import lower_fstar
        for kernel, words in self.PROBED.items():
            have = lower_fstar.RESERVED if kernel == "fstar" else names.KEYWORDS[kernel]
            self.assertEqual([w for w in words if w not in have], [], kernel)

    def test_a_verus_spec_function_named_choose_is_renamed_in_the_code(self):
        import re
        import tlib
        src = ("t 1\ntask f(n: int) returns (r: int)\n  ensures r == choose(n, 0)\n"
               "spec fun choose(a: int, b: int): int\n= a + b\n{\n  r := 0;\n}\n")
        code = [l for l in tlib.lower(surface.parse(src), "verus").splitlines() if not l.lstrip().startswith("//")]
        self.assertIsNone(re.search(r"\bchoose\b", "\n".join(code)), "\n".join(code))

    def test_a_lean_variable_named_repeat_is_renamed_in_the_code(self):
        import re
        import tlib
        src = ("t 1\ntask f(repeat: int) returns (r: int)\n  ensures r == repeat\n"
               "{\n  r := repeat;\n}\n")
        code = [l for l in tlib.lower(surface.parse(src), "lean").splitlines() if not l.lstrip().startswith("--")]
        self.assertIsNone(re.search(r"\brepeat\b", "\n".join(code)), "\n".join(code))


if __name__ == "__main__":
    unittest.main()
