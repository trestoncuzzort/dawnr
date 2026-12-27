# Writing a native case

`t/native_case.py` checks a real C function with CBMC 6.11.0 under a stated machine model, and
replays any counterexample natively under UBSan and ASan. It is separate from the seven t
kernels and does not change their agreement counts. A `complete` verdict covers the stated
inputs, properties and machine model only. It says nothing about callers, other configurations or
the rest of the file. CBMC's translation of C to a formula is trusted, and the SAT solver is
too, unless the verdict is certified (below).

## What a case is

A directory holding `case.json`, the complete source files it names, and usually a `make_case.py`
that writes `case.json` from the files beside it. See `native_fixtures/` for examples.

| key | meaning |
|---|---|
| `format` | `dawnr-native-case-v1` |
| `id`, `repository`, `path` | what is being checked |
| `machine` | `ILP32` or `LP64`: the one the defect needs. A truncation of `long` needs `LP64`; firmware is `ILP32` |
| `sources` | `original` and optionally `fixed`, each with `file`, `sha256`, `revision` and `definitions` |
| `definitions` | whole items copied unchanged: `name`, `line`, `end_line`, optional `kind` (`function`, `macro`, `declaration`) and `starts_with` |
| `prelude` | optional C text placed first: includes, types, macros, stand-ins. Helpers copied from other files keep their licence notice |
| `inputs` | what is drawn nondeterministically; see below |
| `harness` | the body of `void harness(void)` |
| `assertions` | the names used in `__CPROVER_assert(condition, "name")` |
| `assumptions` | the number of `__CPROVER_assume(` in the harness text |
| `loops` | the fewest unwinding properties a complete run must show |
| `unwind`, `unwindset`, `under_unwind` | the global bound (default 4), per-loop bounds, and the bound of the short control (default 1) |
| `checks` | optional CBMC checks, from the list in `OPTIONAL_CHECKS` |
| `models` | tested C library models to link: `string`, `stdlib`, and one of `ctype` and `ctype_strict`. See below |
| `linked` | optional: other files of the project that give the code's callees a body: a list of `file` (`linked_N.c`, beside `case.json`), `sha256`, `path` in the project and optionally `prelude_end`. See "Callees in other files" below. `[]` is allowed, and turns on the stubs for a callee with no body anywhere |
| `object_bits` | optional: CBMC's `--object-bits`, the bits of a pointer that number its object, from 1 to 31 on `ILP32` and to 63 on `LP64`. CBMC's default is 8, so 256 addressed objects. Every CBMC command of the case gets it |
| `allowed_stops` | stops this case means to allow. See below |
| `input_domain`, `limitations` | what is covered and what is not, in words. They go in every receipt |

The pin and line ranges identify the submitted source. The confined adapter writes the trusted
prelude, extracted candidate and harness to separate files, then ordinary GCC preprocesses the
complete unit once for the checker configuration and once for the sanitizer configuration. Both
passes use GNU C11, `-O0`, the case ABI and fixed clock, file and compiler-version builtins, and
both retain GCC line markers and dependency output. Bytes attributed to the candidate file must
match between the two outputs. Candidate text may use the null directive, conditional directives,
`#define` and `#undef`. GCC's retained include records, pragmas and line markers refuse every other
directive by candidate origin, including include, embed, line-control, diagnostic, identification
and assertion directives. A pragma that GCC runs itself (`once`, `push_macro`, `pop_macro`,
`GCC system_header`, `GCC warning`, `GCC error`, `GCC dependency`, `GCC poison`) leaves no such
record, so the candidate is also preprocessed with `_Pragma` defined as itself, and every operator
that stays in that output is refused by name; no pragma is listed for this. A text with trigraphs is
audited in both readings. A failed GCC audit refuses the case. A configuration-dependent candidate
or checker-reserved identifier is also refused by name.

`native_cbmc.py` generates the reserved-identifier inventory by scanning every byte of the pinned
CBMC executable for C identifiers in its embedded built-in declaration and library text, selecting
every embedded `__CPROVER` identifier, sorting and deduplicating it, and recording the executable's
SHA-256. `test_native_closure.py` regenerates the inventory from the configured checker. GCC poisons
those exact identifiers after reading the trusted prelude and before reading the candidate, so it
also catches an identifier formed by token pasting while preserving trusted prelude definitions.

