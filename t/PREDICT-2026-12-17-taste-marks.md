# Prediction: the taste filter on blind marks (2026-12-17, round 3)

Written before any finding of this test exists: no project of it has been fetched or scanned for it, and nothing below has been triaged or marked.

## Why this test

The fresh test of round 2 (`t/PREDICT-2026-12-17-taste-round2.md`) was stopped before it scored anything. Other people's pull requests could not give
enough findings, because dawnr's draft does not take a function with a struct parameter (amendment 2 there). Pull requests that are still open close too
slowly and are almost all useful.

What is left is the measure itself. Sadowski et al. (CACM 2018) count a finding as an "effective false positive" when developers "did not take positive
action after seeing the issue", and set the bar at under 10%
(https://6826.csail.mit.edu/2020/papers/google-analysis-cacm.pdf). So the label here is a person's answer to "would you act on it?", given for each
finding.

That answer is only worth something if it cannot lean towards the filter. So the test is blind, in the sense of blind analysis:
- Klein and Roodman 2005 (https://doi.org/10.1146/annurev.nucl.55.090704.151521): "If the value of the cut is chosen with the knowledge of how that
  value affects the final answer, then the measurement can be biased toward the expected (or desired) result."
- Sigweni and Shepperd 2015 (https://doi.org/10.1145/2745802.2745832) bring blind analysis to software engineering: the person who analyses does not
  know which result belongs to which treatment.
- Schulz and Grimes 2002 (https://doi.org/10.1016/S0140-6736(02)07816-9) keep the assessors of outcomes "unaware of the assigned intervention, so
  that they will not be influenced by that knowledge".

Here the decisions are fixed and sealed before any mark exists, and the person marks every finding, shown and held, shuffled together, with no decision on
the sheet.

## The findings

- **Projects:** the 24 C projects of the public corpus (`t/taste/corpus.jsonl`) with at least one merged pull request, each under 300 MB and not
  archived, leaving out the three projects scanned in the first test (json-c, libcoap, libuv).
  - They and their revisions (each default branch's head on 2026-12-17) are in `t/taste/marks-projects.json`. Its SHA-256 is
    `c470b6e7f9563519cb03639467e32baada4994799a5abb539108f42fc8924c47`.
  - Projects mostly in another language, over 300 MB or archived were left out by those three facts alone, as GitHub's API gave them.
- **Files:** `t/taste_marks.py pick --per-project 8 --seed taste-marks-1`.
  - It takes each project's C files that git tracks, leaving out those under test, example, fuzz or vendored folders (the lists in the script).
  - It orders them by a hash of the seed, the project and the path, and takes the first 8.
- **Scans:** `t/taste_marks.py scan`, in the sandbox, one project at a time per sandbox.
  - Prepare policy v2 of `t/taste_fresh.py` finds each file's flags.
  - The engine's whole-file scan (`native_scaffold.scan`) runs with the settings in `taste_fresh.SCAN_SETTINGS`.
  - Every candidate of every scanned file is one row (`t/taste_marks.py rows`).
- **Private:** the findings, the domain files, the triage reports, the sealed decisions, the sheet and the marks stay in a private folder, because they
  are about other people's code. Only counts and shares come out, each from `taste_marks.py counts` or `taste_marks.py score`.

## Domain files

They are written as in round 2. For each project a helper (Sonnet, high effort) writes one domain file, blind. The helper sees:
- the project's tree at the revision;
- the files and the names of the functions that have rows;
- the domain file format.

It never sees a finding's input or failure, the sheet, a mark or triage's output. Each fact needs a source in the project's own files.

## Runs

- **Run 4, the headline:** the round 2 filter with the blind domain files and the model, through `taste_fresh.py triage-all`.
  - The filter's decisions are those of `62b346ab`, where it was frozen. Later commits changed only the words of R8's reason and a comment (`7eb0b280`).
  - The model is `command-a-03-2025` through `t/recipes/cohere_proxy.py` with `--think 0`, with examples from `t/taste/corpus.jsonl`, as in rounds 1 and 2.
- **Run 5:** the same rows with the rules alone. Run 5 is not triaged again, because the checklist only ever reads a row that R4 shows. So it is run 4's
  decision before the checklist: show for every row R4 showed, and run 4's own decision for the rest (`taste_marks.py seal`).
- **Baselines:** show everything, and hold everything.

A row whose triage failed or could not be checked is run again once. If it fails again, the test stops, as in round 2.

## Sealing

`taste_marks.py seal` writes the decisions of runs 4 and 5 for every row to one file and prints its SHA-256. That digest is added to this file in
an amendment, and committed, before the sheet exists. `taste_marks.py score` refuses a decisions file with any other digest.

## Marks

- **One person marks, alone:** the person who uses dawnr and who sent the corpus's pull requests.
  - The question, word for word: "For each finding: would you act on it (send a fix or report it to the project)? Write yes, no or skip in
    marks.csv. Skip means you cannot tell."
  - yes is useful, no is not useful, and skip or an empty answer is left out and counted.
- **What the sheet holds:** `taste_marks.py sheet` gives each finding a card. A card has the project, the file, the function, a link to the
  code at the revision, the failure, the input and the sanitizer's line.
  - It holds nothing from triage, and the order is a hash of a seed and the row's id.
  - Claude, which ran the test and can read the sealed decisions, does not discuss any row with the person before every mark is in.

## Measures and the pass rule

These are round 2's measures and pass rule, with the same code (`taste_fresh.metrics`, `verdict_of`, `baselines`).

For each run:
- the share of shown findings (shown or unknown) that are not useful;
- sensitivity: useful rows shown / useful rows;
- specificity: not useful rows held / not useful rows.

Each share gets a Wilson 95% interval.

**The headline is run 4.** It passes when all three hold:
- fewer than 10% of shown findings are not useful;
- sensitivity is at least 0.5;
- specificity is at least 0.5.

**When there are too few rows.** With fewer than 8 useful or fewer than 8 not useful marked rows, the test is extended once:
- the next 8 files of each project in the same order (`pick --start 8 --per-project 8`) are scanned, triaged, sealed (a second digest) and marked the same way;
- the two sets are scored together.

If there are still too few, the verdict is "too few to tell".

## Predictions

Written before any finding exists. Each one is a range, so each can be checked.

- **P1, yield.**
  - Between 40% and 80% of the picked files preprocess.
  - Between 15% and 35% of their functions are drafted.
  - There are 20 to 60 rows in the first set.
- **P2, the marks.**
  - Between 10% and 40% of the marked rows are useful.
  - At most 30% of rows are skipped.
  - So the extension is more likely than not.
- **P3, run 4, the headline.**
  - It shows between 20% and 60% of the rows.
  - The unused share among shown is between 0.40 and 0.85.
  - Sensitivity is between 0.3 and 0.8, and specificity between 0.4 and 0.8.
  - So it fails. I give it about a 1 in 20 chance to pass.
  - Why: most raw findings of a whole-file scan are inputs that no caller sends. But a helper writing blind names a real sender for many parsing
    functions, and R4 then shows them.
- **P4, the model:** in run 4 the checklist holds at most 2 rows that run 5 shows.
- **P5, show everything:** the unused share among shown is between 0.60 and 0.90.

## Decision rule

- **If run 4 passes**, the target is reached on blind marks of fresh findings for the round 2 filter, at this sample. The docs say so, with the counts
  and the conditions: one marker, blind domain files written by a model helper, and the 24 projects.
- **If run 4 fails or is too few**, the docs say so.
- **Either way**, the marked rows are seen data from the moment they are scored. They may tune a later filter, which then needs findings no one has marked.

## Limits

- **One marker.** Agreement between markers cannot be measured. Sigweni and Shepperd ask for at least two people; here the sealed digest and the shuffled
  sheet stand in for the second person, and that is weaker.
- **The marker's taste is the target by design.** The filter exists to show what this person would act on.
- **The projects are ones the marker has sent fixes to.** That helps the marks and narrows the sample.
