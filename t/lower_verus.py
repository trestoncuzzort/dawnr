#!/usr/bin/env python3
"""lower_verus.py: lower t tasks (v0 and v1) to Verus; the second kernel.

THE SEMANTIC DECISION, made with a witness rather than by silence: t
integers are mathematical integers. Verus's `int` type IS mathematical, but
only in ghost/proof code; executable code uses machine ints with overflow
obligations. So every t task lowers to `proof fn`, which preserves t's
semantics exactly; the exec/i64 arm (with explicit range obligations) is a
later gate, opened when t grows machine-int types. Choosing exec now would
silently change what a t task MEANS between Dafny (int = mathematical) and
Verus, exactly the class of cross-backend semantic drift t exists to
surface, not commit.

v1 additions, and the two decisions they forced (both measured, not guessed):

LOOPS. Verus refuses `while` in proof mode ("cannot use while in proof or
spec mode", measured on 0.2026.08.30). Machine-checked iteration in ghost
code is done by recursion, so each t `while` is lowered to a recursive
helper proof fn, with requires = the invariants and ensures = the invariants over
the returned state plus the negated guard, decreases = the loop's own
measure. That IS t's loop rule (SPEC.md gate 2), enforced modularly: the
caller proves the invariants on entry (call-site requires), the helper
proves one iteration preserves them (recursive call's requires) and that
the measure is nonnegative and strictly decreasing (Verus's decreases
check), and after the loop the caller knows exactly invariants + !guard
(the helper's ensures, since proof fns are opaque) and nothing more. No exec
arm, no machine ints, no semantic drift.

DEFINEDNESS. Verus spec code is total: `Seq::index` out of bounds is an
unspecified value guarded only by `recommends`, which the kernel does not
enforce. A lowering that leaned on that would silently totalize `at`,
which SPEC.md declares wrong. So this lowering computes the definedness
condition D(e) of every expression it emits, the exact left-to-right
short-circuit rules of SPEC.md "Definedness", and makes Verus discharge
it: as an `assert` immediately before each body statement that needs one
(where the kernel has the path facts, guard, and invariants in context),
and as standalone well-formedness lemmas for spec positions (each requires
clause assuming the earlier ones; each ensures clause assuming requires
and earlier ensures; each loop invariant assuming the earlier invariants
in its list; each spec_fun body universally). Trivial conditions simplify
to true and are not emitted, so v0 output is untouched.

Body lowering: v0 tasks keep the original expression-oriented lowering,
byte-identical. v1 tasks lower as statements: returns become
definite-assignment `let mut` locals, the final expression returns the
return name, spec_funs become `spec fn ... decreases`, and a
self-recursive body becomes a recursive proof fn carrying the task's own
decreases measure.

EARLY EXIT (2026-09-08, SPEC.md "Early exit"). `{"return": [ID, Expr]}`
lowers to Verus's own `return Expr;`, which is what the module's exec/proof
split already needed: the recursive loop helper's decreases and invariant
obligations attach to its OWN return, and Verus checks the ensures at
every return with no loop-invariant obligation there, exactly SPEC.md's
rule. Measured with two probes through the verus binary directly: an exec
fn with a native `while` (invariants, named return) accepts a `return`
inside the loop and checks the ensures at that exit only, never asking for
the invariant there (probe_ret_exec.rs); a recursive `proof fn` accepts
the same thing (probe_ret_proof.rs), which is what matters here since v1
loops already lower to recursion, never a native `while` (see LOOPS
above). A `return` directly in the task's own body emits a bare
`return Expr;` (`_V1.stmts`'s `wrap=None` case). A `return` inside a loop
is different: that loop's helper can no longer just return the state
tuple, since one call of it can end the whole task instead of one more
iteration, so `_may_return` flags any loop whose body returns (directly,
through an `if`, or through a nested loop's own already-wrapped result),
and such a helper's result becomes `(bool, return-type, state-tuple)`:
flag, the task's return value if set, the loop state otherwise. Its
ensures splits the same way -- the flagged branch owes the task's own
`ensures`, never the loop's invariants, matching the SPEC.md text above
verbatim -- and its call site propagates a set flag onward as a real
`return`, wrapped again if the call site is itself inside another such
loop (`_V1.loop`'s `wrap` parameter). The returned expression owes the
same `_assert_defined` (definedness asserts, div/mod bridging) as an
assign's right-hand side, added to `_V1.stmts`'s "return" case. `_assigned`
deliberately gets no "return" case (a return's target is not per-iteration
loop state, see its docstring); `_body_calls` and `_twin_loop` do, the
former for self-recursion detection, the latter needing none in practice
since a `return` statement carries no nested body to walk into. `_sym`
gives up (None) on a body containing a return, the same as it already
does for a nested while, so the nonlinear_arith bridge is skipped rather
than built from a post-state that free early exit makes non-equational.
The v0 path never sees a `return` (v1-only per SPEC.md); `body_expr`'s
existing fallback already refuses cleanly for any body it cannot express.

A second, unrelated fix rode in on top of this because is_prime.json's own
`forall d. 2<=d<n ==> n mod d != 0` needed it: unlike every prior committed
task's quantifiers, which index a Seq and so give Verus's automatic
trigger inference something to grab, this one is pure arithmetic and Verus
refused it outright ("Could not automatically infer triggers for this
quantifier"). `expr()`'s forall/exists case now supplies an explicit
`#![trigger n % d]` whenever the body has no indexable (`at`/`call`) term
of its own (`_has_indexable`, `_mod_div_trigger`); every prior task's
quantifiers keep their free automatic inference untouched, so all 13
previously committed tasks (v0 and v1 alike) still lower byte-identically.

SEQUENCES AS VALUES (2026-09-09, SPEC.md "Sequences as values (v1)"),
`update` (`s[i := v]`) and `fill` (`seq(n, v)`). Both are native in Verus's
own vstd, so `expr()` just calls the vstd method: `update` emits
`s.update(i, v)` (vstd::seq::Seq::update, measured, probe_update.rs: 0
errors alongside a bound-checked `requires`), `fill` emits
`Seq::new(n as nat, |_t_fill_i: int| v)` (vstd::seq::Seq::new takes a
`nat` length and a `FnSpec(int) -> A`; measured, probe_fill_int.rs: an
`int`-typed `n` with `n >= 0` in scope casts and verifies with no hint
needed, the same `as nat` cast `at`'s own `len()` already relies on in
the other direction). `TYPES["seq"]` (already `Seq<int>`, added ahead of
this task) needed no change: a `seq` return, local, and loop-state slot
were already generic over Verus type strings via `scope`'s `(type, mut)`
entries, so a `Seq<int>`-typed loop variable is framed by name exactly
like an `int` one, no code path cared which.

DEFINEDNESS. `Seq::index` and `Seq::update` share the same
`recommends`-only bound (measured, probe_update_oob.rs and
probe_update_oob2.rs): out of `[0, len)`, `update`'s own length
postcondition still holds (`s.update(i,v).len() == s.len()` verifies
unconditionally) but the ELEMENT at `i` is left unconstrained -- an
out-of-bound `s.update(i,v)[i] == v` fails to verify, the same
"unspecified, not undefined-in-Rust's-sense" shape `at` already gets in
this file, so `defined()`'s new "update" case owes `at`'s own bound
(`0 <= i < len(s)`) plus definedness of all three sub-expressions,
discharged by the same `_assert_defined` mechanism, no new machinery.
`fill`'s bound is native too but from the other side: `n as nat` for a
negative `n` does not trap, it silently produces length 0 (measured,
probe_fill_neg.rs: `Seq::new(n as nat, ...).len() == n` FAILS to verify
with no `n >= 0` in scope, so an unguarded `fill` would silently
totalize exactly the way SPEC.md forbids), so `defined()`'s "fill" case
owes `n >= 0` explicitly, the same shape as `div`/`mod`'s `y != 0`.

EXTENSIONAL EQUALITY. Costs nothing extra: measured directly
(probe_ext_eq.rs, `a.len()==b.len() && forall k. a[k]==b[k]` in
`requires`, bare `a == b` in `ensures`, 0 errors; probe_ext_eq3.rs, a
harder case with no given index facts at all,
`a.update(i,x).update(i,y) == a.update(i,y)`, also 0 errors unaided) --
Verus's `Seq<int>` compiles to Z3's native sequence sort in spec/proof
mode, where `==` already denotes real extensional equality at the SMT
level, not a derived or definitional one a lowering has to unlock with
`=~=` (Verus's own extensionality macro, probed too: identical results
with or without it, probe_ext_eq2.rs / probe_ext_eq3b.rs). So `BIN_OPS`
needed no seq-specific entry: `"==" -> "=="` and `"!=" -> "!="`, already
generic over int/bool, are exactly as sound for two `Seq<int>` operands
and neither swap nor reverse (v1's two committed seq tasks) even
exercises it directly (both specs compare elementwise via `at`), so this
finding is banked for the next seq task that states `==` between two
whole seqs, not exercised by either committed cell.

THE TWIN PATH surfaced a gap the construct's own witnesses hit
immediately: swap's measured twin (off-by-one on the `at` inside `tmp :=
s[i]`, mutated to `s[i+1]`) is UNDEFINED at its witness (s=[0], i=0,
j=0: index 1 outside [0,1)), the "_kind": "undefined" witness shape
interp.py's `Reference.witness` has always been able to produce (SPEC.md
"The twins": "the twin is undefined where the real body has a value" is
one of the two accepted value-changing witness shapes) but that this
file's certificate builder had never had to certify, since none of the
15 tasks committed before this one ever measured it (checked directly:
every one is "value" or "exit"). Declining to certify it would leave
swap permanently UNPROVED on its twin cell, never REFUTED, so
`_undef_obligation` closes it: re-walk the twin body with `interp.ev`,
in the same left-to-right order interp.py used to raise the Undef that
minted the witness, calling `defined()` (the one function this lowering
already trusts for its own asserts, so no second reading of what
"defined" means) at each statement to find the first ground-false
obligation, then emit its negation, substituted with the witness's
concrete values, as the certificate goal, joined with `parts` exactly
like the "value" and "exit" kinds already are. Measured on swap: the
obligation `0 <= (i+1) && (i+1) < len(s)` is false at the witness, the
certificate carries `assert(!(...)) by (compute_only)`, and
verifiers/verus.py accepted it, minting the REFUTED that made swap COUNT
(`off-by-one twin REFUTED`, witness s=[0], i=0, j=0). reverse needed no
such extension: its measured twin (invariant-drop#1) is an "exit"
witness (s=[], i=0, r=[0]), the same kind seq_max and first_even already
certify, and the ONLY change that mattered there was `_tlit` already
accepting a list of ints as a `{"_seq": [...]}` node (present ahead of
this task) and `expr()`'s existing `"_seq"` case (also already present)
rendering it as `seq![(0int)]`, so a seq-valued witness slots into the
existing "exit" certificate path with no new code.

Regression, measured 2026-09-09: `swap` and `reverse` COUNT (real
VERIFIED, twin REFUTED); all 15 previously committed tasks still read
`verified / refuted` in the verus column exactly as t/AGREEMENT.md
records, and `out/abs.rs`, `out/first_even.rs` and `out/digit_sum.rs`
(one v0, two v1 with a loop, chosen to cover both lowering paths) are
byte-identical before and after this change.

SEQUENCES: LITERALS, CONCATENATION, SLICES (2026-09-09, SPEC.md
"Sequences: literals, concatenation, slices (v1)"). Three new Expr forms,
each mapped straight onto a kernel-native form, measured with a probe file
before touching the lowering: `{"op": "seq", "args": [...]}` (`[e1, ...,
en]`) is vstd's own `seq!` macro, `s + t` on two seqs is Verus's native
`Add` impl for `Seq<int>` (`s.add(t)` under the hood, measured identical
either way, probe_seq_basic.rs), and `{"op": "slice", "args": [s, a, b]}`
(`s[a..b]`) is `s.subrange(a, b)` (vstd::seq::Seq::subrange). None of the
three needed a new BIN_OPS/NARY_OPS entry beyond `expr()`'s own "seq" and
"slice" cases: `+` was ALREADY in BIN_OPS, mapped to Rust's own `+`, and
Verus's operator overloading picks the `Seq<int>` impl or the `int` one by
the same operand types the SOURCE expression already carries, exactly as
SPEC.md states ("one operator name, polymorphic by the types of its
operands exactly as `==` already is") -- no dispatch this file has to do
itself. The empty literal renders as `Seq::<int>::empty()` rather than
`seq![]`, reusing the spelling the certificate builder's private `_seq`
ground node already had (`expr()`'s "_seq" case, present since "Sequences
as values"), so there are now two AST shapes ({"op":"seq","args":[]} from
a t task, {"_seq":[]} from a witness) that render identically rather than
two macros to keep in sync.

DEFINEDNESS. `seq` and `+` cost NOTHING new: both are total per SPEC.md
("a literal is defined iff all its elements are"; "a concatenation is
defined iff both arguments are"), which is exactly the formula `defined()`'s
existing catch-all already computes for every operator not given its own
case (`_conj([defined(a) for a in args])`) -- `+` was already routed
through it for the int/int case, and the seq/seq case asks the identical
question of the identical two arguments, so `defined()` needed no new
branch for either op. `slice` is the one that costs something: Verus's
`subrange` carries a `recommends`, not a `requires` (measured,
probe_subrange2.rs: an unguarded out-of-bound `s.subrange(0, 1)` on an
empty `s` compiles with only a "recommendation not met" NOTE, no error,
and critically does NOT totalize -- the very next line's
`assert(r.len() == 1)` genuinely FAILS to verify, so an unguarded slice is
neither rejected nor silently given the length its caller expects). A
lowering that emitted `subrange` bare would therefore neither catch a bad
slice (no requires to fail) nor prove anything false about it (no
totalized value to exploit): it would just read UNPROVED wherever the
bound actually matters, which is not the same failure as `at`'s but is the
same WRONGNESS SPEC.md's "Definedness" section forbids. So `defined()`
gets a "slice" case emitting the obligation the docstring above already
gives a name to: `0 <= a && a <= b && b <= len(s)`, discharged by the
existing `_assert_defined`/`_wf_lemma` machinery with no new plumbing,
the same shape as `at`'s two-conjunct bound with one more clause.

MEASURED, tasks/tail.json (`r := s[1..]`, loop-free) and
tasks/filter_pos.json (`r := r + [s[i]]` inside a loop, plus `r := []` for
the initial empty literal): both COUNT on first measurement, no lowering
fix needed beyond the `expr()`/`defined()` cases above. tail's twin
(off-by-one, `s[2..len(s)]` on a length-1 `s`) is an "undefined" witness
handled with NO new certificate code: `_undef_obligation` already replays
`defined()` over the twin body, and the new "slice" case is what it finds
false (witness s=[0]: `0 <= 2 && 2 <= 1 && 1 <= 1` fails on its middle
conjunct), so the certificate the existing machinery emits is
`!(0 <= (1+1) && (1+1) <= len(s) && len(s) <= len(s))`, ground, and Verus
accepts it under compute_only. filter_pos's twin is an ordinary
invariant-drop "exit" witness, the kind every loop task already
certifies; its exit state's `r` substitutes a seq literal (`seq![1int]`)
through the same `_tlit`/`expr()` path "Sequences as values" already
built. Neither task exercised `_gint`, `_tlit`, or `_unroll` beyond what
they already handled, so no certificate-builder code changed. swap and
reverse are BYTE-IDENTICAL to their prior `out/` sources (`cmp`, all four
files), confirming the two new `expr()`/`defined()` cases are additive
and untaken by any previously committed task. Cells (out/agent-verus-
seqops/, this run): tail COUNTS (real VERIFIED, twin REFUTED, witness
s=[0] -> slice bounds [2..1] outside 0<=a<=b<=1), filter_pos COUNTS (real
VERIFIED, twin REFUTED, invariant-drop#1, witness s=[], i=1, r=[1]), swap
and reverse unchanged (both COUNT, byte-identical sources). No kernel
trigger-inference gap was hit: tail's and filter_pos's foralls both index
a Seq (`r[k]`, `s[k+1]`) so `_has_indexable` already lets Verus's
automatic inference find them, same as every previously committed seq
task; `slice` itself needed no trigger case in `_has_indexable` or
`_mod_div_trigger` since no committed quantifier body contains one.

GUARD DEFINEDNESS (2026-09-09, the residual t/COVERAGE-lifted-785.md names:
"a `div`/`mod` in a loop guard is a definedness obligation ... verus ...
doesn't lower yet"). `loop()` used to raise NotImplementedError outright
whenever `defined(cond)` or `defined(decreases)` was non-trivial, which is
exactly what the two MBPP-DFY IsPrime tasks hit (`while i <= n / 2`, guard
and decreases both containing `n div 2`; the committed `is_prime` never
showed this because its own guard is `i * i <= n`, no div/mod at all).
Fixed the same way an ordinary statement's obligation is discharged: the
combined obligation `defined(cond) && defined(decreases)`, plus every
div/mod pair's Euclidean-law bridge (`_div_mod_law`, deduplicated across
`cond` and `decreases`), is emitted as the FIRST lines of the recursive
loop helper's own body, before the `if {cond} {...}` that is the only
place `cond` is ever evaluated. This covers every evaluation of the guard,
including the outermost one, since even the initial call from the loop's
own call site runs through this same helper body; no call-site or
`req_clauses` change was needed, since the assert is proved from the
helper's own `requires` (already every invariant in scope), the same
context an ordinary in-body `_assert_defined` already relies on. Trivial
(`_conj([defined(cond), defined(decreases)]) == TRUE`, true for every
previously committed loop task) emits nothing, so `is_prime`, `first_even`
and `tail` are byte-identical before and after this change (checked
directly, `cmp`, real and twin, all six files).

That fix turns the two IsPrime tasks' verdict from ABSTAIN into a real
kernel attempt, and surfaces a SECOND, separate residual: Verus's
automatic termination check for a `proof fn`'s recursive `decreases`
clause cannot discharge one containing `div` or `mod` at all, regardless
of provability. Measured by isolating the two loop clauses on a minimal
probe (`i <= n / 2` as the guard alone, decreases `n - i`: verifies;
decreases `(n / 2) - i` alone, guard linear: "could not prove
termination" at the recursive call; decreases `n % 5 - i` alone: same
failure; decreases `n * 2 - i`, a literal-multiplication analogue: no
termination error). No hint closes it: an explicit local `assert` of the
same nonneg/strict-decrease facts before the call, `#[verifier::nonlinear]`
on the helper, restating the guard or the Euclidean law as an extra
`requires` clause, and wrapping the division in its own non-recursive
`spec fn` (hoping the checker would treat it as an opaque call rather than
expanding it) were all tried and none changes the error. There is no
escape hatch to reach for either: `strings` on the installed
`rust_verify` binary (0.2026.08.30.b432e82) shows `decreases_by` and
`decreases_when` exist as attributes, but both carry the diagnostic "only
spec functions can use decreases_by/recommends_by" / "only spec functions
can use decreases_when" -- neither is available on a `proof fn`, which is
what every t loop helper is (see LOOPS above). Since the task's own
`decreases` is `n div 2 - i` and this lowering owes it verbatim, not a
kernel-friendlier equivalent (SPEC.md: `decreases` is an Expr like any
other, faithfully rendered, not re-derived), there is nothing left for
THIS lowering to do about it: `dafny_synthesis_task_id_3__isNonPrime` and
`dafny_synthesis_task_id_605__isPrime` both read verus unproved/unproved
(real and twin alike, `out/agent-verus-guard/`, PATH including
`~/.cargo/bin` so `rustup` resolves) -- the kernel's own message is
"could not prove termination" at the recursive call, not a fault in
either the real body or the invariant-drop twin, and not a defect in the
task's invariants either (nothing about the INVARIANTS blocks this; the
decreases clause alone does, independent of every other clause on the
loop). Measured (`cmp`, real and twin): `is_prime`, `first_even` and
`tail` are unaffected by either finding, byte-identical to their
committed `out/*.rs`.

RESOLVED 2026-09-11 (ROADMAP 16.2): the paragraph above's conclusion was
wrong about WHY the recursive call fails termination, reached from two
probes that do not actually match `isNonPrime`'s own shape. Isolated
again, precisely: `decreases (n / 2) - i` paired with `cond i <= n` (no
`/ 2` on the guard's own bound) is a GENUINELY UNSOUND measure -- the
guard stays true well past the point `(n/2) - i` goes negative, so
Verus is CORRECTLY refusing a decreases that fails its own SPEC.md
obligation ("`>= 0` whenever the guard holds"); that is the probe the old
paragraph called "decreases (n/2)-i alone, guard linear" and it proves
nothing about `isNonPrime`, whose guard and decreases are the ALIGNED
pair `cond: i <= n/2`, `decreases: (n/2) - i` (`>= 0` exactly whenever
the guard holds, by construction, exactly SPEC.md's own criterion). The
real defect is a translation artifact of how `loop()` encodes a `while`
as a self-checking recursive function: the recursive call at the bottom
of `if cond {...}` fires once MORE than the guard's own strict-decrease
budget allows whenever `cond` is `<=` (or otherwise lets the measure hit
exactly 0 while still true) -- the LAST such call passes a state whose
measure is `old_measure - 1`, and when `old_measure` was already 0 (the
final true evaluation of `i <= n/2`), that is -1, which Verus's `int`
decreases check requires to stay `>= 0` (this box's `rust_verify`,
confirmed on a from-scratch minimal probe, `probe_term.rs`/`probe_term2.rs`
in this session's scratch dir: `cond i<=n, decreases n-i` alone, no div
anywhere, fails with the identical "could not prove termination" the old
paragraph blamed on `div`/`mod` -- the div was never the cause). A strict
`<` guard never hits this (guard true implies the hi-i measure is >= 1,
so one decrement never goes negative), which is exactly why every
previously committed loop task -- ALL of them `<`, never `<=` -- never
surfaced it.

The fix costs nothing about fidelity: `decreases` is rendered as `(the
task's own Expr) + 1`, a CONSTANT SHIFT of the measure, not a different
one. SPEC.md's obligation on decreases ("`>= 0` whenever the guard holds
and strictly decreases") is a property of the FAMILY of valid measures,
not of one specific numeral; adding a constant preserves both clauses
identically (if `m >= 0` whenever guard holds, so is `m+1`; if `m`
strictly decreases each step, so does `m+1`) while giving Verus's
stricter-than-SPEC.md `int` check (which additionally wants the NEXT
call's measure to be `>= 0`, not just the CURRENT one) exactly the unit
of slack the `<=` boundary was missing. Nothing that changes what the
kernel checks moves: `requires`, `ensures`, `invariants` are byte-for-
byte what they were; only the auxiliary termination witness this
lowering hands Verus is different, the same category of accommodation
`_div_mod_law` and the nonlinear_arith bridges already are. Measured
2026-09-11: `isNonPrime` (3) and `isPrime` (605) both move
unproved/unproved -> verified/refuted; every previously committed
verus task's `out/*.rs` is unaffected in substance (the `+ (1int)`
suffix appears on every loop's `decreases` line now, including the
already-working `<` ones, where it is provably inert -- `is_prime`,
`first_even`, `tail` all still verify, `cmp` confirms real and twin
alike, only that one line differs byte-for-byte).

CORRECTION, same date (2026-09-11, a later pass this same day, ROADMAP
16.2's divisor-bound item): the "-> verified/refuted" claim just above
was premature -- termination was the only residual this pass had
isolated so far, but fixing it surfaces a SECOND, separate gap
underneath: the recursive helper's own `ensures` only carries the
invariant over `[lo, i)` at the loop's normal exit, while the task's own
`ensures` (and this file's own top-level wrapper) needs the WIDER `[lo,
n)` -- measured directly (`rust_verify` on the termination-fixed file
alone): "postcondition not satisfied" at the wrapper's trailing
`result`, not a termination error at all. Both tasks in fact read verus
real=unproved (not verified) until `_divisor_bound_target`/
`_divisor_bound_verus_defs` (below, near `class _V1`'s own `loop`
method) close it later this same day -- see that pair's own docstring
for the actual fix and the measurement that moves them to verified.

PAIRS (2026-09-10, SPEC.md "Pairs (v1)"). New type `{"pair": [T1, T2]}`
(T1, T2 one of "int"/"bool"/"seq") and three new Expr forms: `pair`
(construction), `fst`/`snd` (projection). Verus's own product type is the
kernel-native match, measured before writing any of this
(probe_pair_basic.rs): a `proof fn` taking and returning `(int, int)`,
with `.0`/`.1` projections in its own `ensures`, 0 errors -- so a pair
type needs NO declaration of its own here, unlike SPARK's per-pair-type
record or Lean's `Int x Int`, and it stays inside this file's one
existing semantic decision (module docstring, top): everything still
lowers to `proof fn` over mathematical `int`, a pair of two of those
included, no exec/machine-int arm. `_vty(ty)` replaces the flat
`TYPES[ty]` lookup at every site a t type resolves to a Verus one (a
param, a return, a local, and a spec_fun's own params/result, which
SPEC.md restricts to int/seq/bool so `_vty` there only ever falls
through to `TYPES` unchanged): a dict `{"pair": [T1, T2]}` renders `(V1,
V2)`, recursing at most one level since SPEC.md forbids a pair of pairs.
`expr()`'s three new cases are exactly the notation: `pair` is `(a, b)`,
`fst`/`snd` are `.0`/`.1`. `defined()` needed NO new case for any of the
three: SPEC.md's own words, "pair ... defined iff both components are"
and "fst/snd ... always defined on a pair" (given a well-typed operand,
check_wf's job and not this function's), are exactly the formula the
existing total-operator catch-all already computes for every op with no
case of its own, `_conj([defined(a) for a in args])` -- one argument for
`fst`/`snd`, two for `pair`.

EQUALITY (the one thing SPEC.md flags to measure: "`=~=` or a
componentwise form may be needed"). `BIN_OPS` already routes `==`/`!=`
through Rust's own operator on any two operands of the same emitted
type, so a pair needed no new entry there either, IF Verus's native
tuple `==` already means what SPEC.md wants. Measured directly:
`(a, b) == (c, d)` for two `int` components (probe_pair_eq_int.rs) and,
the harder case, for one `Seq<int>` component under a BARE `b == d`
hypothesis rather than an elementwise one (probe_pair_eq_seq_bare.rs, no
per-index fact given at all) both verify with 0 errors. So Verus's tuple
`==` is native structural equality composed from each field's OWN `==`
-- already extensional for `Seq<int>` at the Z3 level, the "EXTENSIONAL
EQUALITY" finding above -- and a pair costs NOTHING extra: no `=~=`, no
componentwise rewrite, the same free ride v1's seq `==` already gets.

LOOP FRAME RULE. A pair-typed local, return, or read-only parameter
needed no change to `loop()`: `scope` was already generic over Verus
type STRINGS (`(type, mutable)` per name), so a `(int, int)`-typed slot
frames by name exactly like an `int` or `Seq<int>` one, whether assigned
or carried read-only through the recursive helper's own parameter list,
with no code path caring which. min_max's own `r` (pair-typed, assigned
only after the loop, never inside it) exercises exactly the read-only
half of this for the first time: it rides through `t_lp_min_max_0`'s
parameters unmodified, present at all only because
`_invariant_candidates` always appends the return to a loop's in-scope
names.

EARLY EXIT. `_dummy(ty)` (the throwaway value a wrapped loop helper's
unused return/state slot needs, SPEC.md "Early exit") took a Verus type
STRING before this task; it now takes the t-level type instead (a base
name, or a pair dict) so it can recurse into a pair's own two components
the same way `_vty` does, rendering `(dummy1, dummy2)`. No committed
pair task carries a `return` inside a loop, so this path is unexercised
by measurement, only by construction; named here rather than left
silent.

THE CERTIFICATE EMITTER surfaced the one real ambiguity the construct
creates, on the FIRST measurement of either committed task: interp.py's
own witness encoding (`_j`) deliberately prints a Pair as a plain 2-list
("so a seq component ... prints as a list too rather than as a raw
tuple", interp.py's own docstring), so a pair of two ints is
INDISTINGUISHABLE, as JSON, from a length-2 seq of ints -- and BOTH
committed pair tasks' measured witnesses are exactly this shape:
divmod_pair's wrong-var twin, witness x=1, y=1, `_real` [1, 0], `_twin`
[0, 1]; min_max's collapse-if twin, witness s=[0, 1], `_real` [0, 1],
`_twin` [1, 1]. `_tlit`, which turns a witness value into a t literal for
the certificate formula, had no way to tell these apart from a seq
before this task (there was no pair for a seq to be ambiguous with); it
now takes an optional declared TYPE alongside the value -- `_cert_formula`
threads every param's and the return's own type through (`tmap`), the
two kinds it tracks -- and checks the UNAMBIGUOUS Python shapes first (an
interp.Pair or a runtime tuple, which only interp.exit_env's post-state
and `_undef_obligation`'s own interp.ev results ever carry, since neither
is ever JSON-round-tripped and so neither can collide) before falling
back to the type-directed decode of a plain list; `_to_py` is the
matching fix on `_undef_obligation`'s own input side, rebuilding a
witnessed PARAM back into an interp.Pair before replaying the twin body
through interp.ev. A loop-LOCAL's own type is not threaded either way
(neither function reconstructs the loop's scope), so a pair-typed local
in an "exit"/"undefined" witness still falls back to the untyped guess;
named here as a residual gap because neither committed pair task
exercises it (divmod_pair has no loop; min_max's only pair is its
return, assigned once after the loop, never a loop-local, and its landed
twin is "value"-kind, not "exit", exactly because -- per SPEC.md's own
text -- INVARIANT-DROP found no witness for it at fifteen times the
state cap).

MEASURED (out/agent-verus-pairs/, PATH including
~/.local/verus/verus-x86-linux so `verus` resolves and ~/.cargo/bin so
rustup does): divmod_pair COUNTS (real VERIFIED, wrong-var twin REFUTED,
witness x=1, y=1 -> real [1, 0], twin [0, 1], matching SPEC.md's own
committed witness exactly); min_max COUNTS (real VERIFIED, collapse-if
twin REFUTED, witness s=[0, 1] -> real [0, 1], twin [1, 1], also matching
SPEC.md, and confirming its own note that INVARIANT-DROP fell through
for this task with no witness). Regression (`cmp`, real and twin, every
file): all 19 previously committed tasks still COUNT and their
`out/<name>.rs` and `out/<name>_twin.rs` are byte-identical to before
this change -- the five this task named (abs, swap, reverse, tail,
filter_pos) and, beyond that, every other committed task (all_nonneg,
contains, count_matches, digit_sum, factorial, fib, first_even, gcd,
is_prime, linear_search, max, remainder, seq_max, sum_upto) -- so the
`TYPES[ty]` -> `_vty(ty)` refactor and `_tlit`'s new signature are
additive and untaken by anything committed before this task. No Verus
construct was refused: every SPEC.md "Pairs" form (the type, `pair`,
`fst`, `snd`, `==`/`!=`, a pair through the loop frame rule, and a
pair-valued witness through the certificate) lowers.

NESTED SEQUENCES (2026-09-10, SPEC.md "Nested sequences (v1)", ROADMAP
12.7). New type `{"seq": "seq"}`, a finite seq whose elements are seqs of
ints, `seq<seq>`; the elementary `"seq"` is unchanged. NO new Expr forms
(SPEC.md is explicit about this): every existing seq operator is
polymorphic by the static type of its operands, exactly as `+` and `==`
already are, and Verus's OWN `Seq<T>` is generic over its element type in
both exec and spec/proof code, so `Seq<Seq<int>>` needed no declaration
of its own here, the same free ride a pair type got. The one real
construction cost is `_vty(ty)`, which used to assume any dict-shaped
type was a pair (`ty["pair"]`, an unguarded KeyError on {"seq": "seq"} --
measured directly, the first swap_rows attempt crashed there before this
fix) and now checks the key first: `"seq" in ty` recurses one level and
wraps in `Seq<...>`, `"pair" in ty` is the existing case. `_dummy` had
the identical bug and got the identical fix (an unexercised nested-seq
case, since neither committed task has a `return` inside a loop -- see
below -- named by construction, the same posture this function already
took for a pair of pairs). Every OTHER site a t type reaches Verus
through (`scope`'s (type, mutable) entries, a loop's read-only and
assigned params, a spec_fun's own params/result) already goes through
`_vty`, so nothing else needed touching: the loop frame rule havocs a
nested-seq local, param, or return by NAME exactly like an `int` or
`Seq<int>` one, no code path caring which, confirmed by row_max_len's own
`m` riding read-only through `t_lp_row_max_len_0`'s parameter list
unmodified.

OPERATORS. `expr()`'s existing cases render every one with NO new
branches: `seq` (the literal) recurses into `seq![seq![..], ...]`
naturally since each row is itself rendered by the SAME "seq" case;
`len(s)` is `.len()` regardless of element type; `at(s, i)` (`s[i]`) and
the chained `s[i][j]` are the SAME `at`-of-`at` AST shape `expr()`'s "at"
case already renders as plain bracket indexing, `s[i][j]`, needing no
chain-aware code since Rust's own `[]` composes; `s + t`, `s[a..b]`
(`.subrange`), `update(s, i, r)` (`.update`), and `fill(n, r)`
(`Seq::new(n as nat, |_t_fill_i: int| r)`, `r` now row-typed rather than
int) are all the identical calls "Sequences as values" and "Sequences:
literals, concatenation, slices" already built, generic over Verus's own
generic `Seq<T>`. Measured directly before touching either committed
task (probe_nested_ops.rs, one proof fn exercising all eight forms plus
the empty-nested-literal spelling): 0 errors, verified 2. `defined()`
needed NO new case either: its existing "at"/"update"/"slice"/"fill"
cases already compute the chained obligation by ordinary recursive
composition -- `defined(at(at(m,i),j))` walks to
`defined(m) && defined(i) && 0<=i<len(m) && defined(j) && 0<=j<len(m[i])`,
which IS SPEC.md's stated rule for `s[i][j]` ("iff 0<=i<len(s) and
0<=j<len(s[i])") with no case written for it, exactly as the generic
composition already gave `at`'s single-index bound for free before this
task.

EQUALITY. SPEC.md flags this explicitly ("extensional and recursive: two
nested seqs are equal iff same length and equal rows") and this file's
own build note asked for `=~~=` (Verus's DEEP extensional-equality macro
for nested collections) to be measured rather than assumed. Measured
(probe_nested_eq.rs, five proof fns): bare `==` between two
`Seq<Seq<int>>` values already IS the SPEC.md recursive equality at the Z3
level with NO help needed -- two differently-built-but-equal nested
literals (`assert(a == b)`), `==` used as a hypothesis to derive a
per-row fact (`a == b |- a[k] == b[k]`), and the hard direction with no
given index fact at all (`a.len()==b.len() && forall k. a[k]==b[k] |- a
== b`) all verify with 0 errors, bare, and `=~~=` changes nothing
(probe fns 4 and 5 in the same file, one with plain `==`/`==` throughout
and one rewritten with `=~=`/`=~~=` throughout, both verify identically).
So nested seq `==` is exactly as free as flat seq `==` was ("EXTENSIONAL
EQUALITY" above): `BIN_OPS` needed no seq-of-seq-specific entry, and
`=~~=` is banked as measured-unnecessary rather than built, the same
outcome the flat case reached with `=~=`.

THE CERTIFICATE EMITTER needed real work, unlike the operators: a nested
seq's witness value collides with nothing at the Pair/seq level (SPEC.md
restricts v1 to no seq of pairs), but introduces its OWN ambiguity one
type up, discovered the same way Pairs' was -- by trying to certify the
first measured witness and watching it fail. interp.py already represents
a nested seq's runtime value as a tuple of tuples (`_j`'s own docstring:
"a row is itself a tuple ... a bare list(v) here would print a nested seq
as a list of TUPLES"), and a NONEMPTY one needs no type hint: its first
element is itself a tuple/list, unmistakable from a flat seq's own
elements (always ints). Only the EMPTY case collides -- `()` or `[]` is
indistinguishable, by shape alone, from an empty FLAT seq -- exactly the
Pair/seq shape one level down, so `_tlit` and `_to_py` both grew a
`"seq" in ty` branch alongside their existing `"pair" in ty` one (which
had to stop assuming any dict `ty` was a pair, the same unguarded-`ty
["pair"]` bug `_vty` had, since `_cert_formula`'s `tmap` now hands both
functions a `{"seq": "seq"}` type as often as a pair one): a new
nonempty case builds `{"_nested_seq": [row, ...]}` (each row a `{"_seq":
...}` node, so an empty ROW inside a nonempty outer literal -- swap_rows'
own witness, `m = [[]]` -- renders correctly for free through the
existing "_seq" case) and the empty case asks `ty` exactly once, `_tlit`
choosing `{"_nested_seq": []}` for `Seq::<Seq<int>>::empty()` where a
flat empty seq would have chosen `{"_seq": []}` for `Seq::<int>::empty()`.
`_to_py`'s matching rebuild recurses into `_to_py(row, "seq")` per row
before `interp.ev` replays the twin body, since a row LEFT as a JSON list
rather than converted to a tuple would silently fail every tuple-shaped
comparison `interp.ev` does on it -- unexercised by measurement on
divmod_pair/min_max (neither has a seq param at all) but load-bearing
here, since swap_rows' witness IS the "undefined" kind that walks
`_undef_obligation`'s `interp.ev` replay. `expr()` gained one ground node,
`"_nested_seq"`, rendering `seq![<row>, ...]` (or `Seq::<Seq<int>>::empty()`
when empty) by calling itself on each row -- the SAME recursive call that
already renders `"_seq"`, so no row-spelling logic is duplicated. `subst`
needed `"_nested_seq"` added to its ground-node passthrough (the same one
line `"_seq"` already had) or it would have tried `e["op"]` on a dict with
no such key. `_gint` needed one more case, `len` of a `"_nested_seq"`
node, alongside its existing `len`-of-`"_seq"`: row_max_len's own ensures
quantifies `forall k in [0, len(m))` and `_unroll` cannot iterate an
unground bound, so once `m` is substituted by its witness the outer row
count has to resolve the same way a flat seq's length already did. A
loop-LOCAL's own type is still not tracked past `_cert_formula`'s `tmap`
(neither this task's construct nor Pairs' own residual closes that gap),
named again for the same reason: not exercised by either committed
nested-seq task (swap_rows has no loop; row_max_len's only nested-seq
name is its read-only PARAM `m`, never reassigned).

MEASURED (out/agent-verus-nested/, PATH including ~/.cargo/bin so rustup
resolves and ~/.local/verus/verus-x86-linux so verus does): swap_rows
COUNTS on first measurement after the fixes above (real VERIFIED,
off-by-one twin REFUTED, witness m=[[]], i=0, j=0 -- the shifted index
`j+1` running off the single row, `at`'s own out-of-bound "undefined"
witness kind swap's own off-by-one twin already established, one level
up); row_max_len COUNTS on first measurement (real VERIFIED,
invariant-drop twin REFUTED, witness exit at m=[[], [0]], i=2, r=0 -- the
dropped upper-bound invariant letting the loop exit at i==len(m) with r
left at its initial row-0 length, 0, instead of the max row length, 1).
Regression (`cmp`, real and twin, every file): abs, swap, tail,
filter_pos, divmod_pair and min_max -- one v0, and five v1 tasks spanning
every prior seq/pair construct and loop shape -- all still COUNT with the
identical witnesses already on record, and their `out/<name>.rs` and
`out/<name>_twin.rs` are byte-identical to the committed ones, so the
`_vty`/`_dummy`/`_tlit`/`_to_py`/`_gint`/`expr`/`subst` changes above are
additive and untaken by anything committed before this task. No Verus
construct was refused: every SPEC.md "Nested sequences" form (the type,
the literal, `len`, `at`, the chained `s[i][j]`, `+`, the slice, `update`,
`fill`, `==`/`!=`, a nested seq through the loop frame rule, and a
nested-seq-valued witness through the certificate, undefined and exit
kinds alike) lowers.

NESTED SEQUENCES RESIDUAL (2026-09-10, fuzz family v1nested, 18 tasks: 13/18
read verus verified/refuted on the first measurement; this addition closes
the other 5, named in fuzz-nested-residual-verus.txt: fz_v1nested_026,
fz_v1nested_069, fz_v1nested_150, fz_p_nest_eq, fz_p_nest_empty).

fz_p_nest_empty: no-twin/no-twin, unaffected by anything below and left
exactly as measured -- SPEC.md's own empty-literal task, no twin operator
applies to a body with no comparison/arithmetic/loop for any mutator to
touch, expected and untouched.

fz_v1nested_069: BEFORE malformed/malformed (real and twin alike). Verus's
own error: `let mut m: Seq<Seq<int>> = Seq::<int>::empty();`, a bare type
mismatch (E0308) -- `expr()`'s "seq" op rendered EVERY empty literal
`Seq::<int>::empty()` unconditionally, with no way to know `m`'s own
declared type was `Seq<Seq<int>>`. Fixed by threading an optional `vty`
(the VERUS type string, not a t type) through `expr()`, used only by the
"seq" op's empty-args case, supplied at the three statement-level sites an
expression's own type is actually known: `stmts()`'s "assign" (from
`scope[name]`), "var" (from the declaration's own `_vty(v["type"])`), and
"return" (from `_vty(task["returns"][0]["type"])`). Fixing the mismatch
uncovered a SECOND, previously-masked issue once the file actually
compiled: "postcondition not satisfied", Verus itself reporting "low
confidence" in its own auto-chosen trigger for `forall k| ... m[k].len()
==1 && m[k][0]==s[k]` -- it picked the bare `s[k]` alone, which never
reconnects to `m` across the loop's own append (`m + seq![seq![s[i]]]`),
so the carried invariant could not be shown to survive one more
iteration. Fixed generally: `_at_roots_by_var` collects every DISTINCT
base sequence a forall/exists body indexes directly by its own bound
variable; when there are two or more AND the body also contains a
genuine chained read (`_has_chained_at`, `X[i][j]`, one nesting level
deep -- gating on this rather than on "two roots" alone matters, see
REGRESSION below), `expr()` now emits one INDEPENDENT `#![trigger ...]`
per distinct root instead of trusting Verus's own single-candidate pick.
AFTER: verified/unproved. The real body verifies outright. The twin
(`i < s.len()` weakened to `i <= s.len()`, running the loop one
iteration past the end) does NOT get certified REFUTED: harness.py's own
`_undef_obligation` walks a twin body's TOP-LEVEL statements only and
gives up (returns None) the first time it meets an "if", "while", or
"return" before the failing one, by its own docstring's admission ("not
special-cased to the first" statement, but never implemented for the
INSIDE of a loop either) -- fz_v1nested_069's own undefined access
(`s[i]` at `i==len(s)`) happens inside the while loop's body, the first
task, committed or measured, to land there, so no certificate is built
and the harness reports "unproved" rather than "REFUSED". Pre-existing
and general (loop bodies, not nested seqs, are what `_undef_obligation`
does not walk), and outside this file's own certificate-authoring
surface (`_undef_obligation` is a `harness.py` function, not one of
this file's) -- left named rather than patched, since fixing it means
teaching `_undef_obligation` to replay a WHILE loop's own iterations, a
materially larger change than this residual's own three lowering bugs.

fz_v1nested_026 and fz_p_nest_eq (identical shape, `_shape: eq_nested`):
BEFORE unproved/refuted. Verus's error: "postcondition not satisfied" on
`r == (len(m)==len(n) && forall k. m[k]==n[k])` where the body computes
`r = (m == n)` for `m, n: Seq<Seq<int>>`. The "EQUALITY" measurement on
record above showed bare `==` on `Seq<Seq<int>>` is already full
recursive equality at the Z3 level in the direction a proof GOAL needs;
this residual measured the OTHER direction: `m == n` in scope does NOT,
by itself, let Z3 conclude `forall k. m[k]==n[k]`, nor its negation
`m.len()!=n.len() || exists k. m[k]!=n[k]` (probe2.rs isolated the
failure to exactly the disequality half; probe4.rs showed
`assert(!(m =~= n));` fixes that half alone). probe6.rs found the
single, unconditional fix: `assert((m == n) == (m =~= n));`, which
resolves BOTH directions at once with no branch on which value `==`
took. Fixed generally: `_nested_eq_bridges` walks an expression for
every `==`/`!=` node whose both operands are nested-seq-typed
(`_nested_seq_operand_ty`, a var lookup or a same-type pass-through
through `+`/`slice`/`update`), and `_V1._assert_nested_eq` emits one such
bridge assert per distinct occurrence, called from the same three
statement sites `vty` is threaded from (assign, var-init, return).
AFTER: verified/refuted on both tasks, matching `_expect: verified` and
the row already on record for dafny/spark (also verified/refuted).

fz_v1nested_150: BEFORE unproved/unproved (every kernel in the row
struggled, not verus alone). Verus's error: "assertion failed" inside
`t_wf_fz_v1nested_150_fn_rowsum`, the spec_fun definedness lemma for
`rowsum(row, k) = if k<=0 {0} else {rowsum(row,k-1) + row[k-1]}`, checked
with NO hypothesis at all (`emit()`'s spec_fun loop passed `context=[]`
to `_wf_lemma` unconditionally) -- unlike count_matches' own
`count(s,x,n)`, whose ite condition self-guards BOTH ends in one clause
(`(n<=0) || (n>len(s))`), rowsum's `k<=0` guards only the base case, so
the lemma was asking Verus to prove `k>0 ==> k<=row.len()` for
COMPLETELY UNCONSTRAINED row and k -- false in general (row=Seq::empty(),
k=5 a trivial countermodel), even though the ONLY calls this task ever
makes (the loop invariant, the top-level ensures) stay within
0<=k<=len(row). Fixed generally, not by naming rowsum: `_spec_fn_domain_
context` walks a spec_fun's own body for `at`/`update` nodes indexing a
seq-typed PARAM at the decreases variable (`_walk_at_seq_params`), and
for each such param whose length its OWN `ite` conditions never already
mention anywhere (`_mentions_len` over every `_ite_conds` in the body --
count_matches' cond mentions `len(s)` directly, so nothing is added
there), adds `decreases <= len(param)` as the wf lemma's hypothesis
(probe150b.rs: this bound ALONE suffices -- the base case already gives
the lower bound `k>0` for free from the ite's own negated cond, so `0 <=
decreases` is never added standalone). AFTER: verified/unproved. The
real body verifies outright, closing the "every kernel struggled" row
for verus specifically. The twin (the same `<` -> `<=` boundary widening
as fz_v1nested_069, one loop iteration past the end) hits the IDENTICAL
`_undef_obligation` loop-walking gap named above, for the identical
reason (the undefined `row[k]` access is inside the while loop's own
body) -- named once here, not twice.

REGRESSION. The first version of both new fixes was NOT this narrow: an
unconditional `0 <= decreases` plus a length bound for every seq param a
body indexes (regardless of self-guarding) changed count_matches' and
digit_sum's own committed `t_wf_..._fn_...` lemmas (an extra `requires`
neither needed), and firing the multi-trigger on any two-distinct-root
forall (regardless of a chained read) changed swap's and swap_rows' own
committed foralls (an explicit trigger neither needed) -- caught by the
SAME regression method this file already uses throughout, comparing
every committed task's OWN `out/<name>.rs`, not by reasoning alone.
Narrowing both (the self-guard check via `_mentions_len`/`_ite_conds`;
the chained-read gate via `_has_chained_at`) restored byte-identity.
Regenerated (`lower_verus.lower(task, task["body"])`, compared against
the committed file) all 23 committed verus tasks -- abs, all_nonneg,
contains, count_matches, digit_sum, divmod_pair, factorial, fib,
filter_pos, first_even, gcd, is_prime, linear_search, max, min_max,
remainder, reverse, row_max_len, seq_max, sum_upto, swap, swap_rows,
tail -- all byte-identical to `out/<name>.rs`. swap_rows and row_max_len
additionally re-run through `harness.run_task` into
`out/agent-verus-nested2/`: both COUNT with the identical witnesses
already on record (swap_rows: m=[[]], i=0, j=0; row_max_len: exit at
m=[[], [0]], i=2, r=0), and all four files (`<name>.rs`/`<name>_twin.rs`
for both) are byte-identical to the committed ones.

LEFT, BY NAME. `_undef_obligation` (harness.py) does not walk into a
`while` (or `if`) body, so fz_v1nested_069's and fz_v1nested_150's twins
(both off-by-one loop-boundary widenings whose undefined access is
inside the loop) read verus verified/unproved rather than
verified/refuted: a pre-existing, general gap in the certificate
emitter's own statement walk, not a nested-seq defect, and not touched
here. fz_p_nest_empty is unaffected and untouched, as expected (no
comparison, arithmetic, or loop for any twin operator to apply to).

SOLE BLOCKERS, THE FIVE (2026-09-10, t/COVERAGE-lifted-785.md "Sole
blockers": the five lifted tasks verus alone kept out of the seven-column
bar). Measured first, not guessed: four read malformed/refuted (real
rejected before proof), one unproved/refuted (real rejected by the
prover). All five now COUNT.

THE FOUR MALFORMED (mfirstMaximum, mmaximum1, the two findMax tasks) are
ONE shape, named exactly by running each through `verus` directly before
touching any code: an "argmax" ensures, naming the CHAMPION INDEX rather
than the champion value, `forall k| ... ==> (a[FIXED] >= a[k])` where
FIXED is the loop's own running-best index (a tuple projection,
`t_res.0`/`t_res.1`, since the loop state is `(i, j)`) -- Verus's error is
"Could not automatically infer triggers for this quantifier", the same
message is_prime's own `n mod d` residual (2026-09-08 entry above) hit,
but a NEW cause: this file's existing `_has_indexable` already sees the
quantifier's `at(v, k)` term and so never even TRIES an explicit trigger
for it (its whole job is "does auto-inference have anything to grab"),
and Verus's auto-inference DOES have `v[k]` to grab -- it just fails
outright anyway, confirmed on a four-line probe (probe5.rs/probe6.rs/
probe7.rs) built before writing any fix: `v[p.0] >= v[k]` alone, no loop,
no proof body, still refused, and true whether the fixed index is a tuple
projection, a plain variable, or an arithmetic expression (`i0+1`), so
the trigger inference is confused by the SECOND, differently-indexed read
of the same seq, not by projections specifically. seq_max's own committed
`r >= s[j]` never hit this: its champion `r` is a VALUE, never an index
back into `s`, so there is no second read to interfere. Fixed generally:
`_has_fixed_at(body, v)` (a new function, walking the same shapes
`_at_roots_by_var` already does) is true when the quantifier body indexes
a seq at an expression that does not mention v at all (`_mentions_var`,
also new -- NOT a bare AST `!=` against `{"var": v}`, which an earlier
version of this fix used and which wrongly caught reverse's and tail's
own committed `s[len(s)-1-k]` / `s[k+1]`, indices that mention k without
being the bare variable, see REGRESSION below); when it fires alongside
at least one bound-var-indexed root (`_at_roots_by_var`, already built
for the "Nested sequences" trigger residual), `expr()`'s forall/exists
case now emits one explicit `#![trigger ...]` per root, the identical
mechanism and identical soundness argument (never removes a candidate
Verus's own inference would try, only adds the ones ambiguity hides) the
chained-read case already uses. Measured (`out/agent-verus-argmax/`):
all four now read real VERIFIED; three (mfirstMaximum, mmaximum1,
dafny_experiences' findMax) certify invariant-drop#2 REFUTED on the twin,
one (dafny_workout's findMax) the same, all COUNT.

THE FIFTH (hoareTripleReqEns) read unproved/refuted: `k_p == (k+2*i)+1`
with `requires k == i*i`, `ensures k_p == (i+1)*(i+1)` -- a straight-line
body, no loop at all, so none of the existing nonlinear machinery
(LOOPS' own invariant bridge, div/mod's `_div_mod_law`) is in the path:
Verus's error is a bare "postcondition not satisfied", its default
solver profile again having nonlinear arithmetic off (module docstring,
LOOPS) for a task-level `ensures`, not a loop invariant. Measured before
writing the fix (pht1.rs..pht4.rs): a bare assert with no hint fails, an
`assert(...) by (nonlinear_arith)` with no `requires` fails even with the
exact fact already assigned two lines above in the SAME proof fn (Verus's
nonlinear_arith solver sees only what its OWN `requires` list states, not
ambient context -- the identical two-step shape `_div_mod_law`'s own
docstring already documents: the requires clause is CHECKED against
ambient context by the default solver, then handed to the isolated
nonlinear solver as a premise), and substituting the return's own VALUE
expression for the return name in the ensures goal (so the goal never
mentions the return-name local at all) succeeds with just the task's own
`requires` as premises, no restatement of the return's value needed as an
extra one. Fixed generally, not by naming the task: `_nonlinear_ensures_
bridge` (new `_V1` method) emits this assert for every top-level `ensures`
clause `_has_nonlinear` flags, called from the two places a task-level
return happens -- `stmts`'s "return" case (the returned expression itself
is the value to substitute) and `emit`'s trailing `{rname}` for a body
with no explicit `return` (`_sym`'s own closed-form value over the whole
body, already built for LOOPS' invariant bridge; None, skipped, for a
body containing a `return` or `while`, so the two call sites never both
fire for one task). Guarded to skip entirely when the returned value
itself contains a `div`/`mod` (`_div_mod_pairs`), see REGRESSION: without
that guard this fires redundantly wherever `_div_mod_law` already
supplies the identity. Measured (`out/agent-verus-argmax/`): real
VERIFIED, off-by-one twin REFUTED (witness i=1, k=1 -> real 4, twin 5),
COUNTS.

REGRESSION. Both fixes' first versions were NOT this narrow, caught the
same way this file always catches it: comparing every committed task's
OWN `out/<name>.rs`, not by reasoning alone. An unguarded `_has_fixed_at`
(bare `!=` on the index AST instead of `_mentions_var`) added an
unneeded explicit trigger to reverse's and tail's own committed foralls
(`s[len(s)-1-k]`, `s[k+1]`, indices that mention k without being the bare
variable); an unguarded `_nonlinear_ensures_bridge` (no `_div_mod_pairs`
check) added a second, redundant nonlinear_arith assert to remainder's
and divmod_pair's own committed returns, both of which already verify
via `_div_mod_law` alone. Narrowing both (the mentions-check; the
div/mod-pairs guard) restored byte-identity. Regenerated
(`lower_verus.lower(task, task["body"])`, compared against the baseline
lowering) all 23 committed verus tasks -- abs, all_nonneg, contains,
count_matches, digit_sum, divmod_pair, factorial, fib, filter_pos,
first_even, gcd, is_prime, linear_search, max, min_max, remainder,
reverse, row_max_len, seq_max, sum_upto, swap, swap_rows, tail -- all
byte-identical. Seven of those (reverse, remainder, divmod_pair,
swap_rows, row_max_len, tail, is_prime -- spanning every prior
seq/pair/nested-seq/div-mod/loop shape) additionally re-run through
`harness.run_task` into `out/agent-verus-spotcheck/`: all seven COUNT
with the identical witnesses already on record.

t/COVERAGE-lifted-785.md's "Sole blockers" table is now stale for verus:
all five tasks it named read verus verified/refuted, none malformed or
unproved; regenerating that table is a coverage-script action, not a
lowering one, so left for the sweep that next regenerates it.

THE v1def FAMILY, THE UNDEF-WALK GAP, AND A TRIGGER GAP (2026-09-10,
reading $HOME/tup/t/out/reproduce-families/, the morning's
full-family fuzz reproduction). THE TARGET was v1def, 8 tasks (033, 049,
070, 103, 143, 209, 268, 295); 070 and 103 already counted. The prior
diagnosis for 033/049/143 (verified/unproved) named a single suspect,
"`_undef_obligation` does not walk while or if bodies" (this file's own
"LEFT, BY NAME" entry above) -- CONFIRMED for the "if" half by reading the
three twins' committed `.rs`: all three are COLLAPSE-IF twins, and
collapsing the `if (0<=x && x<len(s)) {...}` that used to guard `s[x]`
leaves the twin's new TOP-LEVEL statement an `if` whose own COND is
`s[x] >= 0`, undefined outside `[0, len(s))` -- never an assign/var
`_undef_obligation`'s old walk even looked at. `_undef_obligation` now
recurses into both `if` and `while`: an `if`'s cond is checked with
`defined()` before the concrete guard value (from the SAME `interp.ev`
replay the top-level walk already trusted) picks which branch to descend
into, and a `while`'s cond is checked the same way at the top of every
concrete iteration -- guard, body, guard, body, ... -- capped at
`interp.MAX_LOOP` like every other run in this codebase, so a body
statement several iterations in is checked against the CONCRETE state
that iteration actually reaches. This is the same gap
fz_v1nested_069's and fz_v1nested_150's own boundary-widening twins hit
(the undefined access one iteration inside the loop's own body,
this file's "LEFT, BY NAME" entry), so one walk fix closes both: measured
(`fuzz_lower.py --only verus --tasks ..., --n 400 --seed 1 --flake 3
--jobs 2/3`), all 8 v1def tasks and both named probes now read verus
verified/refuted, and the whole v1nested family (13 tasks, the 11 already
counting alongside these 2) is unaffected and all 13 count. A `return`
inside a loop is still not walked (`_GiveUp`, new): SPEC.md's early exit
is a separate residual, unexercised by any task this fix touches.

209/268/295 read malformed, not unproved -- a SEPARATE bug, measured with
its own quote before assuming the same cause: Verus's error is "Could not
automatically infer triggers for this quantifier", on the STATEMENT-level
`assert` `_assert_defined` emits for the `if`/`return` whose cond is a
`defined()`-rewritten forall, never on the `t_wf_..._ens0` copy of the
same obligation (`_prenex` already hoists THAT one's own binder into a
fresh lemma parameter, so it carries no forall at all -- checked directly,
all three tasks' wf lemmas compile clean before this fix). The body has
neither an indexable (`at`/`call`) nor a `div`/`mod` term for
`_has_indexable`/`_mod_div_trigger` to find, because `defined()`'s own
"at" case REPLACES the index expression with its bare bound check
(`0<=i && i<len(s)`), which is exactly the term automatic inference would
have grabbed. Measured before picking a fix (probe_trig1/2/3.rs, isolated
to 209's own obligation shape): `#![trigger i]` (the bound variable alone)
and `#![trigger (0 <= i)]` (a comparison) both get the identical "trigger
must be a function call, a field access, or arithmetic operator" refusal;
`#![trigger (i + 0)]` verifies with 0 errors. `expr()`'s forall/exists
case now falls back to `v + 0` (an AST node run through the same `expr()`
every other trigger term already goes through, so `_SUFFIX_INT` is
respected in both contexts) whenever neither existing trigger source
finds anything: always a legal arithmetic term, always mentions the bound
variable, and an additive identity that changes nothing the quantifier
proves. Measured: 209, 268 and 295 all go malformed -> verified (rows.json,
`['verified', 'refuted', True, ...]` on all three); every task with an
indexable or div/mod quantifier (every previously committed seq task,
is_prime) is untouched, since both existing branches fire before this new
`else` and neither reaches it.

REGRESSION, both fixes together: the full committed matrix (`grade.py
--tasks tasks/ --kernels verus --flake 3`, all 23 tasks in t/tasks/*.json)
reads verus verified/refuted on every task, matching t/AGREEMENT.md
exactly, neither better nor worse for any row. Both changes are additive
by construction -- the walk extension only fires where the old code
already gave up (None, "unproved"), so it can only turn an ABSTAIN into a
found obligation, never disturb a certificate the old top-level-only walk
already built; the trigger fallback only fires when Verus's own automatic
inference and this file's two existing explicit-trigger sources all find
nothing, which was previously a hard compile-time refusal on every task
that reached it, so there is no prior "unproved" or "refuted" verdict for
it to change into something worse.

LEFT, BY NAME (updated). `_undef_obligation` still does not walk a
`return`: any twin whose undefined access sits inside a loop or if body
that also returns before reaching it reads UNPROVED rather than REFUTED,
unexercised by anything measured today. `_undef_obligation`'s own
"Pairs" residual (a pair-typed LOCAL's type not tracked past entry) is
unchanged and unexercised by any task this note covers.

fstar AND framac, RE-MEASURED (same 10 tasks, `fuzz_lower.py --only
fstar,framac`), since the task description that named this residual
called the certificate "shared". Only fstar actually shares it
(`lower_fstar.py` imports and calls `lower_verus.certificate_formula`
directly, confirmed by reading its own import line): 033, 049, 070, 103,
143 and fz_v1nested_069 all move from real-verified/twin-UNPROVED to
real-verified/twin-REFUTED in fstar too, the identical improvement verus
got, from the identical fix, no fstar-side change needed. fz_v1nested_150
stays real-UNPROVED in fstar (a pre-existing fstar gap on this task's own
real body, unrelated to the twin certificate); 209/268/295 stay ABSTAIN
in fstar ("a quantifier in computational position has no decidable
lowering here", fstar's own REAL-side limitation on this shape, nothing
to do with `defined()`'s trigger-losing rewrite, which is a Verus-syntax
problem this fstar message is not). framac does NOT share this
certificate: `lower_framac.py` has its OWN separate `_undef_certificate`
(a parallel, independently-written function, not a call into this file,
confirmed by reading its own import list and by measurement) -- so
033/049/143's own framac cells are UNCHANGED, still real-verified/twin-
TIMEOUT exactly as before this fix, and 209/268/295/069/150 still ABSTAIN
on framac's own pre-existing, separate gaps (a quantifier in ACSL term
position; nested-seq RETURN; a non-variable seq position). Fixing
framac's own `_undef_certificate` the same way is out of this task's
scope (t/lower_verus.py and, only if the gap were there, t/harness.py;
it is in neither) and is named here as a residual for whoever next
touches lower_framac.py, not attempted.

2026-09-11, THE STRING LIBRARY (v1, SPEC.md "The string library (v1)").
All 17 members land as recursive `spec fn` definitions in `STRLIB_PRELUDE`
(module docstring above it carries the per-member encoding and the two
termination residuals `find`/`replace` needed, found and fixed on
0.2026.08.30.b432e82), emitted into a task's own module whenever
`_uses_strlib` finds any of the 17 op names -- costs nothing when unused
(measured, probe2.rs). No member is an abstain: every one type-checks and
is total by construction (interp.py's own algorithm shape, mirrored).

LEMMAS landed, each proved standalone before wiring in (probe3.rs,
probe4.rs, probe5.rs, all verified 0 errors): the split-join law
(`t_lemma_split_join_law`, with two helpers `t_lemma_split_c_nonempty`/
`t_lemma_join_cons`), `count`'s nonnegativity (`t_lemma_count_nonneg`),
and SPEC.md's own split-length law (`t_lemma_split_len_law`,
`len(s.split(c)) == s.count([c]) + 1`) -- the three lemmas this wave's
own brief named. Each is found by an AST-witness scan over a task's
`ensures` AND `body` (`_split_join_witnesses`, `_param_restricted_
witnesses`, with `_locals_map`/`_inline_vars` resolving a body-local
alias first, since the fuzz family states these laws through a local as
often as inline) and called as the FIRST statement of the task's own
proof fn -- restricted to arguments built from params alone
(`_only_params`) so the call is always legal at that position. A fourth,
generic bridge (`_full_slice_copy_var`) closes the "decoy full-length
slice" shape several fuzz members share (`t2 := s[0..len(s)]` standing in
for a copy of `s`): plain `Seq<int>` `==` is exactly as non-extensional
in Verus as `Seq<Seq<int>>`'s already was (the nested-seq wave's own
finding), so `t2 == s` needs the same `=~=` bridge `_assert_nested_eq`
already emits one type up.

MEASURED: (a) the three committed tasks, flake 3 -- `word_count` and
`split_join` VERIFIED/REFUTED, both twin witnesses matching SPEC.md's own
predicted ones exactly (`grade.py --tasks <the three> --kernels verus
--flake 3`); `count_vowels` is UNPROVED/refuted, a task-file defect this
lowering surfaces rather than routes around (below). (b) the family,
`fuzz_lower.py --only verus --n 400 --seed 1 --flake 3 --jobs 8` restricted
to the 17 saturated `fz_v1strlib_*` names (build_corpus's own indices for
these shapes shifted since `fuzz-strlib-names.txt` was written -- more
families were added upstream of `v1strlib` in the same RNG stream since;
this run's own `corpus.json` names are the current ones, re-derived by
calling `build_corpus` directly rather than trusting the stale file):
8 of 17 shapes VERIFIED/REFUTED, a ninth VERIFIED with a nonrefuting twin (`word_count`, `split_row_index`,
`count_one`, `count_two`, `join_split_roundtrip`, `split_row_len`,
`startswith_slice`, `endswith_slice`, and `tostr_len` VERIFIED/unproved --
the latter is SPEC's own documented `+nonrefuting` case, not a gap, see
`f_v1strlib`'s own docstring). (c) the committed matrix: every one of the
23 previously-committed tasks relowers BYTE-IDENTICAL to this change
(measured directly, `lower()` old vs new on all 23, 0 diffs) -- this
wave adds rows to AGREEMENT.md's table, it does not move any existing
cell, so no committed cell needed re-verification.

OPEN, by name, each a genuine proof gap rather than an abstain (the
members it needs are landed; only a further LEMMA is missing):
`case_map_lower`/`case_map_upper` (needs `s.isalpha() ==> r.isupper()`/
`islower()` as a consequence of the `lower`/`upper` map, not yet proved);
`find_case` (needs a "find returns the FIRST occurrence" positional
characterization lemma, distinct from `t_str_find`'s own definition);
`strip_len_lstrip`/`_rstrip`/`_strip` (needs `len(s.strip()) <= len(s)`);
`replace_count` (needs a count-after-replace relationship,
`s.replace([a],[b]).count([b]) == s.count([b]) + s.count([a])` under
`a != b`); `loop_count` and the COMMITTED `count_vowels` (needs a
"count of one appended code point" induction lemma,
`count(x ++ [y], [p]) == count(x, [p]) + (y == p ? 1 : 0)`, attempted
(probe4.rs) but not landed in the time this wave had -- the base case's
own definitional unfolding did not close under the asserts tried).
`count_vowels` carries a SECOND, separate defect independent of that
lemma: its own invariants are ordered value-then-range (`r == ...`
first, `0 <= i`/`i <= len(s)` after), backward from SPEC.md's own stated
rule ("Invariants are checked in order", line 141) -- confirmed directly
(a scratch copy with the range invariants moved first drops the
WF-ordering error entirely, leaving only the count-append gap above), so
this task is DEFECTIVE by SPEC.md's own definitional discipline as
currently committed, independent of anything this lowering could still
prove; reordering the committed task's own JSON is out of this file's
scope (t/lower_verus.py only).

2026-09-12, sweep r20's two malformed rows (ROADMAP 16.2, verus-2): 414
anyValueExists and 603 lucidNumbers both read verus malformed/malformed
(t/COVERAGE-lifted-785.md). Measured directly (`verus --output-json
--no-cheating dafny_synthesis_task_id_414__anyValueExists.rs`): "error:
Could not automatically infer triggers for this quantifier", at 414's
own preservation-witness ensures (`result == (exists k| P(k) &&
(exists j| Q(j) && seq2[j]==seq1[k])))`) and, identically, at 603's
`(forall k| ... (forall l| ... lucid[k] < lucid[l]))` order invariant.
Root cause: both `expr()`'s existing root-collector, `_at_roots_by_var`,
and its own docstring's reasoning are right that a nested forall/exists
REUSING the outer bound variable's name shadows it and so cannot still
read it -- but wrong to extend that to every nested quantifier: 414's
inner `exists k_v2` and 603's inner `forall l` bind DIFFERENT names than
the outer `k_v`/`k_v2`, so the outer variable IS still read from inside
the inner body (`seq1[k_v]`, `lucid[k_v2]`), a term Verus's own single-
candidate auto-inference does not look inside a nested quantifier to
find, hence the outright refusal rather than a low-confidence pick.
Fixed by a new, narrowly-scoped collector, `_nested_at_roots_by_var`
(mirrors `_at_roots_by_var` exactly except it recurses into a nested
quantifier's body whenever that quantifier's own bound name differs from
v), consulted by `expr()`'s forall/exists case only when the existing
top-level `roots` is empty -- so it can only ADD a trigger term no
previously committed quantifier had access to, never change one that
already had a directly-visible candidate. Measured after the fix
(`grade.py --tasks <414,603> --kernels verus,dafny --flake 3`): both
reals now read verus verified (matching dafny); 603's twin now reads
verus refuted too (matching dafny verified/refuted exactly). 414's own
twin reads verus verified, matching dafny's verified/verified on the
same row -- 414 is one of the harness's own named preservation-witness
rows (dafny_synthesis 3, 605, 126, 414, 69, 808, 809; ROADMAP 16.2's
skip list), so a still-open twin is not a new defect, only the same
known gap now visible identically in both kernels rather than hidden
behind a verus front-end refusal. Regression: the 34-task committed
matrix (`grade.py --tasks t/tasks --kernels verus --flake 3`) reads
verus verified/refuted on every task exactly matching t/AGREEMENT.md's
verus column, cell for cell (count_vowels's own unproved/refuted
included), and the conformance suite's verus column, rerun in full
(`conformance.py --jobs 8 --flake 3`), drops no PASS relative to
t/CONFORMANCE.md's committed run -- see t/test_lower_verus_nested_trigger.py.

2026-09-14 (ROADMAP 16.2, verus-refusal item). Sweep r23 recorded
LOWER-ERROR, not a named refusal, for the verus twin of lifted row
mfs_tmp_tmpmmnu354t_testes_anteriores_t2_ex5_2020_2__leq: a collapse-if
twin (SPEC.md "The twins") whose `if a[i]<b[i] ... else if a[i]>b[i] ...
else i=i+1` collapsed to a bare unconditional `return result := true`,
so `loop()`'s own `state` (`_assigned(body) - _declared(body)`) came out
empty and hit a bare `assert state, ...` -- an AssertionError, which
run_par.lower_and_dispatch classifies as lower-error, not the
NotImplementedError -> abstain path harness.py's own contract reserves
for a named refusal. Reproduced directly (`harness.load` the record,
`harness.twin_cached`, `lower_verus.lower` the twin body with its own
witness): AssertionError at this file's former line 3575.

Fixed two ways. First, the assert is now `raise NotImplementedError(
"verus: collapse-if twin: loop body assigns no variable in scope")`, so
an otherwise-unlowerable empty-state loop reads a named refusal instead
of a crash. Second, when the body is GUARANTEED to return on every path
through one execution (`_always_returns`, new: does every path reach a
`return` before falling off the end of the statement list, an `if`
counting only when BOTH branches always return, a nested `while` never
counting on its own since its guard can be false on entry), the loop is
lowered anyway: any execution of the body ends the whole task, so the
"loop again with unchanged state, forever" non-termination an empty
`state` would otherwise imply never arises, and the recursive helper's
own tail call after the body is provably dead code (the body always
diverges through `return` first) that Verus discharges as vacuous. Any
OTHER empty-`state` shape (no return on any path, or a return on only
some paths, so the non-returning path could re-loop with literally
unchanged state forever) is left exactly as unsupported as before --
inventing a termination fact the task never stated is not on the table.

Measured (`python3 t/grade.py --tasks <dir containing just this record>
--kernels verus,dafny --flake 3`): the row moves from lower-error/
lower-error to verus real=unproved, twin=refuted at the twin's own
measured witness (a=[1], b=[0]: real returns False, the collapsed twin
returns True whenever the guard holds at all) -- exactly the row's
dafny cell already read for the real side (verified), and no ensures or
invariant was weakened or assumed to get there: the certificate is the
kernel's own `compute_only` evaluation of the task's stated `ensures` at
the witness, unchanged. `real=unproved` here is a pre-existing,
unrelated verus gap on the REAL body (which still assigns `i`, so never
enters this code path); this fix touches only the twin's lowering.

Regression, all three required by ROADMAP 16.2's own bar: (1) the
34-task committed matrix (`grade.py --tasks t/tasks --kernels
verus,dafny --flake 3`) reads byte-for-byte the same table as
t/AGREEMENT.md's dafny and verus columns, cell for cell (count_vowels's
own unproved/refuted included) -- this file's new code path is only
reachable when a loop's `state` is empty, and no committed task has one;
(2) the conformance suite restricted to verus alone (`conformance.py`'s
own `build_manifest`/`run_items`/`grade`, called directly, filtered to
the verus column) reads 66 PASS / 0 FAIL both before and after this
change, the identical 66 items; (3) all 75 dafny_synthesis rows of
t/COVERAGE-lifted-785.md, relowered through the SAME grade.py call
before and after this change (verus + dafny, flake 3), produce a
byte-identical table (only the run timestamp differs) -- no cell moved,
including the ones that already read verified/refuted. See
t/test_lower_verus_refusals.py.

2026-09-14 (ROADMAP 16.2, verus-closure item, sweep r25's three MALFORMED
rows): 472 containsConsecutiveNumbers (`exists k| ... a[k]+1==a[k+1]`),
567 isSorted (`... exists k_v| ... a[k_v] > a[(k_v+1)]`, inside its own
`!sorted ==>` ensures clause) and 622 findMedian (`requires ... forall i|
... a[i] <= a[i+1]`) all lowered to a quantifier Verus rejected outright:
"Could not automatically infer triggers for this quantifier", measured
directly on each task's own emitted `.rs` (`verus <file>.rs`). All three
share one shape none of the existing trigger branches (`_has_chained_at`'s
NESTED SEQUENCES case, `_has_fixed_at`'s ARGMAX case) catches: exactly one
seq root read by the bare bound variable (`a[k]`) PLUS a second read of
the SAME seq offset from it by a constant (`a[k+1]`) -- not two distinct
roots (not chained), and the offset index still MENTIONS the bound
variable (not fixed), so both existing branches fall through and no
explicit trigger was ever supplied. New `_offset_at_by_var` collects this
offset-read shape and `_root_plus_offset_trigger` combines it with the
existing root into one `#![trigger ...]` group per term, additive for the
identical reason the two existing branches are (never removes a candidate
Verus's own inference would try, only supplies the ones ambiguity was
hiding). Regenerated all three: MALFORMED/MALFORMED -> verified/refuted
at each task's own already-measured twin witness (472: a=[0,0], real
False vs twin True; 567: a=[0,0], real True vs twin False; 622: a=[0],
b=[0], real 0 vs twin "at index -1 outside [0,1)"), no ensures or
invariant touched.

The five spec_fun-in-executable-position rows named alongside these three
in the same sweep (412 removeOddNumbers, 426 filterOddNumbers, 436
findNegativeNumbers, 554 findOddNumbers, 629 findEvenNumbers, each a
filter loop calling `isEven`/`isOdd`/`isNegative` in its `if`) are NOT
closed by this change and are left named rather than papered over: each
lowers cleanly (no malformed Rust; `isEven` etc. as a plain `spec fn`
called from the recursive loop helper's own `proof fn` body is legal
Verus, not a mode error) but Verus's real error is a genuine SMT gap, not
a syntax one -- `error: precondition not satisfied` at the loop helper's
own recursive tail call, the loop invariant's `exists k_v5| evenList[k_v5]
== arr[k_v4]` clause failing to re-derive across the append that grows
`evenList` (measured directly, `verus <file>.rs`, e.g. 412's own
`t_lp_..._0`: the failing precondition is line 59's `forall k_v4| ... k_v4
< i_v2 ==> isEven(arr[k_v4]) ==> exists k_v5| ...`, at the tail call one
iteration later). An explicit `assert(forall|t_j:int| ... evenList[t_j]
== t_old_evenList[t_j])` restating seq-`+` prefix preservation right
after the append did NOT close it (measured, same file, same failing
line): the gap also needs the NEW index's witness (the just-appended
element) threaded through, which needs a per-shape existential-carry
proof this file does not yet generate. dafny's own lowering of these same
five rows already reads real=unproved (measured, `t/grade.py --tasks
<dir> --kernels dafny,verus --flake 3` on the eight-row set together),
so this is not verus-specific surface syntax to fix in this file alone;
named here as the open gap rather than closed with an unsound shortcut.

Measured regression, all four required by this item's own bar: (1) the
34-task committed matrix (`grade.py --tasks t/tasks --kernels
verus,dafny --flake 3`) reads cell-for-cell identical to t/AGREEMENT.md's
dafny and verus columns (compared programmatically, 34/34 unchanged) --
the new trigger branch is only reachable when a quantifier body has a
root read AND a same-seq offset read together, and no committed task's
quantifier has that shape; (2) the conformance suite restricted to verus
alone (`conformance.build_manifest`/`run_items`/`grade`, filtered to the
verus column) reads 66 PASS / 0 FAIL, matching t/CONFORMANCE.md's "every
FAIL cell is in framac" baseline exactly; (3) all 84 dafny_synthesis rows
of t/COVERAGE-lifted-785.md that already read verus verified/refuted,
relowered through the same grade.py call (verus alone, flake 3), all 84
still read verified/refuted, none moved; (4)
t/test_lower_verus_refusals.py and t/test_lower_verus_nested_trigger.py:
15 tests, all pass (`python3 -m unittest` from t/).

2026-09-15 (verus-sole, ROADMAP 16.2, t/COVERAGE-lifted-785.md's "Sole
blockers"). The five rows verus alone blocked
(dafny_exercises_..._exercisesquare_root__mroot1, formalmethods_..._ex1__
mult, metodos_formais_..._aula_2_ex1__mult, metodos_formais_..._
invariantes_multiplicador__mult, mfes_2021_..._8_sum__sum) are a
multiplication/square-root loop and a closed-form-sum loop, closed with
three targeted `nonlinear_arith` mechanisms, none an assume, none a
weakened clause: (1) `_verus_sole_calls_nonlinear_specfn` widens `loop()`'s
existing invariant-preservation bridge (`nl`) to catch an invariant like
`s == calcSum(i+1)` whose OWN operators are linear but whose CALLEE's
body is not (measured on the untouched mfes_2021 sum row: verus's own
message was "precondition not satisfied" on the recursive call, i.e.
invariant preservation); (2) a new decrease-inequality assert in the same
`if nl:` block, fired only when the loop's own `decreases` is nonlinear
(measured on the untouched mroot1 row: "could not prove termination",
2 verified/1 error before, 0 errors after -- probe_mroot.rs); (3)
`_verus_sole_post_loop_bridge`, called only when `stmts`'s "while" case
marks a loop `task_final` (the task's own last top-level statement) and
`_verus_sole_zero_forced_var` finds the exact shape `v >= 0` (invariant)
+ `v > 0` (guard) forcing a state variable to the literal 0 (measured on
the untouched mult rows: "postcondition not satisfied" on the task's own
`ensures`, after the loop call, never inside the helper). Mechanism (3)
was first tried unguarded (any `_has_nonlinear` ensures after any
`task_final` loop) and measured to REGRESS two of the 88 dafny_synthesis
verus-verified rows (task_id_267__sumOfSquaresOfFirstNOddNumbers,
task_id_8__squareElements: both already verify via plain SMT congruence,
a rename not an elimination, and wrapping their already-proving goal in
`nonlinear_arith` made it fail instead, "assertion failed", measured
directly) -- `_verus_sole_zero_forced_var`'s exact-match gate is the fix,
verified by relowering both rows clean afterward.

Measured, all four of this item's own regression bar: (1) `python3 -m
unittest t.test_lower_verus_refusals t.test_lower_verus_nested_trigger`
from the repo root: 15 tests, OK (1 skipped, unrelated to this item;
`test_committed_tasks_relower_unchanged` -- the 34-task byte-identity
check -- passes); (2) `python3 t/grade.py --tasks t/tasks --kernels
verus,dafny --flake 3 --jobs 8`: the 34-task table reads cell-for-cell
identical to t/AGREEMENT.md's dafny and verus columns (compared
programmatically); (3) the conformance suite restricted to verus alone
(conformance.build_manifest/run_items/grade, verus column only): 66
PASS / 0 FAIL, matching t/CONFORMANCE.md's verus column exactly; (4) all
88 dafny_synthesis rows of t/COVERAGE-lifted-785.md that read verus
verified/refuted, relowered through the identical grade.py call (verus +
dafny, flake 3): all 88 unchanged (compared programmatically, 0 moved) --
this is what caught, and this item's fix resolved, the two-row regression
above. The five target rows themselves: `python3 t/grade.py --tasks
<dir-of-the-5-json-records> --kernels verus,dafny --flake 3` reads FULL
AGREEMENT (verified/refuted in both columns, all five).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import harness                                   # noqa: E402
import interp                                    # noqa: E402
import names                                     # noqa: E402
from verifiers import verus as verus_backend     # noqa: E402

# DIVISION AND MODULO (2026-09-08, SPEC.md "Division and modulo (v1)").
# Measured on 0.2026.08.30.b432e82 with a six-fact probe on spec `int`
# (probe_div.rs): `assert(-7 / 2 == -4 && -7 % 2 == 1 && 7 / -2 == -3 &&
# 7 % -2 == 1 && -7 / -2 == 4 && -7 % -2 == 1)` verified with 0 errors, so
# Verus's native `/` and `%` on `int` ARE Euclidean, t's own convention:
# `div`/`mod` emit natively (BIN_OPS below), no kernel-terms redefinition
# needed. y == 0: a second probe (probe_div0.rs) shows `x / 0 == 0` and
# `x % 0 == 0` both FAIL to verify for symbolic x, so Verus's `/`/`%` are
# total in the type system (never a trap) but carry no known value at
# y == 0, the same "unspecified, not undefined-in-Rust's-sense" posture
# SMT-LIB gives division by zero. That is exactly what SPEC.md's
# definedness discipline needs: `defined()` below adds `y != 0` to a
# div/mod's obligation, the same shape as `at`'s bound, and every emission
# site asserts it before the value is used, so the y == 0 case is never
# actually reached by a proof this lowering emits; the operator's own
# totality is not relied on.
#
# The Euclidean defining law `x == (x div y) * y + (x mod y)` is native
# for the RANGE half (`0 <= x%y`, `x%y < y || x%y < -y`: probe_range.rs,
# 0 errors unaided) but NOT for the multiplicative half: Verus's default
# solver profile has nonlinear arithmetic off (see LOOPS in the module
# docstring), and `(x/y)*y` multiplies two non-literal terms, so
# probe_law.rs (`ensures x == (x/y)*y + (x%y)` alone) fails with
# "postcondition not satisfied". `_div_mod_law` below asserts that half
# explicitly via `by (nonlinear_arith) requires y != 0` (probe_law3.rs /
# probe_law4.rs, 0 errors; probe_law5.rs confirms the `requires` is a real
# obligation, not an assumption: drop the ambient `y != 0` and it reads
# "requires not satisfied"), emitted at every statement that introduces a
# div/mod term (`_assert_defined`), which is what makes `remainder`'s
# `ensures x == (x div y) * y + r` provable. `digit_sum` needed no such
# help: its recursive spec_fun never multiplies a div/mod result, so its
# loop-invariant preservation goes through on the native range facts and
# ordinary spec_fun unfolding alone.
BIN_OPS = {"==": "==", "!=": "!=", "<": "<", "<=": "<=", ">": ">", ">=": ">=",
           "+": "+", "-": "-", "*": "*", "implies": "==>",
           "div": "/", "mod": "%"}
NARY_OPS = {"and": "&&", "or": "||"}
TYPES = {"int": "int", "bool": "bool", "seq": "Seq<int>",
         # SPEC.md "Finite sets" (2026-09-27): vstd's own `Set<int>`, in proof
         # code as everything here is. Measured on this verus (vstd's
         # `Set::finite` is deprecated with the note "Every Set is always
         # finite"), so a t set needs no finiteness side condition; see
         # SET_PRELUDE below for the one lemma vstd's broadcast groups lack.
         "set": "Set<int>",
         # SPEC.md "Memory (v1)": a table is a total map from addresses
         "table": "spec_fn(int) -> int"}

# SPEC.md "Memory (v1)": the read and the write. A spec fn has no checked precondition in Verus, so `p != 0` is owed
# through `defined()`, where a divisor's `!= 0` is.
TABLE_PRELUDE = """pub open spec fn t_rd(f: spec_fn(int) -> int, p: int) -> int { f(p) }

pub open spec fn t_wr(f: spec_fn(int) -> int, p: int, v: int) -> spec_fn(int) -> int {
    |x: int| if x == p { v } else { t_rd(f, x) }
}
"""

# THE STRING LIBRARY (v1), 2026-09-11 (SPEC.md "The string library (v1)").
# Every member is total (SPEC.md's own word), so `defined()` needed no new
# case for any of the 17 ops below: the existing catch-all ("total
# operators: not neg len + - * == != < <= > >=, and pair, fst, snd")
# already computes exactly the right formula -- AND of the arguments'
# definedness, nothing more -- for a total op with no case of its own,
# string ops included, measured the same way `fst`/`snd` were found to
# need no case. Each member lowers to a `spec fn` named `t_str_<member>`
# (or `t_str_<member>_ws`/`_c` for split's two arities, per SPEC.md "two
# arities of one op") in `STRLIB_PRELUDE` below, a fixed block of Verus
# source emitted once into a task's own module (prepended to its
# `spec_blocks`) whenever `_uses_strlib` finds any of these 17 op names
# anywhere in the task (params/requires/ensures/spec_funs/body) -- unused
# members cost nothing (an unreferenced `spec fn` is neither an
# obligation nor a proof, measured probe2.rs: 17 defined, 1 called,
# verified counts only the reachable one). Every member is a *recursive
# or structural* function over `Seq<int>` (`Seq<Seq<int>>` for split's
# result and join's argument), each one built to mirror interp.py's own
# reference algorithm shape-for-shape (front-to-back prefix recursion for
# `count`/`find`/`replace`/`split(s,c)`, a two-sided trim for
# `strip`, elementwise `cons` for `lower`/`upper`, an `any`/`all`-style OR/
# AND recursion for the four predicates) rather than reproved from a
# different algorithm, so the termination metric (`decreases s.len()`,
# or `decreases n` for `tostr`'s digit peeling) is the same one that made
# interp.py's own loops terminate. `split(s)` (whitespace) carries an
# explicit accumulator parameter (`t_str_split_ws_acc`, `cur`, the "word
# being built") since a *pure* recursive function has no mutable local to
# fold into -- exactly interp.py's own `_str_split_ws`'s `cur`, turned
# into a second formal parameter instead of a rebound local.
#
# TWO TERMINATION RESIDUALS, measured on 0.2026.08.30.b432e82
# (probe2.rs): `t_str_find` and `t_str_replace`'s own recursive helpers
# (`_from`/`_ne`) each need an explicit `if t.len() == 0` FIRST case
# inside the recursive definition itself, even though every CALLER already
# routes the empty-pattern case elsewhere (`t_str_find` docstring below,
# `t_str_replace`'s own dispatch) -- a `spec fn` is checked for
# termination against its FULL domain, not against how its callers happen
# to use it, and without that branch Verus's automatic decreases checker
# could not derive `s.len() >= 1` in the recursive `else` arm (the
# `subrange(1, ...)`'s own `recommends` came back "not met", `could not
# prove termination`, on `t.len()` alone with no branch pinning it
# nonzero) -- `t_str_count`, built with that branch already first
# (SPEC.md's own `count(s, []) == len(s)+1` clause put it there for a
# semantic reason, not a termination one), never hit this. Once each
# helper carried its own explicit `t.len() == 0` arm, both verified
# (probe2.rs: 18/18, 0 errors) with no other change.
#
# LEMMAS: two of the three committed tasks' ensures need a proof beyond
# the definitions' own unfolding. `word_count`'s (`r == len(t2.split())`,
# `t2 := s[0..len(s)]`) needed none: `s.subrange(0, s.len())` and `s` are
# proved equal by the SAME `==`/`=~=` extensionality bridge the nested-seq
# wave already emits at every statement (`_assert_nested_eq`, generalized
# below to ANY seq-typed `==`, not only `Seq<Seq<int>>` -- see
# `_assert_seq_eq`'s own docstring), so `split(t2) == split(s)` follows
# from `t2 == s` by ordinary congruence, no lemma needed.
#
# `split_join`'s law, `[c].join(s.split(c)) == s`, is NOT free: it is an
# induction over `s.len()`, proved once as `t_lemma_split_join_law` (with
# two small helper lemmas, `t_lemma_split_c_nonempty` -- `split(s,c)`
# always yields at least one row -- and `t_lemma_join_cons` -- joining a
# brand-new row onto the FRONT of a nonempty rows sequence peels off
# exactly that row plus one separator, the shape `split(s,c)`'s own
# `s[0]==c` case produces) all three proved and measured standalone
# (probe3.rs: 7/7, 0 errors) before landing here. `_split_join_witnesses`
# below finds this law's own AST shape in a task's ensures (`join(split(S,
# C), seq![C]) == S`, either operand order, S/C read off the AST rather
# than assumed to be named `s`/`c` so the SAME detector fires on
# `split_join.json` and the fuzz family's `join_split_roundtrip` shape
# alike) and `emit()` calls the lemma once per distinct (S, C) pair found,
# as the first statement of the task's own proof fn body, so its `ensures`
# becomes an established fact for everything after.
#
# `count_vowels`'s own loop invariant (`r == count(s[0..i],[97]) + ... +
# count(s[0..i],[117])`) is the one member NOT closed by a general lemma
# here: it needs a fact relating `count(x ++ [y], [p])` to `count(x, [p])`
# (append one code point, single-character pattern) at every step of the
# loop, which requires reaching INTO the while-loop lowering's own
# recursive-helper body (the point right before its self-call) rather
# than the task's top-level proof fn `emit()` controls -- named here as
# the wave's own open residual (this docstring's dated note carries the
# measurement); the member `count` itself is landed and lowers/verifies
# standalone (probe2.rs), only the LOOP LEMMA for this one task's proof is
# open.
STRLIB_OPS = {"split", "join", "tostr", "count", "find", "strip", "lstrip",
              "rstrip", "replace", "lower", "upper", "isdigit", "isalpha",
              "isupper", "islower", "startswith", "endswith",
              # SPEC.md "The string library (v2)" (2026-10-06)
              "index", "rfind", "zfill", "center", "ljust", "rjust", "capitalize", "swapcase", "title",
              "isspace", "isalnum", "splitlines", "partition", "isint", "toint"}

ROTATE_PRELUDE = """\
proof fn t_lemma_rotate_left(l: Seq<int>, n: int)
    requires
        0 <= n,
        n < l.len(),
    ensures
        forall|i: int| #![trigger (l[(i + n) % (l.len() as int)])]
            0 <= i && i < (l.len() as int) ==>
            ((l.subrange(n, l.len() as int) + l.subrange(0, n))[i]
             == l[(i + n) % (l.len() as int)]),
{
    let r = l.subrange(n, l.len() as int) + l.subrange(0, n);
    assert forall|i: int| #![trigger (l[(i + n) % (l.len() as int)])]
        0 <= i && i < (l.len() as int) implies
        (r[i] == l[(i + n) % (l.len() as int)]) by {
        if i < (l.len() as int) - n {
            assert(r[i] == l[n + i]);
            assert((i + n) % (l.len() as int) == i + n) by (nonlinear_arith)
                requires
                    0 <= i,
                    i < (l.len() as int) - n,
                    n >= 0,
                    n < (l.len() as int),
            ;
        } else {
            assert(r[i] == l[i - ((l.len() as int) - n)]);
            assert((i + n) % (l.len() as int) == i - ((l.len() as int) - n))
                by (nonlinear_arith)
                requires
                    0 <= i,
                    i < (l.len() as int),
                    i >= (l.len() as int) - n,
                    n >= 0,
                    n < (l.len() as int),
            ;
        }
    };
}
"""

STRLIB_PRELUDE = """\
spec fn t_ws(c: int) -> bool {
    (9 <= c && c <= 13) || (28 <= c && c <= 32)
}
spec fn t_is_upper(c: int) -> bool { 65 <= c && c <= 90 }
spec fn t_is_lower(c: int) -> bool { 97 <= c && c <= 122 }

spec fn t_str_split_ws_acc(s: Seq<int>, cur: Seq<int>) -> Seq<Seq<int>>
    decreases s.len(),
{
    if s.len() == 0 {
        if cur.len() == 0 { Seq::<Seq<int>>::empty() } else { seq![cur] }
    } else if t_ws(s[0]) {
        if cur.len() == 0 {
            t_str_split_ws_acc(s.subrange(1, s.len() as int), Seq::<int>::empty())
        } else {
            seq![cur] + t_str_split_ws_acc(s.subrange(1, s.len() as int), Seq::<int>::empty())
        }
    } else {
        t_str_split_ws_acc(s.subrange(1, s.len() as int), cur + seq![s[0]])
    }
}
spec fn t_str_split_ws(s: Seq<int>) -> Seq<Seq<int>> { t_str_split_ws_acc(s, Seq::<int>::empty()) }

spec fn t_str_split_c(s: Seq<int>, c: int) -> Seq<Seq<int>>
    decreases s.len(),
{
    if s.len() == 0 { seq![Seq::<int>::empty()] }
    else if s[0] == c {
        seq![Seq::<int>::empty()] + t_str_split_c(s.subrange(1, s.len() as int), c)
    } else {
        let rest = t_str_split_c(s.subrange(1, s.len() as int), c);
        seq![seq![s[0]] + rest[0]] + rest.subrange(1, rest.len() as int)
    }
}

spec fn t_str_join(rows: Seq<Seq<int>>, sep: Seq<int>) -> Seq<int>
    decreases rows.len(),
{
    if rows.len() == 0 { Seq::<int>::empty() }
    else if rows.len() == 1 { rows[0] }
    else { rows[0] + sep + t_str_join(rows.subrange(1, rows.len() as int), sep) }
}

spec fn t_str_udigits(n: int) -> Seq<int>
    decreases n,
{
    if n <= 9 { seq![n + 48] }
    else { t_str_udigits(n / 10) + seq![n % 10 + 48] }
}
spec fn t_str_tostr(n: int) -> Seq<int> {
    if n < 0 { seq![45] + t_str_udigits(-n) } else { t_str_udigits(n) }
}

spec fn t_str_count(s: Seq<int>, t: Seq<int>) -> int
    decreases s.len(),
{
    if t.len() == 0 { s.len() as int + 1 }
    else if s.len() < t.len() { 0 }
    else if s.subrange(0, t.len() as int) == t {
        1 + t_str_count(s.subrange(t.len() as int, s.len() as int), t)
    } else {
        t_str_count(s.subrange(1, s.len() as int), t)
    }
}

spec fn t_str_find_from(s: Seq<int>, t: Seq<int>, base: int) -> int
    decreases s.len(),
{
    if t.len() == 0 { base }
    else if s.len() < t.len() { -1 }
    else if s.subrange(0, t.len() as int) == t { base }
    else { t_str_find_from(s.subrange(1, s.len() as int), t, base + 1) }
}
spec fn t_str_find(s: Seq<int>, t: Seq<int>) -> int { t_str_find_from(s, t, 0) }

spec fn t_str_lstrip(s: Seq<int>) -> Seq<int>
    decreases s.len(),
{
    if s.len() == 0 { s }
    else if t_ws(s[0]) { t_str_lstrip(s.subrange(1, s.len() as int)) }
    else { s }
}
spec fn t_str_rstrip(s: Seq<int>) -> Seq<int>
    decreases s.len(),
{
    if s.len() == 0 { s }
    else if t_ws(s[s.len() as int - 1]) { t_str_rstrip(s.subrange(0, s.len() as int - 1)) }
    else { s }
}
spec fn t_str_strip(s: Seq<int>) -> Seq<int> { t_str_rstrip(t_str_lstrip(s)) }

spec fn t_str_replace_ins(s: Seq<int>, u: Seq<int>) -> Seq<int>
    decreases s.len(),
{
    if s.len() == 0 { u }
    else { u + seq![s[0]] + t_str_replace_ins(s.subrange(1, s.len() as int), u) }
}
spec fn t_str_replace_ne(s: Seq<int>, t: Seq<int>, u: Seq<int>) -> Seq<int>
    decreases s.len(),
{
    if t.len() == 0 { s }
    else if s.len() < t.len() { s }
    else if s.subrange(0, t.len() as int) == t {
        u + t_str_replace_ne(s.subrange(t.len() as int, s.len() as int), t, u)
    } else {
        seq![s[0]] + t_str_replace_ne(s.subrange(1, s.len() as int), t, u)
    }
}
spec fn t_str_replace(s: Seq<int>, t: Seq<int>, u: Seq<int>) -> Seq<int> {
    if t.len() == 0 { t_str_replace_ins(s, u) } else { t_str_replace_ne(s, t, u) }
}

spec fn t_str_lower(s: Seq<int>) -> Seq<int>
    decreases s.len(),
{
    if s.len() == 0 { s }
    else { seq![if t_is_upper(s[0]) { s[0] + 32 } else { s[0] }] + t_str_lower(s.subrange(1, s.len() as int)) }
}
spec fn t_str_upper(s: Seq<int>) -> Seq<int>
    decreases s.len(),
{
    if s.len() == 0 { s }
    else { seq![if t_is_lower(s[0]) { s[0] - 32 } else { s[0] }] + t_str_upper(s.subrange(1, s.len() as int)) }
}

spec fn t_all_digit(s: Seq<int>) -> bool
    decreases s.len(),
{
    if s.len() == 0 { true }
    else { 48 <= s[0] && s[0] <= 57 && t_all_digit(s.subrange(1, s.len() as int)) }
}
spec fn t_str_isdigit(s: Seq<int>) -> bool { s.len() > 0 && t_all_digit(s) }

spec fn t_all_alpha(s: Seq<int>) -> bool
    decreases s.len(),
{
    if s.len() == 0 { true }
    else { (t_is_upper(s[0]) || t_is_lower(s[0])) && t_all_alpha(s.subrange(1, s.len() as int)) }
}
spec fn t_str_isalpha(s: Seq<int>) -> bool { s.len() > 0 && t_all_alpha(s) }

spec fn t_any_letter(s: Seq<int>) -> bool
    decreases s.len(),
{
    if s.len() == 0 { false }
    else { t_is_upper(s[0]) || t_is_lower(s[0]) || t_any_letter(s.subrange(1, s.len() as int)) }
}
spec fn t_any_lower(s: Seq<int>) -> bool
    decreases s.len(),
{
    if s.len() == 0 { false }
    else { t_is_lower(s[0]) || t_any_lower(s.subrange(1, s.len() as int)) }
}
spec fn t_any_upper(s: Seq<int>) -> bool
    decreases s.len(),
{
    if s.len() == 0 { false }
    else { t_is_upper(s[0]) || t_any_upper(s.subrange(1, s.len() as int)) }
}
spec fn t_str_isupper(s: Seq<int>) -> bool { t_any_letter(s) && !t_any_lower(s) }
spec fn t_str_islower(s: Seq<int>) -> bool { t_any_letter(s) && !t_any_upper(s) }

spec fn t_str_startswith(s: Seq<int>, t: Seq<int>) -> bool {
    t.len() <= s.len() && s.subrange(0, t.len() as int) == t
}
spec fn t_str_endswith(s: Seq<int>, t: Seq<int>) -> bool {
    t.len() <= s.len() && (t.len() == 0 || s.subrange(s.len() as int - t.len() as int, s.len() as int) == t)
}

proof fn t_lemma_split_c_nonempty(s: Seq<int>, c: int)
    ensures t_str_split_c(s, c).len() >= 1,
    decreases s.len(),
{
    if s.len() == 0 {
    } else if s[0] == c {
        t_lemma_split_c_nonempty(s.subrange(1, s.len() as int), c);
    } else {
        t_lemma_split_c_nonempty(s.subrange(1, s.len() as int), c);
    }
}

proof fn t_lemma_join_cons(x: Seq<int>, rows: Seq<Seq<int>>, sep: Seq<int>)
    requires rows.len() >= 1,
    ensures t_str_join(seq![x] + rows, sep) == x + sep + t_str_join(rows, sep),
{
    let rows2 = seq![x] + rows;
    assert(rows2.len() == rows.len() + 1);
    assert(rows2[0] == x);
    assert(rows2.subrange(1, rows2.len() as int) =~= rows);
    assert(t_str_join(rows2, sep) == rows2[0] + sep + t_str_join(rows2.subrange(1, rows2.len() as int), sep));
}

proof fn t_lemma_join_prepend(x: Seq<int>, rows: Seq<Seq<int>>, sep: Seq<int>)
    requires rows.len() >= 1,
    ensures
        t_str_join(seq![x + rows[0]] + rows.subrange(1, rows.len() as int), sep)
            == x + t_str_join(rows, sep),
{
    let rows2 = seq![x + rows[0]] + rows.subrange(1, rows.len() as int);
    assert(rows2.len() == rows.len());
    if rows.len() == 1 {
        assert(rows2 =~= seq![x + rows[0]]);
        assert(t_str_join(rows2, sep) == x + rows[0]);
        assert(t_str_join(rows, sep) == rows[0]);
    } else {
        assert(rows2[0] == x + rows[0]);
        assert(rows2.subrange(1, rows2.len() as int) =~= rows.subrange(1, rows.len() as int));
        assert(t_str_join(rows2, sep) == rows2[0] + sep + t_str_join(rows2.subrange(1, rows2.len() as int), sep));
        assert(t_str_join(rows, sep) == rows[0] + sep + t_str_join(rows.subrange(1, rows.len() as int), sep));
    }
}

proof fn t_lemma_split_join_law(s: Seq<int>, c: int)
    ensures t_str_join(t_str_split_c(s, c), seq![c]) == s,
    decreases s.len(),
{
    if s.len() == 0 {
        assert(t_str_split_c(s, c) =~= seq![Seq::<int>::empty()]);
        assert(t_str_join(t_str_split_c(s, c), seq![c]) == Seq::<int>::empty());
        assert(s =~= Seq::<int>::empty());
    } else if s[0] == c {
        let rest = s.subrange(1, s.len() as int);
        t_lemma_split_join_law(rest, c);
        t_lemma_split_c_nonempty(rest, c);
        let rest_rows = t_str_split_c(rest, c);
        assert(t_str_split_c(s, c) =~= seq![Seq::<int>::empty()] + rest_rows);
        t_lemma_join_cons(Seq::<int>::empty(), rest_rows, seq![c]);
        assert(t_str_join(seq![Seq::<int>::empty()] + rest_rows, seq![c])
               == Seq::<int>::empty() + seq![c] + t_str_join(rest_rows, seq![c]));
        assert(t_str_join(rest_rows, seq![c]) == rest);
        assert(s =~= seq![c] + rest);
    } else {
        let rest = s.subrange(1, s.len() as int);
        t_lemma_split_join_law(rest, c);
        t_lemma_split_c_nonempty(rest, c);
        let rest_rows = t_str_split_c(rest, c);
        assert(t_str_split_c(s, c) =~= seq![seq![s[0]] + rest_rows[0]] + rest_rows.subrange(1, rest_rows.len() as int));
        t_lemma_join_prepend(seq![s[0]], rest_rows, seq![c]);
        assert(t_str_join(t_str_split_c(s, c), seq![c]) == seq![s[0]] + t_str_join(rest_rows, seq![c]));
        assert(t_str_join(rest_rows, seq![c]) == rest);
        assert(s =~= seq![s[0]] + rest);
    }
}

proof fn t_lemma_count_nonneg(s: Seq<int>, t: Seq<int>)
    ensures t_str_count(s, t) >= 0,
    decreases s.len(),
{
    if t.len() == 0 {
    } else if s.len() < t.len() {
    } else if s.subrange(0, t.len() as int) == t {
        t_lemma_count_nonneg(s.subrange(t.len() as int, s.len() as int), t);
    } else {
        t_lemma_count_nonneg(s.subrange(1, s.len() as int), t);
    }
}

proof fn t_lemma_split_len_law(s: Seq<int>, c: int)
    ensures t_str_split_c(s, c).len() == t_str_count(s, seq![c]) + 1,
    decreases s.len(),
{
    let t = seq![c];
    if s.len() == 0 {
        assert(t_str_split_c(s, c) =~= seq![Seq::<int>::empty()]);
        assert(t_str_count(s, t) == 0);
    } else if s[0] == c {
        let rest = s.subrange(1, s.len() as int);
        t_lemma_split_len_law(rest, c);
        t_lemma_split_c_nonempty(rest, c);
        assert(t_str_split_c(s, c) =~= seq![Seq::<int>::empty()] + t_str_split_c(rest, c));
        assert(t_str_split_c(s, c).len() == 1 + t_str_split_c(rest, c).len());
        assert(s.subrange(0, t.len() as int) =~= t);
        assert(t_str_count(s, t) == 1 + t_str_count(rest, t));
    } else {
        let rest = s.subrange(1, s.len() as int);
        t_lemma_split_len_law(rest, c);
        t_lemma_split_c_nonempty(rest, c);
        let rest_rows = t_str_split_c(rest, c);
        assert(t_str_split_c(s, c) =~= seq![seq![s[0]] + rest_rows[0]] + rest_rows.subrange(1, rest_rows.len() as int));
        assert(t_str_split_c(s, c).len() == rest_rows.len());
        assert(s.subrange(0, t.len() as int)[0] == s[0]);
        assert(t[0] == c);
        assert(t_str_count(s, t) == t_str_count(rest, t));
    }
}

// SPEC.md "The string library (v2)" (2026-10-06): the second wave as total spec fns, Python's methods transcribed
spec fn t_upc(c: int) -> int { if t_is_lower(c) { c - 32 } else { c } }
spec fn t_lowc(c: int) -> int { if t_is_upper(c) { c + 32 } else { c } }
spec fn t_swapc(c: int) -> int { if t_is_upper(c) { c + 32 } else if t_is_lower(c) { c - 32 } else { c } }
spec fn t_is_letter(c: int) -> bool { t_is_upper(c) || t_is_lower(c) }
spec fn t_str_lstripc(s: Seq<int>, t: Seq<int>) -> Seq<int>
    decreases s.len(),
{
    if s.len() == 0 { s } else if t.contains(s[0]) { t_str_lstripc(s.subrange(1, s.len() as int), t) } else { s }
}
spec fn t_str_rstripc(s: Seq<int>, t: Seq<int>) -> Seq<int>
    decreases s.len(),
{
    if s.len() == 0 { s } else if t.contains(s[s.len() - 1]) { t_str_rstripc(s.subrange(0, s.len() - 1), t) } else { s }
}
spec fn t_str_stripc(s: Seq<int>, t: Seq<int>) -> Seq<int> { t_str_rstripc(t_str_lstripc(s, t), t) }
spec fn t_str_split_str(s: Seq<int>, t: Seq<int>) -> Seq<Seq<int>>
    decreases s.len(),
{
    if t.len() == 0 || s.len() < t.len() { seq![s] }
    else if s.subrange(0, t.len() as int) == t { seq![Seq::<int>::empty()] + t_str_split_str(s.subrange(t.len() as int, s.len() as int), t) }
    else { let r = t_str_split_str(s.subrange(1, s.len() as int), t); seq![seq![s[0]] + r[0]] + r.subrange(1, r.len() as int) }
}
spec fn t_str_rfind_from(s: Seq<int>, t: Seq<int>, i: int) -> int
    decreases (if i < 0 { 0 } else { i + 1 }),
{
    if i < 0 { -1 }
    else if i + t.len() <= s.len() && s.subrange(i, i + t.len() as int) == t { i }
    else { t_str_rfind_from(s, t, i - 1) }
}
spec fn t_str_rfind(s: Seq<int>, t: Seq<int>) -> int {
    if t.len() > s.len() { -1 } else { t_str_rfind_from(s, t, s.len() - t.len()) }
}
spec fn t_str_index(s: Seq<int>, t: Seq<int>) -> int { t_str_find(s, t) }
spec fn t_str_zfill(s: Seq<int>, w: int) -> Seq<int> {
    if s.len() >= w { s }
    else if s.len() > 0 && (s[0] == 43 || s[0] == 45) { seq![s[0]] + Seq::new((w - s.len()) as nat, |i: int| 48) + s.subrange(1, s.len() as int) }
    else { Seq::new((w - s.len()) as nat, |i: int| 48) + s }
}
spec fn t_str_ljust(s: Seq<int>, w: int, f: int) -> Seq<int> {
    if s.len() >= w { s } else { s + Seq::new((w - s.len()) as nat, |i: int| f) }
}
spec fn t_str_rjust(s: Seq<int>, w: int, f: int) -> Seq<int> {
    if s.len() >= w { s } else { Seq::new((w - s.len()) as nat, |i: int| f) + s }
}
spec fn t_str_center(s: Seq<int>, w: int, f: int) -> Seq<int> {
    if s.len() >= w { s } else {
        let marg = w - s.len();
        let left = marg / 2 + (if marg % 2 == 1 && w % 2 == 1 { 1int } else { 0int });
        Seq::new(left as nat, |i: int| f) + s + Seq::new((marg - left) as nat, |i: int| f)
    }
}
spec fn t_str_capitalize(s: Seq<int>) -> Seq<int> {
    if s.len() == 0 { s } else { seq![t_upc(s[0])] + t_str_lower(s.subrange(1, s.len() as int)) }
}
spec fn t_str_swapcase(s: Seq<int>) -> Seq<int> { Seq::new(s.len(), |i: int| t_swapc(s[i])) }
spec fn t_str_title_from(s: Seq<int>, prev: bool) -> Seq<int>
    decreases s.len(),
{
    if s.len() == 0 { s } else { seq![if prev { t_lowc(s[0]) } else { t_upc(s[0]) }] + t_str_title_from(s.subrange(1, s.len() as int), t_is_letter(s[0])) }
}
spec fn t_str_title(s: Seq<int>) -> Seq<int> { t_str_title_from(s, false) }
spec fn t_str_isspace(s: Seq<int>) -> bool { s.len() > 0 && forall|i: int| 0 <= i < s.len() ==> t_ws(s[i]) }
spec fn t_str_isalnum(s: Seq<int>) -> bool { s.len() > 0 && forall|i: int| 0 <= i < s.len() ==> t_is_letter(s[i]) || (48 <= s[i] && s[i] <= 57) }
spec fn t_is_linebreak(c: int) -> bool { c == 10 || c == 13 || c == 11 || c == 12 || c == 28 || c == 29 || c == 30 || c == 133 || c == 8232 || c == 8233 }
spec fn t_str_splitlines(s: Seq<int>) -> Seq<Seq<int>>
    decreases s.len(),
{
    if s.len() == 0 { Seq::empty() }
    else if s[0] == 13 && s.len() > 1 && s[1] == 10 { seq![Seq::<int>::empty()] + t_str_splitlines(s.subrange(2, s.len() as int)) }
    else if t_is_linebreak(s[0]) { seq![Seq::<int>::empty()] + t_str_splitlines(s.subrange(1, s.len() as int)) }
    else { let r = t_str_splitlines(s.subrange(1, s.len() as int)); if r.len() == 0 { seq![seq![s[0]]] } else { seq![seq![s[0]] + r[0]] + r.subrange(1, r.len() as int) } }
}
spec fn t_str_partition(s: Seq<int>, t: Seq<int>) -> (Seq<int>, Seq<int>, Seq<int>) {
    let i = t_str_find(s, t);
    if i < 0 || i + t.len() > s.len() { (s, Seq::<int>::empty(), Seq::<int>::empty()) } else { (s.subrange(0, i), t, s.subrange(i + t.len() as int, s.len() as int)) }
}
spec fn t_str_isint(s: Seq<int>) -> bool {
    s.len() > 0 && (if s[0] == 43 || s[0] == 45 { s.len() > 1 && t_all_digit(s.subrange(1, s.len() as int)) } else { t_all_digit(s) })
}
spec fn t_digits_acc(d: Seq<int>, acc: int) -> int
    decreases d.len(),
{
    if d.len() == 0 { acc } else { t_digits_acc(d.subrange(1, d.len() as int), acc * 10 + (d[0] - 48)) }
}
spec fn t_str_toint(s: Seq<int>) -> int {
    if s.len() == 0 { 0 } else if s[0] == 45 { -t_digits_acc(s.subrange(1, s.len() as int), 0) } else if s[0] == 43 { t_digits_acc(s.subrange(1, s.len() as int), 0) } else { t_digits_acc(s, 0) }
}
proof fn t_lemma_lstripc_len(s: Seq<int>, t: Seq<int>)
    ensures t_str_lstripc(s, t).len() <= s.len(), s.len() > 0 && t.contains(s[0]) ==> t_str_lstripc(s, t).len() <= s.len() - 1,
        s.len() > 0 && t.len() == 1 && s[0] == t[0] ==> t_str_lstripc(s, t).len() <= s.len() - 1,
    decreases s.len(),
{
    if s.len() > 0 && t.len() == 1 && s[0] == t[0] { assert(t.contains(s[0])) by { assert(t[0] == s[0]); } }
    if s.len() > 0 && t.contains(s[0]) { t_lemma_lstripc_len(s.subrange(1, s.len() as int), t); }
}
proof fn t_lemma_rstripc_len(s: Seq<int>, t: Seq<int>)
    ensures t_str_rstripc(s, t).len() <= s.len(),
    decreases s.len(),
{ if s.len() > 0 && t.contains(s[s.len() - 1]) { t_lemma_rstripc_len(s.subrange(0, s.len() - 1), t); } }
proof fn t_lemma_stripc_len(s: Seq<int>, t: Seq<int>)
    ensures t_str_stripc(s, t).len() <= s.len(), s.len() > 0 && t.contains(s[0]) ==> t_str_stripc(s, t).len() <= s.len() - 1,
        s.len() > 0 && t.len() == 1 && s[0] == t[0] ==> t_str_stripc(s, t).len() <= s.len() - 1,
{ t_lemma_lstripc_len(s, t); t_lemma_rstripc_len(t_str_lstripc(s, t), t); }
proof fn t_lemma_ljust(s: Seq<int>, w: int, f: int)
    ensures t_str_ljust(s, w, f).len() == (if s.len() >= w { s.len() as int } else { w }),
        forall|i: int| 0 <= i < s.len() ==> #[trigger] t_str_ljust(s, w, f)[i] == s[i],
        forall|i: int| s.len() <= i < t_str_ljust(s, w, f).len() ==> #[trigger] t_str_ljust(s, w, f)[i] == f,
{ }
proof fn t_lemma_rfind_from_bounds(s: Seq<int>, t: Seq<int>, i: int)
    requires -1 <= i, i + t.len() <= s.len(),
    ensures -1 <= t_str_rfind_from(s, t, i) <= i,
    decreases (if i < 0 { 0 } else { i + 1 }),
{ if i >= 0 && !(s.subrange(i, i + t.len() as int) == t) { t_lemma_rfind_from_bounds(s, t, i - 1); } }
proof fn t_lemma_rfind_bounds(s: Seq<int>, t: Seq<int>)
    ensures -1 <= t_str_rfind(s, t) <= s.len(), t_str_rfind(s, t) >= 0 ==> t_str_rfind(s, t) + t.len() <= s.len(),
        t.len() == 0 ==> t_str_rfind(s, t) == s.len(),
{
    if t.len() <= s.len() {
        t_lemma_rfind_from_bounds(s, t, s.len() - t.len());
        if t.len() == 0 { assert(s.subrange(s.len() as int, s.len() as int) =~= t); }
    }
}
"""


def _full_slice_copy_var(init: dict) -> str | None:
    """True (returning the base var's name) iff `init` is the "full-length
    slice standing in for a copy" shape SPEC.md's own `word_count` note
    names (`t2 := s[0..len(s)]`) -- `f_v1strlib`'s own docstring shows the
    SAME shape recurring across most of the family (word_count, split_row,
    count_pattern, strip_len, case_map), always a decoy local equal to a
    param by construction. Plain `==` between two `Seq<int>` values is not
    extensional in Verus any more than `Seq<Seq<int>>`'s already was (the
    nested-seq wave's own finding, `_assert_nested_eq`'s docstring): a
    string-lib call on `t2` needs `t2 == s` established via `=~=` before a
    downstream `split(t2) == split(s)` fact follows by congruence, exactly
    the bridge this function's caller (`stmts`'s "var" case) emits."""
    if init.get("op") != "slice":
        return None
    s, a, b = init["args"]
    if "var" not in s or a != {"int": 0}:
        return None
    if b.get("op") != "len" or b.get("args") != [s]:
        return None
    return s["var"]


def _locals_map(task: dict) -> dict:
    """name -> init Expr for every body-local `var` declaration in the
    task (through `if`/`while` nesting), one shallow pass -- what
    `_inline_vars` below substitutes so a lemma-witness search sees
    `join(split(s, c), ...)` even when the task's own body names the
    `split(s, c)` result through a local (`f_v1strlib`'s own
    `join_split_roundtrip`/`split_row` shapes: `rows := s.split(c)` then
    `r := [c].join(rows)`, never spelled inline)."""
    m: dict = {}

    def walk(body: list) -> None:
        for s in body:
            if "var" in s:
                v = s["var"]
                m[v["name"]] = v["init"]
            elif "if" in s:
                walk(s["if"]["then"])
                walk(s["if"].get("else", []))
            elif "while" in s:
                walk(s["while"]["body"])

    walk(task.get("body", []))
    return m


def _inline_vars(node, m: dict, depth: int = 3):
    """Returns a COPY of `node` with every leaf `{"var": NAME}` Expr (NAME
    a key of `m`) replaced by `m[NAME]`, up to `depth` substitutions deep
    (a body-local never refers to itself, so this always terminates; depth
    only bounds how many LEVELS of local-aliases-a-local this unwinds,
    generously past anything the fuzz family or the three committed tasks
    nest). A statement-position `{"var": {...}}` (a `var` DECLARATION, not
    a read) is untouched: its value is a dict, never a str, so the
    `isinstance` guard below only ever fires on the Expr form."""
    if depth <= 0:
        return node
    if isinstance(node, dict):
        v = node.get("var")
        if isinstance(v, str) and set(node.keys()) == {"var"} and v in m:
            return _inline_vars(m[v], m, depth - 1)
        return {k: _inline_vars(x, m, depth) for k, x in node.items()}
    if isinstance(node, list):
        return [_inline_vars(x, m, depth) for x in node]
    return node


def _op_terms(node, opname: str, arity: int, out: list) -> None:
    """Collects, into `out`, every `(args...)` of every node `{"op":
    opname, "args": [...]}` (with exactly `arity` args) found anywhere in
    `node` -- the same generic walk `_join_split_terms` already uses,
    parameterized on which op. Used for `count`/`split` witness-finding
    below: a task's own ensures/body is the only source of truth for
    which lemma instantiations a proof might need, so this reads the AST
    rather than guessing from the op name alone."""
    if isinstance(node, dict):
        if node.get("op") == opname and len(node.get("args", [])) == arity:
            out.append(tuple(node["args"]))
        for v in node.values():
            _op_terms(v, opname, arity, out)
    elif isinstance(node, list):
        for v in node:
            _op_terms(v, opname, arity, out)


def _param_restricted_witnesses(task: dict, opname: str, arity: int
                                 ) -> list[tuple[dict, ...]]:
    """`_op_terms` over the task's own `ensures` (the only place a lemma
    fact needs to be AVAILABLE, since that is what the proof fn's own
    postcondition must discharge), restricted to instantiations built
    from params alone (`_only_params`, same reasoning as
    `_split_join_witnesses`'s own docstring) so the lemma call `emit()`
    prepends is a legal first statement, deduplicated in ensures order."""
    pnames = {p["name"] for p in task.get("params", [])}
    lmap = _locals_map(task)
    inlined_ensures = _inline_vars(task.get("ensures", []), lmap)
    inlined_body = _inline_vars(task.get("body", []), lmap)
    found: list = []
    _op_terms(inlined_ensures, opname, arity, found)
    _op_terms(inlined_body, opname, arity, found)
    out: list[tuple[dict, ...]] = []
    seen: set = set()
    for args in found:
        if not all(_only_params(a, pnames) for a in args):
            continue
        key = tuple(repr(a) for a in args)
        if key in seen:
            continue
        seen.add(key)
        out.append(args)
    return out


def _uses_strlib(node) -> bool:
    """True iff `node` (a task dict, or any Expr/stmt/body sub-structure)
    mentions one of the 17 string-library op names anywhere -- params,
    requires, ensures, spec_funs, or body alike, found by one generic walk
    rather than per-field cases (the same shape `_body_calls` already
    uses for a single name). Costs nothing on the 23 previously committed
    non-string tasks (measured: none of their op names collide with
    `STRLIB_OPS`, so this returns False on all of them, unchanged
    output -- the byte-identity regression check in this file's own
    docstring)."""
    if isinstance(node, dict):
        if node.get("op") in STRLIB_OPS:
            return True
        return any(_uses_strlib(v) for v in node.values())
    if isinstance(node, list):
        return any(_uses_strlib(v) for v in node)
    return False


def _uses_maps(node) -> bool:
    """True iff `node` holds a map display, keys or remove (SPEC.md "Maps (v1)", 2026-10-06): a ground formula over
    a map is closed by the SMT arm of the certificate, as a set's is, since verus's interpreter does not evaluate
    vstd's Map."""
    if isinstance(node, dict):
        if node.get("op") in ("mapdisp", "keys", "remove"):
            return True
        return any(_uses_maps(v) for v in node.values())
    if isinstance(node, list):
        return any(_uses_maps(v) for v in node)
    return False


def _uses_sets(node) -> bool:
    """True iff `node` mentions the set type or one of its six operations
    anywhere (SPEC.md "Finite sets", 2026-09-27), by the same generic walk
    `_uses_strlib` makes; a task without sets is byte-identical to before."""
    if isinstance(node, dict):
        if node.get("op") in _SET_OPS or node.get("type") == "set":
            return True
        return any(_uses_sets(v) for v in node.values())
    if isinstance(node, list):
        return any(_uses_sets(v) for v in node)
    return node == "set"


_SET_OPS = {"set", "in", "card", "union", "inter", "diff"}

# SPEC.md "Finite sets" (2026-09-27). vstd's broadcast groups
# (`vstd::set::group_set_lemmas`, `vstd::set_lib::group_set_lib_default`,
# `vstd::set_lib::group_set_properties`) carry the cardinality laws of
# insert, remove, union with intersection (inclusion-exclusion) and
# difference; measured on this verus, they close `|a + b| + |a * b| == |a|
# + |b|`, `|{x, x, 1}|` in [1, 2] and `|a - b| + |a * b| == |a|` unaided.
# What they lack is the bridge from an EMPTY difference to inclusion (`a
# - b == {}` iff a is a subset of b), which is how t states set equality
# without a subset operator (`card(diff(a, b)) == 0`); `t_set_diff_empty_
# subset` states it, proved from `lemma_len0_is_empty` and extensionality,
# in its own module because a module-level `broadcast use` may not name a
# lemma of the same module ("cyclic self-reference", measured). The main
# block's single `broadcast use` (verus allows one per module) brings the
# three vstd groups and this lemma into scope only when the task uses
# sets, so every set-free task's output is byte-identical to before.
SET_PRELUDE_MODULE = """mod t_setlib {
    use vstd::prelude::*;
    verus! {
    broadcast use vstd::set::group_set_lemmas, vstd::set_lib::group_set_lib_default, vstd::set_lib::group_set_properties;
    pub broadcast proof fn t_set_diff_empty_subset(a: Set<int>, b: Set<int>)
        ensures (#[trigger] a.difference(b).len() == 0) <==> a.subset_of(b),
    {
        if a.difference(b).len() == 0 {
            a.difference(b).lemma_len0_is_empty();
            assert forall|x: int| a.contains(x) implies b.contains(x) by {
                if !b.contains(x) { assert(a.difference(b).contains(x)); }
            }
        } else {
            if a.subset_of(b) {
                assert(a.difference(b) =~= Set::<int>::empty());
            }
        }
    }
    } // verus!
}

"""
SET_BROADCAST_USE = ("broadcast use vstd::set::group_set_lemmas, "
                     "vstd::set_lib::group_set_lib_default, "
                     "vstd::set_lib::group_set_properties, "
                     "crate::t_setlib::t_set_diff_empty_subset;\n\n")


def _is_ground(e) -> bool:
    """True iff `e` (an Expr, or any nested part of one) contains no `var`
    reference anywhere -- a closed term over literals and operators alone.
    Used to gate `_strlib_ground_bridge` below: substituting a task's
    return name with its own closed-form value (`_sym`'s result over an
    env with no params bound) turns a probe's `ensures` into a term
    `compute_only` can actually decide, but only when every leaf is a
    literal, never when a param or loop-local escaped the substitution
    (a task with params, or a body `_sym` could not close, never reaches
    this predicate as True, so the bridge never fires there)."""
    if isinstance(e, dict):
        if "var" in e:
            return False
        return all(_is_ground(v) for v in e.values())
    if isinstance(e, list):
        return all(_is_ground(v) for v in e)
    return True


def _ro_defining_facts(ro: list[str], local_inits: dict[str, dict],
                        assigned_anywhere: set[str] | None = None) -> list[dict]:
    """2026-09-11 (ROADMAP 16.2, see `loop()`'s own note at the call
    site). For every name in `ro` (a loop helper's read-only parameters)
    that is a body-local `var` rather than a task param, and whose OWN
    initializer mentions only other names also in `ro` (so it is truly a
    fact about read-only state, never a stale reference to something the
    loop itself reassigns), returns the Expr `name == init`. `ro` always
    contains a local's initializer's own dependencies before the local
    itself in `scope`'s iteration order (a `var` cannot reference a name
    not yet declared), so this needs no fixpoint/ordering care -- one
    pass over `ro` suffices.

    2026-09-18: read-only FOR THIS LOOP is not the same as never reassigned.
    An inner loop does not touch the outer loop's counter, so `i` arrived in
    `ro` and its initializer's fact `i == 0` went into the inner helper's
    `requires`, which is false on every outer iteration after the first:
    Verus reported "precondition not satisfied" and run_par read the cell as
    MALFORMED (measured on a hand-written nested-loop task, has_duplicate,
    which Dafny verifies with its twin refuted). `assigned_anywhere` is every
    name assigned anywhere in the task's body, and a name in it gets no
    defining fact, however read-only this one loop is. The eight cells the
    facts were introduced for are unaffected: their names are computed once
    and never reassigned."""
    facts = []
    ro_set = set(ro)
    stale = assigned_anywhere or set()
    for n in ro:
        init = local_inits.get(n)
        if init is not None and n not in stale and _only_params(init, ro_set):
            facts.append({"op": "==", "args": [{"var": n}, init]})
    return facts


def _only_params(e: dict, pnames: set) -> bool:
    """True iff every leaf of e is a `var` naming one of the task's own
    params -- the condition under which a subexpression can be hoisted,
    unchanged, to the very first statement of the task's own proof fn
    body (before any body-local exists to make it mean something
    different)."""
    if "var" in e:
        return e["var"] in pnames
    if "int" in e or "bool" in e:
        return True
    if "op" in e:
        return all(_only_params(a, pnames) for a in e.get("args", []))
    return False


def _join_split_terms(node, out: list) -> None:
    """Collects, into `out`, every `join(split(S, C), seq![C2])` (C2 == C)
    subexpression found anywhere in `node` -- both `ensures` (the law
    stated directly, `split_join.json`'s own shape) and the `body` (a
    local computed by the SAME law and returned under a bare `r == s`
    ensures, the fuzz family's `join_split_roundtrip` shape, `f_v1strlib`'s
    own docstring) -- one generic walk rather than two separate cases,
    the same technique `_uses_strlib` already uses."""
    if isinstance(node, dict):
        if node.get("op") == "join":
            jrows, jsep = node.get("args", [None, None])
            if (isinstance(jrows, dict) and jrows.get("op") == "split"
                    and len(jrows.get("args", [])) == 2):
                s_e, c_e = jrows["args"]
                if (isinstance(jsep, dict) and jsep.get("op") == "seq"
                        and jsep.get("args") == [c_e]):
                    out.append((s_e, c_e))
        for v in node.values():
            _join_split_terms(v, out)
    elif isinstance(node, list):
        for v in node:
            _join_split_terms(v, out)


def _split_join_witnesses(task: dict) -> list[tuple[dict, dict]]:
    """SPEC.md "The string library (v1)" split-join law, `[c].join(s.split(
    c)) == s`: every DISTINCT `(S, C)` pair `_join_split_terms` finds
    anywhere in the task (`ensures` or `body` alike), restricted to pairs
    where both S and C are built from the task's own params only
    (`_only_params`) -- so the lemma call `emit()` prepends is always a
    legal FIRST statement, evaluated before any body-local shadows a
    name it mentions. Both committed shapes need no lemma they do not
    get: `split_join.json` states the law directly in `ensures`;
    `join_split_roundtrip` states only `r == s` in `ensures` and computes
    the law's own LHS in a body-local -- this function finds the SAME
    (s, c) pair either way, from the AST shape alone, not from where in
    the task it appears."""
    pnames = {p["name"] for p in task.get("params", [])}
    lmap = _locals_map(task)
    found: list = []
    _join_split_terms(_inline_vars(task.get("ensures", []), lmap), found)
    _join_split_terms(_inline_vars(task.get("body", []), lmap), found)
    out: list[tuple[dict, dict]] = []
    seen: set = set()
    for s_e, c_e in found:
        if not (_only_params(s_e, pnames) and _only_params(c_e, pnames)):
            continue
        key = (repr(s_e), repr(c_e))
        if key in seen:
            continue
        seen.add(key)
        out.append((s_e, c_e))
    return out


def _rotate_terms(node, rname: str, out: list) -> None:
    """ROTATE-LEFT INDEXING LAW (2026-09-11, ROADMAP 16.2, splitAndAppend).
    Collects every `(L, N)` pair for which `node` states, anywhere, the
    shape `forall|i| 0 <= i < len(L) ==> RNAME[i] == L[(i + N) % len(L)]`
    -- the standard "rotate a sequence left by N" indexing law, true of
    ANY seq L and int N with `0 <= N < len(L)` regardless of how RNAME
    was built (`l.subrange(n, l.len()) + l.subrange(0, n)` is the one
    concrete shape measured, splitAndAppend's own body, but the law
    itself only mentions L, N and the bound variable, so nothing here
    inspects the body at all -- same separation of concerns
    `_join_split_terms` already keeps between finding the LAW and finding
    what makes it hold). Both occurrences of `L` (the forall's own `hi`
    and the index expression's own divisor) and both occurrences of `L`'s
    `.len()` must be the SAME subexpression (`repr`-equal): a forall
    whose hi and mod-divisor disagree is not this law and is left alone
    (never raises, just contributes nothing, same policy `_join_split_
    terms` follows for a lookalike op it does not recognize)."""
    if isinstance(node, dict):
        q = node.get("forall")
        if isinstance(q, dict):
            body = q.get("body", {})
            if (body.get("op") == "==" and len(body.get("args", [])) == 2):
                lhs, rhs = body["args"]
                if (lhs.get("op") == "at" and lhs.get("args", [None])[0]
                        == {"var": rname}
                        and rhs.get("op") == "at"
                        and len(rhs.get("args", [])) == 2):
                    l_e, idx = rhs["args"]
                    hi = q.get("hi", {})
                    if (q.get("lo") == {"int": 0}
                            and hi.get("op") == "len"
                            and hi.get("args") == [l_e]
                            and idx.get("op") == "mod"
                            and len(idx.get("args", [])) == 2):
                        sum_e, div_e = idx["args"]
                        if (div_e.get("op") == "len"
                                and div_e.get("args") == [l_e]
                                and sum_e.get("op") == "+"
                                and len(sum_e.get("args", [])) == 2
                                and sum_e["args"][0] == {"var": q.get("var")}):
                            out.append((l_e, sum_e["args"][1]))
        for v in node.values():
            _rotate_terms(v, rname, out)
    elif isinstance(node, list):
        for v in node:
            _rotate_terms(v, rname, out)


def _rotate_witnesses(task: dict) -> list[tuple[dict, dict]]:
    """`_rotate_terms` over the task's own `ensures`, restricted to (L, N)
    built from params alone, same reasoning and same dedup discipline as
    `_split_join_witnesses` (whose docstring this mirrors)."""
    pnames = {p["name"] for p in task.get("params", [])}
    rname = task["returns"][0]["name"]
    found: list = []
    _rotate_terms(task.get("ensures", []), rname, found)
    out: list[tuple[dict, dict]] = []
    seen: set = set()
    for l_e, n_e in found:
        if not (_only_params(l_e, pnames) and _only_params(n_e, pnames)):
            continue
        key = (repr(l_e), repr(n_e))
        if key in seen:
            continue
        seen.add(key)
        out.append((l_e, n_e))
    return out


def _vty(ty) -> str:
    """The Verus type for a t type: TYPES[ty] for a base type name, or
    (SPEC.md "Pairs", 2026-09-10) the Rust tuple `(V1, V2)` for
    {"pair": [T1, T2]} -- Verus tuples are ordinary Rust tuples in both
    exec and spec/proof code (measured, probe_pair_basic.rs: a proof fn
    taking and returning `(int, int)`, `.0`/`.1` projections in its own
    `ensures`, 0 errors), so a pair type declares NO new Verus type the
    way SPARK needs a per-pair-type record or Lean needs `Int x Int`. T1
    and T2 are always base types (SPEC.md: no pair of pairs), so this
    recurses at most one level; or (SPEC.md "Nested sequences",
    2026-09-10) `Seq<Seq<int>>` for {"seq": "seq"} -- Verus's Seq is
    generic over its element type in both exec and spec/proof code, so a
    nested-seq type likewise declares nothing new, just one more `Seq<>`
    wrapped around the elementary one (measured, probe_nested_ops.rs: a
    proof fn over Seq<Seq<int>> params/locals, 0 errors). Two dict shapes
    reach here now, so the key decides which recursion applies rather
    than assuming "pair" the way this function used to (an unguarded
    `ty["pair"]` on {"seq": "seq"} raised a bare KeyError, measured
    2026-09-10 on the first swap_rows attempt, before this fix)."""
    if isinstance(ty, dict):
        if "seq" in ty:
            return f"Seq<{_vty(ty['seq'])}>"
        if "datatype" in ty:
            # SPEC.md "Datatypes (v1)": the declared enum name, an
            # ordinary Rust type in spec/proof code exactly as a pair's
            # tuple type is (measured, color.rs above: a proof fn taking
            # and returning it, `==` and `match` in its own ensures/body,
            # 0 errors with `#[derive(PartialEq, Eq)]` alone).
            return ty["datatype"]
        if "set" in ty:
            # SPEC.md "Compositional types (v1)" (2026-10-06): vstd's Set is generic over its element type.
            return f"Set<{_vty(ty['set'])}>"
        if "map" in ty:
            return f"Map<{_vty(ty['map'][0])}, {_vty(ty['map'][1])}>"   # SPEC.md "Maps (v1)" (2026-10-06)
        if "tuple" in ty:
            # a Rust tuple of any arity, each component this same function's rendering (a pair of pairs too)
            return "(%s)" % ", ".join(_vty(c) for c in ty["tuple"])
        t1, t2 = ty["pair"]
        return f"({_vty(t1)}, {_vty(t2)})"
    return TYPES[ty]


_SCOPE: dict = {}        # name -> t type of every param, return and local of the task being lowered (SPEC.md "Maps
                         # (v1)", 2026-10-06): `expr` and `defined` read an operand's type here where the kernel's
                         # text differs by it (a map's insert, dom().contains, and the membership `at` owes)
_SCOPE_FUNS: dict = {}
_SCOPE_DTYPES: dict = {}   # datatype name -> its declaration, for `e.f`'s definedness (SPEC.md "Datatypes (v2): fields")
# Rust's and vstd's preludes declare these, so `use D::*;` on a local enum of the same name is ambiguous (rustc E0659,
# measured 2026-10-07 on `datatype Option`); for them the import is qualified `self::`, which resolves to the local enum
_VERUS_PRELUDE_TYPES = frozenset({
    "Option", "Result", "Vec", "String", "Box", "Iterator", "IntoIterator", "Default", "Clone", "Copy", "Eq",
    "PartialEq", "Ord", "PartialOrd", "Fn", "FnMut", "FnOnce", "Drop", "Send", "Sync", "Sized", "From", "Into",
    "ToString", "ToOwned", "AsRef", "AsMut", "Ghost", "Tracked"})
# the vstd types this file's own lowering names (Seq<int>, Set<int>, Map<..>): a t datatype of the same name would
# shadow them, so it is refused by name
_VERUS_OWN_TYPES = frozenset({"Seq", "Set", "Map", "Multiset"})


def _ty_of(e):
    """The static t type of `e` under `_SCOPE`, or None."""
    try:
        import check_wf
        t, errs = check_wf.expression_type(e, dict(_SCOPE), functions=_SCOPE_FUNS)
        return None if errs else t
    except Exception:                                       # noqa: BLE001
        return None


def _is_map_ty(t) -> bool:
    return isinstance(t, dict) and set(t) == {"map"}


_SUFFIX_INT = False   # v1 only: literals as `(7int)` so ite branches infer
_EMPTIES: dict = {}   # id(empty display) -> its t type, from tshape.empty_display_types, filled by lower()
                      # (measured: bare `1` in an ite arm is E0283); v0
                      # output stays byte-identical with bare literals.


def _has_indexable(e: dict) -> bool:
    """True iff e contains a Seq index (`at`) or a `call` anywhere -- the
    shapes Verus's automatic trigger inference picks up on its own for a
    quantifier body. Used only to decide whether a forall/exists needs an
    EXPLICIT trigger (see `_mod_div_trigger` and `expr()`'s forall/exists
    case); every committed task's quantifiers index a Seq, so this is true
    for all of them and none gets an explicit trigger it didn't already
    have (v0 and the pre-2026-09-08 v1 output are unaffected)."""
    if "op" in e:
        if e["op"] == "at":
            return True
        return any(_has_indexable(a) for a in e.get("args", []))
    if "call" in e:
        return True
    if "ite" in e:
        c = e["ite"]
        return any(_has_indexable(c[k]) for k in ("cond", "then", "else"))
    if "forall" in e or "exists" in e:
        q = e.get("forall") or e.get("exists")
        return any(_has_indexable(q[k]) for k in ("lo", "hi", "in", "body") if k in q)
    return False


def _indexable_outside_nested(e: dict) -> bool:
    """True iff e has an `at` or a `call` that is not inside a nested forall/exists (its bounds included: in the
    emitted Rust they sit inside the nested quantifier too). Those are the only candidates Verus's own trigger
    inference sees for the enclosing quantifier (PREDICT T15, 2026-10-06)."""
    if "op" in e:
        if e["op"] == "at":
            return True
        return any(_indexable_outside_nested(a) for a in e.get("args", []))
    if "call" in e:
        return True
    if "ite" in e:
        c = e["ite"]
        return any(_indexable_outside_nested(c[k]) for k in ("cond", "then", "else"))
    if "comp" in e:
        return True   # a registered spec fn call (`t_compK(...)`), as `expr()` renders it
    return False


def _free_vars(e) -> set:
    out: set = set()

    def walk(x, bound):
        if isinstance(x, dict):
            if "var" in x and isinstance(x["var"], str) and len(x) == 1:
                if x["var"] not in bound:
                    out.add(x["var"])
                return
            if "forall" in x or "exists" in x:
                q = x.get("forall") or x.get("exists")
                for k in ("lo", "hi", "in"):   # "in": SPEC.md "Quantifiers over a collection"
                    if k in q:
                        walk(q[k], bound)
                walk(q["body"], bound | {q["var"]})
                return
            for val in x.values():
                walk(val, bound)
        elif isinstance(x, list):
            for val in x:
                walk(val, bound)
    walk(e, frozenset())
    return out


def _nested_index_terms(e: dict, v: str, out: dict, inner: frozenset = frozenset(), depth: int = 0) -> None:
    """PREDICT T15 (2026-10-06): every `at(X, v)` inside a nested forall/exists (its bounds or its body) whose base X
    mentions no variable bound between the outer quantifier and the term, X any expression, keyed by its rendering.
    Three AlgoVeri quantifiers were MALFORMED for want of these (Verus: "Could not automatically infer triggers"):
    `A[i]` read only in an inner quantifier's bound `A[i].len()`, `fail[q]` only in an inner bound, and
    `(m + seq![e])[i]`, whose base is not a variable, which `_nested_at_roots_by_var` does not collect."""
    if isinstance(e, dict):
        if "forall" in e or "exists" in e:
            q = e.get("forall") or e.get("exists")
            for k in ("lo", "hi", "in"):
                if k in q:
                    _nested_index_terms(q[k], v, out, inner, depth + 1)
            if q["var"] != v:   # a nested binder of the same name shadows v: its body's v is not ours
                _nested_index_terms(q["body"], v, out, inner | {q["var"]}, depth + 1)
            return
        if depth > 0 and e.get("op") == "at" and len(e.get("args", [])) == 2:
            base, idx = e["args"]
            if idx == {"var": v} and not (_free_vars(base) & inner) and v not in _free_vars(base):
                out.setdefault(expr(e), e)
        for val in e.values():
            _nested_index_terms(val, v, out, inner, depth)
    elif isinstance(e, list):
        for val in e:
            _nested_index_terms(val, v, out, inner, depth)


def _nested_terms_of(body: dict, v: str) -> list:
    out: dict = {}
    _nested_index_terms(body, v, out)
    return list(out)


def _mod_div_trigger(e: dict) -> dict | None:
    """First `mod`/`div` application in e, pre-order, or None. is_prime's
    ensures/invariant (SPEC.md "Early exit" corpus, 2026-09-08) is
    `forall d. 2<=d<n ==> n mod d != 0`: pure arithmetic, no Seq index or
    call, so Verus's automatic inference refuses it outright ("Could not
    automatically infer triggers for this quantifier", measured on
    is_prime.rs before this fix). `n mod d` is exactly the term that
    should fire the quantifier, so `expr()` supplies it explicitly via
    `#![trigger ...]` whenever `_has_indexable` says auto-inference has
    nothing else to go on."""
    if "op" in e:
        if e["op"] in ("mod", "div"):
            return e
        for a in e.get("args", []):
            r = _mod_div_trigger(a)
            if r is not None:
                return r
        return None
    if "call" in e:
        for a in e["call"]["args"]:
            r = _mod_div_trigger(a)
            if r is not None:
                return r
        return None
    if "ite" in e:
        c = e["ite"]
        for k in ("cond", "then", "else"):
            r = _mod_div_trigger(c[k])
            if r is not None:
                return r
        return None
    return None


def _at_roots_by_var(e: dict, v: str, out: dict) -> None:
    """Collects, into `out` (base seq name -> its `at(name, v)` node, one
    per distinct name, first occurrence kept), every DIRECT `at(X, v)`
    sub-term of e where X is a plain variable and the index is EXACTLY the
    bound variable v -- used by `expr()`'s forall/exists case below to
    decide whether Verus's own single-trigger auto-inference has more
    than one candidate to pick between. A chained read like `m[k][0]`
    does NOT add an entry for the outer `at` (its own "s" operand is
    itself an `at` node, not a plain var) but DOES add one for the inner
    `at(m, k)` via the recursive walk, exactly the root this file wants:
    the base sequence, not one of its elements. A nested forall/exists
    shadowing v starts a fresh binder, so only its own lo/hi (evaluated
    in the OUTER scope) can still mention the outer v; its body cannot."""
    if "op" in e:
        op, args = e["op"], e.get("args", [])
        if op == "at" and len(args) == 2:
            s, i = args
            if isinstance(s, dict) and "var" in s and i == {"var": v}:
                out.setdefault(s["var"], e)
        for a in args:
            _at_roots_by_var(a, v, out)
    elif "ite" in e:
        c = e["ite"]
        for k in ("cond", "then", "else"):
            _at_roots_by_var(c[k], v, out)
    elif "call" in e:
        for a in e["call"]["args"]:
            _at_roots_by_var(a, v, out)
    elif "forall" in e or "exists" in e:
        q = e.get("forall") or e.get("exists")
        for k in ("lo", "hi", "in"):
            if k in q:
                _at_roots_by_var(q[k], v, out)


def _nested_at_roots_by_var(e: dict, v: str, out: dict) -> None:
    """Collects, into `out` (same shape as `_at_roots_by_var`'s), every
    `at(X, v)` sub-term of e that lies inside a nested forall/exists BODY
    whose own bound variable is a DIFFERENT name than v -- the case
    `_at_roots_by_var` deliberately does not chase (2026-09-12, 414
    anyValueExists / 603 lucidNumbers, both malformed on the real: a
    "preservation witness" shape, `exists k| P(k) && (exists j| Q(j) &&
    r[k]==s[j])`, or a nested order shape, `forall k| ... (forall l| ...
    lucid[k] < lucid[l])`, where the OUTER bound variable is read only
    from INSIDE the inner quantifier's body). `_at_roots_by_var`'s own
    docstring reasons that "a nested forall/exists shadowing v starts a
    fresh binder, so ... its body cannot [mention the outer v]" -- true
    when the inner quantifier reuses v's own name, but false whenever it
    binds a DIFFERENT name (k_v2, l, ...), which is exactly the committed
    lowering's own naming discipline (every fresh binder gets a name
    distinct from every enclosing one, `_prenex` and the surface lowering
    alike): the inner body is then still in scope for the outer v, and
    Verus's own single-candidate trigger inference does not look inside a
    nested quantifier for a trigger candidate belonging to the OUTER one,
    so it refuses outright ("Could not automatically infer triggers")
    rather than picking a low-confidence term. Called only when
    `_at_roots_by_var` at the top level found NOTHING (`expr()`'s
    forall/exists case gates on `not roots`), so this never fires for,
    and never changes the committed output of, any quantifier whose
    auto-inference already has a directly-visible candidate."""
    if "op" in e:
        op, args = e["op"], e.get("args", [])
        if op == "at" and len(args) == 2:
            s, i = args
            if isinstance(s, dict) and "var" in s and i == {"var": v}:
                out.setdefault(s["var"], e)
        for a in args:
            _nested_at_roots_by_var(a, v, out)
    elif "ite" in e:
        c = e["ite"]
        for k in ("cond", "then", "else"):
            _nested_at_roots_by_var(c[k], v, out)
    elif "call" in e:
        for a in e["call"]["args"]:
            _nested_at_roots_by_var(a, v, out)
    elif "forall" in e or "exists" in e:
        q = e.get("forall") or e.get("exists")
        for k in ("lo", "hi", "in"):
            if k in q:
                _nested_at_roots_by_var(q[k], v, out)
        if q["var"] != v:
            _nested_at_roots_by_var(q["body"], v, out)


def _offset_at_by_var(e: dict, v: str, out: dict) -> None:
    """Collects, into `out` (key: the rendered index expression string, so
    two occurrences of the same offset dedupe; value: the `at()` node),
    every DIRECT `at(X, idx)` sub-term of e where X is a plain variable and
    idx MENTIONS the bound variable v (`_mentions_var`) but is NOT exactly
    the bare variable itself (that shape is `_at_roots_by_var`'s own root
    case, collected separately) -- the "adjacent element" read, `a[k+1]`
    alongside `a[k]`, measured malformed on three r25/r26 rows: 472
    containsConsecutiveNumbers (`exists k| ... a[k]+1==a[k+1]`), 567
    isSorted (`exists k_v| ... a[k_v] > a[(k_v+1)]`), 622 findMedian's
    `requires` (`forall i| ... a[i] <= a[i+1]`). All three have exactly one
    seq root (`_at_roots_by_var` finds `a[k]`) plus one offset read of the
    SAME seq by `k+1`; Verus's own single-candidate auto-inference sees
    two candidate terms in one body and refuses outright ("Could not
    automatically infer triggers for this quantifier"), the identical
    failure mode `_has_fixed_at`'s ARGMAX branch and `_has_chained_at`'s
    NESTED SEQUENCES branch above already close for their own two-term
    shapes -- this closes the third: root-plus-offset, same base sequence.
    Walks the same shapes `_at_roots_by_var` does (args, ite, call,
    forall/exists lo/hi only, never a shadowing inner body), for the same
    reason: an offset read only matters as interference within the SAME
    scope v is bound in."""
    if "op" in e:
        op, args = e["op"], e.get("args", [])
        if op == "at" and len(args) == 2:
            s, i = args
            if (isinstance(s, dict) and "var" in s
                    and i != {"var": v} and _mentions_var(i, v)):
                out.setdefault(expr(i), e)
        for a in args:
            _offset_at_by_var(a, v, out)
    elif "ite" in e:
        c = e["ite"]
        for k in ("cond", "then", "else"):
            _offset_at_by_var(c[k], v, out)
    elif "call" in e:
        for a in e["call"]["args"]:
            _offset_at_by_var(a, v, out)
    elif "forall" in e or "exists" in e:
        q = e.get("forall") or e.get("exists")
        for k in ("lo", "hi", "in"):
            if k in q:
                _offset_at_by_var(q[k], v, out)


def _root_plus_offset_trigger(body: dict, v: str, roots: dict) -> str | None:
    """Returns the combined `#![trigger ...]` string (one independent group
    per root PLUS one per offset read) for `expr()`'s ROOT-PLUS-OFFSET
    branch above, or None when `body` has no offset read of v at all (the
    common case: every previously committed root-only quantifier). Kept as
    a single helper, rather than inlining `_offset_at_by_var` at the call
    site, so the "is there anything to do" check and the string it builds
    can never drift apart."""
    offsets: dict = {}
    _offset_at_by_var(body, v, offsets)
    if not offsets:
        return None
    return ("".join(f" #![trigger {expr(t)}]" for t in roots.values())
            + "".join(f" #![trigger {expr(t)}]" for t in offsets.values()))


def _mentions_var(e, v: str) -> bool:
    """True iff the bound variable v occurs anywhere in e -- a fully
    generic walk (dict values / list elements), since a t Expr JSON has no
    binding site besides forall/exists's own "var" key and t's bound
    names are never reused for an outer name in any construct this file
    handles (no shadowing worth tracking for this narrow a check, the same
    posture `_has_chained_at` already takes with its own generic walk).
    Used by `_has_fixed_at` to tell a genuinely FIXED index (`t_res.0`,
    unrelated to k) from one that merely isn't the BARE bound variable but
    still varies with it (`k + 1`, `len(s) - 1 - k`) -- reverse's and
    tail's own committed quantifiers index by exactly this second shape
    and must NOT be treated as fixed (see `_has_fixed_at`'s own
    docstring, REGRESSION below)."""
    if isinstance(e, dict):
        if e.get("var") == v:
            return True
        return any(_mentions_var(x, v) for x in e.values())
    if isinstance(e, list):
        return any(_mentions_var(x, v) for x in e)
    return False


def _has_fixed_at(e: dict, v: str) -> bool:
    """True iff e contains a Seq index `at(X, idx)` whose index does NOT
    mention the bound variable v AT ALL (`_mentions_var`) -- the shape
    measured (2026-09-10, the four "argmax" tasks named in the module
    docstring's dated note below) to confuse Verus's own single-candidate
    trigger inference when the SAME quantifier body ALSO indexes a seq
    directly by v: `forall k| ... ==> (a[FIXED] OP a[k])`, an ensures
    naming a champion INDEX rather than a champion VALUE. Measured
    directly (probe1.rs/probe5.rs/probe6.rs/probe7.rs): Verus refuses
    "Could not automatically infer triggers" outright, not merely a
    low-confidence pick (contrast the "Nested sequences" residual above,
    where auto-inference DOES pick something, just the wrong root) --
    true whether FIXED is a tuple projection (`t_res.0`), a plain
    variable, or an arithmetic expression (`i0 + 1`; probe7.rs), and true
    even when the fixed and bound reads index the SAME seq object, which
    is the only shape measured so far (SPEC.md v1 has no second seq for
    one to name here). seq_max's own `r >= s[j]` has no such second read
    (`r` is a VALUE, never an index into `s`), so this is false there;
    reverse's and tail's own `s[len(s)-1-k]` / `s[k+1]` index by an
    expression that MENTIONS k (not the bare variable, but not fixed
    either), so `_mentions_var` -- not a bare `!=` on the AST, which an
    earlier version of this function used and which changed both tasks'
    committed `out/*.rs` (an explicit trigger neither one needed, caught
    by the byte-identity regression check below) -- is what keeps this
    false for them. Walks the same shapes `_at_roots_by_var` does (args,
    ite, call, forall/exists lo/hi only, never a shadowing inner body)
    since a fixed-index read only matters as interference within the SAME
    scope v is bound in."""
    if "op" in e:
        op, args = e["op"], e.get("args", [])
        if op == "at" and len(args) == 2 and not _mentions_var(args[1], v):
            return True
        return any(_has_fixed_at(a, v) for a in args)
    if "ite" in e:
        c = e["ite"]
        return any(_has_fixed_at(c[k], v) for k in ("cond", "then", "else"))
    if "call" in e:
        return any(_has_fixed_at(a, v) for a in e["call"]["args"])
    if "forall" in e or "exists" in e:
        q = e.get("forall") or e.get("exists")
        return any(_has_fixed_at(q[k], v) for k in ("lo", "hi", "in") if k in q)
    return False


def _has_chained_at(e) -> bool:
    """True iff e contains a CHAINED read, `at(at(x, i), j)` (`x[i][j]`
    once rendered) -- a genuine nested-seq ELEMENT read, one nesting level
    deep, as opposed to two SEPARATE flat reads of two different
    sequences. Used to gate `expr()`'s forall/exists multi-trigger case
    (see its own comment) to the shape that actually needs it: a
    forall/exists body with two co-indexed roots but no chained read
    (swap's `r[k]==s[k]`, swap_rows' `r[k]==m[k]`) already verifies fine
    under Verus's own auto-inference, measured directly (both were
    committed and verified before this task touched anything)."""
    if isinstance(e, dict):
        if e.get("op") == "at":
            s = e["args"][0]
            if isinstance(s, dict) and s.get("op") == "at":
                return True
        return any(_has_chained_at(v) for v in e.values())
    if isinstance(e, list):
        return any(_has_chained_at(x) for x in e)
    return False


_NATIVE_OPS = frozenset({"+", "-", "*", "neg", "div", "mod", "==", "!=", "<", "<=", ">", ">=", "not", "and", "or",
                         "implies"})


def _vhoist(e: dict, name: str) -> dict:
    """SPEC.md "Datatypes (v3): recursion" (2026-10-07): a self-call (a proof fn call) inside an argument of a spec
    function (a spec_fun, or a library op printed as one, `t_max`) is a Verus mode error ("cannot call function ... with
    mode proof", measured on tree_height), so it is bound by a `let` first, at the top of the expression or of the
    match arm it sits in. Only calls every path through that block evaluates are moved: never out of an `if`
    branch, a short-circuit operand or a binder's body. Returns `e` itself when nothing moves."""
    ctr = [0]

    def walk(x, in_spec, binds):
        if not isinstance(x, dict):
            return x
        if "call" in x:
            c = x["call"]
            args = [walk(a, in_spec or c["fun"] != name, binds) for a in c["args"]]
            new = {"call": {**c, "args": args}}
            if c["fun"] == name and in_spec:
                v = f"t_h{ctr[0]}"
                ctr[0] += 1
                binds.append([v, new])
                return {"var": v}
            return new
        if "match" in x:
            m = x["match"]
            arms = []
            for a in m["arms"]:
                inner: list = []
                body = walk(a["body"], False, inner)
                arms.append({**a, "body": {"_vlet": {"binds": inner, "body": body}} if inner else body})
            return {"match": {"scrutinee": walk(m["scrutinee"], in_spec, binds), "arms": arms}}
        if "ite" in x:
            c = x["ite"]
            return {"ite": {**c, "cond": walk(c["cond"], in_spec, binds)}}
        if x.get("op") in ("and", "or", "implies"):
            return {**x, "args": [walk(x["args"][0], in_spec, binds)] + list(x["args"][1:])}
        if "op" in x:
            spec = x["op"] not in _NATIVE_OPS
            return {**x, "args": [walk(a, in_spec or spec, binds) for a in x["args"]]}
        if "ctor" in x:
            c = x["ctor"]
            return {"ctor": {**c, "args": [walk(a, in_spec, binds) for a in c.get("args", [])]}}
        if "field" in x:
            return {"field": {**x["field"], "of": walk(x["field"]["of"], in_spec, binds)}}
        return x

    top: list = []
    out = walk(e, False, top)
    if top:
        out = {"_vlet": {"binds": top, "body": out}}
    return e if out == e else out


def expr(e: dict, vty: str | None = None) -> str:
    """`vty`, when given, is the VERUS type string (as `_vty` renders it,
    e.g. "Seq<Seq<int>>") that `e` is KNOWN to have from its own use site --
    threaded only to resolve the one ambiguity SPEC.md "Nested sequences"
    (2026-09-10) names ("[] is ambiguous between a plain seq and a seq<seq>
    with no rows, resolved by the declared type at the assignment"): the
    "seq" op's empty-args case below. Every other call site passes nothing
    (None), unaffected, since every other Expr form either has no such
    ambiguity or (the "_seq"/"_nested_seq" ground nodes the certificate
    emitter builds) already carries its own kind unambiguously. Found by
    construction, not by measurement first: the first swap_rows-family
    fuzz task with a `var` init of `seq()` typed Seq<Seq<int>> (this
    function's OLD unconditional "Seq::<int>::empty()") produced `let mut
    m: Seq<Seq<int>> = Seq::<int>::empty();`, a bare type mismatch (E0308)
    -- Verus's own error, not a proof failure -- confirmed on
    fz_v1nested_069 (`out/agent-verus-nested2/`), one of the two committed
    nested-seq tasks' OWN empty-literal call (row_max_len's `m` is a
    parameter, never locally re-initialized to `[]`; swap_rows' witness
    literal goes through `_tlit`'s already-typed path, not this one) so
    the mismatch was unexercised until this residual fuzz measurement."""
    if "_seq" in e:
        # Private ground node, emitted only by the refutation certificate
        # builder below: a concrete Seq<int> literal from a measured witness.
        if not e["_seq"]:
            return "Seq::<int>::empty()"
        return "seq![" + ", ".join(f"({v}int)" for v in e["_seq"]) + "]"
    if "_set" in e:
        # SPEC.md "Finite sets" (2026-09-27): a concrete Set<int> witness
        # value (its sorted elements), the certificate builder's own ground
        # node, as "_seq" is for a seq.
        if not e["_set"]:
            return "Set::<int>::empty()"
        return "set![" + ", ".join(f"({v}int)" for v in e["_set"]) + "]"
    if "_nested_seq" in e:
        # SPEC.md "Nested sequences" (2026-09-10): the "_seq" node one
        # level up, a concrete Seq<Seq<int>> witness value with each row
        # itself a (possibly empty) "_seq" node, so this renders as
        # `seq![<row>, <row>, ...]` with every row already correctly
        # spelled -- `Seq::<int>::empty()` for an empty row, `seq![...]`
        # otherwise -- by the SAME recursive expr() call that already
        # handles "_seq", no new row-rendering logic needed. The empty
        # outer case mirrors "_seq"'s own empty spelling one type up.
        if not e["_nested_seq"]:
            return "Seq::<Seq<int>>::empty()"
        return "seq![" + ", ".join(expr(r) for r in e["_nested_seq"]) + "]"
    if "_vlet" in e:
        # _vhoist's binding block (SPEC.md "Datatypes (v3): recursion")
        lets = "".join(f"let {v} = {expr(c)}; " for v, c in e["_vlet"]["binds"])
        return f"{{ {lets}{expr(e['_vlet']['body'], vty)} }}"
    if "int" in e:
        return f"({e['int']}int)" if _SUFFIX_INT else str(e["int"])
    if "var" in e:
        return e["var"]
    if "bool" in e:
        return "true" if e["bool"] else "false"
    if "frame" in e:
        # SPEC.md "Memory (v1)": `unchanged`, over every address, triggered by a read of either table
        f = e["frame"]
        a, cur, orig = f["addr"], expr(f["cur"]), expr(f["orig"])
        triggers = "".join(f"#![trigger t_rd({t}, {a})] " for t in dict.fromkeys((cur, orig)))
        return (f"(forall|{a}: int| {triggers}{expr(f['guard'])} ==> "
                f"t_rd({cur}, {a}) == t_rd({orig}, {a}))")
    if e.get("op") in ("t_rd", "t_wr"):
        return f"{e['op']}({', '.join(expr(x) for x in e['args'])})"
    if "ite" in e:
        c = e["ite"]
        return (f"(if {expr(c['cond'])} {{ {expr(c['then'], vty)} }}"
                f" else {{ {expr(c['else'], vty)} }})")
    if "ctor" in e:
        # SPEC.md "Datatypes (v1)" (2026-09-27): `Dtype::Ctor`, Rust's own
        # qualified enum-variant path (Rust reference "Enumerations":
        # "Variant constructors are ... referenced by a path from the
        # enumeration name"); v1's constructors are nullary, so no `(...)`
        # ever follows.
        c = e["ctor"]
        if c.get("args"):
            fields = _ctor_fields(c["dtype"], c["name"])
            cargs = ", ".join(f"Box::new({expr(a)})" if i < len(fields) and _is_dt_field(fields[i]) else expr(a)
                              for i, a in enumerate(c["args"]))
            return f"{c['dtype']}::{c['name']}({cargs})"
        return f"{c['dtype']}::{c['name']}"
    if "field" in e:
        # SPEC.md "Datatypes (v2): fields" (2026-10-07): a tuple variant's field read by a match on the value, the
        # field's position bound in the constructors that carry it and `arbitrary()` in the rest (Verus guide,
        # "Enum": match works as in Rust); the definedness obligation (`defined()`'s field case) is what rules
        # the rest out, so `arbitrary()` is never the value of a defined read
        fld = e["field"]
        import check_wf
        t, _errs = check_wf.expression_type(fld["of"], dict(_SCOPE), functions=dict(_SCOPE_FUNS),
                                            datatypes=dict(_SCOPE_DTYPES))
        decl = _SCOPE_DTYPES.get(t.get("datatype")) if isinstance(t, dict) else None
        if decl is None:
            raise NotImplementedError("verus: a field access whose datatype is not in scope here "
                                      "(SPEC.md 'Datatypes (v2): fields')")
        arms = []
        carried_all = True
        for c in decl["ctors"]:
            names = [f["name"] for f in c.get("fields", [])]
            if fld["name"] in names:
                pats = ", ".join("t_fv" if n == fld["name"] else "_" for n in names)
                boxed = _is_dt_field(c["fields"][names.index(fld["name"])])
                arms.append(f"{_vctor(c['name'])}({pats}) => {'*t_fv' if boxed else 't_fv'}")
            else:
                carried_all = False
        if not carried_all:
            arms.append("_ => vstd::pervasive::arbitrary()")
        return f"(match {expr(fld['of'])} {{ {', '.join(arms)} }})"
    if "match" in e:
        # `match e { C1 => e1, C2 => e2, }` -- Rust's own match expression,
        # exhaustive over the enum's variants (check_wf already proved
        # this match is, SPEC.md "Datatypes (v1)"), arms in BARE variant
        # form: `lower()` below emits `use Dtype::*;` for every declared
        # datatype (Rust reference "Enumerations": "use Examples::*; //
        # Creates aliases to all variants"), so a bare `C1`/`C2` here
        # resolves without this printer having to know, at an arbitrary
        # expression node with no type environment threaded through it,
        # which of the task's possibly-several datatypes the scrutinee
        # belongs to.
        m = e["match"]
        scrut = expr(m["scrutinee"])
        afields = _arm_fields(m["arms"])
        heads = [_arm_head(a, afields.get(a["ctor"], [])) for a in m["arms"]]
        arms = ", ".join(
            "%s => %s" % (head, ("{ %s%s }" % (lets, expr(a["body"], vty))) if lets else expr(a["body"], vty))
            for a, (head, lets) in zip(m["arms"], heads))
        return f"(match {scrut} {{ {arms} }})"
    if "call" in e:
        c = e["call"]
        return f"{c['fun']}(" + ", ".join(expr(a) for a in c["args"]) + ")"
    if "comp" in e:
        # SPEC.md "Comprehensions (v1)" (2026-10-06): the registered spec fn
        if _comp_key(e) not in _COMP_INDEX:
            # a certificate grounds a free variable the shape was registered with (readings_in_band's lo, hi):
            # a shape with no spec fn of its own, refused by name rather than a KeyError
            raise NotImplementedError("verus: a comprehension whose free variables a certificate grounds is not "
                                      "lowered yet (SPEC.md 'Comprehensions (v1)')")
        k, _ = _COMP_INDEX[_comp_key(e)]
        c = e["comp"]
        src = [expr(c["seq"])] if "seq" in c else [expr(c["lo"]), expr(c["hi"])]
        return f"t_comp{k}({', '.join(src + _comp_free(e))})"
    if e.get("op") in _HOF_OPS:
        return _hof_call(e)   # SPEC.md "Higher-order calls (v1)" (2026-10-06): the registered spec fn
    if ("forall" in e or "exists" in e) and "in" in (e.get("forall") or e.get("exists")):
        # SPEC.md "Quantifiers over a collection" (2026-10-07): vstd's `contains`, on a Set or a Seq alike, as the
        # range and the trigger (a function call naming the bound variable, the Verus guide's rule for a trigger)
        kind = "forall" if "forall" in e else "exists"
        q = e[kind]
        v, coll = q["var"], expr(q["in"])
        glue = "==>" if kind == "forall" else "&&"
        return (f"({kind}|{v}: int| #![trigger {coll}.contains({v})] {coll}.contains({v}) {glue} "
                f"{expr(q['body'])})")
    if "forall" in e or "exists" in e:
        kind = "forall" if "forall" in e else "exists"
        q = e[kind]
        v, lo, hi, body = q["var"], expr(q["lo"]), expr(q["hi"]), expr(q["body"])
        rng = f"({lo} <= {v} && {v} < {hi})"
        trig = ""
        roots: dict = {}
        _at_roots_by_var(q["body"], v, roots)
        nested_roots: dict = {}
        if not roots:
            _nested_at_roots_by_var(q["body"], v, nested_roots)
        if len(roots) >= 2 and _has_chained_at(q["body"]):
            # SPEC.md "Nested sequences" (2026-09-10) residual
            # (fz_v1nested_069): two or more DISTINCT base sequences
            # indexed by the same bound variable give Verus's own
            # single-candidate auto-inference more than one term to pick
            # between, and it can pick the one that does NOT connect back
            # to whichever sequence a surrounding proof actually needs
            # re-derived (measured: `forall k| ... m[k].len()==1 &&
            # m[k][0]==s[k]`, auto-chose the bare `s[k]` alone, "low
            # confidence" per Verus's own diagnostic, and the loop's
            # invariant then failed to carry across the append that grows
            # m -- an explicit trigger on `m[k]` alone fixed it, but so did
            # supplying BOTH `m[k]` and `s[k]` as independent trigger
            # groups, measured identically, 4/4 verified either way -- so
            # this emits one INDEPENDENT `#![trigger ...]` per distinct
            # root rather than guessing which one the proof needs, sound
            # for any number/type of co-indexed sequences since it never
            # removes a term Verus's own inference would have tried, only
            # adds the ones ambiguity was hiding). Gated on
            # `_has_chained_at` (a genuine CHAINED read, `X[k][j]`, one
            # nesting level deep) rather than firing on every 2-distinct-
            # roots body: swap's and swap_rows' own committed foralls
            # (`r[k]==s[k]`, `r[k]==m[k]`) ALSO have two distinct roots but
            # only ever single-level reads, and Verus's own auto-inference
            # already handles those fine (they were committed, verified,
            # before this task touched anything) -- an earlier,
            # ungated version of this check changed their committed
            # `out/*.rs` (an explicit trigger neither one needed),
            # breaking the byte-identity regression check below; gating on
            # the chained shape that actually distinguishes fz_v1nested_069
            # from swap/swap_rows restores it.
            trig = "".join(f" #![trigger {expr(t)}]" for t in roots.values())
        elif roots and _has_fixed_at(q["body"], v):
            # ARGMAX QUANTIFIER (2026-09-10, module docstring's dated note
            # below): a forall/exists body that indexes a seq BOTH by the
            # bound variable (>=1 root here) AND by something else fixed
            # in this scope (`_has_fixed_at`) -- "the champion so far
            # beats every k", `a[FIXED] OP a[k]` -- gets Verus's outright
            # "Could not automatically infer triggers" refusal, not merely
            # a poor pick, so the same explicit-trigger-per-root fix the
            # chained-read case above already applies closes it too: sound
            # for the identical reason (never removes a candidate Verus's
            # own inference would have tried), and additive, since no
            # previously committed quantifier has a second, fixed-index
            # read of a seq alongside its bound-variable one (seq_max's
            # champion is a VALUE, never re-indexed).
            trig = "".join(f" #![trigger {expr(t)}]" for t in roots.values())
        elif roots and _root_plus_offset_trigger(q["body"], v, roots) is not None:
            # ROOT-PLUS-OFFSET QUANTIFIER (2026-09-14, r25/r26's three
            # malformed rows named in `_offset_at_by_var`'s own docstring):
            # exactly one seq root (`roots`, from the bare-variable read)
            # PLUS a second read of the same seq offset from it (`k+1`),
            # neither chained (`_has_chained_at`, false: no `X[i][j]`) nor
            # fixed (`_has_fixed_at`, false: the offset read still mentions
            # v) so neither branch above fires, yet Verus's own
            # single-candidate auto-inference still refuses outright
            # ("Could not automatically infer triggers") with two visible
            # candidate terms in the body. Sound for the same reason the
            # chained/fixed-at cases above are: supplies both terms as
            # independent trigger groups, never removing a candidate
            # Verus's own inference would have tried; fires only when an
            # offset read is actually present, so no previously committed
            # quantifier (whose single root has no second, offset read of
            # the same seq) changes.
            trig = _root_plus_offset_trigger(q["body"], v, roots)
        elif nested_roots:
            # NESTED-QUANTIFIER WITNESS (2026-09-12, 414 anyValueExists /
            # 603 lucidNumbers, both malformed on the real): the bound
            # variable v is read from a seq only INSIDE a nested
            # forall/exists's own body (a preservation witness, `exists
            # k| P(k) && (exists j| Q(j) && r[k]==s[j])`, or a nested
            # order obligation, `forall k| ... (forall l| ... a[k] <
            # a[l])`) -- `roots` (top-level only, `_at_roots_by_var`'s own
            # documented restriction) is empty, so branches above never
            # fire, yet Verus's own auto-inference does not look inside a
            # nested quantifier for a trigger candidate belonging to the
            # OUTER one and refuses outright ("Could not automatically
            # infer triggers", measured directly on both tasks' real
            # side). Sound for the same reason the chained/fixed-at cases
            # above are: it only ever ADDS a trigger term Verus's own
            # inference never had access to, never removes one, and fires
            # only when `roots` is empty so no previously committed
            # quantifier (every one of which already has a directly
            # visible, auto-inferred candidate) changes.
            trig = "".join(f" #![trigger {expr(t)}]" for t in nested_roots.values())
        elif not _indexable_outside_nested(q["body"]) and _nested_terms_of(q["body"], v):
            # INDEX ONLY INSIDE A NESTED QUANTIFIER (PREDICT T15, 2026-10-06; Verus guide, "forall and triggers"): the
            # bound variable is read only inside a nested quantifier, in its bounds or under a base that is not a plain
            # variable, so neither `roots` nor `nested_roots` above saw a usable candidate and Verus refused outright.
            # Fires only when the body has no indexable term outside nested quantifiers, i.e. when Verus's own
            # inference had nothing to choose, so it never replaces a trigger Verus would have chosen.
            trig = "".join(f" #![trigger {t}]" for t in _nested_terms_of(q["body"], v))
        elif not _has_indexable(q["body"]):
            t = _mod_div_trigger(q["body"])
            if t is not None:
                trig = f" #![trigger {expr(t)}]"
            else:
                # BOUND-CHECK-ONLY QUANTIFIER (2026-09-10, the v1def fuzz
                # family's 209/268/295, malformed on the real: Verus's own
                # "Could not automatically infer triggers", quoted, at the
                # STATEMENT-level definedness
                # assert `_assert_defined` emits for an `if`/`return`
                # whose cond is a forall, never at the `_wf_lemma` copy of
                # the same obligation -- `_prenex` already hoists THAT
                # one's binder into a fresh lemma parameter, so its
                # emitted body carries no forall at all (measured: the
                # three tasks' `t_wf_..._ens0` lemmas compile clean before
                # this fix; only the inline assert, which `_prenex` never
                # touches, was malformed). This case's body has neither an
                # indexable NOR a div/mod term because `defined()`'s own
                # "at"/"update"/"slice" cases REPLACE the indexing
                # expression with its bare bound check (`0<=i && i<len`),
                # which is exactly what strips the term automatic
                # inference would have grabbed -- so this file must supply
                # SOME trigger itself. Measured directly on 209's own
                # obligation shape (probe_trig1.rs, `#![trigger i]`:
                # "trigger must be a function call, a field access, or
                # arithmetic operator", the bound variable alone does not
                # qualify; probe_trig3.rs, `#![trigger (0 <= i)]`: same
                # error, a comparison does not qualify either;
                # probe_trig2.rs, `#![trigger (i + 0)]`: 0 errors) --
                # `v + 0` is always a legal arithmetic term, always
                # mentions the bound variable, and changes nothing the
                # quantifier proves (an additive identity), so it is a
                # sound fallback for ANY forall/exists this branch reaches,
                # not just these three tasks' own shape. Regenerated
                # 209/268/295: all three go malformed -> verified; the
                # `_mod_div_trigger` branch above (is_prime) and every
                # `_has_indexable` branch (every committed seq/nested-seq
                # quantifier) are untouched, since both fire before this
                # `else` and neither task in this fuzz family reaches it.
                t = {"op": "+", "args": [{"var": v}, {"int": 0}]}
                trig = f" #![trigger {expr(t)}]"
        if kind == "forall":
            return f"(forall|{v}: int|{trig} {rng} ==> {body})"
        return f"(exists|{v}: int|{trig} {rng} && {body})"
    op, args = e["op"], [expr(a) for a in e.get("args", [])]
    if op == "neg":
        return f"(-{args[0]})"
    if op == "not":
        return f"(!{args[0]})"
    if op == "len":
        return f"({args[0]}.len() as int)"
    if op == "at":
        return f"{args[0]}[{args[1]}]"
    if op == "update":
        if _is_map_ty(_ty_of(e["args"][0])):
            return f"{args[0]}.insert({args[1]}, {args[2]})"   # SPEC.md "Maps (v1)" (2026-10-06)
        return f"{args[0]}.update({args[1]}, {args[2]})"
    if op == "mapdisp":
        # SPEC.md "Maps (v1)" (2026-10-06): vstd's Map, `empty()` built up by `insert` (the rightmost of two equal
        # keys wins); the empty display takes the type its position declares, or int/int where none reaches it
        ty = _EMPTIES.get(id(e))
        if ty is not None:
            base = f"{_vty(ty).replace('Map<', 'Map::<', 1)}::empty()"
        elif args:
            base = "Map::empty()"
        elif vty and vty.startswith("Map<"):
            base = f"{vty.replace('Map<', 'Map::<', 1)}::empty()"
        else:
            base = "Map::<int, int>::empty()"
        for i in range(0, len(args), 2):
            base = f"{base}.insert({args[i]}, {args[i + 1]})"
        return base
    if op == "keys":
        return f"{args[0]}.dom()"
    if op == "remove":
        return f"{args[0]}.remove({args[1]})"
    if op == "fill":
        return f"Seq::new({args[0]} as nat, |_t_fill_i: int| {args[1]})"
    if op == "seq":
        # SPEC.md "Sequences: literals, concatenation, slices" (2026-09-09):
        # [e1, ..., en], n >= 0. `seq!` is vstd's own literal macro; the
        # empty case renders as `Seq::<int>::empty()` (measured,
        # probe_seq_basic.rs: both forms verify, and `seq![]` is not needed
        # since this file already has the empty-literal spelling from the
        # certificate builder's `_seq` node below). Each element is
        # rendered by `expr()` like any other operand, so a non-literal
        # element (filter_pos's `seq![s[i]]`) picks up the same suffixing
        # and indexing this file already emits everywhere else.
        #
        # The empty case is ambiguous one type up (SPEC.md "Nested
        # sequences", 2026-09-10): `[]` typed Seq<Seq<int>> at its own use
        # site must spell "Seq::<Seq<int>>::empty()", not the flat default
        # -- `vty` (see `expr`'s own docstring) carries exactly that,
        # threaded from the one statement-level site an empty literal's
        # type is actually known (`stmts`'s "var"/"assign"/"return").
        if not args:
            # SPEC.md "Compositional types (v1)" (2026-10-06): the empty display's type is the declared type
            # that reaches it (tshape.empty_display_types, filled by `lower()`), else the statement-level `vty`.
            ty = _EMPTIES.get(id(e))
            if ty is not None:
                return f"{_vty(ty).replace('Seq<', 'Seq::<', 1)}::empty()"
            if vty and vty.startswith("Seq<"):
                return f"{vty.replace('Seq<', 'Seq::<', 1)}::empty()"
            return "Seq::<int>::empty()"
        return "seq![" + ", ".join(args) + "]"
    if op == "slice":
        # s[a..b]: vstd's own `Seq::subrange`, measured (probe_seq_expr.rs,
        # probe_subrange2.rs). Its own `recommends` is NOT enforced by the
        # kernel (measured: an unguarded out-of-bound `subrange` compiles
        # with only a "recommendation not met" NOTE, and a false claim
        # about its result -- e.g. the length postcondition -- correctly
        # FAILS to verify rather than being handed a totalized value), so
        # this op carries no defaults of its own; `defined()`'s "slice"
        # case below is what actually keeps this lowering honest, exactly
        # as SPEC.md requires ("a definedness obligation ... exactly as
        # `at`").
        return f"{args[0]}.subrange({args[1]}, {args[2]})"
    if op == "pair":
        # SPEC.md "Pairs" (2026-09-10): (a, b), a Rust tuple, Verus's own
        # product type in exec and spec/proof code alike (measured,
        # probe_pair_basic.rs); no per-pair-type declaration is needed the
        # way SPARK or Lean need one.
        return f"({args[0]}, {args[1]})"
    if op == "tuple":
        # SPEC.md "Compositional types (v1)" (2026-10-06): the Rust tuple at any arity.
        return "(" + ", ".join(args) + ")"
    if op == "proj":
        # e.k: Rust's own tuple index.
        return f"{args[0]}.{e['args'][1]['int']}"
    if op == "set":
        # SPEC.md "Finite sets" (2026-09-27): vstd's `set![..]` display,
        # `Set::<int>::empty()` for `{}` (the macro has no typed empty form).
        if not args:
            ty = _EMPTIES.get(id(e))
            if ty is not None:
                return f"{_vty(ty).replace('Set<', 'Set::<', 1)}::empty()"
            if vty and vty.startswith("Set<"):
                return f"{vty.replace('Set<', 'Set::<', 1)}::empty()"
            return "Set::<int>::empty()"
        return "set![" + ", ".join(args) + "]"
    if op == "in":
        if _is_map_ty(_ty_of(e["args"][1])):
            return f"{args[1]}.dom().contains({args[0]})"   # SPEC.md "Maps (v1)": domain membership
        # a Set's and a Seq's `contains` alike (SPEC.md "The library (v1)", 2026-10-06: membership in a seq)
        return f"{args[1]}.contains({args[0]})"
    if op in ("any", "all") and len(e.get("args", [])) == 1 and isinstance(e["args"][0], dict) and "comp" in e["args"][0]:
        # SPEC.md "Reductions (v1)" (2026-10-06): a comprehension under any/all is the quantifier itself (measured:
        # through the comprehension's spec fn and t_all, Z3 had no term to instantiate the two quantifiers on and
        # left `all_positive`'s ensures unproved); over the source's index, the bound variable the element
        c = e["args"][0]["comp"]
        qi = {"var": "t_qi"}
        if "seq" in c:
            el = {"op": "at", "args": [c["seq"], qi]}
            rng = f"0 <= t_qi && t_qi < {expr(c['seq'])}.len()"
        else:
            el = qi
            rng = f"{expr(c['lo'])} <= t_qi && t_qi < {expr(c['hi'])}"
        cond = subst(c["cond"], {c["var"]: el})
        body = subst(c["body"], {c["var"]: el})
        guard = rng if c["cond"] == {"bool": True} else f"{rng} && {expr(cond)}"
        if op == "all":
            return f"(forall|t_qi: int| {guard} ==> {expr(body)})"
        return f"(exists|t_qi: int| {guard} && {expr(body)})"
    if op in ("min", "max") and len(args) == 1:
        return f"{args[0]}.{op}()"   # SPEC.md "Reductions (v1)" (2026-10-06): vstd's own Seq<int>::max/min
    if op == "toset":
        return f"{args[0]}.to_set()"   # vstd's own, with its broadcast ensures
    if op in ("min", "max", "abs", "gcd", "pow", "isqrt", "sum", "rev", "sort", "any", "all"):
        # SPEC.md "The library (v1)" and "Sorting (v1)" (2026-10-06): _VLIB's spec fns
        return f"t_{op}({', '.join(args)})"
    if op == "card":
        # `Set::len` is a nat; t's card is an int, so the cast is explicit.
        return f"({args[0]}.len() as int)"
    if op in ("union", "diff"):
        # `union(s, {e})` is `s.insert(e)` and `diff(s, {e})` is
        # `s.remove(e)`, the same set by extensionality; written that way
        # because vstd's broadcast cardinality lemmas speak of insert/remove
        # (measured: `acc.union(set![e]).len() <= acc.len() + 1` is
        # unproved where `acc.insert(e).len() <= acc.len() + 1` verifies).
        raw = e.get("args", [])
        one = (len(raw) == 2 and raw[1].get("op") == "set"
               and len(raw[1].get("args", [])) == 1)
        if one:
            inner = expr(raw[1]["args"][0], vty) if vty is not None else expr(raw[1]["args"][0])
            return f"{args[0]}.{'insert' if op == 'union' else 'remove'}({inner})"
        return f"{args[0]}.{'union' if op == 'union' else 'difference'}({args[1]})"
    if op == "inter":
        return f"{args[0]}.intersect({args[1]})"
    if op == "split":
        # SPEC.md "The string library (v1)": split(s) (whitespace) and
        # split(s, c) (one code point) are "two arities of one op" --
        # `STRLIB_PRELUDE`'s own two spec fns, dispatched on arg count.
        if len(args) == 1:
            return f"t_str_split_ws({args[0]})"
        if _ty_of(e["args"][1]) == "seq":
            return f"t_str_split_str({args[0]}, {args[1]})"   # SPEC.md "The string library (v2)" (2026-10-06)
        return f"t_str_split_c({args[0]}, {args[1]})"
    if op in ("strip", "lstrip", "rstrip") and len(args) == 2:
        return f"t_str_{op}c({args[0]}, {args[1]})"         # with a character set
    if op in ("center", "ljust", "rjust"):
        fill = args[2] if len(args) == 3 else "(32int)"
        return f"t_str_{op}({args[0]}, {args[1]}, {fill})"
    if op in ("index", "rfind", "zfill", "capitalize", "swapcase", "title", "isspace", "isalnum", "splitlines",
              "partition", "isint", "toint"):
        return f"t_str_{op}(" + ", ".join(args) + ")"
    if op == "join":
        return f"t_str_join({args[0]}, {args[1]})"
    if op == "tostr":
        return f"t_str_tostr({args[0]})"
    if op == "count":
        return f"t_str_count({args[0]}, {args[1]})"
    if op == "find":
        return f"t_str_find({args[0]}, {args[1]})"
    if op == "strip":
        return f"t_str_strip({args[0]})"
    if op == "lstrip":
        return f"t_str_lstrip({args[0]})"
    if op == "rstrip":
        return f"t_str_rstrip({args[0]})"
    if op == "replace":
        return f"t_str_replace({args[0]}, {args[1]}, {args[2]})"
    if op == "lower":
        return f"t_str_lower({args[0]})"
    if op == "upper":
        return f"t_str_upper({args[0]})"
    if op == "isdigit":
        return f"t_str_isdigit({args[0]})"
    if op == "isalpha":
        return f"t_str_isalpha({args[0]})"
    if op == "isupper":
        return f"t_str_isupper({args[0]})"
    if op == "islower":
        return f"t_str_islower({args[0]})"
    if op == "startswith":
        return f"t_str_startswith({args[0]}, {args[1]})"
    if op == "endswith":
        return f"t_str_endswith({args[0]}, {args[1]})"
    if op == "fst":
        # p.0: always defined on a pair (`defined()`'s existing catch-all
        # already computes exactly SPEC.md's formula for this op, see its
        # comment below, so no new case was needed there).
        return f"{args[0]}.0"
    if op == "snd":
        return f"{args[0]}.1"
    if op in NARY_OPS:
        return "(" + f" {NARY_OPS[op]} ".join(args) + ")"
    if op in BIN_OPS:
        return f"({args[0]} {BIN_OPS[op]} {args[1]})"
    raise ValueError(f"t has no operator {op!r}")


# ----------------------------------------------------------------- v0 path
# byte-identical to the original lowering for "t": 0 tasks.

def body_expr(body: list, ret: str) -> str:
    """Statement body -> Verus expression, or refuse."""
    if len(body) == 1 and "assign" in body[0]:
        name, e = body[0]["assign"]
        assert name == ret, f"assign to {name}, expected {ret}"
        return expr(e)
    if len(body) == 1 and "if" in body[0]:
        c = body[0]["if"]
        return (f"if {expr(c['cond'])} {{ {body_expr(c['then'], ret)} }}"
                f" else {{ {body_expr(c['else'], ret)} }}")
    raise ValueError("t v0 -> verus: body not expressible as one expression")


def lower_v0(task: dict, body: list, witness: dict | None = None) -> str:
    ps = ", ".join(f"{p['name']}: int" for p in task["params"])
    r = task["returns"][0]["name"]
    ensures = ",\n        ".join(expr(e) for e in task["ensures"])
    requires = ",\n        ".join(expr(e) for e in task.get("requires", []))
    req = f"    requires\n        {requires}\n" if requires else ""
    return (
        "use vstd::prelude::*;\n\nverus! {\n\n"
        f"proof fn {task['name']}({ps}) -> ({r}: int)\n"
        f"{req}    ensures\n        {ensures},\n"
        "{\n"
        f"    {body_expr(body, r)}\n"
        "}\n\n} // verus!\n\nfn main() {}\n")


# -------------------------------------------------- definedness conditions
# D(e) per SPEC.md "Definedness": the exact left-to-right short-circuit
# rules, computed as a t expression so it is lowered by the same expr().

TRUE = {"bool": True}


def _conj(parts: list) -> dict:
    parts = [p for p in parts if p != TRUE]
    if not parts:
        return TRUE
    if len(parts) == 1:
        return parts[0]
    return {"op": "and", "args": parts}


def _guard(p: dict, q: dict) -> dict:
    """q need only be defined when p holds."""
    if q == TRUE:
        return TRUE
    return {"op": "implies", "args": [p, q]}


def _real_under(env_py: dict, funs: dict, st) -> "callable":
    """`is_real` for `defined()`: whether a divisor evaluates to a Fraction under the replay's environment
    (SPEC.md "Exact rationals (v1)", 2026-10-06); an undefined or unbound divisor reads as not real."""
    def isr(y) -> bool:
        try:
            return isinstance(interp.ev(y, env_py, funs, st), interp.Fraction)
        except Exception:                                   # noqa: BLE001
            return False
    return isr


_SPEC_FUN_DOMAIN: dict[str, tuple[list[str], dict]] = {}   # spec fn -> (param names, the obligation its calls owe)


def defined(e: dict, is_real=None) -> dict:
    if "int" in e or "var" in e or "bool" in e or "rat" in e:
        return TRUE
    if "ite" in e:
        c = e["ite"]
        dt, de = defined(c["then"], is_real), defined(c["else"], is_real)
        branch = (TRUE if dt == TRUE and de == TRUE
                  else {"ite": {"cond": c["cond"], "then": dt, "else": de}})
        return _conj([defined(c["cond"], is_real), branch])
    if "call" in e:
        parts = [defined(a, is_real) for a in e["call"]["args"]]
        dom = _SPEC_FUN_DOMAIN.get(e["call"]["fun"])
        if dom is not None:         # the callee's body is defined only on the domain its own lemma assumes
            params, ob = dom
            parts.append(subst(ob, dict(zip(params, e["call"]["args"]))))
        return _conj(parts)
    if "ctor" in e:
        # SPEC.md "Datatypes (v1)" (2026-09-27): defined iff every field
        # argument is (v1's constructors are nullary, so this is TRUE for
        # every ctor this landing; kept general for the record case ahead).
        return _conj([defined(a, is_real) for a in e["ctor"].get("args", [])])
    if "field" in e:
        # SPEC.md "Datatypes (v2): fields" (2026-10-07): `e.f` is defined iff e is and e's constructor carries f
        # (Dafny's destructor requires its discriminator, reference manual 5.14.1). The discriminator is stated as
        # a match, exactly as a match's own definedness is stated, true on the constructors that carry f; on a
        # record, or any datatype whose every constructor carries f, it is just e's own definedness
        import check_wf
        fld = e["field"]
        d_of = defined(fld["of"], is_real)
        t, _errs = check_wf.expression_type(fld["of"], dict(_SCOPE), functions=dict(_SCOPE_FUNS),
                                            datatypes=dict(_SCOPE_DTYPES))
        decl = _SCOPE_DTYPES.get(t.get("datatype")) if isinstance(t, dict) else None
        if decl is None:
            raise NotImplementedError("a field access whose datatype is not in scope here (SPEC.md 'Datatypes (v2)')")
        ctors = decl.get("ctors", [])
        carries = [any(f["name"] == fld["name"] for f in c.get("fields", [])) for c in ctors]
        if all(carries):
            return d_of
        arms = [{"ctor": c["name"], "binders": [f"t_fb{i}" for i in range(len(c.get("fields", [])))],
                 "body": {"bool": bool(has)}} for c, has in zip(ctors, carries)]
        return _conj([d_of, {"match": {"scrutinee": fld["of"], "arms": arms}}])
    if "match" in e:
        # A match's result is defined iff the scrutinee is AND the body of
        # the arm ACTUALLY TAKEN is -- reusing "match" itself as the
        # branching construct is exact (check_wf's match-coverage rule
        # already proved it exhaustive, SPEC.md "Datatypes (v1)"), the same
        # move "ite"'s own two-branch case above makes with its `branch`.
        m = e["match"]
        arm_obs = [{"ctor": a["ctor"], "binders": a.get("binders", []),
                   "body": defined(a["body"], is_real)} for a in m["arms"]]
        branch = (TRUE if all(a["body"] == TRUE for a in arm_obs)
                  else {"match": {"scrutinee": m["scrutinee"], "arms": arm_obs}})
        return _conj([defined(m["scrutinee"], is_real), branch])
    if "forall" in e or "exists" in e:
        q = e.get("forall") or e.get("exists")
        db = defined(q["body"], is_real)
        if "in" in q:
            # SPEC.md "Quantifiers over a collection": the collection defined, the body at every element
            return _conj([defined(q["in"], is_real),
                          TRUE if db == TRUE else {"forall": {"var": q["var"], "in": q["in"], "body": db}}])
        body_ob = (TRUE if db == TRUE else
                   {"forall": {"var": q["var"], "lo": q["lo"], "hi": q["hi"],
                               "body": db}})
        return _conj([defined(q["lo"], is_real), defined(q["hi"], is_real), body_ob])
    if "comp" in e:
        # SPEC.md "Comprehensions (v1)": the source defined; at every element, cond defined and body defined
        # where cond holds -- stated over an index into the source (or the range) as the quantifier rule is
        c = e["comp"]
        idx = {"var": "t_di"}
        if "seq" in c:
            at = {"op": "at", "args": [c["seq"], idx]}
            lo, hi = {"int": 0}, {"op": "len", "args": [c["seq"]]}
            src_ob = defined(c["seq"], is_real)
        else:
            at = idx
            lo, hi = c["lo"], c["hi"]
            src_ob = _conj([defined(c["lo"], is_real), defined(c["hi"], is_real)])
        dc = defined(subst(c["cond"], {c["var"]: at}), is_real)
        dbody = defined(subst(c["body"], {c["var"]: at}), is_real)
        inner = _conj([dc, _t_guard(subst(c["cond"], {c["var"]: at}), dbody)]) if hasattr(sys.modules[__name__], "_t_guard") else _conj([dc, {"op": "implies", "args": [subst(c["cond"], {c["var"]: at}), dbody]}])
        body_ob = TRUE if inner == TRUE else {"forall": {"var": "t_di", "lo": lo, "hi": hi, "body": inner}}
        return _conj([src_ob, body_ob])
    if e.get("op") in _HOF_OPS:
        # SPEC.md "Higher-order calls (v1)" (2026-10-06): the sequence defined (and fold's initial value), max_by's
        # and min_by's sequence non-empty; the lambda's body is total (a partial one is refused at its spec fn)
        _lam, seq, init = _hof_parts(e)
        obs = [defined(seq, is_real)] + ([defined(init, is_real)] if init is not None else [])
        if e["op"] in ("max_by", "min_by"):
            obs.append({"op": ">", "args": [{"op": "len", "args": [seq]}, {"int": 0}]})
        return _conj(obs)
    if "frame" in e:
        # SPEC.md "Memory (v1)": the addresses the exceptions read must not be null; nothing else in it is partial
        return _conj([defined(x, is_real) for x in e["frame"]["deps"]])
    op, args = e["op"], e.get("args", [])
    if op in ("t_rd", "t_wr"):
        nonnull = {"op": "!=", "args": [args[1], {"int": 0}]}
        return _conj([defined(a, is_real) for a in args] + [nonnull])
    if op == "at" and _is_map_ty(_ty_of(args[0])):
        # SPEC.md "Maps (v1)" (2026-10-06): m[k] is defined iff k in m
        s, k = args
        return _conj([defined(s, is_real), defined(k, is_real), {"op": "in", "args": [k, s]}])
    if op == "update" and _is_map_ty(_ty_of(args[0])):
        return _conj([defined(a, is_real) for a in args])   # m[k := v] is total
    if op == "at":
        s, i = args
        bound = {"op": "and", "args": [
            {"op": "<=", "args": [{"int": 0}, i]},
            {"op": "<", "args": [i, {"op": "len", "args": [s]}]}]}
        return _conj([defined(s, is_real), defined(i, is_real), bound])
    if op == "update":
        s, i, v = args
        bound = {"op": "and", "args": [
            {"op": "<=", "args": [{"int": 0}, i]},
            {"op": "<", "args": [i, {"op": "len", "args": [s]}]}]}
        return _conj([defined(s, is_real), defined(i, is_real), defined(v, is_real), bound])
    if op == "fill":
        n, v = args
        nonneg = {"op": ">=", "args": [n, {"int": 0}]}
        return _conj([defined(n, is_real), defined(v, is_real), nonneg])
    if op == "slice":
        # s[a..b]: DEFINED IFF 0 <= a <= b <= len(s) (SPEC.md "Sequences:
        # literals, concatenation, slices", 2026-09-09), a definedness
        # obligation under these rules exactly as `at` outside [0, len) --
        # Verus's own `subrange` only carries a `recommends`, which the
        # kernel does not enforce (measured, see `expr()`'s "slice" case),
        # so this file owes the bound itself or a bad slice would silently
        # totalize. `seq` (the literal) and `+` (concatenation, on two
        # seqs as much as on two ints) need no case here: both are total
        # per SPEC.md ("a literal is defined iff all its elements are";
        # "a concatenation is defined iff both arguments are"), exactly the
        # formula the existing catch-all below already computes for every
        # total operator, `+` included.
        s, a, b = args
        bound = {"op": "and", "args": [
            {"op": "<=", "args": [{"int": 0}, a]},
            {"op": "<=", "args": [a, b]},
            {"op": "<=", "args": [b, {"op": "len", "args": [s]}]}]}
        return _conj([defined(s, is_real), defined(a, is_real), defined(b, is_real), bound])
    if op == "split" and len(args) == 2 and _ty_of(args[1]) == "seq":
        # SPEC.md "The string library (v2)" (2026-10-06): a sequence separator owes len(t) > 0
        return _conj([defined(a, is_real) for a in args] + [{"op": ">", "args": [{"op": "len", "args": [args[1]]}, {"int": 0}]}])
    if op == "partition":
        return _conj([defined(a, is_real) for a in args] + [{"op": ">", "args": [{"op": "len", "args": [args[1]]}, {"int": 0}]}])
    if op == "index":
        return _conj([defined(a, is_real) for a in args] + [{"op": ">=", "args": [{"op": "find", "args": list(args)}, {"int": 0}]}])
    if op == "toint":
        return _conj([defined(args[0], is_real), {"op": "isint", "args": [args[0]]}])
    if op in ("min", "max") and len(args) == 1:
        # SPEC.md "Reductions (v1)" (2026-10-06): the extremum of a seq owes a non-empty seq
        return _conj([defined(args[0], is_real), {"op": ">", "args": [{"op": "len", "args": [args[0]]}, {"int": 0}]}])
    if op in ("pow", "isqrt"):
        # SPEC.md "The library (v1)" (2026-10-06): pow(a, n) and isqrt(n) owe `n >= 0`
        n = args[1] if op == "pow" else args[0]
        nonneg = {"op": ">=", "args": [n, {"int": 0}]}
        return _conj([defined(a, is_real) for a in args] + [nonneg])
    if op in ("div", "mod"):
        x, y = args
        # SPEC.md "Exact rationals (v1)" (2026-10-06): a real divisor owes `y != 0.0` (`is_real`, the caller's
        # reading of the divisor under the witness's values), an int one `y != 0`; `real != int` is ill-typed
        zero = {"rat": [0, 1]} if (is_real is not None and op == "div" and is_real(y)) else {"int": 0}
        nonzero = {"op": "!=", "args": [y, zero]}
        return _conj([defined(x, is_real), defined(y, is_real), nonzero])
    if op == "and":
        res = TRUE
        for a in reversed(args):
            res = _conj([defined(a, is_real), _guard(a, res)])
        return res
    if op == "or":
        res = TRUE
        for a in reversed(args):
            res = _conj([defined(a, is_real), _guard({"op": "not", "args": [a]}, res)])
        return res
    if op == "implies":
        p, q = args
        return _conj([defined(p, is_real), _guard(p, defined(q, is_real))])
    # total operators: not neg len + - * == != < <= > >=, and (SPEC.md
    # "Pairs", 2026-09-10) pair, fst, snd: "pair" is defined iff both
    # components are, exactly the formula below; "fst"/"snd" are "always
    # defined on a pair", which given a well-typed operand (check_wf's job,
    # not this function's) is exactly defined(operand, is_real) alone, what the same
    # formula computes for a single-argument op. Neither needed its own
    # case.
    return _conj([defined(a, is_real) for a in args])


def _nested_seq_operand_ty(e: dict, scope: dict) -> str | None:
    """Best-effort VERUS type of e, precise enough ONLY to tell whether e
    is nested-seq-typed (`"Seq<Seq<int>>"`) -- the one fact
    `_nested_eq_bridges` below needs to decide whether a `==`/`!=` needs
    the extensionality bridge. `None` when undeterminable; never WRONG
    when it does answer, since every case here is either a direct `scope`
    lookup (a param or local's own declared type) or an operator whose
    result type is syntactically identical to one of its own operands'
    (`+`, `slice`, `update` all return the same seq type they operate on;
    `at` does not -- it strips one level of nesting -- so it is
    deliberately absent here rather than wrongly answering "nested" one
    level too high)."""
    if "var" in e:
        ent = scope.get(e["var"])
        return ent[0] if ent else None
    if "op" in e:
        op, args = e["op"], e.get("args", [])
        if op in ("+", "slice", "update", "remove") and args:
            return _nested_seq_operand_ty(args[0], scope)
        if op in ("union", "inter", "diff") and args:
            return _nested_seq_operand_ty(args[0], scope) or _nested_seq_operand_ty(args[1], scope) or "Set<int>"
        if op == "set":
            # SPEC.md "Finite sets" (2026-09-27): a set-valued operator's
            # result is a set, whatever its operands (a display's are ints).
            return "Set<int>"
    return None


def _nested_eq_bridges(e: dict, scope: dict, out: list) -> None:
    """SPEC.md "Nested sequences" (2026-09-10) residual: collects every
    `==`/`!=` node in e whose BOTH operands are nested-seq-typed, walking
    the same Expr shapes `_has_indexable` already walks. The one missing
    lemma this fuzz measurement found (fz_v1nested_026, fz_p_nest_eq,
    `_shape: eq_nested`): Verus's bare `==` on Seq<Seq<int>> already IS
    full recursive equality at the Z3 level in the direction a proof GOAL
    needs (measured, "EQUALITY" above), but NOT in the direction a
    HYPOTHESIS needs -- `m == n` in scope does not, by itself, let Z3
    conclude `forall k. m[k] == n[k]` or its negation `!(m=~=n) ==>
    m.len()!=n.len() || exists k. m[k]!=n[k]`, the two halves an `ensures`
    unfolding a nested-seq `==` into `len && forall` actually needs
    (measured: fz_v1nested_026.rs failed "postcondition not satisfied"
    with NO hint at all; probe2.rs isolated it to exactly the disequality
    half, probe4.rs confirmed `assert((m == n) == (m =~= n));` unlocks
    BOTH halves at once, unconditionally, no branch on which value `==`
    took). `stmts()` calls this at every assign/var-init/return whose
    value expression contains such a node, each occurrence bridged once."""
    if "op" in e:
        op, args = e["op"], e.get("args", [])
        if op in ("==", "!=") and len(args) == 2:
            a, b = args
            ta, tb = _nested_seq_operand_ty(a, scope), _nested_seq_operand_ty(b, scope)
            if ((ta is not None and ta == tb and (ta.startswith("Seq<Seq") or (ta.startswith("Seq<") and ta != "Seq<int>")))
                    # SPEC.md "Finite sets" (2026-09-27): `Set` equality is
                    # the same story as the nested seq's -- measured, the
                    # set-equality probe's `r = (a == b)` left `r == (|a -
                    # b| == 0 && |b - a| == 0)` unproved with vstd's ext
                    # axiom triggering on `=~=` alone; the same bridge
                    # `assert((a == b) == (a =~= b))` closes it.
                    or (ta is not None and ta == tb and ta.startswith("Set<"))
                    # SPEC.md "Maps (v1)" (2026-10-06): a Map's `==` is the same story, bridged by `=~=`
                    or (ta is not None and ta == tb and ta.startswith("Map<"))):
                out.append((a, b))
        for a in args:
            _nested_eq_bridges(a, scope, out)
    elif "ite" in e:
        c = e["ite"]
        for k in ("cond", "then", "else"):
            _nested_eq_bridges(c[k], scope, out)
    elif "call" in e:
        for a in e["call"]["args"]:
            _nested_eq_bridges(a, scope, out)
    elif "forall" in e or "exists" in e:
        q = e.get("forall") or e.get("exists")
        for k in ("lo", "hi", "in", "body"):
            if k in q:
                _nested_eq_bridges(q[k], scope, out)


def _walk_at_seq_params(e, seq_params: set, seen: set) -> None:
    """Collects, into `seen`, every name in `seq_params` that appears as
    the SEQ operand of an `at`/`update` node ANYWHERE inside e -- used by
    `_spec_fn_domain_context` below to find which of a spec_fun's OWN seq
    params its decreases variable indexes into. A plain untyped recursive
    walk (matching e's own dict/list shape rather than each Expr form by
    name, unlike `_has_indexable`/`_nested_eq_bridges` above) since the
    thing being hunted, `{"op": "at"/"update", "args": [{"var": name}, ..
    .]}`, can be nested arbitrarily deep under `ite`, `call`, `forall`, or
    a further `at`/`update`, and none of those wrapper shapes need their
    own case to find it."""
    if isinstance(e, dict):
        if e.get("op") in ("at", "update") and e.get("args"):
            s = e["args"][0]
            if isinstance(s, dict) and "var" in s and s["var"] in seq_params:
                seen.add(s["var"])
        for v in e.values():
            _walk_at_seq_params(v, seq_params, seen)
    elif isinstance(e, list):
        for x in e:
            _walk_at_seq_params(x, seq_params, seen)


def _ite_conds(e, out: list) -> None:
    """Collects, into `out`, the `cond` of every `ite` node in e (any
    depth), used by `_spec_fn_domain_context` to decide whether a
    recursive spec_fun already self-guards a given seq param's length
    somewhere in its own branching, before ever reaching Verus."""
    if isinstance(e, dict):
        if "ite" in e:
            c = e["ite"]
            out.append(c["cond"])
            _ite_conds(c["then"], out)
            _ite_conds(c["else"], out)
        else:
            for v in e.values():
                _ite_conds(v, out)
    elif isinstance(e, list):
        for x in e:
            _ite_conds(x, out)


def _mentions_len(e, pname: str) -> bool:
    """True iff `len(pname)` appears anywhere inside e."""
    if isinstance(e, dict):
        if e.get("op") == "len" and e.get("args") == [{"var": pname}]:
            return True
        return any(_mentions_len(v, pname) for v in e.values())
    if isinstance(e, list):
        return any(_mentions_len(x, pname) for x in e)
    return False


def _spec_fn_domain_context(f: dict) -> list[dict]:
    """SPEC.md gate 3 (2026-09-10 residual, fz_v1nested_150): a
    self-recursive spec_fun's own body-definedness lemma previously
    carried NO hypothesis at all (`context=[]` at its one call site in
    `emit()`), sound only when every `at`/`update` the body performs is
    ALREADY self-guarded on BOTH ends by its own `ite` condition --
    count_matches' own `count(s, x, n)` is (`(n<=0) || (n>len(s))` as ONE
    guard covers both the base case AND the out-of-range case at once, its
    OWN cond mentioning `len(s)` directly, so `defined(body)` reduces to
    TRUE unconditionally, no hypothesis needed) but rowsum(row, k)
    (`decreases k`, guarding only `k<=0`, its cond never mentioning
    `len(row)` at all) is not, measured directly:
    `t_wf_fz_v1nested_150_fn_rowsum`, an assert over UNCONSTRAINED row/k,
    failed ("assertion failed", row=Seq::empty(), k=5 a trivial
    countermodel) even though the REAL body, called only ever at
    0<=k<=len(row) (fz_v1nested_150's own loop invariant and its
    top-level ensures both establish exactly that, never anything wider),
    is perfectly well-defined in practice. The missing hint is exactly
    that relationship, derived from the spec_fun's OWN shape rather than
    any task's param names: for every seq-typed param the body actually
    reads/writes at an offset of `decreases` (`_walk_at_seq_params`)
    whose length its OWN `ite` conditions never already mention
    (`_mentions_len` false everywhere in `_ite_conds`), assume that
    param's length bounds `decreases` above -- narrowed to exactly the
    NOT-already-self-guarded case (rather than added unconditionally) so
    it stays a no-op, not merely a harmless one, wherever a spec_fun's own
    guard already covers it: measured directly, an EARLIER, unconditional
    version of this function changed count_matches' and digit_sum's
    committed `out/*.rs` (an extra `requires` neither needed), breaking
    the byte-identity regression check below; this narrower version adds
    nothing to either, restoring it. `0 <= decreases` alone is never
    added standalone either (probe150b.rs measured `k <= row.len()` by
    itself already sufficient -- the base-case ite arm already gives
    `k>0` for free in the recursive branch, so only the UPPER bound was
    ever missing)."""
    dec = f.get("decreases")
    ctx = []
    if dec is None:                     # a definition that never calls itself carries no measure to bound by
        return ctx
    seq_params = {p["name"] for p in f["params"] if p["type"] == "seq"}
    seen: set = set()
    _walk_at_seq_params(f["body"], seq_params, seen)
    conds: list = []
    _ite_conds(f["body"], conds)
    for pname in sorted(seen):
        if any(_mentions_len(c, pname) for c in conds):
            continue
        ctx.append({"op": "<=",
                     "args": [dec, {"op": "len", "args": [{"var": pname}]}]})
    return ctx


def subst(e: dict, m: dict) -> dict:
    """Capture-avoiding substitution over a t expression: each mapped name
    is replaced by a new name (str) or a whole t expression (dict)."""
    if "rat" in e:
        return e                                            # a real literal (SPEC.md "Exact rationals", 2026-10-06)
    if "var" in e:
        v = m.get(e["var"])
        if v is None:
            return e
        return {"var": v} if isinstance(v, str) else v
    if "int" in e or "bool" in e or "_seq" in e or "_nested_seq" in e or "_set" in e:
        return e
    if "ite" in e:
        c = e["ite"]
        return {"ite": {"cond": subst(c["cond"], m),
                        "then": subst(c["then"], m),
                        "else": subst(c["else"], m)}}
    if "call" in e:
        c = e["call"]
        return {"call": {"fun": c["fun"],
                         "args": [subst(a, m) for a in c["args"]]}}
    if "forall" in e or "exists" in e:
        kind = "forall" if "forall" in e else "exists"
        q = e[kind]
        inner = {k: v for k, v in m.items() if k != q["var"]}
        if "in" in q:
            return {kind: {"var": q["var"], "in": subst(q["in"], m), "body": subst(q["body"], inner)}}
        return {kind: {"var": q["var"], "lo": subst(q["lo"], m),
                       "hi": subst(q["hi"], m),
                       "body": subst(q["body"], inner)}}
    if "lam" in e:
        # SPEC.md "Higher-order calls (v1)" (2026-10-06): a lambda's own parameters are bound in its body
        lv = e["lam"]["vars"]
        inner = {k: v for k, v in m.items() if k not in lv}
        return {"lam": {"vars": lv, "body": subst(e["lam"]["body"], inner)}}
    if "comp" in e:
        c = e["comp"]   # SPEC.md "Comprehensions (v1)": the bound variable scopes over cond and body
        inner = {k: v for k, v in m.items() if k != c["var"]}
        out = {"var": c["var"], "cond": subst(c["cond"], inner), "body": subst(c["body"], inner)}
        if "seq" in c:
            out["seq"] = subst(c["seq"], m)
        else:
            out["lo"], out["hi"] = subst(c["lo"], m), subst(c["hi"], m)
        return {"comp": out}
    if "ctor" in e:
        c = e["ctor"]
        return {"ctor": {"dtype": c["dtype"], "name": c["name"],
                         "args": [subst(a, m) for a in c.get("args", [])]}}
    if "field" in e:
        return {"field": {"of": subst(e["field"]["of"], m), "name": e["field"]["name"]}}
    if "frame" in e:
        f = e["frame"]                      # SPEC.md "Memory (v1)": the address is bound in the guard
        inner = {k: v for k, v in m.items() if k != f["addr"]}
        return {"frame": {"addr": f["addr"], "guard": subst(f["guard"], inner),
                          "deps": [subst(x, m) for x in f["deps"]],
                          "cur": subst(f["cur"], m), "orig": subst(f["orig"], m)}}
    if "match" in e:
        mm = e["match"]
        return {"match": {
            "scrutinee": subst(mm["scrutinee"], m),
            "arms": [{"ctor": a["ctor"], "binders": a.get("binders", []),
                      "body": subst(a["body"],
                                   {k: v for k, v in m.items()
                                    if k not in a.get("binders", [])})}
                     for a in mm["arms"]]}}
    if e.get("op") in ("seq", "set", "mapdisp") and not e.get("args"):
        return e                                # an empty display: _EMPTIES knows its type by this very node
    return {"op": e["op"], "args": [subst(a, m) for a in e.get("args", [])]}


def _is_dt_field(f: dict) -> bool:
    """A field of a datatype type, which a Rust enum holds as Box<D> (SPEC.md "Datatypes (v3): recursion")."""
    return isinstance(f.get("type"), dict) and "datatype" in f["type"]


def _ctor_fields(dtype: str, cname: str) -> list:
    d = _SCOPE_DTYPES.get(dtype) or {}
    return next((c.get("fields") or [] for c in d.get("ctors", []) if c["name"] == cname), [])


def _arm_fields(arms: list) -> dict:
    """Constructor name -> its fields, for the datatype whose constructors these arms name."""
    names = {a["ctor"] for a in arms}
    for d in _SCOPE_DTYPES.values():
        ctors = {c["name"]: c for c in d.get("ctors", [])}
        if names <= set(ctors):
            return {n: ctors[n].get("fields") or [] for n in ctors}
    return {}


def _reads_var(e, name: str) -> bool:
    if isinstance(e, dict):
        if e.get("var") == name:
            return True
        return any(_reads_var(v, name) for v in e.values())
    if isinstance(e, list):
        return any(_reads_var(v, name) for v in e)
    return False


def _arm_head(a: dict, fields: list) -> tuple[str, str]:
    """An arm's pattern and the lets that read its boxed binders: a datatype field is a Box<D>, bound under a fresh
    name and read as `let b = *t_box_b;`, so the arm body prints unchanged (measured 2026-10-07: Verus accepts a
    recursive call on such a let-bound value under `decreases`, and rejects one on the Box itself, E0308)."""
    binders = a.get("binders") or []
    pats, lets = [], []
    for b, f in zip(binders, fields):
        if _is_dt_field(f):
            pats.append(f"t_box_{b}")
            if _reads_var(a["body"], b):
                lets.append(f"let {b} = *t_box_{b}; ")
        else:
            pats.append(b)
    return _vctor(a["ctor"]) + (f"({', '.join(pats)})" if binders else ""), "".join(lets)


def _vctor(c: str) -> str:
    """A variant's name in a pattern: bare (the glob import puts it in scope), or `D::D` for a constructor named like
    its own datatype, which the import leaves out (SPEC.md "Datatypes (v2): fields")."""
    d = _SCOPE_DTYPES.get(c)
    if d is not None and any(ct["name"] == c for ct in d.get("ctors", [])):
        return f"{c}::{c}"
    return c


def _calls(e: dict, name: str) -> bool:
    if "call" in e:
        c = e["call"]
        if c["fun"] == name:
            return True
        return any(_calls(a, name) for a in c["args"])
    if "ite" in e:
        c = e["ite"]
        return any(_calls(c[k], name) for k in ("cond", "then", "else"))
    if "forall" in e or "exists" in e:
        q = e.get("forall") or e.get("exists")
        return any(_calls(q[k], name) for k in ("lo", "hi", "in", "body") if k in q)
    if "ctor" in e:
        return any(_calls(a, name) for a in e["ctor"].get("args", []))
    if "field" in e:
        return _calls(e["field"]["of"], name)
    if "match" in e:
        m = e["match"]
        return (_calls(m["scrutinee"], name)
                or any(_calls(a["body"], name) for a in m["arms"]))
    return any(_calls(a, name) for a in e.get("args", []))


def _body_calls(body: list, name: str) -> bool:
    for s in body:
        if "assign" in s and _calls(s["assign"][1], name):
            return True
        if "return" in s and _calls(s["return"][1], name):
            return True
        if "var" in s and _calls(s["var"]["init"], name):
            return True
        if "if" in s:
            c = s["if"]
            if (_calls(c["cond"], name) or _body_calls(c["then"], name)
                    or _body_calls(c["else"], name)):
                return True
        if "while" in s:
            w = s["while"]
            if (_calls(w["cond"], name) or _calls(w["decreases"], name)
                    or any(_calls(i, name) for i in w.get("invariants", []))
                    or _body_calls(w["body"], name)):
                return True
    return False


def _assigned(body: list) -> set:
    # 2026-09-08 (SPEC.md "Early exit"): deliberately no `return` case. This
    # set feeds `loop()`'s choice of which scope names are ordinary loop
    # STATE, threaded through the recursive helper's arguments every
    # iteration. A `return`'s target is not that: it is produced at most
    # once, on the exit path, and `loop()` carries it through a separate
    # wrapped-result slot (see `_may_return` below), never as per-iteration
    # state. Folding it in here would double up the two mechanisms.
    out = set()
    for s in body:
        if "assign" in s:
            out.add(s["assign"][0])
        elif "if" in s:
            out |= _assigned(s["if"]["then"]) | _assigned(s["if"]["else"])
        elif "while" in s:
            out |= _assigned(s["while"]["body"])
    return out


def _declared(body: list) -> set:
    out = set()
    for s in body:
        if "var" in s:
            out.add(s["var"]["name"])
        elif "if" in s:
            out |= _declared(s["if"]["then"]) | _declared(s["if"]["else"])
        elif "while" in s:
            out |= _declared(s["while"]["body"])
    return out


def _always_returns(body: list) -> bool:
    """True iff every control-flow path through `body` reaches a `return`
    before falling off the end of the list (2026-09-14, ROADMAP 16.2
    verus-refusal item). A statement list "always returns" when it ends
    (possibly after statements with no effect on that fact) in either a
    bare `return` or an `if` whose `then` AND `else` both always return;
    a `while` never counts on its own (its guard can be false on entry,
    so control can fall through it even when its own body always
    returns). Used only to decide whether a collapse-if twin's loop --
    one whose body assigns no in-scope variable at all (`loop()`'s own
    `state` is empty) -- can still be lowered soundly: such a loop is
    otherwise indistinguishable from a no-op (if it can fall through
    without returning, looping again changes nothing, forever, whenever
    the guard is still true) UNLESS every path through one execution of
    the body is guaranteed to return, in which case the loop runs at
    most once and never actually iterates."""
    for s in body:
        if "return" in s:
            return True
        if "if" in s:
            if _always_returns(s["if"]["then"]) and _always_returns(s["if"].get("else") or []):
                return True
    return False


def _may_return(body: list) -> bool:
    """True iff `body` contains a `return` (SPEC.md "Early exit",
    2026-09-08), directly, inside an `if` branch, or inside a nested
    `while`'s body. The nested-loop case matters: a nested loop that may
    return already wraps ITS OWN result (see `loop()`), so the loop
    enclosing it also needs the wrapped-result treatment purely to
    propagate that outward, even though no `return` sits directly in its
    own body."""
    for s in body:
        if "return" in s:
            return True
        if "if" in s:
            if _may_return(s["if"]["then"]) or _may_return(s["if"].get("else") or []):
                return True
        if "while" in s:
            if _may_return(s["while"]["body"]):
                return True
    return False


# ------------------------------------------------------------------ v1 path

def _has_nonlinear(e: dict) -> bool:
    """True iff e contains a product of two non-literal factors, the shape
    Verus's default solver profile (nonlinear arithmetic off, measured:
    sum_upto's invariant preservation fails without help) cannot decide."""
    if "ite" in e:
        return any(_has_nonlinear(e["ite"][k]) for k in ("cond", "then", "else"))
    if "call" in e:
        return any(_has_nonlinear(a) for a in e["call"]["args"])
    if "forall" in e or "exists" in e:
        q = e.get("forall") or e.get("exists")
        return any(_has_nonlinear(q[k]) for k in ("lo", "hi", "in", "body") if k in q)
    if "op" in e:
        if e["op"] == "*":
            a, b = e["args"]
            if "int" not in a and "int" not in b:
                return True
        return any(_has_nonlinear(a) for a in e.get("args", []))
    return False


def _verus_sole_calls_nonlinear_specfn(e: dict, task: dict) -> bool:
    """2026-09-15 (verus-sole, sole-blocker row mfes_2021_..._8_sum, sweep
    r26). `_has_nonlinear` reads only e's OWN operators, so an invariant
    like `s == calcSum(i + 1)` -- a plain equality whose call ARGUMENT is
    linear -- reads as linear even where the CALLEE's own body is
    `(n_v*(n_v-1))/2`, genuinely nonlinear, and preserving the invariant
    across one iteration needs that closed form unfolded and combined
    (measured on the untouched lowering: verus's own message is
    "precondition not satisfied" on the recursive call, i.e. invariant
    preservation, not a postcondition or termination failure -- see
    loop()'s own `nl` computation, which this feeds). Walks the same
    shapes `_has_nonlinear` does, but at a `call` node checks the NAMED
    spec_fun's own body (by task["spec_funs"]) instead of the call's
    args, so a call to a genuinely linear spec_fun (every one of the 34
    committed verus tasks with a spec_fun) still reads as linear here."""
    specfns = {f["name"]: f for f in task.get("spec_funs", [])}

    def walk(x: dict) -> bool:
        if "call" in x:
            fn = x["call"]["fun"]
            if fn in specfns and _has_nonlinear(specfns[fn]["body"]):
                return True
            return any(walk(a) for a in x["call"]["args"])
        if "ite" in x:
            return any(walk(x["ite"][k]) for k in ("cond", "then", "else"))
        if "forall" in x or "exists" in x:
            q = x.get("forall") or x.get("exists")
            return any(walk(q[k]) for k in ("lo", "hi", "in", "body") if k in q)
        if "op" in x:
            return any(walk(a) for a in x.get("args", []))
        return False

    return walk(e)


def _verus_sole_zero_forced_var(invs: list, cond: dict) -> bool:
    """2026-09-15 (verus-sole, _verus_sole_post_loop_bridge's own gate,
    see its docstring for the regression this narrows away from). True
    iff the loop's guard is exactly `v > 0` for some variable v, and its
    invariant list contains, verbatim, `v >= 0` -- together these force
    v to the LITERAL 0 at loop exit (`v >= 0` and `!(v > 0)`), the one
    elimination step (substituting a proven-zero value into a nonlinear
    product) Verus's default profile cannot take unaided. Deliberately
    exact-match, not a general "is v provably constant" solver: broader
    matching is exactly what caused the regression this guard exists to
    avoid, and every row this file's own rows target (the mult pair)
    has precisely this shape."""
    if cond.get("op") != ">":
        return False
    args = cond.get("args", [])
    if len(args) != 2 or "var" not in args[0] or args[1] != {"int": 0}:
        return False
    v = args[0]["var"]
    return any(iv == {"op": ">=", "args": [{"var": v}, {"int": 0}]}
               for iv in invs)


def _sym(body: list, env: dict) -> dict | None:
    """Equational symbolic execution of a loop body: the effect of one
    iteration as a map from each variable to a t expression over the entry
    values, if-joins merged with ite. None when the body contains a nested
    while (its effect is not equational), or, 2026-09-08 (SPEC.md "Early
    exit"), a `return`: an iteration that can escape the loop entirely has
    no single equational post-state either, so the nonlinear_arith bridge
    in `loop()` is skipped and preservation is left to Verus unaided (an
    UNPROVED cell there is not a failure, just no committed task needs
    both a nonlinear invariant and a `return` in the same loop yet)."""
    env = dict(env)
    for s in body:
        if "assign" in s:
            n, e = s["assign"]
            env[n] = subst(e, env)
        elif "return" in s:
            return None
        elif "var" in s:
            v = s["var"]
            env[v["name"]] = subst(v["init"], env)
        elif "if" in s:
            c = subst(s["if"]["cond"], env)
            e1 = _sym(s["if"]["then"], env)
            e2 = _sym(s["if"]["else"], env)
            if e1 is None or e2 is None:
                return None
            env = {k: (e1[k] if e1[k] == e2[k] else
                       {"ite": {"cond": c, "then": e1[k], "else": e2[k]}})
                   for k in env}
        elif "while" in s:
            return None
    return env


def _prenex(e: dict, fresh) -> tuple[list[str], dict]:
    """Pull the foralls that defined() generated (they sit only in positive
    spine positions: conjuncts, guard consequents, ite branches, forall
    bodies) out to the front, renamed fresh, their [lo,hi) ranges turned
    into guards of the matrix. Sound because the binders are fresh and every
    hoisted forall is in a positive position. The point (measured): a
    definedness forall's body often has no function-application term, so
    Verus cannot infer a trigger for it, so hoisting the binder into the
    enclosing lemma's parameters removes the SMT quantifier entirely."""
    if "forall" in e:
        q = e["forall"]
        v = next(fresh)
        body = subst(q["body"], {q["var"]: v})
        bs, mat = _prenex(body, fresh)
        rng = ({"op": "in", "args": [{"var": v}, q["in"]]} if "in" in q else
               {"op": "and", "args": [
                   {"op": "<=", "args": [q["lo"], {"var": v}]},
                   {"op": "<", "args": [{"var": v}, q["hi"]]}]})
        return [v] + bs, {"op": "implies", "args": [rng, mat]}
    if "ite" in e:
        c = e["ite"]
        bt, tm = _prenex(c["then"], fresh)
        be, em = _prenex(c["else"], fresh)
        if not bt and not be:
            return [], e
        return bt + be, {"ite": {"cond": c["cond"], "then": tm, "else": em}}
    if "op" in e and e["op"] == "and":
        bs, mats = [], []
        for a in e["args"]:
            b, m = _prenex(a, fresh)
            bs += b
            mats.append(m)
        return bs, {"op": "and", "args": mats}
    if "op" in e and e["op"] == "implies":
        p, q = e["args"]
        bs, qm = _prenex(q, fresh)
        if not bs:
            return [], e
        return bs, {"op": "implies", "args": [p, qm]}
    return [], e


def _div_mod_pairs(e: dict) -> list[tuple[dict, dict, dict | None]]:
    """Every distinct (x, y, guard) triple for a `div` or `mod` application
    anywhere in e, first-seen order, deduplicated by rendered Verus text (so
    `div(m, 10)` and a later `mod(m, 10)` in the same statement share one
    bridging fact, see _div_mod_law). `guard` is the path condition the
    application sits under (an `ite` branch, a later conjunct, a disjunct's
    negated predecessors, an implication's consequent) or None at the top: a
    bridge emitted outside its guard would demand `y != 0` where the source
    never divides, and fail a correct program; a quantifier's binders put the
    pair out of reach, so a pair under a binder is left to Verus alone."""
    seen: dict[tuple[str, str, str], tuple[dict, dict, dict | None]] = {}

    def under(path: list) -> dict | None:
        return _conj(path) if path else None

    def walk(n: dict, path: list) -> None:
        if "ite" in n:
            c = n["ite"]
            walk(c["cond"], path)
            walk(c["then"], path + [c["cond"]])
            walk(c["else"], path + [{"op": "not", "args": [c["cond"]]}])
            return
        if "call" in n:
            for a in n["call"]["args"]:
                walk(a, path)
            return
        if "forall" in n or "exists" in n:
            return
        if "op" in n:
            if n["op"] in ("div", "mod"):
                x, y = n["args"]
                g = under(path)
                seen.setdefault((expr(x), expr(y), expr(g) if g is not None else ""), (x, y, g))
            args = n.get("args", [])
            if n["op"] == "and":
                for i, a in enumerate(args):
                    walk(a, path + args[:i])
                return
            if n["op"] == "or":
                for i, a in enumerate(args):
                    walk(a, path + [{"op": "not", "args": [b]} for b in args[:i]])
                return
            if n["op"] == "implies" and len(args) == 2:
                walk(args[0], path)
                walk(args[1], path + [args[0]])
                return
            for a in args:
                walk(a, path)

    walk(e, [])
    return list(seen.values())


def _div_mod_law(x: dict, y: dict, ind: str, guard: dict | None = None) -> str:
    """The Euclidean defining identity `x == (x div y) * y + (x mod y)`,
    established by nonlinear_arith. Measured 2026-09-08: Verus's default
    solver profile (nonlinear arithmetic off) cannot discharge this
    unaided (probe_law.rs: `ensures x == (x/y)*y + (x%y)` with `requires
    y != 0` alone, postcondition not satisfied) because `(x/y)*y`
    multiplies two non-literal terms, but `by (nonlinear_arith) requires
    y != 0 { }` / `requires y != 0;` both close it (probe_law3.rs,
    probe_law4.rs). The range half of the law, `0 <= x%y` and
    `x%y < y || x%y < -y`, is native (probe_range.rs, 0 errors, no hint
    needed) so only the multiplicative identity is asserted here. Sound
    and task-independent: it is a fact about `/` and `%` themselves, true
    for every y != 0, and the `requires` premise is exactly the
    definedness obligation this div/mod already owes (SPEC.md, `defined()`
    above), so it can never smuggle in a task's own obligation as a
    hypothesis; Verus still has to prove that premise from ambient facts
    (measured, probe_law5.rs: dropping the ambient `y != 0` turns this
    into "requires not satisfied")."""
    ident = {"op": "==", "args": [x, {"op": "+", "args": [
        {"op": "*", "args": [{"op": "div", "args": [x, y]}, y]},
        {"op": "mod", "args": [x, y]}]}]}
    nz = {"op": "!=", "args": [y, {"int": 0}]}
    if guard is not None:           # the bridge, and its `y != 0` premise, only where the source divides
        inner = ind + "    "
        return (f"{ind}if {expr(guard)} {{\n"
                f"{inner}assert({expr(ident)}) by (nonlinear_arith)\n"
                f"{inner}    requires\n{inner}        {expr(nz)},\n"
                f"{inner};\n"
                f"{ind}}}")
    return (f"{ind}assert({expr(ident)}) by (nonlinear_arith)\n"
            f"{ind}    requires\n{ind}        {expr(nz)},\n"
            f"{ind};")


def _dummy(ty) -> str:
    """A throwaway literal of t type `ty` (a base type name, or SPEC.md
    "Pairs" {"pair": [T1, T2]}), for the slot a wrapped loop helper's
    result (SPEC.md "Early exit", 2026-09-08) leaves unused: the return
    value when the call did not return, or the state tuple when it did.
    Its VALUE is never read (the ensures conditions each slot on the same
    flag that decided which one is meaningful); it only has to type-check.
    Takes the t-level type, not the resolved Verus string `_vty` produces,
    so a pair recurses into its own two components (always base types, no
    pair of pairs) and renders `(dummy1, dummy2)`, the same tuple literal
    `expr()`'s "pair" case emits. Built via `expr()` for the base cases so
    it picks up the same `_SUFFIX_INT` literal form (`0int`) v1 already
    emits everywhere else. (SPEC.md "Nested sequences", 2026-09-10):
    {"seq": "seq"} renders the empty nested seq, `expr()`'s own "_nested_seq"
    ground node with no rows -- the same choice `ty == "seq"` already makes
    one level down. Unexercised by either committed nested-seq task (neither
    carries a `return` inside a loop, the only slot this fills), named here
    by construction rather than left silent, same posture as this
    function's own pair-of-pair note before it."""
    if isinstance(ty, dict):
        if ty == {"seq": "seq"}:
            return expr({"_nested_seq": []})
        if "seq" in ty:
            # SPEC.md "Compositional types (v1)" (2026-10-06): the empty Seq of the element's Verus type.
            return f"Seq::<{_vty(ty['seq'])}>::empty()"
        if "set" in ty:
            return f"Set::<{_vty(ty['set'])}>::empty()"
        if "map" in ty:
            k, v = ty["map"]
            return f"Map::<{_vty(k)}, {_vty(v)}>::empty()"
        if "datatype" in ty:
            raise NotImplementedError(
                f"verus: no throwaway literal for the datatype {ty['datatype']!r} (an early return inside a "
                "loop whose result is a datatype), not lowered")
        if "tuple" in ty:
            return "(%s)" % ", ".join(_dummy(c) for c in ty["tuple"])
        t1, t2 = ty["pair"]
        return f"({_dummy(t1)}, {_dummy(t2)})"
    if ty == "int":
        return expr({"int": 0})
    if ty == "bool":
        return expr({"bool": False})
    if ty == "seq":
        return expr({"_seq": []})
    if ty == "set":
        return expr({"_set": []})   # SPEC.md "Finite sets" (2026-09-27)
    if ty == "table":
        return "(|t_x: int| 0int)"  # SPEC.md "Memory (v1)": a table that holds 0 everywhere
    raise ValueError(f"verus: no dummy literal for type {ty!r}")


# DIVISOR-BOUND LEMMA (2026-09-11, ROADMAP 16.2, divisor-bound item):
# dafny-synthesis isNonPrime (3) and isPrime (605) trial-divide `n` only up
# to `n div 2` (`cond: i <= n div 2`) while their own `ensures` quantifies
# the divisor over the WIDER range `[2, n)` -- the fact no stated invariant
# supplies is the number-theory lemma this family needs at the loop's
# exit: any `k` with `2 <= k < n` and `n % k == 0` satisfies `k <= n / 2`
# (`n == (n/k)*k`, and `n/k >= 2` since `k < n` rules out `n/k <= 1`, so
# `n >= 2*k`). Measured directly (`rust_verify` 0.2026.08.30.b432e82,
# `probe1.rs` this session): a plain `proof fn` for that fact, with the
# SAME `nonlinear_arith` bridge this file's own `_div_mod_law` already
# uses for every other div/mod obligation (assert the Euclidean identity
# first, by nonlinear_arith requiring the divisor nonzero, THEN the bound
# itself, by nonlinear_arith over that identity plus the ordinary
# hypotheses) -- verifies with no other assist.
#
# `_divisor_bound_target` recognizes the shape from the task's own AST
# (identical to `lower_fstar.py`'s own function of the same name, kept as
# a separate copy here since the two lowerings share no code -- see this
# file's own module docstring on that), so a task with none of it is
# untouched: an ensures `result == (forall|exists) k in [lo, N) . (N % k)
# RELOP 0`, a matching loop invariant of the SAME shape over `[lo, i)`
# (`i` the loop's own counter), and a guard `cond` exactly `i <= N div
# 2`. Where it matches, `loop()` (both call sites above) adds the derived
# exit-bound invariant `i <= N/2 + 1` and calls
# `t_divisor_bound_<task>` right at the loop's own normal (non-early-
# return) exit -- so every OTHER task's loop is byte-for-byte unchanged.
# Measured 2026-09-11: isNonPrime (3) and isPrime (605) move verus real
# unproved -> verified (twin unchanged, the twin ladder's own open item,
# not this column's -- `dafny_synthesis_task_id_3__isNonPrime` and
# `_605__isPrime` both read verus verified/unproved after, matching
# dafny's own verified/unsound reading on the same two).
def _quant_mod_relop(body):
    """`body` is `(N % k) RELOP 0` (RELOP "=="/"!="); returns `(N,
    k_name, RELOP)` or None. `k` must be a bare var, matching every task
    this targets."""
    if not (isinstance(body, dict) and body.get("op") in ("==", "!=")):
        return None
    args = body.get("args")
    if not (isinstance(args, list) and len(args) == 2):
        return None
    lhs, rhs = args
    if rhs != {"int": 0}:
        return None
    if not (isinstance(lhs, dict) and lhs.get("op") == "mod"):
        return None
    largs = lhs.get("args")
    if not (isinstance(largs, list) and len(largs) == 2):
        return None
    dividend, kexpr = largs
    if not (isinstance(kexpr, dict) and list(kexpr.keys()) == ["var"]):
        return None
    return dividend, kexpr["var"], body["op"]


def _result_eq_quant(e, ret: str):
    """`e` is `result == Quant(...)`; returns `(kind, quant_dict)` for
    kind in {"forall","exists"}, or None."""
    if not (isinstance(e, dict) and e.get("op") == "=="):
        return None
    args = e.get("args")
    if not (isinstance(args, list) and len(args) == 2):
        return None
    a, b = args
    if a == {"var": ret}:
        quant_holder = b
    elif b == {"var": ret}:
        quant_holder = a
    else:
        return None
    for kind in ("forall", "exists"):
        if kind in quant_holder:
            return kind, quant_holder[kind]
    return None


def _divisor_bound_target(task: dict, w: dict) -> dict | None:
    ret = task["returns"][0]["name"]
    for en in task.get("ensures", []):
        found = _result_eq_quant(en, ret)
        if found is None:
            continue
        kind, q = found
        rel = _quant_mod_relop(q.get("body"))
        if rel is None:
            continue
        dividend, _kname, relop = rel
        lo = q.get("lo")
        if lo is None:
            continue
        for iv in w.get("invariants", []):
            ifound = _result_eq_quant(iv, ret)
            if ifound is None:
                continue
            ikind, iq = ifound
            if ikind != kind or iq.get("lo") != lo:
                continue
            irel = _quant_mod_relop(iq.get("body"))
            if irel is None or irel[0] != dividend or irel[2] != relop:
                continue
            ihi = iq.get("hi")
            if not (isinstance(ihi, dict) and list(ihi.keys()) == ["var"]):
                continue
            i_name = ihi["var"]
            want_cond = {"op": "<=", "args": [
                {"var": i_name},
                {"op": "div", "args": [dividend, {"int": 2}]}]}
            if w.get("cond") != want_cond:
                continue
            return {"kind": kind, "relop": relop, "dividend": dividend,
                    "lo": lo, "i_name": i_name, "result": ret}
    return None


def _divisor_bound_verus_defs(task_name: str, plan: dict) -> str:
    n = expr(plan["dividend"])
    lo = expr(plan["lo"])
    i = plan["i_name"]
    half = f"t_divisor_le_half_{task_name}"
    bound = f"t_divisor_bound_{task_name}"
    half_def = (
        f"proof fn {half}(n: int, k: int)\n"
        "    requires\n"
        f"        n >= 2,\n"
        f"        {lo} <= k,\n"
        f"        k < n,\n"
        f"        n % k == 0,\n"
        "    ensures\n"
        f"        k <= n / 2,\n"
        "{\n"
        "    assert(k != 0);\n"
        "    assert(n == (n / k) * k + n % k) by (nonlinear_arith)\n"
        "        requires\n"
        "            k != 0,\n"
        "    ;\n"
        "    assert(k <= n / 2) by (nonlinear_arith)\n"
        "        requires\n"
        f"            n >= 2,\n"
        f"            {lo} <= k,\n"
        f"            k < n,\n"
        f"            n % k == 0,\n"
        "            n == (n / k) * k + n % k,\n"
        "    ;\n"
        "}\n\n")
    pos = "!= 0" if plan["relop"] == "!=" else "== 0"
    neg = "== 0" if plan["relop"] == "!=" else "!= 0"

    def _forall_block(rel: str) -> str:
        return (
            f"        assert forall |k: int| #![trigger (n % k)] "
            f"({lo} <= k && k < n) implies (n % k {rel}) by {{\n"
            f"            if k < {i} {{\n"
            f"                assert(n % k {rel});\n"
            "            } else {\n"
            f"                if n % k == 0 {{\n"
            f"                    {half}(n, k);\n"
            "                }\n"
            "            }\n"
            "        }\n")

    def _exists_block(rel: str) -> str:
        return (
            f"        let {ivar} = choose |{ivar}: int| "
            f"#![trigger (n % {ivar})] ({lo} <= {ivar} && {ivar} < {i}) "
            f"&& (n % {ivar} {rel});\n"
            f"        assert({lo} <= {ivar} && {ivar} < n && n % {ivar} {rel});\n"
            f"        assert(exists |k: int| #![trigger (n % k)] "
            f"({lo} <= k && k < n) && (n % k {rel}));\n")
    ivar = "k_v"
    if plan["kind"] == "forall":
        # forall-not-a-divisor family (isPrime): true means "still no
        # divisor found" (widen the forall directly); false means a
        # divisor WAS found in [lo, i) (`neg`, i.e. `n % k_v == 0`), so
        # the exists-widen direction uses `neg`, not `pos`.
        result_true_block = _forall_block(pos)
        result_false_block = _exists_block(neg)
        quant_txt = (
            f"forall|k_v: int| #![trigger (n % k_v)] "
            f"(({lo} <= k_v) && (k_v < {i})) ==> ((n % k_v) {pos})")
        quant_full_txt = (
            f"forall|k: int| #![trigger (n % k)] "
            f"(({lo} <= k) && (k < n)) ==> ((n % k) {pos})")
    else:
        # exists-a-divisor family (isNonPrime): true means a divisor WAS
        # found in [lo, i) (`pos`, `n % k_v == 0`), widen directly; false
        # means none found (`neg`, the forall-not-a-divisor direction).
        result_true_block = _exists_block(pos)
        result_false_block = _forall_block(neg)
        quant_txt = (
            f"exists|k_v: int| #![trigger (n % k_v)] "
            f"(({lo} <= k_v) && (k_v < {i})) && ((n % k_v) {pos})")
        quant_full_txt = (
            f"exists|k: int| #![trigger (n % k)] "
            f"(({lo} <= k) && (k < n)) && ((n % k) {pos})")
    bound_def = (
        f"proof fn {bound}(n: int, {i}: int, result: bool)\n"
        "    requires\n"
        f"        n >= 2,\n"
        f"        {lo} <= {i},\n"
        f"        {i} <= (n / 2) + 1,\n"
        f"        !({i} <= n / 2),\n"
        f"        result == ({quant_txt}),\n"
        "    ensures\n"
        f"        result == ({quant_full_txt}),\n"
        "{\n"
        "    if result {\n"
        f"{result_true_block}"
        "    } else {\n"
        f"{result_false_block}"
        "    }\n"
        "}\n")
    return half_def + bound_def


# EXISTENTIAL-CARRY BRIDGE (2026-09-15, ROADMAP 16.2, verus-closure item,
# sweep r26's five spec_fn-in-executable-position rows named in wave P's
# own docstring note above: 412 removeOddNumbers, 426 filterOddNumbers,
# 436 findNegativeNumbers, 554 findOddNumbers, 629 findEvenNumbers). All
# five share ONE loop shape: a filter loop appending `src[ctr]` onto a
# result seq `dst` exactly when `pred(src[ctr])` holds, with an invariant
# `forall k in [0, ctr): pred(src[k]) ==> exists w in [0, dst.len()):
# dst[w] == src[k]` (SPEC.md's own witness-membership shape, the mirror of
# the OTHER direction's invariant that the wf lemma machinery already
# proves for free). Wave P measured (this file's docstring above) that a
# bare prefix-preservation assert (`dst[j] == t_old_dst[j]` for `j <
# t_old_dst.len()`) is NOT enough to re-derive this invariant across one
# iteration at the recursive tail call: the witness for the JUST-PROCESSED
# element `src[t_old_ctr]` (index `t_old_ctr`, newly in scope of `k < ctr`
# now that `ctr` grew by one) needs its OWN proof, since it is not covered
# by shifting an old witness forward at all.
#
# `_verus_closure_carry_target` recognizes this exact shape structurally
# (never fires on a general shape it cannot fully verify): the invariant's
# `exists` and the loop body's own `if`/`assign` pair must match a fixed
# skeleton with `src` a read-only (never-assigned) name and `ctr`/`dst`
# both loop state; nothing here MODIFIES the task's own invariant or
# `ensures`, it only supplies the missing intermediate proof step, exactly
# the same posture as the nonlinear_arith `bridge` above (never removes an
# obligation, only closes one Verus's own quantifier heuristics could not
# find alone) and the (2026-09-11) `ro_facts` addition in `loop()` below.
#
# The proof `_verus_closure_carry_assert` emits is a plain case split on
# `k < t_old_ctr` (the OLD invariant instance, extracted via Verus's
# `choose` from the OLD `dst`, then carried across the seq `+` append by a
# concrete-index prefix-preservation fact -- Verus's own `Seq::add`
# definition unfolds this automatically for a ground index) versus `k ==
# t_old_ctr` (the just-processed element: `pred` holding at it, combined
# with the fact that `evenList`'s OWN append happens under precisely the
# same `pred` test, one line earlier in the SAME helper body, means the
# witness is exactly `t_old_dst.len()`, the newly appended element's own
# index). Measured directly (`verus <file>.rs`) on 629 findEvenNumbers
# with this exact block hand-inserted before the recursive tail call:
# 0 errors (probe at /tmp/629_test.rs, this session). See `loop()`'s own
# `carry` wiring below for where it is spliced in (right before the
# recursive call, alongside the nonlinear `bridge`) and its own `old_lets`
# analogue (`carry_pre`, unconditional -- a second `let t_old_v = v;` for
# a name the nonlinear branch already declared is harmless shadowing, not
# an error, so no cross-branch bookkeeping is needed to avoid it).
def _is_at(node, seqname: str, idxname: str) -> bool:
    return (isinstance(node, dict) and node.get("op") == "at"
            and isinstance(node.get("args"), list) and len(node["args"]) == 2
            and isinstance(node["args"][0], dict)
            and node["args"][0].get("var") == seqname
            and isinstance(node["args"][1], dict)
            and node["args"][1].get("var") == idxname)


def _verus_closure_carry_target(w: dict, invs: list, ro: list,
                                 state: list) -> dict | None:
    for iv in invs:
        f = iv.get("forall")
        if not f or f.get("lo") != {"int": 0}:
            continue
        hi = f.get("hi")
        if not (isinstance(hi, dict) and list(hi.keys()) == ["var"]
                and hi["var"] in state):
            continue
        ctr = hi["var"]
        kvar = f.get("var")
        body = f.get("body")
        if not (isinstance(body, dict) and body.get("op") == "implies"):
            continue
        args = body.get("args") or []
        if len(args) != 2:
            continue
        pred, exi = args
        call = pred.get("call") if isinstance(pred, dict) else None
        if not call:
            continue
        fname = call.get("fun")
        cargs = call.get("args") or []
        if len(cargs) != 1 or not isinstance(cargs[0], dict):
            continue
        at0 = cargs[0]
        if at0.get("op") != "at" or len(at0.get("args", [])) != 2:
            continue
        srcnode, kn = at0["args"]
        if not (isinstance(srcnode, dict) and srcnode.get("var") in ro):
            continue
        src = srcnode["var"]
        if not (isinstance(kn, dict) and kn.get("var") == kvar):
            continue
        ex = exi.get("exists") if isinstance(exi, dict) else None
        if not ex or ex.get("lo") != {"int": 0}:
            continue
        exhi = ex.get("hi")
        if not (isinstance(exhi, dict) and exhi.get("op") == "len"
                and len(exhi.get("args", [])) == 1):
            continue
        dstnode = exhi["args"][0]
        if not (isinstance(dstnode, dict) and dstnode.get("var") in state):
            continue
        dst = dstnode["var"]
        wvar = ex.get("var")
        exbody = ex.get("body")
        if not (isinstance(exbody, dict) and exbody.get("op") == "=="
                and len(exbody.get("args", [])) == 2):
            continue
        a, b = exbody["args"]
        if not (_is_at(a, dst, wvar) and _is_at(b, src, kvar)):
            continue

        body_stmts = w.get("body", [])
        if len(body_stmts) != 2:
            continue
        s0, s1 = body_stmts
        ifn = s0.get("if") if isinstance(s0, dict) else None
        if not ifn or ifn.get("else"):
            continue
        cond = ifn.get("cond")
        condcall = cond.get("call") if isinstance(cond, dict) else None
        if not condcall or condcall.get("fun") != fname:
            continue
        condargs = condcall.get("args") or []
        if len(condargs) != 1 or not _is_at(condargs[0], src, ctr):
            continue
        then = ifn.get("then") or []
        if len(then) != 1:
            continue
        asg = then[0].get("assign") if isinstance(then[0], dict) else None
        if not asg or asg[0] != dst:
            continue
        rhs = asg[1]
        if not (isinstance(rhs, dict) and rhs.get("op") == "+"
                and len(rhs.get("args", [])) == 2):
            continue
        left, right = rhs["args"]
        if not (isinstance(left, dict) and left.get("var") == dst):
            continue
        if not (isinstance(right, dict) and right.get("op") == "seq"
                and len(right.get("args", [])) == 1):
            continue
        if not _is_at(right["args"][0], src, ctr):
            continue
        asg1 = s1.get("assign") if isinstance(s1, dict) else None
        if not asg1 or asg1[0] != ctr:
            continue
        rhs1 = asg1[1]
        if not (isinstance(rhs1, dict) and rhs1.get("op") == "+"
                and len(rhs1.get("args", [])) == 2):
            continue
        r1a, r1b = rhs1["args"]
        if not (isinstance(r1a, dict) and r1a.get("var") == ctr):
            continue
        if not (isinstance(r1b, dict) and r1b.get("int") == 1):
            continue
        return {"ctr": ctr, "dst": dst, "src": src, "fname": fname,
                "kvar": kvar, "wvar": wvar}
    return None


def _verus_closure_carry_assert(c: dict) -> str:
    ctr, dst, src, fname = c["ctr"], c["dst"], c["src"], c["fname"]
    kvar, wvar = c["kvar"], c["wvar"]
    told_ctr, told_dst = f"t_old_{ctr}", f"t_old_{dst}"
    cw = f"t_cw_{kvar}"
    return (
        f"        assert forall|{kvar}: int| (0int) <= {kvar} && {kvar}"
        f" < {ctr}\n"
        f"        implies ({fname}({src}[{kvar}]) ==> exists|{wvar}: int|"
        f" (0int) <= {wvar} && {wvar} < ({dst}.len() as int) &&"
        f" {dst}[{wvar}] == {src}[{kvar}]) by {{\n"
        f"            if {fname}({src}[{kvar}]) {{\n"
        f"                if {kvar} < {told_ctr} {{\n"
        f"                    assert((0int) <= {kvar} && {kvar}"
        f" < {told_ctr});\n"
        f"                    assert(exists|{wvar}: int| (0int) <= {wvar}"
        f" && {wvar} < ({told_dst}.len() as int) && {told_dst}[{wvar}]"
        f" == {src}[{kvar}]);\n"
        f"                    let {cw} = choose|{wvar}: int| (0int)"
        f" <= {wvar} && {wvar} < ({told_dst}.len() as int) &&"
        f" {told_dst}[{wvar}] == {src}[{kvar}];\n"
        f"                    assert({dst}[{cw}] == {told_dst}[{cw}]);\n"
        f"                    assert((0int) <= {cw} && {cw}"
        f" < ({dst}.len() as int));\n"
        f"                }} else {{\n"
        f"                    assert({kvar} == {told_ctr});\n"
        f"                    assert({dst}[({told_dst}.len() as int)]"
        f" == {src}[{told_ctr}]);\n"
        f"                    assert((0int) <= ({told_dst}.len() as int)"
        f" && ({told_dst}.len() as int) < ({dst}.len() as int));\n"
        f"                }}\n"
        f"            }}\n"
        f"        }}\n"
    )


def _mentions_call(e, names) -> bool:
    """True iff Expr `e` calls any function named in `names` (SPEC.md
    "Methods (v1)": the method names). A method is a `proof fn` here, so a
    call to one may appear only as a statement's whole right-hand side,
    never inside a spec-position expression (a `requires`, an `assert`,
    a `by (nonlinear_arith)` premise) -- and substituting a call's value
    into one would also hand the caller the callee's body, which the
    modular call rule forbids. Always False when `names` is empty, which
    is every task without methods."""
    return any(_calls(e, n) for n in names)


def _loop_self_calls(body: list, name: str) -> bool:
    """True iff some `while` under `body` calls `name` (its cond, its
    invariants, its decreases or its body, at any depth)."""
    for s in body:
        if "while" in s and _body_calls([s], name):
            return True
        if "if" in s and (_loop_self_calls(s["if"]["then"], name)
                          or _loop_self_calls(s["if"].get("else") or [], name)):
            return True
    return False


def _method_pseudo_task(task: dict, m: dict) -> dict:
    """One t method as the task-shaped dict `_V1` lowers: its own name,
    params, return, contract and body, the task's spec_funs (a method body
    and contract may call them). Mirrors lower_dafny.py's `_method_decl`."""
    pseudo = {"name": m["name"], "params": m["params"],
              "returns": m["returns"], "requires": m.get("requires", []),
              "ensures": m["ensures"], "body": m["body"],
              "spec_funs": task.get("spec_funs", [])}
    if "decreases" in m:
        pseudo["decreases"] = m["decreases"]
    return pseudo


class _V1:
    def __init__(self, task: dict, mnames: frozenset = frozenset()):
        self.task = task
        self.name = task["name"]
        # SPEC.md "Methods (v1)": the names of the task's methods, each
        # lowered to its own `proof fn` (see `emit`). Empty for every task
        # without methods, so every guard reading it is a no-op there.
        self.mnames = mnames
        # SPEC.md "Lemmas (v1)": each lemma's parameter types, filled by
        # `_lemmas` before any body is lowered.
        self.lemma_ptys: dict[str, list[str]] = {}
        self.helpers: list[str] = []   # loop helper proof fns
        self.wf: list[str] = []        # definedness (well-formedness) lemmas
        self.loop_ix = 0
        # 2026-09-11 (ROADMAP 16.2), name -> defining Expr for every
        # body-local `var` seen so far in `stmts` (appendArrayToSeq's own
        # `h`, `let h = a.len()`). See `loop()`'s own note at its read of
        # this dict for why it exists.
        self.local_inits: dict[str, dict] = {}

    # -- well-formedness lemmas ------------------------------------------
    def _wf_lemma(self, lname: str, params: list[tuple[str, str]],
                  context: list[dict], obligation: dict) -> None:
        if obligation == TRUE:
            return
        fresh = (f"t_q{i}" for i in range(1000))
        binders, obligation = _prenex(obligation, fresh)
        params = params + [(b, "int") for b in binders]
        ps = ", ".join(f"{n}: {t}" for n, t in params)
        req = ""
        if context:
            req = ("    requires\n        "
                   + ",\n        ".join(expr(c) for c in context) + ",\n")
        # SPEC.md "Sorting (v1)" (2026-10-06): a clause that indexes a sort owes `0 <= i < len(sort(s))`, which
        # needs the sort's facts stated first (t_sort_spec), here as beside a statement
        pre = "".join(f"    t_sort_spec({expr(a)});\n" for a in _sort_args([obligation] + list(context)))
        # SPEC.md "Datatypes (v3): recursion" (2026-10-07): a structurally recursive spec fn the obligation or its
        # context calls is revealed one level past the default, so a clause can read a field the earlier clauses
        # establish through it (BST zig: `res.val` is defined because view(res) == view(tree) is non-empty)
        pre += "".join(f"    reveal_with_fuel({f}, 2);\n" for f in _structural_rec_funs()
                       if _calls(obligation, f) or any(_calls(c, f) for c in context))
        self.wf.append(
            f"proof fn {lname}({ps})\n{req}"
            "{\n"
            f"{pre}"
            f"    assert({expr(obligation)});\n"
            "}\n")

    # -- statements ------------------------------------------------------
    def _assert_defined(self, e: dict, lines: list[str], ind: str) -> None:
        ob = defined(e)
        if ob != TRUE:
            lines.append(f"{ind}assert({expr(ob)});")
        for x, y, g in _div_mod_pairs(e):
            lines.append(_div_mod_law(x, y, ind, g))

    def _assert_nested_eq(self, e: dict, scope: dict, lines: list[str],
                           ind: str) -> None:
        """SPEC.md "Nested sequences" (2026-09-10) residual, see
        `_nested_eq_bridges`'s own docstring for the measurement: one
        `assert` per DISTINCT nested-seq `==`/`!=` this statement's value
        expression contains, each unlocking BOTH directions of the
        Seq<Seq<int>> extensionality Z3 needs and neither `_assert_defined`
        nor `defined()` otherwise supplies (this is not a definedness
        obligation -- `==` on two well-typed seqs is always defined -- it
        is a PROOF hint, so it lives beside `_assert_defined` rather than
        inside it)."""
        pairs: list = []
        _nested_eq_bridges(e, scope, pairs)
        seen: set = set()
        for a, b in pairs:
            sa, sb = expr(a), expr(b)
            if (sa, sb) in seen:
                continue
            seen.add((sa, sb))
            lines.append(f"{ind}assert(({sa} == {sb}) == ({sa} =~= {sb}));")

    def _nonlinear_ensures_bridge(self, ret_val: dict, ind: str) -> list[str]:
        """TOP-LEVEL NONLINEAR ENSURES (2026-09-10, module docstring's dated
        note below, hoareTripleReqEns: `k_p == (i+1)*(i+1)` given
        `k == i*i`). LOOPS already bridges a nonlinear INVARIANT past
        Verus's default solver profile (nonlinear arithmetic off, module
        docstring "LOOPS") via `assert(...) by (nonlinear_arith) requires
        ...`; a nonlinear top-level `ensures` at the task's own return
        needs the identical escape hatch, just with no loop or symbolic
        post-state involved. Measured (pht2.rs/pht3.rs/pht4.rs): a bare
        `assert(goal)` (no hint) and `assert(goal) by (nonlinear_arith)`
        with NO requires clause, or with only the task's own `requires`
        restated but not the return's OWN value, all fail; substituting the
        return name in the ensures clause by its VALUE expression (this
        function's `ret_val`, so the goal reads e.g. `((k+2*i)+1) ==
        (i+1)*(i+1)` with no `k_p` left in it at all) and giving the
        task's own `requires` as the block's premises together suffice
        (pht4.rs, 0 errors) -- restating the return's own value as an
        EXTRA premise instead (pht1.rs) also works but is unnecessary, so
        this takes the simpler form. Called from the two places a
        task-level return happens: `stmts`'s "return" case (`wrap is
        None`, `ret_val` = the returned expression itself, exactly what
        Verus's own ensures check substitutes there too) and `emit`'s
        trailing `{rname}` (`ret_val` = `_sym`'s closed form for the
        return name over the whole body -- None, skipped there, when the
        body contains a `return` or `while`, per `_sym`'s own docstring;
        a body with an explicit `return` is covered at that return
        instead, never both). Only fires per ensures clause that
        `_has_nonlinear` flags, so every previously committed task (none
        of whose ensures multiplies two non-literal factors) emits none of
        this and is unaffected.

        Skipped ENTIRELY (`_div_mod_pairs(ret_val)` nonempty) when the
        returned value itself contains a `div`/`mod` application: measured
        on remainder and divmod_pair, both committed BEFORE this task and
        both with a nonlinear top-level ensures restating the Euclidean
        identity (`x == (x/y)*y + r`) that `_div_mod_law` already bridges
        from the SAME statement's own `_assert_defined` call -- an earlier,
        unguarded version of this function added a SECOND, redundant
        nonlinear_arith assert there, changing both tasks' committed
        `out/*.rs` with no proof gained (caught by the byte-identity
        regression check below, both already verified without it); this
        guard leaves that existing mechanism as the only bridge for a
        div/mod-shaped identity and reserves this one for a PURE
        multiplication ensures like hoareTripleReqEns's, which has no
        div/mod anywhere in its body."""
        # SPEC.md "Comprehensions (v1)", "Sorting (v1)", "The library (v1)" (2026-10-06): a `by (nonlinear_arith)` block
        # sees no outside fact, so a return built from a comprehension, a sort or a library function (whose facts the
        # proof fn states as lemmas) must not be bridged here; its ensures is checked at the return with all facts
        if _mentions_comp_or_lib(ret_val):
            return []
        if _div_mod_pairs(ret_val):
            return []
        lines = []
        reqs = self.task.get("requires", [])
        rname = self.task["returns"][0]["name"]
        for en in self.task["ensures"]:
            # 2026-09-11 (ROADMAP 16.2): centeredHexagonalNumber's two
            # ensures are `result == 3*n*(n-1)+1` (nonlinear on its face)
            # and `result >= 0` (NOT nonlinear on its face -- no
            # multiplication anywhere in "result >= 0" itself). The second
            # clause's actual proof obligation is nonlinear only once
            # `result` is read back as the value the body actually
            # assigned (3*n*(n-1)+1 >= 0), so checking `_has_nonlinear` on
            # `en` before substitution missed it and Verus's default
            # (linear-only) profile could not discharge the postcondition.
            # Checking the SUBSTITUTED goal instead catches both shapes:
            # a nonlinear term already spelled out in the ensures (the
            # previous case, hoareTripleReqEns, unaffected since
            # substituting the return name there does not remove the
            # multiplication) and one hidden behind the return value
            # (centeredHexagonalNumber, newly caught). Measured: 86 moves
            # unproved -> verified.
            goal_e = subst(en, {rname: ret_val})
            if not _has_nonlinear(goal_e):
                continue
            goal = expr(goal_e)
            req_s = ""
            if reqs:
                req_s = (f"{ind}    requires\n{ind}        "
                         + f",\n{ind}        ".join(expr(r) for r in reqs)
                         + ",\n")
            lines.append(f"{ind}assert({goal}) by (nonlinear_arith)\n{req_s}{ind};")
        return lines

    def _strlib_ground_bridge(self, ret_val: dict, ind: str) -> list[str]:
        """CONCRETE STRING-LIBRARY LITERALS (2026-09-11, fz_p_str_tab,
        fz_p_str_lowernonletter). `STRLIB_PRELUDE`'s recursive spec fns
        (`t_str_split_ws_acc`, `t_str_lower`, ...) are proved terminating
        by their own `decreases`, but that gives the SMT solver only
        axiom-style unfolding, gated by Verus's default recursion fuel: a
        goal that needs the definition unrolled three or six times over a
        LITERAL (no param, no loop, nothing for induction to hang on) is
        exactly the case that fuel is too shallow for. Measured directly:
        fz_p_str_tab (3-element split, 2 levels of recursion down each
        branch) and fz_p_str_lowernonletter (a 6-element `lower`, 6 levels)
        both read `postcondition not satisfied` from verus itself with no
        further diagnostic, on a file where every other proof obligation
        (all 23 of them) already verifies.

        The fix already lives in this file for nonlinear arithmetic
        (`_nonlinear_ensures_bridge`, immediately above): hand the solver a
        `compute_only` goal instead of asking it to unfold axioms on its
        own. `compute_only` interprets the recursive spec fns GROUND, no
        SMT, no fuel limit, so it is exactly the right instrument here --
        but only when the goal has nothing left to substitute: `ret_val`
        (`_sym`'s closed form for the return name, called with an EMPTY
        env exactly as the nonlinear bridge's caller does) must contain no
        `var` at all, checked by `_is_ground` below. A task with params
        (str_countempty, str_findempty, str_splitempty: general over a
        parameter `s`) fails that check and gets no bridge line, unchanged
        -- proved a different way already (SPEC.md's own stated identity,
        no recursion unfolding needed), and none of the 5 byte-identity
        tasks (abs, gcd, sum_upto, count_vowels, reverse) call any STRLIB_OP
        at all, so this method never runs for them."""
        lines = []
        rname = self.task["returns"][0]["name"]
        for en in self.task["ensures"]:
            goal_expr = subst(en, {rname: ret_val})
            if not _is_ground(goal_expr):
                continue
            lines.append(f"{ind}assert({expr(goal_expr)}) by (compute_only);")
        return lines

    def stmts(self, body: list, scope: dict, ind: str,
              wrap: str | None = None) -> list[str]:
        """scope: ordered {name: (verus_type, mutable)}. Returns lines.

        `wrap` (SPEC.md "Early exit", 2026-09-08) is None when `body` runs
        directly in the task's own proof fn: a `return` there is a bare
        Verus `return value;`, ending the task exactly as it ends the
        interpreter's exec_body. Inside a loop helper whose body may
        return (`_may_return`), `wrap` is instead the Verus expression for
        THAT helper's own state tuple, so a `return` there emits
        `return (true, value, wrap);` -- the helper's wrapped result, see
        `loop()` -- and a nested loop's own wrapped result is re-wrapped
        the same way at its call site below."""
        lines: list[str] = []
        for s in body:
            if "assign" in s:
                name, e = s["assign"]
                assert name in scope and scope[name][1], \
                    f"assign to {name}, not a mutable name in scope"
                lines += _sort_lemma_lines(e, ind)
                self._assert_defined(e, lines, ind)
                self._assert_nested_eq(e, scope, lines, ind)
                lines.append(f"{ind}{name} = {expr(_vhoist(e, self.task['name']), scope[name][0])};")
            elif "return" in s:
                rname, e = s["return"]
                assert rname == self.task["returns"][0]["name"], \
                    f"return names {rname}, expected {self.task['returns'][0]['name']}"
                lines += _sort_lemma_lines(e, ind)
                self._assert_defined(e, lines, ind)
                self._assert_nested_eq(e, scope, lines, ind)
                rvty = _vty(self.task["returns"][0]["type"])
                if wrap is None:
                    lines += self._nonlinear_ensures_bridge(e, ind)
                    lines.append(f"{ind}return {expr(e, rvty)};")
                else:
                    lines.append(f"{ind}return (true, {expr(e, rvty)}, {wrap});")
            elif "var" in s:
                v = s["var"]
                lines += _sort_lemma_lines(v["init"], ind)
                self._assert_defined(v["init"], lines, ind)
                self._assert_nested_eq(v["init"], scope, lines, ind)
                vt = _vty(v["type"])
                scope[v["name"]] = (vt, True)
                # a method call's result is known only through the
                # callee's ensures, so it is never recorded as a defining
                # fact (`_ro_defining_facts` would restate it in a spec)
                if not _mentions_call(v["init"], self.mnames):
                    self.local_inits[v["name"]] = v["init"]
                lines.append(f"{ind}let mut {v['name']}: {vt}"
                             f" = {expr(v['init'], vt)};")
                if _uses_strlib(self.task):
                    base = _full_slice_copy_var(v["init"])
                    if base is not None:
                        lines.append(f"{ind}assert({v['name']} =~= {base});")
            elif "if" in s:
                c = s["if"]
                self._assert_defined(c["cond"], lines, ind)
                lines.append(f"{ind}if {expr(c['cond'])} {{")
                lines += self.stmts(c["then"], dict(scope), ind + "    ", wrap)
                if c["else"]:
                    lines.append(f"{ind}}} else {{")
                    lines += self.stmts(c["else"], dict(scope), ind + "    ", wrap)
                lines.append(f"{ind}}}")
            elif "while" in s:
                # 2026-09-15 (verus-sole, dated note in module docstring
                # below): `task_final` marks a `while` that is the LAST
                # statement of the task's own top-level body (never
                # nested under an `if`, never itself inside another
                # loop's helper) -- the shape verus_sole_post_loop_bridge
                # needs (see its own docstring) to know the state
                # variables it observes right after this call really are
                # the task's own final values, nothing further computed.
                # `ind == "    "` is exactly emit()'s own top-level
                # indent (its one call to `stmts(body, scope, "    ")`);
                # a nested `if` or `while` always recurses one level
                # deeper (`ind + "    "`), so this is false for every
                # other call site without threading a separate flag.
                is_last = s is body[-1]
                lines += self.loop(s["while"], scope, ind, wrap,
                                    task_final=(is_last and wrap is None
                                                and ind == "    "))
            elif "lemma" in s:
                # SPEC.md "Lemmas (v1)": a call of the lemma's `proof fn`;
                # Verus owes its requires here and gives its ensures.
                c = s["lemma"]
                ptys = self.lemma_ptys[c["name"]]
                for a in c["args"]:
                    self._assert_defined(a, lines, ind)
                args = ", ".join(expr(a, t) for a, t in zip(c["args"], ptys))
                lines.append(f"{ind}{c['name']}({args});")
            else:
                raise ValueError(f"t v1 -> verus: unknown statement {s!r}")
        return lines

    # -- loops: proof mode has no while (measured), so the loop rule is  --
    # -- encoded as a recursive helper lemma; see module docstring.      --
    def loop(self, w: dict, scope: dict, ind: str,
             wrap: str | None = None, task_final: bool = False) -> list[str]:
        k = self.loop_ix
        self.loop_ix += 1
        invs = w.get("invariants", [])
        cond, dec = w["cond"], w["decreases"]

        # DIVISOR-BOUND EXIT WIDTH (2026-09-11, ROADMAP 16.2, divisor-bound
        # item, see `_divisor_bound_target`'s own docstring near
        # `t_divisor_bound_verus_defs` below): where the task matches the
        # trial-divide-to-half shape, the exit needs `i <= n/2 + 1` -- a
        # fact the task's own invariants never state but the loop body
        # implies (the recursive call only fires under the guard `i <=
        # n/2`, so the next `i` never exceeds `n/2 + 1`; the base case
        # `i == 2` satisfies it whenever `n >= 2`). Added here as an
        # ordinary EXTRA invariant, proved by the same invariant-
        # preservation VC every other invariant already gets (plain
        # linear arithmetic, no nonlinear_arith bridge needed) -- never a
        # task invariant, never weakening or restating one. A task with
        # no such shape gets `_divisor_bound_target` returning `None` and
        # this is a no-op, so every other loop's `invs` is unaffected.
        _dbt = _divisor_bound_target(self.task, w)
        if _dbt is not None:
            _n_bound = {"op": "+", "args": [
                {"op": "div", "args": [_dbt["dividend"], {"int": 2}]},
                {"int": 1}]}
            invs = invs + [{"op": "<=",
                             "args": [{"var": _dbt["i_name"]}, _n_bound]}]

        # GUARD DEFINEDNESS (2026-09-09, the residual COVERAGE-lifted-785.md
        # names: a `div`/`mod` in a loop guard -- `cond` or `decreases` --
        # is a definedness obligation neither of these two shared no-op
        # `TRUE` conditions the check used to require. `cond` and
        # `decreases` are each evaluated once per call of the recursive
        # helper below (`cond` by the `if` at its top, `decreases` by
        # Verus's own termination check over the same call), so their
        # combined obligation is asserted as the FIRST statement of the
        # helper body -- see `guard_pre` near the helper's own text --
        # which covers every evaluation, including the very first, since
        # even the outermost call site runs through this same body. That
        # assert is discharged from the helper's own `requires` (every
        # invariant already in scope there, see `req_clauses` below), the
        # identical mechanism an ordinary statement's `_assert_defined`
        # already uses; no separate wf lemma is needed since this is a
        # statement position, not a declarative one, and no call-site
        # change is needed either, since the assert lives inside the
        # callee. Trivial for every previously committed loop task
        # (`is_prime` included: its guard is `i * i <= n`, no div/mod) so
        # `guard_ob` there stays `TRUE` and nothing is emitted, keeping
        # `is_prime`, `first_even` and `tail` byte-identical.
        guard_ob = _conj([defined(cond), defined(dec)])
        guard_lines: list[str] = []
        if guard_ob != TRUE:
            guard_lines.append(f"    assert({expr(guard_ob)});")
        gd_pairs: dict[tuple[str, str], tuple[dict, dict]] = {}
        for e in (cond, dec):
            for x, y, g in _div_mod_pairs(e):
                gd_pairs.setdefault((expr(x), expr(y), expr(g) if g is not None else ""), (x, y, g))
        for x, y, g in gd_pairs.values():
            guard_lines.append(_div_mod_law(x, y, "    ", g))
        guard_pre = "".join(line + "\n" for line in guard_lines)

        # 2026-09-11 (ROADMAP 16.2, appendArrayToSeq/arrayToSeq/addLists/
        # squareElements/elementWiseDivide/getFirstElements/
        # smallestListLength/findSmallest -- all `invariant-drop#N`
        # cells this session measured verus unproved on). `h`, in
        # appendArrayToSeq's own body, is `let h = a.len();` -- a
        # body-local declared ONCE before the loop and never assigned
        # inside it, so `loop()` already threads it through as a
        # READ-ONLY helper parameter (below, in `ro`). What it carried
        # NO fact about is the relationship `h == a.len()` itself: the
        # task's own invariants state `i_v2 <= h` and separately
        # `i_v2 <= a.len()`, never `h == a.len()`, so the recursive
        # helper's `if (i_v2 < h) { assert(i_v2 < a.len()) ...`
        # (needed before indexing `a[i_v2]`) had no way to connect the
        # two and Verus reported "assertion failed" even though the
        # fact is true at every call (h is exactly as read-only as any
        # task param: computed once, in scope, never reassigned by the
        # loop). `_ro_defining_facts` recovers this the same way
        # `req_clauses`/`inv_ctx` already recover a task-level
        # `requires`: an EXTRA true premise threaded into the helper,
        # not a restatement of the task's own contract. Restricted to
        # locals whose initializer mentions only OTHER read-only names
        # (never a loop-state variable, which could actually change) so
        # every fact added is provably an invariant of the recursion,
        # not an assumption. Measured 2026-09-11: all eight cells above
        # move unproved -> verified/refuted.
        assigned = _assigned(w["body"]) - _declared(w["body"])
        state = [n for n in scope if scope[n][1] and n in assigned]
        ro = [n for n in scope if n not in state]
        # every name the whole task body assigns, not just this loop's: an enclosing loop's counter is
        # read-only here and still changes between calls (see _ro_defining_facts, 2026-09-18)
        ro_facts = _ro_defining_facts(ro, self.local_inits,
                                      _assigned(self.task.get("body", [])) - _declared([]))

        # invariant k may assume invariants 1..k-1 (SPEC.md definedness),
        # and, 2026-09-11 (ROADMAP 16.2, same cause as req_clauses below),
        # the task's own `requires`: an invariant's definedness can depend
        # on a read-only parameter fact true for the whole task (b[i]!=0
        # for every i, a.len()==b.len()) that is never itself restated as
        # an invariant. Without it the wf lemma for elementWiseDivision's
        # own invariant (forall k<i_v2, result[k]==a[k]/b[k], defined only
        # when b[k]!=0) had no way to see b[k]!=0 and Verus reported
        # "assertion failed" on the wf lemma even after req_clauses below
        # carried the same fact into the loop helper itself. Measured
        # 2026-09-11: elementWiseDivision, subtractSequences,
        # elementWiseSubtraction, multiplyElements, elementWiseModulo,
        # removeElement all needed this addition too (req_clauses alone
        # was not enough); harmless where unused, same reasoning as
        # req_clauses' own note.
        allvars = [(n, t) for n, (t, _m) in scope.items()]
        inv_ctx = list(self.task.get("requires", [])) + ro_facts
        for j, iv in enumerate(invs):
            self._wf_lemma(f"t_wf_{self.name}_l{k}_inv{j}", allvars,
                           inv_ctx + invs[:j], defined(iv))

        # 2026-09-14 (ROADMAP 16.2, verus-refusal item; measured on the
        # lifted-corpus row mfs_tmp_tmpmmnu354t_testes_anteriores_t2_ex5_
        # 2020_2__leq's verus twin, sweep r23 LOWER-ERROR at t/lower_verus.py
        # line 3575 before this note). A collapse-if twin (SPEC.md "The
        # twins") can flatten a loop body down to no assignment of any
        # in-scope variable at all -- here the twin's `if a[i]<b[i] ... else
        # if a[i]>b[i] ... else i=i+1` collapsed to a bare unconditional
        # `return result := true`, so `state` (`_assigned(body) -
        # _declared(body)`) is empty. That shape is sound to lower ONLY
        # when every path through one execution of the body is GUARANTEED
        # to return (`_always_returns`): the loop then runs at most once
        # (if the guard was true, the body always exits the task; if
        # false, the loop is skipped entirely), so the "loop again with
        # unchanged state, forever" non-termination that an empty `state`
        # would otherwise imply never arises -- the recursive helper's
        # tail call after the body is provably dead code (the body always
        # diverges through `return` first), Verus discharges it as
        # vacuous, and the row can genuinely reach VERIFIED/REFUTED
        # instead of only ever abstaining. Any OTHER empty-`state` shape
        # (no return at all, or a return on only some paths) is left
        # exactly as unsupported as before -- a loop with no state change
        # on a path that does not return would loop the identical state
        # forever whenever the guard holds again, which is not safe to
        # translate into a Verus recursive function with a real
        # `decreases` clause without inventing a fact the task never
        # stated, so it stays a named refusal.
        if not state and not _always_returns(w["body"]):
            raise NotImplementedError(
                "verus: collapse-if twin: loop body assigns no variable "
                "in scope")

        if len(state) == 1:
            state_ty = scope[state[0]][0]
            res_val = state[0]
        elif len(state) == 0:
            state_ty = "()"
            res_val = "()"
        else:
            state_ty = "(" + ", ".join(scope[v][0] for v in state) + ")"
            res_val = "(" + ", ".join(state) + ")"

        # EARLY EXIT (2026-09-08, SPEC.md "Early exit"). A `return` inside
        # this loop's body -- directly, in an `if`, or through a nested
        # loop's already-wrapped result -- means one call of the recursive
        # helper can end the whole TASK instead of one more iteration, so
        # its result can no longer be just the state tuple: it becomes
        # (t_res.0: bool, did this call return?; t_res.1: the task's return
        # value if so; t_res.2: the loop state tuple if not). The ensures
        # splits the same way: on the return branch the task owes its own
        # `ensures` (substituting the return name), never the invariants,
        # exactly as SPEC.md states; on the other branch it owes
        # invariants + negated guard as before. Measured (probe_ret_proof.rs,
        # 2026-09-08): Verus accepts a native `return` inside a recursive
        # `proof fn` and checks the ensures at that exit with no
        # loop-invariant obligation -- the same rule probe_ret_exec.rs shows
        # for a native `while` in an exec fn with a named return.
        may_ret = _may_return(w["body"])
        base = "t_res.2" if may_ret else "t_res"
        if len(state) == 1:
            m = {state[0]: base}
        else:
            m = {v: f"{base}.{j}" for j, v in enumerate(state)}
        for v_name, alias in m.items():
            if v_name in _SCOPE:
                _SCOPE[alias] = _SCOPE[v_name]   # SPEC.md "Maps (v1)" (2026-10-06): the result tuple's components keep
                                                 # their t types, so `_ty_of` reads a map state as a map in the ensures

        if may_ret:
            rname = self.task["returns"][0]["name"]
            rtty = self.task["returns"][0]["type"]
            rtype = _vty(rtty)
            res_ty = f"(bool, {rtype}, {state_ty})"
            m_ret = {rname: "t_res.1"}
            _SCOPE["t_res.1"] = rtty
            ens = ([f"t_res.0 ==> {expr(subst(en, m_ret))}"
                    for en in self.task["ensures"]]
                   + [f"(!t_res.0) ==> {expr(subst(iv, m))}" for iv in invs]
                   + [f"(!t_res.0) ==> (!{expr(subst(cond, m))})"])
            base_val = f"(false, {_dummy(rtty)}, {res_val})"
            # The return branch owes the task's OWN `ensures`, which may
            # read the task's `requires` (e.g. a bound on a parameter), so
            # those go into the helper's own requires alongside the
            # invariants; harmless when unused, since they hold at every
            # call site (established once at task entry, never reassigned).
            req_clauses = list(self.task.get("requires", [])) + ro_facts + invs
        else:
            res_ty = state_ty
            ens = ([expr(subst(i, m)) for i in invs]
                   + [f"(!{expr(subst(cond, m))})"])
            base_val = res_val
            # 2026-09-11 (ROADMAP 16.2, verus column): a loop body can carry
            # a proof obligation -- elementWiseDivision's b[i_v2] != 0
            # before the division, subtractSequences'/removeElement's
            # same-length index facts -- that follows only from the TASK's
            # own `requires` on a read-only parameter (a.len() == b.len(),
            # 0 <= k < s.len()), never restated as a loop invariant because
            # it is already true of every element, not just the ones seen
            # so far. The may_ret branch above already threads
            # self.task["requires"] into the helper for exactly this
            # reason; this branch used to omit it, so the recursive helper
            # had no way to know a precondition true at every call site
            # (ro parameters are never reassigned) and Verus reported
            # "assertion failed" for those obligations even though the
            # kernel had unconditionally true facts available at the
            # call. Measured 2026-09-11: elementWiseDivision (261),
            # subtractSequences (273), elementWiseSubtraction (282),
            # multiplyElements (445), elementWiseModulo (616) and
            # removeElement (610) all move unproved -> verified with this
            # one-line change; no other of the 34 committed verus cells
            # regresses (same requires were already true, just unused).
            req_clauses = list(self.task.get("requires", [])) + ro_facts + invs
        ens_s = ",\n        ".join(ens)

        hname = f"t_lp_{self.name}_{k}"
        ps = ", ".join(f"{n}: {scope[n][0]}" for n in ro + state)
        req = ""
        if req_clauses:
            req = ("    requires\n        "
                   + ",\n        ".join(expr(i) for i in req_clauses) + ",\n")

        # Invariants with nonlinear terms need Verus's sanctioned escape
        # hatch, assert ... by (nonlinear_arith) with explicit premises,
        # because the default solver profile has nonlinear arithmetic off
        # (measured; Dafny's does not). The premises are exactly t's
        # preservation rule: all invariants plus the guard at entry; the
        # conclusion is the invariant over the symbolic post-state. `_sym`
        # gives up (None) when the body may return, same as a nested while,
        # so this is skipped in that case; see `_sym`'s docstring.
        # 2026-09-15 (verus-sole, sole-blocker row mfes_2021_..._8_sum,
        # sweep r26): `_has_nonlinear` only looks at an invariant's OWN
        # operators, so `s == calcSum(i+1)` (a plain equality with a call
        # whose ARGUMENT is linear) reads as linear even though calcSum's
        # own body is `(n_v*(n_v-1))/2` -- preserving this invariant
        # across one iteration needs that closed form unfolded and
        # combined nonlinearly (measured: verus's own message on the
        # untouched lowering is "precondition not satisfied" on the
        # recursive call, i.e. invariant preservation, not a postcondition
        # or termination failure). `_verus_sole_calls_nonlinear_specfn`
        # catches this shape so the SAME bridge mechanism below (already
        # relied on by every other nonlinear invariant) fires for it too;
        # a task with no spec_fun, or whose spec_funs are all linear,
        # gets nothing extra from this (empty `task["spec_funs"]` or
        # `_has_nonlinear` false on every one), so no other committed
        # task changes.
        nl = [j for j, iv in enumerate(invs)
              if _has_nonlinear(iv)
              or _verus_sole_calls_nonlinear_specfn(iv, self.task)]
        old_lets, bridge = "", []
        if nl:
            entry = {v: {"var": f"t_old_{v}"} for v in state}
            env = _sym(w["body"], entry)
            if env is not None and any(_mentions_call(x, self.mnames)
                                       for x in env.values()):
                env = None   # a method result is not an equational value
            if env is not None:
                old_lets = "".join(f"    let t_old_{v} = {v};\n"
                                   for v in state)
                # 2026-09-11 (ROADMAP 16.2, squareElements): `ro_facts`
                # (e.g. `h == a.len()`) are never substituted by `entry`
                # -- they are about READ-ONLY names the loop body cannot
                # change, true identically before and after one
                # iteration -- so they are appended unsubstituted,
                # exactly like `invs`/`cond` are substituted because
                # THEY range over STATE. Without this, the goal's own
                # `a[t_old_i_v]` (an index bound by `h`, not directly by
                # `a.len()`) had no bridge from `h` to `a.len()` inside
                # this specific nonlinear_arith block (req_clauses/inv_ctx
                # above cover every OTHER obligation in the helper, but
                # this bridge builds its own separate `requires` list).
                prem = ",\n                ".join(
                    [expr(subst(p, entry)) for p in invs + [cond]]
                    + [expr(f) for f in ro_facts])
                bridge = [
                    f"        assert({expr(subst(invs[j], env))})"
                    " by (nonlinear_arith)\n"
                    f"            requires\n                {prem},\n"
                    "        ;"
                    for j in nl]
                # 2026-09-15 (verus-sole, sole-blocker row mroot1, sweep
                # r26): a nonlinear `decreases` (here `n - r*r`, the
                # exact shape a square-root loop needs) is checked by
                # Verus's OWN termination proof, a query the file has no
                # other hook into -- measured, "could not prove
                # termination" on the untouched lowering, with the
                # invariant-preservation bridge above already in place
                # and verifying on its own (2 verified, 1 error). Probed
                # directly (probe_mroot.rs, 2026-09-15): asserting the
                # exact strict-decrease inequality Verus's termination
                # check needs, by (nonlinear_arith) over the SAME
                # premises the invariant bridge above already uses (they
                # hold at the identical program point, immediately before
                # the recursive call), makes that fact a plain established
                # truth in the ambient context Verus's decreases check
                # then reads unaided -- 0 errors, termination and body
                # both. Fires only when `dec` itself is nonlinear
                # (`_has_nonlinear`); every other committed loop's
                # decreases is linear (a literal subtraction/sum of
                # variables) and gets nothing extra.
                if _has_nonlinear(dec):
                    bridge.append(
                        f"        assert(({expr(subst(dec, env))})"
                        f" < ({expr(subst(dec, entry))}))"
                        " by (nonlinear_arith)\n"
                        f"            requires\n                {prem},\n"
                        "        ;")

        # 2026-09-15 (ROADMAP 16.2, verus-closure item): `_verus_closure_
        # carry_target` above matches the exact filter-append/witness-
        # membership shape and returns None on anything else, so this
        # never fires outside the five rows it was measured on (429's
        # loop assigns two vars, has an early return, etc. all fall
        # through the structural match). Restricted to `not may_ret`
        # since the matched shape never contains a `return` (an early
        # return would need its own substitution into the assert, not
        # built here) and the assert must run on the FINAL `evenList`/
        # `i_v2` values, i.e. after `inner`'s own statements, exactly
        # where the nonlinear `bridge` above already runs.
        carry = None if may_ret else _verus_closure_carry_target(
            w, invs, ro, state)
        carry_pre = ""
        carry_bridge: list[str] = []
        if carry is not None:
            carry_pre = (f"    let t_old_{carry['ctr']} = {carry['ctr']};\n"
                         f"    let t_old_{carry['dst']} = {carry['dst']};\n")
            carry_bridge = [_verus_closure_carry_assert(carry)]

        hscope = {n: (scope[n][0], n in state) for n in ro + state}
        inner = (self.stmts(w["body"], hscope, "        ",
                             res_val if may_ret else None)
                 + bridge + carry_bridge)
        shadows = "".join(f"    let mut {v} = {v};\n" for v in state)
        args = ", ".join(ro + state)
        self.helpers.append(
            f"proof fn {hname}({ps}) -> (t_res: {res_ty})\n"
            f"{req}    ensures\n        {ens_s},\n"
            f"    decreases ({expr(dec)}) + (2int),\n"
            "{\n"
            + "".join(ln + "\n" for ln in _hof_lemma_lines("    "))   # SPEC.md "Higher-order calls (v1)"
            + "".join(ln + "\n" for ln in _comp_lemma_lines("    ", loop=True))   # PREDICT T45
            + f"{old_lets}{carry_pre}{shadows}{guard_pre}"
            f"    if {expr(cond)} {{\n"
            f"        assert(({expr(dec)}) >= 0);   // the source measure, before the +2 shift below\n"
            + "\n".join(inner) + "\n"
            f"        {hname}({args})\n"
            "    } else {\n"
            f"        {base_val}\n"
            "    }\n"
            "}\n")

        tmp = f"t_tmp{k}"
        lines = [f"{ind}let {tmp} = {hname}({args});"]
        if may_ret:
            if wrap is None:
                lines.append(f"{ind}if {tmp}.0 {{ return {tmp}.1; }}")
            else:
                lines.append(
                    f"{ind}if {tmp}.0 {{ return (true, {tmp}.1, {wrap}); }}")
            if len(state) == 1:
                lines.append(f"{ind}{state[0]} = {tmp}.2;")
            else:
                lines += [f"{ind}{v} = {tmp}.2.{j};" for j, v in enumerate(state)]
            # DIVISOR-BOUND CALL (2026-09-11, ROADMAP 16.2): reached only
            # when `t_tmp{k}.0` was false (the early return above already
            # took the other path), i.e. exactly the loop's own normal
            # exit -- the one place `result`/`i` carry only the `[lo, i)`
            # fact and the task's `ensures` needs the wider `[lo, n)`
            # one. `wrap is None` restricts this to the outermost loop
            # (every task this shape matches has exactly one, un-nested).
            if (wrap is None and _dbt is not None
                    and _dbt["result"] in state and _dbt["i_name"] in state):
                self.helpers.append(
                    _divisor_bound_verus_defs(self.name, _dbt))
                n_render = expr(_dbt["dividend"])
                lines.append(
                    f"{ind}t_divisor_bound_{self.name}"
                    f"({n_render}, {_dbt['i_name']}, {_dbt['result']});")
        else:
            if len(state) == 1:
                lines.append(f"{ind}{state[0]} = {tmp};")
            else:
                lines += [f"{ind}{v} = {tmp}.{j};" for j, v in enumerate(state)]
            if task_final:
                lines += self._verus_sole_post_loop_bridge(invs, cond, ind)
        return lines

    def _verus_sole_post_loop_bridge(self, invs: list, cond: dict,
                                      ind: str) -> list[str]:
        """2026-09-15 (verus-sole, sole-blocker rows formalmethods_..._ex1
        and metodos_formais_..._ex1/invariantes_multiplicador, sweep r26,
        both a multiplication loop of the SAME shape: `r` accumulates
        `x*y` while `m` counts `x` down to 0). LOOPS' own bridge (above)
        already re-establishes the loop's nonlinear invariant across one
        iteration, so the recursive helper itself verifies -- measured,
        both rows read "2 verified, 1 errors" on the untouched lowering,
        the ONE error a "postcondition not satisfied" on the TASK's own
        `ensures` (`r == x*y`), after the call, never inside the helper.
        The gap: the loop's ensures give the task `m >= 0`, `!(m > 0)`
        and `(m*n)+r == x*y` (Verus's ordinary postcondition propagation,
        no bridge needed for THAT), from which `m == 0` follows by plain
        linear arithmetic -- but substituting that into the nonlinear
        term `m*n` to reach `r == x*y` is exactly the kind of step
        Verus's default (nonlinear-off) profile cannot take unaided, the
        same gap LOOPS documents for the loop body itself, just now at
        the CALL SITE instead. Fixed the same way: an explicit `assert
        ... by (nonlinear_arith)` right after the state is copied back
        from the helper's result, with the loop's own exit facts (every
        invariant, verbatim -- they mention only the ACTUAL state names
        at this point, not helper-internal ones, so no `subst` is needed
        -- plus the negated guard) as its own premises, since a
        nonlinear_arith block sees only what its own `requires` states
        (module docstring, TOP-LEVEL NONLINEAR ENSURES). Restricted to a
        `while` that is the task's own LAST top-level statement
        (`task_final`, set by `stmts`'s "while" case) so this only ever
        runs once the state variables hold the task's true final values,
        never a nested or non-final loop's intermediate ones.

        NARROWED (2026-09-15, same day, measured regression): firing on
        every `_has_nonlinear` ensures after ANY task-final loop broke
        two of the 88 dafny_synthesis rows this file's own regression bar
        names -- task_id_267__sumOfSquaresOfFirstNOddNumbers and
        task_id_8__squareElements, both of which already verify with NO
        bridge (their final ensures is the loop's own invariant with one
        variable renamed by a plain equality -- k==n, a substitution any
        SMT congruence closure does for free, nonlinear-off or not) --
        wrapping their ALREADY-PROVING goal in a `nonlinear_arith` block
        made it FAIL instead ("assertion failed", verus's own message,
        measured directly): that block's weaker, premises-only solver
        does not get the same congruence machinery the ambient default
        profile already had. So this now fires only when
        `_verus_sole_zero_forced_var` finds the SPECIFIC shape the mult
        rows have and 267/squareElements do not: a state variable driven
        to the literal 0 by nothing more than an invariant `v >= 0` and
        the guard `v > 0` -- exactly the elimination step the default
        profile cannot do, never a plain rename. Measured: both mult
        rows unproved -> verified, both regressed rows verified (bridge
        no longer emitted for either, `.rs` byte-identical to before this
        item), no other of the 88 dafny_synthesis verus cells or the 34
        committed tasks changes (this item's own regression runs)."""
        if not _verus_sole_zero_forced_var(invs, cond):
            return []
        ensn = [en for en in self.task["ensures"] if _has_nonlinear(en)]
        if not ensn:
            return []
        prem = (",\n" + ind + "        ").join(
            [expr(iv) for iv in invs] + [f"!({expr(cond)})"])
        return [
            f"{ind}assert({expr(en)}) by (nonlinear_arith)\n"
            f"{ind}    requires\n{ind}        {prem},\n"
            f"{ind};"
            for en in ensn]

    # -- whole task ------------------------------------------------------
    def emit(self, body: list) -> str:
        task = self.task
        params = [(p["name"], _vty(p["type"])) for p in task["params"]]
        rname = task["returns"][0]["name"]
        rtype = _vty(task["returns"][0]["type"])
        reqs = task.get("requires", [])
        enss = task["ensures"]

        # spec fns and their (universal) definedness lemmas. SPEC.md gate 3
        # restricts a spec_fun's own params/result to "int"|"seq"/"int"|
        # "bool" (never a pair), so `_vty` here only ever resolves a base
        # type name; it is used anyway for one lookup path instead of two.
        spec_blocks = []
        for f in task.get("spec_funs", []):
            fps = ", ".join(f"{p['name']}: {_vty(p['type'])}"
                            for p in f["params"])
            if "decreases" in f and defined(f["decreases"]) != TRUE:
                raise NotImplementedError(
                    "verus: definedness obligation on spec_fun decreases "
                    "not implemented")
            measure = f"    decreases {expr(f['decreases'])},\n" if "decreases" in f else ""
            spec_blocks.append(
                f"spec fn {f['name']}({fps}) -> {_vty(f['result'])}\n"
                f"{measure}"
                "{\n"
                f"    {expr(f['body'])}\n"
                "}\n")
            body_ob = defined(f["body"])
            self._wf_lemma(f"t_wf_{self.name}_fn_{f['name']}",
                           [(p["name"], _vty(p["type"]))
                            for p in f["params"]],
                           _spec_fn_domain_context(f), body_ob)
            # what a call must establish: the lemma's own hypotheses (the invented domain) and the body's
            # definedness at the arguments; recorded after the lemma so the body's self-calls stay one level deep
            dom_ob = _conj(_spec_fn_domain_context(f) + [body_ob])
            if dom_ob != TRUE:
                _SPEC_FUN_DOMAIN[f["name"]] = ([p["name"] for p in f["params"]], dom_ob)

        lemma_blocks = self._lemmas()
        method_blocks, pseudos = self._methods()
        main = self._main_fn(body)

        strlib_blocks = [STRLIB_PRELUDE] if _uses_strlib(task) else []
        lib_blocks = (_lib_blocks(task, body) + _comp_blocks(task, body)   # SPEC.md "The library (v1)", "Comprehensions (v1)"
                      + _hof_blocks(task, body))                       # SPEC.md "Higher-order calls (v1)"
        rotate_blocks = ([ROTATE_PRELUDE]
                         if _rotate_witnesses(task)
                         or any(_rotate_witnesses(p) for p in pseudos)
                         else [])
        # SPEC.md "Datatypes (v1)" (2026-09-27): each declared datatype is
        # its own Rust enum (Rust reference "Enumerations"; v1 states
        # nullary/field-less constructors, "a field-less enum"), with
        # `#[derive(PartialEq, Eq)]` for the structural `==`/`!=` SPEC.md
        # gives it (measured, color.rs: a `proof fn` taking the enum,
        # `==` and an exhaustive `match` in its own ensures/body, 0
        # errors) and `use Dtype::*;` so a `match`'s arms print as bare
        # variant names (Rust reference: "Creates aliases to all
        # variants") without this file's expression printer having to
        # carry a type environment down to every `match` node just to
        # qualify them.
        datatype_blocks = []
        for d in task.get("datatypes", []):
            # SPEC.md "Datatypes (v2): fields" (2026-10-07): a constructor with fields is a tuple variant, the
            # shape this file's ctor and match printing already writes (`C(a, b)`, `C(x, y) => ...`); Verus guide,
            # "Enum": declared with round parentheses
            ctors = ", ".join(c["name"] + ("(" + ", ".join(f"Box<{_vty(f['type'])}>" if _is_dt_field(f)
                                                     else _vty(f["type"]) for f in c["fields"]) + ")"
                                           if c.get("fields") else "") for c in d["ctors"])
            # a constructor named like its datatype (a record, `datatype Point = Point(x: int, y: int)`) makes a
            # glob import ambiguous (rustc E0659, measured 2026-10-07): import the other variants only, and
            # `_vctor` spells that one qualified
            others = [c["name"] for c in d["ctors"] if c["name"] != d["name"]]
            if d["name"] in _VERUS_OWN_TYPES:
                raise NotImplementedError(
                    f"verus lowering: a datatype named {d['name']} would shadow vstd's own {d['name']}, which this "
                    f"lowering names (SPEC.md 'Datatypes (v2): fields')")
            path = f"self::{d['name']}" if d["name"] in _VERUS_PRELUDE_TYPES else d["name"]
            if len(others) == len(d["ctors"]):
                use = f"use {path}::*;\n"
            else:
                use = f"use {path}::{{{', '.join(others)}}};\n" if others else ""
            # spec-mode `==` is structural for every type and needs no derive (measured 2026-10-07, checked_tail
            # verifies without it); vstd's Seq implements no PartialEq, so an enum with a seq field cannot derive
            # one, and v1's derive stays only where it compiles
            seqf = any(f["type"] == "seq" for c in d["ctors"] for f in c.get("fields") or [])
            datatype_blocks.append(
                ("" if seqf else "#[derive(PartialEq, Eq)]\n") + f"enum {d['name']} {{ {ctors} }}\n" + use)
        import tshape
        table_blocks = [TABLE_PRELUDE] if tshape.uses_memory(task, body) else []   # after the rewrite: a table
        blocks = (datatype_blocks + table_blocks + strlib_blocks + lib_blocks + rotate_blocks
                  + spec_blocks + lemma_blocks
                  + method_blocks + self.wf + self.helpers + [main])
        uses_sets = _uses_sets(task)
        # One visibility for every spec fn and enum. The library, comprehension and higher-order definitions are
        # public, and Verus refuses a public signature or open body that names a private item, so the task's own
        # definitions, the string library and the datatypes are public too.
        text = re.sub(r"^spec fn ", "pub open spec fn ", "\n".join(blocks), flags=re.M)
        text = re.sub(r"^enum ", "pub enum ", text, flags=re.M)
        src = ("use vstd::prelude::*;\n\n"
               + (SET_PRELUDE_MODULE if uses_sets else "")
               + "verus! {\n\n"
               + (SET_BROADCAST_USE if uses_sets else "")
               + text
               + "\n} // verus!\n\nfn main() {}\n")
        if pseudos or lemma_blocks:
            # every top-level name the file declares must be distinct: a
            # method, a loop helper or a wf lemma spelled like another
            # (e.g. a method `main`, or `t_lp_...` names overlapping)
            # would make the file ill-formed or, worse, resolve a call to
            # the wrong function. Abstain by name rather than guess.
            fns = re.findall(r"^(?:pub open spec |proof |spec )?fn (\w+)", src, re.M)
            dup = sorted({n for n in fns if fns.count(n) > 1})
            if dup:
                raise NotImplementedError(
                    f"verus: methods: declared name collision {dup}")
        return src

    def _lemma_body(self, body: list, ind: str, facts: list | None = None
                    ) -> list[str]:
        """`facts`: the Verus text of what holds at this point of the proof
        (the lemma's requires, the guards on the path here, the asserts
        before it), handed to a nonlinear assert as its `nonlinear_arith`
        premises: Verus turns nonlinear arithmetic off by default, and an
        assert like `(n - 2) * (m - 2) == 0` under the guard `n == 2` failed
        as a plain assert (vericoding_DA0368). The block proves the assert
        from those premises alone; nothing is assumed."""
        facts = list(facts or [])
        out = []
        for s in body:
            if "lemma" in s:
                c = s["lemma"]
                ptys = self.lemma_ptys[c["name"]]
                for a in c["args"]:
                    self._assert_defined(a, out, ind)
                args = ", ".join(expr(a, t) for a, t in zip(c["args"], ptys))
                out.append(f"{ind}{c['name']}({args});")
            elif "assert" in s:
                e = expr(s["assert"])
                self._assert_defined(s["assert"], out, ind)     # Verus totalises [] and /; the source does not
                if _has_nonlinear(s["assert"]) and facts:
                    req = "".join(f"{ind}        {x},\n" for x in facts)
                    out.append(f"{ind}assert({e}) by (nonlinear_arith)\n"
                               f"{ind}    requires\n{req}{ind};")
                else:
                    out.append(f"{ind}assert({e});")
                facts.append(e)
            else:
                c = s["if"]
                self._assert_defined(c["cond"], out, ind)
                cond = expr(c["cond"])
                out.append(f"{ind}if {cond} {{")
                out += self._lemma_body(c["then"], ind + "    ", facts + [cond])
                out.append(f"{ind}}} else {{")
                out += self._lemma_body(c["else"], ind + "    ",
                                        facts + [f"!({cond})"])
                out.append(f"{ind}}}")
        return out

    def _lemmas(self) -> list[str]:
        """SPEC.md "Lemmas (v1)": each lemma is a `proof fn` with no
        return, its requires/ensures (and decreases when it calls itself)
        its statement and its if/lemma-call body its proof, verified in
        this file (Verus guide, "Proof functions": a proof fn is a lemma
        whose ensures the caller receives). Empty, and so byte-identical
        output, for a task without lemmas."""
        out = []
        for l in self.task.get("lemmas", []):
            self.lemma_ptys[l["name"]] = [_vty(p["type"]) for p in l["params"]]
            ps = ", ".join(f"{p['name']}: {_vty(p['type'])}" for p in l["params"])
            lines = [f"proof fn {l['name']}({ps})"]
            params = [(p["name"], _vty(p["type"])) for p in l["params"]]
            clauses = l["requires"] + l["ensures"]
            for j, clause in enumerate(clauses):
                self._wf_lemma(f"t_wf_{l['name']}_clause{j}", params, clauses[:j], defined(clause))
            if "decreases" in l:
                self._wf_lemma(f"t_wf_{l['name']}_decreases", params, l["requires"], defined(l["decreases"]))
            if l["requires"]:
                lines.append("    requires")
                lines += [f"        {expr(e)}," for e in l["requires"]]
            lines.append("    ensures")
            lines += [f"        {expr(e)}," for e in l["ensures"]]
            if "decreases" in l:
                lines.append(f"    decreases {expr(l['decreases'])},")
            lines.append("{")
            # Verus unfolds a recursive spec fn one level by default; a
            # lemma's induction step routinely needs two (the base case of
            # sum(a, lo, lo + 1) is a[lo] + sum(a, lo + 1, lo + 1)), which
            # Dafny's default fuel already gives. `reveal_with_fuel` only
            # unfolds the definition further: it adds no assumption.
            contract = l["requires"] + l["ensures"]
            for sf in self.task.get("spec_funs", []):
                if (_calls(sf["body"], sf["name"])
                        and any(_calls(e, sf["name"]) for e in contract)):
                    lines.append(f"    reveal_with_fuel({sf['name']}, 2);")
            lines += self._lemma_body(l["body"], "    ",
                                      [expr(e) for e in l["requires"]])
            if not l["body"]:
                # Verus turns nonlinear arithmetic off by default; a
                # body-less lemma whose statement multiplies two variables
                # is proved by `nonlinear_arith` from its requires alone,
                # the same bridge the task's own ensures uses.
                req_s = "".join(f"        {expr(e)},\n" for e in l["requires"])
                for e in l["ensures"]:
                    if _has_nonlinear(e):
                        lines.append(f"    assert({expr(e)}) by (nonlinear_arith)"
                                     + (f"\n        requires\n{req_s}    ;"
                                        if req_s else ";"))
            lines.append("}\n")
            out.append("\n".join(lines))
        return out

    def _methods(self) -> tuple[list[str], list[dict]]:
        """SPEC.md "Methods (v1)": each method is its own `proof fn`,
        verified separately against its own requires/ensures (and
        decreases when it self-calls), lowered by the SAME machinery as
        the task body (its own `_V1`, so its loops become its own
        `t_lp_<method>_k` helpers and its definedness lemmas its own
        `t_wf_<method>_...`). A call statement `x = m(args);` is then a
        plain Verus call of that proof fn, which Verus reasons about
        through the callee's contract only (Verus guide, "Preconditions
        and postconditions establish a modular verification protocol
        between functions ... it can assume that octuple satisfies its
        postconditions, without having to know anything about the body of
        octuple"). Methods never see the twin: the task body is the only
        thing a twin mutates. Returns ([] , []) for a task without
        methods, so its output is byte-identical to before."""
        methods = self.task.get("methods", [])
        if not methods:
            return [], []
        blocks: list[str] = []
        pseudos: list[dict] = []
        for m in methods:
            if len(m["returns"]) != 1:
                raise NotImplementedError(
                    f"verus: method {m['name']!r} must have exactly one return")
            if _loop_self_calls(m["body"], m["name"]):
                # a loop is a recursive helper proof fn here, so a
                # self-call inside it makes the helper and the method
                # mutually recursive under two unrelated measures; Verus
                # then reports "could not prove termination" on a correct
                # program (measured on a probe f(k) summing f(i) for
                # i < k: 2 errors, both termination). Abstain instead.
                raise NotImplementedError(
                    f"verus: method {m['name']!r} self-calls inside a loop "
                    f"(loop helper and method would be mutually recursive)")
            pseudo = _method_pseudo_task(self.task, m)
            mv = _V1(pseudo, self.mnames)
            mv.lemma_ptys = self.lemma_ptys
            mmain = mv._main_fn(m["body"])
            blocks += mv.wf + mv.helpers + [mmain]
            pseudos.append(pseudo)
        return blocks, pseudos

    def _main_fn(self, body: list) -> str:
        """The task's own `proof fn` (or one method's, `_methods`), with
        its definedness lemmas and loop helpers accumulated on `self`."""
        task = self.task
        params = [(p["name"], _vty(p["type"])) for p in task["params"]]
        rname = task["returns"][0]["name"]
        rtype = _vty(task["returns"][0]["type"])
        reqs = task.get("requires", [])
        enss = task["ensures"]

        # requires clause k assumes clauses 1..k-1; ensures clause k assumes
        # all requires and ensures 1..k-1 (SPEC.md definedness)
        for j, rq in enumerate(reqs):
            self._wf_lemma(f"t_wf_{self.name}_req{j}", params,
                           reqs[:j], defined(rq))
        for j, en in enumerate(enss):
            self._wf_lemma(f"t_wf_{self.name}_ens{j}",
                           params + [(rname, rtype)],
                           reqs + enss[:j], defined(en))

        if _body_calls(body, self.name) and "decreases" not in task:
            raise ValueError(
                "self-recursive body without a task-level decreases "
                "(SPEC.md gate 3 requires one)")
        dec = ""
        if "decreases" in task:
            if defined(task["decreases"]) != TRUE:
                raise NotImplementedError(
                    "verus: definedness obligation on task decreases "
                    "not implemented")
            dec = f"    decreases {expr(task['decreases'])},\n"

        scope = {n: (t, False) for n, t in params}
        scope[rname] = (rtype, True)
        main_lines = self.stmts(body, scope, "    ")
        # SPEC.md "The library (v1)" (2026-10-06): a recursive definition is unfolded only with fuel (a display
        # of two elements needs two unfoldings), and a broadcast lemma about one is brought in here, inside the
        # proof fn, since a module-level `broadcast use` of a recursive lemma is a cycle Verus refuses (measured)
        import tshape
        lib_used = tshape.uses_ops(body or [], task, {"sum", "gcd", "pow", "isqrt", "rev"})
        lib_lines = []
        for op_name in ("sum", "gcd", "pow", "isqrt", "rev"):
            if op_name in lib_used:
                fn = "t_gcdn" if op_name == "gcd" else f"t_{op_name}"
                lib_lines.append(f"    reveal_with_fuel({fn}, 6);")
        if "isqrt" in lib_used:
            lib_lines.append("    broadcast use t_isqrt_spec;")
        if "sum" in lib_used:
            lib_lines.append("    broadcast use t_sum_add;")
            lib_lines.append("    broadcast use t_sum_prefix;")
        if "rev" in lib_used:
            lib_lines.append("    broadcast use t_rev_spec;")
        if tshape.uses_ops(body or [], task, {"toset"}):
            # SPEC.md "Reductions (v1)" (2026-10-06)
            lib_lines.append("    broadcast use t_toset_mem;")
            lib_lines.append("    broadcast use t_toset_sub;")
        lib_lines += _comp_lemma_lines("    ")
        lib_lines += _hof_lemma_lines("    ")   # SPEC.md "Higher-order calls (v1)" (2026-10-06)
        param_names = {p["name"] for p in task["params"]}
        # SPEC.md "Reductions (v1)" (2026-10-06): vstd's max_ensures/min_ensures are not broadcast; stated for every
        # max(s)/min(s) over the parameters, in the spec and in the body
        # SPEC.md "The string library (v2)" (2026-10-06): the second wave's lemmas, stated per use over the parameters
        for lemma, largs in _strlib2_lemma_args([task.get("requires", []), task.get("ensures", []), body or []]):
            if all(_free_vars(a) <= param_names for a in largs):
                line = f"    {lemma}({', '.join(expr(a) for a in largs)});"
                if line not in lib_lines:
                    lib_lines.append(line)
        for a, which in _extrema_args([task.get("requires", []), task.get("ensures", []), body or []]):
            if _free_vars(a) <= param_names:
                line = f"    {expr(a)}.{which}_ensures();"
                if line not in lib_lines:
                    lib_lines.append(line)
        for a in _sort_args(task.get("requires", [])) + _sort_args(task.get("ensures", [])):
            if _free_vars(a) <= param_names:
                line = f"    t_sort_spec({expr(a)});"
                if line not in lib_lines:
                    lib_lines.append(line)
        # pow(e, k) with a literal k in the spec (2026-10-06, the library proofs item): fuel unfolds t_pow(e, k) to
        # the right-nested product e * (e * (... * 1)), and the left-associated product a body writes (e * e * e) is
        # the same number only to the nonlinear solver; the identity is stated to it alone (it sees no outside
        # fact, Verus guide nonlinear.html), and the plain solver joins the two by congruence
        for a, k in _pow_literals(task.get("requires", []) + task.get("ensures", [])):
            if _free_vars(a) <= param_names:
                e = expr(a)
                nest = "1"
                for _ in range(k):
                    nest = f"({e} * {nest})"
                flat = e
                for _ in range(k - 1):
                    flat = f"({flat} * {e})"
                line = (f"    assert(t_pow({e}, {k}) == {flat}) by {{ reveal_with_fuel(t_pow, {k + 1}); "
                        f"assert({nest} == {flat}) by(nonlinear_arith); }}")
                if line not in lib_lines:
                    lib_lines.append(line)
        main_lines = lib_lines + main_lines

        # THE STRING LIBRARY (v1, 2026-09-11): the split-join law is not
        # free (`STRLIB_PRELUDE`'s own dated note), so a task whose
        # ensures states it gets one lemma call per distinct (s, c) pair
        # PREPENDED to its own proof fn body -- the lemma's `ensures`
        # then stands as an established fact for the rest of the proof,
        # same technique the well-formedness lemmas already use (call a
        # separately-proved fact into scope rather than re-deriving it).
        for s_e, c_e in _split_join_witnesses(task):
            main_lines = ([f"    t_lemma_split_join_law({expr(s_e)}, {expr(c_e)});"]
                          + main_lines)

        # ROTATE-LEFT (2026-09-11, ROADMAP 16.2, see `_rotate_witnesses`
        # and `ROTATE_PRELUDE`'s own docstrings): a task whose ensures
        # states the rotate-left indexing law gets the lemma call
        # prepended the same way the split-join law does, one call per
        # distinct (L, N) pair.
        for l_e, n_e in _rotate_witnesses(task):
            main_lines = ([f"    t_lemma_rotate_left({expr(l_e)}, {expr(n_e)});"]
                          + main_lines)

        # THE STRING LIBRARY (v1, 2026-09-11): two more facts an ensures
        # can need that neither `count`'s nor `split`'s own definition
        # hands over for free -- `count(s, t) >= 0` (measured, `f_v1strlib`'s
        # own `count_pattern` shape states it directly) and SPEC.md's own
        # split-length law, `len(s.split(c)) == s.count([c]) + 1`
        # (`split_row`'s `len` variant) -- each found the same way the
        # split-join law is (an AST witness restricted to params-only
        # arguments) and prepended the same way, harmless when unused
        # (an unused `ensures` fact costs nothing, the same property
        # `STRLIB_PRELUDE`'s own docstring already measured for an
        # unreferenced `spec fn`).
        for s_e, t_e in _param_restricted_witnesses(task, "count", 2):
            main_lines = ([f"    t_lemma_count_nonneg({expr(s_e)}, {expr(t_e)});"]
                          + main_lines)
        for s_e, c_e in _param_restricted_witnesses(task, "split", 2):
            if _ty_of(c_e) == "seq":        # t_lemma_split_len_law speaks of a one-element separator
                continue
            main_lines = ([f"    t_lemma_split_len_law({expr(s_e)}, {expr(c_e)});"]
                          + main_lines)

        # TOP-LEVEL NONLINEAR ENSURES (2026-09-10, see
        # `_nonlinear_ensures_bridge`'s own docstring), the implicit-return
        # site: a body with no `return` statement ends via the trailing
        # `{rname}` expression below, so the bridge (already built into the
        # explicit "return" case in `stmts`) belongs here instead, using
        # `_sym`'s closed form for rname's final value -- None (skipped,
        # left to whichever `return` statement the body DOES have) when the
        # body contains one, or a `while` (per `_sym`'s own docstring); a
        # committed task with no nonlinear ensures never calls `_sym` here
        # at all (the `any(...)` guard), so this costs nothing additive.
        if any(_has_nonlinear(en) for en in enss):
            final_env = _sym(body, {})
            if (final_env is not None and rname in final_env
                    and not _mentions_call(final_env[rname], self.mnames)):
                main_lines += self._nonlinear_ensures_bridge(
                    final_env[rname], "    ")

        # CONCRETE STRING-LIBRARY LITERALS (2026-09-11, see
        # `_strlib_ground_bridge`'s own docstring): the same implicit-
        # return site as the nonlinear bridge just above, guarded by
        # `_uses_strlib` instead of `_has_nonlinear` so a task with no
        # string-library call (all 23 previously committed/measured
        # non-string tasks) never calls `_sym` here either.
        #
        # REAL ONLY (measured 2026-09-11): a TWIN whose ensures reads
        # false at this same ground literal turned this bridge's own
        # assert into the failure -- verus reports "expression simplifies
        # to false == true" on the bridge's line, not the "postcondition
        # not satisfied" the twin's own function is supposed to fail
        # with, so verifiers/verus.py's classifier (which wants that
        # exact failure on the ORIGINAL fn, plus the SEPARATE
        # t_refutation_certificate block succeeding) reads TOOL_ERROR /
        # MALFORMED instead of the REFUTED the twin's own certificate
        # mechanism (`_certificate` above) already mints correctly on its
        # own. `lower()` gives the real body the SAME object identity as
        # `task["body"]` (a twin body is always a freshly renamed copy,
        # `names.rename_body`'s own return), so that identity check is
        # what this file already uses (`twin_body = body if body is not
        # task.get("body") else None`) to tell the two cases apart, one
        # level up; this reads the same fact.
        if _uses_strlib(task) and body is task.get("body"):
            final_env = _sym(body, {})
            if (final_env is not None and rname in final_env
                    and not _mentions_call(final_env[rname], self.mnames)):
                main_lines += self._strlib_ground_bridge(
                    final_env[rname], "    ")

        ps = ", ".join(f"{n}: {t}" for n, t in params)
        req = ""
        if reqs:
            req = ("    requires\n        "
                   + ",\n        ".join(expr(e) for e in reqs) + ",\n")
        ens = ",\n        ".join(expr(e) for e in enss)
        # PREDICT T60: a structurally recursive task's postcondition over a structurally recursive spec fn needs the
        # constructed value's children unfolded too (`bst(Node(x, Leaf, Leaf), lo, hi)` reads `bst(Leaf, ..)`), one
        # level past Verus's default, the same reveal a lemma's induction step gets above; it adds no assumption
        fuel = "".join(f"    reveal_with_fuel({f}, 2);\n" for f in _structural_rec_funs()
                       if dec and any(_calls(e, f) for e in enss))
        main = (
            f"proof fn {self.name}({ps}) -> ({rname}: {rtype})\n"
            f"{req}    ensures\n        {ens},\n{dec}"
            "{\n"
            f"{fuel}"
            f"    let mut {rname}: {rtype};\n"
            + "\n".join(main_lines) + "\n"
            f"    {rname}\n"
            "}\n")
        return main




# ------------------------------------------------ the refutation certificate
# Shared certificate protocol (2026-09-02, all columns). Verus surfaces NO
# signal separating a countermodel from incompleteness: Z3 runs with
# smt.mbqi false, so the check-sat for a genuinely false postcondition and
# for true nonlinear distributivity both come back "unknown" (measured, see
# verifiers/verus.py), and no flag prints a model. The adapter therefore
# never mints REFUTED from a bare verification failure. What it can trust
# is a proof it checked itself: when lowering a TWIN whose measured witness
# is expressible as a GROUND formula, this lowering appends one extra goal,
# named exactly t_refutation_certificate, that instantiates the spec at the
# concrete witness and asserts via assert(..) by (compute_only), ground
# kernel evaluation with no SMT fallback, that the obligation fails there.
# verifiers/verus.py mints REFUTED only when the kernel accepts that goal,
# and a file carrying the goal's name can never mint VERIFIED.
#
# What each witness kind certifies:
#   value (_ens True only): requires holds at the witness input and the
#     ensures conjunction is false at (input, r := the twin's measured
#     result). Recursive spec fns evaluate under compute_only with no
#     reveal_with_fuel (measured: fact(2), count over seq literals).
#   exit: the loop rule's post-loop obligation is false at the witness
#     state: requires and the twin's SURVIVING invariants hold, the guard
#     is false, and the ensures conjunction is false. The kept invariants
#     and guard are read off the twin body's own loop, found by diffing the
#     real body against the twin body, so the certificate always speaks
#     about the file it travels in. This is the negation of exactly the
#     obligation the lowered twin asks the kernel to prove: the loop helper
#     ensures only invariants plus the negated guard, and the witness state
#     is one interp._Admissible already screened as unrefusable.
#   preservation: would need one loop iteration replayed inside the
#     certificate; not emitted (no current twin produces this kind), so
#     such a cell honestly reads unproved.
#   undefined (2026-09-09, SPEC.md "Sequences as values"): the twin has no
#     value at the witness because some statement's right-hand side hit a
#     partial operator (`at`, `update`, `fill`, `div`, `mod`) outside its
#     domain before any `ensures` instance could even be stated, so there
#     is nothing to substitute the return name with. What IS ground and
#     checkable is the operator's own definedness obligation, which this
#     lowering's `defined()` already computes for every honest assert it
#     emits: requires holds at the witness, and that same obligation,
#     re-evaluated with interp.ev over the SAME statements in the SAME
#     order interp.py walked to raise the Undef that minted this witness
#     kind, is false. `_undef_obligation` below does the walk and returns
#     the first such false obligation, ground-substituted; None (no
#     certificate, an honest unproved) on an `if`, `while`, or `return`
#     before the failing statement, or if the walk disagrees with the
#     witness and finds nothing false.
# Bounded quantifiers whose bounds are ground after witness substitution
# are unrolled here (finite conjunction/disjunction over the concrete
# range, capped) because compute_only cannot evaluate int quantifiers; the
# formula the kernel checks is fully ground. Anything outside these rules
# returns None and no certificate is emitted: a missing or rejected
# certificate can only cost a flip (UNPROVED), never fake one.

CERT_NAME = "t_refutation_certificate"
_UNROLL_CAP = 64


_RAT_TEXT = __import__("re").compile(r"^-?\d+/\d+$")   # interp._j's rendering of a real (SPEC.md "Exact rationals")


def _tlit(v, ty=None):
    """A measured witness value as a t literal expression.

    Two call shapes reach this, and only one of them is ambiguous. Raw
    interp.py runtime values (interp.exit_env's post-state,
    _undef_obligation's interp.ev results) carry their own t type in the
    Python type itself: an interp.Pair is unmistakably a pair, a tuple is
    unmistakably a seq, so those two cases below need no `ty` and are
    handled first regardless of it. A witness dict's own values (built by
    interp._j for JSON) have already lost that distinction on purpose --
    SPEC.md "Pairs" (2026-09-10)/interp.py's `_j`: a Pair prints AS a
    2-list, "so a seq component ... prints as a list too rather than as a
    raw tuple" -- so a pair of two ints is INDISTINGUISHABLE, as plain
    JSON, from a length-2 seq of ints. Both divmod_pair's and min_max's own
    measured witnesses hit exactly this shape (`_real`/`_twin`: `[1, 0]`,
    `[0, 1]`, `[1, 1]`), so this is not a hypothetical: `_cert_formula`
    passes the value's declared t type (a param's or the return's, the
    only ones it tracks) whenever it has one, and only the untyped
    fallback below (an int list defaults to a seq, correct for every
    call site that predates pairs) is a guess.

    (SPEC.md "Nested sequences", 2026-09-10) adds a THIRD ambiguity, one
    level up from the Pair/seq one: a nested seq's runtime value is a
    tuple of tuples (interp.py), and a NONEMPTY one is unambiguous by its
    own shape alone -- its first element is itself a tuple/list, which a
    plain flat seq's never is -- so it needs no `ty` either, same posture
    as interp.Pair and a flat tuple above. Only the EMPTY case collides:
    `()` (or `[]`, JSON-decoded) is indistinguishable, by shape, from an
    empty flat seq, exactly the shape of the Pair/seq collision one type
    down, so THAT one case alone asks `ty`. swap_rows' own measured
    witness is exactly this shape (`m = [[]]`, an outer seq of one row,
    that row empty) -- the outer literal is nonempty (one row) so is read
    off its own shape, and the inner empty row is the flat-seq empty case,
    already handled below with no `ty` needed since a row's own type
    ("seq", never a dict) never reaches this ambiguity."""
    if isinstance(v, interp.Fraction):
        # SPEC.md "Exact rationals (v1)" (2026-10-06): a real from interp.exit_env or the undefined replay
        return {"rat": [v.numerator, v.denominator]}
    if isinstance(v, str) and _RAT_TEXT.match(v) and (ty == "real" or ty is None):
        n, d = v.split("/")
        return {"rat": [int(n), int(d)]}
    if isinstance(v, interp.MapV):
        # SPEC.md "Maps (v1)" (2026-10-06): a raw runtime map, unmistakable by its class; its display
        kt, vt = (ty["map"] if isinstance(ty, dict) and "map" in ty else (None, None))
        return {"op": "mapdisp", "args": [x for k, vv in v.items for x in (_tlit(k, kt), _tlit(vv, vt))]}
    if isinstance(ty, dict) and "map" in ty and isinstance(v, list):
        kt, vt = ty["map"]   # a map-typed witness arrives as interp._j's list of [key, value] pairs
        return {"op": "mapdisp", "args": [x for kv in v for x in (_tlit(kv[0], kt), _tlit(kv[1], vt))]}
    if isinstance(v, interp.Ctor):
        # SPEC.md "Datatypes (v1)" (2026-09-27): a raw interp.Ctor is
        # unmistakable by its Python type, exactly as interp.Pair is
        # above; v1's constructors are nullary so `v.args` is always
        # empty, kept general (recursing through `_tlit`) for the record
        # case ahead.
        return {"ctor": {"dtype": v.dtype, "name": v.ctor,
                         "args": [_tlit(a) for a in v.args]}}
    if isinstance(v, interp.Pair):
        t1, t2 = (ty["pair"] if isinstance(ty, dict) and "pair" in ty
                  else (None, None))
        return {"op": "pair", "args": [_tlit(v.a, t1), _tlit(v.b, t2)]}
    # SPEC.md "Compositional types (v1)" (2026-10-06): a tuple (interp.Tup, or a list under a tuple type), a
    # set of a compound element type, a seq of any element type but ints and int rows, each rebuilt from its
    # own declared type; the shapes below this block are the ones that were there before and are unchanged.
    if isinstance(v, interp.Tup) or (isinstance(ty, dict) and "tuple" in ty and isinstance(v, (list, tuple))):
        comps = v.items if isinstance(v, interp.Tup) else list(v)
        tys = ty["tuple"] if isinstance(ty, dict) and "tuple" in ty else [None] * len(comps)
        return {"op": "tuple", "args": [_tlit(c, t) for c, t in zip(comps, tys)]}
    if isinstance(ty, dict) and "set" in ty and isinstance(v, (list, tuple, frozenset)):
        return {"op": "set", "args": [_tlit(x, ty["set"]) for x in (sorted(v, key=repr) if isinstance(v, frozenset) else v)]}
    if isinstance(ty, dict) and "seq" in ty and ty != {"seq": "seq"} and isinstance(v, (list, tuple)):
        return {"op": "seq", "args": [_tlit(x, ty["seq"]) for x in v]}
    if isinstance(v, frozenset) or (ty == "set" and isinstance(v, list)):
        # SPEC.md "Finite sets" (2026-09-27): a runtime frozenset is
        # unmistakably a set; a witness dict's sorted list (interp._j) is
        # the same shape as a seq's, so that one asks `ty`, as a pair does.
        if not all(isinstance(x, int) and not isinstance(x, bool) for x in v):
            raise ValueError(f"witness value {v!r} has no t literal")
        return {"_set": tuple(sorted(v))}
    if isinstance(v, tuple):
        nested_ty = isinstance(ty, dict) and "seq" in ty
        if not v:
            return {"_nested_seq": []} if nested_ty else {"_seq": []}
        if isinstance(v[0], tuple):
            rows = []
            for row in v:
                if not all(isinstance(x, int) and not isinstance(x, bool)
                           for x in row):
                    raise ValueError(f"witness value {v!r} has no t literal")
                rows.append({"_seq": list(row)})
            return {"_nested_seq": rows}
        if not all(isinstance(x, int) and not isinstance(x, bool) for x in v):
            raise ValueError(f"witness value {v!r} has no t literal")
        return {"_seq": list(v)}
    if isinstance(ty, dict) and "pair" in ty:
        t1, t2 = ty["pair"]
        a, b = v
        return {"op": "pair", "args": [_tlit(a, t1), _tlit(b, t2)]}
    if isinstance(ty, dict) and "datatype" in ty and isinstance(v, str):
        # SPEC.md "Datatypes (v1)": the OTHER shape this function's own
        # docstring names -- a witness dict's value, already turned into
        # "Dtype.Ctor" by interp._j, needs `ty` to be read back, exactly
        # as a witness dict's pair (a plain 2-list) does above.
        dtype = ty["datatype"]
        if v.startswith(dtype + "."):
            if "(" in v:
                # SPEC.md "Datatypes (v2): fields" (2026-10-07): interp._j wrote "Dtype.Ctor(a1, ...)", t's own
                # notation for the value, so it is read back by the parser (a seq field is its list literal)
                import surface
                return surface.parse_expr(v)
            return {"ctor": {"dtype": dtype, "name": v[len(dtype) + 1:],
                            "args": []}}
        raise ValueError(f"witness value {v!r} is not a {dtype} constructor")
    if isinstance(v, bool):
        return {"bool": v}
    if isinstance(v, int):
        return {"int": v}
    if isinstance(v, list):
        nested_ty = isinstance(ty, dict) and "seq" in ty
        if not v:
            return {"_nested_seq": []} if nested_ty else {"_seq": []}
        if all(isinstance(x, list) for x in v):
            rows = []
            for row in v:
                if not all(isinstance(x, int) and not isinstance(x, bool)
                           for x in row):
                    raise ValueError(f"witness value {v!r} has no t literal")
                rows.append({"_seq": list(row)})
            return {"_nested_seq": rows}
        if all(isinstance(x, int) and not isinstance(x, bool) for x in v):
            return {"_seq": list(v)}
    raise ValueError(f"witness value {v!r} has no t literal")


def _gint(e) -> int:
    """Ground int value of a quantifier bound after witness substitution.
    Deliberately strict: anything unexpected raises, which refuses the
    certificate rather than emitting a wrong one."""
    e = _proj_ground(e)              # PREDICT T71: first, so `fst(pair(1, s))` reaches the literal case below
    if isinstance(e, dict) and "int" in e:
        return e["int"]
    op = e.get("op") if isinstance(e, dict) else None
    args = [_proj_ground(a) for a in e.get("args", [])] if isinstance(e, dict) else []
    if op in ("fst", "snd"):
        raise ValueError(f"quantifier bound not ground: {e!r}")
    if op == "len" and len(args) == 1 and "_seq" in args[0]:
        return len(args[0]["_seq"])
    if op == "len" and len(args) == 1 and "_nested_seq" in args[0]:
        # SPEC.md "Nested sequences" (2026-09-10): the outer row count,
        # needed to unroll a `forall k in [0, len(m))` bound once `m` has
        # been substituted by its ground witness (row_max_len's own
        # ensures, both quantifiers). One row's own `len` (a "_seq" node
        # by then, from the row's own ground rendering) is already covered
        # by the case above.
        return len(args[0]["_nested_seq"])
    if op == "len" and len(args) == 1 and isinstance(args[0], dict) and args[0].get("op") == "seq":
        # SPEC.md "Compositional types (v1)" (2026-10-06): a display of compound elements (pairs, tuples), the shape
        # _tlit gives a seq<(int, int)> witness; measured 2026-10-06, its length was not read and every certificate
        # quantifying over such a parameter was refused (cheapest, by_second)
        return len(args[0]["args"])
    if op == "neg" and len(args) == 1:
        return -_gint(args[0])
    if op in ("+", "-", "*") and len(args) == 2:
        a, b = _gint(args[0]), _gint(args[1])
        return a + b if op == "+" else (a - b if op == "-" else a * b)
    if op in ("div", "mod") and len(args) == 2:
        # Same Euclidean rule as interp.py's ev() for "div"/"mod": the
        # unique q, r with a == q*b + r and 0 <= r < |b|. b == 0 is
        # undefined (SPEC.md), so it refuses rather than fabricating a
        # bound, the same fail-closed posture as every other case here.
        a, b = _gint(args[0]), _gint(args[1])
        if b == 0:
            raise ValueError("quantifier bound: division by zero")
        r = a % abs(b)
        return r if op == "mod" else (a - r) // b
    raise ValueError(f"quantifier bound not ground: {e!r}")


def _proj_ground(e):
    """PREDICT T53: `fst`/`snd` of a pair literal is that component. A heap twin's certificate grounds the rewrite's
    `t_out` as `pair(value, seq)`, so a bound such as `len(snd(t_out))` reaches `_gint` as a projection of a literal;
    anything that is not a literal pair is left as it is, and `_gint` still refuses it."""
    while (isinstance(e, dict) and e.get("op") in ("fst", "snd") and len(e.get("args", ())) == 1
           and isinstance(e["args"][0], dict) and e["args"][0].get("op") == "pair"):
        e = e["args"][0]["args"][0 if e["op"] == "fst" else 1]
    return e


def _unroll(e: dict, budget: list, spec_funs: dict | None = None) -> dict:
    """Replace bounded quantifiers (ground bounds) with finite conjunctions
    or disjunctions so compute_only can evaluate the result. budget is a
    one-element countdown over emitted instances; exhausting it raises and
    the certificate is refused.

    2026-09-15 (ROADMAP 16.2, verus-closure item, sweep r26's three
    newly-lifted seq-of-array rows: 2 sharedElements, 161 removeElements,
    249 intersection). All three state their spec_fun `inArray` as `exists
    i in [0, len(a_v)): a_v[i]==x` and call it from `ensures`/`requires`
    (`inArray(a, x)`, never inlined). Measured directly (`verus <file>.rs`
    on the twin's own emitted `t_refutation_certificate`, this session's
    /tmp/three_rows-grade): `assert_by_compute_only failed to simplify
    down to true`, because the certificate formula rendered the call as a
    plain `inArray(seq![...], ...)` Rust call and `compute_only` unfolds a
    spec fn's body ground but still cannot decide the `exists` left inside
    it -- the same reason a bare `forall`/`exists` needs the unrolling
    this function already does, just one level down a spec_fun boundary
    the walk never crossed before. `spec_funs` (a name -> spec_fun dict,
    passed by `_cert_formula` below, `None` everywhere else so every OTHER
    caller of this shared function -- lower_fstar.py's own use of
    `certificate_formula`, exercised on tasks with no spec_fun call in
    their certificate at all -- is byte-for-byte unaffected) lets a "call"
    node whose `fun` names a task spec_fun be INLINED: the call's own
    (already-unrolled, so ground) arguments are substituted for the
    spec_fun's formal params into its body, and that substituted body is
    unrolled again, recursively, so a spec_fun that itself calls another
    spec_fun (none of the three measured tasks does, but nothing here
    assumes single-level) still bottoms out. A call to any OTHER function
    name (not in `spec_funs`, e.g. `isEven`/`isOdd`/`isNegative` above --
    plain int predicates with no quantifier in their own body, already
    compute_only-safe as an ordinary call, never named in this session's
    failures) is left exactly as before: recurse into args, keep the call.
    Measured (`verus <file>.rs` on all three twins' regenerated
    certificates): 0 errors; see `_cert_formula`'s own wiring below and
    t/test_lower_verus_refusals.py / t/test_lower_verus_nested_trigger.py
    for the regression bar this change must keep passing."""
    if isinstance(e, dict) and e.get("op") in _HOF_OPS:
        return _hof_unroll(e, budget, spec_funs)   # SPEC.md "Higher-order calls (v1)" (2026-10-06)
    if "forall" in e or "exists" in e:
        kind = "forall" if "forall" in e else "exists"
        q = e[kind]
        if "in" in q:
            # SPEC.md "Quantifiers over a collection": only a literal collection is unrolled; anything else raises,
            # which refuses the certificate rather than guessing its elements
            coll = q["in"]
            if not (isinstance(coll, dict) and ("_set" in coll or "_seq" in coll)):
                raise ValueError("a collection quantifier over a non-literal collection is not unrolled")
            points = coll.get("_set", coll.get("_seq"))
        else:
            lo, hi = _gint(q["lo"]), _gint(q["hi"])
            points = range(lo, hi)
        insts = []
        for k in points:
            budget[0] -= 1
            if budget[0] < 0:
                raise ValueError("quantifier unroll budget exhausted")
            insts.append(_unroll(subst(q["body"], {q["var"]: {"int": k}}),
                                 budget, spec_funs))
        if not insts:
            return {"bool": kind == "forall"}
        if len(insts) == 1:
            return insts[0]
        return {"op": "and" if kind == "forall" else "or", "args": insts}
    if "ite" in e:
        c = e["ite"]
        return {"ite": {"cond": _unroll(c["cond"], budget, spec_funs),
                        "then": _unroll(c["then"], budget, spec_funs),
                        "else": _unroll(c["else"], budget, spec_funs)}}
    if "call" in e:
        c = e["call"]
        cargs = [_unroll(a, budget, spec_funs) for a in c["args"]]
        # 2026-09-15: inlining is restricted to a spec_fun whose body is
        # DIRECTLY a bounded quantifier ("forall"/"exists" the only top
        # -level key) -- never an "ite" (measured regression, this
        # session: 577 factorialOfLastDigit's `factorial` spec_fun is
        # self-recursive over an `ite`, and inlining a recursive call with
        # no ground-reducing evaluation of its own `ite` conditions along
        # the way recurses until Python's RecursionError, since nothing
        # here folds constants -- `_gint` only ever runs on a quantifier's
        # OWN lo/hi, never on an arbitrary subterm). A quantifier-bodied
        # spec_fun has no such self-call by construction (SPEC.md gate 3:
        # a spec_fun's body is one expression, and every quantifier this
        # lowering ever unrolls already terminates in exactly this same
        # bounded-`range` way), so this stays safe for `inArray` and any
        # future spec_fun sharing its shape while leaving `factorial` (and
        # every other recursive or `ite`-bodied spec_fun already lowered
        # as a plain Verus `spec fn` call) untouched, exactly as before
        # this date.
        if (spec_funs and c["fun"] in spec_funs
                and ("forall" in spec_funs[c["fun"]]["body"]
                     or "exists" in spec_funs[c["fun"]]["body"])):
            f = spec_funs[c["fun"]]
            pmap = {p["name"]: a for p, a in zip(f["params"], cargs)}
            return _unroll(subst(f["body"], pmap), budget, spec_funs)
        return {"call": {"fun": c["fun"], "args": cargs}}
    if "op" in e:
        return {"op": e["op"],
                "args": [_unroll(a, budget, spec_funs)
                        for a in e.get("args", [])]}
    return e


def _twin_loop(real_body: list, twin_body: list) -> dict | None:
    """The single while whose invariant list the twin changed, or None."""
    diffs: list[dict] = []

    def walk(a: list, b: list) -> None:
        if len(a) != len(b):
            return
        for sa, sb in zip(a, b):
            if "while" in sa and "while" in sb:
                wa, wb = sa["while"], sb["while"]
                if wa.get("invariants", []) != wb.get("invariants", []):
                    diffs.append(wb)
                walk(wa["body"], wb["body"])
            elif "if" in sa and "if" in sb:
                walk(sa["if"]["then"], sb["if"]["then"])
                walk(sa["if"].get("else") or [], sb["if"].get("else") or [])

    walk(real_body, twin_body)
    return diffs[0] if len(diffs) == 1 else None


def certificate_formula(task: dict, twin_body: list, w: dict) -> dict | None:
    """The certificate's FORMULA as a t expression, or None when the witness
    is not ground-certificatable under the rules in the section above.

    Factored out of `_certificate` 2026-09-06 so another column can certify
    the SAME formula rather than a second reading of it: lower_fstar.py
    imports this and renders it in F* syntax. Every rule in the section
    comment above therefore has one implementation, and a change to what a
    certificate MEANS lands in one place while each column keeps only its own
    syntax and its own ground-evaluation tactic."""
    return _cert_formula(task, twin_body, w)


def _to_py(v, ty=None):
    """The inverse of interp.py's `_j`: a witness value already JSON-decoded
    (an int, a bool, or a plain list) rebuilt into the runtime shape
    interp.ev expects (a tuple for a seq, an interp.Pair for a pair), using
    the same declared-type disambiguation `_tlit` needs and for exactly the
    same reason (SPEC.md "Pairs", 2026-09-10: a pair's own 2-list shape,
    from interp.py's `_j`, collides with a length-2 seq's). Without `ty`
    (a local's type is not tracked past this point, see `_undef_obligation`)
    a list defaults to a seq, the untyped guess every pre-Pairs caller of
    this shape already relied on.

    (SPEC.md "Nested sequences", 2026-09-10): {"seq": "seq"} rebuilds each
    row through this same function at the row's own type ("seq", a plain
    string), which hits the plain `list` fallback below and so becomes a
    tuple, not left as a list -- interp.ev's own nested-seq representation
    is a tuple of TUPLES (interp.py, `_j`'s docstring), and a tuple of
    lists is a different Python value that would silently fail every
    tuple-identity/equality check interp.ev does on it."""
    if isinstance(ty, dict) and "datatype" in ty and isinstance(v, str):
        # SPEC.md "Datatypes (v1)/(v2)": interp._j wrote "D.C" or "D.C(a, ...)", t's own notation for the value, so
        # it is read back by the parser and built by the interpreter (a ctor node's value is its interp.Ctor)
        import surface
        return interp.ev(surface.parse_expr(v), {}, {}, interp.St())
    if isinstance(ty, dict) and "pair" in ty:
        t1, t2 = ty["pair"]
        a, b = v
        return interp.Pair(_to_py(a, t1), _to_py(b, t2))
    if isinstance(ty, dict) and "tuple" in ty:
        # SPEC.md "Compositional types (v1)" (2026-10-06)
        return interp.Tup(tuple(_to_py(c, t) for c, t in zip(v, ty["tuple"])))
    if isinstance(ty, dict) and "seq" in ty:
        return tuple(_to_py(row, ty["seq"]) for row in v)
    if isinstance(ty, dict) and "set" in ty and isinstance(v, (list, tuple)):
        return frozenset(_to_py(x, ty["set"]) for x in v)
    if isinstance(ty, dict) and "map" in ty and isinstance(v, (list, tuple)):
        # SPEC.md "Maps (v1)" (2026-10-06): interp._j's list of [key, value] pairs back to the runtime map
        # (measured: without this, `lookup_or`'s off-by-one twin replayed its witness `m = [[0, 0]]` as a list,
        # `k in m` read false, the `else` branch hid the undefined lookup and no certificate was built)
        kt, vt = ty["map"]
        return interp.MapV.of([(_to_py(kv[0], kt), _to_py(kv[1], vt)) for kv in v])
    if ty == "set" and isinstance(v, list):
        return frozenset(v)   # SPEC.md "Finite sets" (2026-09-27): interp's own value
    if isinstance(v, str) and _RAT_TEXT.match(v) and (ty == "real" or ty is None):
        n, d = v.split("/")
        return interp.Fraction(int(n), int(d))   # SPEC.md "Exact rationals (v1)" (2026-10-06)
    if isinstance(v, list):
        return tuple(v)
    return v


def _ensures_undef_obligation(task: dict, m: dict, names: dict,
                               tmap: dict | None = None,
                               ret_val=None) -> dict | None:
    """2026-09-12 (ROADMAP item "verus: the four ensures-level probes"):
    the ENSURES-LEVEL sibling of `_undef_obligation` above. The shape this
    guards against is `fz_p_at_oob`/`fz_p_at_neg`/`fz_p_at_zero`/
    `fz_p_attotal` (t/fuzz_lower.py): `s[len(s)]` (or `s[-1]`) appears only
    in `ensures`, never in the body, so the REAL body always returns a
    value and the twin obligation `_undef_obligation` walks (a twin BODY
    statement with no value) never fires -- the violation is in the
    postcondition's own definedness, not the body's.

    The intended input is harness.real_witness's own "_kind": "undefined",
    "_site": "ensures" shape (this module's docstring section above,
    2026-09-12): the witness IS a real-body undefined-ness, but sited in
    ensures rather than the body, with "_expr" naming the offending
    subexpression directly. That harness.real_witness change is not in
    this worktree (confirmed 2026-09-12: `harness.real_witness` here has
    no "_site"/"_expr" keys at all, grep found none), so `_cert_formula`'s
    "value" branch is where this actually gets exercised today: for these
    four probes, `Reference._breaks_ensures` (interp.py) catches the
    ensures-eval `Undef` and reports it as "breaks ensures" (its own
    docstring: "an ensures with no value is not satisfied"), so
    `real_witness` hands back a "_kind": "value", "_ens": True witness
    whose real and twin values are equal (there is no twin here at all --
    "_twin" is just `interp._j(got)`, the SAME concrete value `_real` is).
    Substituting that witness straight into "not ensures[m2]" as the
    "value" branch normally does re-embeds `s[len(s)]` unresolved into the
    certificate, which is not a certificate: Verus's `compute_only` cannot
    reduce an out-of-bounds `Seq::index`, so the real column read
    "unproved" (measured 2026-09-12, see this file's dated note below).
    This function is the fix, called FIRST from the "value" branch: it
    tries evaluating the ensures conjunction at the witness's own values
    with interp.ev (the same interpreter every other obligation in this
    file already trusts), and only when THAT raises interp.Undef -- the
    ensures itself has no value here, not merely a false one -- does it
    return a certificate at all, so a genuine value-differs-from-spec
    witness (every other "value" witness this file has ever measured)
    still falls through to the ordinary "not ensures[m2]" certificate
    unchanged.

    The certificate itself is `not(defined(ensures conjunction))`,
    substituted at `m` exactly as `_undef_obligation`'s twin-body
    obligation is substituted: `defined()` (this file's own function,
    used for every other definedness obligation this lowering emits) on
    an `at`/`slice`/`div`/`mod` node produces exactly the guarded bound
    the task instructions describe (`0 <= i < len(s)` for `at`, the
    analogous bound for `slice`, `y != 0` for `div`/`mod`) -- there is no
    second, independent notion of "definedness" introduced here, and no
    need to locate "_expr" by hand: `defined()` already walks the WHOLE
    ensures conjunction and short-circuits (via `_guard`) exactly where
    SPEC.md says a boolean connective's later operand's definedness lives
    "under" the earlier ones, so the single formula it returns already IS
    the obligation of whichever subexpression is guilty.

    `ret_val` (measured 2026-09-12, fz_p_attotal): the RETURN var's own
    witness value, needed here even though this obligation is not ABOUT
    the return value, because `defined()`'s "and"/"or"/"implies" cases
    guard a LATER clause's obligation on the FULL earlier clause (`_guard`
    below is called with the clause `a` itself, not `defined(a)`) --
    exactly interp.ev's own short-circuit "and"/"implies" order, per
    SPEC.md. fz_p_attotal's first two ensures clauses are
    `len(s)>0 ==> r==1` and `len(s)==0 ==> r==0`; both mention `r`, so
    `interp.ev`-ing them (both to decide the short-circuit AND to decide
    which `defined()` guard fires) needs `r` bound, even though `r` never
    appears in the actual undefined subexpression (`s[len(s)]`). Without
    it this function raised a SPURIOUS `interp.Undef` ("unbound r") on the
    very first `interp.ev(ens_conj, ...)` probe below -- which this
    function's own `except interp.Undef: pass` swallowed as if it were
    the genuine ensures-undefined case -- and then failed the same way a
    second time evaluating `ob` itself, landing in the final
    `except (interp.Undef, ...): return None`, so this function silently
    returned None and fz_p_attotal fell through to the ordinary
    "not ensures[m2]" certificate (which IS sound and was already REFUTED
    for the other three probes here, but for fz_p_attotal re-embeds the
    same unresolved `s[len(s)]` and reads "unproved", confirmed via
    /tmp scratch measurement before this fix)."""
    env_py = {n: _to_py(v, tmap.get(n) if tmap else None)
              for n, v in names.items()}
    ret_name = task["returns"][0]["name"]
    if ret_val is not None:
        env_py[ret_name] = _to_py(ret_val, tmap.get(ret_name) if tmap else None)
    funs = interp.funs_of(task, task["body"])
    st = interp.St()
    ens_conj = _conj(task["ensures"])
    try:
        interp.ev(ens_conj, env_py, funs, st)
        return None                # ensures evaluated cleanly: not this case
    except interp.Undef:
        pass
    except (interp.Budget, RecursionError):
        return None
    ob = defined(ens_conj, _real_under(env_py, funs, st))
    if ob == TRUE:
        return None                 # defined() found nothing to blame
    try:
        if interp.ev(ob, env_py, funs, st):
            return None             # defined() disagrees with the Undef above: refuse
    except (interp.Undef, interp.Budget, RecursionError):
        return None
    return {"op": "not", "args": [subst(ob, m)]}


class _GiveUp(Exception):
    """Internal signal only (2026-09-10): `_undef_obligation`'s walk met a
    `return` (or any statement it does not know), so replay cannot say
    what runs next -- caught by the same handler as `interp.Undef`/
    `interp.Budget`/`RecursionError`, all four meaning the identical
    thing to the caller: refuse, do not guess."""


def _undef_obligation(task: dict, twin_body: list, m: dict, names: dict,
                       tmap: dict | None = None) -> dict | None:
    """The negated definedness obligation of the twin body's first
    statement that has none, ground-substituted at the witness (SPEC.md
    "Sequences as values", 2026-09-09; see the "undefined" entry in the
    section comment above). Re-walks `twin_body` with interp.ev, in the
    SAME left-to-right, iteration-by-iteration order interp.py's own
    exec_body used to raise the Undef that minted this witness in the
    first place, so the statement this finds is the same one interp.py
    found; `defined()` is the identical function this lowering already
    trusts for every honest assert it emits, so there is no second,
    independent reading of what "defined" means. `m` (var name -> t
    literal) and `env_py` (var name -> Python value, the tuples-for-seqs
    form interp.ev itself uses) both grow as the walk proceeds, so a later
    statement's own obligation (`swap`'s off-by-one twin fails on its very
    first statement, so no committed task yet exercises this, but the
    mechanism is not special-cased to the first) sees the concrete values
    of every name the twin already bound.

    LOOP AND IF BODIES (2026-09-10, t/COVERAGE-lifted-785.md's own
    residual, this file's "LEFT, BY NAME" module-docstring entry above,
    and the v1def fuzz family's 033/049/143): this walk used to give up
    (return None) the moment it met an `if` or `while` BEFORE the failing
    statement, which read fz_v1nested_069's and fz_v1nested_150's
    boundary-widening twins (the bad access one iteration inside the
    loop's own body) and fz_v1def_033/049/143's collapse-if twins (the
    bad access is the COND of the `if` collapse-if left behind, once the
    guard that used to protect it is gone) as "verus unproved" rather than
    "REFUTED". Confirmed before fixing, not assumed: reading the three
    v1def twins' committed `.rs` showed COLLAPSE-IF replacing the outer
    `if (0<=x && x<len(s)) {...}` with its own then-branch UNWRAPPED, so
    the twin body's new top level is a single `if` whose OWN cond is
    `s[x] >= 0` -- undefined outside `[0,len(s))` -- never an assign or
    var this walk used to look for at all. So `walk` now recurses: an
    `if`'s cond is checked exactly like any other expression (`check`
    below) before the concrete guard value picks a branch to descend into;
    a `while`'s cond is checked the same way at the top of every
    iteration, in the SAME loop `interp.exec_body` itself runs (guard,
    body, guard, body, ..., capped at `interp.MAX_LOOP` like every other
    concrete run in this codebase), so a body statement three iterations
    in is checked with the CONCRETE state that iteration actually reaches,
    not the entry state -- this is what SPEC.md means by a loop-body
    obligation living "under the loop's invariants and guard": the
    invariants and guard are exactly what makes that later state REACHABLE
    at all, and a concrete replay reaches it by literally running the
    twin, the same authority every other obligation in this function
    already has, no separate invariant-tracking needed. A `return` still
    ends the walk with nothing found (`_GiveUp`, above) -- SPEC.md's early
    exit is not part of this residual, and no committed or targeted task
    exercises a return inside a loop whose twin is this "undefined" kind.

    `tmap` (SPEC.md "Pairs", 2026-09-10), when given, is the declared type
    of every PARAM (and the return) -- `_cert_formula` builds it and passes
    it here -- so a pair-shaped param starts life in `env_py` as a real
    interp.Pair rather than the untyped guess (`_to_py`, `_tlit`: a bare
    list defaults to a seq). A local's own type is not tracked past this
    point, so a pair-typed LOCAL a later statement introduces still falls
    back to the guess; not exercised by any committed task (divmod_pair
    has no loop and no pair param, min_max's only pair is its return,
    assigned once after the loop, and neither task's measured twin is this
    "undefined" kind in the first place -- see the module docstring's
    "Pairs" entry)."""
    tmap = tmap or {}
    env_py = {n: _to_py(v, tmap.get(n)) for n, v in names.items()}
    m = dict(m)
    funs = interp.funs_of(task, twin_body)
    st = interp.St()

    def check(e: dict) -> dict | None:
        ob = defined(e, _real_under(env_py, funs, st))
        if ob != TRUE and not interp.ev(ob, env_py, funs, st):
            return {"op": "not", "args": [subst(ob, m)]}
        return None

    def walk(body: list) -> dict | None:
        for s in body:
            if "var" in s:
                name, e = s["var"]["name"], s["var"]["init"]
            elif "assign" in s:
                name, e = s["assign"]
            elif "if" in s:
                c = s["if"]
                found = check(c["cond"])
                if found is not None:
                    return found
                branch = (c["then"] if interp.ev(c["cond"], env_py, funs, st)
                          else (c.get("else") or []))
                found = walk(branch)
                if found is not None:
                    return found
                continue
            elif "while" in s:
                w = s["while"]
                it = 0
                while True:
                    found = check(w["cond"])
                    if found is not None:
                        return found
                    if not interp.ev(w["cond"], env_py, funs, st):
                        break
                    found = walk(w["body"])
                    if found is not None:
                        return found
                    it += 1
                    if it > interp.MAX_LOOP:
                        raise interp.Budget("loop cap")
                continue
            elif "lemma" in s:
                continue          # SPEC.md "Lemmas (v1)": erased at run time
            else:
                raise _GiveUp()
            found = check(e)
            if found is not None:
                return found
            val = interp.ev(e, env_py, funs, st)
            env_py[name] = val
            m[name] = _tlit(val)
        return None

    try:
        return walk(twin_body)
    except (interp.Undef, interp.Budget, RecursionError, _GiveUp):
        return None


def spec_reaches_undef(task: dict, names: dict, tmap: dict, funs: dict) -> bool:
    """Whether evaluating the task's `ensures` at the witness's values (inputs and result) raises Undef, with
    the interpreter's own short-circuit order: an ensures-level undefined witness names a subexpression, and
    a certificate for it refutes the task only if the specification evaluates that subexpression there. A
    `true || s[0] == 0` never reaches `s[0]`; certifying its undefinedness would refute a correct task."""
    try:
        env = {n: _to_py(v, tmap.get(n)) for n, v in names.items()}
        arrays = interp.heap_arrays(task)
        if arrays:
            env[interp.OLD_KEY] = {a: env[a] for a in arrays if a in env}
        st = interp.St()
        for c in task["ensures"]:
            try:
                interp.ev(c, env, funs, st)
            except interp.Undef:
                return True
        return False
    except Exception:               # noqa: BLE001 -- a replay that cannot run certifies nothing
        return False


def _body_computes(task: dict, body: list, names: dict, tmap: dict, claimed) -> bool:
    """Run `body` with the interpreter at the witness's inputs and compare its return with the witness's
    claimed value: the certificate instantiates the specification at that value, so the value must be
    the body's own, never a number handed in from outside. A run that raises, or disagrees, withholds
    the certificate (the cell reads unproved, never refuted)."""
    try:
        ret = task["returns"][0]["name"]
        env = {n: _to_py(v, tmap.get(n)) for n, v in names.items()}
        env[ret] = None
        arrays = interp.heap_arrays(task)
        if arrays:
            env[interp.OLD_KEY] = {a: env[a] for a in arrays}
        interp.exec_body(body, env, interp.funs_of(task, body), interp.St())
        return interp._j(env.get(ret)) == claimed
    except Exception:               # noqa: BLE001 -- any failure to replay withholds the certificate
        return False


def _cert_formula(task: dict, twin_body: list, w: dict) -> dict | None:
    kind = w.get("_kind")
    names = {k: v for k, v in w.items() if not k.startswith("_")}
    # SPEC.md "Pairs" (2026-09-10): every PARAM's and the RETURN's own
    # declared type, so `_tlit` can tell a pair's 2-list shape (interp.py's
    # `_j`) apart from a length-2 seq's -- both divmod_pair's and
    # min_max's own measured witnesses are exactly this shape (`_real`/
    # `_twin`: `[1, 0]`, `[0, 1]`, `[1, 1]`). A loop LOCAL's type is not
    # tracked here (this function does not reconstruct the loop's scope),
    # so a pair-typed local in an "exit"/"preservation"/"undefined"
    # witness still falls back to the untyped guess; not exercised by
    # either committed pair task (see `_tlit` and `_undef_obligation`).
    tmap = {p["name"]: p["type"] for p in task["params"]}
    ret_type = task["returns"][0]["type"]
    tmap[task["returns"][0]["name"]] = ret_type
    try:
        m = {n: _tlit(v, tmap.get(n)) for n, v in names.items()}
        parts = [subst(rq, m) for rq in task.get("requires", [])]
        if kind == "value":
            if w.get("_ens") is not True:
                return None      # a drift a sound kernel may still accept
            tw = w.get("_twin")
            if isinstance(tw, str) and ret_type == "real" and _RAT_TEXT.match(tw):
                pass   # SPEC.md "Exact rationals (v1)": a real return's value, interp._j's "n/d" text
            elif isinstance(tw, str) and isinstance(ret_type, dict) and "datatype" in ret_type:
                pass   # SPEC.md "Datatypes (v2): fields": a datatype return's "D.C(a, ...)" text, which _tlit reads back
            elif not isinstance(tw, (bool, int, list)):
                return None
            m2 = dict(m)
            m2[task["returns"][0]["name"]] = _tlit(tw, ret_type)
            if not _body_computes(task, twin_body, names, tmap, tw):
                return None      # the witness's claimed twin value is not what the body returns here
            # ENSURES-LEVEL undefined (2026-09-12, see
            # `_ensures_undef_obligation`'s own docstring): tried first,
            # since a witness in this shape whose ensures has NO VALUE at
            # all (fz_p_at_oob/at_neg/at_zero/attotal) is not soundly
            # certified by "not ensures[m2]" below -- that re-embeds the
            # same undefined subexpression unresolved. Every other "value"
            # witness measured before this date evaluates its ensures
            # cleanly and falls straight through unchanged.
            ens_ob = _ensures_undef_obligation(task, m2, names, tmap, ret_val=tw)
            if ens_ob is not None:
                parts.append(ens_ob)
            else:
                parts = [subst(rq, m2) for rq in task.get("requires", [])]
                parts.append({"op": "not", "args": [
                    _conj([subst(en, m2) for en in task["ensures"]])]})
        elif kind == "exit":
            loop = _twin_loop(task["body"], twin_body)
            if loop is None:
                return None
            # The obligation is at the RETURN: the loop-exit state run
            # through whatever follows the loop (interp.exit_env, which is
            # None under an enclosing loop, where the exit re-enters it). A
            # tail loop runs nothing and the formula is what it always was.
            # Measured 2026-09-07 (ROADMAP 12.5): slow_max assigns z after
            # its loop, and a certificate stating not-ensures at the loop's
            # own z minted REFUTED on a twin every kernel proves.
            ret = task["returns"][0]["name"]
            post = interp.exit_env(task, twin_body, loop, names)
            if post is None:
                return None
            m2 = dict(m)
            m2[ret] = _tlit(post[ret], ret_type)
            parts += [subst(iv, m) for iv in loop.get("invariants", [])]
            parts.append({"op": "not", "args": [subst(loop["cond"], m)]})
            parts.append({"op": "not", "args": [
                _conj([subst(en, m2) for en in task["ensures"]])]})
        elif kind == "undefined":
            if w.get("_site") == "ensures" and isinstance(w.get("_expr"), dict):
                if not spec_reaches_undef(task, names, tmap, interp.funs_of(task, twin_body)):
                    return None      # the specification never evaluates the named subexpression at the witness
                # harness.real_witness's ensures-level shape (2026-09-12): the
                # postcondition's own definedness obligation fails at the
                # witness, so the certificate is its negation, ground; the
                # body is not replayed (nothing in it is undefined).
                env_py = {n: _to_py(v, tmap.get(n)) for n, v in names.items()}
                ob = defined(w["_expr"], _real_under(env_py, interp.funs_of(task, twin_body), interp.St()))
                if ob == TRUE:
                    return None
                parts.append({"op": "not", "args": [subst(ob, m)]})
            else:
                ob = _undef_obligation(task, twin_body, m, names, tmap)
                if ob is None:
                    return None
                parts.append(ob)
        else:
            return None          # preservation: see above
        spec_funs = {f["name"]: f for f in task.get("spec_funs", [])}
        return _unroll(_conj(parts), [_UNROLL_CAP], spec_funs)
    except (ValueError, KeyError, TypeError, IndexError):
        return None


# SPEC.md "The library (v1)" (2026-10-06). vstd/math.rs's min/max/abs shapes (fetched, receipt 54355043298c); the
# recursive ones with `decreases`, totalised below 0 where the SPEC says UNDEFINED (`defined()` owes `n >= 0` at
# the use, so the totalised value is never what a well-defined program means); t_isqrt's and t_rev's facts as
# broadcast lemmas, brought in by `broadcast use` INSIDE the task's proof fn (a module-level `broadcast use` of a
# recursive lemma is a cycle Verus refuses, measured 2026-10-06); recursive definitions get `reveal_with_fuel`
# there too (a two-element display needs two unfoldings). Emitted per function, once per file, when used.
VERUS_LIB = frozenset({"min", "max", "abs", "sum", "gcd", "pow", "isqrt", "rev", "in", "sort",
                       "any", "all", "toset", "maxs",   # SPEC.md "Reductions (v1)" (2026-10-06); "maxs": max/min of one arg
                       "fold", "sort_by", "max_by", "min_by"})   # SPEC.md "Higher-order calls (v1)" (2026-10-06)
_VLIB = {
    "min": "pub open spec fn t_min(a: int, b: int) -> int { if a < b { a } else { b } }\n",
    "max": "pub open spec fn t_max(a: int, b: int) -> int { if a < b { b } else { a } }\n",
    "abs": "pub open spec fn t_abs(a: int) -> int { if a < 0 { -a } else { a } }\n",
    "sum": ("pub open spec fn t_sum(s: Seq<int>) -> int\n    decreases s.len(),\n"
            "{ if s.len() == 0 { 0 } else { t_sum(s.drop_last()) + s.last() } }\n"
            # the sum of a concatenation and of a prefix (2026-10-06, the library proofs item): vstd's own
            # lemma_fold_left_split is the shape, induction on the right operand with one extensional step
            "pub broadcast proof fn t_sum_add(s: Seq<int>, t: Seq<int>)\n"
            "    ensures #[trigger] t_sum(s + t) == t_sum(s) + t_sum(t),\n    decreases t.len(),\n"
            "{ if t.len() == 0 { assert(s + t =~= s); } else { t_sum_add(s, t.drop_last()); "
            "assert((s + t).drop_last() =~= s + t.drop_last()); } }\n"
            "pub broadcast proof fn t_sum_prefix(s: Seq<int>, j: int)\n    requires 0 < j <= s.len(),\n"
            "    ensures #[trigger] t_sum(s.subrange(0, j)) == t_sum(s.subrange(0, j - 1)) + s[j - 1],\n"
            "{ assert(s.subrange(0, j).drop_last() =~= s.subrange(0, j - 1)); }\n"),
    "gcd": ("pub open spec fn t_gcdn(a: nat, b: nat) -> nat\n    decreases b,\n"
            "{ if b == 0 { a } else { t_gcdn(b, a % b) } }\n"
            "pub open spec fn t_gcd(a: int, b: int) -> int { t_gcdn(t_abs(a) as nat, t_abs(b) as nat) as int }\n"),
    "pow": ("pub open spec fn t_pow(a: int, n: int) -> int\n    decreases n,\n"
            "{ if n <= 0 { 1 } else { a * t_pow(a, n - 1) } }\n"),
    "isqrt": ("pub open spec fn t_isqrt(n: int) -> int\n    decreases n,\n"
              "{ if n <= 0 { 0 } else { let r = t_isqrt(n - 1); if (r + 1) * (r + 1) <= n { r + 1 } else { r } } }\n"
              "pub broadcast proof fn t_isqrt_spec(n: int)\n    requires n >= 0,\n"
              "    ensures 0 <= #[trigger] t_isqrt(n), t_isqrt(n) * t_isqrt(n) <= n, n < (t_isqrt(n) + 1) * (t_isqrt(n) + 1),\n"
              "    decreases n,\n"
              # the step (r + 1)^2 < (r + 2)^2 is nonlinear: stated to Z3's nonlinear solver with r >= 0 as its
              # one fact (Verus guide, nonlinear.html; 2026-10-06, the library proofs item)
              "{ if n > 0 { t_isqrt_spec(n - 1); let r = t_isqrt(n - 1); "
              "assert((r + 1) * (r + 1) < (r + 2) * (r + 2)) by(nonlinear_arith) requires r >= 0; } }\n"),
    "rev": ("pub open spec fn t_rev<A>(s: Seq<A>) -> Seq<A>\n    decreases s.len(),\n"
            "{ if s.len() == 0 { Seq::empty() } else { seq![s.last()] + t_rev(s.drop_last()) } }\n"
            "pub broadcast proof fn t_rev_spec<A>(s: Seq<A>)\n"
            "    ensures (#[trigger] t_rev(s)).len() == s.len(), forall|i: int| 0 <= i < s.len() ==> t_rev(s)[i] == s[s.len() - 1 - i],\n"
            "    decreases s.len(),\n"
            "{ if s.len() > 0 { t_rev_spec(s.drop_last()); } }\n"),
}
_VLIB["toset"] = (
    # SPEC.md "Reductions (v1)" (2026-10-06): vstd's to_set with its ensures stated as two broadcast lemmas whose
    # triggers are the goals a task states (an element of the sequence, or of a slice of it, is in the set);
    # measured: the bare `to_set()` left `members_upto`'s ensures unproved, the membership needing the witness index
    # over Seq<int> (the adapter's vacuity probe cannot copy a generic lemma's parameter list: "no probe
    # expressible", measured on the generic form, which read TOOL_ERROR for the whole task)
    "pub broadcast proof fn t_toset_mem(s: Seq<int>, i: int)\n    requires 0 <= i < s.len(),\n"
    "    ensures #[trigger] s.to_set().contains(s[i]),\n{ s.to_set_ensures(); }\n"
    "pub broadcast proof fn t_toset_sub(s: Seq<int>, a: int, b: int, i: int)\n    requires 0 <= a <= i < b <= s.len(),\n"
    "    ensures #[trigger] s.subrange(a, b).to_set().contains(s[i]),\n"
    "{ assert(s.subrange(a, b)[i - a] == s[i]); s.subrange(a, b).to_set_ensures(); }\n")
_VLIB["any"] = "pub open spec fn t_any(s: Seq<bool>) -> bool { exists|i: int| 0 <= i < s.len() && s[i] }\n"
_VLIB["all"] = "pub open spec fn t_all(s: Seq<bool>) -> bool { forall|i: int| 0 <= i < s.len() ==> s[i] }\n"
_VLIB_ORDER = ["abs", "min", "max", "sum", "gcd", "pow", "isqrt", "rev", "sort", "any", "all", "toset"]
# SPEC.md "Sorting (v1)" (2026-10-06): vstd's own sort_by behind one wrapper, with ONE named comparison closure shared
# by the wrapper and the lemma call (two closure literals are two functions to the solver: measured, the facts did
# not transfer); the lemma states what the tasks read (length, sortedness as the plain forall, the multiset).
_VLIB["sort"] = (
    "pub open spec fn t_leq() -> spec_fn(int, int) -> bool { |a: int, b: int| a <= b }\n"
    "pub open spec fn t_sort(s: Seq<int>) -> Seq<int> { s.sort_by(t_leq()) }\n"
    "pub proof fn t_sort_spec(s: Seq<int>)\n"
    "    ensures t_sort(s).len() == s.len(),\n"
    "        forall|i: int, j: int| 0 <= i < j < t_sort(s).len() ==> t_sort(s)[i] <= t_sort(s)[j],\n"
    "        s.to_multiset() =~= t_sort(s).to_multiset(),\n"
    "{\n"
    "    s.lemma_sort_by_ensures(t_leq());\n"
    "    s.to_multiset_ensures();\n"
    "    t_sort(s).to_multiset_ensures();\n"
    "    assert(vstd::relations::sorted_by(t_sort(s), t_leq()));\n"
    "    assert forall|i: int, j: int| 0 <= i < j < t_sort(s).len() implies t_sort(s)[i] <= t_sort(s)[j] by {\n"
    "        assert(t_leq()(t_sort(s)[i], t_sort(s)[j]));\n"
    "    }\n"
    "}\n")


# SPEC.md "Comprehensions (v1)" (2026-10-06): one `spec fn` per comprehension, recursing from the end, with a broadcast
# lemma carrying the ensures its shape admits (as t_rev_spec does), revealed with fuel inside the proof fn.
_COMP_INDEX: dict = {}
# PREDICT T45: the shapes some instance of which ranges over a prefix `s[0..e]`; each gets two more broadcast lemmas,
# `t_comp{k}_prefix` (the prefix of length n is the one of length n - 1 and the element at n - 1, under the subrange
# extensionality that the drop_last recursion needs at every step) and `t_comp{k}_whole` (the prefix of the full
# length is the whole), so a loop invariant over `s[0..i]` meets a postcondition over `s` (count_evens_skip)
_COMP_PREFIX: set = set()


def _source_elem(src):
    """The element type of a sequence source, typed in the scope the lowering reads; None when it does not type as a
    sequence."""
    import check_wf
    try:
        t, errs = check_wf.expression_type(src, dict(_SCOPE), functions=dict(_SCOPE_FUNS),
                                           datatypes=dict(_SCOPE_DTYPES))
    except Exception:                                   # noqa: BLE001
        return None
    return None if errs or not check_wf._is_seq(t) else check_wf._elem(t)


def _comp_key(e: dict) -> str:
    """The comprehension's SHAPE (SPEC.md "Comprehensions (v1)", the lowering paragraph; 2026-10-06, with the early
    exits): the bound variable, the condition, the body and whether the source is a sequence or a range. Two
    comprehensions of one shape over different sources (a prefix `s[0..i]` and the whole `s`) share one spec fn,
    and the kernel equates the two calls by its own sequence axioms. The source's element type is part of the key
    when it is not int, so one shape over sources of different element types gets one spec fn per element type."""
    import json
    c = e["comp"]
    ren = {c["var"]: {"var": "$0"}}                  # PREDICT T52: up to the bound variable's name, as lower_lean's
    key = {"cond": subst(c["cond"], ren), "body": subst(c["body"], ren), "range": "lo" in c}
    if "seq" in c:
        elem = _source_elem(c["seq"])
        if elem not in (None, "int"):
            key["elem"] = elem
    return json.dumps(key, sort_keys=True)


def _comp_free(node: dict) -> list:
    def walk(x, bound: frozenset) -> set:
        if isinstance(x, dict):
            if "var" in x and len(x) == 1:
                return set() if x["var"] in bound else {x["var"]}
            if "comp" in x:
                c = x["comp"]
                inner = bound | {c["var"]}
                out = set()
                for k in ("seq", "lo", "hi"):
                    if k in c:
                        out |= walk(c[k], bound)
                return out | walk(c["cond"], inner) | walk(c["body"], inner)
            if "forall" in x or "exists" in x:
                q = x.get("forall") or x.get("exists")
                rng = walk(q["in"], bound) if "in" in q else walk(q["lo"], bound) | walk(q["hi"], bound)
                return rng | walk(q["body"], bound | {q["var"]})
            if "call" in x:
                return set().union(*(walk(a, bound) for a in x["call"]["args"])) if x["call"]["args"] else set()
            return set().union(*(walk(v, bound) for v in x.values())) if x else set()
        if isinstance(x, list):
            return set().union(*(walk(v, bound) for v in x)) if x else set()
        return set()
    c = node["comp"]
    return sorted(walk(c["cond"], frozenset({c["var"]})) | walk(c["body"], frozenset({c["var"]})))


def _comp_register(task: dict, body: list) -> None:
    _COMP_INDEX.clear()
    _COMP_PREFIX.clear()

    def walk(x):
        if isinstance(x, dict):
            if "comp" in x:
                _COMP_INDEX.setdefault(_comp_key(x), (len(_COMP_INDEX) + 1, x))
                src = x["comp"].get("seq")
                if isinstance(src, dict) and src.get("op") == "slice" and src["args"][1] == {"int": 0}:
                    _COMP_PREFIX.add(_comp_key(x))
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(task.get("requires", []))
    walk(task.get("ensures", []))
    walk(task.get("spec_funs", []))
    walk(body or [])
    walk(task.get("methods", []))
    walk(task.get("decreases"))


def _comp_blocks(task: dict, body: list) -> list:
    """The Verus text of every registered comprehension: its spec fn and its broadcast lemma."""
    import check_wf
    import tshape
    hints = tshape._scope_of(task, body)
    funs = {f["name"]: f for f in task.get("spec_funs", [])}
    out = []
    for key, (k, e) in sorted(_COMP_INDEX.items(), key=lambda kv: kv[1][0]):
        c = e["comp"]
        v = c["var"]
        fvs = [n for n in _comp_free(e) if n in hints]
        if "seq" in c:
            try:
                src_t, errs = check_wf.expression_type(c["seq"], dict(hints), functions=funs)
            except Exception:                               # noqa: BLE001
                src_t, errs = None, ["untypeable"]
            if errs or not (src_t == "seq" or (isinstance(src_t, dict) and "seq" in src_t)):
                raise NotImplementedError("verus: a comprehension's source could not be typed here")
            elem_t = "int" if src_t == "seq" else src_t["seq"]
        else:
            src_t, elem_t = None, "int"
        h2 = dict(hints)
        h2[v] = elem_t
        try:
            body_t, errs = check_wf.expression_type(c["body"], h2, functions=funs)
        except Exception:                                   # noqa: BLE001
            body_t, errs = None, ["untypeable"]
        if errs or body_t is None:
            raise NotImplementedError("verus: a comprehension's body could not be typed here")
        params = ([f"t_s: {_vty(src_t)}"] if "seq" in c else ["t_a: int", "t_b: int"]) + [f"{n}: {_vty(hints[n])}" for n in fvs]
        args = ", ".join((["t_s"] if "seq" in c else ["t_a", "t_b"]) + fvs)
        rec_args = ", ".join((["t_s.drop_last()"] if "seq" in c else ["t_a", "t_b - 1"]) + fvs)
        is_filter = c["body"] == {"var": v}
        is_map = c["cond"] == {"bool": True}
        size = "t_s.len()" if "seq" in c else "(if t_a <= t_b { t_b - t_a } else { 0 })"
        base = "t_s.len() == 0" if "seq" in c else "t_b <= t_a"
        last = "t_s.last()" if "seq" in c else "t_b - 1"
        call = f"t_comp{k}({args})"
        ens = [f"(#[trigger] {call}).len() {'==' if is_map else '<='} {size}"]
        idx = {"var": "t_i"}
        if is_map:
            elem_at = {"op": "at", "args": [{"var": "t_s"}, idx]} if "seq" in c else {"op": "+", "args": [{"var": "t_a"}, idx]}
            img = subst(c["body"], {v: elem_at})
            ens.append(f"forall|t_i: int| 0 <= t_i < {call}.len() ==> {call}[t_i] == {expr(img)}")
        if is_filter:
            # the element is `t_comp{k}(...)[t_i]`: a placeholder name is rendered, then replaced by the call's text
            # (a `let` block inside a quantifier does not parse in a Verus ensures)
            holds = subst(c["cond"], {v: {"op": "at", "args": [{"var": "t_cr"}, idx]}})
            holds_txt = expr(holds)
            if "t_cr" in holds_txt:
                ens.append(f"forall|t_i: int| 0 <= t_i < {call}.len() ==> {holds_txt.replace('t_cr', call)}")
            else:
                # a condition that does not name the element leaves `call.len()` as the only term of the bounds, which
                # mentions no t_i, so the element term is the trigger
                ens.append(f"forall|t_i: int| #![trigger {call}[t_i]] 0 <= t_i < {call}.len() ==> {holds_txt}")
        rec_call = f"t_comp{k}_spec({rec_args})"
        out.append(
            f"pub open spec fn t_comp{k}({', '.join(params)}) -> Seq<{_vty(body_t)}>\n    decreases {size},\n"
            f"{{ if {base} {{ Seq::empty() }} else {{ let t_p = t_comp{k}({rec_args}); let {v} = {last}; "
            f"if {expr(c['cond'])} {{ t_p.push({expr(c['body'])}) }} else {{ t_p }} }} }}\n"
            f"pub broadcast proof fn t_comp{k}_spec({', '.join(params)})\n    ensures {', '.join(ens)},\n    decreases {size},\n"
            f"{{ if !({base}) {{ {rec_call}; }} }}\n")
        if key in _COMP_PREFIX and "seq" in c:
            # PREDICT T45 (`_COMP_PREFIX`): the element at n - 1 named by a placeholder, as the filter's ensures does
            fv_args = "".join(f", {n}" for n in fvs)
            fv_params = "".join(f", {n}: {_vty(hints[n])}" for n in fvs)
            at_last = {"op": "at", "args": [{"var": "t_s"}, {"op": "-", "args": [{"var": "t_n"}, {"int": 1}]}]}
            pre_n = f"t_comp{k}(t_s.subrange(0, t_n - 1){fv_args})"
            step = (f"if {expr(subst(c['cond'], {v: at_last}))} {{ {pre_n}.push({expr(subst(c['body'], {v: at_last}))}) }} "
                    f"else {{ {pre_n} }}")
            out.append(
                f"pub broadcast proof fn t_comp{k}_prefix(t_s: {_vty(src_t)}, t_n: int{fv_params})\n"
                f"    requires 0 < t_n <= t_s.len(),\n"
                f"    ensures #[trigger] t_comp{k}(t_s.subrange(0, t_n){fv_args}) == ({step}),\n"
                f"{{ assert(t_s.subrange(0, t_n).drop_last() =~= t_s.subrange(0, t_n - 1)); }}\n"
                f"pub broadcast proof fn t_comp{k}_whole(t_s: {_vty(src_t)}{fv_params})\n"
                f"    ensures #[trigger] t_comp{k}(t_s.subrange(0, t_s.len() as int){fv_args}) == t_comp{k}(t_s{fv_args}),\n"
                f"{{ assert(t_s.subrange(0, t_s.len() as int) =~= t_s); }}\n")
    return out


# SPEC.md "Higher-order calls (v1)" (2026-10-06): fold, max_by, min_by and sort_by with a lambda argument. Each call
# shape (the op and its lambda, parameters renamed $0, $1) is one spec fn in PREFIX form, over the first t_n elements
# of t_s, as lower_dafny's are: a call on s[0..e] and one on s are one unfolding apart, so a loop invariant over a
# prefix meets a postcondition over the whole by congruence (a drop_last recursion, vstd's fold_left shape, would need
# the subrange extensionality at every step). Measured first on a hand probe (2026-10-06, 14 verified, 0 errors):
# fold by its definition at the default fuel; max_by/min_by through the index of the chosen element, with a
# broadcast lemma (bounds, key order) proved by induction; sort_by as a stable insertion sort (a later element goes
# after the equal keys before it), since vstd's lemma_sort_by_ensures requires a total ORDER (antisymmetric,
# relations.rs) and a key comparison is only a preorder. Its facts (length, multiset, membership both ways, key
# order over all pairs) come from three insertion lemmas and to_multiset_ensures, with each count term named (the
# contains <==> count > 0 fact triggers on a count term only: measured, the membership asserts failed without them).
# A lambda whose body is partial is refused by name.
_HOF_OPS = frozenset({"fold", "sort_by", "max_by", "min_by"})
_HOF_INDEX: dict = {}      # json key of (op, lambda body, parameters renamed) -> (k, node)
_HOF_NAME = {"fold": "t_fold", "sort_by": "t_sortby", "max_by": "t_maxby", "min_by": "t_minby"}


def _hof_parts(e: dict):
    """(lambda node, the sequence argument, fold's initial value or None) of a higher-order call."""
    a = e["args"]
    if e["op"] == "fold":
        return a[0], a[2], a[1]
    return a[1], a[0], None


def _hof_key(e: dict) -> str:
    """The call's shape up to the names of its lambda's parameters, so an invariant's `(a, y) => a + w * y` and an
    ensures' `(a, x) => a + w * x` are one function (measured in Dafny: as two, they never met)."""
    import json
    lam, src, _ = _hof_parts(e)
    ren = {v: {"var": f"${k}"} for k, v in enumerate(lam["lam"]["vars"])}
    key = {"op": e["op"], "body": subst(lam["lam"]["body"], ren)}
    elem = _source_elem(src)                            # the parameters' types follow the source's element type
    if elem not in (None, "int"):
        key["elem"] = elem
    return json.dumps(key, sort_keys=True)


def _hof_fv(x, bound: frozenset) -> set:
    """Free variable names of an expression, binders of quantifiers, comprehensions and lambdas subtracted."""
    if isinstance(x, dict):
        if "var" in x and len(x) == 1:
            return set() if x["var"] in bound else {x["var"]}
        if "lam" in x:
            return _hof_fv(x["lam"]["body"], bound | set(x["lam"]["vars"]))
        if "comp" in x:
            c = x["comp"]
            out = set()
            for k in ("seq", "lo", "hi"):
                if k in c:
                    out |= _hof_fv(c[k], bound)
            inner = bound | {c["var"]}
            return out | _hof_fv(c["cond"], inner) | _hof_fv(c["body"], inner)
        if "forall" in x or "exists" in x:
            q = x.get("forall") or x.get("exists")
            rng = _hof_fv(q["in"], bound) if "in" in q else _hof_fv(q["lo"], bound) | _hof_fv(q["hi"], bound)
            return rng | _hof_fv(q["body"], bound | {q["var"]})
        return set().union(*(_hof_fv(v, bound) for v in x.values())) if x else set()
    if isinstance(x, list):
        return set().union(*(_hof_fv(v, bound) for v in x)) if x else set()
    return set()


def _hof_free(e: dict) -> list:
    lam = _hof_parts(e)[0]
    return sorted(_hof_fv(lam["lam"]["body"], frozenset(lam["lam"]["vars"])))


def _hof_register(task: dict, body: list) -> None:
    _HOF_INDEX.clear()

    def walk(x):
        if isinstance(x, dict):
            if x.get("op") in _HOF_OPS:
                _HOF_INDEX.setdefault(_hof_key(x), (len(_HOF_INDEX) + 1, x))
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    for part in (task.get("requires", []), task.get("ensures", []), task.get("spec_funs", []), body or [],
                 task.get("methods", []), task.get("decreases")):
        walk(part)


def _hof_prefix(seq: dict):
    """(base, count) of a call's sequence: s[0..e] is (s, e), any other s is (s, len(s))."""
    if isinstance(seq, dict) and seq.get("op") == "slice" and seq["args"][1] == {"int": 0}:
        return seq["args"][0], seq["args"][2]
    return seq, {"op": "len", "args": [seq]}


def _hof_call(e: dict) -> str:
    """The registered spec fn of a higher-order call, applied (SPEC.md "Higher-order calls (v1)")."""
    hit = _HOF_INDEX.get(_hof_key(e))
    if hit is None:
        # a lambda whose free names were rewritten after registration (a loop's state carried as a tuple component)
        raise NotImplementedError(f"verus: a {e['op']} call whose shape was not registered")
    k = hit[0]
    _lam, seq, init = _hof_parts(e)
    base, n = _hof_prefix(seq)
    args = [expr(base), expr(n)] + ([expr(init)] if init is not None else []) + _hof_free(e)
    return f"{_HOF_NAME[e['op']]}{k}({', '.join(args)})"


def _hof_trig(text: str, elem: str) -> str:
    """`text` with its first occurrence of the element `elem` marked as the quantifier's trigger; a key that never
    reads its element has no term to trigger on and is refused by name."""
    if elem not in text:
        raise NotImplementedError("verus: a key that does not read its element is not lowered yet")
    return text.replace(elem, f"(#[trigger] {elem})", 1)


def _hof_blocks(task: dict, body: list) -> list:
    """The Verus text of every registered higher-order call shape: its spec fns and lemmas, in index order."""
    import check_wf
    import tshape
    hints = tshape._scope_of(task, body)
    funs = {f["name"]: f for f in task.get("spec_funs", [])}
    saved = dict(_SCOPE)
    out = []

    def typed(x, h):
        try:
            ty, errs = check_wf.expression_type(x, dict(h), functions=funs)
        except Exception:                                   # noqa: BLE001
            return None
        return None if errs else ty

    def at(s, i):
        return {"op": "at", "args": [s if isinstance(s, dict) else {"var": s}, i if isinstance(i, dict) else {"var": i}]}

    try:
        for _key, (k, e) in sorted(_HOF_INDEX.items(), key=lambda kv: kv[1][0]):
            op = e["op"]
            lam, seq, init = _hof_parts(e)
            names, lbody = lam["lam"]["vars"], lam["lam"]["body"]
            fvs = _hof_free(e)
            for n in fvs:
                if n not in hints:
                    raise NotImplementedError(f"verus: a lambda over a name whose type is not declared here: {n!r}")
            src_t = typed(_hof_prefix(seq)[0], hints)
            if not (src_t == "seq" or (isinstance(src_t, dict) and "seq" in src_t)):
                raise NotImplementedError(f"verus: the sequence of {op} could not be typed here")
            elem_t = "int" if src_t == "seq" else src_t["seq"]
            h2 = dict(hints)
            if op == "fold":
                acc_t = typed(init, hints)
                if acc_t is None:
                    raise NotImplementedError("verus: fold's initial value could not be typed here")
                h2[names[0]], h2[names[1]] = acc_t, elem_t
            else:
                h2[names[0]] = elem_t
            # the names the emitted text binds, typed for expr's operand reads (a map index, a set's membership)
            h2.update({n: src_t for n in ("t_s", "t_r", "t_o", "t_u", "t_p")})
            h2.update({n: elem_t for n in ("t_x", "t_l")})
            _SCOPE.clear()
            _SCOPE.update(h2)
            if defined(lbody) != TRUE:
                raise NotImplementedError(f"verus: a lambda whose body is partial is not lowered yet ({op})")
            T, S = _vty(elem_t), _vty(src_t)
            fparams = [f"{n}: {_vty(hints[n])}" for n in fvs]
            fa = "".join(f", {n}" for n in fvs)
            fnodes = [{"var": n} for n in fvs]
            if op == "fold":
                A = _vty(acc_t)
                out.append(
                    f"pub open spec fn t_fold{k}({', '.join([f't_s: {S}', 't_n: int', f't_init: {A}'] + fparams)}) -> {A}\n"
                    "    decreases t_n,\n"
                    f"{{ if t_n <= 0 {{ t_init }} else {{ let {names[0]} = t_fold{k}(t_s, t_n - 1, t_init{fa}); "
                    f"let {names[1]} = t_s[t_n - 1]; {expr(lbody)} }} }}\n")
                continue
            v = names[0]

            def key_of(x: dict) -> str:
                return expr(subst(lbody, {v: x}))
            if typed(lbody, h2) != "int":
                raise NotImplementedError(f"verus: a key of {op} that is not an int is not lowered yet")
            ps = ", ".join([f"t_s: {S}", "t_n: int"] + fparams)
            if op in ("max_by", "min_by"):
                better, keep = (">", "<=") if op == "max_by" else ("<", ">=")
                nm = _HOF_NAME[op]
                last = at("t_s", {"op": "-", "args": [{"var": "t_n"}, {"int": 1}]})
                chosen = at("t_s", {"call": {"fun": f"{nm}i{k}", "args": [{"var": "t_s"}, {"var": "t_n"}] + fnodes}})
                out.append(
                    f"pub open spec fn {nm}i{k}({ps}) -> int\n    decreases t_n,\n"
                    f"{{ if t_n <= 1 {{ 0 }} else {{ let t_m = {nm}i{k}(t_s, t_n - 1{fa}); "
                    f"if {key_of(last)} {better} {key_of(at('t_s', 't_m'))} {{ t_n - 1 }} else {{ t_m }} }} }}\n"
                    f"pub open spec fn {nm}{k}({ps}) -> {T} {{ t_s[{nm}i{k}(t_s, t_n{fa})] }}\n"
                    f"pub broadcast proof fn {nm}{k}_spec({ps})\n"
                    "    requires 0 < t_n <= t_s.len(),\n"
                    f"    ensures 0 <= #[trigger] {nm}i{k}(t_s, t_n{fa}) < t_n,\n"
                    f"        forall|t_i: int| 0 <= t_i < t_n ==> {_hof_trig(key_of(at('t_s', 't_i')), 't_s[t_i]')} "
                    f"{keep} {key_of(chosen)},\n"
                    "    decreases t_n,\n"
                    f"{{ if t_n > 1 {{ {nm}{k}_spec(t_s, t_n - 1{fa}); }} }}\n")
                continue
            # sort_by: the stable insertion sort and its lemmas, the hand probe's text with the key filled in
            ins, bnd, srt, perm, sb = (f"t_sbins{k}", f"t_sbbound{k}", f"t_sbsorted{k}", f"t_sbperm{k}",
                                       f"t_sortby{k}")
            insc = {"call": {"fun": ins, "args": [{"var": "t_r"}, {"var": "t_x"}] + fnodes}}
            ins_txt = expr(insc)
            o = {"call": {"fun": sb, "args": [{"var": "t_s"}, {"var": "t_n"}] + fnodes}}
            o_txt = expr(o)
            kx, kl = key_of({"var": "t_x"}), key_of({"var": "t_l"})
            kr_i = _hof_trig(key_of(at("t_r", "t_i")), "t_r[t_i]")
            kr_j = _hof_trig(key_of(at("t_r", "t_j")), "t_r[t_j]")
            ki_i = _hof_trig(key_of(at(insc, "t_i")), f"{ins_txt}[t_i]")
            ki_j = _hof_trig(key_of(at(insc, "t_j")), f"{ins_txt}[t_j]")
            ko_i = _hof_trig(key_of(at(o, "t_i")), f"{o_txt}[t_i]")
            ko_j = _hof_trig(key_of(at(o, "t_j")), f"{o_txt}[t_j]")
            empty = f"Seq::<{T}>::empty()"
            rx = ", ".join([f"t_r: {S}", f"t_x: {T}"] + fparams)
            out.append(
                f"pub open spec fn {ins}({rx}) -> {S}\n    decreases t_r.len(),\n"
                f"{{ if t_r.len() == 0 {{ seq![t_x] }} else {{ let t_l = t_r.last(); "
                f"if {kl} <= {kx} {{ t_r.push(t_x) }} else {{ {ins}(t_r.drop_last(), t_x{fa}).push(t_l) }} }} }}\n"
                f"pub open spec fn {sb}({ps}) -> {S}\n    decreases t_n,\n"
                f"{{ if t_n <= 0 {{ {empty} }} else {{ {ins}({sb}(t_s, t_n - 1{fa}), t_s[t_n - 1]{fa}) }} }}\n"
                f"proof fn {perm}({rx})\n"
                f"    ensures {ins_txt}.len() == t_r.len() + 1,\n"
                f"        {ins_txt}.to_multiset() =~= t_r.to_multiset().insert(t_x),\n"
                "    decreases t_r.len(),\n{\n"
                "    t_r.to_multiset_ensures();\n"
                f"    if t_r.len() == 0 {{\n        assert(t_r =~= {empty});\n        {empty}.to_multiset_ensures();\n"
                f"        assert(seq![t_x] =~= {empty}.push(t_x));\n"
                f"    }} else {{\n        let t_l = t_r.last();\n        if !({kl} <= {kx}) {{\n"
                f"            let t_p = t_r.drop_last();\n            {perm}(t_p, t_x{fa});\n"
                f"            t_p.to_multiset_ensures();\n            {ins}(t_p, t_x{fa}).to_multiset_ensures();\n"
                "            assert(t_r =~= t_p.push(t_l));\n        }\n    }\n}\n"
                f"proof fn {bnd}({rx}, t_b: int)\n"
                f"    requires forall|t_i: int| 0 <= t_i < t_r.len() ==> {kr_i} <= t_b,\n        {kx} <= t_b,\n"
                f"    ensures forall|t_i: int| 0 <= t_i < {ins_txt}.len() ==> {ki_i} <= t_b,\n"
                "    decreases t_r.len(),\n{\n"
                f"    {perm}(t_r, t_x{fa});\n"
                f"    if t_r.len() > 0 {{\n        let t_l = t_r.last();\n        if !({kl} <= {kx}) {{\n"
                f"            {bnd}(t_r.drop_last(), t_x{fa}, t_b);\n            {perm}(t_r.drop_last(), t_x{fa});\n"
                "        }\n    }\n}\n"
                f"proof fn {srt}({rx})\n"
                f"    requires forall|t_i: int, t_j: int| 0 <= t_i < t_j < t_r.len() ==> {kr_i} <= {kr_j},\n"
                f"    ensures forall|t_i: int, t_j: int| 0 <= t_i < t_j < {ins_txt}.len() ==> {ki_i} <= {ki_j},\n"
                "    decreases t_r.len(),\n{\n"
                f"    {perm}(t_r, t_x{fa});\n"
                f"    if t_r.len() > 0 {{\n        let t_l = t_r.last();\n        if !({kl} <= {kx}) {{\n"
                f"            let t_p = t_r.drop_last();\n            {srt}(t_p, t_x{fa});\n"
                f"            {bnd}(t_p, t_x{fa}, {kl});\n            {perm}(t_p, t_x{fa});\n"
                "        }\n    }\n}\n"
                f"proof fn {sb}_spec({ps})\n    requires 0 <= t_n <= t_s.len(),\n"
                f"    ensures {o_txt}.len() == t_n,\n"
                f"        {o_txt}.to_multiset() =~= t_s.subrange(0, t_n).to_multiset(),\n"
                f"        forall|t_i: int, t_j: int| 0 <= t_i < t_j < t_n ==> {ko_i} <= {ko_j},\n"
                "    decreases t_n,\n{\n"
                f"    if t_n > 0 {{\n        let t_p = {sb}(t_s, t_n - 1{fa});\n        {sb}_spec(t_s, t_n - 1{fa});\n"
                f"        {perm}(t_p, t_s[t_n - 1]{fa});\n        {srt}(t_p, t_s[t_n - 1]{fa});\n"
                "        assert(t_s.subrange(0, t_n) =~= t_s.subrange(0, t_n - 1).push(t_s[t_n - 1]));\n"
                "        t_s.subrange(0, t_n - 1).to_multiset_ensures();\n"
                f"    }} else {{\n        assert(t_s.subrange(0, 0) =~= {empty});\n    }}\n}}\n"
                f"pub broadcast proof fn {sb}_mem({ps})\n    requires 0 <= t_n <= t_s.len(),\n"
                f"    ensures (#[trigger] {o_txt}).len() == t_n,\n"
                f"        forall|t_i: int, t_j: int| 0 <= t_i < t_j < t_n ==> {ko_i} <= {ko_j},\n"
                f"        forall|t_i: int| 0 <= t_i < t_n ==> {o_txt}.contains(#[trigger] t_s[t_i]),\n"
                f"        forall|t_i: int| 0 <= t_i < t_n ==> t_s.subrange(0, t_n).contains(#[trigger] {o_txt}[t_i]),\n"
                "        t_n == t_s.len() ==> t_s.subrange(0, t_n) == t_s,\n{\n"
                f"    {sb}_spec(t_s, t_n{fa});\n"
                f"    let t_o = {o_txt};\n    let t_u = t_s.subrange(0, t_n);\n"
                "    t_o.to_multiset_ensures();\n    t_u.to_multiset_ensures();\n"
                "    assert forall|t_i: int| 0 <= t_i < t_n implies t_o.contains(t_s[t_i]) by {\n"
                "        assert(t_u[t_i] == t_s[t_i]);\n        assert(t_u.contains(t_s[t_i]));\n"
                "        assert(t_u.to_multiset().count(t_s[t_i]) > 0);\n"
                "        assert(t_o.to_multiset().count(t_s[t_i]) > 0);\n    }\n"
                "    assert forall|t_i: int| 0 <= t_i < t_n implies t_u.contains(t_o[t_i]) by {\n"
                "        assert(t_o.contains(t_o[t_i]));\n"
                "        assert(t_o.to_multiset().count(t_o[t_i]) > 0);\n"
                "        assert(t_u.to_multiset().count(t_o[t_i]) > 0);\n    }\n"
                "    if t_n == t_s.len() {\n        assert(t_s.subrange(0, t_n) =~= t_s);\n    }\n}\n")
    finally:
        _SCOPE.clear()
        _SCOPE.update(saved)
    return out


def _comp_lemma_lines(ind: str, loop: bool = False) -> list:
    """The fuel and `broadcast use` lines a proof fn needs for the registered comprehensions. A loop's helper gets
    them only for a shape over a prefix (PREDICT T45, `_COMP_PREFIX`): its invariant is where a prefix is read."""
    out = []
    for key, (k, _node) in sorted(_COMP_INDEX.items(), key=lambda kv: kv[1][0]):
        if loop and key not in _COMP_PREFIX:
            continue
        out.append(f"{ind}reveal_with_fuel(t_comp{k}, 6);")
        out.append(f"{ind}broadcast use t_comp{k}_spec;")
        if key in _COMP_PREFIX and "seq" in _node["comp"]:
            out.append(f"{ind}broadcast use t_comp{k}_prefix;")
            out.append(f"{ind}broadcast use t_comp{k}_whole;")
    return out


def _hof_lemma_lines(ind: str) -> list:
    """The `broadcast use` lines a proof fn needs for the registered shapes (fold needs none: its one unfolding per
    loop step is the default fuel)."""
    out = []
    for _key, (k, e) in sorted(_HOF_INDEX.items(), key=lambda kv: kv[1][0]):
        if e["op"] in ("max_by", "min_by"):
            out.append(f"{ind}broadcast use {_HOF_NAME[e['op']]}{k}_spec;")
        elif e["op"] == "sort_by":
            out.append(f"{ind}broadcast use t_sortby{k}_mem;")
    return out


def _hof_unroll(e: dict, budget: list, spec_funs) -> dict:
    """A ground higher-order call in a certificate formula as the expression it denotes (SPEC.md "Higher-order calls
    (v1)"), so compute_only evaluates it: a fold the nested lambda body, a max_by/min_by the nested choice; a sort_by
    is not unrolled (the certificate is refused), nor is a source that is not a display or a constant slice of one."""
    op = e["op"]
    lam, seq, init = _hof_parts(e)
    if op == "sort_by":
        raise ValueError("a ground sort_by is not unrolled in a certificate")
    src = _unroll(seq, budget, spec_funs)
    lo = hi = None
    if src.get("op") == "slice" and "int" in src["args"][1] and "int" in src["args"][2]:
        lo, hi = src["args"][1]["int"], src["args"][2]["int"]
        src = src["args"][0]
    if "_seq" in src:
        elems = [{"int": x} for x in src["_seq"]]
    elif "_nested_seq" in src:
        elems = list(src["_nested_seq"])
    elif src.get("op") == "seq":
        elems = list(src["args"])
    else:
        raise ValueError(f"{op} over a source that is not a display")
    if lo is not None:
        if not 0 <= lo <= hi <= len(elems):
            raise ValueError(f"{op} over a slice outside its display")
        elems = elems[lo:hi]
    names, lbody = lam["lam"]["vars"], lam["lam"]["body"]
    budget[0] -= len(elems)
    if budget[0] < 0:
        raise ValueError("higher-order unroll budget exhausted")
    if op == "fold":
        acc = init
        for x in elems:
            acc = subst(lbody, {names[0]: acc, names[1]: x})
        return _unroll(acc, budget, spec_funs)
    if not elems:
        raise ValueError(f"{op} of an empty seq in a certificate")
    if len(elems) > 8:
        raise ValueError(f"{op} over more than 8 elements is not unrolled (the choice doubles per element)")
    better = ">" if op == "max_by" else "<"
    m = elems[0]
    for x in elems[1:]:
        m = {"ite": {"cond": {"op": better, "args": [subst(lbody, {names[0]: x}), subst(lbody, {names[0]: m})]},
                     "then": x, "else": m}}
    return _unroll(m, budget, spec_funs)


def _strlib2_lemma_args(x) -> list:
    """Every second-wave string use with a lemma to state (SPEC.md "The string library (v2)"): rfind's bounds, and
    the stripped length of strip/lstrip/rstrip with a character set; as (lemma name, [args]) in reading order."""
    out = []
    if isinstance(x, dict):
        op, args = x.get("op"), x.get("args", [])
        if op == "rfind" and len(args) == 2:
            out.append(("t_lemma_rfind_bounds", list(args)))
        if op == "ljust":
            out.append(("t_lemma_ljust", list(args) if len(args) == 3 else list(args) + [{"int": 32}]))
        if op in ("strip", "lstrip", "rstrip") and len(args) == 2:
            out.append(({"strip": "t_lemma_stripc_len", "lstrip": "t_lemma_lstripc_len",
                         "rstrip": "t_lemma_rstripc_len"}[op], list(args)))
        for v in x.values():
            out += _strlib2_lemma_args(v)
    elif isinstance(x, list):
        for v in x:
            out += _strlib2_lemma_args(v)
    return out


def _extrema_args(x) -> list:
    """Every max(s)/min(s) of one argument under x, as (s, "max"|"min") pairs in reading order."""
    out = []
    if isinstance(x, dict):
        args = x.get("args", [])
        if x.get("op") in ("min", "max") and len(args) == 1:
            out.append((args[0], x["op"]))
        for v in x.values():
            out += _extrema_args(v)
    elif isinstance(x, list):
        for v in x:
            out += _extrema_args(v)
    return out


def _pow_literals(x) -> list:
    """Every pow(e, k) with a literal 2 <= k <= 8 under x, as (e, k) pairs in reading order."""
    out = []
    if isinstance(x, dict):
        args = x.get("args", [])
        if x.get("op") == "pow" and len(args) == 2 and isinstance(args[1], dict) and set(args[1]) == {"int"} \
                and 2 <= args[1]["int"] <= 8:
            out.append((args[0], args[1]["int"]))
        for v in x.values():
            out += _pow_literals(v)
    elif isinstance(x, list):
        for v in x:
            out += _pow_literals(v)
    return out


def _mentions_comp_or_lib(e) -> bool:
    """Whether an expression holds a comprehension or a library/sort call (SPEC.md 2026-10-06 landings)."""
    lib = {"min", "max", "abs", "sum", "gcd", "pow", "isqrt", "rev", "sort", "any", "all", "toset"}
    if isinstance(e, dict):
        if "comp" in e or e.get("op") in lib:
            return True
        return any(_mentions_comp_or_lib(v) for v in e.values())
    if isinstance(e, list):
        return any(_mentions_comp_or_lib(v) for v in e)
    return False


def _free_vars(e) -> set:
    if isinstance(e, dict):
        if "var" in e and len(e) == 1:
            return {e["var"]}
        return set().union(*(_free_vars(v) for v in e.values())) if e else set()
    if isinstance(e, list):
        return set().union(*(_free_vars(v) for v in e)) if e else set()
    return set()


def _sort_args(e) -> list:
    """Every argument of a `sort` node in `e` (SPEC.md "Sorting (v1)"), outermost first."""
    out = []
    if isinstance(e, dict):
        if e.get("op") == "sort" and e.get("args"):
            out.append(e["args"][0])
        for v in e.values():
            out += _sort_args(v)
    elif isinstance(e, list):
        for v in e:
            out += _sort_args(v)
    return out


def _sort_lemma_lines(e, ind: str) -> list:
    """`t_sort_spec(arg);` for each sort in `e`: the facts the solver needs about that sort, stated beside the use."""
    return [f"{ind}t_sort_spec({expr(a)});" for a in _sort_args(e)]


def _lib_blocks(task: dict, body: list) -> list:
    """The library definitions this task uses, `abs` first (t_gcd calls it)."""
    import tshape
    used = set(tshape.uses_ops(body or [], task, set(_VLIB)))
    if "gcd" in used:
        used.add("abs")
    return [_VLIB[n] for n in _VLIB_ORDER if n in used]


def _ctor_literals(e, out: list) -> list:
    """Every constructor literal in an expression, inner ones too, each once."""
    if isinstance(e, dict):
        if "ctor" in e and e not in out:
            out.append(e)
        for v in e.values():
            _ctor_literals(v, out)
    elif isinstance(e, list):
        for v in e:
            _ctor_literals(v, out)
    return out


def _set_membership_facts(task: dict, formula: dict) -> str:
    """SPEC.md "Datatypes (v3): recursion" with "Quantifiers over a collection" (2026-10-07): for each constructor
    literal in a certificate and each set-valued spec fn of one parameter of its datatype, the set's elements as
    asserted memberships, computed by the interpreter and re-proved by the kernel from the revealed definition.
    Refuting a quantifier over such a set needs an element to instantiate it at, and the SMT arm has no term naming
    one (measured on a BST insert twin: `is_bst` of a ground tree was not refuted until `view(c).contains(0)` was
    stated)."""
    lines = []
    funs = interp.funs_of(task, task.get("body") or [])
    for c in _ctor_literals(formula, []):
        for name, f in sorted(_SCOPE_FUNS.items()):
            ps = f.get("params", [])
            if (f.get("result") != "set" or len(ps) != 1
                    or ps[0]["type"] != {"datatype": c["ctor"]["dtype"]}):
                continue
            try:
                val = interp.ev({"call": {"fun": name, "args": [c]}}, {}, funs, interp.St())
            except Exception:                                 # noqa: BLE001  (no fact is better than a guessed one)
                continue
            lines += [f"    assert({name}({expr(c)}).contains({k}int));\n" for k in sorted(val)]
    return "".join(lines)


def _structural_rec_funs() -> list:
    """The spec funs in scope that recurse on a datatype parameter (SPEC.md "Datatypes (v3): recursion")."""
    out = []
    for name, f in sorted(_SCOPE_FUNS.items()):
        dec = f.get("decreases") or {}
        ptypes = {p["name"]: p["type"] for p in f.get("params", [])}
        if (_calls(f.get("body") or {}, name) and "var" in dec
                and isinstance(ptypes.get(dec["var"]), dict) and "datatype" in ptypes[dec["var"]]):
            out.append(name)
    return out


def _ctor_depth(e) -> int:
    """The deepest nesting of constructor literals in an expression."""
    if isinstance(e, dict):
        inner = max([_ctor_depth(v) for v in e.values()] or [0])
        return inner + 1 if "ctor" in e else inner
    if isinstance(e, list):
        return max([_ctor_depth(v) for v in e] or [0])
    return 0


def _ground_certificate_comps(e, budget: list):
    """Expand unregistered ground integer comprehensions, retaining every filter
    and mapped expression for compute_only to check. Registered shapes keep
    their existing proof route. See PREDICT-2026-10-10-certificate-sweep.md.
    """
    if isinstance(e, list):
        return [_ground_certificate_comps(v, budget) for v in e]
    if not isinstance(e, dict):
        return e
    if "comp" not in e or _comp_key(e) in _COMP_INDEX:
        return {k: _ground_certificate_comps(v, budget) for k, v in e.items()}
    c = e["comp"]
    import check_wf
    body_type, errors = check_wf.expression_type(
        c["body"], {**_SCOPE, c["var"]: "int"},
        functions=dict(_SCOPE_FUNS), datatypes=dict(_SCOPE_DTYPES))
    if errors or body_type != "int":
        raise NotImplementedError("verus: a ground certificate comprehension with a non-integer body "
                                  "is not lowered yet (SPEC.md 'Comprehensions (v1)')")
    if "seq" in c:
        src = c["seq"]
        if "_seq" in src and all(type(x) is int for x in src["_seq"]):
            elems = [{"int": x} for x in src["_seq"]]
        elif src.get("op") == "seq" and all(set(x) == {"int"} and type(x["int"]) is int
                                             for x in src["args"]):
            elems = src["args"]
        else:
            raise NotImplementedError("verus: a ground certificate comprehension over a non-literal integer "
                                      "sequence is not lowered yet (SPEC.md 'Comprehensions (v1)')")
        count = len(elems)
    else:
        try:
            lo, hi = _gint(c["lo"]), _gint(c["hi"])
        except (ValueError, KeyError, TypeError):
            raise NotImplementedError("verus: a certificate comprehension with non-ground bounds "
                                      "is not lowered yet (SPEC.md 'Comprehensions (v1)')") from None
        count = max(0, hi - lo)
        elems = ({"int": x} for x in range(lo, hi))
    budget[0] -= count
    if budget[0] < 0:
        raise NotImplementedError("verus: certificate comprehension expansion budget exhausted")
    out = {"op": "seq", "args": []}
    for x in elems:
        sub = {c["var"]: x}
        inst = {"ite": {"cond": subst(c["cond"], sub),
                        "then": {"op": "seq", "args": [subst(c["body"], sub)]},
                        "else": {"op": "seq", "args": []}}}
        out = {"op": "+", "args": [out, _ground_certificate_comps(inst, budget)]}
    return out


def _certificate(task: dict, twin_body: list, w: dict) -> str | None:
    """The appended t_refutation_certificate block for a measured twin
    witness, or None when the witness is not expressible as a ground
    certificate under the rules in the section comment above."""
    formula = _cert_formula(task, twin_body, w)
    if formula is None:
        return None
    formula = _ground_certificate_comps(formula, [_UNROLL_CAP])
    global _SUFFIX_INT
    saved = _SUFFIX_INT
    _SUFFIX_INT = True
    try:
        body = expr(formula)
    finally:
        _SUFFIX_INT = saved
    if _uses_sets(formula) or _sort_args(formula) or _uses_maps(formula):
        # a formula that sorts (SPEC.md "Sorting (v1)"): sort_by is not computed, its lemma is stated first
        pre = "".join(f"    t_sort_spec({expr(a)});\n" for a in _sort_args(formula))
        # SPEC.md "Datatypes (v3): recursion" (2026-10-07): the SMT arm unfolds a recursive spec fn only to its
        # default fuel, too shallow for a tree witness; each one the formula calls is revealed to the witness's
        # constructor depth plus two (measured on a BST search twin: unproved at the default, accepted so)
        rec = sorted(f for f, d in _SCOPE_FUNS.items() if _calls(d.get("body") or {}, f) and _calls(formula, f))
        depth = _ctor_depth(formula) + 2
        pre += "".join(f"    reveal_with_fuel({f}, {depth});\n" for f in rec)
        pre += _set_membership_facts(task, formula)
        # SPEC.md "Finite sets" (2026-09-27): verus's interpreter does not
        # evaluate a set's cardinality (measured: `assert(set![1int, 2int,
        # 1int].len() == 2) by (compute_only)` fails with "failed to
        # simplify down to true ... empty().insert(1).insert(2).insert(1)
        # .len() == 2"), so a ground formula over sets is discharged by
        # the SMT arm under vstd's own set lemmas (the same file's single
        # `broadcast use`, present whenever the task uses sets). Still a
        # kernel-checked proof of the negated ensures at the witness;
        # verifiers/verus.py's rule is unchanged.
        return (
            "\nverus!{\n\n"
            "// Ground refutation certificate for the measured twin witness.\n"
            "// Over a set the interpreter cannot compute a cardinality, so this\n"
            "// goal is closed by the SMT arm under vstd's set lemmas instead of\n"
            "// by (compute_only); verifiers/verus.py mints REFUTED only if it is\n"
            "// accepted, and a file carrying this name can never mint VERIFIED.\n"
            f"proof fn {CERT_NAME}()\n"
            "{\n"
            f"{pre}"
            f"    assert({body});\n"
            "}\n\n"
            "} // verus!\n")
    return (
        "\nverus!{\n\n"
        "// Ground refutation certificate for the measured twin witness.\n"
        "// The kernel evaluates it with no SMT fallback; verifiers/verus.py\n"
        "// mints REFUTED only if this one goal is accepted, and a file\n"
        "// carrying this name can never mint VERIFIED.\n"
        f"proof fn {CERT_NAME}()\n"
        "{\n"
        f"    assert({body}) by (compute_only);\n"
        "}\n\n"
        "} // verus!\n")


# `witness` is the twin's measured witness (harness.twin_cached). Twin call
# sites pass it; when it is present and ground-certificatable, the lowering
# appends the refutation certificate block (see the section above).
def lower(task: dict, body: list, witness: dict | None = None) -> str:
    global _SUFFIX_INT
    import tshape
    own = names.clashes(task, "verus", body)
    task, body = tshape.desugar_seq_quants(task, body)   # SPEC.md "Quantifiers over a collection": seq ranges as indices
    _EMPTIES.clear()
    _EMPTIES.update(tshape.empty_display_types(task, body, everywhere=True))
    _SCOPE.clear()
    _SCOPE.update(tshape._scope_of(task, body))   # SPEC.md "Maps (v1)" (2026-10-06): the operand types expr reads
    _SCOPE_DTYPES.clear()
    _SCOPE_DTYPES.update({d["name"]: d for d in task.get("datatypes", [])})
    _SCOPE_FUNS.clear()
    _SCOPE_FUNS.update({f["name"]: f for f in task.get("spec_funs", [])})
    # SPEC.md "Exact rationals (v1)" (2026-10-06): Verus has no reals; a task that names one abstains by name
    tshape.abstain_on_reals(task, body, "verus")
    tshape.abstain_on_library(task, body, "verus", carried=VERUS_LIB)   # SPEC.md "The library (v1)" (2026-10-06)
    # PREDICT T44: `break` and `continue` rewritten into `return` and branches (tshape.desugar_exits); `while true` stays
    task, body = tshape.desugar_par(task, body)          # PREDICT T47: a parallel loop as its sequential `for`
    from return_flow import require_assigned_return
    require_assigned_return(task, body, "verus")
    task, body = tshape.desugar_exits(task, body)
    task, body, witness = tshape.desugar_heap(task, body, witness)   # PREDICT T53: copy-in/copy-out
    task, body, witness = tshape.desugar_tables(task, body, witness)   # SPEC.md "Memory (v1)"
    tshape.abstain_on_floats(task, body, "verus")        # SPEC.md "Floats (v1)" (PREDICT T48)
    # NAMES (2026-09-11, ROADMAP 13.2): sanitize away any identifier that
    # collides with a Verus/Rust reserved word, before either lowering
    # path renders anything -- see names.py's module docstring. `task` is
    # returned unchanged (`is`) when nothing needs a rename, which is
    # every previously-committed task. `_certificate` below runs on this
    # SAME renamed task/body, with `witness`'s own keys renamed to match
    # (`names.remap_witness`) -- see that function's own docstring.
    twin_body = body if body is not task.get("body") else None
    task, renames = names.sanitize(task, names.KEYWORDS["verus"],
                                    uppercase_ok=True, kernel="verus", clash=own)
    # the twin body renamed under the same mapping, kept a separate
    # object from task["body"] (2026-09-11, names.rename_body's note)
    body = names.rename_body(twin_body, renames) if twin_body is not None else task["body"]
    witness = names.remap_witness(witness, renames)
    # Both tables are keyed by the names and by the node objects of the task
    # as it is now, so they are filled after the renaming: a comprehension
    # or an empty display inside a renamed task would otherwise not be found.
    # Unrenamed tasks keep their own objects, so their tables are the same.
    _EMPTIES.clear()
    _EMPTIES.update(tshape.empty_display_types(task, body, everywhere=True))
    _SCOPE.clear()           # the operand types expr reads, keyed by the names it will now see
    _SCOPE.update(tshape._scope_of(task, body))
    _SCOPE_FUNS.clear()
    _SCOPE_FUNS.update({f["name"]: f for f in task.get("spec_funs", [])})
    _SPEC_FUN_DOMAIN.clear()
    _SCOPE_DTYPES.clear()   # again, with the renamed fields e.f now reads (SPEC.md "Datatypes (v2): fields")
    _SCOPE_DTYPES.update({d["name"]: d for d in task.get("datatypes", [])})
    # after the scope above: the comprehension and call keys read the element types of their sources from it
    _comp_register(task, body)   # SPEC.md "Comprehensions (v1)" (2026-10-06)
    _hof_register(task, body)   # SPEC.md "Higher-order calls (v1)" (2026-10-06), on the renamed nodes expr will see
    if task.get("t", 0) == 0:
        if task.get("lemmas"):
            raise NotImplementedError("verus: lemmas are v1 only")
        if task.get("methods"):
            raise NotImplementedError("verus: methods are v1 only")
        # v0 used to emit bare literals to keep its output byte-identical to
        # an earlier baseline. That is unsound as an emission rule: Verus
        # types a literal expression by inference, and an expression built
        # only from non-negative literals infers `nat`, which does not match
        # the `int` return. Measured 2026-09-04 on fz_v0if_141, where the
        # branch value `(3 * 1)` is rejected with E0308 expected int found
        # nat, while the metamorphic rewrite of the same value to
        # `((3 - 0) * 1)` introduces a subtraction, infers int, and verifies.
        # A lowering whose well-formedness depends on whether a constant
        # folds to something non-negative is not a lowering. v0 now suffixes
        # exactly as v1 does.
        _SUFFIX_INT = True
        try:
            src = lower_v0(task, body, witness=witness)
        finally:
            _SUFFIX_INT = False
    else:
        _SUFFIX_INT = True
        try:
            src = _V1(task, frozenset(m["name"] for m in
                                      task.get("methods", []))).emit(body)
        finally:
            _SUFFIX_INT = False
    if witness is not None:
        try:
            cert = _certificate(task, body, witness)
        except NotImplementedError:
            cert = None        # no certificate for this witness: the twin file stands without one (never REFUTED)
        if cert:
            src += cert
    rc = names.rename_comment(renames, "verus")
    if rc:
        src += f"\n// {rc}\n"
    return src


if __name__ == "__main__":
    raise SystemExit(harness.run_all(sys.argv[1:], lower, verus_backend, "rs"))
