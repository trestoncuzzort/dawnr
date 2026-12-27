# Limits, stated plainly

Every caveat this project knows about, in one place, so none of them depends on
a reader reaching a particular paragraph. The headline is in
[`README.md`](../README.md); this is what it does not claim.

## On the headline claim

- No model trained here has beaten Phi-4-mini. Three rounds have tied it at 3
  of 232, on a baseline regraded the same day by the same evaluator. Three
  answers is a thin result.
- Phi's 3 of 232 is a low bar and it is low for a reason: Phi has never seen t,
  so most of its answers do not parse. Beating it at writing t is a weaker
  claim than beating it at Python.
- Three models *run through* this pipeline beat Phi, and none was built here,
  so none is a result of this project's method: Qwen3.8-27B at 12 clean,
  Qwen3-235B-A22B at 11, DeepSeek-Prover-V2-7B at 6, against our best of 3.
  A larger model is simply better at this, and saying otherwise would be false.
- **Scale stops paying somewhere below 235B.** The 27B scores 12 and the 235B,
  about nine times its size, scores 11. Between them the clean count did not
  move. What did move is the opposite of a flattering number for us: the 235B
  gets 53 of 232 answers to compute the right values where locallm gets 3. It
  is far better at solving the problems and no better at proving them, and that
  gap, not the headline, is what this project is actually about.
- The 232 held-out problems are MBPP, which every base model here was almost
  certainly pretrained on. The split protects against *this project's* training
  leaking into its own evaluation; it cannot protect against a base model
  having seen MBPP before we met it. That applies to every row equally, ours
  and Phi's, so the comparison stands while the absolute numbers are softer
  than they look.
- The models are not the same size. DeepSeek-Prover-V2-7B is 7B against
  Phi-4-mini's 3.8B, so its 6 against 3 is not a per-parameter claim; what
  makes it interesting is the conversion rate, which is a property of what the
  model was trained on rather than how big it is.

## On what a proof here is worth

- Nothing here is hallucination-free or 100 percent correct. A proof shows a
  program meets its specification, not that the specification says what the
  problem asked. That is why every table carries a **proven but wrong** column,
  why the tests are a separate gate, and why an accepted answer's specification
  is checked against the problem's own solution
  ([`t/spec_check.py`](../t/spec_check.py)).