CBMC consumes the exact checker output. Replay and sampling compile the exact native output followed
by their trusted wrapper in the same translation unit, so the wrapper sees every declaration without
preprocessing the candidate again.
The receipt hashes both, the attributed candidate bytes and both GCC dependency manifests. It
saves the two outputs in `candidate.json`; `--checked DIR` reuses those bytes only after the source
pins, case, variant and reconstructed checker hash match. Changing either preprocessing output
changes the unit hash a published fixture check compares.

The harness must preprocess identically in both configurations; checker-only text belongs in the
trusted prelude. The harness may not contain a pragma; a trusted pragma belongs in the prelude. (`#pragma once` and `_Pragma("once")` in a harness are not caught.)
The harness is preprocessed in a run of its own that reads the prelude and the case's `macro` items
and nothing else of the extracted text, so a `#define` or `#undef` inside a `function` or
`declaration` item cannot change it. A `macro` item is the case author's choice and stays live through
the harness, so aliases, conditional definitions, stringizing, token pasting, variadic arguments and
argument prescan all follow GCC at their real call sites.

### What the extracted text may use

The extracted text is treated as untrusted. CBMC reads it and GCC runs it, so it may use only what was
shown to mean the same to both, and may not reach the gate's own names. The prelude and the harness are
trusted and are not held to this. The gate reads GCC's preprocessed tokens of the extracted text and
refuses, by name:

- any form that GCC's `-Wpedantic`, `-Wpointer-arith` or `-Wvla` reports in those lines: nested functions,
  computed `goto`, case ranges, zero-length and variable-length arrays, `?:` with no middle, `sizeof` of a
  function, and the other extensions of ISO C11. A statement expression, as in a `MIN` macro, is the one exception,
  and what stands in it is judged as any other text;
- assembler in any spelling, including an `asm` label; `__extension__`, except before a statement expression; `_Generic`, `_Noreturn`,
  `_Complex`, `__int128`, the `_Float` types, `__auto_type`, `__label__` and `__thread`;
- any attribute but `unused`, `maybe_unused`, `noinline`, `always_inline`, `fallthrough`, `cold`, `hot`,
  `warn_unused_result`, `nodiscard`, `deprecated` and `format`. `const`, `pure`, `noreturn` and `nonnull`
  change what GCC does, or what is undefined, without CBMC knowing;
- any builtin but the bit counts (not parity), `bswap`, `expect`, `offsetof`, the `va_` family, `isnan`,
  `isinf`, `isnormal`, `signbit`, `fpclassify`, `huge_val`, `inf`, `nan`, `fabs`, and the three stops. The
  `overflow` builtins are refused: CBMC gives another answer when the result's type cannot hold every value of both arguments;
- a reserved identifier (`__x` or `_X`) that the prelude's preprocessed text does not hold;
- the gate's own names: `dawnr_`, the sanitizer prefixes, and `main` unless an item has that name;
- a definition of a stop function, of a function the replay wrapper calls, or of a function that is not
  one of the case's items;
- a `u`, `U` or `u8` literal, a wide literal that is not plain ASCII, an escape that is not ISO C, and a
  decimal number too large for `long long`;
- a bit-field wider than 32, and `sizeof` or `typeof` of a conditional expression;
- text that does not end at the end of a declaration.

An `enum` type is allowed, in the extracted text and in the prelude, and settled. GCC makes one with no negative constant
`unsigned int`; CBMC stores it so and then computes in `int`, so `<`, `/`, `%`, `>>`, `-` and an index can differ. The gate has GCC
compile the unit again with every enum type signed. When the code is the same, no operation reads the sign and the unit stays as it
is. Otherwise CBMC gets the unsigned type written out, after GCC has given the same code for that text; the native side
keeps the `enum`, and the receipt's `transformations` say so. When one file of a linked case needs that, every file gets it, since CBMC
stops at an object whose type differs between two files. Refused: a unit that needs an enum with a constant that is no `int`, which CBMC cuts,
one the check cannot settle, and `--enum-range-check` with a type that was written out.

