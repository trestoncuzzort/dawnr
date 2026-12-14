# Asking a model again about a reply the parser refused; registered before it is run

Registered 2026-12-14 09:05Z, before `--ask-again` has been run against any model.

## What is measured

`dawnr verify FILE.rs` (t/verify_rs.py) asks a model for `t` programs and drops every reply its parser or its
well-formed check refuses. In the run of Qwen4-35B-A3B over 161 Rust functions
(`t/PREDICT-2026-12-12-rust-verify-posing.md`, "Result of the open model's run") those two checks made 808 of the
1,321 refusals, more than every later check together, and a reply they refuse is never run against an example.

With `--ask-again N` (t/verify_py.py, t/ask_again.py), a function for which both routes have shown nothing gets one
more step. Each reply the parser or the well-formed check refused is handed back to the model: the question it
answered, its own reply, and what the check said of it (the parser's message with the line it is about, or the
rules the task breaks, or that a specification it was given was changed). The corrected reply goes through every
check a first reply goes through. A reply is asked about at most N times, and only for as long as the parser or the
well-formed check is what refuses it: the model is never told what an example, the function or a prover said. A
reply that came twice in answer to one question is asked about once. The words handed back are the checks' own;
nothing is written for a kind of mistake. The rule that the mending loop sees only the checker of form is the
translate stage's in Microsoft's neuro-formal-verification (arXiv:2608.21516), and handing an attempt back with the
checker's message is SAFE's repair step (arXiv:2410.15756).

The step comes last, so whatever is shown without it is shown the same with it, and one run holds both counts.
Each record marks what came of asking, `python3 t/verify_rs_tally.py RUN` prints the two counts side by side with
what came of each question, and `--without-asking-again` counts the run as it would stand without the step.

**The run.** The 161 functions, the writer, the server and the two machines of the run reported under "Result of
the open model's run" (the functions are `release/evidence/verify-rs-run-2026-12-14-qwen4/functions.txt`), with
three differences.

- `--ask-again 2`.
- A function gets 120 minutes, not 60. The step adds questions and prover calls after the routes have ended, and a
  function stopped at its limit leaves no record, so its count without the step would be lost with it.
- The code is the head of the branch when the run starts, named with the result. Since `f54008d3`, the code of the
  first run, the sandbox the Rust runs in was made harder (`d5a8f1d9`, `17f2aa22`). `python3 t/verify_rs_census.py`
  over the collection, run again today with the code of this commit, gives each of the 731 functions the outcome it
  had (306 posed, the table of `t/PREDICT-2026-12-12-rust-verify-posing.md`) and poses all of the 161.

From the repository's root on the provers' machine, with `~/qwen4-again/functions.txt` a copy of those 161 lines:

```bash
mkdir -p ~/qwen4-again/out && T_MIN_KERNELS=7 xargs -P 4 -L 1 sh -c 'n=$(echo "$0" | tr / _)__$1; timeout 7200 python3 t/verify_rs.py --student 127.0.0.1:8000 --student-name qwen4 --reference --ask-again 2 --jobs 4 --file "$HOME/corpora/thealgorithms/src/$0" --fn "$1" --json "$HOME/qwen4-again/out/$n.json" > "$HOME/qwen4-again/out/$n.txt" 2>&1; echo "$0 $1 $?" >> "$HOME/qwen4-again/exits.txt"' < ~/qwen4-again/functions.txt
```

Before it, the same command is run on three functions the census posed that are not among the 161, because they
have no doc comment (`ciphers/xor.rs` `xor`, `conversions/decimal_to_binary.rs` `decimal_to_binary`,
`math/armstrong_number.rs` `is_armstrong_number`), to see that the step runs against a model at all: once with
Command A through the proxy of the second writer's run, and once with the run's own writer when its server is up.
Nothing from them is counted. A fault they show is fixed before the run and named here in a dated note.

## What was known before

From the first run's records, by `python3 t/verify_rs_tally.py release/evidence/verify-rs-run-2026-12-14-qwen4`.
The 147 functions that showed no twin are the ones a step that asks again would ask about.

| first replies of the functions with no `MATCH` | asked | no task | refused by the parser | refused by the well-formed check | past both | of these, refused by an example | of the others for the same function, past both |
|---|---:|---:|---:|---:|---:|---:|---:|
| whole answers | 735 | 1 | 367 | 128 | 239 | 137 | 21.0% |
| specifications | 441 | 0 | 225 | 0 | 216 | 132 | 34.2% |
| bodies | 138 | 0 | 31 | 28 | 79 | 18 | 28.5% |

So there are 779 replies to ask about, 5.3 a function: 495 whole answers, 225 specifications and 59 bodies (fewer
where one came twice). The last column is the nearest thing these records hold to asking afresh: for each refused
reply, the share of the other first replies of its kind for the same function that got past both checks. It is
far below the plain share (239 of 735 whole answers, 33%), because refusals gather in the functions the model
writes worst.

