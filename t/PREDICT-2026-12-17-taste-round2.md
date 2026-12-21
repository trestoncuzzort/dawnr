# Prediction: the taste filter on a fresh test (2026-12-17, round 2)

Status, added with amendment 2: the test was stopped before any pull request of its population was labelled, fetched, rebuilt or triaged, so it has no score. The plan below is kept as it was committed.

This file was written and committed before any pull request of this test was checked, labelled, fetched, rebuilt or triaged. The filters it measures were frozen first:

- Round 1: `523e8004`.
  - Rules R1 to R7 decide what they can.
  - When a model is configured, it reads every row that no rule decided.
  - [`t/PREDICT-2026-12-17-taste-filter.md`](PREDICT-2026-12-17-taste-filter.md) measured this filter.
- Round 2: `62b346ab`.
  - A raw finding is shown when the domain file is in error (R7).
  - It is also shown (R4) when the domain file names either:
    - a real sender of its input;
    - a trusted sender whose stated values still reach the failure.
  - R4 does not show it when either of these holds it first:
    - a complete check under the callers' beliefs or the documented preconditions finds nothing (R1);
    - the project says the behaviour is intended (R6).
  - R3 holds a finding from a guessed draft when R4 does not fire.
  - R8 holds everything else as latent, after Pulse-X (Le et al., OOPSLA 2022, https://discovery.ucl.ac.uk/id/eprint/10146384/1/3527325.pdf), which reports a bug only when it does not depend on the calling context.
  - When a model is configured, it checks the rows R4 shows and may hold them.

The script that collects, rebuilds and scores is `t/taste_fresh.py`, frozen at `ff7e02fe` and unchanged at the commit of this file.

## Why a fresh test

The first test could not tell whether the filter has taste.
- Every raw scan finding in it went unused.
- 36 of its 37 December pull request cards were useful.
- So the source of a row decided its label, and holding every raw finding would have passed with no judgement at all.

The bar is Google's: fewer than 10% of shown findings go unused, where unused means no positive action after seeing it (Sadowski et al., CACM 2018).

This test uses raw findings with both outcomes, each labelled by what a project's maintainers decided about that defect. The method follows D2A: a finding is matched to a fix when the fix makes it go away (Zheng et al., ICSE-SEIP 2021, arXiv:2102.07995). Following Kang, Aw and Lo (ICSE 2022, arXiv:2202.05982), labels are not taken from the closing of a warning alone, and the filter is compared with plain baselines.

## The rows

1. **Population.**
   - Closed pull requests in repositories whose main language is C, closed from 2026-12-01 to 2026-12-17.
   - Each matches one of `"buffer overflow"`, `"out of bounds"`, `"heap-buffer-overflow"`, `"stack-buffer-overflow"`, `"off-by-one"`, `"bounds check"`, `"integer overflow"` or `overread`.
   - The author is outside the project (association not OWNER, MEMBER or COLLABORATOR), is not a bot, and is not the account that wrote dawnr.
   - The repository is not one the first test used.
   - Command: `taste_fresh.py collect --since 2026-12-01 --until 2026-12-17`. It runs one search for each term, state and day, so no search reaches GitHub's cap of 1000 results.
2. **Sample.**
   - Command: `taste_fresh.py sample --seed 20261217 --merged 80 --unmerged 200`.
   - Each stratum is shuffled by the seed and walked in order until it has its quota of pull requests that pass these checks:
     - the repository is public, not a fork, and at most 300000 KB;
     - at most 20 commits and at most 30 changed files;
     - exactly one non-test `.c` file is modified.
   - Unmerged pull requests are over-represented on purpose, to get enough rejected fixes. So the share of unused findings among those shown is, if anything, higher here than among all such pull requests.
3. **Labels.**
   - A merged pull request is `useful`: a maintainer took positive action on the defect.
   - An unmerged one gets its label from the codebook below. A labeller reads the saved conversation and sees nothing of dawnr's output.
   - All labels are written before any fetch.
4. **Fetch.**
   - Every merged pull request, and every unmerged one labelled `useful` or `not_useful`, is fetched at its head and at its base (`HEAD~commits`).
   - It is kept only when git's C hunk context names one function for every change.
5. **Rebuild.**
   - The changed function is scanned at base with the settings of the scans the first test read:
     - LP64, longest array 4, unwind 6;
     - 60 seconds a stage, 20000 native draws.
   - The project is prepared by the first step that lets the file preprocess:
     - nothing;
     - `cmake` configure;
     - `./configure`.
   - The pull request becomes a row when dawnr finds a candidate in that function at base, and the scan at head ran clean:
     - no candidate;
     - a verdict of `complete` or `incomplete`;
     - the native sampler found nothing (`no_failure`).
   - When several pull requests change the same function of the same file in one repository, only the first in sample order is kept.
   - Everything that runs a project's code runs in bubblewrap, with no network and no access to this machine's files.
6. **Privacy.** The pull requests, the conversations, the labels and the per-row results stay in a private folder. This file and the docs get the counts only.

## The codebook for unmerged pull requests

The labeller reads one saved conversation per pull request. It sees the title, the body, the comments, the reviews and who closed it. It sees nothing else: not the code, not dawnr's output, and not this test's design beyond this codebook. Each pull request gets one label.

A **maintainer** is a commenter or reviewer whose association is OWNER, MEMBER or COLLABORATOR. The person who closed the pull request also counts, when that person is not its author.

- `useful`: a maintainer says the defect the pull request fixes is real. Any of these counts:
  - they fixed it another way, in their own commit or another pull request;
  - it was fixed by a duplicate that was merged;
  - they agree it is a bug but want a different fix;
  - they closed it as "fixed in" some other change.
- `not_useful`: a maintainer says the change is not needed because of the defect itself. Any of these counts:
  - the value cannot reach the function, or the callers already check it;
  - it is the caller's documented duty or precondition;
  - the value does not occur in practice, or the case is theoretical;
  - the behaviour is intended, or is not a bug;
  - the tool or report that found it is wrong about this code.
  - This holds even when the pull request was also closed for a policy reason, as long as a maintainer gave such a reason.
- `excluded`: everything else, including:
  - no maintainer gave a reason;
  - only the author spoke;
  - it was closed as stale or by a bot;
  - it was closed for process or policy alone (generated code, a licence agreement, the wrong branch, style, size, a missing test, "open an issue first") with no word on whether the defect is real;
  - the pull request is not a defect fix;
  - the thread is unclear, or not in a language the labeller reads with confidence.

When in doubt between two labels, the label is `excluded`. For each pull request the labeller records:
- the label;
- one sentence saying why;
- the deciding maintainer comment, quoted in at most 25 words;
- that maintainer's association.

The quotes stay in the private folder.

## Domain files

For each row a domain file is written blind, by a helper (Sonnet, high effort). The helper sees:
- the project at the base commit;
- the file and the function's name;
- the domain file format.

It never sees the pull request, its label, dawnr's finding or triage's output. Each fact needs a source in the project's own files. The note on each file says how it was written.

## Runs

Each row is triaged five times, in the sandbox:

| Run | Filter | Domain file | Model |
|---|---|---|---|
| 1 | round 1 | none | on |
| 2 | round 1 | blind | on |
| 3 | round 2 | none | on |
| 4 | round 2 | blind | on |
| 5 | round 2 | blind | off |

The model is `command-a-03-2025`, as in the first test, through the Cohere proxy (`t/recipes/cohere_proxy.py` with `--think 0`, as in the first test). It retrieves its examples from `t/taste/corpus.jsonl`.

## Measures

For each run:
- the share of shown findings (shown or unknown) that are `not_useful`;
- sensitivity: useful rows shown / useful rows;
- specificity: not useful rows held / not useful rows.

Baselines:
- show everything;
- hold everything.

Each share also gets a Wilson 95% interval (Wilson 1927).

A secondary estimate reweights the strata to the mix of all such pull requests. This is stratified sampling with known stratum sizes (Cochran 1977, ch. 5). Its pass rate under the walk to a quota is `(k - 1) / (n - 1)` (Haldane 1945). The intervals do not count clustering by repository or the weighting, and the estimate has no interval.

The rows whose head verdict is `complete` are also scored apart, with their own baselines. That score is exploratory, and the verdict on all rows governs.

A run is only scored when every row in it has an answer:
- A row the model was asked about, whose reply held no JSON (which is what a failed request gives), is run again once.
- If it still holds none, the controller reads the reply in the record:
  - an empty reply means the run stops;
  - a reply in words is the model's answer, and the row counts as triage decided it. It is listed.

**The headline is run 4.** It passes when all three hold:
- fewer than 10% of shown findings are unused;
- sensitivity is at least 0.5;
- specificity is at least 0.5.

When the table has fewer than 8 useful rows or fewer than 8 not useful rows, the sample is extended once, before any triage runs:
- each stratum's shuffled order is walked to twice its quota;
- the new pull requests are labelled, fetched and rebuilt the same way.

If there are still too few, the verdict is "too few to tell".

## Predictions

Written before any row exists. Each prediction is a range, so each one can be checked.

- **P1, yield.**
  - Between 3% and 20% of the fetched pull requests become rows.
  - After the first sample there are 12 to 40 rows in all, and 3 to 15 of them are not useful.
  - So the extension to twice the quotas is more likely than not.
- **P2, run 3** (round 2, no domain file): it holds every row. Its sensitivity is 0, so it fails.
- **P3, run 1** (round 1, no domain file):
  - it shows at least 70% of the rows;
  - its specificity is at most 0.3;
  - its unused share among shown is within 0.05 of the show-everything share.
- **P4, run 2** (round 1, blind domain files): the same ranges as run 1.
- **P5, run 4, the headline** (round 2, blind domain files, model on):
  - sensitivity between 0.3 and 0.8;
  - specificity between 0.2 and 0.6;
  - unused share among shown between 0.15 and 0.40.
  - So the headline fails. I give it about a 1 in 10 chance to pass.
  - Why: a helper writing blind will often name a real sender for a parsing function, whatever the maintainers later said. When the callers' check lives in code that caller counting does not read, nothing holds it.
- **P6, the model:** in run 4 the model holds at most 2 rows that run 5 shows.
- **P7, show everything:** the unused share among shown is between 0.20 and 0.45 at the sample's mix.
- **P8, the estimate at the mix of all such pull requests:** for run 4, between 0.03 and 0.20.

## Decision rule

- **If run 4 passes**, the target is reached on fresh data for the round 2 filter, at this sample's mix. The docs say so, with the counts and the conditions: blind domain files written by a model helper, and the sample's mix.
- **If run 4 fails or is too few**, the docs say so.
- **The model's default**, from runs 4 and 5:
  - if the model held more useful rows than not useful rows, it is turned off by default;
  - otherwise it stays on.
- **Either way**, no change to either filter is tuned on these rows. From the moment they are scored they are seen data.

## Amendment 1 (2026-12-17, before any label, fetch, rebuild or triage)

The December sample ran as written. Its pass rates show the test could not reach its minimum:

| Stratum | Frame | Checked | Passed | Quota |
|---|---|---|---|---|
| merged | 2230 | 470 | 80 | 80 |
| unmerged | 442 | 442 | 121 | 200 |

- The unmerged frame ran out at 121 pull requests, short of its quota.
- With the rejected share and the yield predicted above (P1), those 121 would give about 2 to 6 not useful rows, fewer than the 8 needed. The extension rule cannot help, because that stratum's frame is spent.

So, with nothing seen but these counts:
- The window is widened to 2026-10-01..2026-12-17 for both strata: `taste_fresh.py collect --since 2026-10-01 --until 2026-12-17`.
  - It is run into the same folder, so December's searches are reused.
  - The new days are searched the same way.
- The quotas become 150 merged and 400 unmerged: `taste_fresh.py sample --seed 20261217 --merged 150 --unmerged 400`, into a new folder.
- Everything else stands:
  - the terms, filters and codebook;
  - the keep rule, the runs and the measures;
  - the headline and the decision rule;
  - the extension rule;
  - the predictions P2 to P8.
- P1's counts were for the first quotas. Its yield range (3% to 20%) stands.
- The pull requests of October and November are other people's, as December's are. None of them was used to tune either filter, which was tuned on the account's own pull requests before 2026-12-01.
- The December sample (`sample` with quotas 80 and 200) is kept as the record of these counts, and is not used further.

## Amendment 2 (2026-12-17, before any label, fetch, rebuild or triage of the population): the test is stopped

Before labelling, the rebuild was tried on merged pull requests outside the population. They were closed from 2026-08-15 to 2026-09-30, found by the same terms, and passed the same checks. The rebuilds ran with the script at `f3d7c3ea`, `e6b1b599` and `5d1dfc4a`. The counts below were taken afterwards with `taste_fresh.py funnel`, which this amendment's commit adds, run on the three trial work folders and on the first test's scan folders (`taste_fresh.py funnel --work SMOKE1 --work SMOKE2 --work SMOKE3 --scans SCANS`). The folders are private, because they hold other people's pull requests.

The first smoke test showed that the prepare policy found neither a project's own header folders nor its build's `-D` flags. So the policy was extended (prepare policy v2, `f3d7c3ea` to `5d1dfc4a`):
- header search in the tree and the system include folders;
- flags from `compile_commands.json` (cmake, meson);
- flags from a make dry run, after autotools when the project uses them;
- the closest file's command when the file has none, after LLVM's InterpolatingCompilationDatabase.

A fixed list of library header packages was also installed in WSL (`t/recipes/taste_fresh_packages.txt`).

The funnel then was:

| Stage | Pull requests |
|---|---|
| passed the checks | 167 |
| fetched: one function changed, and a linear history | 83 |
| the file preprocessed and defines the function | 49 |
| drafted by the engine | 7 |
| a candidate at the base | 1 |
| kept: the head scan ran clean | 0 |

- **The draft is where the rows are lost.** 42 of the 49 preprocessed functions were refused by the engine's draft (`native_scaffold.draft`):
  - 33 take a pointer to a struct ("takes a pointer to an aggregate");
  - 5 take a struct by value;
  - 2 take a pointer to a pointer;
  - 1 takes a function pointer;
  - 1 reaches the operating system.

  Functions that fix bounds defects mostly take a context struct. Over whole files the engine drafts more: 139 of the 578 functions in the first test's scans (24%).
- **Of the 7 drafted functions:**
  - 1 gave a candidate, and it still failed at the head;
  - 3 ran out of memory;
  - 1 was a tool error;
  - 1 was vacuous;
  - 1 was incomplete.
- **Rows per pull request that passed the checks:** 0 of 167. The 95% upper bound is 2.25% (Wilson 1927).
- **What the population could give.** This is an estimate, not a bound. It rests on three things:
  - the rate measured on merged trial pull requests, applied to unmerged ones;
  - December's pass rate, applied to the wider window;
  - a guess at the share labelled not useful.

  The figures:
  - The unmerged stratum of the population has 1225 pull requests (2026-10-01 to 2026-12-17). At December's pass rate (121 of 442), about 336 of them would pass the checks.
  - At the upper end of the rate's interval (2.25%), if half of those were labelled not useful, they would give about 4 not useful rows.
  - Even if every one of them were labelled not useful, the same estimate gives about 7.6. At the measured rate (0 of 167) it gives none.
  - The test needs 8 of each label. Doubling the quotas cannot help, because the stratum would be spent.
  - A whole year of pull requests would give about 18 at the upper end with half labelled not useful, and most likely none.

So the test is stopped here. No pull request of the population was:
- labelled;
- fetched;
- rebuilt;
- triaged.

No score exists, and P2 to P8 cannot be checked. P1 said 3% to 20% of fetched pull requests become rows; 0 of 83 fetched (95% interval 0% to 4.4%) does not refute it, but neither end of that range would give 8 rows of each label from this population.

What would let a test of this kind run is a draft that takes structs: the engine refuses 33 of the 49 preprocessed fix functions for that alone. Even then, the arithmetic above asks for about a year of pull requests. The filter can still be tested on outcomes of findings that dawnr shows: marks on findings as they are used (`t/TASTE.md`, "Marks"), or new pull request outcomes.