This does not make the two tools agree. Both of these are ISO C and are still accepted: the order in
which the parts of an expression are evaluated, which C leaves open and the two tools choose differently;
and what a C library function does, where CBMC's model is not the library. A wrong `complete` through
either shows only in the sampler. Code that depends on where objects are placed in memory is another.

### Inputs

```json
{"name": "value", "type": "uint32_t"}
{"name": "buf", "type": "unsigned char", "array": {"min": 1, "max": 5}}
{"name": "text", "type": "char", "string": {"max": 11}}
```

A scalar is one draw. An `array` is a heap object of exactly `buf_len` elements. A `string` is a
heap object of `text_len + 1` bytes, ending in its terminator, with `strlen(text) == text_len`; no
string is lost by that, since one with an earlier NUL has a smaller length. Both add a length
named `<name>_len` and one draw per element named `<name>_e0`, `<name>_e1`, and so on, and the
gate generates and counts their assumptions. Because each object has exactly the drawn size,
reading past its end leaves the object, in the model and under AddressSanitizer. A fixed buffer
cannot show that: a read past the terminator of a short string inside `char text[12]` looks fine.
The harness may read these names but not assign to them, or to any other input.

## Run it

```bash
python3 t/native_case.py CASE --variant fixed --cbmc CBMC --out NEW_DIR  # one variant
python3 t/native_case.py CASE --find-bounds --cbmc CBMC --out NEW_DIR    # per-loop bounds and the loop count
python3 t/native_case.py CASE --suite --cbmc CBMC --out NEW_DIR          # every control
python3 t/native_sample.py CASE --variant fixed --out NEW_DIR            # the real code, natively, over many inputs
python3 t/native_fixture_check.py --cbmc CBMC --out NEW_DIR              # have the published cases moved?
```

`native_sample.py` runs the same harness natively under ASan and UBSan over generated inputs, 1,000,000 by default. Every draw starts from the data the program had before the first one: its writable data, up to 1 MiB, is written
back, and `reset_bytes` says how much (`--keep-state` leaves it as each draw left it). Lengths come small about half the time and at the maximum now and then, and a string is sometimes filled with a
literal of the code. Drawing stops, with `memory_stop` set, when the heap passes 384 MiB, which leaves the job's own 512 MiB ceiling some room. It uses no model, so it is the one
check of `complete` that does not go through CBMC. A failure on a variant the gate calls `complete` is a disagreement between the model and the real code: find out why.
It is a sample and proves nothing. Read `reached_the_end` first. A harness that rejects most draws has barely been run: one published case
reaches its end on 79 draws of 1,000,000. Typed inputs help, since an `array` or `string` draws its length in range and needs no rejection.

`--solver cadical` uses the build's other SAT solver. On the published cases it took 302 s in all against
MiniSat's 997 s, and one row went from 302 s to 6 s, but another went from 2.8 s to 11.9 s, and it found
fewer distinct witnesses on two cases. Try it when a case is slow. MiniSat stays the default.

`--find-bounds` starts every loop at 2, raises only the loops whose own unwinding property fails,
and narrows each one. Put its `unwind`, `unwindset` and `loops` in the case. It stops and says so
at `--max-bound`, or when a callee has no body. Its answer is a proposal: the gate still has to pass
with it. A large global bound multiplies the model by the longest loop, so per-loop bounds matter:
one case took over 3 GB with a global bound of 26, and 9 seconds with 10.

### Native execution limits

The replay and the sampler share standard output with the code they run. Each run gets a random
marker as an argument, which the program blanks after reading, and only lines that carry it are read.
Any marked failure line is a failure, and a run whose last marked line is missing is `stopped_early`.

Every step that interprets candidate bytes gets a fresh job in the Python grader's selected Linux
sandbox (bubblewrap, or Landlock ABI 3 or later with seccomp): candidate preprocessing, compilation,
CBMC, bounds search, formula export, solver and proof checking, replay, sampling, and scaffold
preprocessing. Only declared regular inputs are staged. The sandbox can read those files and the
installed system headers and toolchain. It receives a private writable temporary filesystem and no
host network or host write access. Only declared regular output names are copied back; the artifact
directory stays outside the sandbox.

