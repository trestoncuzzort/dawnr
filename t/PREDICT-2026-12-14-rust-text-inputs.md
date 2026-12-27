# A text function compared on the characters and texts of its file; registered before the kept twins are held again

Registered 2026-12-14 15:58Z, before any twin of a kept run has been compared again with the changed comparison.

## What was found

Reading the 14 twins of the second run of Qwen4-35B-A3B (`t/PREDICT-2026-12-14-rust-ask-again.md`, "Result") found
one that is not its function: `infix_to_postfix` was shown with a program that returns its text unchanged.

The comparison (`t/verify_probes.py`) had held the program to the function on three kinds of input: the examples,
its drawn inputs, and inputs built from the integers written in the source (`t/python_seeds.py`). A drawn text is a
short sequence of small integers, and those read as control characters; the mined integers go into the same draws.
`infix_to_postfix` returns an error on every character that is not a letter, a digit, an operator or a bracket, so
the drawn inputs were set aside and the texts left to compare were of letters and digits, where the function does
return its text unchanged. No compared input held an operator or a bracket.

It is reproduced on a function written for the test, which moves every plus sign behind the letters and digits and
returns an error on anything else (`PLUSES_LAST` in `t/test_verify_rs.py`). At `6fe2b92f`, the commit before the
change, the test `test_a_twin_that_returns_its_text_is_refused_on_a_character_the_function_names` of `78bb3f0e`
fails: the program that returns its text is shown, "matched it on 11 compared inputs".

A first idea was tried before any code was written and did not hold. With the code of `+` added to the integers
mined from that function the pair was still shown: the sign then stood alone, where both answer `+`, or among
control characters, where the function answers nothing. It has to stand beside a letter.

## What changed

Commits `78bb3f0e` and `43d3918c` (what an independent reading of the first found). For a function in another
language that takes a text, the comparison also tries what is written in its file:

- every text literal of the file, whole: the function's own first, then the rest, which are mostly its tests
  (at most 48, none over 64 characters);
- every character written in it, at most 16 (the function's character literals, the two neighbours of a character
  it compares by order, then by turns the signs in its text literals and the character literals of the rest of the
  file), set inside, before and behind the text of an example, and alone. The other parameters stay as in that
  example, which the function is known to answer.

