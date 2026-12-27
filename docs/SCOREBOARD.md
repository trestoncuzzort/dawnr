# Scoreboard

Every model measured on the same 232 held-out problems, by the same pipeline.
The headline is in [`README.md`](../README.md); the caveats are in
[`LIMITS.md`](LIMITS.md).

A held-out answer is **clean** only when its tests pass and all seven proofs
hold with the twin refuted. An answer all seven prove but whose tests fail is
counted separately as **proven but wrong**. The split has never changed, so
every number here is comparable to every earlier one.

**Since 2026-12-27 the specification check judges by other rules**, so the "after the spec check" column, and every row that counts a checked
specification, is not comparable with a count made on today's code. None was measured again
([LIMITS](LIMITS.md#on-numbers-measured-before-27-december-2026)).

## Where locallm stands against Phi

| model | whose | well formed | tests pass | **clean** | converts | after the spec check |
|---|---|---:|---:|---:|---|---:|
| **locallm, round 4 (10.9M, from scratch)** | **ours** | **209** | 2 | **2** | 2/2 | 1 |
| **locallm, round 5 (25.5M)** | **ours** | 198 | 2 | **2** | 2/2 | 1 |
| **locallm, round 7 (92M, pretrained then specialized)** | **ours** | 136 | 1 | **1** | 1/1 | 1 |
| **locallm, round 7b (the same model, decoded greedily)** | **ours** | 149 | 2 | **2** | 2/2 | **2** |
| **locallm, round 8 (specification-checked pool)** | **ours** | 142 | 2 | **2** | 2/2 | **2** |
| **locallm, round 8 with signature-headed training (best)** | **ours** | 91 | 3 | **3** | 3/3 | **3** |
| **locallm, round 9, core seed 1337 (greedy)** | **ours** | 114 | 2 | **2** | 2/2 | 2 |
| **locallm, round 9, core seed 7 (greedy)** | **ours** | 106 | 2 | **1** | 1/2 | 1 |
| **locallm, round 9, core seed 42 (greedy)** | **ours** | 101 | 3 | **3** | 3/3 | **2** |
| locallm, round 10 (r9's recipe, a reversed session's corpus; regraded 2026-09-21) | ours, provisional | 112 | 6 | **5** | 5/6 | **5** |
| **locallm, round 11: nine seeds of round 9's recipe, trained and decoded on the lab 2026-09-21, graded 2026-09-21, scored 2026-09-26** | **ours** | 98-133 | 2-7 | **2-5** (mean 3.1) | 26 of 33 | spec not yet checked |
| locallm, round 11, the same-seed rerun and two uniform soups | ours | 110-120 | 2-4 | **2-3** | 8 of 10 | spec not yet checked |
| Phi-4-mini, 3.8B | baseline | 12 | 6 | **3** | 50% | 2 |
| Qwen2.5-Coder-1.5B, untrained | baseline | 39 | 13 | **3** | 23% | 2 |
| Qwen3.8-27B-FP8, prompted | reference, far larger | 116 | 81 | **12** | 15% | 11 |
| DeepSeek-Prover-V2-7B, prompted | reference | 39 | 10 | **6** | 60% | 6 |
| Qwen3-235B-A22B-Instruct-2507 (4-bit AWQ), prompted | reference, far larger | 67 | 53 | **11** | 21% | 8 |

Phi's row was regraded on 2026-09-19 beside round 7 and reproduced exactly,
cell for cell, so the comparison is one evaluator and not two.

**On the 200 problems locallm's training data does not already answer, added
2026-09-21.** 32 of the 232 held-out problems have a same-task source in the
training data (`t/DECONTAMINATION-2026-09-21.md`: identical references with names
erased, near-identical statements, the same function found by running corpus
documents on the problem's own assertions, and two held-out problems lifted into
every corpus since round 7 under a Dafny dataset's name). Scored over the other
200 with `t/score_heldout.py`:

| arm | well formed | tests pass | clean | clean on the 32 |
|---|---:|---:|---:|---:|
| locallm, rounds 4 and 5 | 179, 170 | **0, 0** | 0, 0 | 2, 2 |
| locallm, rounds 7, 7b greedy, 8 headed (headline), 8, 9, 9 seed 7 | 73-124 | **0 each** | 0 | 1-3 |
| locallm, round 9 seed 42 | 81 | **1** (spec disagrees) | 1 | 2 |
| locallm, round 10 (regraded) | 84 | **0** | 0 | 5 |
| locallm, round 11, nine seeds | 83-111 | **0 in eight seeds, 2 in one** (mean 0.22) | 0 in eight, 1 in one | 2-5 |
| locallm, round 11, rerun and two soups | 89-101 | **0, 0, 0** | 0, 0, 0 | 2, 3, 3 |
| Phi-4-mini | 8 | 5 | **2** | 1 |
| Qwen2.5-Coder-1.5B, untrained | 32 | 10 | **3** | 0 |
| DeepSeek-Prover-V2-7B | 28 | 6 | **3** | 3 |
| Qwen3-235B | 56 | 44 | **9** | 2 |

Every clean answer locallm has produced is on the 32. On the 200 it writes
well-formed programs and has computed the right function once, with a wrong
specification. That is the number the next run is built to move
(`t/RUN-NEXT-locallm-r12.md`).

**Recited or written, added 2026-09-21.** `t/score_heldout.py --corpus TAG=PATH`
splits a clean count by whether the answer, names erased, is a document of the
corpus that model trained on (answer overlap, after Lewis, Stenetorp and Riedel,
arXiv:2008.02637). MBPP holds the same function under different ids on both sides
of the split, and a closed-book model can score by recalling one:

| locallm arm | clean | recited | **written** |
|---|---:|---:|---:|
| round 4 / round 5 | 2 / 2 | 2 / 2 | **0 / 0** |
| round 7, 7b greedy, 8, 9, 9 seed 7 | 1-2 | 0-1 | **1 each** |
| round 8 headed (the headline), 9 seed 42 | 3 / 3 | 1 / 1 | **2 / 2** |
| round 10, regraded | 5 | 1 | **4** |

Models that never saw these corpora match them on 1 of 23 clean answers, so a
match here is recall rather than convergence. Phi's 3 are all its own. Table,
hashes and method: `t/FINDINGS-r10-and-recitation-2026-09-21.md`.

**Round 10 is provisional.** Regraded from its raw decodes with no cache, it
reproduced its unscored 2026-09-20 table exactly: 5 clean, all 5 agreeing with
their problems. Its recipe is round 9's, seed and core included; only the corpus
differs, by about 1%, and that corpus was built by the pool check the operator
reversed on 2026-09-20. Round 9 wrote 1. Five seeds of round 9's recipe are
being trained to measure whether 1 and 4 are the same distribution
(`t/PREDICT-2026-09-21-recipe-variance.md`).

**Three seeds of one recipe, added 2026-09-20.** The r9 rows answer the
"one lucky draw" objection and were graded against five predictions registered
before any table was read (`t/PREDICT-2026-09-20-seeds-OUTCOME.md`). Clean across
the three greedy seeds is **1 to 3, mean 2.0**; after the specification check,
**1 to 2, mean 1.67**. The spread is 2, which held the prediction that a spread
of 3 would have forced this table's headline into a mean and a range.

One prediction was falsified and it is the column this project was proudest of:
a clean answer from `seed42` **disagrees with its own problem** under
`spec_check.py` (`mbpp_541__check_abundant`, `ensures[0]` false at `args=[2]`).
Until today every locallm arm was 100% on that column. It is not a property of
the method, only of the arms that had been measured.

These three decode greedily. The headline arm above them decodes at temperature
0.5, because `t/gen_fleet.sh` dropped the flag it was given, so the headline's own
seed variance remains unmeasured.

**The 235B row, added 2026-09-20, and what it does not say.** Qwen3-235B-A22B
is about 2,550 times locallm's parameter count and 22B of it is active per
token. It answered the same 232 problems, prompt v3, temperature 0, seed 1, on
four cards at 4-bit. Nothing was truncated: all 232 replies stopped on their
own, median 265 tokens of an 8192 budget, which is worth saying because the
Phi rows in this table were all cut off at their cap.

It solves far more of the problems: 53 of its answers compute the right values
against locallm's 3. It converts far fewer of them: 21 percent reach all seven
kernels with the twin refuted, against locallm's 23 of 25 across every round (3
of 3 in the headline arm), and 8 of its 11 clean answers survive the
specification check against 3 of 3. And it does not
beat the 27B already in this table, which scored 12 on 81 test-passing answers.
Between 27B and 235B the clean count did not move, so on this benchmark the
limit is not parameters.

That is the whole claim this project makes, measured from the other direction:
training on data that seven provers agreed about buys the CONVERSION from a
right answer to a proved one, and buys very little of the answering itself.

**What moved the score.** Giving every training document the signature its own
program declares cut the model's signature failures from 40.8% to 12.1%, and
that converted into the number. All three of locallm's clean answers were
checked against the problem's own solution and agree with it; one of Phi's
three cannot be checked at all, so on that column it reads 3 against 2.

**Where the gap is.** locallm wins the notation by a distance no baseline
approaches, 209 well-formed answers to Phi's 12 from a model about 350 times
smaller, and loses the gate that decides the score, which is passing the
problem's own tests. Of 209 well-formed answers, 2 computed the right values
and 204 were proven correct against a specification the model wrote for a
function nobody asked for. The remaining 3 were neither: well formed, but not
proven and not passing. The gap is problem-solving, not formality.

## Other models run through the pipeline, which are not the product

Kept because their numbers are evidence about the *pipeline*, and because this
project publishes what it measured rather than only what flattered it. None was
built here: the student is a fine-tune of someone else's base model and the
rest were prompted.

| model | well formed | tests pass | clean | converts |
|---|---:|---:|---:|---|
| student, round 4 (QLoRA + DPO on Qwen2.5-Coder-1.5B) | 37 | 12 | 3 | 25% |
| student, round 5 | 42 | 11 | 3 | 27% |
| student, round 6 | 36 | 9 | 3 | 33% |
| student, round 6, decoding against t's grammar | 58 | 14 | 4 | 29% |

Two facts from those rows shaped the plan for locallm: the gate a borrowed base
loses at is the **proof**, not the notation, and a model pretrained to write
proofs converts better than anything else measured here, the prover converting
6 of 10 where Phi converted 3 of 6. locallm has the opposite profile, and that
is why its work is on problem-solving rather than on formality.

## The owned core, trained here from random weights

`locallm/` trains a transformer from random weights on this machine's own
corpus. Two studies on 2026-09-19 measured it, both against predictions
registered first, and both came back negative.

**The architecture advantage did not survive a longer run.** Six arms, three
seeds, 4000 updates each on a frozen corpus and tokenizer
([PREREG](../locallm/PREREG-source-longer-2026-09-19.md),
[FINDINGS](../locallm/FINDINGS-source-longer-2026-09-19.md)).

| seed | modern val loss | GPT val loss | modern |
|---|---:|---:|---|
| 1337 | 1.3611 | 1.2676 | 7.4% worse |
| 7 | 1.3388 | 1.2641 | 5.9% worse |
| 42 | 1.3691 | 1.2824 | 6.8% worse |

At 1000 updates the modern core led by about a quarter; at 4000 it loses at
every seed, and it is also 18.8% slower and reserves 33% more memory. Two
registered predictions held (finite training, and each modern seed improving on
its own 1000-step endpoint by 44-46%) and the third was falsified in the
opposite direction. Completions from all six arms are still repetitive: a 45%
cut in token loss bought no usable completion, which is why the next experiment
was scored by executing programs instead of by nats per token.

**Execution and latent supervision: no synthesis gain, and a broken ruler.**
Four treatments (neither, latent only, execution only, both) from each
4000-step modern checkpoint, on a generated compositional curriculum whose
held-out patterns appear in training under no parameter assignment
([PREREG](../locallm/PREREG-factorial-2026-09-19.md),
[FINDINGS](../locallm/FINDINGS-factorial-2026-09-19.md)).

| seed | baseline | latent | execution | combined |
|---|---:|---:|---:|---:|
| 1337 | 2 | 1 | 3 | 4 |
| 7 | 2 | 3 | 7 | 1 |
| 42 | 2 | 9 | 2 | 2 |

All three registered predictions are falsified: combined never reaches the
5-point threshold, its paired difference is negative at one seed and zero at
another, and the interaction is negative at two of three. The seed moves the
score more than the treatment does.

Then the ruler itself failed a check. `t/audit_collapsible.py` asks whether a
proper sub-sequence of a task's own stages already passes all of its tests, so
that `cap 12` twice behaves like `cap 12` once. **Of the 38 correct answers
produced by all twelve arms together, 38 are on such tasks. No arm ever solved
a task that required composing its stages.** The generator now refuses those
tasks and the rebuilt dataset has none.

What did work is the part that says the intervention was real: on held-out
execution examples, the arms supervised on intermediate states predict about
half the trace correctly before derailing (line-prefix accuracy 0.48-0.63) and
the arms without that supervision score exactly zero. The supervision taught
what it was asked to teach, and that skill did not reach unaided synthesis.

## What has been ruled out, and what it cost to find out

| Idea | Measured | Record |
|---|---|---|
| More problems | **superseded 2026-09-20.** Read as "exhausted at about 3,000" until the stdin-shaped problems `t/nl_stdin.py` had already measured were wired in: pool v6 is 4,035, **+1,032 (+34.4%)**, APPS 474 and CodeContests 558. APPS's test split still yields 37 more on top | [`t/nl_stdin_pool.py`](../t/nl_stdin_pool.py), [`t/funnel.py`](../t/funnel.py) |
| More answers per problem | rounds 4 and 5 grew the pool 60 to 87 rows and moved the clean count by 0 | [`t/out/score-r6.md`](../t/out/score-r6.md) |
| Let the model repair its own unproven answers | 110 repaired answers, 2 clean (1.8 percent against 21 percent for fresh samples) | [`t/runs/2026-09-17/NOTES-home.md`](../t/runs/2026-09-17/NOTES-home.md) |
| A more tolerant reader (comments, `&&`, `\|\|`) | rescues 119 of 6,603 refused replies, 2 percent | [`t/FUNNEL-2026-09-18.md`](../t/FUNNEL-2026-09-18.md) |
| Growing t's syntax | the commonest refusal is a spec function written after the task, 18.5 percent of replies; moving them where t wants them rescues 1.6 percent | the same file |
| Decoding against t's grammar | parsing answers doubled and test-passing answers rose 1.23x, below the 1.5x the preregistration required | [`t/out/CONSTRAINED-2026-09-18.md`](../t/out/CONSTRAINED-2026-09-18.md) |
| Preference pairs aimed at the proof gate | conversion 27 to 33 percent, clean count unchanged | [`t/PREDICT-2026-09-18-round6.md`](../t/PREDICT-2026-09-18-round6.md) |

**Where the answers die.** Over 14,130 replies, a prompted stock model writes
something t's parser accepts 38 percent of the time, so 62 percent never reach
a proof system at all, more loss than every other gate together. locallm,
trained on t from random weights, parses 98 percent and passes the problems'
tests in 2 of 464 answers: it has the notation and not the problem. The
fine-tuned student parses 32 percent, where the untrained 1.5B already sat.

**The gate's adequacy, measured — fully adjudicated (E1, 14 October 2026; RESTORED 14 October 2026).** The withdrawn false-accept curve is restored on a FULLY-ADJUDICATED matrix that fixes the prior defect: every mutant is adjudicated in every kernel with no real-verified gating and no early stop, four states (verified / refuted / unverifiable-with-reason / not-run), a common denominator, and a missing observation is never counted as a rejection. Over 11,088 cells (878 real and 706 survivor groups across 7 kernels in Vericoding, DafnyBench, HumanEval and Autonomy), the specification alone rejects 95.1 percent of behaviour-changing one-edit mutants. Requiring more kernels to agree trades yield for selectivity: real-program coverage falls 95.1%→43.8% (k=1→7) while the survivor VERIFICATION rate — survivors a weak spec lets a kernel verify, intended-incorrectness NOT assumed — falls 72.5%→17.6%. Separately, the AUTHENTIC paired gate on 426 grounded-wrong twins (each with a witness proving it violates the spec, lowered as a refutation goal the kernel must prove) stably VERIFIES zero of them across two independent runs: no kernel accepts a provably-wrong twin. Every paired verdict carries an in-toto certificate `dawnr check` replays with no model (run-backed, tamper-evident; full-set structurally validated + representative native replays, not 2,982 executed replays). The engine-first Frama-C adapter fix behind the all-seven *refutation* figure was then checked by a baseline-vs-patched whole-column comparison (114 tasks). Its coverage cost falls entirely on 13 UNMEASURED-RECURSION cells (cube/pow, factorial, fib, gcd, digit_sum, word_count, … — all confirmed via the adapter's `unmeasured_recursion` extras), which go verified→vacuous: the DELIBERATE well-foundedness conservatism (the adapter refuses to trust a recursive spec fun's axiomatization it has not measured, since an ill-founded one proves anything vacuously), not a bug. It introduces 0 new verified twins — no soundness regression, independently confirming the zero-stable-verified-twins result on the whole column. The all-seven Frama-C figure reflects this sound recursion policy (matching E1's paired recursion abstentions); the open item is a feature — measuring well-foundedness so these recursive specs verify soundly — not a regression fix. The fully-adjudicated curve does not depend on this adapter. Full account in docs/MEASURED.md and internal/E1-FRAMAC-COLUMN-2026-10-14.md; data, certificate tooling and an independent structural validator in internal/ and t/.

**Seven kernels, how independent (E2, 14 October 2026; RESTORED 14 October 2026 with an explicit cvc5 run).** By default the gate spans two SMT solvers — Z3 (dafny, verus, fstar, spark) and Alt-Ergo (framac) — plus two solver-free proof assistants (lean, rocq); the earlier "three SMT solvers" was wrong (SPARK runs Z3, not cvc5). To test whether the SMT accepts are a Z3 artifact, SPARK — the one Z3-default kernel whose adapter cleanly swaps solver — was re-verified under the bundled cvc5 (--prover=cvc5) on every survivor and all-seven-accept real it proved under Z3 in the fully-adjudicated matrix. cvc5 independently confirms 391 of 427 (91.6 percent) of SPARK's Z3-accepted survivors and 121 of 124 (97.6 percent) of the all-seven-accept floor, and is slightly more conservative — it declines 36 survivors (32 unproved, 4 timeout) and 30 reals that Z3's SPARK proves — so a second independent SMT solver confirms the floor is specification weakness, not a Z3 quirk, and the backends add coverage rather than echo one core. Honest refusals: verus and fstar are Z3-locked and Dafny-under-cvc5 core-dumps, so the explicit second-solver evidence runs through SPARK (Frama-C already contributes Alt-Ergo). Full account in docs/MEASURED.md; the cvc5 run, its harness and data in t/e2_cvc5.py and internal/E2-data-cvc5/.

**The headline — all-seven-verified data trains the best student (E3, 14 October 2026).** E3 trains the Apache-2.0 Qwen2.5-Coder-0.5B on three matched arms (raw / graded-k-of-7 / all-seven-verified; identical 30-task set, matched supervised-token budget; built from existing graded DeepSeek-V3.2 MBPP runs and passing the row-build gate heldout_audit --panels --refuse-gpl, 0 GPL refusals) and scores each student, 3 seeds, on 25 held-out MBPP problems. No GPU or cloud was needed — plain CPU LoRA via the project's existing train_lora_cpu + gen_eval_cpu + grade.py. Mean over 3 seeds, the all-seven-verified arm wins on every axis: well-formed 6.7 vs 3.0–4.0, pass@1 8.0% vs 1.3%, gate-admissible (real verified + one-edit twin refuted) ≥1 kernel 3.0 vs 2.0–2.3, twin-refutable 6.7 vs 2.7–3.7 — consistent across seeds (all7 pass@1 = 2/25 every seed). Small-N (30 train tasks, 25 eval, a 0.5B base): a directional learning, reported with no invented target; two iteration passes done (3-seed re-run + hand-audit of accepted solutions, which genuinely verify with a witness-refuted twin). Lean was absent in the eval grade env, so the gate spans the 6 present kernels. Both of the goal's evals are measured. In-distribution (held-out MBPP) all7 wins. On the goal's named corpus — public Vericoding specs rendered via surface.print_task, 20 held-out problems, 5 samples/arm, 3 seeds, deterministic per-sample ids (reliable pass@k grouping), pass = real verified + twin refuted by the gate — the ordering REVERSES: raw transfers best (mean over 3 seeds pass@5 0.28 vs all7/graded 0.15; unbiased pass@1 0.13 vs 0.073/0.053; verified 13/seed vs 7.3/5.3), consistently across all 3 seeds, and twin survival is 0 (every verified solution's one-edit twin refuted). The learning is the interaction — gate-verified training helps on-distribution, diverse raw data transfers better off-distribution — both at small N (20 problems, 3 seeds, 0.5B), honest, no invented target. Details: docs/MEASURED.md, internal/E3-data/E3-RESULTS.json + E3-VERICODING2-RESULTS.json, internal/E3-STATUS-2026-10-14.md.

