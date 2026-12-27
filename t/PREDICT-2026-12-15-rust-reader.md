# What the Rust body reader reads and how many readings agree with compiled Rust; registered before either count

Registered 2026-12-15 12:40Z, before `t/lift_rust.py` has been run on any file of the collection.

## What is counted

`t/lift_rust.py` reads the body of a plain Rust function by rule and writes it as a `t` program, or refuses by
name. Nothing in it is a model. Two counts are made on one collection,
[TheAlgorithms/Rust](https://github.com/TheAlgorithms/Rust) at commit `976f1cdc` (MIT licence), its `src` folder:
421 files and 731 free functions outside tests by the count of 2026-12-12 (`t/PREDICT-2026-12-12-rust-verify-posing.md`).

- **Count A, reading only.** Every free function that `rust_read.functions` lists is read by `lift_rust.read`
  from the grammar helper's tree of its file: Dafny text, or the first refusal. Nothing is compiled or run, so this
  count is made on a desk machine. It says what the rules read, not whether a reading is right.
- **Count B, the count** (`t/lift_rust_census.py`, to be written). Each function goes through the stages in order
  and stops at its first refusal: `signature` (`rust_read.read_function` refuses), an adapter (the function is
  posed with `i64` for a type parameter, with a changed `&mut` argument in the answer, or with an error result left
  out: the reader does not read those), `syntax`, `reader`, `lifter` (Dafny and t/lifter.py make a `t` task of the
  text), `compile` (the file compiles alone in the sandbox, rustc 1.97.1, overflow checks on) and `compare`
  (t/lift_check_rust.py: the `t` program is run beside the compiled function on up to about 600 inputs; `agrees`,
  `disagrees`, `too few answered` or `signature differs`). Only `agrees` is a reading that is kept.

## What was known before

- The count of 2026-12-12 on the same commit (signatures only, t/verify_rs_census.py): 731 functions; 306 posed;
  refused at the signature 332 (`type not read` 163, `float` 139, `fixed-size array` 16, `not a plain function` 5,
  `reference inside a collection` 4, `returns nothing` 3, `optional argument` 2); one function whose name repeats
  in its file; and after the signature read 92 (`does not compile alone` 31, `answered fewer than two inputs` 28,
  `does not compile, alone or with i64` 17, `no parameter` 11, `examples are not values t holds` 5). Of the 306
  posed, 115 were posed with an adapter (63 generic, 58 with a `&mut` argument, 30 with an error result; some with
  two).
- A reading-only count of 2026-12-11 with the Verus reader on the same commit: 529 free functions seen in 328
  files; first refusals generics 107, a datatype 92, a float 87, a `&mut` parameter 41, a tuple 32, a map 11, a
  fixed-size array 9; 138 signatures made only of integers, booleans and sequences.
- A practice pass of this reader over the 2,657 source files of the grammar helper's own dependencies, which are
  not a measured collection: 8,731 functions, 1 read, 7,082 refused first because the file imports from its own
  crate. Library files do that; the files of this collection are mostly whole algorithms, so that share is not
  expected here.
- What the rules refuse today: type parameters, floats, text, a struct, an enum, an `Option` or a `Result`, a map,
  a `&mut` parameter, an iterator or a closure, `match`, `loop`, `break`, `continue`, `vec![x; n]`, a bit
  operation, and a call to another function of the file or to the function itself.

## Predictions

- **PA1, count A, how many are read.** Between 10 and 45 of the functions are read to Dafny text (point guess
  20). About 190 of 731 should have a signature of integers, booleans and sequences alone (138 of 529 before); of
  those, few bodies stay inside what the rules read: no `vec![0; n]`, no `break`, no iterator, no call to a helper
  and no recursion. Fewer than 10 or more than 45 proves it wrong.
- **PA2, count A, the three largest first refusals, in order:** `generics`, `datatype`, `float`. The earlier
  reading-only count had them in that order, and this reader also meets a signature before a body. The nearest
  rivals are `string` (that count's reader did not name text apart) and `import`. Any other three, or another
  order, proves it wrong.
- **P4, count B, how many agree.** Between 3 and 30 functions end as `agrees` (point guess 10): about half of what
  PA1 expects, after the lifter (a `while` loop whose measure Dafny cannot find), files that do not compile
  alone (24 of 228 files before) and functions that answer too few inputs. Fewer than 3 or more than 30 proves
  it wrong.
- **P5, count B, no wrong reading.** No function ends as `disagrees`. One that does, and that is not explained
  by a fault of the reader that is fixed, with a test, before the count is reported, proves it wrong. Every
  `disagrees` row is read and reported whichever way it goes.
- **P6, count B, the three largest refusals of the stage `reader`, adapters aside, in order:** `string`,
  `iterator`, `datatype`. Stage 1 reads text and a returned `Option`, so those functions reach the reader and stop
  at their signature; among bodies an iterator is the most common thing the rules do not read. The nearest rivals
  are `vec-repeat` and `bitvector` (the 23 functions of `bit_manipulation` all pass the signature). Any other
  three, or another order, proves it wrong.
- **P7, count B, the signature stage.** 398 functions pass it: 731 less the 332 refused at the signature and the
  one repeated name. The plan for this stage wrote the sum as posed plus three of the later refusals, which is
  393; the five `examples are not values t holds` are also refused after the signature is read, so the number
  registered here is 398. Any other number proves it wrong.

What each outcome changes: count A decides which rules are written next, by how many functions one rule alone
would add. A `disagrees` in count B that is the reader's fault stops everything else until it is fixed. A low P4
with a high PA1 points at the lifter or at compiling a file alone, not at the reader.

## Count A, result, 2026-12-15 12:32Z

Run one minute after this file was committed (`d9a18bbf`, 12:31Z), from that commit, on a desk machine (Ubuntu
under WSL, Python 3.12.3, rustc 1.97.1). The record, the scripts that made it and the full tables are in
`release/evidence/rust-reader-2026-12-15/count-a/`. 421 files and 731 free functions outside tests, every file
read; no fault of the reader (the reading is the same with its self-checks on, and nothing was raised).

- **PA1: wrong.** 6 functions are read, below the bar of 10 (point guess 20): `gcd` in two files of `ciphers`,
  `fibonacci`, `square_pyramidal_number`, `eq_s` and `initialize_z_array_from_previous_match`. Few bodies stay
  inside the rules. Counted over every refusal of a function, not only its first, a method of the standard library
  that no rule reads is met in 373 functions, a datatype in 279, an iterator in 274 and a call to another function
  of the file in 230.
- **PA2: wrong.** The three largest first refusals are `string` (117), `generics` (102) and `float` (93).
  `datatype` (71) is fifth, after `import` (79): both rivals named above came out ahead of it.

What it changes: no rule alone frees more than 13 functions (`calls-other-method` 13, `bitvector` 11, `float` 9,
`std-method` 7), and 71 of the 724 refused functions have a single reason. The order of the next rules is taken
from the table "one rule alone" and from the sets of rules read together in the evidence folder, not from the
first refusals. The grammar helper stopped on the two files of the collection that use a negative number as a
pattern; their 5 functions are `not-parsed`. That fault is described in the evidence folder and is not fixed yet.

## Count B, result, 2026-12-19 21:13Z

Run from commit `9b488f8a` on a desk machine (Ubuntu under WSL, Python 3.12.3, rustc 1.97.1, Dafny 4.11.0). The
record is in `release/evidence/rust-reader-2026-12-19/count-b/`. The reader's rules are those of count A. Two things
changed in between: the grammar helper's fault on negative numbers is fixed, and `lift_rust.lift` was written, which
this count needs.

- **P4: right.** 5 functions agree with the compiled function (3 to 30 was registered, point guess 10). The sixth that
  is read is in a file that does not compile alone. The lifter refused none.
- **P5: right.** No function ends as `disagrees`.
- **P6: wrong.** The three largest refusals of the reader, adapters aside, are `string` (69), `import` (23) and
  `calls-other-method` (18). `iterator` (7) and `datatype` (10) are lower.
- **P7: wrong.** 387 functions pass the signature, not 398. The 11 functions that take no parameter are refused there
  too; the count of 2026-12-12 listed them among the refusals after the signature, and the sum above followed it.

What it changes: the readings that reach the comparison are right on every input tried, so the next work is reach. The
rules that free the most functions alone are a call to another function of the file (13) and the bit operations (11).
