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

## Result, 2026-12-14 12:15Z

Run from commit `2a7d07b5`, from 09:31Z to 11:40Z on 2026-12-14: 129 minutes for the 161 functions, on the provers'
machine of the first run and a card machine made as the first run's was (the same kind, image and server command).
The records are in `release/evidence/verify-rs-run-2026-12-14-qwen4-ask-again`, and the counts below are
`python3 t/verify_rs_tally.py` over them, by the two commands in that folder's README.

The two tries before it, on the three functions outside the 161, showed no fault: with each writer every function
ended `NO MATCH SHOWN` with no traceback, and each record lists as many questions as it says were asked again.
Nothing from them is counted.

| | `MATCH` | `NO MATCH SHOWN` |
|---|---:|---:|
| without asking again | 10 | 151 |
| with asking again | 14 | 147 |

- **P5: wrong.** Nothing broke: every function ended in `MATCH` or `NO MATCH SHOWN` (exit 0 or 1), no output holds a
  traceback, none was stopped at 120 minutes, and none was refused before the model was asked: the record of each of
  the 161 counts the five whole answers it asked for. The count is what fails. Without the step the run shows 10
  twins, where 11 to 17 were predicted, and 8 of them are among the first run's 14, where at least 9 were. The cause
  was looked for before the rest was read, and is the next section.
- **P1: right.** 169 of the 485 first corrections of a whole answer got past both checks (34.8%), against 24.1% of
  the other first whole answers for the same function; the guess was 30% against about 21%. For specifications it
  is 106 of 207 (51.2%) against 38.1%, and for bodies 29 of 93 (31.2%) against 24.5%.
- **P2: right.** Of the 432 replies whose correction got past both checks, 304 got there on the first try (70.4%);
  the bar was 60% and the guess 70%.
- **P3: right.** 4 more functions end in `MATCH` with the step than without it; the bar was 1 to 8 and the guess 2.
  What the 4 are worth is read under "The twins, read by hand": two of them are functions the first run showed a
  twin for without the step.
- **P4: right.** 147 of the 254 whole answers whose correction got past both checks were refused by an example
  (57.9%); the bar was half and the guess 65%. Of the first whole answers that got that far in this run, 150 of 264
  were.

| first replies of the functions with no `MATCH`, before anything was asked again | asked | no task | refused by the parser | refused by the well-formed check | past both | of these, refused by an example | of the others for the same function, past both |
|---|---:|---:|---:|---:|---:|---:|---:|
| whole answers | 755 | 1 | 374 | 116 | 264 | 150 | 24.1% |
| specifications | 453 | 0 | 215 | 0 | 238 | 136 | 38.1% |
| bodies | 153 | 0 | 41 | 25 | 87 | 21 | 24.5% |

| replies there were to ask about | whole answers | specifications | bodies | all |
|---|---:|---:|---:|---:|
| refused by the parser | 372 | 207 | 59 | 638 |
| refused by the well-formed check | 113 | 0 | 34 | 147 |

| what came of each question | questions | taken | already tried | the parser | the well-formed check | the examples | no task | the same task | other |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| whole answers, try 1 | 485 | 76 | 0 | 151 | 124 | 93 | 0 | 41 | 0 |
| whole answers, try 2 | 275 | 31 | 0 | 69 | 58 | 54 | 0 | 63 | 0 |
| specifications, try 1 | 207 | 106 | 0 | 83 | 0 | 0 | 0 | 18 | 0 |
| specifications, try 2 | 83 | 37 | 0 | 34 | 0 | 0 | 0 | 12 | 0 |
| bodies, try 1 | 93 | 21 | 0 | 20 | 18 | 8 | 0 | 26 | 0 |
| bodies, try 2 | 38 | 3 | 0 | 4 | 17 | 3 | 0 | 11 | 0 |
| all | 1181 | 274 | 0 | 361 | 217 | 158 | 0 | 171 | 0 |

| past the parser and the well-formed check | whole answers | specifications | bodies |
|---|---:|---:|---:|
| the first correction | 169 of 485 (34.8%) | 106 of 207 (51.2%) | 29 of 93 (31.2%) |
| a correction at any try | 254 of 485 (52.4%) | 143 of 207 (69.1%) | 35 of 93 (37.6%) |
| another first reply for the same function | 24.1% | 38.1% | 24.5% |

The step asked 1,181 questions about those 785 replies, in 145 of the 151 functions that had shown nothing, and 64
first bodies for specifications it mended: 1,245 questions on top of the routes' 1,419, where about 1,300 were
expected. 171 of the 1,181 replies were the same task again. The server's own counters show every question of the
run answered: 2,706 requests, the run's 2,664 and the 42 of the try with this writer before it, none failed. 302 of
the 2,706 replies stopped at the 1,024-token limit, and a reply took 1.8 seconds on average.