Each job is a new `systemd-run --user` service. Its cgroup has an explicit memory ceiling and
`MemorySwapMax=0`; replay, sampling and compilation use 512 MiB, while model and certificate jobs
use `--memory-limit-mb` (4096 by default). The candidate payload gets 16 tasks under both sandbox
backends, with the trusted supervisors accounted for separately. One CPU and the non-extendible
wall deadline bound CPU consumed across all tasks, instead of applying a CPU allowance separately
to each child. All writable files, including captured output, share one tmpfs: 64 MiB for
preprocessing, compilation and execution, and a finite tmpfs as large as the requested memory
ceiling for model and certificate jobs. Standard output and standard error each have a 48 MiB
diagnostic cap, structured adapter results have an 8 MiB cap, and proof artifacts retain their
separate job-disk cap. Crossing any cap is an explicit `output_limit` or `artifact_limit`
non-result. Filling the writable filesystem, reaching its inode allowance, exhausting memory or
tasks, reaching CPU or wall time, and hitting the file-size ceiling are explicit `resource_limit`
non-results. A full filesystem and a file at the size ceiling are noticed when the job ends, by looking
at what it left: a program that removes its files first is not reported. Successful CBMC JSON logs are parsed and compacted as each stage finishes, so the gate
does not retain the raw logs of all three stages in memory.

The launcher verifies the cgroup memory, zero-swap and task settings, its one-CPU affinity and the
tmpfs size before starting the payload. Native readiness is one build-and-run probe covering the
selected compiler and sanitizers, target-specific preprocessing option, sandbox backend, user
service manager and kernel ceilings. x86 preprocessing uses `-m32` or `-m64`, AArch64 uses its
`-mabi` forms, and another target/model pair is either selected explicitly or refused. A
platform or runner that cannot pass it refuses native work with its reason; tests that need native
execution use the same answer to skip. A process killed at a resource limit cannot confirm a
witness. Landlock restricts the process inspection LeakSanitizer needs. A fatal leak-checker
diagnostic gives an unconfirmed `sandbox_error`; bubblewrap supports native leak replay.

Each job hashes the executable inside the service before it runs. Receipts therefore identify the
preprocessor, compiler, CBMC, solver, proof checker and generated replay/sample executable from the
same resolver and filesystem view that executed it. Suite resource summaries report
`peak_service_cgroup_memory_mb`, `service_cgroup_cpu_seconds`, `payload_wall_seconds` and
`gate_wall_seconds`; the names distinguish kernel measurements around the workload from grader
launch and publication time.

## Drafting a case

```bash
python3 t/native_scaffold.py SOURCE.c --function NAME --out CASE -I include/   # draft one case to edit
python3 t/native_scaffold.py SOURCE.c --scan --out NEW_DIR -I include/ --cbmc CBMC   # draft and check every function in the file
```

A draft gives each parameter an input from its type: a `char *` with no length beside it is a `string`, a pointer with a length after it is an `array`, an array parameter has the size it declares, and any other
pointer to a scalar is one element. Pointers side by side share the length after them, unless the length is named after one of them (`dst, src, dst_size`), or one is a `const char *` beside a writable pointer, which is then a string.
A pointer named as the end of the one before it makes one array (`s, se`). Every such guess is written into the case's `input_domain`, because **any of them can be wrong**. A
struct, a union or a pointer to one is an object the harness builds, zeroed and then filled member by member from scalar inputs: a pointer member takes the length member beside it, a struct pointer
member is one more object and one inside that is NULL, a union is filled through its first member, and a pointer to a pointer is one slot. A
function taking a function pointer, variable arguments or a type with no definition in the file is refused by name, and so is a definition whose shape the draft cannot read (the old
style `int f(a, b) int a; int b; {`, or a function returning a function pointer). The text is the file preprocessed, with project headers expanded
and system headers kept as includes, so a case needs no project header, but the tree does need its generated headers: pass a configured build's directories with `-I`. It holds the functions the target reaches in that file, and links the C library models it needs.

