# `t/verify_rs.py` on 161 Rust functions, writer Qwen4-35B-A3B, 2026-12-14

The records of the run registered and reported in `t/PREDICT-2026-12-12-rust-verify-posing.md`, under "Twins shown by
one open model", "The open model's run: setup corrected" and "Result of the open model's run". It ran from 01:23Z to
02:32Z on 2026-12-14 with the code at `f54008d3`, on TheAlgorithms/Rust at `976f1cdc`.

- `functions.txt`: the 161 functions asked, a file of the collection and a function a line.
- `exits.txt`: the same, each with the exit code of its `verify_rs.py`.
- `out/NAME.json`: the record `--json` wrote for the function. NAME is the file with `/` written `_`, two underscores
  and the function.

What each `verify_rs.py` printed (`out/NAME.txt` in the run's own folder) is not kept here. Every function of this
run has a record, and the tables are counted from the records:

```bash
python3 t/verify_rs_tally.py release/evidence/verify-rs-run-2026-12-14-qwen4 --against release/evidence/verify-rs-run-2026-12-12-command-a
```

`t/test_verify_rs_tally.py` holds the published counts to these files.