The card machine ran for 143 minutes and the provers' machine for 139 at the size of the first run. At the two
clouds' listed prices that is about 5.90 USD and 1.90 USD: an estimate, not a bill. About 7 and 2.50 were expected.

## Why the count without the step did not repeat

The first run is the nearest thing there is to this run without the step: the same 161 functions, writer, server
command and provers' machine, with the code of `f54008d3`.
Counted without the step and read beside it (the second command of the README), this run's routes stopped further
along on 27 functions, less far on 27 and at the same stage on 107. 8 functions have a twin in both runs, 6 in the
first only (`bit_count`, `base16_encode`, `factors`, `heapify`, `initialize_z_array_from_previous_match`,
`match_pattern`) and 2 in this one only (`has_subset_with_sum`, `infix_to_postfix`).

What was asked is the same. The questions are built by the same code with the same temperatures and seeds: `git
diff f54008d3 2a7d07b5` is empty for `t/spec_experiment.py`, `t/spec_first_rows.py` and `t/python_beside.py`, and
the calls in `t/verify_py.py` kept theirs. Each function's record lists the same examples in both runs.

What the model answered is not. The first whole answer is asked for at temperature 0 with one seed, so it is one
request in both runs. Of the 161, 48 ended the same way in both. For 101 the two replies differ for certain: one run
refused its reply at or before the examples, which the reply alone settles, and the other ended it at another stage
or refused it there for another reason. The other 12 ended differently only after the examples. P5 said the server
"does not promise the same reply twice" and then set its bars as if most replies would repeat. At least 101 of 161
replies to one request at temperature 0 did not, and every later question of a function is built on its earlier
replies.

Whether the provers also judged one program differently in the two runs cannot be read from the records: a record
keeps the program of a twin only, not of a candidate that was refused. Nor do the records show whether what else
differs between the two runs moved an outcome past the examples: between them the sandbox was made harder, as
registered above, `t/verify_py.py` gained the step, and the card machine was made anew. The longer limit moved
none: no function reached its limit in either run (`exits.txt` in both folders).

So a count of twins from one run of this server is one draw: two runs that asked the same questions gave 14 and 10,
with 8 in common. The first run's 14 is not this run's count without the step. The comparison that holds is the one
inside this run, because the step comes last: the 10 and the 14 share every reply and every prover call up to the
point where it starts. P1 to P4 are counted inside this run and do not lean on the first.

## The twins, read by hand

| a twin only with asking again | came of | provers that proved it | same as the function on |
|---|---|---:|---:|
| `bit_manipulation/hamming_distance.rs` `bit_count` | whole answer 4, asked again once | 7 | 48 |
| `ciphers/base16.rs` `base16_encode` | whole answer 4, asked again twice | 4 | 161 |
| `searching/linear_search.rs` `linear_search` | whole answer 1, asked again twice | 5 | 374 |
| `string/isomorphism.rs` `is_isomorphic` | specification 1, asked again once, and its first body | 3 | 206 |

- `bit_count`: the answer is `popcount(value)` for a value below 2^64, with `popcount` defined by halving. The body
  is a loop, proved against that definition by all seven provers. The first run's twin for this function had one
  recursion as specification and as body.
- `base16_encode`: the length of the text, and each pair of characters through a table of the sixteen digits.
  Nothing is left open. Four provers proved it; Frama-C and Rocq ran out of time and Lean did not prove it.
