"""t.verifiers.framac, the sixth kernel: Frama-C/WP over ACSL contracts.

MEASURE WITNESS, checked not changed, 2026-09-11 (ROADMAP 13.4,
framac-measure). lower_framac.py's new `_measure_certificate` reuses the
SAME `CERT_FN`/`CERT_GOAL` names `_value_certificate`/`_undef_certificate`
already use, and this file's REFUTED doctrine (below) reads the kernel's
own report for that goal name generically, never branching on the
witness `_kind` that produced it -- confirmed by reading this file
end to end rather than assumed: no `_kind`/`witness(` reference exists
here. So a "measure"-kind certificate needed no change in this file to
be read as REFUTED with the witness in its message; MEASURED on
fz_p_badvariant (real: timeout -> refuted, the certificate's own audit
set accepted) and, separately and honestly, NOT on fz_p_badrec/
fz_p_badrec2 (real stays "vacuous" before and after this patch --
`g(n) = g(n) + 1`'s own recursive ACSL `logic function` axiom already
makes the file's hypotheses derive \\false, caught by `_vacuity_smoke`
BEFORE this file ever reaches the certificate-goal check; a certificate
in an already-inconsistent theory proves nothing new, and closing that
gap is a different, unmeasured fix to how a non-terminating recursive
logic function gets axiomatized, not to how a measure certificate is
read).

Pins: Frama-C 33.0 (Arsenic) + alt-ergo 2.4.3-free (NEVER opam's alt-ergo
2.6.x, which is non-commercial, the WS-7 licensing catch), via opam.

THE REFUTED DOCTRINE, remeasured 2026-09-02, because the old one violated
the law verifiers/__init__.py states (ROADMAP 10.7: a goal whose own status
was Timeout scored REFUTED). The load-bearing measurement, side by side at
the pinned budget: a trivially false ground postcondition (ensures \\result
== 1 on a function returning 0) and a true but unprovable lemma (Lagrange
four squares) BOTH come back [Stepout]; -wp-counter-examples changes
neither, because alt-ergo 2.4.3 has no counterexample driver under WP, so
WP's Invalid status is unreachable on this toolchain and no run here has
ever produced it. Falsity and hardness are indistinguishable by prover
status, so NO prover status mints REFUTED. The partition of an unproved
file is per goal, from the kernel's own report: any unproved goal whose
status is Timeout or Stepout (a pinned budget fired, wall or steps) makes
the file TIMEOUT; anything else unproved makes it UNPROVED. Outcome.TIMEOUT
therefore covers both the WALL backstop and a budget-ended goal.

REFUTED is minted by exactly one thing, the REFUTATION CERTIFICATE
(shared protocol across all seven columns): lower_framac.py may append to a
twin file one function, t_certificate, replaying the twin computation at the
measured witness input as branch-free ground code whose branch decisions
are themselves emitted goals, ending in one assert named
t_refutation_certificate that negates the instantiated ensures. This
adapter mints REFUTED if and only if that goal is declared in the kernel's
per-goal report AND the kernel accepted it AND every other goal in the
certificate's audit set (the certificate function's goals, smoke included,
plus every function-less global goal such as the termination lemmas) is
accepted, under the full existing audit discipline. Two hard rules, both
enforced below: a file carrying the certificate name can NEVER mint
VERIFIED, so planting the name in a real program only demotes it; and a
certificate the kernel rejects mints UNPROVED, never REFUTED. Measured
2026-09-02: all five value-witness twins (abs, factorial, fib, gcd, max)
carry a certificate discharged by Qed or alt-ergo in milliseconds,
recursive logic functions unfolding at ground arguments included
(fact(2) in 6ms), while each twin's own ensures goal stays Stepout.

THE SEMANTIC DECISION, half of which was wrong until 2026-09-01: without
-wp-rte, WP reasons about C integer ARITHMETIC mathematically, so -wp-rte
stays deliberately absent and the machine-int arm is a later gate, same as
Verus's exec/i64 arm. But the TYPING is a separate knob, and its default was
not t's semantics at all: -wp-model now pins Typed+nat, without which every
C `int` came with is_sint32 and the kernel proved bounded theorems for
unbounded t tasks. See MODEL below for the measurement.

-wp-cache none because a proof cache poisons flake_check: a cached verdict
re-measures nothing.

THE AUDIT ARCHITECTURE (Wave-2/3, all points measured 2026-08-31):

* VERIFIED requires the positive line `[wp] Proved goals: N / N` with N >= 1,
  anchored at start-of-line and taken from the LAST occurrence, plus exit 0.
  Source echoes in kernel diagnostics are indented with a line number
  (measured on parse_error.c), so a source line cannot forge the anchor.
* The ban scan runs on the kernel's OWN normalized view (`frama-c -print`):
  macros are expanded (macro_axiom.c), backslash-newline splices are undone
  (splice_axiom.c), and plain C comments are dropped (overfire_admit.c),
  three evasions the raw regex provably mis-scores. Raw-text scanning is only
  the fallback when the file does not parse, where VERIFIED is unreachable.
* `axiomatic`/`axiom` are banned because WP assumes axioms globally and emits
  NO goal for them: axiom_false.c and axiom_nofalse.c both closed
  `Proved goals: 4 / 4` over a false axiom. `lemma` and `check` are NOT
  banned: their obligations are emitted (lemma_false.c measured 4/5).
* Every WP budget knob is pinned, none left at its default: -wp-steps,
  -wp-timeout, -wp-smoke-timeout and -wp-par (whose default is the machine's
  core count), all four echoed into Result.budget, plus
  -wp-smoke-dead-local-init to complete the smoke family (the one smoke class
  WP leaves off by default). All 11
  honest tasks stay N / N and all 11 twins stay N < M with the full set on
  (measured across out/*.c). See the constants for the sizing measurement,
  including the correction it forced: on the twins the failing goal ends
  with a budget status (`[Timeout]` at the 2s sizing walls, `[Stepout]` at
  the current 10s/20000 pins), so those cells read TIMEOUT, and the wall is
  pinned small and stated rather than raised until steps bind, a point 30s
  of budget failed to reach.
* TOOL_ERROR is live: absent/dead kernel binary, empty kernel output,
  `[wp] User Error` / `Plug-in wp aborted` (measured with an unknown prover:
  exit 1, no Proved line, so exit codes alone cannot be trusted), and a
  `Failed:` prover status outside a smoke test. A prover failure is never
  REFUTED, because it is not evidence.

THE TWO SEMANTIC VACUITY INSTRUMENTS, and the measured division of labour:

1. -wp-smoke-tests, WP's own instrument: it asks the prover to derive \\false
   from each contract's hypotheses and from each program point's path
   condition, and reports `(Doomed)` / `Failed smoke-test`. That catches
   vacuity sitting in a *hypothesis position*, `requires 0 == 1` and
   `requires bad(x) >= 0` over an inconsistent definition both measured
   Doomed (requires_false.c, e2_reqbad.c).

2. THE CONSISTENCY PROBE, this adapter's kernel-native answer to what smoke
   provably cannot see. Measured 2026-08-31: smoke tests catch NEITHER of the
   two non-well-founded-definition probes, because the contradiction is
   laundered into an ensures *antecedent*, which is not a smoke position, and
   because alt-ergo only instantiates a definition axiom when a term over
   that symbol is in scope: no smoke goal mentions the symbol, so
   `Smoke Tests: 1 / 1` passes over a theory that is flatly inconsistent.
   Both holes are live soundness failures, not cosmetic ones: with
   `logic integer bad(integer n) = bad(n) + 1;` in scope,
   `ensures bad(x) >= 0 ==> \\result == 998` on a function returning 999 was
   VERIFIED 4 / 4 (e1_wrong.c), and the predicate form
   `predicate bad(integer n) = ! bad(n);` did the same (e3_pred_wrong.c).

   So the adapter puts the term in scope and asks the kernel. For every
   RECURSIVE logic/predicate definition in the kernel's own normalized AST it
   synthesizes two probe functions carrying COMPLEMENTARY preconditions over
   that symbol, `F(a) >= 0` / `F(a) < 0` for a logic function, `P(a)` /
   `!P(a)` for a predicate, and re-runs WP restricted to them with -wp-fct.
   No consistent theory can make both members of a complementary pair
   underivable-from, so BOTH smoke goals coming back `(Doomed)` is a kernel
   proof that the file's logic environment is inconsistent -> VACUOUS. The
   verdict is the prover's, not a regex's, and the AND over the pair is what
   makes it one-sided: a merely lopsided definition (fact is never negative,
   so `fact(a) < 0` is genuinely unsatisfiable) dooms at most one side.
   Measured: both probes Doomed on both holes; `Smoke Tests: 2 / 2` (neither
   doomed) on the honest recursive lowerings count_matches and factorial.

3. THE STRUCTURAL BACKSTOP, second line only. A non-well-founded recursive
   definition is an inconsistency vector whether or not alt-ergo finds the
   contradiction at this budget, and WP checks logic-function termination
   never (lower_framac.py's docstring records the same measurement from the
   other side). Frama-C 33 has no `decreases` clause for a logic definition
   at all: `decreases` inside a `logic ... = ...;` annotation is a parse
   error, measured, so the only expressible well-foundedness obligation is
   the emitted-goal form the lowering already produces: one
   `lemma <F>_terminates_<k>` per recursive call, stating that the measure is
   bounded and decreases, ahead of F's definition and calling neither F nor
   its definedness predicate. A recursive F without that is refused.
   This is a naming convention and is therefore NOT what the soundness claim
   rests on. Instrument 2 runs first and decides on kernel evidence; this
   only fails closed on definitions whose inconsistency alt-ergo did not
   find.

4. VACUOUS-3, FIXED 2026-09-10 (third pass). lower_framac.py's own note
   (same date, its "VACUOUS-3" section) diagnosed three lifted tasks
   reading verified/vacuous (both `main_v` tasks and countToAndReturnN):
   each twin's COMPARE-FLIP on a loop guard makes the task's OWN loop
   invariant (carried verbatim, untouched by the twin operator) false at
   the twin's actual exit, so WP correctly dooms the post-loop statement
   as UNREACHABLE while ALSO correctly failing the genuine invariant-
   preservation goal with an honest [Stepout]. CONFIRMED here, not taken
   on faith: re-ran all three twins directly and read `-wp-report-json`
   against the console text side by side. On countToAndReturnN's twin the
   doomed goal's JSON entry is `{"goal":
   "typed_nat_m2_tmp_..._exo4_6", "property": "..._wp_smoke_dead_code_s8",
   "smoke": true, "passed": false}`, while the CONSOLE line naming that
   same goal is `[wp] [Failed] (Doomed)
   typed_nat_m2_tmp_tmp2laaavvl_software_verification_exercices_exo4_6`:
   a bare numeral, no smoke-class substring anywhere. WP truncates a
   doomed goal's printed id to the enclosing function's name plus a bare
   statement number once the full name would be long; MEASURED against a
   short-named counter-probe in the same run, `requires 0 == 1;`, whose
   goal prints in full as `typed_nat_f_wp_smoke_default_requires`. So
   `_vacuity_smoke`'s old `_DOOMED_GOAL` regex, which reads only the
   console id, found no class to match against `_UNREACHABLE_SMOKE` on
   the long-named case, and misread an honest failed proof (the twin's
   own invariant is not preserved, its exit unreachable relative to that
   invariant, which the flip rule counts as UNPROVED or REFUTED) as
   contract vacuity.

   FIXED: `_vacuity_smoke` now takes the kernel's own JSON report and, for
   every doomed smoke goal (`smoke: true, passed: false`), reads its class
   from the `property` field instead of the console id, because `property`
   is written from the goal's structured origin and is never subject to
   the console's identifier-length truncation (confirmed on both the
   truncated and the untruncated case above: the same `wp_smoke_dead_*`
   and `wp_smoke_default_requires` classes are present in `property`
   either way). The console-text path (`_DOOMED_GOAL` over the raw output)
   is kept, byte-for-byte, as the fallback for when `_load_report` returns
   None (an unparseable file, where VERIFIED and the certificate path are
   already unreachable anyway). MEASURED: all three named rows move
   verified/vacuous -> verified/refuted, COUNTING under the flip rule
   (the certificate's own audit set was already fully accepted; only the
   misclassification stood between it and REFUTED).

   REGRESSION: the committed matrix, all 23 `t/tasks/*.json`, framac
   column, relowered and reverified end to end via
   `run_par.lower_and_dispatch` (present = [("framac", lower_framac.lower,
   "c")], jobs=1): 22 rows read verified/refuted and swap_rows reads
   abstain/abstain, BEFORE and AFTER this change, byte-identical to each
   other and to the committed AGREEMENT.md; no cell moved. Two hand-
   written probes exercise the direction this fix must NOT touch:
   `requires 0 == 1;` and `requires x > 0 && x < 0;` (contradictory
   through two conjuncts) both still read VACUOUS after the change --
   each doomed goal's `property` is `f_wp_smoke_default_requires`, matched
   by neither `_UNREACHABLE_SMOKE` alternative, so `is_vacuity` stays True
   exactly as before.

   WIDER THAN THE NAMED THREE, MEASURED not assumed: every lifted row in
   the coverage census whose framac column contains "vacuous" anywhere
   (17 of the 277, not only the three lower_framac.py named) was re-run
   directly, before and after, the same way. 16 of 17 changed. All three
   named rows move to verified/refuted as above; five more (sum, pow,
   sumIntsLoop, euclidianDiv, formal_verication.../allow42) share the
   identical long-name-truncation shape and ALSO move verified/vacuous ->
   verified/refuted, newly counting; six timeout-real rows (calcF, mod2,
   computeFib, findPositionOfElement, fine_tune_examples_50_examples_41,
   and intDivImpl on its real side) move their vacuous twin/real cell to
   refuted/timeout, still not counting (the real side never reached
   verified) but no longer a false vacuity claim either; findMax's twin
   moves vacuous -> timeout (still not REFUTED at this budget, honestly
   so); ninetyOne's real moves vacuous -> timeout. Every move is VACUOUS
   to a DIFFERENT outcome, never the reverse, and no row moved out of a
   verified/refuted or abstain/abstain cell -- a strict improvement under
   the flip rule, never a demotion. The one row unchanged either side,
   `prog_fun_solutions_.../mockexam2/problem5` (vacuous/vacuous both
   times), is the control: its doomed goal's own `property` is a
   hypothesis-position class this file has always refused, so the fix
   correctly leaves it exactly where it was.

   OPEN, untouched by this pass: the other four named sole-blocker tasks
   in the coverage census's framac row (mfirstCero's `spec_fun` calls
   in executable position, factorialOfLastDigit similarly, ghost/triple's
   conditionally-evaluated `at`, swap's timeout) are each a different
   defect, left for whichever pass takes them next.

5. LIST-RESULT PROBE, FIXED 2026-09-27 (feat/framac-seq-fun review). Instrument
   2's own eligibility check (`_recursive_defs`'s "typed" flag, now
   `_restype`) looked only at a recursive symbol's PARAMETER types, never
   its RESULT type, so a `\\list<integer>`-returning `logic` definition
   (`spec_fun_acsl`'s new route, SPEC.md "Seq-valued spec_funs (v1)") was
   probed with the int shape, `(call) >= 0` / `(call) < 0` -- an ACSL type
   error against a `\\list` result. MEASURED (the bug): building that probe
   for double_all.t's own `dbl` and running it gives `annot-error`,
   "comparison of incompatible types: \\list<ℕ> and ℕ", so
   `_consistency_probe` read "probe file produced no WP goals" and ran the
   file's own goals with the recursive theory never checked -- confirmed
   live on a hand-written non-well-founded `logic \\list<integer> bad{L}(n)
   = \\Cons(n, bad{L}(n));`: `ensures \\length(bad(0)) >= 0 ==> \\result ==
   999` on a function returning 0 read VALID, the same failure class
   e1_wrong.c documents for int, now reproduced for list. FIXED:
   `_restype` reads the definition's own return type (the `ret` capture
   group `_LOGIC_DEF` already had, unused until now) and a `\\list<..>`
   result gets a `\\length(call) == 0` / `!= 0` split instead -- ACSL's own
   built-in, always-total length (kernel_internals/typing/logic_builtin.ml,
   WP's Vlist.ml), no bridge predicate, the same complementary-and-
   exhaustive shape over "empty"/"not" that the int shape has over
   "negative"/"not". MEASURED (the fix): the same `bad` file's two probes
   both read `(Doomed)` (frama-c 33.0 / alt-ergo 2.4.3-free), while `dbl`
   (honest) reads `Smoke Tests: 2 / 2`, matching the int/bool measurement
   above exactly. A `logic boolean` result (never emitted today; no
   committed or lifted task declares a recursive one) is fixed the same
   pass, `P`/`!P` like a `predicate`, since `_restype` reads it from the
   same capture group; anything else (`real`, `set<..>`, ...) stays
   unprobed (`typed: False`), same as an untyped parameter always was --
   never mis-probed, only left for the structural backstop (3, above).

CONFORMANCE 2026-09-11 (ROADMAP 13.4, the framac column's 15-probe
assignment named in ../lower_framac.py's own dated note): read in full
against the vacuity-smoke pattern (this file's -wp-smoke-tests /
`_DOOMED_GOAL` / `_UNREACHABLE_SMOKE` machinery above) looking for a
`vac_unsat`/`vac_range`-shaped verifier gap. None of the 15 assigned
probes is a vacuity probe (that family, `vac_unsat`/`vac_range`/
`vac_post`, is explicitly the shared harness-level family this pass does
not own -- see the driving prompt's own family list); every one of the
15 that stayed open is a LOWERING gap (an ABSTAIN from `lower_framac.py`
raising NotImplementedError, never a wrong verdict from this file), so
this file needed no change for them and made none. The two probes this
pass DID close (`fz_p_elemwidth`, `fz_p_seqeq_false`) were both
certificate ground-value bugs in ../lower_framac.py's own array-literal
rendering; this file's REFUTED doctrine (the certificate contract
stated above) was already correct and unchanged.
"""
from __future__ import annotations