Staging preserves source-directory and `-I` order and keeps quote and angle lookup distinct. GCC
runs dependency discovery inside a confined job with the original roots mounted read-only. Only
the source and dependencies GCC reports are then copied into the preprocessing job. A symlinked
file or a path below an internal directory link is copied at its include spelling only when its
resolved regular target stays inside an explicit staged root. An include that could land on a
broken or escaping link is refused by name, so a skipped project header cannot silently expose a
same-named system header: every include directive GCC reaches is looked up beside its file and in
every `-I` directory. Links no include can land on, such as the helper scripts `automake --add-missing`
links into a tree, do not stop a scan. Discovery's output is the unit's text as the tree gives it, and the
preprocessing job refuses the unit, naming the first line, unless the staged files give the same text to the
character. So a header that is only asked about with `__has_include`, which is not staged, stops a unit whose
text depends on the answer. The two jobs run GCC with the same options and spellings, and a staged copy keeps
its file's time, which `__TIMESTAMP__` and `#pragma once` go by.
GCC, rather than a directive parser, decides comment extent, preprocessing whitespace, computed
header names and quote or angle search.

A draft only checks safety: it knows nothing of what the function is for, so its one assertion is that it ran. Add real assertions to make a case of it.

A scan runs the drafted code natively on arbitrary values. It refuses functions that call the
operating system by name. `--allow-system` drafts one such case for inspection. Replay and sampling
also confine every binary as described below.

A scan lists a **candidate** when a witness is confirmed natively as `memory_error` or `undefined_behavior`, or when the native sampler gets a sanitizer report other than an abort. The project's own `assert` firing is counted in `project_asserts` and not listed, since it is more likely the contract than a defect, so a defect behind an assert is missed.
A row whose receipt says `complete` and whose same unit fails natively has the verdict `disagreement`, which counts as none: the row keeps the receipt's word in `checker_verdict` and the sampler's result in `sample`, and `disagreements` names the function.
What contradicts a `complete`: a failed assertion, a sanitizer report, a run that does not end in its time, and a program that ends inside a draw, unless the case allows that stop. What does not, because the unit was only not sampled: it did not compile, a stub was reached, no draw reached the end,
memory or output ran out, or the closing line is missing after status 0. When only the long draft fails, the short one is sampled too (`sample_short`), and `complete` stays if that is clean: the failure lies past the bound the receipt states. `native_fixture_check.py --sample` follows the same rule, and so does the domain gate, which holds nothing on a disagreement.
A failure whose trace has no input the replay can carry, such as a `long double`, is neither confirmed nor ruled out: it is named in `not_replayed`.
The gate checks strings and arrays of at most `--max-length`; the sampler runs a second draft of the same function with up to `--sample-length` (200). An error in the sampler is the result of that one function (`sampler_error`).

Plain `char` is signed, as it is on x86. Code for a machine where it is unsigned, such as Arm, is checked as x86 would read it, and an index by a plain `char` can fail here and not there.

**A candidate is not a bug.** The harness knows nothing of what a caller promises, so `strcpy` looks broken to it whenever it draws a destination shorter than the source. A candidate's `doubt` says when a failure can be explained by what the draft guessed, or by state it did not set up: that is the first thing to look at, and it does not remove the row.
Read the function and its callers. Read the project's own contract, then **assume it in the harness and run the gate and the sampler again**: a reading can be wrong, and this is what shows it. Search upstream. The next step for a real one is a
case with real assertions, and the suite. In [the measurement](PREDICT-2026-11-05-native-scaffold.md), 6 of 15 candidates read as real, nearly all in one integer math file, and one first read as a false alarm was overturned this way.

## The controls and the verdicts

`--suite` runs these in order. All have to give the expected verdict:

1. `original`: `counterexample`, with a witness confirmed by the native replay;
2. `fixed`: `complete`;
3. `vacuous`, which adds a contradictory assumption: `vacuous`;
4. when `loops` is above 0, `fixed` at `under_unwind`: `incomplete` or `vacuous`.

