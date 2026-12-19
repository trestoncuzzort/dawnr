# t/ carries a pinned copy of the t proof engine

The t language lives in its own repository, `trestoncuzzort/t-language` (private; t-proof-engine until October 2026),
split out of this one on 2026-10-06 with its history. That covers the parser and checker, the seven lowerings,
the kernel adapters, the twin harness, the matrix runner, the tasks and the twins. This directory carries a copy of
that engine beside dawnr's own pipeline scripts, which still live here.

Pinned commit: `9595ad7091e75d7592eca1b1a81bc201bfebf3dd` (t-language, 2026-12-19)

Every file the engine tracks under `t/` is that commit's, except the ones `OWNED` names in
[`sync_engine.sh`](sync_engine.sh). Between 2026-10-10 and this pin, files were imported a few at a time (the Frama-C
adapter, the Frama-C certificate repair, the native gate), each with its own record:
[the controls](PREDICT-2026-10-18-framac-controls.md), [the measurement](PREDICT-2026-10-25-framac-certificate-binding.md)
and its [import receipt](../release/evidence/framac-certificate-import-2026-10-25.json), and
[the native cases](NATIVE-CASES.md).

On 2026-10-13 the engine's repository became the language alone. What it took out then is dawnr's now and stays here:
the benchmark corpora (`dafnybench/`, `humanevaldafny/`, `acslbyexample/`) and their audit tables, the registered
predictions, and the PX4 comparison tools under `flight/` with their tests. The published cases under
`native_fixtures/`, other than `px4-wrap-bin`, are dawnr's too: they back pull requests opened upstream and link here.

- **Engine changes land in t-language first.** Then `bash t/sync_engine.sh` brings them here and moves the
  pin above. It overwrites every file the engine tracks under `t/`, lists the ones it dropped and keeps them, and
  refuses to overwrite a file that was never the engine's (`test_sync_engine.py`).
- **dawnr owns `t/requirements.txt`**, although the engine has a file of the same name. dawnr's pipeline needs
  `datasets`, and the engine needs nothing outside the standard library.
- **Everything else in `t/` that the engine does not track belongs to dawnr.** That covers the training loop, the
  spec check, preflight, the lab scripts and the corpora tools.
- **Next:** dawnr's pipeline moves out of `t/`, and `t/` becomes a git submodule of t-language, which replaces
  this copy.