import contextlib
import json
import re
import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from . import Outcome, Result, safe_text, sha256_file, run_tree
from .discover import find, missing

FRAMAC = find("T_FRAMAC", ['frama-c'], [".opam/*/bin/frama-c"])
_FRAMAC_WHY = missing("framac", "T_FRAMAC", ['frama-c'], [".opam/*/bin/frama-c"])
DEFAULT_STEPS = 20_000
# a program over doubles gets 100x the steps (Alt-Ergo's float goals report Stepout, the one case where
# a larger limit can help, SPARK UG 7.8 under receipt eeffe70f487e): rate_limit proves at 10x and sat_scale at 100x;
# pid_step still steps out. Integer programs keep DEFAULT_STEPS.
FLOAT_STEPS = 2_000_000
WALL_S = 240
PRINT_WALL_S = 60
PROBE_WALL_S = 120
# WP leaves both at 2s and prints neither, so a version bump could move them
# under a witness silently. Pinned for that reason, and sized by measurement,
# not raised on principle: NO verdict in the 24-cell corpus, the 31 Wave-1
# probes or the 8 hole probes differs between 2s and 30s on either knob. The
# slowest honest goal in out/*.c finishes in 28ms and the slowest smoke goal
# that ever doomed took 13ms, so these are ~350x margins against load on a
# shared box, which is what they are for.
#
# Sizing them is a cost decision because both are pure WALL bounds with no
# step-budget twin: WP exposes -wp-smoke-timeout only, and on a recursive
# definition NO smoke goal is refutable, so each one burns its full wall
# (factorial.c: 5.4s at 2s, 8.0s at 5s, 33s at 30s). Correcting the record
# above: for the twins -wp-steps is NOT what ends the failing goal: every
# twin in out/*.c fails `[Timeout]`, never `[Stepout]`, at 2s and at 30s
# alike, so alt-ergo never reaches 20 000 steps on those VCs and the wall is
# the operative budget bound there. Raising it buys no verdict, only
# ~13s of suite time per extra second, so it stays small and stated.
GOAL_TIMEOUT_S = 10
# the read: at FLOAT_STEPS an honest float goal takes seconds, not milliseconds, and under a clean run's load
# (three cells, four provers each) rate_limit's and sat_scale's slowest goals reached the 10 s wall before the step
# budget, though both verify alone. For a program over doubles the wall goes back to being a backstop.
FLOAT_GOAL_TIMEOUT_S = 120