- `linear_search`: its specification says too little. With no index returned the item is not in the array, and with
  one returned the item is somewhere in it; it does not say that the index returned is where. The specification
  check counted that: it rejected 100 of the 160 answers it changed a little (62.5%) and 100 of the 105 it took from
  other inputs (95.2%), and every one of both kinds for the other three twins of this table. The record marks the
  specification weak (`weak` in the candidate's `agreement`); the command prints the two shares beside the twin, and
  the mark did not keep it from being shown. The program does return the first index, and answered as the function
  on 374 inputs.
- `is_isomorphic`: the specification is the whole definition (equal lengths, and characters equal in one text
  exactly where they are equal in the other). The body is that same formula, so the proof shows little that the
  comparison with the Rust does not.

Three of the four came of whole answers the well-formed check had refused, and one of a specification the parser
had refused (each record's `asked again` lists the chain). The well-formed check had refused 147 of the 785 replies
asked about. Two of the four were taken on the second try. This was seen after the run; no prediction was made on
it, and four twins are few to read it from.

Reading the other ten found one that is not its function. `infix_to_postfix`, shown by the answers route and so in
both counts, is a program that returns its text unchanged, proved by three provers. That is what the function does
on letters and digits, and it was held to nothing else. It has no example of its own, so its six were taken from
the function itself, on texts of letters and digits, and none of the inputs it answered in the comparison or in the
specification check holds an operator or a bracket (the record lists them under `probes` and `specification
calls`). 221 more drawn inputs were set aside because it returns an error on them. On `a+b` the function answers
`ab+`. The command printed `MATCH` with "matched it on 11 compared inputs" beside it. The first run stopped this
function at the provers.

What the step's 4 are worth beside asking afresh is not settled by this run. P1 holds for the two checks of form: a
correction gets past them more often than another first reply does. Past them, the routes alone showed 16 functions
over the two runs (14 and 10, 8 shared): a second run of the routes added 2 functions to the first run's 14, and
the first run added 6 to this run's 10, each for about 1,420 questions. The step added 4 for 1,245. Two of its 4
are among the first run's 14, and `linear_search` and `is_isomorphic` are the only functions it showed that no
route showed in either run. This is the first limit registered above, met at the level of twins: there is no arm
that asks again without the checks' words.

A twin by the step cost 311 questions (1,245 for 4). A twin by the routes cost 142 in this run (1,419 for 10) and
101 in the first (1,418 for 14).

## What it changes

- P3 holds: `--ask-again` stays in the command, off unless it is asked for. `docs/COMMANDS.md` gives the 4, the 311
  questions a twin and the routes' 142 and 101, and says that two of the 4 had a twin in the first run without it.
- P1 holds as registered: a first correction got past the parser and the well-formed check more often than another
  first reply for the same function did. That is not yet credit to the checks' words. The other first replies only
  stand in for asking afresh (the first limit above), so this run does not separate the words from one more try, at
  the two checks or past them; an arm that only samples again, in the same run, would. For scale, the plain share
  of first whole answers past both checks in the functions with no twin is 264 of 755 (35.0%), as high as the
  corrections' 34.8%; the registered comparison is by function because refusals gather in the functions the model
  writes worst.
- P2 holds, so no third try is measured. The registered line on a first try that brings at least 90% stands under
  "P2 fails", where it could never apply (a failure is a share below 60%). Read as a case of its own it does not
  apply either: the first try brought 70.4%. The limit of 2 that was measured stands, and two of the 4 gained twins
  were taken on the second try.
- P4 holds: the parser is the first check a weak program meets, not the reason it is weak. Stage 2 works on what
  the model writes.
- P5: no function broke, so nothing is fixed or run again. The cause found for the count is that this server does
  not repeat its replies, while what was asked is the same. That is not a finding that nothing else differed: what
  the changed code and the new card machine did past the examples the records do not show. What changes is how the
  next measurement on this server is registered: a count of twins is compared inside one run, as P3 was, or each
  arm is run more than once, and no bar is set on how nearly a second run repeats a first.
- Outside the predictions: a `MATCH` held to no input that reaches the function's branches (`infix_to_postfix`).
  What a text parameter's inputs are drawn from is looked at before stage 2 counts twins again.

## Read again, 2026-12-14 12:37Z

A second reading counted every number above that the records can give, from the records and the tally's output, and
found each as written. The run's times, the server's counters, the tries before the run and the prices are not in
the records. Six sentences said more than the records hold, or less than they should. They were changed where they
stand, before anything of this result was published. What they said before:

- Of the 101 first whole answers: "the other ended it another way". In some of the 101 both runs refused the reply
  at one stage, for different reasons. The count does not change.
- "two runs with nothing changed gave 14 and 10". What was asked did not change; the code and the card machine did.
- Of `linear_search`: "it rejected 62.5% of changed answers, and every one for the other three", which did not say
  the other three of what and left out the second share and the record's mark.
- P1 under "What it changes": "the mending is credited to the checks' words as far as the parser and the well-formed
  check go". The first limit registered above does not allow that step.
- P2 under "What it changes" applied the registered line on 90% without saying that it stands under "P2 fails".
- P5 under "What it changes": "The two runs are one setup in everything but the model's replies".

Added by the same reading: which check had refused the replies the four gained twins came of, and that no function
reached its limit in either run.

Changed with it: `dawnr help verify` said "each reply the parser refused", and the step also asks about a reply the
well-formed check refused; the help names both. `docs/COMMANDS.md` now gives the second run's 10 beside the first
run's 14 where the route's count is given, and names the `MATCH` that is not its function.

## Followed up, 2026-12-14 23:30Z

Nothing above is changed. The comparison now also tries the texts and characters written in a function's file
(`78bb3f0e`, `43d3918c`). Held again with it, the twin of `infix_to_postfix` that the reading above found wrong is
refused at `x+y`, and the other twins this run showed agree again
(`t/PREDICT-2026-12-14-rust-text-inputs.md`, "Result"). The counts above stand as the run made them: they include
that twin.