At most 96 inputs are added to a comparison, of at most 384 tried. The questions and the examples the model sees
are the same, so a run asks what it asked before. A fuzzer is given the tokens its target reads in the same way, as
a dictionary (https://llvm.org/docs/LibFuzzer.html#dictionaries); the places, their order and the limits are
dawnr's own rule. The Python route is not changed and has the same gap: it mines integers only.

## What is measured

The three kept runs showed 34 twins of 20 functions: 6, 14 and 14
(`release/evidence/verify-rs-run-2026-12-12-command-a`, `verify-rs-run-2026-12-14-qwen4` and
`verify-rs-run-2026-12-14-qwen4-ask-again`; `t/test_verify_rs_recompare.py` holds the counts). Each is held against
its function again by `t/verify_rs_recompare.py`: the function is read and compiled as `dawnr verify FILE.rs` does,
with the examples of its record, and the recorded program is compared with it by the comparison as it stands at the
head of the branch. No model is asked and no prover runs: a proof is of the program against its specification and
does not depend on the inputs compared.

From the repository's root on the provers' machine, with the collection at the commit of the runs (`976f1cdc`):

```bash
mkdir -p ~/recompare && python3 t/verify_rs_recompare.py --src ~/corpora/thealgorithms/src release/evidence/verify-rs-run-2026-12-12-command-a release/evidence/verify-rs-run-2026-12-14-qwen4 release/evidence/verify-rs-run-2026-12-14-qwen4-ask-again --json ~/recompare/now.jsonl | tee ~/recompare/now.txt
```

## What was known before

Seven of the 34 twins are of the four functions that take a text; the other 27 are of functions with no text
parameter, for which the comparison's code is what it was. What the change reads for the four, from the public
files at that commit, without running them:

```bash
python3 -c 'import sys; sys.path.insert(0, "t"); import rust_read; c, t, _ = rust_read.text_seeds(open(sys.argv[1], encoding="utf-8").read(), sys.argv[2]); print(len(c), c, len(t), t)' ~/corpora/thealgorithms/src/math/infix_to_postfix.rs infix_to_postfix
```

| function | file | twins kept | compared inputs then | set aside then | characters read | texts read |
|---|---|---:|---:|---:|---:|---:|
| `infix_to_postfix` | `math/infix_to_postfix.rs` | 1 | 11 | 221 | 8 | 25 |
| `reverse` | `string/reverse.rs` | 3 | 54 | 0 | 0 | 11 |
| `caesar` | `ciphers/caesar.rs` | 2 | 314 | 0 | 3 | 21 |
| `is_isomorphic` | `string/isomorphism.rs` | 1 | 206 | 0 | 0 | 11 |

For `infix_to_postfix` the eight characters are `+ - * / ^ ( )` from the function and `#` from its tests, and the
texts are the inputs and the expected answers of its 14 tests, `x`, `x+y`, `xy+` first. The file's test
`simple_sum` expects `xy+` for `x+y`. `caesar` names no character itself: `z`, `a` and `A` are in a constant and in
the helper it calls, so they are read from the rest of the file.

In none of the three runs did the comparison pass over a program for want of answered inputs (no record holds
"too few to compare"), so the change could not have added a twin to them.

## Predictions

- **P1, the wrong twin is refused.** `infix_to_postfix` is refused, and the input named is `x+y`, where the program
  answers `x+y`. Agreement or an abstention proves it wrong. A refusal at another input is a refusal, and is
  reported as it came.
- **P2, the other six twins of text functions agree again**, each on more compared inputs than its record gives.
  Point guesses, from the texts and characters above set against the inputs each record lists under `probes`:
  `reverse` 64 (its 11 texts less `a`, which is an example), `caesar` 375 (21 texts and 3 characters in the places
  of its examples, 69 inputs of which 61 are new), `is_isomorphic` 228 (11 texts in each of its two parameters). A
  refusal or an abstention of any of the six proves it wrong. Each would be read by hand, program beside function
  at the input named, before anything is concluded: it is either a second wrong twin or a fault in the new inputs.
- **P3, the other 27 are untouched.** Each agrees again with the count of compared inputs and of inputs set aside
  that its record gives. Between the two earlier runs and now the sandbox was made harder (`d5a8f1d9`, `17f2aa22`)
  and nothing else in what the comparison runs; since the third run nothing but this change. Another verdict or
  another count for any of them proves it wrong.
- **P4, nothing breaks.** All 34 are compared (no "NOT COMPARED", no traceback), and the command's exit code is 1.

## What this run cannot tell

- It holds each shown twin to the comparison and to nothing else. A twin refused now would have been refused in its
  run, and the run would have gone on to that function's other replies; what it would then have shown is not
  known. A run's count of twins falls by the twins refused here at most, and is not counted afresh.
- It says nothing of text functions outside the 20: whether a program that agreed there was shown depends on the
  provers, and no such program is kept.
- The inputs added are only as good as what the file holds. A function that tells characters apart by a class
  (`is_alphanumeric`), with no character written and no test in its file, gets none.
- A function of two texts gets each written text in one parameter at a time; the pairs its tests hold are not
  rebuilt. A text inside a list, a tuple or an `Option` gets none. Byte literals are not tried as numbers in a list
  of bytes. Texts in doc comments are not read.

## Note of 2026-12-14 19:37Z, before the run: one more change is in the code the run will use

Written after the registration and before any twin has been compared again. Nothing above is changed.

Two commits have come since:

- `48a059b5` adds a test of `t/verify_rs_recompare.py` (a record made by the command's own route is compared
  again on the inputs it was compared on) and changes no code.
- `825fd332` changes the sandbox that runs a function: its filter also refuses the system calls that make a
  process or a thread (`clone`, `fork`, `vfork`, `clone3`). Run as root, a function could start both, since the
  kernel does not apply the limit on their number to root
  (https://man7.org/linux/man-pages/man2/getrlimit.2.html).

P3 says that since the third run nothing but the text inputs changed in what the comparison runs. That was so at
the registration and is not so of the code now. What is expected of the sandbox's change in this run: nothing. On
the provers' machine the command runs as a user who is not root, where both calls already failed by the limit, so
no function's answer should differ, and P1 to P4 stand as written. If a twin of the 27 comes out with another
verdict or another count, this change is the first thing to rule out, by holding that twin again at `48a059b5`.

## Result, 2026-12-14 23:30Z

The registered command ran once on the provers' machine, from 23:30:25Z to 23:30:36Z, with the code at `0d24773e`
and nothing changed in the tree, as a user who is not root (`rustc` 1.97.1, bubblewrap 0.9.0). Its exit code was 1.
What it wrote and printed is kept in `release/evidence/verify-rs-recompare-2026-12-14/`, and the numbers below are
counted from there by:

```bash
python3 t/verify_rs_recompare.py --read release/evidence/verify-rs-recompare-2026-12-14/now.jsonl
```

`--read` runs nothing and was added to the script after the run: it prints the kept lines again and sums them by
kind. `t/test_verify_rs_recompare.py` holds the numbers of this section to the kept files, and the kept rows to the
34 twins of the three runs and their records.

```
Twins held again: 34. Agree: 33. Refused: 1. Abstained: 0. Not compared: 0.
With text inputs: 7. Agree: 6, on more compared inputs than the record: 6. Refused: 1. Abstained: 0.
Without: 27. Agree: 27, on the record's compared inputs and inputs set aside: 27. Refused: 0. Abstained: 0. Not compared: 0.
```

The seven twins of the four functions that take a text, a function a line (the twins of one function came out the
same):

| function | twins | compared inputs, record | now | set aside, record | now | text inputs tried | added |
|---|---:|---:|---:|---:|---:|---:|---:|
| `infix_to_postfix` | 1 | 11 | 34, and refused | 221 | 240 | 96 | 96 |
| `reverse` | 3 | 54 | 64 | 0 | 0 | 11 | 10 |
| `caesar` | 2 | 314 | 375 | 0 | 0 | 69 | 61 |
| `is_isomorphic` | 1 | 206 | 228 | 0 | 0 | 22 | 22 |

The characters and texts read for each are those of the table under "What was known before".

- **P1 held.** `infix_to_postfix` is refused, and the input named is `x+y`, where the program answers `x+y`. The
  record has 11 inputs answered as the program answers and 221 set aside; with the 96 added there are 34 and 240.
  Taking the inputs before the added ones to be the record's (the comparison's report of them is the same), 23 of
  the 96 are answered as the program answers, 19 are set aside, and on the other 54 the two answer differently.
- **P2 held**, and the three point guesses with it: 64, 375 and 228. None of the six was refused or ended in an
  abstention, so none had to be read by hand again.
- **P3 held.** Each of the 27 agrees again on the count of compared inputs and of inputs set aside that its record
  gives. For all 34 the comparison's report of the inputs built from integers is also the one in the record.
- **P4 held.** All 34 were compared, and the exit code was 1.

Two more runs of the same command followed, as controls. Once more at `0d24773e`, and once at `48a059b5`, the
commit before the sandbox's change that the note above names, the command wrote the same lines and the same rows,
byte for byte. So the output did not vary from run to run, and the sandbox's change moved nothing in it, which is
what the note expected.

What this is worth, and what it is not:

- **The twin that a reading by hand found wrong is the one refused, and no other of the 34 is.** The six right
  twins of text functions are held to more inputs than before and still agree.
- **P1 was not a blind test.** The change was built on this function after its twin was read, and the same case was
  reproduced on a function written for the test. Its refusal here shows the change does on the real file what it
  was built to do. It does not show how many wrong twins of text functions the comparison lets through in general:
  the kept runs hold four such functions, and the limits listed under "What this run cannot tell" stand.
- **The counts of the kept runs stand as their runs made them.** The second run of Qwen4-35B-A3B showed this twin
  by the answers route, so it is in both of that run's counts (10 without asking again, 14 with). With the
  comparison as it is now that reply would have been refused and the run would have gone on to the function's other
  replies; what it would then have shown is not known. Each count would be lower by one at most.
- **The Python route has the same gap and is not changed.**

## Read again, 2026-12-15 00:25Z

Nothing above is changed. A second reading counted every number of the result again from the kept files with a
script of its own: the 34 rows against the records of the three runs, the three lines, the table, the split of the
96, and each prediction as it is worded. It found each as written. It also found two things said above with
nothing kept to check them by, and four smaller ones.

- **The two control runs left no file in the repository.** The same was done again on 2026-12-15 from 00:22Z with a
  record kept, `release/evidence/verify-rs-recompare-2026-12-14/controls.txt`: the command at `48a059b5`, at
  `0d24773e`, at `c7d06f2f`, which added `--read`, and at `d94cfa27` (below), each in a checkout of its own. All
  four ended with exit code 1 and wrote and printed the bytes kept. The record has the sha256 of each, a test holds
  them to the kept files, and the folder's README has the lines that made it.
- **The run did not write down the collection's commit.** Read on the machine on 2026-12-15, it is `976f1cdc`, the
  newest entry of the collection's reflog is the checkout of 2026-12-12 that put it there, and no file in it is
  changed (the same record). The run's times and exit code are kept now as its wrapper wrote them (`state.txt` in
  that folder). The user and the tools named above were noted by the wrapper in a file that names the machine's
  folders and is not kept; the record gives them as read again.
- **"No other of the 34 is" refused says less than it may seem to.** 27 of the other 33 are twins of functions
  with no text parameter, which the added inputs do not reach: P3 called them untouched before the run. What speaks
  for the change refusing no right twin is the six twins of three functions, which the sentence after it names.
  The pull request's text and comment and `docs/COMMANDS.md` named the 33 without that; they now name the six.
- **`34 compared inputs` in the refused twin's line is not the count of inputs it was held to.** It counts the
  inputs its program answered as the function did. The folder's README now says what the two numbers of a line
  count.
- **The test named above holds the numbers of this section as they are written again in the test.** It does not
  read this file: a number changed here would fail no test.
- **`--read` took `--edition` and did nothing with it.** It refuses it now (`d94cfa27`). What a run does is as it
  was: the fourth run of the record is at that commit.

Left as it is: under `--read`, a path that does not exist ends in Python's traceback, as a wrong run folder does
in a run.
