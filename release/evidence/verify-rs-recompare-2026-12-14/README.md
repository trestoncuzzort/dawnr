# The 34 kept twins held again with the text inputs, 2026-12-14

The output of the run registered and reported in `t/PREDICT-2026-12-14-rust-text-inputs.md`. It ran from 23:30:25Z
to 23:30:36Z on 2026-12-14 with the code at `0d24773e`, on TheAlgorithms/Rust at `976f1cdc`, on the provers' machine
of the kept runs, as a user who is not root (`rustc` 1.97.1, bubblewrap 0.9.0, Linux 7.0, 8 cores). No model was
asked and no prover ran. Each twin that a kept run showed (`../verify-rs-run-2026-12-12-command-a`,
`../verify-rs-run-2026-12-14-qwen4`, `../verify-rs-run-2026-12-14-qwen4-ask-again`) was compared with its function
again, by the comparison as it stood at that commit. The command, from the repository's root:

```bash
mkdir -p ~/recompare && python3 t/verify_rs_recompare.py --src ~/corpora/thealgorithms/src release/evidence/verify-rs-run-2026-12-12-command-a release/evidence/verify-rs-run-2026-12-14-qwen4 release/evidence/verify-rs-run-2026-12-14-qwen4-ask-again --json ~/recompare/now.jsonl | tee ~/recompare/now.txt
```

Its exit code was 1: one twin was refused.

- `now.jsonl`: the line of JSON that `--json` wrote for each twin: the run, the record's name, the file and the
  function, the counts of its record (`then`) and what the comparison says now (`now`). `seeding` in it is the
  comparison's report of the inputs it built, with `text inputs` where the function takes a text.
- `now.txt`: what the command printed, a line a twin and their sum.

Both are as the run left them. They are counted by:

```bash
python3 t/verify_rs_recompare.py --read release/evidence/verify-rs-recompare-2026-12-14/now.jsonl
```

which runs nothing: it prints the lines of `now.txt` again from `now.jsonl`, then two lines that sum them by kind.
`--read` was added to the script after the run. `t/test_verify_rs_recompare.py` holds the published counts to these
files, the lines read back to `now.txt`, and the rows to the 34 twins of the three kept runs and their records.

Two more runs of the same command followed, to see whether the output depends on anything but the code and the
records: once more at `0d24773e`, and once at `48a059b5`, the commit before the sandbox's change `825fd332`. Each
wrote these two files again, the same byte for byte (`cmp`), with exit code 1. Their output is not kept twice.