def _goal_timeout(steps: int) -> int:
    return FLOAT_GOAL_TIMEOUT_S if steps >= FLOAT_STEPS else GOAL_TIMEOUT_S
SMOKE_TIMEOUT_S = 5

# THE ARITHMETIC MODEL, pinned 2026-09-01 because the default one was
# UNSOUND for t. WP's default machine-integer model types every C `int` with
# is_sint32, so the hypothesis `x <= 2^31-1` is handed to the prover for
# free, and SPEC.md says t integers are mathematical and unbounded.
# MEASURED on the differential fuzzer's probes: under the default model
# framac VERIFIED fz_p_intwidth (ensures r <= 2^31-1 with both branches
# live) while dafny, verus, spark, lean, rocq and fstar REFUTED it, and the
# same for fz_p_seqlen (a seq length in an `int` formal) and for a
# seq-element probe no fuzzer task had reached until this repair added it
# (fz_p_elemwidth, `ensures len(s) > 0 ==> s[0] <= 2^31-1`: 10/10 goals
# proved, twin refuted, so the flip rule would have COUNTED it).
# `+nat` is WP's own natural-arithmetic selector: C integers are modelled by
# mathematical integers with no range hypothesis at all, which is exactly
# SPEC.md's int. Under it all three probes are REFUTED with the other six
# kernels, and all 22 committed cells (11 real VERIFIED, 11 twin REFUTED)
# are unchanged, goal counts included.
#
# This is the ONE place the choice can be made: ACSL's unbounded `integer`
# is a LOGIC type, and Frama-C 33 rejects it for a ghost variable and for a
# ghost function's parameters and result (both measured: "syntax error ...
# before or at token"), so no C program lower_framac.py could emit carries
# an unbounded program variable. The lowering emits the C; the model that
# says what a C int MEANS is a flag, and it is pinned here with the rest.
# It only ever REMOVES a hypothesis, so it can turn a proof into a
# non-proof, never the reverse.
MODEL = "Typed+nat"
# WP names every goal after the model; the consistency probe reads goal
# names, so the two must move together.
GOAL_PREFIX = MODEL.lower().replace("+", "_") + "_"

# -wp-par defaults to the machine's core count (measured: `default: 120` on
# this box), which is the roadmap's "prover auto-detect" left unpinned. It is
# verdict-relevant, not cosmetic: the bound that ends a failing goal here is a
# wall, so how much CPU each prover gets decides how far it got, the same
# witness taken at -wp-par 120 and re-taken on a laptop is not the same
# experiment. Pinned at 4, which any machine can honour; on factorial.c the
# measured wall is 22.7s at 1, 10.2s at 4, 8.0s at 8.
PAR = 4

# admit/assumes discharge goals by fiat at the use site; axiomatic/axiom are
# assumed globally with no emitted goal (see module docstring, measured);
# `requires \false` kept although smoke tests subsume it, because the regex is the
# second line and costs nothing.
BANNED = re.compile(
    r"\badmit\b|\bassumes\b|\baxiomatic\b|\baxiom\b|requires\s+\\false",
    re.IGNORECASE)

# Cyrillic/Greek confusables folded to ASCII before the raw fallback scan
# (homoglyph_axiom.c: frama-c rejects the homoglyph identifier -> MALFORMED
# regardless; the fold only upgrades the fallback label, never gates VERIFIED).
_FOLD = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "х": "x", "у": "y",
    "і": "i", "ѕ": "s", "ԁ": "d", "ɑ": "a", "α": "a", "ο": "o", "τ": "t",
    "ι": "i", "А": "A", "Е": "E", "О": "O", "С": "C", "Р": "P", "Х": "X"})

_C_STRING = re.compile(r'"(?:[^"\\\n]|\\.)*"')
_PLAIN_COMMENT = re.compile(r"/\*(?!@).*?\*/|//(?!@)[^\n]*", re.S)   # a `/*@ ... */` annotation is not a comment


