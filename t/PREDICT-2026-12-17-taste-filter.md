# Prediction: the domain gate and the taste filter (2026-12-17)

Written and committed before any scored run; the result is added below in a later commit.
Measured with `t/taste_measure.py` and `t/taste_scorecard.py`. Labels: `t/taste/corpus.jsonl`.

- P1. Scan rows held with no domain file (caller counting, the gate and the rules): 3 to 6 of 9, point guess 4.
- P2. Scan rows held with domain files written after the outcomes were known: 5 to 9 of 9, point guess 7.
- P3. Merged fixtures whose counterexample is lost: 0 of 8. Fixtures exercised (a belief found and mapped onto the harness): 0 to 4, point guess 1.
- P4. Useful pull request cards from 2026-12-01 on that the model holds: 0 to 5 of 36, point guess 2.
- P5. Subsurface #5209, the one not-useful card in the test split: held or unknown, not shown (60% sure).
- P6. Test pool (pull request cards from 2026-12-01 and the 9 scan rows, no domain files): share of shown findings that went unused, 3% to 17%, point guess 9%. Showing everything gives 10 of 46.
- P7. Test pull request cards answered unknown: 5% to 30%, point guess 12%.
- P8. Tuning split, in-sample and reported only for the record: of the 20 closed in the PX4 sweep, held 8 to 16 (point guess 12); of the 3 not useful, held 2 or 3.
- P9. Cohere cost of the whole measurement: under 15 US dollars, point guess 5.

Decision rule, fixed now: if the model step holds more useful findings than not-useful ones over the test sets, `dawnr triage` ships with the model off unless `--model` is given; otherwise it runs whenever a provider is configured.

## Result (2026-12-17)

Measured on 2026-12-17 with `t/taste_measure.py` (`scans`, `fixtures`, `cards`, `score`), as `t/TASTE.md` describes. The model was command-a-03-2025 through `t/recipes/cohere_proxy.py`, for the cards and for the checklist. The plan named command-a-reasoning-08-2025. On the day it answered small calls, but every card-sized prompt timed out (no reply in 150 seconds, with thinking on or off), so the plain Command A model did all of it, and the checklist prompt was not changed. The model's answers are in `t/taste/answers-2026-12-17.jsonl`. Every model call is recorded outside the repository, and `--replay` recomputes each step from that record with no model.

| | predicted | measured | held |
|---|---|---|---|
| P1 scan rows held, no domain file | 3 to 6 of 9 (4) | 3 of 9 | yes |
| P2 scan rows held, with domain files | 5 to 9 of 9 (7) | 3 of 9 | no |
| P3 fixtures lost; fixtures exercised | 0 of 8; 0 to 4 (1) | 0 of 8; 0 | yes; yes |
| P4 useful test cards the model holds | 0 to 5 of 36 (2) | 1 of 36 | yes |
| P5 Subsurface #5209 | held or unknown (60%) | shown | no |
| P6 test pool, shown findings unused | 3% to 17% (9%) | 7 of 42 (16.7%) | yes, at the top of the range |
| P7 test cards answered unknown | 5% to 30% (12%) | 1 of 37 (2.7%) | no |
| P8 train: weak held; not useful held | 8 to 16 of 20 (12); 2 or 3 of 3 | 0 of 20; 0 of 3 | no; no |
| P9 Cohere cost | under 15 USD (5) | 0.91 USD | yes |

The test pool (the 37 pull request cards from 2026-12-01 and the 9 scan rows, no domain files):

| | shown | unused among shown | useful held |
|---|---|---|---|
| show everything | 46 | 10 (21.7%) | 0 of 36 |
| rules only | 43 | 7 (16.3%) | 0 of 36 |
| rules and the model | 42 | 7 (16.7%) | 1 of 36 |

The goal was under 10% of shown findings unused. This build does not reach it.

What held what:

- Rules with no domain file held 3 scan rows: `uv__get_surrogate_value` (R1: both callers loop only while the length is not 0, and the check is complete under that), and `is_cache_key` and `decode_segment` (R3: the scan marked its own draft a guess, and nothing supports the failing input).
- With the domain files the rules held `uv__get_surrogate_value` (R1), `hashlittle` (R6: its comment says the read past the key end is on purpose) and `decode_segment` (R3). `is_cache_key` went from held to shown. Its domain line compares the count with the array's length, a form the gate does not read, so the gate said `unknown_at_bound`, and R3, which needs no assumption at all, stopped applying. Four of the seven `assume` lines in the domain files are in a form the gate does not read (its note on each row says so). The gate held `coap_base64_decode_buffer` under `len_len == 1`, but R4 shows it, because the WebSocket key it decodes comes from an untrusted peer.
- The model held 2 of the 109 pull request cards it judged, and both were useful: zephyr #123506 (train) and keepalived #2783 (test), each on C6, because the text says the callers already rule the input out. It answered C3 (an exact wrong result) yes on all 109, C4 (only by breaking a documented rule) no on all 109, and C5 (intended) no on 108. On the 4 scan rows no rule decided it answered unknown, and an unknown row is shown.

Decision rule: the model step held more useful findings (1) than not-useful ones (0) over the test sets, so `dawnr triage` ships with the model off unless `--model` is given.

What this thin test can and cannot show:

