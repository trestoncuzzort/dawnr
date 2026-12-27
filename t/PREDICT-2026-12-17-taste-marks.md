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

## Amendment 1: the seal (2026-12-17)

Written after triage and before the sheet existed. It gives no decision and no count of decisions: those are in the sealed file and come out with the score.

- **The digest.** `taste_marks.py seal` wrote set 1's decisions file, whose SHA-256 is
  `f2160ab01feca1a09b0486bbd58fc5d6424961ebb4ed03ff5a24117d8b76fcd0`. The file stays private, with the rows and the marks.
- **The code.**
  - fetch, pick, scan, rows and triage ran from a checkout pinned at `d1b498b1`.
  - seal ran from `13c80842`, and sheet and score run from it too. That commit adds the final review's checks to those three steps:
    - seal refuses a run that did not use the model or the domain files, a run that did not finish, and a run made at another commit;
    - each sealed row keeps its gate's outcome;
    - score can pool a second set.
  - The filter's decisions are those of `62b346ab`. Since then, triage.py changed once (`7eb0b280`), in the words of R8's reason only. taste_rules.py,
    taste_check.py, caller_count.py, domain_gate.py and domain_file.py have not changed.
- **The funnel**, from `taste_marks.py counts`:
  - 24 projects fetched and 192 files picked, 8 from each project.
  - 133 files preprocessed and were scanned, 59 did not preprocess, 0 were not reached, and 0 scans failed.
  - 2397 functions; the draft took 414 and refused 1983. 1382 of the refusals were for a pointer to a struct or union, and 280 for a struct or union
    passed by value.
  - 63 candidates, so 63 rows.
- **P1:**
  - 69% of the picked files preprocessed (predicted 40% to 80%): holds.
  - 17% of their functions were drafted (predicted 15% to 35%): holds.
  - 63 rows (predicted 20 to 60): misses, by 3.
- **Where the rows come from.** 51 of the 63 rows are from one project, meta/zstd. The prediction set no cap on rows per project, so none was added
  after the rows were seen. The intervals treat rows as independent, and rows from one project are not. The report will say so.
- **Domain files.** Two helpers (Sonnet, high effort) wrote one domain file for each of the 8 projects with rows, as the section above says. Each
  worked from a copy of the tree without the scan's and the build's folders, so it had the names of the functions to cover but no failure, input or
  decision. Each file passes `domain_file.load_domain`. The files stay private with the rows.
- **Triage.** Run 4 is the round 2 filter with the domain files and the checklist model (command-a-03-2025 through `t/recipes/cohere_proxy.py`,
  `--think 0`).
  - The 12 rows outside zstd were triaged first, while zstd's domain file was being written.
  - The other 51 rows were triaged in a second call with the same options. That call skipped the 12 already done.
  - triage-all reported 63 of 63 rows done and 0 failed.
- **Next.** The sheet is made after this commit, with the seed `taste-marks-1`.

## Amendment 2: the seal of set 2, prepared early (2026-12-18)

Set 2 is the extension that "When there are too few rows" describes. It was prepared while set 1 waited for its marks, because P2 says the extension is
more likely than not. No mark of set 1 existed when set 2 was sealed. The rule does not change:

- set 2 is marked and scored only if set 1 has fewer than 8 useful or fewer than 8 not useful marked rows;
- its sheet is made only then;
- if set 1 has enough, set 2 is not used for this test.

This amendment gives no decision and no count of decisions.

- **The digest.** Set 2's decisions file has the SHA-256 `96f4aa6d3d10c6be1a7ca9b66cac244cb41803693a77e125a9de18ca70b6b65d`.
- **The code and the options** are set 1's:
  - fetch, pick, scan, rows and triage ran from `d1b498b1`, and seal from the `taste_marks.py` of `13c80842`;
  - the pick was `--start 8 --per-project 8` with the same seed, and it shares no file with set 1.
- **The funnel**, from `taste_marks.py counts`:
  - 24 projects and 191 files picked: nanopb had 7 files left, every other project gave 8.
  - 136 files (71%) preprocessed and were scanned, 55 did not preprocess, 0 were not reached, and 0 scans failed.
  - 1723 functions; the draft took 365 (21%) and refused 1358.
  - 41 candidates, so 41 rows. They come from 6 projects, and 31 of them are from meta/zstd.
