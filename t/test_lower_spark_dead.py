"""A statement keeps its checks in SPARK when nothing reads what it leaves (review of 2026-12-09).

The SPARK lowering builds one expression function by substitution, so a value the result never reads left no text,
and with it went the checks t makes when the statement runs (finding lower-spark-F1): a dead division by zero, a
dead loop entered with its invariant false, a dead read past the end and a dead self-call that never stops were
each VERIFIED. A lemma called in a loop that can return lost its requires (lower-spark-F2), and an initialiser's
obligation had no path guard, so a correct program with a division under `if b != 0` was refused (lower-spark-F3).
An assignment's precondition is "dom.E and R[x:=E]", dom.E holding where E is well defined (D. Gries and F. B.
Schneider, "A Logical Approach to Discrete Math", 1993, Ch. 10), whether or not R reads x.
"""
import tempfile
import unittest
from pathlib import Path

import lower_spark
import surface
from verifiers import Outcome, flake_check
from verifiers import spark

DEAD_DIV = """t 1
task dead_div(a: int, b: int) returns (r: int)
  ensures r == a + b + 1
{
  r := a + b + 1;
  var q: int := 0;
  q := 1 / (a * a + b * b - 1000001);
}
"""

DEAD_LOOP = """t 1
gate loops
task dead_loop(n: int) returns (r: int)
  ensures r == n + 1
{
  var j: int := n;
  while j != 0
    invariant j >= 0
    decreases j
  {
    j := j - 1;
  }
  r := n + 1;
}
"""

DEAD_INDEX = """t 1
task dead_index(s: seq) returns (r: int)
  ensures r == len(s)
{
  var x: int := 0;
  if len(s) > 40 {
    x := s[len(s)];
  }
  r := len(s);
}
"""

DEAD_SELFCALL = """t 1
gate recursion
task dead_selfcall(n: int) returns (r: int)
  ensures r == n + 1
  decreases n
{
  var x: int := dead_selfcall(n + 1);
  r := n + 1;
}
"""

LEMMA_IN_RETURNING_LOOP = """t 1
gate loops
task lemma_return(n: int) returns (r: int)
  requires n >= 0
  ensures r == 0
lemma need_pos(k: int)
  requires k > 0
  ensures true
{
}
{
  var i: int := 0;
  while i < n
    invariant i >= 0 and i <= n
    decreases n - i
  {
    need_pos(0 - 1);
    if i == 5 {
      return 0;
    }
    i := i + 1;
  }
  r := 0;
}
"""

GUARDED_DIV = """t 1
task guarded_div(a: int, b: int) returns (r: int)
  ensures b == 0 ==> r == 0
{
  if b != 0 {
    var q: int := a / b;
    r := q + 1;
  } else {
    r := 0;
  }
}
"""

TAIL_SELFCALL = """t 1
gate recursion
task tail_selfcall(n: int) returns (r: int)
  requires n >= 0
  ensures r == 0
  decreases n
{
  if n == 0 {
    r := 0;
  } else {
    r := tail_selfcall(n - 1);
  }
}
"""

READ_ON_ONE_BRANCH = """t 1
task read_on_one_branch(a: int, b: int) returns (r: int)
  ensures true
{
  var q: int := 1 / a;
  if b > 0 {
    r := q;
  } else {
    r := 0;
  }
}
"""

READ_UNDER_ANOTHER_GUARD = """t 1
task read_under_another_guard(a: int, b: int) returns (r: int)
  ensures true
{
  var q: int := 0;
  if a > 0 {
    q := 1 / b;
  } else {
    q := 2;
  }
  if b > 0 {
    r := q;
  } else {
    r := 0;
  }
}
"""

READ_ON_BOTH_BRANCHES = """t 1
task read_on_both_branches(a: int, b: int) returns (r: int)
  requires a != 0
  ensures true
{
  var q: int := 1 / a;
  if b > 0 {
    r := q;
  } else {
    if b < 0 {
      r := q;
    } else {
      r := q;
    }
  }
}
"""


def lowered(text):
    task = surface.parse(text)
    return lower_spark.lower(task, task["body"])


class DeadStatementTextTests(unittest.TestCase):
    """What the lowering writes; no prover needed."""

    def test_a_division_nothing_reads_is_still_evaluated(self):
        src = lowered(DEAD_DIV)
        div = "T_Div (Big_Integer'(1), (((A * A) + (B * B)) - Big_Integer'(1000001)))"
        self.assertIn(f"(if ({div} = {div})", src)

    def test_a_loop_nothing_reads_is_still_called(self):
        src = lowered(DEAD_LOOP)
        self.assertIn("(if (W_1 (N, Big_Integer'(0), N).J = W_1 (N, Big_Integer'(0), N).J)", src)

    def test_an_initialiser_is_owed_only_on_its_own_branch(self):
        src = lowered(GUARDED_DIV)
        self.assertIn("(if ((B /= Big_Integer'(0))) then T_Div (A, B) = T_Div (A, B) else True)", src)

    def test_a_value_the_result_computes_anyway_is_not_computed_twice(self):
        src = lowered(TAIL_SELFCALL)
        self.assertEqual(src.count("F ((N - Big_Integer'(1)))"), 1, src)
        src = lowered(READ_ON_BOTH_BRANCHES)
        self.assertNotIn("T_Div (Big_Integer'(1), A) = ", src)

    def test_a_value_read_on_some_paths_only_is_still_owed(self):
        self.assertIn("(T_Div (Big_Integer'(1), A) = T_Div (Big_Integer'(1), A))", lowered(READ_ON_ONE_BRANCH))
        self.assertIn("(if ((A > Big_Integer'(0))) then T_Div (Big_Integer'(1), B) = T_Div (Big_Integer'(1), B) "
                      "else True)", lowered(READ_UNDER_ANOTHER_GUARD))


@unittest.skipUnless(spark.GNATPROVE, "GNATprove is not installed")
class DeadStatementKernelTests(unittest.TestCase):
    def verdict(self, text):
        with tempfile.TemporaryDirectory(prefix="t-spark-dead-") as directory:
            path = Path(directory) / "unit.ads"
            path.write_text(lowered(text))
            result, agreed = flake_check(spark.verify, path, 1)
            return result

    def test_checks_of_statements_nothing_reads_are_proved(self):
        for name, text in (("division", DEAD_DIV), ("loop", DEAD_LOOP), ("index", DEAD_INDEX),
                           ("self-call", DEAD_SELFCALL), ("lemma", LEMMA_IN_RETURNING_LOOP),
                           ("one branch", READ_ON_ONE_BRANCH), ("another guard", READ_UNDER_ANOTHER_GUARD)):
            with self.subTest(case=name):
                result = self.verdict(text)
                self.assertIn(result.outcome, {Outcome.UNPROVED, Outcome.TIMEOUT}, result)

    def test_a_division_under_its_guard_proves(self):
        self.assertEqual(self.verdict(GUARDED_DIV).outcome, Outcome.VERIFIED)

    def test_a_value_the_result_computes_proves_as_before(self):
        for name, text in (("self-call", TAIL_SELFCALL), ("both branches", READ_ON_BOTH_BRANCHES)):
            with self.subTest(case=name):
                self.assertEqual(self.verdict(text).outcome, Outcome.VERIFIED)


if __name__ == "__main__":
    unittest.main()