def _no_strings(text: str) -> str:
    """The text with every C string literal emptied: a word inside one is no ACSL clause."""
    return _C_STRING.sub('""', text)


def _no_plain_comments(text: str) -> str:
    """The text without its plain C comments; ACSL annotations stay."""
    return _PLAIN_COMMENT.sub(" ", text)


_CERT_ASSERT = re.compile(r"\bassert\s+t_refutation_certificate\s*:\s*(.*?)\s*;", re.S)


def _cert_states_negation(text: str) -> bool:
    """Does the certificate assertion negate something (`!(...)` or `\false`)? lower_framac states the witness
    as the negation of the instantiated clauses; an assertion like `1 == 1` under the name refutes nothing."""
    m = _CERT_ASSERT.search(text)
    if m is None:
        return False
    body = m.group(1).strip()
    # The kernel's default -print uses Unicode, even under LC_ALL=C.
    # Read its negation without changing the source or the proof obligations.
    return body.startswith(("!", "¬")) or re.match(r"\\false\b", body) is not None


_PROVED = re.compile(r"^\[wp\] Proved goals:\s*(\d+)\s*/\s*(\d+)\s*$", re.M)
_STATUS = re.compile(r"^\s+(Qed|Alt-Ergo|Timeout|Stepout|Unknown|Failed)"
                     r":?\s+\d+", re.M)
_DOOMED = re.compile(r"Failed smoke-test|\(Doomed\)")
_SMOKE = re.compile(r"^\s+Smoke Tests:\s+(\d+)\s*/\s*(\d+)", re.M)
# WP names every doomed goal, and the name carries its smoke CLASS. Those
# classes are not one fact. A hypothesis-position class says the contract's
# own assumptions derive \false, which is vacuity and the thing this adapter
# exists to refuse. An unreachability class says a statement cannot be
# reached, which is a fact about the BODY and leaves the theorem proved.
# Measured 2026-09-04: `requires 0 == 1` yields wp_smoke_default_requires,
# while wrapping a body in `if (0 == 0) { A } else { A }` yields
# wp_smoke_dead_code_s8 and _s9 with 10 of 12 goals still proved. Treating
# both as VACUOUS made 19 metamorphic variants vacuous whose contracts are
# exactly as satisfiable as the originals.
_DOOMED_GOAL = re.compile(r"\(Doomed\)\s+(\S+)")
# No \b after the class: WP suffixes the goal with its statement id, as in
# ..._wp_smoke_dead_code_s8, and `_` is a word character.
_UNREACHABLE_SMOKE = re.compile(r"_wp_smoke_(?:dead_code|dead_loop|"
                                r"dead_local_init|dead_call|dead_assumes)(?:_(?:s)?\d+)?$")


def _all_obligations_proved(m, smoke) -> bool:
    """Did every real proof obligation discharge, ignoring smoke goals.

    WP counts its smoke tests inside "Proved goals: P / T", and a smoke goal
    FAILS exactly when the code it guards is unreachable, which is a fact
    about the body and not an unmet obligation. So a program with a dead
    branch could never reach all-proved however sound its contract. Measured
    2026-09-04: wrapping a body in `if (0 == 0) { A } else { A }` gives
    10 / 12 with Smoke Tests 2 / 4, and the 8 real obligations all proved.
    Subtracting the smoke tallies from both sides is safe here because
    hypothesis-position vacuity is decided earlier by _vacuity_smoke, which
    fails closed; this branch can only be reached once that said no."""
    proved, total = int(m.group(1)), int(m.group(2))
    if smoke:
        proved -= int(smoke.group(1))
        total -= int(smoke.group(2))
    return total > 0 and proved == total


_FAILED_N = re.compile(r"^\s+Failed:\s+(\d+)", re.M)


def _failed_outside_smoke(out: str, smoke) -> bool:
    """True when WP reports more failed goals than its smoke tally accounts
    for, which is the prover failing on a real obligation. The rule this
    replaces read the Failed line alone, so a doomed smoke goal, which WP
    counts in BOTH tallies, was reported as a prover failure even though the
    comment beside it said "outside a smoke test". Measured 2026-09-04:
    an unreachable branch gives Failed 2 with Smoke Tests 2 / 4, so all of
    the failures are smoke and none is a tool error."""
    m = _FAILED_N.search(out)
    if not m:
        return False
    failed = int(m.group(1))
    if smoke:
        failed -= int(smoke.group(2)) - int(smoke.group(1))
    return failed > 0


def _vacuity_smoke(out: str, report) -> tuple[bool, list[str]]:
    """(is it vacuity, the doomed goal names/classes). Fails CLOSED: a
    doomed goal whose class this does not recognise counts as vacuity, and
    so does a smoke tally that fell short with no class visible to explain
    it.

    2026-09-10 (third pass): reads the class from the JSON report's
    `property` field when a report was written, because the CONSOLE text's
    goal id does not reliably carry it. MEASURED on the VACUOUS-3 rows
    (lower_framac.py's own note): WP truncates a doomed goal's printed id
    to its enclosing function's name plus a bare statement numeral once the
    full name would be long (`typed_nat_..._exo4_6` on
    countToAndReturnN's twin, no smoke-class substring anywhere in the
    console text), while the SAME class prints in full on a short-named
    function (`typed_nat_f_wp_smoke_default_requires`, this file's own
    reqfalse/reqconj probes below). The JSON `property` field carries the
    class either way (confirmed on both: `..._wp_smoke_dead_code_s8` and
    `..._wp_smoke_default_requires`), because it is written from the goal's
    structured origin, not rendered through the same identifier-length
    limit as the console id. Old behaviour is exactly preserved as the
    fallback for when no report was written (`report is None`, e.g. the
    raw-text path on an unparseable file)."""
    if report is not None:
        doomed = [e for e in report if e.get("smoke") and not e.get("passed")]
        if not doomed:
            return False, []
        classes = [e.get("property") for e in doomed]
        names = [c or e.get("goal", "?") for c, e in zip(classes, doomed)]
        unreachable_only = all(c and _UNREACHABLE_SMOKE.search(c)
                               for c in classes)
        return (not unreachable_only), names
    names = _DOOMED_GOAL.findall(out)
    if not _DOOMED.search(out):
        return False, names
    if not names:
        return True, names          # doomed, but nothing named: refuse
    unreachable_only = all(_UNREACHABLE_SMOKE.search(n) for n in names)
    return (not unreachable_only), names
_FAILED = re.compile(r"^\s+Failed:\s+\d+", re.M)
_TOOLFAIL = re.compile(r"Plug-in wp aborted|\[wp\] User Error")
_PRINT_MARK = "/* Generated by Frama-C */"

# --- refutation-certificate machinery (see the doctrine, module docstring) --
CERT_NAME = "t_refutation_certificate"
# WP names a named assert's goal <model>_<fn>_assert_<name> (measured:
# typed_nat_t_certificate_assert_t_refutation_certificate). Suffix-anchored
# so an identifier merely CONTAINING the name (a task called
# refutation_certificate lowers to refutation_certificate_t, whose unnamed
# assert goal ends _t_assert) can demote a file but never forge acceptance.
_CERT_GOAL = re.compile("_assert_" + CERT_NAME + "$")
# The kernel's verdict vocabulary (frama-c-wp 33.0 report code): none,
# computing, valid, invalid, unknown, timeout, stepout, failed. Budget
# statuses make the file TIMEOUT; everything else unproved is UNPROVED,
# "invalid" included, because that status was unreachable under the pinned
# alt-ergo in every measurement (even ensures \result == 1 over return 0
# comes back stepout) and an unmeasured pathway must not mint.
_BUDGET_VERDICTS = {"timeout", "stepout"}
# Text fallback when the kernel wrote no JSON report: WP prints one line per
# unproved goal, e.g. "[wp] [Stepout] typed_nat_abs_t_ensures (Alt-Ergo)".
_GOAL_LINE = re.compile(r"^\[wp\] \[(Timeout|Stepout|Unknown|Failed)\]"
                        r"\s+(\S+)", re.M)


