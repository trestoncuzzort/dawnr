# Corrections this project made against itself

Published claims that turned out to be wrong, and what they are now. They are
kept here rather than quietly fixed, because a project that only reports its
successful measurements is not measuring anything.

- **A specification function named `fst` had a false contract proved, after the pass that was to rule that out (2026-12-27).**
  [#111](https://github.com/trestoncuzzort/dawnr/pull/111) gave the lowerings a list of the names they write, taken from their source. A review
  found names that are in the text and not in that list: F\* writes a pair's first part as `(fst p)`, and a task's own `fst` took its place there, so a wrong
  `ensures` was proved. The same with `snd`. In Lean and Rocq such names lost right answers instead (`hpre`, `O`). The words are now read from the
  lowered texts of 1,117 tasks, with the task's names taken out, and a test reads them again. A renamed function or array also lost the certificate that refutes its
  broken twin in F\* and Dafny, and for a function whose measure breaks in Frama-C; how deep a task could nest depended on the Python that checked it; and
  the build check could hand two parameters each other's values, depending on the hash seed.
  That pull request also said that no spelling of `strlen` for which every build gives 3 is refused. A `static` one that nothing else uses, a
  `static inline` one and an `extern inline` one with `gnu_inline` give 3 in all eight builds and are refused.
  *Published numbers.* None moved. Of 3,220 lowered texts of this repository's tasks and probes, 4 changed, by one respelled name each, and 3,763 of 3,915
  recorded tasks are well-formed before and after. Of the 99 names that a scan had found to break a right answer, all are respelled now.
  Tests: `t/test_review_names.py`, `t/test_vocabulary.py` ([#122](https://github.com/trestoncuzzort/dawnr/pull/122)).

- **Frama-C could read `verified` where a specification function's `decreases` does not go down (2026-12-27).** The lowering withholds the definition of such a
  function and writes a certificate that shows the broken measure. From 13 October 2026 it wrote the certificate only when the task or a loop had a `decreases` of its own.
  Without it, a contract that calls the function and is true whatever the function is, such as `g(n) == g(n)`, read `verified`, which was a false pass. A contract that depends on the function
  read `timeout`. The first reads `malformed` now, which is no pass, and the second `refuted`. The test that shows this was in a script pytest did not collect. It is collected now, with five more Frama-C scripts.
  *Published numbers.* No recorded program from that time is known to be affected. The records added since hold 51 different well-formed programs. Ten have a specification function with a
  `decreases`, and none of the ten broke it on the inputs tried (up to 300 each, one cut short at 5 seconds). At least 20 older recorded answers do break theirs. The runs
  they come from are of 11 October and before, so this fault did not touch their verdicts. Answers that are not in the repository could not be searched.
  Tests: `t/test_framac_measure_axiom.py` ([#117](https://github.com/trestoncuzzort/dawnr/pull/117)).

- **The first repair of the 32-bit float comparison still agreed to wrong Python (2026-12-27).** The entry below on 32-bit floats describes that repair. It asked for one input that shows the
  difference from a version with every operation done in binary64, so a function with one of several operations at the wrong size could pass, and so could one where only the
  `requires` showed the difference. Of 30 wrong versions, each with one operation in binary64, it agreed to 6. Now each operation the body can reach is tried alone, `requires` keeps its real
  sizes, and it agrees to none of the 30. The same repair had also withheld right functions, where only an `ensures` calls a function with float operations, and refused a result such as
  `(seq, (int, int))`. Both are handed back again. The price is that more right functions are withheld, 10 of 18 with narrow bounds where it was 6; [LIMITS](LIMITS.md#on-the-python-handed-back) says which.
  *Published numbers.* None rests on this. Of 125 recorded float tasks the comparison agreed with 119 before and 117 now; the two have a body of constants, with the same answer at either size.
  Tests: `t/test_review_fresh3.py`, `t/test_review_floats.py` ([#116](https://github.com/trestoncuzzort/dawnr/pull/116)).

- **The path from a model's answer to a grade paid some wrong programs in full, and failed some right ones (2026-12-27).**
  Reviews of `spec_check.py`, `spec_gate.py` and `rl_reward.py` found these, each now with a test that failed before its fix:
  a wrong answer the interpreter ran out of steps on was left out of the rejection rate, so a contract true of every
  positive answer read "rejects 100%" and earned the top reward with a real Dafny proof; the same count stood in `dawnr prove`;
  a table specification beside a program that is the same table passed the gate, because the program gave no answer on the larger inputs and
  nothing said so; a specification false on a larger input still earned 0.75; a program wrong only between the examples was not drawn there; a stored counterexample
  could be overwritten, or missed on replay, and the next verdict then read `agrees`; and a crash of the prover run was cached as "no proof".
  The first repair drew inputs shaped like every example, which failed 21 right answers of the 704 stored ones that pass
  their tests, all on MBPP 195, 316, 550 and 733, whose input is sorted. Draws now keep the order the problem states.
  A result the interpreter ran out of steps on is now recorded as not judged, never as rejected; the gaps that leaves are in [LIMITS](LIMITS.md). `REWARD_VERSION` went from 8 to 11.
  *Published numbers.* The counts of clean answers, the gate's precision and the reinforcement learning rewards (0.240 to 0.255) came through this
  code and were **not measured again**; [LIMITS](LIMITS.md#on-numbers-measured-before-27-december-2026) lists them. Judged again were the 55 programs
  that the four kept `dawnr verify` runs showed: all 55 still pass (the provers were not run again), so none of the functions shown falls away. The next entry has the one
  model run that could be counted again.
  Tests: `t/test_review_grading.py`, `t/test_review_fresh.py`, `t/test_fresh_grading.py`, `t/test_review_fresh2.py`
  ([#102](https://github.com/trestoncuzzort/dawnr/pull/102), [#106](https://github.com/trestoncuzzort/dawnr/pull/106), [#110](https://github.com/trestoncuzzort/dawnr/pull/110)).

- **Two specifications of the student run of 2026-10-11 were called wrong on inputs their problems rule out (2026-12-27).** On MBPP 550 (the maximum of a sorted and
  rotated array) and 793 (the last position of an element in a sorted array) the check drew unsorted arrays, where the problem's own solution is
  itself wrong, and held the difference against the specification. The saved verdicts say `disagrees` for both. With today's check, the same 99 answers
  and 1,000 draws each, 36 agree and 62 disagree, where the run's record has 34 and 64; those two are the only ones that moved.
  [The run's page](../t/PREDICT-2026-10-11-gcp-student.md) names 550 among four answers contradicted by the reference solution, and for 550 that does not hold.
  *Published numbers.* None moved: the run still reads 5 of the clean 182 at one prover and 4 by all seven, since 793 fails its own tests and 550 is still
  refused, now because its `requires` leaves out too many inputs. The verdict files are not edited. Verdicts on MBPP 108, 195, 225, 316, 382, 550, 733 and 793 from before this date are not comparable with
  later ones; of these, 108, 550 and 793 are among the 182.

- **A false contract could read as proved when a name in the task met a name a lowering had made up (2026-12-27).** A variable called `t_tmp0` was
  overwritten in the text for Verus, a parameter called `k_d` emptied an obligation in the text for Frama-C, and in Lean a table called `g_s` or `g_t` met
  a definition made for a specification function `g`. In each case that prover said `verified` for a false contract. All four are `unproved` or a timeout now.
  A count is clean only when all seven provers agree, but a count "by at least one prover" has no such guard.
  The C translator (`t/c_machine.py`) had faults of the same weight: it dropped `restrict` beside a typedef of a pointer, `weak` on some constants and `may_alias` on a
  struct, read a parameter named `true` as the constant, and did not see that gcc turns a loop into a call of the file's own `strlen`. It refuses these now.
  *Published numbers.* None moved: 7,892 tracked files, with 3,938 tasks and about 45,900 task texts inside other files, were searched for the names that
  trigger these faults, and none has one.
  Tests: `t/test_invented_names.py`, `t/test_review_cm1.py`, `t/test_review_cm2.py` ([#104](https://github.com/trestoncuzzort/dawnr/pull/104)).

- **The Python handed back could compute 32-bit floats at the wrong size, and its own check agreed (2026-12-27).** An operation on `float32`
  elements of a sequence or a map was done in binary64: a sum over 0.1, 0.2 and 0.7 gave 0.9999999925494194 where the proved program gives 1.0.
  The square root of such an element gave 0.3162277683729184, which is no 32-bit value, where 0.3162277638912201 is right. An integer 16777217 came back as
  16777216.0 when a name in another scope was a `float32`. The comparison meant to catch this drew no input that tells the two sizes apart. It draws such
  inputs now, and says "no input told the sizes apart" where it finds none. Pairs inside a sequence came back as lists and are tuples now.
  *Published numbers.* None rests on this: of the 156 different float tasks the repository holds or its tests build, old and new Python differ on the
  review's own two square roots only (4,855 inputs), and over 3,670 recorded tasks 9 Python texts change, by the pairs.
  Tests: `t/test_review_floats.py`, `t/test_review_fresh2.py` ([#105](https://github.com/trestoncuzzort/dawnr/pull/105), [#112](https://github.com/trestoncuzzort/dawnr/pull/112)).

- **SPARK refuted a true contract (2026-12-27).** gnatprove reported a counterexample inside a specification function, at an input the task's `requires`
  excludes, and the adapter read it as a refutation of the task. It reads `unproved` now, and `refuted` only where the text shows that the task passes that input.
  *Published numbers.* The 18 recorded tasks with a specification function were run under both rules (13 of them lower to SPARK) and no verdict changed. The larger tables that hold
  SPARK verdicts were not run again.
  Tests: `t/test_verifiers_spark_review.py` ([#105](https://github.com/trestoncuzzort/dawnr/pull/105), [#112](https://github.com/trestoncuzzort/dawnr/pull/112)).

- **The native gate said `complete` for code that then failed when it was run (2026-12-27).** CBMC and GCC can read one C text differently, and a receipt
  stood even when the native sampler had just failed on the same unit. That is now the verdict `disagreement`, which counts as none. One cause is settled: CBMC computed
  with an `enum` that has no negative constant in `int` where GCC uses `unsigned int` (75 of 304 probes differed for such a type, none now). Pragmas that GCC runs without leaving a record, which
  could hide a declaration from the gate's rules, are refused by name. A scan could also judge a text that is not the tree's: a header the unit only asks about with `__has_include`
  was missing in the confined job, and a function that reads past its table in the tree read `complete`. A unit whose two texts differ is refused now.
  *Published numbers.* The 12 published C cases ran whole on GitHub under these rules: 44 rows compared, none moved, no disagreement. The scan
  figures of 2026-12-21 and earlier were not judged again. In the last benchmark's 397 stored `complete` rows, 9 have a sample of the kind that can contradict them.
  The rule about the two texts changes nothing in that benchmark's 111 files: the same 106 are accepted, and the units drafted from are identical.
  Tests: `t/test_native_closure.py`, `t/test_native_sample.py`, `t/test_domain_gate.py` ([#107](https://github.com/trestoncuzzort/dawnr/pull/107), [#108](https://github.com/trestoncuzzort/dawnr/pull/108), [#115](https://github.com/trestoncuzzort/dawnr/pull/115)).

- **A reply that showed Python before its `t` program was read as not parsing (2026-12-27).** The reader took the closing fence of the Python block for an opening one and
  handed the prose after it to the parser. It now passes over a whole block in another language.
  *Published numbers.* Every fenced text tracked under `t/`, `release/` and `internal/` was read both ways (7,876 different ones). 52 read differently, all of them prompts in training
  rows, none of which parses either way, and no stored model reply is among them. The published parse rates (38% and 62% of 14,130 replies) could not be counted again, because those replies are
  not in the repository. Tests: `t/test_find_block.py` ([#74](https://github.com/trestoncuzzort/dawnr/pull/74)).

- **The native gate read a hang as proved, and a limit of its model as a defect (2026-11-05).**
  A function that spun in `while (c) ;`, or called `abort`, `exit` or `_Exit`, or reached `__builtin_unreachable`, on some
  input got `complete` on an assertion that it returned, because CBMC ends those executions with no property. For a
  self-loop it prints one warning, which the gate did not read. In the other direction, a recursion bound that was too short and a callee with no body gave `counterexample` on
  correct code. Both are fixed. A stop now fails a property and gives a counterexample with a replayed witness, a loop that
  never ends gives `incomplete`, and a limit of the model gives `incomplete` and names itself. No published result moved:
  all 29 suite rows of the 8 published cases come back the same on two SAT solvers, so none of the upstream pull requests
  that cite those cases rested on either fault. The first version of one fix made `pthread_exit` read as proved where it
  had been a tool error, and a probe written to test for exactly that caught it before anything was published.
  [Measurements](../t/PREDICT-2026-11-05-native-gate-model-gaps.md), [receipts](../t/evidence/native-gate-2026-11-05/).

- **A pending remote result was reported as live training (2026-10-30).**
  The second seed's result poll kept returning a timeout after its GPU container
  had terminated. That timeout established only that the result was unavailable.
  Direct container inspection and the provider's task record showed a billing
  spending-limit termination at 23:53 UTC, with training last logged at step 310.
  The complete step-300 checkpoint survived. The original call and app were
  stopped before preparing a replacement on funded cloud compute. Future liveness
  reports must check the actual container or process and advancing work, separately
  from result availability. The recovered checkpoint has now passed cloud tensor,
  source and package checks, and its original training has advanced again on an L4.
  The first seed and frozen training recipe are unchanged.
  [Termination evidence](../release/evidence/parallel-seed2-billing-recovery-2026-10-30.json),
  [observed recovery](../release/evidence/parallel-seed2-recovery-running-2026-10-30.json).

- **A contract declaration was checked as though its implementation were present (2026-10-25).**
  The new pipeline static gate rejected a task termination measure after the training-row builder deliberately
  removed its recursive body. The committed factorial example reproduces this. Of 171 inherited specification
  refusals, 47 are valid declarations with measures that must be retained. The pipeline now defers only the
  exact body/self-call diagnostic while checking the measure's type and scope and every specification-function
  body. Completed-program checks and proof gates are unchanged. The revised inherited census is 1,407 valid
  unchanged, 70 needing the existing checked header promotion, and 124 refusals. All 230 added control rows
  still pass unchanged, and the earlier full Command A census is unchanged. This diagnostic has not modified
  training inputs ([measurement and correction](../t/PREDICT-2026-10-25-baseline-spec-static.md)).

- **Reference-checked specifications were not necessarily statically valid (2026-10-25).** The specification-only
  strict filter required reference agreement and rejection of both mutant families, but did not run the engine's
  static contract checks. Of the completed Command A pass's 250 kept specifications, 200 pass those checks
  (18 need the existing checked header promotion) and 50 fail; 125 of the original 149 problems retain a valid
  candidate ([census](../release/evidence/cohere-static-contract-census-2026-10-25.json)). Failures include
  undeclared calls, self-reference in ensures, type mismatches and termination
  measures. The original counts remain results of the earlier reference-only gate. Future strict checks now
  apply static validation first, and row preparation independently checks it. The registered curation build passed,
  removing 50 invalid additions and three normalization duplicates while preserving the frozen candidate A baseline
  and all original archives
  ([registration](../t/PREDICT-2026-10-25-static-contract-data.md)). This does not claim every inherited baseline
  row passed the new check, or change released weights.

- **The Cohere cost comparison used placeholder prices as if they established a cost advantage (2026-10-25).**
  The first teacher comparison assigned conservative token rates to Command A Reasoning and A+, producing
  ledger estimates of $33.83 and $31.96. Their current model pages state that API evaluation is free within
  rate limits for both trial and production keys. Those estimates are not verified invoices and do not support
  the claim that Command A is cheaper per accepted problem. The full Command A pass remains justified by the
  other models' lower request and monthly limits. Historical ledgers are retained as conservative planning
  estimates; future API calls use the documented rates. Paid Model Vault deployment is a different service.
  Sources: [Reasoning](https://docs.cohere.com/docs/command-a-reasoning),
  [A+](https://docs.cohere.com/docs/command-a-plus), and
  [rate limits](https://docs.cohere.com/docs/rate-limits).

- **The "training seed alone" reading changed the training rows too, and the 240-problem panel held 34 problems
  the published model's rows had matched (2026-10-24).** On 22 October a model registered as "v5's exact rows and
  recipe with seed 2" read 4, 5 and 4 clean against the published model's 6, 4 and 6 on the 95 development problems,
  and the README, the scoreboard, the rolling release note, the October 5 model card and docs/MEASURED.md said a
  training seed alone moves the count by one to two, and made the control for every later candidate the published
  model's three decodes plus that model's three (mean 26.5 clean on 240). That model trained on the corrected
  4,189-row set (its manifest records `e14f766f…`); the published model trained on 5,095 rows (`848fca29…`). The arm
  changed the data and the seed at once and measures neither alone. The 240-problem panel is the 95 plus all 145 of
  the wider reader's pool, and 34 of those 145 are problems `heldout_audit.wider_flagged()` marks as matched by the
  rows of 2026-10-05, the published model's own. On the other 206 the two read 19.33 and 14.67 clean per decode, 12
  problems up and 8 down, permutation p 0.15: not separable (on 240, p 0.084). Every candidate trained since
  5 October used a corrected set rather than the published rows; that the corrected set is weaker is likely and not
  shown. From now a candidate is read against the released model alone, on the 206, and the next candidate trains on
  the published model's own audited rows ([the plan](../internal/RELEASE-6.0-PLAN.md), section 2;
  [the registration](../t/PREDICT-2026-10-24-release-6.1-candidate-a.md)).

- **The specification check stopped at the size of the examples, and every fine-tuned row lost up to three
  problems (2026-10-05, the day's second).** A specification is counted when it holds at the reference's answer
  on drawn inputs and rejects most wrong outputs there. The draws were shaped like the problem's examples and no
  larger than them (a list two longer than the longest example, a number twice the example), so a specification
  that lists the answers for the small cases and says nothing after them read as complete. It was found when a
  larger model was first allowed to write for `dawnr verify` and proved a function against
  `if len(s) == 0 then ... else if len(s) == 6 then ... else r`. With every specification also held to inputs
  larger than the examples (QuickCheck's growing sizes; EvalPlus, arXiv:2305.01210), the published model proves
  **17 of the 182, 12 by all seven**, not 18 and 12; the prompted 27B 32 and 22, not 33 and 23; the prompted 9B 14,
  not 15; Phi-4-mini under the grammar is unchanged at 7 and 5. Five problems leave somewhere: one whose
  specifications never say in what order or how many times, two whose specifications are a table of the first few
  answers, one that says "an even element" where the problem says "the first", one with its clauses joined
  wrongly. All 24 rows are restated through the scorer from their saved answers; three pairs of rows change order,
  all through one row. The product's gate and the replay of a certificate hold specifications to larger inputs
  since the same hour, and the first form of the new rule, which refused two right specifications, was caught
  against the rows before anything was published
  ([what was found, the rule, every row](../t/LARGER-INPUTS-2026-10-05.md)).

- **"Held-out problems no training row touches" was checked by name, and 18 of the 200 were in the rows
  (2026-10-05).** `student-v5` was published at 03:58Z with "26 of 200 held-out problems, 16 by all seven provers"
  at the top of the README. Forty minutes later, building the next round's rows, the vericoding benchmark's own
  record of where each task came from showed that `vericoding_dd0736__replaceChars`, a row every fine-tuned model
  here had trained on, is MBPP-DFY's program for MBPP 474, a held-out problem. The gates matched the names `mbpp_N`
  and `dafny_synthesis_task_id_N`; the same programs arrive under a second benchmark's names, twice (DafnyBench's
  copy and Verus-Bench's translation). Two of them the lift had refused as twins, and a rechecked copy of each came
  back through a set the screen never ran on. Reading every training row instead of every route
  (`t/heldout_audit.py`: the benchmark's record, and every program in every row run against every held-out
  problem's tests and 100 drawn inputs) finds 18 of the 200: six are the problem itself, five the same function
  from elsewhere, seven coincidences the rule removes all the same. On the other 182 the published model proves
  **18, 12 by all seven**, not 26 and 16; Phi-4-mini under the grammar proves 7 and 5, not 9 and 7; the prompted 27B
  33 and 23, not 43 and 29. All 24 rows of the scoreboard reproduce from their saved answers and are restated. What
  survives: every seed of the published recipe is above Phi at both levels, double Phi is met by two seeds of
  three, and fine-tuning adds 9 problems to its own base model (it read 11). Five of the 100 dev problems leave the
  same way. The same reading shows 19 of the 33 "held-out specifications" have a program of the same behaviour in
  the rows under another name (the model proves 10 of the other 14), and that 61 of the published model's 5,095
  rows, and 48 of `student-v1`'s 3,835, descend from GPL-3.0 programs the release notes said were left out. The
  README, the scoreboard, both model cards and both notices are corrected; a row build now fails when a row matches
  a problem still in a panel ([the audit, the 18, every row restated](../t/DECONTAMINATION-2026-10-05.md)).

- **The specification check drew every input from the problem's first example (2026-10-01).**
  A lookup table for "the nth Bell number", wrong for every n from 11 to 55, was proved by five
  provers and read "agrees with the reference on 100 draws": the tests are at n = 2, 10 and 56,
  and every drawn input copied the first, so none went past 4. The same fault had been found
  and fixed on 2026-09-25 in one tool only (the relabelling step) and was left in the check
  every count rests on. The check now draws from all of a problem's examples, as EvalPlus does,
  and also rejects other inputs' answers, which catches a specification that never ties the
  result to the input. Re-measured: the prompted 9B's two counted dev answers were both of that
  kind ("the answer is Matched! or Not Matched!", counted at six provers) and it now has none;
  the pretrained pooled count on the 200 unseen problems moves from 48 to 47, with the 19 by
  all seven unchanged; the student's dev counts do not move; 33 of the 823 training answers
  called right are not ([registration and outcome](../t/PREDICT-2026-10-01-spec-check-inputs.md)).

- **"Specification checked" counted specifications that say almost nothing (2026-10-01).**
  An answer was counted when it passed its tests, was proved, and its
  specification agreed with the problem's reference on drawn inputs. Agreement
  means the specification is true of the right answer. It does not mean it
  rules out wrong ones, and the check had measured that all along (the share
  of mutated outputs the specification rejects) without the count using it.
  The fine-tuned 4B's best dev result was reported as **8** problems of 100
  proved with a checked specification, 3 by all seven provers. Five of the
  eight rest on a weak specification: for "remove the uppercase letters" the
  student proved, by all seven provers, that the result holds no uppercase
  letter and is no longer than the input, which the empty string satisfies.
  Counted only where the specification rejects at least 60% of the wrong
  outputs tried (SAFE's rule for a usable specification, arXiv:2410.15756),
  the result is **4** of 100, 1 by all seven; with one answer it is 2, not 4.
  The pretrained models' pooled table on the 200 unseen problems moves from
  50 to 48, and its 19 by all seven stand. Forty of the 693 rows the student
  is trained on carry such a specification; the pool refuses them from its
  next build. The rule that picks what goes to the held-out problems was
  amended to the stricter count before the next student had any result
  ([the correction](../t/PREDICT-2026-10-01-several-answers.md)).

- **Three faults in our own instruments hid answers that were right (2026-10-01).**
  Found by counting where proved answers stop. The test harness refused any
  answer that declared a nested parameter `seq<seq>`, the type the language
  specification gives it: 39 answers in 19 answer sets, 26 of which pass their
  tests. The specification check handed a list of strings to the problem's
  solution as lists of integers, so the solution computed another function,
  and it abandoned a whole answer when one drawn input made the solution
  return a float or None or run too long. And 661 training answers that pass
  their tests had never been sent to the provers at all. Repaired and
  re-measured, the pooled table of pretrained models on the 200 unseen
  problems reads **50** proved with a checked specification (was 45) and
  **19** by all seven provers (was 16); five problems gained a counted answer
  and none lost one. The fault cut both ways: 18 answers that had read
  "agrees" disagree once the solution is called correctly
  ([registration and outcome](../t/PREDICT-2026-10-01-spec-check-coverage.md)).

- **A column said "checked" when nothing had checked it.**
  `score_heldout.py` counted an answer as specification-checked whenever it was
  absent from the disagreement list, so an answer set nobody had run
  `spec_check.py` over scored full marks. Round 5's student was reported as 3
  clean surviving the check against Phi's 2, "one ahead". Checked properly it
  is **2 against 2**, a tie. The tool now records which tags it checked and
  prints `not checked` for the rest.

- **"Not one weak specification" was a property of the search, not the data.**
  A first pass over 388 proved answers found no weak specification anywhere and
  it was written up that way. Widening the search found one: a
  maximum-of-three problem whose specification forgot `r >= c`, so at
  `a=15, b=28, c=30` it also accepts 28. It is nearly tight, rejecting 345 of
  350 wrong answers, which is exactly why a narrow search missed it. The
  substance held (weakness is rare, wrongness dominates) and the headline
  number did not.

- **The copy check kept each task's format version**, so exact copies counted
  as new: the filtered-against-raw result was first recorded as 46 against 3
  and is **29 against 1** recounted.

- **Repair looked obvious and does not work:** a 14B model handed seven
  verdicts writes worse proofs more often than better ones.

- **A "constrained" run was not constrained.** A `--grammar` flag reached three
  `model.generate` call sites and missed the one every held-out run takes. It
  was caught by its own numbers: 158 parse failures against the unconstrained
  run's 159.

- **A tokenizer silently destroyed sound answers.** DeepSeek-Prover-V2's drops
  every space under transformers 5.17, turning sound answers into
  `t1tasksmall_nnum(...)`. The generator now round-trips a line of t through a
  tokenizer before trusting it.

- **Three readers did not know the corpus format had grown.** Training
  documents gained a `Signature:` line and then an `Example:` line. Each
  addition broke a different reader that knew only the heads existing when it
  was written: the answer splitter left two programs in one reply and 216 of
  232 answers failed to parse; the copy check's stripper dropped documents
  silently; the generator failed to strip a head off the model's own reply and
  all 24 answers of a run were lost. There is now one stripper every reader
  calls, and a test that fails if a reader is written without it.

- **A grading command reported success without grading.** A load guard added to
  `t/grade_lab.sh` used `set -- $BUSY`, which replaces the positional
  parameters, so the script's mode argument was overwritten, the case statement
  matched no branch, and it exited 0 having graded nothing. Every call in that
  window believed it had a table. The same root cause had already silently
  dropped the caller's decoding flags in `t/gen_fleet.sh`.

## 2026-09-21: the README said a model ships with the repository. It ships with the download.

**Claimed**, in README.md's "Running it" section, published 2026-09-21 and live for
about four hours: "A trained model ships with the repository and
`locallm/plain_generate.py` runs it in the standard library alone."

**True**: the release zip built by `locallm/release.py` contains one, at
`included-model/`, and unzipping it and running does work with nothing installed.
A clone does not. `locallm/included-model/` does not exist in the repository, and
the checkpoints that do exist live under `t/runs/` behind Git LFS, so a plain
`git clone` retrieves pointer files rather than weights.

**How it shows**: `home.ready_made()` looks for `included-model/` and falls back to
any locally trained model. Run against the repository's own `locallm/` folder it
returns None, so the "try the model that came with it" offer has nothing behind it
for anyone who cloned rather than downloaded.

**Found by** asking what a `git clone` actually contains, rather than what the
release does, after writing a sentence that conflated the two.

**Fixed** by saying which copy carries a model, and giving a cloner the two
commands that get them one.

## A token count with no file behind it, removed 2026-09-20

`README.md` said locallm was trained on "46M tokens of source plus **50,142
tokens of specialization**". The string `50,142` occurs nowhere else in this
repository. No run record holds it: the `run.json` beside the round-7b
checkpoints stores losses and `steps_run` and no corpus statistics, and the
tokenizer those models use is character level, so none of the candidate corpora
(`corpus-r7.txt` 77,345 bytes, `corpus-r7-headed.txt` 118,818,
`corpus-r8-headed.txt` 133,082) yields that number under it. The nearest figure
on record is a different one, "39,191 tokens of specialization", in
`t/PREDICT-2026-09-19-round7.md`, for round 7 rather than for the arm the
headline uses.

`README.md:94` states the rule this broke: *"Every number links to the script
that produced it. If a number here has no file behind it, it is a bug."* The
sentence now cites the source-corpus figure to the file that measures it and
gives the specialization corpus as the byte size of the file itself, which is
checkable with `ls`. The token count returns when something measures it.

## The headline arm was sampled, not greedy, found 2026-09-20

Every one of the 232 answers in `locallm-r7b-headed2`, the arm behind the
README's tie with Phi-4-mini, records `temperature 0.5, top_k 20, seed 1`.
`locallm/FINDINGS-round8-2026-09-19.md:18` names that row
"locallm r7b headed2 (heads, **greedy**)". It was not greedy. The same is true
of `locallm-r7-92m`. Every other recent arm really is greedy at 0.0:
`locallm-r7b-greedy`, `locallm-r8`, and all three r9 seed arms.

Where it came from: `t/loop_locallm.py:338` defaults `--temperature` to 0.5, so
an arm generated without that flag is sampled. `t/gen_fleet.sh` was supposed to
forward the caller's flags and did not, because commit `75a43fa` changed the
call site to read `"${EXTRA[@]}"` and never added the assignment that fills
`EXTRA`. On bash 4.4 and later an unassigned array expands to zero words
instead of failing, so the script dropped `--temperature 0`, printed its answer
count, exited 0 and wrote its sentinel. Fixed 2026-09-20; the diagnosis and the
citation are in that commit.

**What this does and does not change.** The three clean answers are still three
clean answers: they passed the problem's own tests, verified in all seven
kernels with the twin refuted, and survived `spec_check.py`. Nothing about the
grading is affected. What changes is the provenance. The headline is one sample
from a temperature-0.5 distribution rather than the deterministic output of a
fixed recipe, reproducible only at seed 1, and "greedy decoding" is listed in
`SCOREBOARD.md` among the things that worked.

It also breaks a premise in `t/PREDICT-2026-09-20-seeds.md`, which registers the
three r9 arms as "one recipe" with the headline, "greedy decoding". They are
greedy and the headline is not, so those arms measure seed variance of a
DIFFERENT recipe than the one in the README. A note saying so is appended to
that file; the predictions themselves are left exactly as registered.

- **Two scoreboard rows understated their own parameter count by 3.4x and 8x.**
  `SCOREBOARD.md` called locallm round 4 and round 5 "3.2M". Every one of the 232
  answer records each arm wrote carries the true figure in its `digest` field:
  **10,875,648** for `locallm-r4` and **25,524,224** for `locallm-r5`, unanimous
  across all 232 in both arms. The same field reads `4,891,136` for `locallm-r0`,
  also published as "about 3.2M", and `92,920,320` for every 92M arm, which was
  labelled correctly.

  Where it came from: 3,213,312 is what `locallm/train.py`'s own defaults build
  (4 layers, 4 heads, width 256, block 128), and `cmd_train` never uses them.
  `t/loop_locallm.py` defaults to 6 layers, 6 heads, width 384, block 512, which
  is r4's 10.9M; r5 then ran `--layers 8 --width 512`, which is r5's 25.5M. The
  label was read off the wrong end of the code and never checked against a run.

  Three independent confirmations, because the arithmetic had a trap in it. The
  checkpoints are 43,502,592 and 102,121,472 bytes in 76 and 100 tensors; 76 and
  100 are exactly `12n+4` for 6 and 8 transformer blocks, which rules out
  optimizer state, since an Adam save carries roughly three times the tensors. So
  these are weights only and bytes over four gives the same 10.88M and 25.53M.
  Had they instead held optimizer state, 3.2M would have been consistent with
  r4's 43.5 MB and this correction would have been the error.

  **What it changes.** The README's "Phi-4-mini, about 1,200 times larger" and
  the scoreboard's "about 1,200 times smaller" are **about 350 times**, against
  r4's 10.9M. The claim they support does not move: 209 well-formed answers of
  232 against Phi's 12 is the measured number either way, and the 3-clean tie is
  a 92.9M arm, which was never mislabelled. What does move is the size curve the
  project reasons with. `LIMITS.md` and `internal/RESEARCH-NEXT-2026-09-20.md`
  argued that "a bigger model alone" failed because 92M wrote fewer well-formed
  answers than 3.2M, a 29x span. The real span is 10.9M to 92.9M, **8.5x**, and
  the same comparison moves seven things at once: parameters, tokenizer,
  pretraining, epochs over t, learning rate, dropout, and what `block_size 512`
  means in characters. Corrected in place in `SCOREBOARD.md`, `README.md`,
  `LIMITS.md`, `AMBITION.md`, `locallm/ACHIEVEMENTS.md`, five `locallm/FINDINGS-*`
  files and three `internal/` documents.

  **Left as written, deliberately.** The `t/PREDICT-*` files reason against "the
  3.2M rows"; registered predictions are never edited after the fact, and the
  note above is the record instead. `internal/ROADMAP-LOG.md`'s 2026-09-16 entry
  and `t/runs/2026-09-17/README.md` describe an earlier filter-loop model as
  3.2M; no `digest` was recorded for that run, so the figure is unverified rather
  than known-wrong and is left alone rather than replaced with a guess.

- **Two scoreboard cells counted an answer nobody could check as an answer that
  passed.** `SCOREBOARD.md` gave locallm rounds 4 and 5 a 2 in "after the
  specification check". Each arm has two clean answers and in each only one is
  checkable; both arms' other one is `mbpp_800__remove_all_spaces`, which returns
  `no valid draws` because it is a string problem, `t` has no string type, and no
  drawn argument shape fits the reference solution. The scoreboard's own sentence
  says how to count that case — "one of Phi's three cannot be checked at all, so
  on that column it reads 3 against 2" — so the cells are **1 and 1**. This is
  the first entry in this file recurring: the tool was fixed to print
  `not checked`, and the published table was never regenerated from it.

  Found while fixing a worse version of the same thing. `t/out/spec-disagree.json`
  held 496 result rows and none at all for `locallm-r7b-headed2`, `locallm-r8` or
  `phi4-mini-eval2-2026-09-19`, the three arms behind "3 against 2", because two
  runs had asked for `--pool v5` on arms graded against the v3 held-out split and
  every answer was skipped as out-of-pool while the tags were still recorded as
  checked. Re-run against the right pool, **the headline holds exactly**: 3 of 3
  agreeing for `locallm-r7b-headed2`, 2 for Phi's regrade with
  `mbpp_269__ascii_value` uncheckable. The measurement, the per-tag table and the
  code fix are in `t/FINDINGS-spec-evidence-2026-09-20.md`; `spec_check.py` now
  refuses to add a tag it checked nothing for, and says so on the way out.

  Phi's historical `phi4-mini-v3` arm, measured for the first time in the same
  run, has a real disagreement: `mbpp_20__is_woodall` is false at `n = 63` where
  the problem's solution answers `True`.

## A content check the window never ran, found 2026-09-21

`locallm/README.md:104` said of `make_corpus.py`: "Accepts any file whose
**content** is text, refuses binaries by their bytes, and warns when your
vocabulary gets expensive." That is true of `make_corpus.py`. It was false of the
path that same README recommends to someone who has never opened a terminal,
because the two graphical programs never called any of that logic.

Three call sites read the user's own file with
`read_text(encoding="utf-8", errors="ignore")`: `studio.py:513`, which is the
real training path inside `TrainWorker._run`; `studio.py:1328`, the corpus scan
behind the window's own verdict; and `home.py:1204`, the front page's file card.
Both pickers offer `[("Text", "*.txt"), ("All", "*.*")]` (`studio.py:1225`,
`home.py:1185`), and the drop target hands `paths[0]` to `on_file` with nothing in
between (`home.py:695`). So a PDF or a `.docx` picked in the window was not
refused. It was decoded into whatever fragments survived, and nothing said so.

What that costs, measured by writing files of known text and then asking the
repository's own gate and the window's reader about the same bytes:

    python3 - <<'EOF'
    import pathlib, sys, tempfile, zipfile
    sys.path.insert(0, "locallm")
    from make_corpus import is_trainable_file, text_is_readable
    d = pathlib.Path(tempfile.mkdtemp())
    prose = "The quick brown fox jumps over the lazy dog. " * 100     # 4,500 characters
    files = {}
    files["notepad.txt"] = (d / "notepad.txt", prose, "utf-16")       # Notepad's "Unicode"
    files["western.txt"] = (d / "western.txt", "naïve café résumé. " * 300, "cp1252")
    for name, (p, text, enc) in files.items():
        p.write_text(text, encoding=enc)
    p = d / "report.docx"
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", "<w:t>" + prose + "</w:t>")
    files["report.docx"] = (p, prose, "zip")
    for name, (p, text, enc) in files.items():
        got = p.read_text(encoding="utf-8", errors="ignore")          # what the window did
        print("%-12s held %5d  gate %-46s  window %5d chars, %4d NUL, vocab %2d, readable %s"
              % (name, len(text), is_trainable_file(p)[1], len(got),
                 got.count("\x00"), len(set(got)), text_is_readable(got)))
    EOF

A Windows Notepad file saved as "Unicode" is UTF-16 with a byte order mark.
`make_corpus.py` refuses it, "content is not text (binary or undecodable)". The
window returned 9,000 characters for a file holding 4,500, 4,500 of them NUL,
because the zero byte between every letter is itself valid UTF-8 and only the two
mark bytes were dropped. The vocabulary a character model then builds is 30
characters, one of which occurs nowhere in the file. Worth being exact about,
because the audit that raised this expected a near empty corpus and the
measurement says otherwise: what you get is the same text at double length with a
NUL wedged between every letter, which is harder to notice and worse to train on.

The `cp1252` file, ordinary Western European prose, is the quiet one.
`make_corpus.py` refuses it too. The window returned 4,500 characters of 5,700 and
all 1,200 accented letters were gone, and `text_is_readable` calls what is left
readable, so no check anywhere in the window had anything to report. The `.docx`
held 4,500 characters of prose and came back as 163 characters of zip container
and none of the prose, because the document inside is deflated; the 163 moves with
the container's own timestamp, the count of prose characters recovered is 0 every
time.

**The check was not new, and one of the lossy reads was newer than the check.**
`git log --format='%h %ad %s' --date=short --all -- '*make_corpus.py'` dates the
content gate to 2026-07-30, commits `07bb9ef6` and `127e5e59`, "Train on anything:
accept files by content, not by the three extensions we guessed", with the
probe-window fix `3904666a` the same day. The same query for `errors="ignore"`
puts `studio.py`'s read at `569934d9`, 2026-07-25, five days before the gate,
which is how it came to be missed, and `home.py`'s at `415cd36d`, 2026-09-20,
fifty-two days after the gate and in the same directory, which is not. An audit note
dated the gate 2026-09-20; the history says 2026-07-30 and the history is what is
recorded here.

**The argument against it was already written in this repository.**
`make_corpus.py:193` carries the comment: "No `errors="ignore"`: a file that does
not decode cleanly was already rejected above, so silently mangling one here would
only hide it." That is the correct reasoning, sitting beside one of four call
sites, while the other three did the thing it warns against. Python's own
documentation says the same in fewer words: the `ignore` handler is specified to
"ignore the malformed data and continue without further notice"
(docs.python.org/3/library/codecs.html). A program whose job is to tell a beginner
what is wrong with their file cannot be built on the handler whose defining
property is not telling them.

**Who it hit.** Anyone who used the window rather than the terminal, with anything
other than a plain UTF-8 text file. That is the audience the window exists for.
The picker's second entry is "All", and the beginner most likely to reach for it is
on Windows, where Notepad's "Unicode" is UTF-16 and the default single byte
encoding is cp1252. They got a model trained on mangled text, a vocabulary holding
characters their file never contained, and no message anywhere saying so.

**What changed.** Every path a user's own file travels now goes through one
reader, `locallm/ingest.py`, to a shape fixed before its code was written: it
returns the text together with the encoding that actually decoded it, or it
refuses and says why in a sentence a person can act on, and it never returns
partly decoded text. `errors="ignore"` is not allowed on those paths.
`locallm/README.md:104` no longer credits the window with a check only
`make_corpus.py` performed.

**Left unclaimed, deliberately.** `ingest.py` also takes on pulling text out of
container formats, and neither this entry nor the README describes that, because
it was still being written when this was. What is described above is the reader's
contract, which was fixed first.

- **The E1 false-accept curve counted unobserved survivors as rejections, and E2 named the wrong SPARK
  solver (2026-10-14).** `t/audit.py` adjudicates a survivor only when the real body verifies and stops at
  the first it proves, so only 48 of 167 survivors were seen by all seven kernels; `e1_adequacy.py` treated
  the missing observations as non-accepts, so the published "67%→23% false-accept removal by cross-kernel
  agreement" is not supported (71 of the 74 that dropped out were unobserved, not refuted). `T_MIN_KERNELS`
  was also mislabelled a vote threshold; it is an availability floor. E2's "three independent SMT solvers"
  is wrong: SPARK is pinned to Z3 (`t/verifiers/spark.py:185`), so the gate rests on two SMT solvers plus
  two proof assistants. The 95.1% spec-level mutation kill rate is unaffected. Full account and the
  fully-adjudicated re-run: internal/CORRECTION-2026-10-14-E1-E2.md.
