#!/usr/bin/env python3
"""t/vocabulary.py: the words each lowering writes itself, found in the texts it writes.

names.py respells a task's name that the prover's text would read as something else. For that it has to know the text's
own words: what a lowering declares, what it binds (a hypothesis, a loop's helper) and what it uses of the prover's
library without a path. A list kept by hand missed some each time: the names a text *uses* were not among the names it
*declares*, and F*'s `fst` let a false contract through. So the list is read from the texts:

1. every name of a task is replaced by a placeholder of its kind (`zv3q` for a variable, `zf0q` for a spec function);
2. the task and its twin, with the twin's witness, are lowered for the seven kernels;
3. an identifier with a placeholder in it is a FORM, the way the kernel writes that kind of name (`sf_{f}`, `{v}_len`);
   every other one is a WORD of the lowering, `near` when its declaration also holds a variable of the task and `far`
   when it does not: a variable of the task is in scope only in the first kind.

Left out: a keyword of `names.KEYWORDS`, which is reserved anyway; what stands behind a path (`FStar.Seq.index` gives
`FStar`, not `index`); what t cannot spell (`_h1`, `x'`); and what starts with `t_`, which names.clashes respells
whatever it is (Rocq's lowering does so itself, and there `tn_` starts the names that `names.sanitize` made). So is a
lowercase letter in a declaration that holds no name of the task: the text binds it there itself, since no library
declares one (Rocq's `O`, `S` and `Z` are capitals). A number is written `#`, so `hinv1` stands for every `hinv<k>`.

One prover also refuses a declaration for a name no text of ours writes: in Lean `inductive Seq` meets the library's own
`Seq`. The others let a file declare it again. So Lean is asked for the names it declares without a path (`library`).

  python3 t/vocabulary.py --write     read every committed task (some minutes) and write t/vocabulary.json
  python3 t/vocabulary.py             read them and say what t/vocabulary.json does not have

`sample` in the file is a set of tasks that together reach every word and form all of them reach, chosen greedily, the
task that adds most first. test_vocabulary.py lowers the sample, and any task that is newer than the file.
"""
from __future__ import annotations

import collections
import functools
import importlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import check_wf                                                 # noqa: E402
import harness                                                  # noqa: E402
import names                                                    # noqa: E402
import tasks_io                                                 # noqa: E402

FILE = HERE / "vocabulary.json"
KERNELS = ("dafny", "verus", "framac", "spark", "lean", "rocq", "fstar")
FOLDERS = ("tasks", "lemmas", "methods", "autonomy")
_SLASH, _PAREN = r"//[^\n]*|/\*.*?\*/", r"\(\*.*?\*\)"
_COMMENT = {"dafny": _SLASH, "verus": _SLASH, "framac": r"(?<!/)//(?!@)[^\n]*", "spark": r"--[^\n]*", "rocq": _PAREN,
            "fstar": r"//[^\n]*|" + _PAREN, "lean": r"--[^\n]*|/-.*?-/"}
# Where a declaration starts: a line that is not indented, but for the texts that nest or indent them.
_CUT = {"spark": r"(?mi)^(?=\s*(?:function|procedure|package|type|subtype)\b)",
        "framac": r"(?m)^(?=\S|\s*(?:logic|axiom|lemma|predicate|axiomatic)\b)",
        "rocq": r"(?m)^(?=(?:Lemma|Theorem|Definition|Fixpoint|Example|Program|Ltac|Inductive|Module|Require|From|Open"
                r"|Import)\b)"}
_WORD = re.compile(r"(?<![\w'\\.])(?<!::)[A-Za-z_][\w']*")
_HOLDER = re.compile(r"(?i)z([vdlmfctk])\d+q")


def with_placeholders(task: dict) -> dict:
    """The task with each name spelled as its kind and a number: `zv0q`, and `Zt0q` for a datatype or constructor."""
    kinds, mapping = names._kinds(task), {}
    for kind, given in kinds.items():
        for i, n in enumerate(sorted(given)):
            # a call and a field are looked up by the name alone (names._of), the others by their kind
            key = (kind, n) if kind in "vtc" else n
            if key in mapping:
                raise ValueError(f"{n} is two things in this task")
            mapping[key] = f"{'Z' if kind in 'tc' else 'z'}{kind}{i}q"
    return names._renamed(task, mapping)


def read(text: str, kernel: str) -> tuple[set[str], set[str], set[str]]:
    """(near, far, forms) of one lowered text whose task has placeholders."""
    text = re.sub(r'"[^"\n]*"', " ", re.sub(_COMMENT[kernel], " ", text, flags=re.S))
    keywords = {k.lower() for k in names.KEYWORDS[kernel]}
    near, far, forms = set(), set(), set()
    for part in re.split(_CUT.get(kernel, r"\n(?=\S)"), text):
        words = {w.lower() if kernel == "spark" else w for w in _WORD.findall(part)}
        holders = {k.lower() for k in _HOLDER.findall(part)}
        held = "v" in holders
        for w in words:
            if not holders and len(w) == 1 and w.islower() or w.startswith("_") or "'" in w or w.lower().startswith("tn_" if kernel == "rocq" else "t_"):
                continue

            def slot(m):
                return "{%s%s}" % ("^" if m[0][0] == "Z" and m[1] not in "tc" else "", m[1])
            said = re.sub(r"\d+", "#", _HOLDER.sub(slot, w))
            if "{" in said:
                forms.add(said)
            elif w.lower() not in keywords and not w.startswith("t_"):
                (near if held else far).add(said)
    return near, far - near, forms