def _load_report(p: Path):
    """The kernel's per-goal JSON report (-wp-report-json), or None. None
    never mints anything: no report, no certificate, and the unproved
    partition falls back to the per-goal text lines."""
    try:
        entries = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if isinstance(entries, list) and entries and all(isinstance(e, dict)          # an empty one reports nothing
                                                     for e in entries):
        return entries
    return None


# Verdicts under which the solver gave no answer: it crashed or could not read the goal, or never ran it. A smoke
# goal "passes" whenever it was not proved, a crashed solver included, so its `passed` flag cannot be trusted here.
# A timeout or a step limit is an answer and is not in this set.
_UNREAD = {"failed", "none", "computing"}


def _unread_goals(report) -> list:
    """The names of the goals, smoke tests included, that nobody answered."""
    return [e.get("goal", "?") for e in report or []
            if str(e.get("verdict", "")).lower() in _UNREAD]


def _unproved_goals(report, out: str) -> list:
    """(goal, status) for every unproved non-smoke goal, from the JSON
    report when present, else from the per-goal text lines."""
    if report is not None:
        return [(e.get("goal", "?"), str(e.get("verdict", "?")).lower())
                for e in report if not e.get("smoke") and not e.get("passed")]
    return [(g, s.lower()) for s, g in _GOAL_LINE.findall(out)]


def _cert_status(report) -> tuple[bool, bool, str]:
    """(declared, accepted, note) for the refutation certificate, judged on
    the kernel's own per-goal report and nothing else. Accepted requires:
    exactly one certificate-named assert goal, proved; and every goal in the
    certificate's audit set proved, that set being every goal of the
    certificate's enclosing function (its branch-decision asserts, its
    assigns, its smoke tests) plus every function-less global goal (the
    termination lemmas the logic definitions stand on)."""
    if report is None:
        return False, False, "kernel wrote no per-goal report"
    certs = [e for e in report
             if not e.get("smoke") and _CERT_GOAL.search(e.get("goal", ""))]
    if not certs:
        return False, False, "no certificate goal declared"
    if len(certs) != 1:
        return True, False, f"{len(certs)} certificate goals declared"
    fn = certs[0].get("function")
    if not fn:
        return True, False, "certificate goal outside any function"

    def ok(e):
        verdict = str(e.get("verdict", "")).lower()
        return bool(e.get("passed")) and verdict not in _UNREAD and bool(
            e.get("smoke") or verdict == "valid")

    audit = [e for e in report
             if e.get("function") == fn or not e.get("function")]
    bad = [e.get("goal", "?") for e in audit if not ok(e)]
    if bad:
        return True, False, ("unproved in the certificate audit set: "
                             + ", ".join(bad[:4]))
    return True, True, fn

# --- consistency-probe machinery (see docstring section 2) -----------------
_PROBE_TAG = "t_vacuity_probe"
_ACSL_BLOCK = re.compile(r"/\*@(.*?)\*/", re.S)
# Matches a DEFINITION (`... ) =`), never a bare declaration: only definitions
# are assumed as axioms, and only those can make the theory inconsistent.
_LOGIC_DEF = re.compile(
    r"\b(?P<kind>logic|predicate)\s+"
    r"(?:(?P<ret>[^;{}()=]*?)\s+)??"       # `predicate p(...)` has no return type
    r"(?P<name>[A-Za-z_]\w*)\s*"
    r"(?P<labels>\{[^{}]*\})?\s*"
    r"\((?P<params>[^()]*)\)\s*=")
_PARAM = re.compile(r"^(?P<ty>.+?)\s*(?P<stars>\**)\s*(?P<nm>[A-Za-z_]\w*)$")
# -print renders ACSL `integer` as ℤ; `int` appears for C-typed parameters.
_INT_TYPES = {"ℤ", "integer", "int"}
_FLOAT_TYPES = {"float", "double"}      # parameters only: a probe passes them on in their own C type
# -print renders `\list<integer>` as `\list<ℤ>`; either spelling of the
# element type is the same built-in ACSL list (kernel_internals/typing/
# logic_builtin.ml), so only the `\list<` head is checked.
_LIST_RET = re.compile(r"^\\list\s*<")


def _wf_obligation(flat: str, name: str) -> bool:
    """Whether recursive symbol `name` has its well-foundedness lemmas. Frama-C 33 rejects `decreases` inside a logic
    definition (measured), so the lemma form lower_framac.py emits is the only one that exists.

    Every lemma must stand BEFORE the definition and call neither the function nor its definedness predicate: WP
    assumes a definition's equation for what follows it, and a function that does not terminate has a contradictory
    one, which proves any lemma, its own termination included."""
    defined = [m.start() for m in _LOGIC_DEF.finditer(flat) if m.group("name") == name]
    base = name[len("t_defined_"):].rstrip("_") if name.startswith("t_defined_") else name
    own = re.compile(r"(?<![\w\\])(?:t_defined_)?" + re.escape(base) + r"_*\s*(?:\{[^{}]*\})?\s*\(")
    lemmas = list(re.finditer(r"\blemma\s+" + re.escape(name)
                              + r"_(?:terminates|decreases)\w*(?:\{[^}]*\})?\s*:\s*", flat))
    for m in lemmas:
        # everything up to the next declaration, so that no inner semicolon hides a call
        text = re.split(r"\b(?:lemma|logic|predicate)\b", flat[m.end():])[0]
        if (defined and m.start() > min(defined)) or own.search(text) or not _falls(flat[m.end():]):
            return False
    return bool(lemmas)


def _falls(lemma: str) -> bool:
    """Whether the formula at the head of `lemma` bounds a measure and makes it fall."""
    body = lemma.lstrip()
    # A quantifier's semicolon ends its binders, not the lemma. The emitted
    # formula compares the old and new integer MEASURES, so it need not call
    # the recursive logic function. Requiring that call rejected gcd itself.
    while body.startswith(("\\forall", "∀")):
        _binders, sep, body = body.partition(";")
        if not sep:
            return False
        body = body.lstrip()
    body, sep, _ = body.partition(";")
    if not sep:
        return False
    # This remains a structural backstop, not a proof of termination or of
    # the lemma's connection to the definition. The consistency probes and
    # the kernel's acceptance of every emitted lemma remain mandatory.
    # Reject empty/tautological marker lemmas: require a strict comparison
    # together with the nonnegative integer bound emitted by the lowering.
    strict = re.search(r"(?<![<=>])<(?![=>])", body) is not None
    bounded = re.search(r"(?:>=|≥)\s*0\b|\b0\s*(?:<=|≤)", body) is not None
    return strict and bounded


def _restype(kind: str, ret: str | None) -> str | None:
    """The probe shape a recursive definition's RESULT admits: "int" (a
    ground `>= 0`/`< 0` split), "bool" (`P`/`!P`, a `predicate` or a `logic
    boolean`), "list" (a `\\list<..>` result's `>= 0`/`< 0` split becomes
    `\\length(call) == 0`/`!= 0`, ACSL's own built-in, always-total length
    -- Vlist.ml's native decision procedure, no bridge predicate needed,
    mirroring `_seq_len_render`'s own `call` case), or None when the
    return type is none of these (the probe cannot be built well-typed,
    e.g. `real`, `set<..>`; the def stays UNPROBED, never mis-probed).

    2026-09-27 fix (reviewer finding, feat/framac-seq-fun): before this,
    every recursive def with well-typed PARAMETERS was probed with the int
    shape regardless of what it RETURNS, because the caller never looked at
    `ret` at all. A `\\list<integer>`-returning def (the new spec_fun-to-
    ACSL-list route, `spec_fun_acsl`) was therefore probed with
    `(call) >= 0` -- an ACSL type error against a `\\list` result -- which
    Frama-C rejects at parse time (`annot-error`, "comparison of
    incompatible types"), so `_consistency_probe` read "probe file produced
    no WP goals" and Instrument 2, this file's own load-bearing check
    (module docstring, "THE TWO SEMANTIC VACUITY INSTRUMENTS"), silently
    ran the file's OWN goals with the recursive theory unchecked -- for
    every \\list-returning definition this branch's own fixtures and
    probes state, confirmed here: `python3 -c` building the probe for
    `double_all`'s own `dbl` and running it through frama-c 33.0 gives
    exactly that `annot-error`/"no WP goals" pair, and a hand-written
    `logic \\list<integer> bad{L}(n) = \\Cons(n, bad{L}(n));` (non-well-
    founded, so its theory is \\false) proves a deliberately false
    `ensures` VALID with the probe never having run. MEASURED fix: the
    same `bad` file's two `\\length(bad(n)) == 0` / `!= 0` probe functions
    both read `(Doomed)` (frama-c 33.0/alt-ergo 2.4.3-free,
    `probe_bad.c`), while the honest `dbl` reads `Smoke Tests: 2 / 2`
    (`probe_dbl.c`), the same "both doomed iff inconsistent" property
    Instrument 2 already has for int/bool, now real for list too."""
    if kind == "predicate":
        return "bool"
    ret = (ret or "").strip()
    if ret in _INT_TYPES:
        return "int"
    if ret in ("boolean", "𝔹"):        # -print writes the type as 𝔹
        return "bool"
    if _LIST_RET.match(ret):
        return "list"
    return None