- **The scan was interrupted once**, after 87 files, when the session that ran it ended. `scan --resume` did the rest with the same code and options.
- **Domain files.** Two helpers (Sonnet, high effort) wrote one file for each of the 6 projects with rows, blind, as for set 1.
- **15 rows were triaged twice.** A list of rows was incomplete, so 15 of zstd's rows were first triaged without their domain file.
  - This was seen from the copy step's error, before any decision was looked at.
  - Those 15 reports were set aside, and the rows were triaged again with the file and the same options.
  - Every sealed row of both sets was then checked to have had a domain file.

## Amendment 3: the marker is a model (2026-12-20)

Written before any mark exists: set 1's marks file is empty and set 2 has no sheet. This amendment changes who marks, and so what the result can say.
Nothing else changes: the sealed files and their digests, the measures, the pass rule, the extension rule and predictions P2 to P5 stand as written.

- **What changed.** "Marks" above names one person as the marker: the one who uses dawnr and who sent the corpus's pull requests. On 2026-12-20 that
  person asked for the marks to be given for them ("mark them for me"). So the marks of this test are given by Claude, a language model, standing in
  for that person.
- **What the literature says of this.** It does not support it for this kind of label.
  - Ahmed, Devanbu, Treude and Pradel, "Can LLMs Replace Manual Annotation of Software Engineering Artifacts?" (https://arxiv.org/abs/2408.05534),
    compare model labels with people's on ten tasks. For labels of static analysis warnings their Table I gives a mean Krippendorff's alpha of 0.80
    between two people, 0.15 between a person and a model, and 0.12 between models. They conclude: "These findings suggest that LLMs cannot safely
    substitute for human ratings in this task." Where models do agree with each other, their advice is to replace one human rating per sample, not
    all of them.
  - Calderon, Reichart and Dror, "The Alternative Annotator Test for LLM-as-a-Judge" (https://arxiv.org/abs/2501.10970), give a test that
    justifies replacing annotators with a model. It compares the model with at least three human annotators on 50 to 100 items. This test has no human
    mark at all, so that check cannot be run here.
- **How the marks are made.**
  - The marker sees each card and the project's tree at the card's revision, and nothing else of this test: no sealed file, no triage report, no domain
    file, no run folder. The session that marks has read no decision and no count of decisions.
  - For each card a helper (Sonnet, high effort) reads the function and its callers in the tree, writes down what it finds with the lines it rests
    on, and proposes a mark. Claude reads every one, checks the code itself where the evidence is thin, and gives the mark.
  - The question stays the sheet's. The rule for answering it is fixed here, before any mark:
    - **yes:** the failing input can reach the function in real use, through the project's public interface or its own callers with data a real sender
      can supply, and what fails there is a defect the maintainers could be expected to fix;
    - **no:** the input cannot reach the function in real use (every caller rules it out, or it breaks a condition that the code or its documentation
      states), or the failure comes from how the scan called the function and not from the project's code;
    - **skip:** the tree does not settle it.
  - The marks go to a file of their own beside the sheet. The person's own marks file stays empty, so they can still mark.
- **What the result can and cannot say.**
  - It is the filter against a model's judgement of what the person would act on. It is not the measure this file registered. So the decision rule's
    words "the target is reached on blind marks" are not used for it, whichever way run 4 comes out: a pass is reported as a pass on a model's marks, a
    fail as a fail on a model's marks, and the target stays unmeasured on a person's marks.
  - A model's marks can agree with a filter built from models for reasons a person would not share. The domain files were written by Sonnet helpers and
    the checklist is a model. The marker is of the same family as those helpers, and it knows how the filter is built, though not what it decided. This
    can raise sensitivity and specificity above what a person's marks would give, and nothing here measures by how much.
  - The totals of set 1's decisions were printed once in an earlier session (2026-12-18), before any mark. They were not written down, and the session
    that marks does not have them.
- **What would check it.** The person's own marks on these cards, on any number of them: the share of cards on which the two markers agree is then a
  measured fact. The sealed files stay, and the cards carry no decision. Once the score is published, though, its totals are known to that person.

## Result (2026-12-20): too few to tell, on a model's marks

Read this with amendment 3. The marks are a model's and not the person's, so this is not the measure this file registered.

- **The marks.**
  - Set 1: 63 cards, 0 marked useful, 63 not useful, none skipped.
  - That is fewer than 8 useful, so the test was extended as registered. Set 2's sheet was made only then: 41 cards, 1 marked useful, 40 not useful,
    none skipped.
  - Both sets were scored together with `taste_marks.py score --set ... --set ...`, from `13c80842`. No score was run on set 1 alone, so the marker saw
    no decision before every mark was in.
- **The verdict.** 1 useful row of 104 is fewer than 8, so by the pass rule the verdict is **too few to tell**, for run 4 and for run 5.
- **The numbers**, from `score`, each share with its Wilson 95% interval:

  | | shown | held | not useful among shown | useful shown | not useful held |
  |---|---|---|---|---|---|
  | run 4, the filter with the model | 65 | 39 | 64 of 65: 98.5% [91.8%, 99.7%] | 1 of 1 | 39 of 103: 0.38 [0.29, 0.48] |
  | run 5, the rules alone | 70 | 34 | 69 of 70: 98.6% [92.3%, 99.7%] | 1 of 1 | 34 of 103: 0.33 [0.25, 0.43] |
  | show everything | 104 | 0 | 103 of 104: 99.0% [94.8%, 99.8%] | 1 of 1 | 0 of 103 |

  - Run 4 showed 62.5% of the 104 sealed rows. For 15 of the 104 the gate did not finish (9 a gate error, 6 unknown at its bound): run 4 showed 9 of
    them and held 6.
  - The 104 rows come from 11 of the 24 projects scanned.
  - The checklist held 5 rows that R4 had shown. All 5 were marked not useful.
- **What it says, as far as a model's marks go.**
  - Of these 104 rows, 103 were marked not useful. Behind each of those the marker found one of three things, with the lines written down in a
    private evidence file: the scan gave the function an array and a length that do not belong together, the input breaks a condition the code or its
    documentation states, or every caller checks the value before the call.
  - The filter did not tell them apart. With blind domain files the rules showed 70 of the 104 rows, and 69 of those were marked not useful.
  - The marker's rule asks whether the callers already rule the failing shape out. The filter asks whether the domain file names a sender. That
    difference may be why the filter shows so much, but the rule was fixed before any mark, so the marks agree with it by construction: this test
    cannot show it.
  - The one row marked useful was shown by both runs. One row says nothing about sensitivity.
- **The predictions.**
  - P2: 1.0% of the marked rows are useful (predicted 10% to 40%): misses. None is skipped (predicted at most 30%): holds. The extension ran: holds.
  - P3: run 4 shows 62.5% of the rows (20% to 60%): misses. The unused share among shown is 0.985 (0.40 to 0.85): misses. Sensitivity is 1.0 on one
    row (0.3 to 0.8): misses. Specificity is 0.38 (0.4 to 0.8): misses. It did not pass, as predicted; the rule's word for it is too few to tell, not fail.
  - P4: the checklist held 5 rows that run 5 shows (predicted at most 2): misses.
  - P5: showing everything leaves 0.990 unused (0.60 to 0.90): misses.
  - The misses on the useful share, the share shown, specificity, the checklist and showing everything point the same way: these raw findings were
    less useful than predicted, and the filter showed more of them than predicted. The miss on sensitivity is one row and points nowhere.
- **By the decision rule**, as amendment 3 restates it: the test is too few to tell on a model's marks, and the target stays unmeasured on a person's
  marks. The marked rows are seen data from now on.
- **Limits**, beside those of amendment 3.
  - 82 of the 104 rows are from one project, and 44 of those are the same few functions in three old copies of one decoder. The rows are far from
    independent, and the intervals do not count that.
  - The marker's rule counts a finding as not useful when no caller sends the input, even where a maintainer might still take a patch that hardens the
    function. A person might mark some of those yes.
  - The helpers' evidence was checked against the code by Claude on about a third of the cards, at the claims each mark rests on, and on the one card
    proposed as useful. The rest stand on the helpers' reading.
- **The useful row** is an out-of-bounds write that real input reaches. It is not named here, because it has not been reported to its project.
- **Cost.** Run 4 of both sets made 67 calls to command-a-03-2025 for 1.71 USD (set 1: 43 calls, 1.35 USD; set 2: 24 calls, 0.36 USD), by the proxy's
  ledger. The marking was done by Sonnet helpers and Claude, and its cost is not in that ledger.
- **What it bought.**
  - A count on 104 fresh raw findings (24 projects scanned, 11 with findings): one was marked as worth acting on, by this rule and this marker.
  - A guess to test next, not a finding: a filter that asks whether the callers already exclude the failing shape, where this one asks whether a
    sender exists.
  - 104 marked rows with evidence for each, kept private, as data for a later filter. That filter then needs findings no one has marked.
  - One real defect in one project.