| verdict | meaning |
|---|---|
| `complete` | every inventoried property succeeded, every required unwinding check passed, and every assumption and the end of the harness can be reached. No execution in the domain stopped or hung on the way, unless the case allows that stop by name |
| `counterexample` | a property fails on a concrete trace. Read it with the replay: `assertion_failed`, `undefined_behavior`, `memory_error` and `stopped_early` confirm it, and `not_reproduced` means the model and the real code disagree. Find out why |
| `vacuous` | an assumption, or the end of the harness, cannot be reached |
| `incomplete` | a bound is too short for a loop or for recursion, or a callee has no body so nothing past the call is modelled. This is a limit of the model, not a defect |
| `uncertified` | asked for a certificate, and it could not be had or did not check. See below. `refuted` in the receipt means the tools disagree, and is a finding |
| `out_of_memory` | the model passed `--memory-limit-mb` (default 4096, enforced on Linux). Reduce the input domain or the bounds |
| `timeout`, `output_limit`, `artifact_limit`, `resource_limit`, `tool_error`, `absent`, `unsupported`, `input_error` | no result, with the reason beside it |

## Checking a `complete` verdict without trusting the solver

A counterexample has a check that does not trust the solver: it is replayed natively. A certificate
gives `complete` one too. The formula is exported, CaDiCaL writes an LRAT proof that it has no
solution, and `lrat-check`, a small separate program, checks that proof.

```bash
bash t/build_certify_tools.sh TOOLS   # pinned commits of both, verified after the checkout
python3 t/native_case.py CASE --suite --cbmc CBMC --cadical TOOLS/cadical --lrat-check TOOLS/lrat-check --out NEW_DIR
```

| `certificate.status` | meaning | verdict |
|---|---|---|
| `verified` | the checker printed exactly `c VERIFIED` and exited 0. The receipt holds the hashes of the formula and the proof, and the files are dropped unless `--keep-proof` is given | `complete` |
| `no_formula` | CBMC's simplification decided every property and wrote `p cnf 0 0`, so no solver was asked anything | `complete` |
| `refuted` | the exported formula has a solution, after CBMC said every property holds. The tools disagree | `uncertified` |
| `not_verified`, `solver_failed`, `export_failed`, `timeout`, `absent` | no certificate | `uncertified` |

What this does not do: it does not check CBMC's translation of C to the formula, where a wrong result is more
likely to come from, and it does not replace the coverage stage. A contradictory assumption gives a formula with no
solution and a proof that checks, so a certificate is only asked for after coverage has passed. It is not a
proof in any of the seven kernels. The checker reads text proofs, and a proof can run to gigabytes.

## Executions that stop or hang

Left alone, CBMC lets some executions leave the model with no property:
`abort`, `exit`, `_Exit`, `pthread_exit` and `thrd_exit` are modelled as `__CPROVER_assume(0)`,
`__builtin_unreachable` is ignored, and `while (c) ;` becomes an assumption, with one printed warning. An assertion
after them then holds on the inputs that never reach it. So the gate passes `--no-self-loops-to-assumptions`, and
makes each of those a failing property named `native.stop.NAME`. A stop gives `counterexample`, with
the witness replayed natively, and a loop that never ends gives `incomplete`.

Where stopping is the function's contract, such as a command line tool's `exit(1)` on bad input, say so:

```json
{"allowed_stops": ["exit"]}
```

That stop then ends the execution as CBMC models it, with no property, and the receipt names it. Say in
`limitations` that nothing past it is examined. Or narrow the domain with an assumption, so that the
input does not reach the stop. A stop the trusted prelude defines is modelled as written; the extracted
text may not define one. These stops are in `STOP_FUNCTIONS` and `STOP_BUILTINS`; other library
models may still narrow what they return, and any assumptions they hold are listed in the receipt under
`library_assumption_goals`.

## What the default checks do not flag

Measured on CBMC 6.11.0 with the gate's check list, each as one statement in a harness.

| not flagged | flagged |
|---|---|
| reading an uninitialized variable or heap object: the model lets it hold any value, so what follows is checked for every value, but the read itself is not reported | use after free, double free, a pointer to a dead local |
| pointer arithmetic out of range, such as `b + a` or `NULL + 1`, until the pointer is used. `--pointer-overflow-check` is available in `checks` | overlapping `memcpy`, `memcpy` with a null pointer and a length of 0 |
| converting an out-of-range `double` to `int`, and a narrowing conversion. `--conversion-check` is available | signed overflow, a shift out of range or into the sign bit, `INT_MIN % -1`, division by zero |
| reading an object through a pointer of another type (strict aliasing) | out of bounds access, a null dereference |

