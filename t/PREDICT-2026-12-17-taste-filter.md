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