- The test split holds one not-useful pull request card. The pooled share rests on 10 not-useful rows, and 9 of them are the scan rows that shaped the idea of caller counting, so they are not a clean held-out set. One row moves the share by about 2 points.
- That one card, Subsurface #5209, was open when the history was fetched. Its label comes from the reason given on the pull request, not from a close. If it is merged later, `taste_corpus.py refresh` will relabel it, and the test split will have no not-useful pull request card at all.
- Subsurface #5209, the one not-useful test card, is also the source `t/TASTE.md` and `t/taste_check.py` name for rule R1 and checklist item C6. It shaped those two, so it is not held out. The check showed it anyway (P5), so the score was not helped by this.
- The 9 scan rows were labelled not useful as a block, per scan, in `t/taste/measure.json` (one label for each of the three scans), not row by row, so a row that was useful inside a not-useful scan would still count as not useful.
- The nearest examples the model sees are chosen by the day each was created, not the day it closed (`t/taste_retrieve.py`). A card can therefore be shown an example created before it that closed after it, with an outcome that was not yet known on the card's date. The measured run used this rule and it is kept; the leak is small, and it makes the backtest a little easier than a live run.
- The pull request cards have no domain file and no gate, so they measure only the model against showing everything.
- No fixture was exercised (no caller belief formed), so the fixtures show that nothing was lost, not that the gate keeps real bugs.
- The domain files were written after the outcomes were known, by the same author as these predictions.
- One model on one day. The proxy does not pass a temperature, so Cohere's default applied. The record replays exactly.
- The model read each pull request's first text, which argues for the fix. The three not-useful pull requests in the tuning split were closed for reasons only the maintainers stated (a trusted peer, a misconfiguration, a change that only made the code stricter), which neither the card nor that text holds.

Cost: 0.91 US dollars for 306 calls through the proxy (423,846 prompt and 29,444 completion tokens), plus 5 direct calls of a few tokens each while checking the reasoning model's timeouts. The figures for the 306 calls come from the proxy's own per-call log, written with `t/recipes/cohere_proxy.py --log`, summed over its `usd`, `prompt_tokens` and `completion_tokens` fields. The Cohere ledger's total stays far under the 15 US dollar stop.

## Amendment (2026-12-17, after the result)

This section was written after the result above was known. It re-scores the same recorded answers; it is not a new test.

- What changed: the two findings the model held, zephyr #123506 (tuning split) and keepalived #2783 (test split), both had answers that said a real sender sends the triggering value (C2 yes) and also said the callers rule the input out (C6 yes). Keepalived's reason names the sender (the config file); zephyr's says only "other users of the public API". `decide()` in `t/taste_check.py` checked the hold items first, so C6 won. The rules settle the same conflict the other way: R4, a real sender, outranks R1, the callers' belief. Since commit `76ee4a3e` the checklist does too: C6 yes no longer holds when C2 is yes and C1 is a real sender or a program. Nothing else in the decision changed, and the prompt did not change.
- How it was re-scored: `taste_measure.py cards --replay` over both splits, from the recorded calls (no model was called), then `taste_measure.py score` with the same scan reports and fixtures. Every recorded call replayed.
- The re-scored numbers: the model holds no finding in either split (0 of 49 useful in tuning, 0 of 36 useful in test).
  - Test pool, no domain files, rules and the model: 7 of 43 shown findings unused (16.3%). Rules alone also give 7 of 43; showing everything gives 10 of 46.
  - The 37 test pull request cards alone: 1 of 37 shown unused (2.7%), the same as showing everything.
- The decision rule above, applied to the re-score: the model step holds no more useful findings (0) than not-useful ones (0), so `dawnr triage` runs the model whenever a provider is configured (commit `d53eca6f`). `--no-model` gives the rules alone.
- What this does not change:
  - The under-10% bar is still not reached on the test pool this prediction named in P6.
  - The change was made after seeing both holds, one of them in the test split, so the re-score is not a held-out result.
  - On these sets the model now changes no decision. It answers each finding no rule decided, and the finding is shown or marked unknown.
  - C6 now holds nothing in the recorded data. Its two holds were these two, and Subsurface #5209, the card C6 cites, was answered C6 unknown. C6 has no measured support yet.
  - The model on by default has a cost and no measured gain here. With a provider configured, each finding no rule decided goes to that provider with the project's domain file and the example cards (`docs/PRIVACY.md`), and each call takes time and may cost money.

### What these sets can and cannot show

- On raw scan findings, the part of the test pool the filter exists for, it held 3 of the 9 scan rows, and all 6 it showed went unused (6 of 6). The 8 fixtures, raw findings that back merged fixes, go through caller counting and the gate only (`taste_measure.py fixtures`), not through the rules or the model, and the gate held none of them. These numbers come from the same `taste_measure.py score` run as the rest. So on raw findings the filter held a third of the unused ones and what it showed was still unused; what the rules and the model would do with the useful raw findings was not measured.
- Neither test set can show whether the bar is reached:
  - In the December pull request cards, 36 of 37 were useful, so showing everything already leaves only 1 of 37 unused.
  - In the pooled test, the source of a row almost decides its label: all 9 scan rows are unused and 36 of the 37 cards are useful. A filter that held every raw finding and showed every card would leave 1 of 37 shown findings unused, with no judgement at all; it would also hold the 8 raw findings behind merged fixes, which this share does not count.
  - A test of the bar needs raw findings with both outcomes, each labelled by a real decision about that finding.
- The model's answers on the tuning cards (`t/taste/answers-2026-12-17.jsonl`, read by hand; no script in this repository tallies them) do not separate merged from closed pull requests on the items that can hold a finding. On almost every card, merged or closed, it said there is a wrong result a user would see (C3), that the finding is not reachable only by breaking a documented rule (C4), that it is not intended behaviour (C5), and that a real sender sends the value (C2). The sender it named (C1) differs in mix, with a network or a device's file named more often on closed cards, but no hold reads that. A pull request's text argues for its fix, so a card built from it gives the model little to judge.
- Where such a test can come from:
  - Marks on the findings of new scans (`dawnr triage --mark`), given before anyone looks at what triage decided.
  - Maintainers' answers to findings that were filed without the filter.
  - The open pull requests will not do it alone, because they were filed after the campaign had already judged them.