## What costs time if you learn it by trial

- A definition is one whole item. A function range ends at its closing brace, and a declaration at its one semicolon
  outside braces. Helpers from other files go in the prelude unchanged, naming the file and lines, and are listed in
  `limitations`.
  - A function range holds only the function's declarator (with old-style parameter declarations after it) and its
    body. `int counter;` before it is refused.
  - The extractor permits a directive inside the selected item's braces, but candidate preprocessing accepts only
    the null directive, `#if`, `#ifdef`, `#ifndef`, `#elif`, `#elifdef`, `#elifndef`, `#else`, `#endif`, `#define`
    and `#undef`. Every other directive GCC accepts is refused from GCC's own output by candidate origin.
    Includes and checker-specific conditionals belong in the trusted prelude.
- More than 256 addressed objects, such as allocations in a long loop, stop CBMC with "too many
  addressed objects". Set `object_bits`: 10 gives 1024.
- `__CPROVER_assume` stands on its own line, in the harness only, and is counted. None in the
  prelude. Line directives are refused, because one could hide an assumption from the count.
- `ILP32`: if the machine has no 32-bit C library headers, include nothing and write
  `typedef __UINT8_TYPE__ uint8_t; typedef __SIZE_TYPE__ size_t;` and so on.
- `malloc`, `free`, `memcpy`, `memset`, `strlen` and `memcmp` are modelled by CBMC, and the assumptions
  inside its own models are recorded apart from yours (`library_assumption_goals`). For the rest, see
  the next section before writing a stand-in.
