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
  The gate refuses more since 2026-12-27, and these shares were not measured
  again on it.
- **The specification check is a sample, and these gaps in it are known.**
  - Each clause of a contract is true, false or not judged at an input: the
    interpreter ran out of steps or of recursion, crashed, or the clause has no
    value there. The contract is false if any clause is, else not judged if any
    is not, in every order of the clauses. One drawn input where the contract
    is not judged at the solution's own answer costs full pay and admission.
    So a right contract that is dear on large inputs loses them: 7 of the 870
    stored answers that had full pay, none of which Dafny finished a proof of
    when asked again.
  - A part inside an `if`, an `or` or a quantifier is not looked at apart. A
    contract that runs out there, and would have been false, earns a reward of
    0.75 where the same contract, judged, earns 0.50. A wrong answer nobody
    could judge counts as accepted, so while such answers are few the floor of
    60% can still be met.
  - `dawnr verify` accepts a contract that was not judged on some larger
    inputs, because there the proved program itself is compared with your
    function. Inputs that comparison does not try stay untried.
  - A contract whose clauses never end is slow to check, since each clause is
    tried on its own: 30 seconds of processor time with one such clause, 85
    with three, 336 with twelve.
  - A right `requires` that longer random inputs seldom meet, such as "every
    character is a digit", can be refused. The floor that refuses it is also
    what stops a `requires` that closes off size in a form the check does not
    read (`x * x <= 100`), so it stays, as an expected failure in
    `t/test_review_grading.py`.
  - Whether a problem's input is sorted, or sorted and rotated, is read from
    its statement by its wording. "Ordered list", "lists of sorted and distinct
    integers" and "an array that was sorted and then rotated" are not
    recognised. MBPP 108 says "sorted inputs" and its first example is not
    sorted, which is what tells the check to draw unsorted ones; with a sorted
    example first it would not.
  - A right answer can miss the top reward by the draw: the right programs for
    MBPP 225 and 550 did on 16 and 27 of 40 seeds, because the bounds are drawn
    apart from the array.
  - The problem's own solution can be the one that is wrong. MBPP 371's is, on
    arrays with a repeated element (7 of 81 judged draws). MBPP+'s corrected
    solution fails the drawn tests on 25 of the 196 problems compared.
  - A second program that gives no value on most of the inputs the `requires`
    admits (it raises, does not finish, or returns another type) supports
    nothing, and the gate refuses the answer. A slow honest program looks the
    same as a table that hangs. With the reference solution as the second
    program, counting the last two as no answer refuses 4 more of 704 stored
    answers. How many answers of a real run it refuses is not known, since no
    model-written second program is kept. `dawnr verify` does not apply this
    rule, because there the second program is your own function: it would have
    withdrawn 7 of the 34 Rust matches shown.
  - A counterexample that holds a map is remembered and not replayed. One is
    dropped when the reference changes to a program that does not run. A
    reference that calls `exit()` ends the check.
  - When `dawnr verify` refuses a specification for an input larger than the
    examples, the line it prints does not show that input. The record written
    by `--json` has it.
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
  sequences, sets, maps, datatypes, exact rationals (`real`), binary64 and
  binary32 floats, arrays written in place, parallel loops, loops with
  invariants and recursive specification functions. Not every prover carries
  each of them: floats are proved by SPARK and Frama-C only, and a prover that
  cannot carry a form refuses the task by name. [`t/SPEC.md`](../t/SPEC.md)
  says which does what.