**The development panel's noise, and the week's candidates (22 October 2026).** The installed model stays dawnr v5. Decoded three times on the 95-problem development panel (seed offsets 0, 1000, 2000; the frozen 17-call route; graded in the desktop's seven-kernel container) v5 ends fully clean on 6, 4 and 6 problems (all seven kernels: 3, 2, 3). A model registered as its seed-2 retrain reads 4, 5, 4 (2, 1, 1) (corrected 2026-10-24: that model trained on the corrected 4,189-row set, not the published model's 5,095 rows, so it changed the data and the seed together; [CORRECTIONS.md](CORRECTIONS.md)). Against that noise the week's data candidates do not separate from v5: v6 corrective 6 / 2 and v7 4 / 3 on one decode each; v8 (980 self-distilled specification rows) 4, 4, 5 (1, 2, 2), paired per problem one up and three down, sign test p 0.63. What v8 did change is invisible to the count: on the ceiling instrument (20 specification candidates per problem) the three-test gate's precision fell from 0.785 to 0.515, so its rows taught test-fitting. Protocol from v9 on: two training seeds and three decodes each, paired per problem on a 240-problem development panel (the 95 plus the wider reader's 145), never a verdict on a mean. v9 keeps only self-distilled specifications that agree with the reference at 1,000 draws and reject 90% of both mutant families (985 of 1,103 survive); it is in training with its seed-2 twin queued. Records: `t/PREDICT-2026-10-22-seed-variance.md`, `t/PREDICT-2026-10-21-v8-spec-rows.md`, `t/PREDICT-2026-10-22-v9-strict-rows.md`, receipts under `release/evidence/`. On the 240-problem panel v5 reads 31, 29, 30 clean (mean 30.0) and its seed-2 twin 22, 25, 22 (23.0), 12 up and 18 down, permutation p 0.084: the wider 145 hold the route's successes (corrected 2026-10-24: 34 of them are problems the published model's rows had matched; on the other 206 the two read 19.33 and 14.67 clean per decode, permutation p 0.15, and the control for every candidate is now the released model alone on the 206; the earlier control was v5's six decodes over both seeds (mean 26.5 clean on 240; `release/evidence/three-decode-240-v5-v5s2-2026-10-22.json`).
