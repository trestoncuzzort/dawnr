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