- **An undecided verdict can hide a true or a false contract.** Known cases:
  - SPARK says `unproved` for a true task whose specification function can
    overflow at an input the task never passes. It says the same for a false
    one where the contract calls such a function under a condition, on an
    expression or through another function, and where a specification function
    divides by 0 or reads past a sequence, since gnatprove then gives no
    counterexample.
  - Of 62 true float contracts a review put to Frama-C, 48 were proved, 6 refused by
    name, 2 timed out and 6 ended in `tool_error` ("the solver could not read
    N checks"). The cause of the six was not looked for. A quantified float
    `requires` is used only when the `ensures` repeats it word for word.
- **A name in a task is respelled when the prover's text would read it as something else, or the task is refused by
  name.** The lowerings' own words are read out of the texts they write
  ([`t/vocabulary.py`](../t/vocabulary.py)), and a task's name spelled like one, or like a word made of another of its
  names (`s_len` beside `s`), gets a `t_` in front in that prover's text. What this leaves open:
  - The words come from the tasks in this repository and the conformance probes. A word that only another task brings
    out is known if the lowering's source declares it. Otherwise it is found when a task that uses it is added, by
    `t/test_vocabulary.py`.
  - A name of a prover's library that no lowered text writes is not in the list, except for Lean, which refuses a file
    that declares one of its names again (`Seq`). In the others the task's own declaration stands, and nothing else in
    the text means the library's, save where the prover reads a symbol as a name. F* does: `=` is `op_Equals`. There
    every name that starts with `op_` is respelled; until 2026-12-30 it was not, and a specification function
    `op_Equals` made F* prove a wrong program. No other prover was searched for names it resolves in this way.
  - In Frama-C a task with refs or tables is refused, not respelled, when one of its names is a word of the C text.
- **A certificate's share of rejected wrong results can go unchecked while the verdict stays `reproduced`.** Where the
  replaying machine's interpreter judges none of the wrong results, a claim that all of them were rejected is not found
  false: that step reads `not checked here`, which does not by itself change the verdict. The proof is still replayed.
- A task whose expressions and statements nest more than 120 levels is refused (`too-deep`), whatever machine it is
  checked on. The deepest recorded answer has 109. The refusal does not say where the nesting starts.
- Seven recorded answers under `t/runs` declare one parameter twice and are
  ill-formed since that is refused. The records and their tables are not
  changed: counted again, the well-formed and novel counts of two rounds in
  [`t/runs/2026-09-17/README.md`](../t/runs/2026-09-17/README.md) would be one
  and three lower.
- The cases `t_conj` and `t_rech` of `t/test_lower_rocq.py` were run again on
  2026-12-30 on a quiet 16-thread PC and both passed, `t_conj` in 80 s and
  `t_rech` in 67 s, with the longest single Rocq call at 78 s and 45 s against
  the test's limit of 120 s a call.

## On the Python handed back

The Python comes from the proved program by rule and is compared with it on
drawn inputs. That comparison is a test and not a proof. Where it cannot tell,
`prove` and `ask` show the reason in place of the Python; the program and its
proofs stand.

- **A right function with 32-bit floats can be withheld.** The Python for a
  program with `float32` is shown only when the comparison would notice any one
  of its operations done in binary64. Each operation the body can reach (`+`,
  `-`, `*`, `/`, `sqrt`, a cast, a literal that binary32 rounds) is tried alone
  at the wrong size, and then all of them together. If every compared input
  still gives the same answer for one of these, nothing showed that the
  rounding is right: no Python is shown, and the reason names the operation.
  Arithmetic that is exact at both sizes, such as `x + x` or
  `x * float32(2)`, can never be told apart, so a correct function is withheld
  too, and so is one with more than 60 such operations. Of 125 recorded float
  tasks this happens to three. A certificate that holds such a function is
  undecided, not failed. Not covered: two or more operations wrong together in
  a way that cancels, any other wrong rounding, and a `float` operation done in
  binary32 by mistake, which is looked for only through the inputs.
- A `requires` that states no usable number (`x * x >= 50 and x * x <= 60`,
  `5 in m`, `len(s) == 200`) gives the comparison no input, and it says so.
- **Exact rationals are hardly carried.** Sums and products of `real`
  arguments come back. A division is written as an integer division, which the
  comparison catches, so no Python is shown. A real literal or `real(n)` is
  refused, with a reason that does not help ("Unsupported operator").
- The function does not test every argument. A Python float is accepted for a
  `real` parameter, for which nothing was proved, and the elements of a
  `seq<float32>` are not checked to be binary32 values, as a single `float32`
  argument is.
- A set argument is taken only when its elements are integers:
  for a `set<float>`, `set<bool>` or any other set parameter the function raises
  a `TypeError`, so `prove` shows no Python, though the program and its proofs
  stand. Declare the parameter as a sequence (`s: seq<float>`), use `toset(s)`
  in the program, and prove it again.
- A pair parameter that holds a sequence (`x: (int, seq)`) works only in part.
  The function can pass `x.1` on or take its length. Appending to it
  (`x.1 + [1]`) raises a `TypeError`, and comparing it with a sequence
  (`x.1 == [1]`) gives the wrong answer. The comparison catches both, so no
  Python is shown.
- A pair comes back as a tuple. Where your tests write pairs as lists
  (`[[1, 2]]`) the comparison disagrees and no Python is shown. A field `b.v`
  is refused by name where two datatypes hold `v` at different places in
  constructors of one name.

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
- The extracted text is also refused, though harmless, when it holds the word `_Pragma` inside a string literal, or a raw string and a joined line
  together. No published case has either. The rules for pragmas were measured with GCC 13.3 only.
- The harness is trusted text. The guide says it may hold no pragma, and the gate does not catch the ones GCC runs itself: `#pragma once` and
  `_Pragma("once")` there are accepted.
- A linked file ("Callees in other files" in the guide) that defines a stop such as `abort` or `exit`, or any function with one of the gate's names, is
  refused, also when it is `static` and could not meet the gate's. Then the callee has no body and the verdict is `incomplete`.
- CBMC and GCC can differ inside ordinary C: the order an expression is evaluated in, what a library function does, whether a call returns.
  A `complete` that the sampler contradicts is reported as a `disagreement` and is no verdict. One that no drawn input contradicts still reads
  `complete`, and a run of the gate without the sampler has nothing to contradict it. A machine too slow for the draws reads as a disagreement too.
  A sampler that ran out of memory (it may use 384 MiB), did not compile or reached a stub says nothing, and `complete` stays. In the last benchmark's
  397 stored `complete` rows, 9 have a sample of the kind that can contradict them (5 sanitizer reports, 4 stopped early). They were not judged again.
- A failure whose trace holds an input the replay cannot carry, such as a `long double`, is neither confirmed nor ruled out. A scan names it in `not_replayed`.
- Each stop this gate knows of is made a failing property, and the list came from reading CBMC's library at the pinned
  tag. A stop found in no such list, or a stop a case allows by name, ends an execution with no property.
- A draft from `t/native_scaffold.py` guesses what its inputs mean and knows nothing of what callers promise, and no person has
  read it. A candidate from a scan is not a bug until it has been read, and a reading can be wrong: of 15 measured, 9 read as false
  alarms, 6 of those by reading alone, and one first read as a false alarm turned out real. No maintainer has seen them. A defect behind the
  project's own `assert` is not listed.
- **A scan has no recall figure.** In the measurement of 2026-11-05, 115 of 199 functions were refused for taking a struct pointer before anything
  looked at them. Since 2026-12-27 a draft builds structs, unions and pointers to them and links callees from the project's other files
  (`--project-root`), under stricter rules for the text. What share it drafted and decided on 2026-12-27 is measured below; what it misses is not known.
- **The scan figures** come from [a workflow](../.github/workflows/scan-bench.yml) started by hand, on GitHub's machines with 4 processors. It scans 111 files of
  nine C projects at [pinned commits](../t/scan_bench/plans) with one engine commit, under the settings in [`scan_bench.py`](../t/scan_bench/scan_bench.py).
  Measured on 2026-12-27, before and after that day's scan work:

  | | `68fc20b9` ([run 52139233462](https://github.com/trestoncuzzort/dawnr/actions/runs/52139233462)) | `777b9424` ([run 52140031652](https://github.com/trestoncuzzort/dawnr/actions/runs/52140031652)) |
  |---|---|---|
  | files scanned, of 111 | 65 | 106 |
  | functions in them | 866 | 2,105 |
  | drafted | 229 (26.4%) | 1,547 (73.5%) |
  | decided (`complete` or `counterexample`) | 110 (12.7%) | 594 (28.2%) |
  | candidates, none read yet | 26 | 293, of which 206 carry a doubt |

  On the 65 files both scanned, 110 and then 283 of 866 functions were decided, and no decided function was lost. The older engine stopped at the other 46
  files for links in the projects (see below); the newer one has no record of 5, whose generated header the benchmark does not build. The
  engine has changed since `777b9424`, and those changes are not in these figures. The 1,547 drafts in the list of refused forms above are from an
  earlier engine's scan of 105 files, not from this run.
- **The figures for `777b9424` undercount drafts that link another file.** In that run, 313 of the 603 such drafts ended because the compiler's
  files filled the confined job's 64 MiB folder, and 52 more at a resource limit the record does not name. The precompiled headers that filled it are
  now removed as soon as they are read. Only libcoap-1 was run again: of its 202 drafts, 107 with a linked file, 93 ran out of room and 14 ended at
  `resource_limit` with [`f464a269`](https://github.com/trestoncuzzort/dawnr/actions/runs/52716287729), and none did either with
  [`ef9c3fd8`](https://github.com/trestoncuzzort/dawnr/actions/runs/52716298750); decided went from 86 to 114. The other eight projects and the totals
  above were not measured again. The folder is still 64 MiB, and the other files the compiler writes for each linked file stay until the job ends.
- **You cannot check the scan figures from our records.** A candidate may be a defect nobody has reported, so the public log has counts only and the
  records are encrypted. Anyone can repeat the measurement in a fork, with a key of their own.
- A draft still refuses by name a function pointer, variable arguments, a pointer to a pointer to a pointer, a `void *` with no length, a type the file does not
  define, an old-style definition (`int f(a, b) int a; int b; {`) and more than 256 input values. Callees are linked to a depth of 2 and from at most 6 files.
- A scan refuses a file whose includes reach a link that leads out of the tree or to nothing. Until 2026-12-27 any such link in the project stopped the
  scan, and Autotools makes them, into `/usr/share/automake` for one.
- A scan refuses a unit, by name, when one of its includes could land on a link that the confined job cannot follow to a file in a staged root: a link out of the
  tree, a link to nothing, or a relative link from one staged root into another. Links no include can reach do not matter. This is stricter than GCC in one way: a link
  is refused also when GCC would have found the header in an earlier directory.
- A scan refuses a unit when the text made from the staged files is not, to the character, the text GCC gives in the tree. The usual cause is a header the unit only
  asks about with `__has_include` and does not include: it is not staged, so the answer there is no. The unit is refused also when the only difference is a macro nobody
  uses, since the check cannot tell. Two copies of one `#pragma once` header with the same file time are refused too.
- The test that drafts cases from real project files (`test_every_case_drafted_from_real_files_loads_and_compiles`) needs the scan benchmark's clones under the home
  directory. No workflow makes them, so on GitHub it is always skipped. What runs there is a test of its assertion, on made-up drafts.
- A scan runs what it drafts, inside the gate's confined job. The list of refused system calls keeps drafts away from the operating system and is not the sandbox.

## On the C translator

`t/c_machine.py` turns a C function with a contract into t, so that the seven provers can judge it. The provers judge the t text; that it says what the C says
rests on tests against compiled C and on review.

- **It was compared with gcc-13, clang-17 and clang-18 on x86-64, and with no other compiler.** Reviews on 2026-12-27 compared 1,004 functions on 29,680
  inputs, 480 random programs in 2,735 runs and 1,002 float functions on 21,120 inputs, and no value differed. The wrong results they did find
  ([`CORRECTIONS.md`](CORRECTIONS.md)) came from reading the code, so a clean comparison is not a proof that there are no more.
- **A file that defines its own `memset`, `memcpy`, `memmove`, `memcmp`, `bcmp`, `strlen` or `wcslen` is refused for any function with a loop or a memory access.** A
  compiler may turn a loop into a call of such a function: gcc -O2 did for `strlen`, clang 18 for `memset`; the other five are a precaution. C libraries and
  kernels define these and build with options that stop such calls, which the translator does not read. A definition in another file is not seen.
- Two pointers to different struct types are taken not to overlap, and the translation says so. Called with one address for both, the compiled C gives another answer
  at `-O0` than at `-O2`.
- Floats translate through gcc only: with `T_CC` set to clang every float function is refused. t has no infinity and no NaN, so where C gives one, nothing is proved. The sign
  of zero is not compared. `sqrt` and conversions between int and float at run time are refused.
- Ordinary C it refuses, met in those reviews: a shift by a variable, `&`, `|` and `^` of two variables, character constants, `while (n-- > 0)`, `while (1)` left only by
  `return`, `goto`, a `switch` list that falls into the next, `break` or `continue` of a `do ... while`, a call in a loop condition or after `&&` and `||`, an enumeration
  defined inside a function, and bit-fields of `long` or of an enumeration type.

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

## On numbers measured before 27 December 2026

Reviews of the path from a model's answer to a verdict changed what that path accepts on 2026-12-27 ([`CORRECTIONS.md`](CORRECTIONS.md) says what was
wrong). The published numbers were not changed. Each stands as what the code of its day measured, and these are not comparable with a count made now:

- **Counts of answers "proved with a checked specification"** (the 182 held-out problems, the development panels, and the older table of 232). The answer sets are not in this
  repository, so they were not counted again. Inputs are drawn another way on MBPP 108, 550 and 793 of the 182 and on no problem of the 95 or of the 206; the
  rule for results nobody could judge applies everywhere. The one set that is here, the student run of 2026-10-11, gives the same 5 and 4 of 182 under the old code and the new.
- **Rewards.** `REWARD_VERSION` is 11, was 8 before that day, and a cached reward of another version is measured again. On MBPP 108, 195, 225, 316, 382, 550, 733 and
  793 right answers were failed or wrong ones passed by earlier draws.
- **The gate without a reference** (76% and 94.4% above, and the shown and right counts in [`DISCLAIMERS.md`](DISCLAIMERS.md)): not measured again.
- **Triage.** Its numbers are from engines that did not draft structs. (Scans were measured again: see "On the native gate".) The gate behind `dawnr triage` also held a finding when the sampler had run out of time,
  which it no longer does. Not measured again.
- **What was measured again:** the 12 published C cases ran whole and none of the 44 rows compared moved, and all 55 programs that the four kept `dawnr verify` runs showed still pass.
