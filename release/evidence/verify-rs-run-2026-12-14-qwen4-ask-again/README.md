# `t/verify_rs.py --ask-again 2` on 161 Rust functions, writer Qwen4-35B-A3B, 2026-12-14

The records of the run registered and reported in `t/PREDICT-2026-12-14-rust-ask-again.md`. It ran from 09:31Z to
11:40Z on 2026-12-14 with the code at `2a7d07b5`, on TheAlgorithms/Rust at `976f1cdc`: the functions, the writer, the
server and the machines of the run in `../verify-rs-run-2026-12-14-qwen4`, with `--ask-again 2` and 120 minutes a
function.

- `functions.txt`: the 161 functions asked, a file of the collection and a function a line.
- `exits.txt`: the same, each with the exit code of its `verify_rs.py`.
- `out/NAME.json`: the record `--json` wrote for the function. NAME is the file with `/` written `_`, two underscores
  and the function. Everything that came of asking again is marked `again` in it, and `asked again` lists each reply
  that was asked about with what came of each question, and says how the function would have ended without the step
  (`t/verify_py.py`).

What each `verify_rs.py` printed (`out/NAME.txt` in the run's own folder) is not kept here. Every function of this
run has a record, and the tables are counted from the records. The first command counts the run as it ran and what
asking again added. The second counts it as it would stand had nothing been asked again, and reads that beside the
first run:

```bash
python3 t/verify_rs_tally.py release/evidence/verify-rs-run-2026-12-14-qwen4-ask-again
python3 t/verify_rs_tally.py release/evidence/verify-rs-run-2026-12-14-qwen4-ask-again --without-asking-again --against release/evidence/verify-rs-run-2026-12-14-qwen4
```

`t/test_verify_rs_tally.py` holds the published counts to these files.