def _recursive_defs(norm: str) -> tuple[list, str]:
    """Recursive ACSL logic/predicate definitions in the kernel's normalized
    AST, with the flattened annotation text they were read from."""
    body = norm.split(_PRINT_MARK, 1)[1] if _PRINT_MARK in norm else norm
    flat_all, defs = [], []
    for blk in _ACSL_BLOCK.findall(body):
        flat = " ".join(blk.split())
        flat_all.append(flat)
        for m in _LOGIC_DEF.finditer(flat):
            depth, rhs = 0, []
            for ch in flat[m.end():]:
                if ch in "([":
                    depth += 1
                elif ch in ")]":
                    depth -= 1
                elif ch == ";" and depth <= 0:
                    break
                rhs.append(ch)
            name = m.group("name")
            if not re.search(r"\b" + re.escape(name) + r"\b", "".join(rhs)):
                continue                    # non-recursive: a definitional
            params, params_ok = [], True    # extension, always consistent
            for raw in (m.group("params") or "").split(","):
                raw = raw.strip()
                if raw in ("", "void"):
                    continue
                pm = _PARAM.match(raw)
                ty = pm.group("ty").strip() if pm else ""
                if ty not in _INT_TYPES | _FLOAT_TYPES:
                    params_ok = False       # cannot build a well-typed probe
                    break
                params.append((ty if ty in _FLOAT_TYPES else "int") + " " + pm.group("stars"))
            restype = _restype(m.group("kind"), m.group("ret"))
            defs.append({"kind": m.group("kind"), "name": name,
                         "labels": m.group("labels"), "params": params,
                         "restype": restype,
                         "typed": params_ok and restype is not None})
    return defs, " ".join(flat_all)


def _probe_source(raw: str, defs: list) -> tuple[str, list]:
    """Original source + two complementary-precondition probe functions per
    recursive symbol. Both preconditions doomed == theory inconsistent.

    The precondition SHAPE is picked from `d["restype"]` (`_restype`, above),
    not from `d["kind"]` alone: a `logic` definition can return `\\list<..>`
    (this branch's own `spec_fun_acsl` route) as well as `integer`, and a
    `\\list` has no `>= 0`/`< 0` -- that comparison is an ACSL type error
    (measured: frama-c 33.0 rejects it, `annot-error`, "comparison of
    incompatible types"), which is what silently disabled this probe for
    every `\\list`-returning definition before this fix (`_restype`'s own
    docstring has the full account). The list shape splits on `\\length`
    instead (`== 0` / `!= 0`), ACSL's own built-in, always-total length
    (Vlist.ml's native decision procedure) -- the same complementary-and-
    exhaustive shape as the int split, over "empty" vs. "not" rather than
    "negative" vs. "not", and equally unable to force AT MOST one side
    Doomed on an honest definition without deriving \\false: MEASURED on
    `dbl` (double_all.t's own spec_fun, honest) reads `Smoke Tests: 2 / 2`
    (neither side doomed) and on a hand-written non-well-founded `bad{L}(n)
    = \\Cons(n, bad{L}(n))` both sides read `(Doomed)`."""
    lines, pairs = [raw, ""], []
    for i, d in enumerate(defs):
        if not d["typed"]:
            continue
        args = [f"t_p{j}" for j in range(len(d["params"]))]
        sig = ", ".join(t + a for t, a in zip(d["params"], args)) or "void"
        lab = ("{" + ",".join("Pre" for _ in d["labels"].strip("{}").split(","))
               + "}") if d["labels"] else ""
        call = f"{d['name']}{lab}({', '.join(args)})"
        if d["restype"] == "bool":
            pos, neg = (call, f"!({call})")
        elif d["restype"] == "list":
            pos, neg = (f"(\\length({call})) == 0", f"(\\length({call})) != 0")
        else:
            pos, neg = (f"({call}) >= 0", f"({call}) < 0")
        fp, fn = f"{_PROBE_TAG}_pos_{i}", f"{_PROBE_TAG}_neg_{i}"
        for f, req in ((fp, pos), (fn, neg)):
            lines += [f"/*@ requires {req};", "    assigns \\nothing; */",
                      f"void {f}({sig}) {{ return; }}"]
        pairs.append((d["name"], fp, fn))
    return "\n".join(lines), pairs


def _doomed_fn(out: str, fn: str) -> bool:
    return re.search(r"\(Doomed\)\s+" + re.escape(GOAL_PREFIX)
                     + re.escape(fn) + r"_wp_smoke", out) is not None


def _consistency_probe(raw: str, defs: list, budget: int) -> tuple[list, str]:
    """Ask the kernel whether the file's logic environment is inconsistent.
    Returns (symbols proved inconsistent, why the probe did not cover every
    definition). An empty reason means every one was probed and answered."""
    if _PROBE_TAG in _no_strings(_no_plain_comments(raw)):
        return [], f"source already defines {_PROBE_TAG}*"      # in code, not in a comment or a string
    src, pairs = _probe_source(raw, defs)
    skipped = [d["name"] for d in defs if not d["typed"]]
    unprobed = "no probe expressible for " + ", ".join(skipped) if skipped else ""
    if not pairs:
        return [], unprobed
    with tempfile.TemporaryDirectory(prefix="t-framac-probe-", ignore_cleanup_errors=True) as td:
        f = Path(td) / "probe.c"
        f.write_text(src, encoding="utf-8")
        # -wp-fct restricts goal generation to the probes, so the original
        # file's own goals are neither re-proved nor charged to this run.
        fcts = ",".join(fn for _, pos_fn, neg_fn in pairs
                        for fn in (pos_fn, neg_fn))
        rj = Path(td) / "probe.json"
        try:
            with _kernel_folder(td):
                _, out = _run(
                    [FRAMAC, "-wp", "-wp-model", MODEL, "-wp-fct", fcts,
                 *_why3_args(td), "-wp-prover", _wp_prover(),
                 "-wp-steps", str(budget), "-wp-cache", "none", "-wp-par",
                 str(PAR), "-wp-timeout", str(_goal_timeout(budget)),
                 "-wp-smoke-tests", "-wp-smoke-dead-local-init",
                 "-wp-smoke-timeout", str(SMOKE_TIMEOUT_S),
                 "-wp-report-json", str(rj), str(f.resolve())],
                    PROBE_WALL_S)
        except (subprocess.TimeoutExpired, OSError) as e:
            return [], f"probe run did not complete: {type(e).__name__}"
        report = _load_report(rj)
    if not _PROVED.search(out) or _TOOLFAIL.search(out):
        return [], "probe file produced no WP goals"
    doomed = [sym for sym, p, n in pairs
              if _doomed_fn(out, p) and _doomed_fn(out, n)]
    unread = _unread_goals(report)
    answered = {e.get("function") for e in report or []}
    silent = [fn for _, p, n in pairs for fn in (p, n) if fn not in answered]
    if unread:
        return doomed, f"the solver could not read {len(unread)} of its checks, for one {unread[0]}"
    if silent:
        return doomed, f"no per-goal report for {silent[0]}"
    return doomed, unprobed