- **"Clean" means the tests pass and seven proof systems verified it with the
  twin refuted. It has never meant the specification is strong, and now that
  gap is measured.** Enumerating ten trivial programs against each accepted
  specification (AlphaVerus's exploit model,
  [arXiv:2412.06176](https://arxiv.org/abs/2412.06176)) finds **1 of 11 clean
  answers exploitable**: asked to remove all whitespace from a string, one
  specification said only that every output character is alphanumeric and the
  output is no longer than the input, which returning nothing satisfies. Its
  program is correct; its proof establishes almost nothing. 7-29% of the
  proven-but-wrong population is exploitable the same way
  ([`locallm/FINDINGS-exploit-2026-09-20.md`](../locallm/FINDINGS-exploit-2026-09-20.md)).
- **With no reference solution, 76% of what the gate showed was right; with
  the stage added on 2026-10-01, 94.4%.**
  A person asking a question has no reference, so what they are shown is what
  passes the question's tests and a proof. Measured on 1,038 proved answers to
  training problems, 76% of those carry a specification that is right and
  complete; on the fine-tuned student's unseen dev problems it was 4 of 10
  (four weak, two a different function that fits the three tests). The gate
  now also asks that the specification hold at the answers of a Python
  solution written beside the question and tested on its examples, and that it
  reject at least 60% of mutated outputs: 94.4% on the 1,038 (3 of 3 on dev),
  while refusing a fifth of the right answers, most of them because no tested
  Python could be written. The remaining 6% is measured against reference
  solutions that are themselves sometimes wrong (MBPP 412's deletes from the
  list it iterates), and the stage cannot catch an edge case that the English,
  the tests and the Python all miss
  ([`t/PREDICT-2026-10-01-gate-without-reference.md`](../t/PREDICT-2026-10-01-gate-without-reference.md)).
- **A fine-tuned student writes weak specifications where it cannot write the
  right one**, which the from-scratch models did not: five of the first
  student's eight counted dev problems rested on one, and the counts now ask
  for completeness too ([`CORRECTIONS.md`](CORRECTIONS.md)).
- **The specifications are usually wrong rather than weak** (for the
  from-scratch models this was measured on), and that took a
  correction to establish. Across 1,295 wrong answers tested against 14 scored
  specifications, 1 was weak. The first version of that measurement reported
  "not one weak specification"; widening the search found one, a
  maximum-of-three problem missing `r >= c` that still rejected 345 of 350
  wrong answers. A zero found by a search is a property of the search
  ([`locallm/FINDINGS-completeness-2026-09-20.md`](../locallm/FINDINGS-completeness-2026-09-20.md)).
- **The seven checkers do less of the work than the name suggests.** A
  preregistered ablation
  ([`t/ABLATION-2026-09-17.md`](../t/ABLATION-2026-09-17.md)) measured one prover
  admitting wrong answers 17.4 percent of the time against 12.9 percent for all
  seven with the twin refuted, at half the problem coverage. On held-out
  answers, where the model writes its own specification, every proof gate
  admits about 97 percent wrong and the tests catch what the proofs cannot. The
  honest claim is tests **and** proofs together, not seven provers rather than
  one.
- **The specification check calls a string problem's reference with a list of
  integers, and some references then compute another function.** t represents
  a string as a sequence of integers. A Python solution handed that list either
  raises (the check then counts nothing, known since 2026-09-18) or runs and
  silently differs, because no integer equals a character literal: MBPP 771's
  bracket balancer becomes "the length is even", and a specification saying so
  agreed with it on all 200 draws (found 2026-09-30,
  [`t/PREDICT-2026-09-30-dawnr-base-rate.md`](../t/PREDICT-2026-09-30-dawnr-base-rate.md)).
  [`t/audit_reference_types.py`](../t/audit_reference_types.py) finds 2 such
  problems among the 100 dev problems and **3 among the 232 held-out problems
  (MBPP 125, 387, 776), all on the clean 200**; on these the check can accept
  a wrong answer and reject a right one, and it has rejected one: the 27B
  teacher's answer to MBPP 387 disagrees as the check stands and agrees on 174
  draws when the reference is fed the string. No locallm arm passes its tests
  on any of the three, so the published locallm zeros stand. **Repaired the
  same day**: the check now calls the reference with the types its own
  assertions use (`spec_check.python_arguments`) and reads its outputs the way
  the pool reads assertion values. Re-scoring all 89 fully graded answer sets
  on this machine moved no published count on either panel: the teacher
  answers whose verdict flipped were never clean in seven kernels, so they
  never counted. The 771 "agreement" became a disagreement, and ten dev
  answers that the old call could not check at all now get verdicts.
- A proof covers the specification, not the intent. Hence the tests, the
  proven-but-wrong column and the specification check.
- t covers integers, booleans, sequences, pairs, strings as character
  sequences, loops with invariants and recursive specification functions. No
  heap, no floats, no concurrency.
- The Python hand-back takes a set argument only when its elements are integers:
  for a `set<float>`, `set<bool>` or any other set parameter the function raises
  a `TypeError`, so `prove` shows no Python, though the program and its proofs
  stand. Declare the parameter as a sequence (`s: seq<float>`), use `toset(s)`
  in the program, and prove it again.

## On the native gate

`t/native_case.py` checks real C functions with CBMC. It is separate from the seven kernels and adds nothing to
their counts. The guide is `t/NATIVE-CASES.md`.

- `complete` covers the stated inputs, properties and machine model. It says nothing about callers, other
  configurations, concurrency, hardware, timing or the rest of the file. A bound is a bound.
- CBMC's translation of C to a formula is trusted in every result. The SAT solver is also trusted unless the verdict
  carries a certificate, and a certificate does not cover that translation or the coverage stage.
- The default checks do not flag reading uninitialized memory, out-of-range pointer arithmetic before the pointer is
  used, or strict aliasing violations. The measured list is in the guide. `complete` does not mean free of undefined
  behaviour.
- A case's harness and its stand-ins for library functions are written by a person or a model and read by a person.
  CBMC's own library models can also be wrong, as its `strtol` is on many inputs, and can narrow what they return. The
  assumptions in them are listed in each receipt, and only the models in `t/native_models/` are compared with the C library,
  over a bounded domain. `t/native_sample.py` runs the real code on a sample, and a sample proves nothing.
- An `enum` type whose sign shows is given to CBMC as the unsigned integer GCC makes it, once GCC compiles both texts to the same code. One with a
  constant that is no `int` stays refused: CBMC 6.11.0 cuts the value.
- Forms the gate refuses in the extracted text though GCC takes them, with the drafts each blocked among 1,547 of a scan of 105 files:
  - `__builtin_*_overflow` (1): CBMC 6.11.0 gave another answer than GCC on 1,979 of 6,600 probes: in each of 190 type combinations whose result
    cannot hold every value of both arguments, and in none of the 74 whose result can. The gate reads tokens and does not know the types.
  - Variable-length arrays (0): CBMC does not report a bound of zero or less, which is undefined, so a wrong function could read `complete`.
  - `packed` and `aligned` (0): `aligned` gives a member or a struct another size or offset in CBMC in some forms, such as `aligned` with no number. The
    prelude is trusted and may use them, so a struct there with `aligned` can have another layout in the model.
  - `#include` or `#error` inside an inactive `#if` (0, since a draft is preprocessed before it is cut): the gate judges every directive the text
    holds and does not decide which branch is active.
- CBMC and GCC can differ inside ordinary C: the order an expression is evaluated in, what a library function does, whether a call returns.
  A `complete` that the sampler contradicts is reported as a `disagreement` and is no verdict. One that no drawn input contradicts still reads
  `complete`, and a run of the gate without the sampler has nothing to contradict it.
- Each stop this gate knows of is made a failing property, and the list came from reading CBMC's library at the pinned
  tag. A stop found in no such list, or a stop a case allows by name, ends an execution with no property.
- A draft from `t/native_scaffold.py` guesses what its inputs mean and knows nothing of what callers promise, and no person has
  read it. A candidate from a scan is not a bug until it has been read, and a reading can be wrong: of 15 measured, 9 read as false
  alarms, 6 of those by reading alone, and one first read as a false alarm turned out real. No maintainer has seen them. A scan has no
  recall figure: 115 of 199 functions were refused for taking a struct pointer before anything looked at them, and a defect behind the
  project's own `assert` is not listed. A scan runs what it drafts, and its list of refused system calls is not a sandbox.
- The scan figures are measured by [a workflow](../.github/workflows/scan-bench.yml) started by hand, on GitHub's machines (4 processors), for
  one engine commit at a time: 111 files of nine C projects at [pinned commits](../t/scan_bench/plans), with the settings in
  [`scan_bench.py`](../t/scan_bench/scan_bench.py). On 27 December 2026 commit `68fc20b9` scanned 65 files and decided 110 of 866 functions
  (`complete` or `counterexample`); it stopped at the other 46 for links in the projects that lead nowhere it may read. Commit `777b9424`
  scanned 106 and decided 594 of 2,105, 283 of them among the same 866. It listed 293 candidates, 206 with a doubt noted beside them, and
  none has been read. 313 of its 1,547 drafts got no verdict because the files linked with them filled the confined job's 64 MiB folder. A
  candidate may be a defect nobody has reported, so the public log has counts only and the records are encrypted: a reader
  can repeat the measurement with a key of their own, and cannot check these figures from ours.

## On the training side

- Pretraining the core did not help this pipeline. A 92M core pretrained on 46M
  tokens of real source and specialized on the filtered t data scored 1 clean
  of 232, wrote fewer well-formed answers than the 10.9M and 25.5M models, and produced 91
  proven-but-wrong answers out of 136 well formed. The comparison moves size,
  tokenizer, corpus and recipe together, so it says the number did not improve
  and not which change is responsible.
- The owned core's architecture choice is not settled in its favour: at 4000
  updates the older GPT core beats the modern one at every seed, on loss, time
  and memory.
- No auxiliary training objective tried here has improved program synthesis.
  Execution-state supervision improves execution-state prediction and does not
  transfer; latent prediction does neither at three seeds.
- Token loss on a validation window predicts nothing about behaviour at this
  scale. The 45% loss cut that bought no usable completion is the second time
  in two days that a loss result and a behaviour result disagreed here.
- The clean pool is small (87 examples). The corpus that feeds it was called
  exhausted here until 2026-09-20, when 1,032 stdin-shaped problems that
  `t/nl_stdin.py` had already measured and nothing had ever imported were wired
  in as pool v6 (4,035 problems, +34.4%). That is more problems, not more clean
  examples. As of 2026-09-20 the 235B has answered **1,030 of the 1,032**, and
  none of those answers has been graded: the arm `qwen235-v6new` holds `raw` and
  `tasks` and no kernel table. So the 87 stands, and what it now waits on is the
  seven-prover gate rather than a generator.
  One thing has to happen before any of them can enter a training set:
  `t/loop_dataset.py` reads its pool from the split file and skips any id in
  neither half, and there is no `split-v6.json`, so all 1,030 are invisible to
  the dataset builder no matter how they grade.
