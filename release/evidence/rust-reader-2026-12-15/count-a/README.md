# Count A: what the Rust body reader reads of a collection, reading only, 2026-12-15

The output of the first count registered in `t/PREDICT-2026-12-15-rust-reader.md` (PA1 and PA2), and the scripts
that made it. `t/lift_rust.py` read every free function outside tests of
[TheAlgorithms/Rust](https://github.com/TheAlgorithms/Rust) at commit `976f1cdc` (MIT licence), `src` folder. Nothing
was compiled or run, no Dafny ran and no model was asked: the count says what the rules read, not whether a
reading is right.

It ran on 2026-12-15 at 12:32Z, one minute after the prediction was committed (`d9a18bbf`, 12:31Z), from that
commit, on a desk machine (Ubuntu under WSL, Python 3.12.3, rustc 1.97.1), with the grammar helper built there. It
took 3 seconds.

- `count-a.json`: the record as the run left it. One row per function (`file`, `fn`, `outcome`, `detail`, every
  refusal of the reader in source order, the rewrites, and the Dafny text of a function that was read), the tables
  below, the details seen under each reason (the 40 most common), and the reader's faults (none). A line end was
  added at the end of the file after the run; nothing else in it was changed.
- `count-a.py`: the script that made the record. `count-a.sh`: its wrapper, which puts the collection at the pinned
  commit in its own folder and refuses to count when it is not there or has local changes. One long line of the
  wrapper was wrapped after the run; nothing else differs from what ran.
- `combos.py`: reads the record and prints the two tables under "Rules together" below.

To count again, in a clone's `t` folder, with the grammar helper built (`python3 t/rust_syntax.py --build`):

```bash
bash ../release/evidence/rust-reader-2026-12-15/count-a/count-a.sh /tmp/count-a.json
python3 ../release/evidence/rust-reader-2026-12-15/count-a/combos.py /tmp/count-a.json --k 3
```

## The count

421 files, 731 free functions outside tests, every file read. **6 functions were read.** 724 were refused by name,
and one is the second function of its name in its file (`other`, as in the count of 2026-12-12). No fault of the
reader: the reading is the same with its self-checks on, and nothing was raised.

The six: `gcd` in `ciphers/affine_cipher.rs` and in `ciphers/rsa_cipher.rs`, `fibonacci` in
`dynamic_programming/fibonacci.rs`, `square_pyramidal_number` in `math/square_pyramidal_numbers.rs`, `eq_s` in
`searching/moore_voting.rs`, and `initialize_z_array_from_previous_match` in `string/z_algorithm.rs`.

First refusal, the reason the reader meets first in a function:

| first refusal | functions |
|---|---:|
| `string` | 117 |
| `generics` | 102 |
| `float` | 93 |
| `import` | 79 |
| `datatype` | 71 |
| `mut-ref-param` | 40 |
| `file-macro` | 25 |
| `tuple` | 21 |
| `calls-other-method` | 18 |
| `std-method` | 16 |
| `char` | 14 |
| `bitvector` | 13 |
| `map` | 11 |
| `nested-unsigned` | 11 |
| `fixed-array` | 10 |
| `iterator` | 7 |
| `unread-type` | 7 |
| `vec-repeat` | 7 |
| **read** | **6** |
| `pattern` | 6 |
| `seq-of-bool` | 6 |
| `as-cast` | 5 |
| `match` | 5 |
| `not-parsed` | 5 |
| `std-call` | 5 |
| `unsafe` | 5 |
| `own-trait` | 4 |
| `assert` | 3 |
| `const` | 3 |
| `set` | 3 |
| `attribute` | 2 |
| `exec-signed-div` | 2 |
| `nested-item` | 2 |
| `panic` | 2 |
| `ambiguous-function` | 1 |
| `loop` | 1 |
| `other` | 1 |
| `unread-item` | 1 |
| `zero-returns` | 1 |
| all | 731 |

The first refusal says little about what a rule would gain, because most functions have several. Counted over
every refusal of a function, the reasons met in the most functions are: `std-method` 373, `datatype` 279,
`iterator` 274, `calls-other-method` 230, `std-call` 164, `float` 159, `closure` 156, `string` 156, `pattern` 142,
`const` 131, `generics` 130, `mut-ref-param` 125, `zero-returns` 97.

## One rule alone

A function is credited to a reason here when every refusal of it has that one reason, so a rule that read the
reason would leave it with none. This is an upper bound: a refused piece is not walked further, and more may sit
inside it.

| reason | functions with this reason and no other |
|---|---:|
| `calls-other-method` | 13 |
| `bitvector` | 11 |
| `float` | 9 |
| `std-method` | 7 |
| `match` | 5 |
| `not-parsed` | 5 |
| `generics` | 4 |
| `import` | 3 |
| `const`, `datatype`, `exec-signed-div`, `vec-repeat` | 2 each |
| `ambiguous-function`, `char`, `fixed-array`, `mut-ref-param`, `panic`, `pattern` | 1 each |

71 of the 724 have a single reason (5 of them `not-parsed`, the fault of the grammar helper described below). No
rule alone frees more than 13.

## Rules together

The 724 refused functions have 547 different sets of reasons. `combos.py` tries every set of up to three reasons
and counts the functions whose reasons all lie inside it (the same upper bound):

| reasons read together | functions left with no refusal |
|---|---:|
| `bitvector`, `calls-other-method` | 26 |
| `calls-other-method`, `float` | 22 |
| `calls-other-method`, `std-method` | 21 |
| `bitvector`, `calls-other-method`, `float` | 35 |
| `bitvector`, `calls-other-method`, `std-method` | 35 |
| `calls-other-method`, `float`, `std-method` | 34 |

Its greedy order adds, at each step, the reason that frees the most functions together with those already taken:
`calls-other-method` 13, `bitvector` 26, `std-method` 35, `float` 48, `datatype` 65, `const` 79, `generics` 91,
`match` 105, `import` 119, `string` 132, `std-call` 148, `iterator` 162, `closure` 203, `pattern` 233, `tuple` 259,
`as-cast` 282, `vec-repeat` 305. Several of these names stand for many rules (`std-method` is every method of the
standard library the reader does not read; `datatype` is every struct, enum, `Option` and `Result`), so one step
of this order is not one rule.

## A fault of the grammar helper that the count met

Five functions are `not-parsed`: the four of `data_structures/avl_tree.rs` and the one of
`graph/eulerian_path.rs`. The grammar helper stopped on both files (exit status 70, "internal error: entered
unreachable code" at `syn-serde-0.3.2/src/lit.rs:389`) and the reader refused every function of them, which is the
safe outcome. They are the only two files of the collection with a negative number as a pattern (`-2 =>` and
`(Side::Right, -1)` in the first, `-1 =>` in the second). `syn` 2.0.119 can read a negative number as one literal
with the minus sign in its text (`parse_negative_lit` in its `src/lit.rs`: `repr.insert(0, '-');`), and
`syn-serde` 0.3.2, which writes the tree, turns a literal's text back into tokens and expects the first to be a
literal (`to_literal` in its `src/lit.rs`), which `-` is not. The helper was not fixed when this count was made.

The helper stopped on a third file too, `math/elliptic_curve.rs`, which has `-1` as a generic argument. It has no free
function, so it has no row here.

Fixed on 2026-12-19: the helper writes a negative number as a minus and a number (`t/rust_syntax_helper/src/main.rs`).
Over the same collection, the same reader still reads 6 functions, and the other 726 rows are the same. The five have
reasons of their own now: `insert` and `remove` in `avl_tree.rs` are `generics`, `if-let` and `mut-ref-param`,
`take_min` is those three and `datatype`, `merge` is `calls-other-method`, `datatype`, `generics`, `reference` and
`std-method`, and `find_eulerian_path` is `datatype`, `pattern`, `std-call`, `std-method`, `tuple` and `vec-repeat`. To
count that way: `python3 t/lift_rust_census.py FOLDER --out DIR --reading-only`, which gives the 731 rows of this record
with the helper as it was.