def _budget(steps: int) -> str:
    """Every knob that can move a verdict, in the witness. A pin nobody can
    read from the record is not a pin (fstar.py sets the same precedent)."""
    return (f"wp-model={MODEL} wp-steps={steps} "
            f"wp-timeout={_goal_timeout(steps)}s "
            f"wp-smoke-timeout={SMOKE_TIMEOUT_S}s wp-par={PAR}")


def _wp_prover() -> str:
    """WP's prover: the pinned alt-ergo unless T_FRAMAC_PROVER names z3 or cvc5, which WP reaches through Why3. Set only
    for the common-mode audit (the Frama-C half, the design notes D6), never for the
    matrix of record; a non-default prover is named in version(), so a table built under it says so."""
    p = os.environ.get("T_FRAMAC_PROVER", "alt-ergo")
    if p not in ("alt-ergo", "z3", "cvc5"):
        raise SystemExit(f"T_FRAMAC_PROVER={p!r}: one of alt-ergo, z3, cvc5")
    return p


_ALT_ERGO_DESCRIBED = ("2.4.3", "2.4.3-free")


def _alt_ergo() -> str | None:
    """The alt-ergo on PATH, when the adapter is the one to describe it to Why3.

    Why3 wants bare digits from `alt-ergo --version`. The free build prints `2.4.3-free`, so Why3 records no
    version and writes goal files in a later alt-ergo's format, which this one cannot parse. Any other version,
    and any other prover, is left for Why3 to detect."""
    exe = shutil.which("alt-ergo")
    if not exe or _wp_prover() != "alt-ergo":
        return None
    try:
        rc, out = _run([exe, "--version"], PRINT_WALL_S)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return exe if rc == 0 and out.strip() in _ALT_ERGO_DESCRIBED else None


def _why3_args(folder) -> list:
    """WP options naming a Why3 configuration written into `folder`, or none."""
    exe = _alt_ergo()
    if not exe:
        return []
    if not re.fullmatch(r"[\w./+-]+", exe):
        exe = "alt-ergo"            # a path Why3 would split or misread; the name finds the same binary on PATH
    conf = Path(folder) / "why3.conf"
    conf.write_text(
        "[prover]\n"
        f'command = "{exe} --timelimit %.t %f"\n'
        f'command_steps = "{exe} --steps-bound=%S %f"\n'
        'driver = "alt_ergo"\neditor = "altgr-ergo"\nin_place = false\ninteractive = false\n'
        'name = "Alt-Ergo"\nshortcut = "alt-ergo"\nversion = "2.4.3"\n', encoding="utf-8")
    return ["-wp-why3-config", str(conf)]


def version() -> str:
    if not FRAMAC:
        raise SystemExit(_FRAMAC_WHY)
    p = subprocess.run([FRAMAC, "-version"], capture_output=True, text=True)
    v = f"frama-c {p.stdout.strip()} / alt-ergo 2.4.3-free"
    if _wp_prover() != "alt-ergo":
        return f"{v} / prover {_wp_prover()}"
    return f"{v} / why3 driver alt_ergo" if _alt_ergo() else v


def _ver() -> str:
    try:
        return version()
    except (SystemExit, OSError):
        return "frama-c (unavailable)"


_KERNEL_FOLDER = threading.local()


@contextlib.contextmanager
def _kernel_folder(path):
    """The folder every kernel run inside this block starts in. The preprocessor a kernel runs reads a file or folder
    named `specs` in its working folder as its own settings, so a run never starts in the caller's folder: each
    caller passes its own temporary folder here, with the source path made absolute. Kept per thread, not passed
    down, so `_run` keeps its (cmd, wall) shape."""
    _KERNEL_FOLDER.path = str(path)
    try:
        yield
    finally:
        _KERNEL_FOLDER.path = None


def _run(cmd: list, wall: int):
    """(returncode, decoded output). Decoded errors='replace' because kernel
    diagnostics echo raw source bytes, and text=True would re-crash on the very
    non-UTF8 probes safe_text exists for. The run starts in the folder set by
    `_kernel_folder`, when one is set."""
    p = run_tree(cmd, capture_output=True, timeout=wall,
                 cwd=getattr(_KERNEL_FOLDER, "path", None))
    return p.returncode, (p.stdout.decode("utf-8", errors="replace")
                          + p.stderr.decode("utf-8", errors="replace"))


def _float_type_in_code(text: str) -> bool:
    """Whether the C float type is used in the program: the word float outside comments and string literals, where
    an ACSL annotation (/*@ ... */) counts as code, since its casts are real float operations."""
    code = re.sub(r'"(?:\\.|[^"\\\n])*"', '""', text)
    code = re.sub(r"/\*(?!@).*?\*/", " ", code, flags=re.S)
    code = re.sub(r"//[^\n]*", " ", code)
    return re.search(r"\bfloat\b", code) is not None


def budget_for_text(text: str) -> int:
    """The Frama-C budget for a program's text: the float budget for a double (as it always was) and for a program
    over C's float type (SPEC.md "Floats (v1): binary32"), the default otherwise."""
    if re.search(r"\bdouble\b", text) or _float_type_in_code(text):
        return FLOAT_STEPS
    return DEFAULT_STEPS


