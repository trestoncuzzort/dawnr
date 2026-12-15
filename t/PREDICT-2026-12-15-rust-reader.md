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