- Two more kinds of coverage goal are CBMC's and not yours. The receipt lists them apart, out of the count of your
  assumptions and out of the vacuity test. Any other goal counts as yours, so one the gate cannot place still ends
  in `tool_error`.
  - `function_pointer_assumption_goals`: at a call through a function pointer, CBMC ends the branch where the
    pointer holds none of its possible targets with `ASSUME false`, beside a property "dereferenced function
    pointer must be one of [...]" (or "must be f" when f is the only one). That branch must not be taken; if it
    can be, the property fails.
  - `coverage_goals_that_are_not_assumptions`: when CBMC expands `memcpy` in place, its preconditions ("memcpy
    source region readable" and so on) are coverage goals too. A goal is listed here only when it is neither side
    of an assumption and is also one of the inventoried properties, which the checking stage decides.
- Write checks over an array as one statement per index rather than a loop, so that the harness
  adds no loop of its own to the model.
- Recursion and large switch statements: give each call a concrete selector, otherwise CBMC
  explores every branch at every depth.

## C library functions

```json
{"models": ["string", "stdlib", "ctype"]}
```

| model | gives you | why |
|---|---|---|
| `string` | `strnlen`, `strspn`, `strcspn`, `strpbrk`, `strstr`, `memchr`, `memrchr`, `strchrnul`, `strsep`, `strtok`, `strtok_r`, `strndup` | CBMC 6.11.0 has none of these |
| `stdlib` | `strtol`, `strtoul`, `strtoll`, `strtoull`, `atoi`, `atol`, `atoll` | CBMC has no `strtoul`, `strtoll`, `strtoull` or `atoll`, and **its `strtol` is wrong on many inputs**: in base 2 it reads `12` as 4, not 1, it moves the end pointer past a lone sign, and it leaves it unset on overflow. Use this whenever the code calls `strtol` |
| `ctype` | the tables glibc's `<ctype.h>` macros read | CBMC models `isdigit` as a function, but glibc's header makes it a macro over `__ctype_b_loc`, which it has no model of |
| `ctype_strict` | the same, for C11 7.4's range | a negative `char` passed to `isdigit` is undefined behaviour that glibc tolerates. This fails a property on it, and the witness is `not_reproduced` on glibc, by design |

Use `--solver cadical` with these. Each is general, where a stand-in covers only what its case needs, so the model is larger: on flac, `fixed` took 962 s under
MiniSat against 161 s with its own stand-ins, and 17 s under CaDiCaL against 9 s.

Each is plain C, read one byte at a time, so a read past the end of an object fails a property. `native_models/cross_check.py`
compares them with the C library over a stated domain: return value, end pointer, `errno`, and the bytes left behind. The
measurement is in `PREDICT-2026-11-05-native-models.md`. The native replay still calls the real C library, so
where a model and the library differ, the witness reads `not_reproduced` and says so.

CBMC has no usable `snprintf` or `sscanf`, and reading `va_arg` in a stand-in fails. If the code calls one of those, put a stand-in in
the prelude inside `#ifdef __CPROVER__`, so the native replay uses the real C library, and make it refuse what it does
not cover. State it in `limitations`, and add a `cross_check.py` that compares it with the C library over every argument it can get,
and runs the harness natively over the input domain or a stated large sample of it.

## Callees in other files

```json
{"linked": [{"file": "linked_0.c", "sha256": "...", "path": "lib/curlx/strparse.c"}]}
```

A function the target calls that another file of the project defines has no body in the case, and CBMC says `no body for callee`: the
verdict is `incomplete`. A linked file is that other file's own closure of the callee, with its static helpers, globals and types, written
with system headers as includes. It is a translation unit of its own: statics do not meet the case's names. It is pinned by hash like a
source and staged into the job that prepares the unit, where GCC preprocesses it once for the checker and once for the sanitizers. CBMC reads
that checker output (`linked_N.i`) after `unit.i` in every stage (inventory, coverage, checking, the bounds search, the certificate's formula
export), and the replay and the sampler are linked with the native output (`linked_N.native.i`) under the same sanitizer flags. The receipt
records the file under `linked` and the hashes of both outputs under `scope.linked_preprocessed`. A case with no `linked` field runs every
command it always ran.

**A linked file is held to the rules of the extracted text**: the same directives, builtins, attributes and types, both outputs the same, no
name of the gate's, the checker's or the wrappers', and no name, of a function or an object, that the unit or another linked file defines too, and
no call to a function that another file has only an inline body of. GCC has to compile it. Lines 1 to `prelude_end`,
0 when unset, are its trusted part, as a case's prelude is: includes, types and declarations. That part may not define a function, use an
`asm` label, name anything of the gate's, or carry an attribute or pragma that gives a symbol another name or a time to run. A file that breaks a
rule makes the case an `input_error`, with the file and the reason.

`native_scaffold.py --project-root DIR` finds and writes linked files: to a depth of 2, at most 6
files, and the row of a scan names what it linked, what it left out and why (a text the gate refuses, a file that does not compile, a name defined twice, a
data symbol defined elsewhere, a call into the operating system), and what stays undefined. The trial compile and link run in confined jobs, and nothing they build is run.

A callee that stays undefined natively gets a stub, so that the program links and every path that does not reach one still runs. The names
come from the linker's own `undefined reference` lines. A stub calls the wrapper, which prints `native: no body: NAME` after the run's marker. The replay then ends with exit code 87: the witness is
`no_body`, not confirmed and not a finding. The sampler ends only that draw, counts it (`no_body_draws`) and goes on; its status is
`reached_no_body` when nothing else failed. An undefined data symbol is not stubbed, since its type and value are unknown: the link fails as it did, and the
replay says `undefined_data`. The gate does not change: a callee with no body is still `incomplete`, and a linked file only adds real code.

The gate calls a callee with no body `incomplete` before any replay runs, so the replay's `no_body` status is a safeguard that a gated case does not
reach. In a scan the sampler's `reached_no_body` is the status that shows. The names the linker reports are read from GNU ld's
`undefined reference to`, and from `undefined symbol:` as lld and mold word it.

## What makes a case worth anything

- The reference in the harness comes from something other than the code under check: the format
  specification, the project's own documentation, the C standard or a second implementation. Say
  which, with a URL. A harness that repeats the fixed code proves nothing.
- A property fails on the original because of the defect, and the witness is confirmed natively.
- Add properties that pin the neighbouring contract when they are cheap: no write past the given
  size, unchanged results for inputs the fix must not touch.
- Never weaken a check to get a verdict. If the gate cannot express the property, or the fixed code
  fails a property, stop and report it. A real remaining defect is a finding.

Run the tools as an unprivileged user. Test drivers that "save the old file" before writing to a
path they were given have replaced `/dev/null` with a regular file when run as root.
