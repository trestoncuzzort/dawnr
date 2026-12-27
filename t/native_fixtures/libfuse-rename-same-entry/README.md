# libfuse: a rename of an entry to itself waits for a lock it holds itself, and is never answered

| | |
|---|---|
| Project | [libfuse/libfuse](https://github.com/libfuse/libfuse) |
| Function | `fuse_lib_rename()` in `lib/fuse.c`, with `get_path2()` and `try_get_path2()` |
| Revision | `12de0f60f9ab7eb2a9f8d84e1d1effcb52da954b` (master on 2026-12-21) |
| Found by | a user: [libfuse issue 1686](https://github.com/libfuse/libfuse/issues/1686), reported for libfuse 3.17.2 and sshfs 3.7.3 with the cause and a script. Not by dawnr |
| Sent upstream | not yet |
| Run on | 2026-12-21, CBMC 6.11.0, GCC 13.3.0, x86-64 |

## The defect

The high-level library keeps one node for each entry the kernel has looked up, and a request locks the nodes
of its path before it calls the file system. A rename locks two paths: `try_get_path2()` locks the source
entry for writing, then asks for the target. When the target is the same entry, the second `try_get_path()`
finds the lock the first one took and returns `-EAGAIN`. The request is put on the wait queue. Each time
another request gives its locks back the queue is tried again, with the same result. The rename is never
answered, and the process that called `rename()` stays in the kernel until the connection is aborted.

The kernel answers a rename of a file to itself without asking the file system. It does send one when it
holds two dentries for the entry, which the report shows: with `example/passthrough` and a file whose type
changes underneath the mount, and in a stress test of sshfs where the remote side changes files.

## What dawnr did, in the order it happened

1. **The scan did not list it.** [`scan-2026-12-21.json`](scan-2026-12-21.json): of the 245 functions of
   `lib/fuse.c` the scan drafted 11 and refused 234. Every function of the path locks is refused for "takes a
   pointer to an aggregate (f: struct fuse)". `fuse_lib_rename()` is refused for "takes an aggregate by value
   (req: fuse_req_t)", which is the wrong reason: `fuse_req_t` is a pointer to a structure. No candidate. The
   one drafted function with a failing trace, `fuse_create_context_key()`, fails on a limit of the model
   checker ("destructors are not yet supported") and was not listed. The lead was the user's report.
2. **The case.** `unlock_path()`, `try_get_path()`, `try_get_path2()`, `queue_element_wakeup()`, `get_path2()`,
   `free_path2()` and `fuse_lib_rename()` are the project's code, unchanged. The harness builds a table of
   three looked-up entries, "a", "b" and "c", hung in the root and in each other in every possible way, with
   nothing locked, and sends one RENAME: any source and target directory, any source and target name among
   the three and one that has no node, with and without `RENAME_EXCHANGE`, an open target, `hard_remove`, and
   a file system that refuses. Three assumptions state what the kernel does before it sends a rename: the
   source exists; the source is not the target's directory or one above it; the target is not the source's
   directory or one above it. `wait_path()` is a stand-in: it tries the queue once more, and since nothing
   else holds a lock, a try that fails means every try will. Three assertions: the request does not wait for
   its own lock, it is answered once, and it gives every lock back.
3. **The suite**, [`suite-2026-12-21.json`](suite-2026-12-21.json):

   | control | expected | verdict | properties |
   |---|---|---|---|
   | original | counterexample | counterexample, 1 witness confirmed by the native replay | 559 |
   | fixed | complete | complete | 559 |
   | fixed with a contradictory assumption | vacuous | vacuous | 556 |
   | fixed with the loop bound cut to 1 | incomplete or vacuous | vacuous | 557 |

   The witness, found by the model checker and not written by hand: "c" hangs in "b", and the request renames
   entry "c" of directory "b" to entry "c" of directory "b" (`shape = 0xdc`, `olddir = newdir = 2`,
   `oldname = newname = 2`, `options = 4`). Only `rename.does_not_wait_for_its_own_lock` fails.

   The complete verdict says more than "the reported request is answered": with the change, no rename that
   the kernel can send to a table of this size waits for itself, and each one gives back every lock.
4. **The real code over many inputs**, [`sample-2026-12-21.json`](sample-2026-12-21.json): the same harness run
   natively on 200,000 drawn inputs. The assumptions refuse 172,453 of them. Of the 27,547 others the original
   fails 3,310 and the fixed version none.
5. **The published-case check** (`native_fixture_check.py`, the command of the `native gate` workflow): the four
   rows come back the same, the `complete` verdict has a checked LRAT proof, and the original's formula has a
   solution. It takes about 4 minutes and 3.7 GB.

One thing went wrong on the way, in the case and not in libfuse: with `add_name()`, which writes the text of
a path into a buffer, the model checker ran out of memory (4 GB) before it had found the loop bounds. The
text of the paths plays no part in the locks, so `add_name()` is a stand-in that leaves the buffer alone.

## Outside the case: a mounted file system

The script of the report (a file under the mount flips between a regular file and a symbolic link while
another thread calls `rename(f, f)` on it), against `example/passthrough` built from the revision above and
from the fixed file. Ubuntu 24.04, kernel 7.0.

| | runs | result |
|---|---|---|
| original | 3 | each hangs within seconds, after 5649, 1953 and 10895 calls of `rename()`. The first RENAME request for the entry itself that reaches the library is not answered. After that the file system does not end on SIGTERM |
| fixed | 3 | 60 seconds each without a hang (686671, 456009 and 456795 calls). In the two runs that counted them, 80 and 84 such requests reached the library and were answered |

## Run it again

```bash
python3 t/native_case.py t/native_fixtures/libfuse-rename-same-entry --suite --cbmc cbmc --solver cadical --memory-limit-mb 6144 --out /tmp/libfuse-case
python3 t/native_sample.py t/native_fixtures/libfuse-rename-same-entry --variant original --count 200000 --out /tmp/libfuse-sample
```

`original.c` and `fixed.c` are libfuse's `lib/fuse.c` (GNU LGPL version 2, notice kept) before and after the change.
