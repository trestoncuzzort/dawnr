"""A loop's invariants are proved where the loop starts (cloud review of 2026-12-09, finding lower-lean-F1).

The single-loop lowering takes the invariants as hypotheses in every definedness theorem, and its contract theorem
has an alternative that proves the ensures by unfolding the task's function, which never reaches the entry proofs.
So a loop whose invariant was false on entry, guarding a read past the end of a sequence, came out VERIFIED. The
loop rule needs the invariant "true on initiation" (C. A. R. Hoare, "An Axiomatic Basis for Computer Programming",
CACM 12(10), 1969, rule D3); each invariant at the entry state is its own theorem now.
"""
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import surface  # noqa: E402
from lower_lean import lower  # noqa: E402

# For a sequence of nine or more elements the body reads s[len(s)], which t leaves undefined. The first invariant
# would rule that out, but it is false on entry for exactly those sequences, and nothing proved it there.
ENTRY_FALSE = """t 1
gate loops
task entry_false(s: seq) returns (r: int)
  ensures r == 0
{
  r := 0;
  var i: int := 0;
  while i < 1
    invariant len(s) <= 8
    invariant r == 0
    decreases 1 - i
  {
    if len(s) > 8 {
      r := s[len(s)] * 0;
    }
    i := i + 1;
  }
}
"""

# The same loop with the guard the program needs: the invariant holds on entry, so it still proves.
ENTRY_TRUE = ENTRY_FALSE.replace("entry_false(s: seq) returns (r: int)\n",
                                 "entry_true(s: seq) returns (r: int)\n  requires len(s) <= 8\n")


def lowered(text):
    task = surface.parse(text)
    return lower(task, task["body"])


def test_each_invariant_is_a_theorem_at_the_entry_state():
    src = lowered(ENTRY_FALSE)
    assert "theorem entry_false_t_entry1 (s : List Int) :\n    ((((s).length : Int)) ≤ (8 : Int)) :=" in src, src
    # the second invariant, r == 0, at the entry state where r is 0
    assert "theorem entry_false_t_entry2 (s : List Int) :\n    ((0 : Int) = (0 : Int)) :=" in src, src
    assert "entry_false_t_entry3" not in src
    # under a requires, the entry theorem has it as a hypothesis
    assert "theorem entry_true_t_entry1 (s : List Int) (hpre : " in lowered(ENTRY_TRUE)


def _lean_verdict(text, tmp):
    import verifiers.lean as lean
    path = Path(tmp) / "unit.lean"
    path.write_text(lowered(text))
    return lean.verify(path)


@pytest.mark.skipif(shutil.which("lean") is None, reason="lean is not installed")
def test_a_loop_whose_invariant_is_false_on_entry_is_not_verified():
    import verifiers.lean as lean
    with tempfile.TemporaryDirectory() as tmp:
        assert _lean_verdict(ENTRY_FALSE, tmp).outcome == lean.Outcome.UNPROVED
    with tempfile.TemporaryDirectory() as tmp:
        assert _lean_verdict(ENTRY_TRUE, tmp).outcome == lean.Outcome.VERIFIED
