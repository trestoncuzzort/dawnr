# How many Rust functions `dawnr verify` can pose; registered before the count is run

Registered 2026-12-12 03:50Z, before `t/verify_rs_census.py` has been run on any collection.

## What is counted

`dawnr verify FILE.rs` (t/verify_rs.py) holds a proved `t` program against a person's Rust function. Before any
model is asked, the function has to be posed: its signature read (t/rust_read.py), its file compiled alone with the
caller in the sandbox (t/rust_sandbox.py, rustc 1.97.1, overflow checks on), and at least two examples answered by
the function and read by the gate (verify_py.entry_for), chosen as `dawnr verify` chooses them. This counts posing,
not proving: no model and no prover runs.

The collection is [TheAlgorithms/Rust](https://github.com/TheAlgorithms/Rust) at commit `976f1cdc` (MIT licence),
421 Rust files in the count of 2026-12-11. The census reads its `src` folder. It is cloned into its own folder outside the repository; none of it is compiled or run
except through the census, inside the sandbox.

    python3 t/verify_rs_census.py ~/corpora/thealgorithms/src --json ~/census.json --jobs 8

Every free function outside tests is counted once: posed, or its first refusal.

## What was known before (a count made on 2026-12-11, reading only)

The Verus reader dawnr already had was pointed at the same commit. Nothing was compiled. It read 328 of the 421
files and saw 529 free functions in them. 138 of the 529 have a signature made only of integers, booleans and
sequences, with no generics. By first refusal: generics 107, a datatype 92 (of which a returned `Result` 32 and a
returned `Option` 15), a float 87, a `&mut` parameter 41, a tuple 32, a map 11, a fixed-size array 9, and the rest
stopped in the body, which posing does not read.

The reader counted here takes more than that one: a generic function is posed with `i64`, a returned `Option` or
`Result` is read, a `&mut` argument comes back as part of the answer, tuples and text are read. It still refuses a
float, the person's own types, maps, a fixed-size array and a character. It reads the function's signature only, so
none of the body refusals above apply. New losses come after reading: a file that does not compile alone (it uses
another module of the crate or another crate), and a function that answers fewer than two inputs.

## Predictions

- **P1, how many are posed.** At least 30% and at most 50% of the free functions counted are posed (point guess
  38%). From the count above: about 55% of signatures read once generics, `Option`, `Result`, `&mut` and tuples are
  taken, less the files that do not compile alone and the functions that answer too few inputs. Fewer than 30% or
  more than 50% proves it wrong.
- **P2, the largest refusal.** `float` is the largest single refusal. It was 87 of 529 before and nothing here reads
  a float. Any other label with more functions than `float` proves it wrong; the closest rivals are expected to be
  `type not read` (the person's own types, maps, characters) and `does not compile alone`.
- **P3, files that do not compile alone.** At most 20% of the files holding a function whose signature is read do
  not compile alone, counting a file once if any of its functions has `does not compile alone` or `does not compile,
  alone or with i64`. The count above compiled nothing, so this one has no number behind it; it is a guess from the
  collection being a crate whose files are mostly whole algorithms. More than 20% proves it wrong.

What each outcome changes: the census decides nothing by itself. It says where the next reader work pays most: a
large `float` count argues for reading floats, a large compile count for posing a file together with the crate
modules it uses.