A whole answer or a body that gets past both checks has the examples, the specification check, the comparison
with the function and the provers still before it. Of the 239 first whole answers that got that far in these 147
functions, 137 (57%) failed an example, and none was shown.

## Predictions

A correction *gets past both checks* when the parser and the well-formed check take it (for a specification, which
has no body yet, the parser). In the tally's table of what came of each question those are the columns `taken`,
`already tried` and `the examples`, and the tally prints their share for the first correction and for any try,
beside the share of other first replies.

- **P1, the checks' words mend a reply more often than another reply would.** For whole answers, the share of
  first corrections that get past both checks is above the share of the other first whole answers for the same
  function that did, both counted from this run. Point guess 30% against about 21%. For specifications the guess
  is 45% against about 34% and for bodies 40% against about 28%; these two are read the same way and carry no bar
  of their own, with 225 and 59 replies expected against 495. A first-correction share for whole answers at or
  below the other share proves it wrong.
- **P2, the second try adds less than the first.** Of the replies whose correction gets past both checks, at least
  60% get there on the first try (point guess 70%), all three kinds together. Fewer than 60% proves it wrong.
- **P3, twins.** With the step, at least 1 and at most 8 more functions end in `MATCH` than without it in the same
  run (point guess 2). The functions asked about are the ones that showed nothing to as many as 17 replies, so a
  corrected reply is one more candidate for a function that has refused several. No function more, or more than 8,
  proves it wrong.
- **P4, where the corrected programs stop.** Of the whole answers whose correction gets past both checks, at least
  half are refused by an example (point guess 65%; 57% of first whole answers were). Fewer than half proves it
  wrong.
- **P5, nothing breaks, and the count without the step repeats.** Each of the 161 ends in `MATCH` or `NO MATCH
  SHOWN` (exit 0 or 1): no traceback, no function stopped at its limit, no refusal before the model is asked.
  Counted without the step, the run shows between 11 and 17 twins, at least 9 of them among the first run's 14.
  The server does not promise the same reply twice (speculative decoding, four questions at a time), so the two
  runs are not expected to agree reply for reply. Any other end, or a count without the step outside 11 to 17,
  counts against it and is read by hand before anything else is.

The step is expected to ask about 1,300 questions, close to as many again as the routes' 1,418, and the run to
take about two hours: at the two clouds' listed prices about 7 USD for the card machine and 2.50 USD for the
provers' machine, an estimate and not a bill.

What each outcome changes:

- P3 with no function gained: the option stays in the command, off, and `docs/COMMANDS.md` says it was measured on
  this collection with this writer and gained nothing. Stage 2 does not build on it.
- P3 holds: the option stays off by default, because it asks about as much again as the routes do.
  `docs/COMMANDS.md` gives the gain and what a gained twin cost in questions, beside the routes' own 101 questions
  a twin (1,418 for 14). Each gained twin is read by hand, as the 14 were.
- P3 above 8: every gained twin is read by hand for a specification that says too little before the number is
  claimed, and whether the step should be on by default is decided after that reading.
- P1 fails: the checks' words did no more than another reply would have. What the step gained is then credited to
  asking more, not to the words, and a step that only samples again is the cheaper one to measure next.
- P2 fails: a third try is measured before the limit is settled. If the first try brings at least 90%, one try is
  the limit the docs recommend.
- P4 holds: the parser is the first check a weak program meets, not the reason it is weak, and stage 2 works on
  what the model writes, not on getting it past the parser. P4 fails: the two checks of form were keeping good
  programs out, and decoding under the language's grammar (t/t.gbnf) is the next thing measured for this route.
- P5 fails: each break is fixed and its function run again before anything is claimed. A count without the step
  outside 11 to 17 means the two runs are not one setup, and the cause is found before the result is read.

## Limits

- There is no arm that asks again without the checks' words. The share of other first replies stands in for it and
  is not the same thing: of those replies the first whole answer, the first specification and the first body for
  each specification were written at temperature 0 and the others sampled at 0.7, while a correction is written at
  temperature 0 with the refused reply in front of the model.
- The step was designed after the first run's refusals on these same 161 functions were read: which checks refuse
  most, and what the parser says most often. The functions are not unseen. What is fixed against tuning is that the
  words handed back are the checks' own, with nothing written for any kind of mistake, and that the code is a
  commit made before the run.
- 145 of the first run's 1,418 replies stopped at the 1,024-token limit, and a correction has the same limit. A
  reply cut short is asked about like any other and is not expected to be mended.
- One writer, one collection, one run.
- Not measured: whether a shown twin is what the doc comment means. The check compares with the code, not with the
  words.
