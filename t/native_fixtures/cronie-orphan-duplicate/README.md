# cronie: a crontab is loaded twice after its owner could not be looked up, and every job runs twice

| | |
|---|---|
| Project | [cronie-crond/cronie](https://github.com/cronie-crond/cronie) |
| Function | `check_orphans()` in `src/database.c`, with `process_crontab()` |
| Revision | `eac3e3dddab58a3ac1fbb95c1db265091e38c1a2` (master on 2026-12-21). The call is the same in cronie 1.5.2, and the orphan list dates from 2011 |
| Sent upstream | [cronie-crond/cronie#263](https://github.com/cronie-crond/cronie/pull/263), 2026-12-21 |
| Run on | 2026-12-21, CBMC 6.11.0, GCC 13.3.0, x86-64, and by the `native gate` workflow on GitHub's runner ([run 50793343813](https://github.com/trestoncuzzort/dawnr/actions/runs/50793343813): the same four verdicts, 11 cases, 37 rows compared, none moved) |

## The defect

When `getpwnam()` does not find the owner of a crontab in the spool directory, `process_crontab()` logs
`ORPHAN (no passwd entry)` and puts the crontab on a list. `check_orphans()` runs every minute, before
crond looks at its directories, and tries each orphan again.

A reload of the database (any change under `/etc/cron.d` or the spool directory) that does find the owner
loads the crontab the normal way and leaves the orphan entry where it is. The next `check_orphans()` that finds
the owner calls `process_crontab(..., db, NULL)`: with no old database to search, the copy that is already
loaded is not looked for, a second one is read from the file and linked into the database. `job_add()` tells
queued jobs apart by their user and entry pointers, so every job of that user is now started twice in the same
minute. It stays that way until the next reload, which keeps one copy and frees the other.

It needs a lookup that fails and then succeeds while the orphan entry is still there, and a reload in between:
a name service (sssd, LDAP, NIS) that comes up or comes back while crond is working through a minute in which a
cron file changed.

A user reported a daily job that was started twice in the same second by two crond children
([cronie issue 197](https://github.com/cronie-crond/cronie/issues/197)), and the maintainer answered that he
had no idea what could cause it. This is one way to get exactly that. Whether it is what happened on that
machine is not known.

## What dawnr did, in the order it happened

1. **The scan did not list it.** [`scan-2026-12-21.json`](scan-2026-12-21.json): of the 15 functions of
   `database.c` the scan drafted 2 (`find_orphan`, `add_orphan`; both ran out of memory) and refused 13, among
   them `check_orphans`, `process_crontab` and the list functions, each for "takes a pointer to an aggregate".
   No candidate. The lead came from the user's report and from reading the code. A scan of one function with
   one call could not have reached it anyway: the defect is in the order of several calls over two minutes.
2. **The case.** The orphan list, `process_crontab()`, `overwrite_database()`, `link_user()`, `unlink_user()` and
   `find_user()` are the project's code, unchanged. Stand-ins: `getpwnam()` answers from the input, the crontab
   file is always readable and never changes, `load_user()` makes a user with its two names. The harness plays
   crond's start and its next two minutes in the order of the main loop (`check_orphans()`, then a reload if
   the input says so). Inputs: `lookups`, bit i says whether lookup i finds the owner; `reloads`, bit t says
   whether minute t has a reload. So the model checker tries every pattern of failing and succeeding lookups
   and every placing of the reloads. One assertion after each minute, `database.one_copy_of_a_crontab`: the
   database holds the one crontab file at most once. Allocation failure is part of the model.
3. **The suite**, [`suite-2026-12-21.json`](suite-2026-12-21.json):

   | control | expected | verdict | properties |
   |---|---|---|---|
   | original | counterexample | counterexample, 1 witness confirmed by the native replay | 929 |
   | fixed | complete | complete | 932 |
   | fixed with a contradictory assumption | vacuous | vacuous | 922 |
   | fixed with the loop bound cut to 1 | incomplete or vacuous | vacuous | 924 |

   The witness, found by the model checker and not written by hand: `lookups = 0xffffff7a`, `reloads = 1`.
   Read as events: at start the owner is not found (orphan). In the first minute `check_orphans()` finds the
   owner, `process_crontab()` asks again and does not (orphan again), and the reload of that minute does:
   the crontab is loaded and the orphan entry stays. In the second minute `check_orphans()` finds the owner
   and links the second copy.
4. **The real code over many inputs**, [`sample-2026-12-21.json`](sample-2026-12-21.json): the same harness run
   natively on 200,000 drawn inputs. The original fails 591 of them, the fixed version none.
5. **The published-case check** (`native_fixture_check.py`, the command of the `native gate` workflow): the four
   rows come back the same, the `complete` verdict has a checked LRAT proof, and the original's formula has a
   solution.

Three things went wrong on the way, all in the case and none in cronie: the stand-in for `load_user()` did not
check `strdup()`, which the model checker reported at once because allocations may fail there; the harness did
not reset its lookup counter, so the native run of 200,000 inputs in one process saw only the first input's
pattern and reported no failure for the original; and a harness that ended with a loop was called vacuous,
because the gate's check that the end can be reached sat behind the loop's exit.

## Outside the case: the real crond

`crond -n -m off -x load`, built from the revision above and from the fixed file, in a bubblewrap sandbox
with one user crontab (`* * * * *`, the job appends a line to a file). `getpwnam()` is wrapped with
`LD_PRELOAD` so that the first two lookups of the owner find nothing, and a file is written to `/etc/cron.d`
20 seconds after the start.

| minute after the start | original | fixed |
|---|---|---|
| 1 | 1 run | 1 run |
| 2 | 2 runs in the same second, two process ids | 1 run |
| 3 | 2 runs | 1 run |
| 4 | 2 runs | 1 run |

In both runs: lookup 1 (at start) not found, `ORPHAN (no passwd entry)` in the log; lookup 2
(`check_orphans()`) not found; lookup 3 (the reload) found; every later one found.

In a second run of the original, the file in `/etc/cron.d` was written again 3 minutes and 20 seconds after
the start: minutes 2 and 3 had two runs each, and from minute 4 on the job ran once. The reload keeps one copy
and frees the other.

cronie's own tests on the fixed tree (`CRONIE_TEST_CRONTAB=1 make check`): 4 of 4 pass.

## Run it again

```bash
python3 t/native_case.py t/native_fixtures/cronie-orphan-duplicate --suite --cbmc cbmc --solver cadical --out /tmp/cronie-case
python3 t/native_sample.py t/native_fixtures/cronie-orphan-duplicate --variant original --count 200000 --out /tmp/cronie-sample
```

`original.c` and `fixed.c` are cronie's `src/database.c` (ISC license, notices kept) before and after the change.