def words_of(task: dict, twin: bool = True) -> dict[str, tuple[set[str], set[str], set[str]]]:
    """`read` of the task's texts, real body and twin, for each kernel that lowers it."""
    task = with_placeholders(task)
    bodies = [(task["body"], None)]
    if twin:
        body, _, witness = harness.twin_cached(task)
        bodies += [(body, witness)] if body is not None else []
    out = {}
    for kernel in KERNELS:
        lower, got = importlib.import_module("lower_" + kernel).lower, (set(), set(), set())
        for body, witness in bodies:
            try:
                text = lower(task, body, witness)
            except Exception:                                   # noqa: BLE001  no text, so nothing to read
                continue
            for have, new in zip(got, read(text, kernel)):
                have |= new
        out[kernel] = got
    return out


_ROOTS = """import Lean
open Lean
run_cmd do
  let env ← getEnv
  for (n, _) in env.constants.map₁.toList do
    if let .str .anonymous s := n then
      if let some i := env.getModuleIdxFor? n then
        if env.header.moduleNames[i.toNat]!.getRoot == `Init then IO.println s
"""


def lean_library() -> list[str]:
    """The names without a path that Lean's `Init` declares, which every file of ours starts from, as far as t can spell
    them; nothing without Lean."""
    if shutil.which("lean") is None:
        return []
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "roots.lean").write_text(_ROOTS, encoding="utf-8")
        said = subprocess.run(["lean", "roots.lean"], cwd=d, capture_output=True, text=True, timeout=300, check=True).stdout
    return sorted({n for n in said.splitlines() if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", n)})


@functools.lru_cache(maxsize=1)
def recorded() -> dict:
    return json.loads(FILE.read_text(encoding="utf-8"))


def committed() -> list[str]:
    """The task files of the four folders of tasks, as paths from t/."""
    return [str(p.relative_to(HERE)) for d in FOLDERS for p in sorted((HERE / d).glob("*.t"))]


def missing(paths) -> dict[str, set[str]]:
    """What the texts of these tasks write that t/vocabulary.json does not have, by kernel."""
    out = collections.defaultdict(set)
    have = {k: (set(v["near"]), set(v["near"]) | set(v["far"]), set(v["forms"])) for k, v in recorded()["kernels"].items()}
    for path in paths:
        for kernel, got in words_of(tasks_io.load_task(HERE / path)).items():
            for new, old in zip(got, have[kernel]):
                out[kernel] |= new - old
    return {k: v for k, v in out.items() if v}


def _one(item) -> tuple[str, dict]:
    path, task = item
    try:
        task = tasks_io.load_task(HERE / path) if task is None else task
        if check_wf.check_wf(task):
            return path, {}
        return path, words_of(task, twin=task is not None and path.split("/")[0] in (*FOLDERS, "probe"))
    except Exception:                                           # noqa: BLE001  a file that is no task, a search that ends
        return path, {}


def main(argv: list[str]) -> int:
    from concurrent.futures import ProcessPoolExecutor
    import conformance
    every = [(p, None) for p in committed()]
    every += [(f"probe/{i['name']}", i["task"]) for i in conformance.probe_manifest()]
    every += [(str(p.relative_to(HERE)), None) for p in sorted(HERE.rglob("*.t")) if p.parent.name not in FOLDERS
              or p.parent.parent != HERE]
    with ProcessPoolExecutor(4) as pool:
        got = {path: words for path, words in pool.map(_one, every, chunksize=4) if words}
    kernels = {}
    for k in KERNELS:
        near, far, forms = (set().union(*(w[k][i] for w in got.values())) for i in range(3))
        kernels[k] = {"near": sorted(near), "far": sorted(far - near), "forms": sorted(forms)}
    kernels["lean"]["library"] = lean_library() or recorded()["kernels"]["lean"]["library"]
    if "--write" not in argv:
        new = {k: sorted(set(kernels[k][p]) - set(recorded()["kernels"][k][p])) for k in KERNELS for p in ("near", "forms")}
        print(len(got), "tasks;", new)
        return int(any(new.values()))
    # the sample: only of the four folders, each word as the class its kernel has it in
    adds = {p: {(k, i, w) for k, three in got[p].items() for i, some in enumerate(three) for w in some}
            for p in committed() if p in got}
    left, sample = set().union(*adds.values()), []
    while left:
        best = max(sorted(adds), key=lambda p: len(adds[p] & left))
        sample.append(best)
        left -= adds[best]
    said = {"about": "written by t/vocabulary.py --write; read by names.py", "read": sorted(adds), "sample": sorted(sample),
            "kernels": kernels}
    text = json.dumps(said, indent=1, ensure_ascii=False)
    # one line for each list: the file is read in a diff, not from top to bottom
    text = re.sub(r"\[\s+([^\]]*?)\s+\]", lambda m: "[" + re.sub(r"\s*\n\s*", " ", m[1]) + "]", text)
    FILE.write_text(text + "\n", encoding="utf-8")
    print(len(got), "tasks,", len(sample), "in the sample;",
          {k: [len(v[x]) for x in ("near", "far", "forms")] for k, v in kernels.items()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