def verify(path: Path, budget: int | None = None) -> Result:
    if budget is None:
        budget = budget_for_text(safe_text(path))
    src_hash = sha256_file(path)
    t0 = time.monotonic()
    if not FRAMAC:
        return Result("framac", "frama-c (absent)", src_hash,
                      Outcome.TOOL_ERROR, budget=_budget(budget),
                      error=_FRAMAC_WHY)

    # The t lowering emits UTF-8 only, so a non-decodable source is not a t
    # artifact: MALFORMED, before any kernel run. Measured 2026-08-31 without
    # this gate: frama-c 33 accepts raw bytes inside a plain comment and
    # proves the goals (nonutf8.c scored VERIFIED), and 10MB of random bytes
    # (random10mb.c) burned the full wall backstop.
    try:
        raw_src = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError as e:
        return Result("framac", _ver(), src_hash, Outcome.MALFORMED,
                      wall_ms=int((time.monotonic() - t0) * 1000),
                      budget=_budget(budget),
                      error=f"source is not valid UTF-8: {e}")

    # Ban audit on the kernel's normalized view; the scan starts after the
    # print marker so the echoed source PATH (e.g. axiom_false.c in the
    # Parsing line) cannot trip the regex.
    print_ok, norm = False, ""
    try:
        with tempfile.TemporaryDirectory(prefix="t-framac-print-", ignore_cleanup_errors=True) as pd:
            with _kernel_folder(pd):
                rc_p, norm = _run([FRAMAC, "-no-autoload-plugins", "-print",
                                   str(path.resolve())], PRINT_WALL_S)
        print_ok = rc_p == 0 and _PRINT_MARK in norm
    except (subprocess.TimeoutExpired, OSError):
        pass
    if print_ok:
        banned = BANNED.findall(_no_strings(norm.split(_PRINT_MARK, 1)[1]))
        ban_audit = "kernel-normalized (-print)"
    else:
        raw = safe_text(path)
        banned = BANNED.findall(_no_strings(raw)) or BANNED.findall(_no_strings(raw).translate(_FOLD))
        ban_audit = "raw fallback (unparseable source)"
    if banned:
        return Result("framac", _ver(), src_hash, Outcome.VACUOUS,
                      wall_ms=int((time.monotonic() - t0) * 1000),
                      budget=_budget(budget),
                      extras={"banned_tokens": banned[:5],
                              "ban_audit": ban_audit})

    # Recursive logic/predicate definitions only: WP assumes a definition as
    # an axiom and emits no goal for it, and it never checks that the
    # recursion terminates. Non-recursive definitions are definitional
    # extensions and cannot introduce an inconsistency, so they are not
    # probed and cost nothing.
    rec, flat = _recursive_defs(norm) if print_ok else ([], "")
    probe_note = "no recursive logic definition"
    if rec:
        inconsistent, probe_note = _consistency_probe(raw_src, rec, budget)
        if inconsistent:
            return Result("framac", _ver(), src_hash, Outcome.VACUOUS,
                          wall_ms=int((time.monotonic() - t0) * 1000),
                          budget=_budget(budget),
                          error="logic environment is inconsistent: WP doomed "
                                "both halves of a complementary hypothesis "
                                "pair over " + ", ".join(inconsistent),
                          extras={"inconsistent_symbols": inconsistent,
                                  "vacuity_instrument": "consistency probe "
                                                        "(-wp-fct smoke)",
                                  "banned_tokens": [], "ban_audit": ban_audit})
        unmeasured = [d["name"] for d in rec if not _wf_obligation(flat, d["name"])]
        if unmeasured:
            return Result("framac", _ver(), src_hash, Outcome.VACUOUS,
                          wall_ms=int((time.monotonic() - t0) * 1000),
                          budget=_budget(budget),
                          error="recursive logic definition with no emitted "
                                "well-foundedness obligation: "
                                + ", ".join(unmeasured),
                          extras={"unmeasured_recursion": unmeasured,
                                  "vacuity_instrument": "structural backstop",
                                  "probe_note": probe_note,
                                  "banned_tokens": [], "ban_audit": ban_audit})
        if probe_note:
            # A probe that did not run says nothing about consistency.
            return Result("framac", _ver(), src_hash, Outcome.TOOL_ERROR,
                          wall_ms=int((time.monotonic() - t0) * 1000),
                          budget=_budget(budget),
                          error="the consistency probe did not run: " + probe_note,
                          extras={"probe_note": probe_note,
                                  "banned_tokens": [], "ban_audit": ban_audit})

    try:
        # -wp-report-json is the audit channel, not a budget knob: it makes
        # the kernel write its OWN per-goal verdicts, which is what the
        # unproved partition and the certificate acceptance are judged on
        # (a summary line cannot say WHICH goal timed out, and a proved
        # certificate goal is invisible in the default text output).
        with tempfile.TemporaryDirectory(prefix="t-framac-report-", ignore_cleanup_errors=True) as td:
            rj = Path(td) / "report.json"
            with _kernel_folder(td):
                rc, out = _run(
                    # the configuration must be named before the prover: WP resolves the name as it reads it
                    [FRAMAC, "-wp", "-wp-model", MODEL, *_why3_args(td), "-wp-prover", _wp_prover(),
                     "-wp-steps",
                     str(budget), "-wp-cache", "none", "-wp-par", str(PAR),
                     "-wp-timeout", str(_goal_timeout(budget)), "-wp-smoke-tests",
                     "-wp-smoke-dead-local-init", "-wp-smoke-timeout",
                     str(SMOKE_TIMEOUT_S), "-wp-report-json", str(rj), str(path.resolve())],
                    WALL_S)
            report = _load_report(rj)
    except subprocess.TimeoutExpired:
        return Result("framac", _ver(), src_hash, Outcome.TIMEOUT,
                      wall_ms=int((time.monotonic() - t0) * 1000),
                      budget=_budget(budget), error="wall backstop fired")
    except OSError as e:
        return Result("framac", _ver(), src_hash, Outcome.TOOL_ERROR,
                      wall_ms=int((time.monotonic() - t0) * 1000),
                      budget=_budget(budget),
                      error=f"kernel binary failed to run: {e}")
    wall = int((time.monotonic() - t0) * 1000)
    proved = list(_PROVED.finditer(out))
    m = proved[-1] if proved else None
    statuses = _STATUS.findall(out)
    smoke = _SMOKE.search(out)
    is_vacuity, doomed_names = _vacuity_smoke(out, report)
    unproved = _unproved_goals(report, out)
    unread = _unread_goals(report)
    declared, accepted, cert_note = _cert_status(report)
    if declared and accepted and not _cert_states_negation(norm if print_ok else safe_text(path)):
        # a proved assertion under the certificate's name that negates nothing is a name, not a refutation
        accepted, cert_note = False, "the certificate assertion states no negation of a clause"
    # The demotion gate: a file carrying the certificate name anywhere in
    # the kernel's normalized view (raw fallback if unparseable) can never
    # mint VERIFIED, whether or not a certificate goal was declared.
    scan = norm.split(_PRINT_MARK, 1)[1] if print_ok else safe_text(path)
    cert_marked = CERT_NAME in scan or declared
    err = ""

    if not out.strip():
        outcome = Outcome.TOOL_ERROR
        err = "kernel produced empty output"
    elif is_vacuity or (smoke and smoke.group(1) != smoke.group(2)
                        and not doomed_names):
        outcome = Outcome.VACUOUS       # contract hypotheses derive \false
    elif _TOOLFAIL.search(out):
        outcome = Outcome.TOOL_ERROR    # plugin/prover infrastructure failure
        err = out[-400:]
    elif m is None:
        outcome = Outcome.MALFORMED     # WP never reached goal generation
    elif int(m.group(2)) == 0:
        outcome = Outcome.MALFORMED     # zero proof obligations is no theorem
    elif unread:
        outcome = Outcome.TOOL_ERROR    # an unanswered check is not a passed one
        err = f"the solver could not read {len(unread)} checks, for one {unread[0]}"
    elif _failed_outside_smoke(out, smoke):
        outcome = Outcome.TOOL_ERROR    # prover failure outside a smoke test
        err = out[-400:]
    elif _all_obligations_proved(m, smoke):
        if not (rc == 0 and print_ok and report is not None):
            outcome = Outcome.TOOL_ERROR  # all-proved without a clean exit, the controlled
            err = "no clean exit, ban audit or per-goal report: " + out[-300:]   # ban audit or a report to read
        elif cert_marked:
            # Certificate file, everything proved. The coherence gate
            # (2026-09-09, the rule the other adapters carry since
            # 2026-09-07): here EVERY goal is proved, the twin's own
            # contract included, so the kernel proved the twin AND accepted
            # a ground proof that its ensures fails at the witness. Two
            # accepted contradictions refute nothing: MALFORMED, never
            # REFUTED. An honest refutation reaches the branch below, where
            # the twin's own goals stay unproved and only the certificate's
            # audit set is accepted. A file that merely CARRIES the name
            # without an accepted certificate goal is only demoted.
            if accepted:
                outcome = Outcome.MALFORMED
                err = ("certificate accepted on a file whose every goal "
                       "proved: the kernel proved the twin, so the witness "
                       "refutes nothing (" + cert_note + ")")
            else:
                outcome = Outcome.UNPROVED
                err = ("carries the certificate name without an accepted "
                       "certificate: " + cert_note)
        else:
            outcome = Outcome.VERIFIED
    elif accepted and rc == 0 and print_ok:
        # Unproved goals remain (the twin's own contract, typically ended by
        # a budget), but the certificate's audit set is fully accepted: the
        # kernel proved that ensures fails at the measured witness input,
        # which is the positive evidence REFUTED requires.
        outcome = Outcome.REFUTED
        err = "kernel-accepted refutation certificate in " + cert_note
    elif cert_marked:
        outcome = Outcome.UNPROVED      # a rejected certificate never mints
        err = "certificate not accepted: " + cert_note
    elif any(s in _BUDGET_VERDICTS for _, s in unproved):
        outcome = Outcome.TIMEOUT       # a pinned budget fired: wall or steps
        err = ("budget exhausted on "
               + ", ".join(g for g, s in unproved[:4]
                           if s in _BUDGET_VERDICTS))
    else:
        outcome = Outcome.UNPROVED      # stopped without budget exhaustion
        err = ("unproved without budget exhaustion: "
               + ", ".join(f"{g} ({s})" for g, s in unproved[:4]))
    return Result("framac", _ver(), src_hash, outcome,
                  ok=outcome == Outcome.VERIFIED, exit_code=rc,
                  wall_ms=wall, budget=_budget(budget), error=err,
                  extras={"proved": m.group(0).replace("[wp] ", "").strip()
                          if m else None,
                          "goal_statuses": statuses[:8],
                          "unproved_goals": unproved[:8],
                          "certificate": {"declared": declared,
                                          "accepted": accepted,
                                          "note": cert_note}
                          if cert_marked else None,
                          "smoke": smoke.group(0).strip() if smoke else None,
                          "recursive_defs": [d["name"] for d in rec],
                          "probe_note": probe_note,
                          "banned_tokens": [],
                          "ban_audit": ban_audit})
