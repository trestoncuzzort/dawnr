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
- `now.txt`: what the command printed, a line a twin and their sum. In a line, the compared inputs are those the
  program answered as the function did, and the inputs set aside are those the function gave no answer on. An
  input the two answered differently is in neither number. So the `34 compared inputs` of the refused twin are
  the inputs its program answered as the function did, and not all it was held to.
- `state.txt`: the two lines the run's wrapper wrote around the command: when it began, and when it ended with
  which exit code.
- `controls.txt`: the command run again at four commits on 2026-12-15, below.

`now.jsonl` and `now.txt` are as the run left them. They are counted by:

```bash
python3 t/verify_rs_recompare.py --read release/evidence/verify-rs-recompare-2026-12-14/now.jsonl
```

which runs nothing: it prints the lines of `now.txt` again from `now.jsonl`, then two lines that sum them by kind.
`--read` was added to the script after the run. `t/test_verify_rs_recompare.py` holds the published counts, written
again in the test, to these files, the lines read back to `now.txt`, and the rows to the 34 twins of the three kept
runs and their records. It does not read the documents: a number changed there fails no test.

## What the run did not write down

The run's wrapper noted the user and the tools in a file that names the machine's folders, which is not kept, and
it did not note the collection's commit. Both were read on the machine again on 2026-12-15 and are in
`controls.txt`: the collection is at `976f1cdc`, the newest entry of its reflog is the checkout of 2026-12-12 that
put it there, and no file in it is changed.

## The command run again

Two more runs followed the registered one on 2026-12-14, at 23:32Z, to see whether the output depends on anything
but the code and the records: once more at `0d24773e`, and once at `48a059b5`, the commit before the sandbox's
change `825fd332`. Each wrote the two files again, the same byte for byte (`cmp`), with exit code 1. Nothing of
them was kept here.

On 2026-12-15, from 00:22Z, the same was done with a record kept: the command at those two commits, at `c7d06f2f`,
which added `--read`, and at `d94cfa27`, which changed what `--read` accepts, each in a checkout of its own.
`controls.txt` is what these lines printed, run from the repository's root at `d94cfa27` on the same machine:

```bash
COMMITS="48a059b5 0d24773e c7d06f2f d94cfa27"
RUNS="release/evidence/verify-rs-run-2026-12-12-command-a release/evidence/verify-rs-run-2026-12-14-qwen4 release/evidence/verify-rs-run-2026-12-14-qwen4-ask-again"
KEPT=release/evidence/verify-rs-recompare-2026-12-14
C=~/corpora/thealgorithms
sha() { sha256sum < "$1" | cut -d' ' -f1; }
echo "made $(date -u +%FT%TZ) from the checkout at $(git rev-parse HEAD)"
echo "collection: commit $(git -C $C rev-parse HEAD); the newest entry of its reflog: $(git -C $C reflog -1 --date=iso-strict --format='%gd %gs'); files changed in it: $(git -C $C status --short | wc -l)"
echo "tools: $(rustc --version); $(bwrap --version); $(python3 --version); user id $(id -u); $(nproc) cores; $(uname -sr | cut -d- -f1)"
echo "kept now.jsonl: sha256 $(sha $KEPT/now.jsonl)"
echo "kept now.txt: sha256 $(sha $KEPT/now.txt)"
for COMMIT in $COMMITS; do
  W=~/recompare/at-$COMMIT
  [ -d $W ] || git worktree add -q --detach $W $COMMIT || exit 1
  cd $W || exit 1
  changed=$(git status --short | wc -l)
  began=$(date -u +%FT%TZ)
  python3 t/verify_rs_recompare.py --src $C/src $RUNS --json $W.jsonl > $W.txt 2> $W.err
  code=$?
  echo "commit $(git rev-parse HEAD), files changed in its checkout: $changed; from $began to $(date -u +%FT%TZ); exit code $code; $(wc -c < $W.err) bytes on standard error"
  echo "  wrote: sha256 $(sha $W.jsonl)"
  echo "  printed: sha256 $(sha $W.txt)"
  cd - > /dev/null
done
```

All four runs ended with exit code 1, wrote nothing on standard error, and wrote and printed the bytes kept here:
the sha256 of each is that of `now.jsonl` and of `now.txt` as git holds them
(`git show HEAD:release/evidence/verify-rs-recompare-2026-12-14/now.txt | sha256sum`).
`t/test_verify_rs_recompare.py` holds the record to the two files.
