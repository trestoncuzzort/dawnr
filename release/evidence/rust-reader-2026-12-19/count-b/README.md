# Count B: how many readings of a Rust body agree with the compiled function, 2026-12-19

The output of the second count registered in `t/PREDICT-2026-12-15-rust-reader.md` (P4 to P7).
`t/lift_rust_census.py` took every free function outside tests of
[TheAlgorithms/Rust](https://github.com/TheAlgorithms/Rust) at commit `976f1cdc` (MIT licence), `src` folder, through
the reader, the lifter, the compiler and the comparison, and stopped at the first refusal. No model was asked.

It ran on a desk machine (Ubuntu under WSL, Python 3.12.3, rustc 1.97.1, Dafny 4.11.0) and took 6 seconds.

- `census.json`: one row per function, with the stage that stopped it and every refusal of the reader.
- `run.json`: the command, the commit of the code, the commit of the collection, and the sha256 of every file the run
  wrote. The `lifted/` files it names are not kept here; counting again writes them.

To count again, in a clone, with the grammar helper built (`python3 t/rust_syntax.py --build`) and Dafny installed:

```bash
python3 t/lift_rust_census.py FOLDER/src --out DIR --jobs 4
```

Five runs, from two commits and with one, two and four jobs, gave the same `census.json`, byte for byte.

## The count

421 files, 731 free functions outside tests. **5 functions agree with the compiled Rust, and none disagrees.** The
reader reads 6; the sixth, `gcd` in `ciphers/affine_cipher.rs`, is in a file that needs the crate `rand` and does not
compile alone. Its Dafny text is the same as that of the `gcd` that agrees.

| function | inputs both answered, all equal | inputs where Rust gave no answer |
|---|---:|---:|
| `gcd`, `ciphers/rsa_cipher.rs` | 441 | 0 |
| `eq_s`, `searching/moore_voting.rs` | 304 | 0 |
| `initialize_z_array_from_previous_match`, `string/z_algorithm.rs` | 88 | 429 |
| `fibonacci`, `dynamic_programming/fibonacci.rs` | 69 | 35 |
| `square_pyramidal_number`, `math/square_pyramidal_numbers.rs` | 54 | 11 |

"Agrees" is a test on these inputs and no proof. Where Rust gives no answer (a panic, an overflow), nothing is claimed.

| stopped at | functions |
|---|---:|
| the signature | 343 |
| an adapter: type parameters 83, an error result 50, a `&mut` parameter 26 | 159 |
| the reader | 222 |
| the compiler | 1 |
| an earlier function has the name | 1 |
| nothing: agrees | 5 |
| all | 731 |

The reader's most common first refusals: `string` 69, `import` 23, `calls-other-method` 18, `std-method` 16,
`bitvector` 13, `datatype` 10.

## One rule alone

The functions whose every refusal of the reader has one reason, so that one rule would leave them with none. It is an
upper bound, as in count A: a refused piece is not walked further.

| reason | functions |
|---|---:|
| `calls-other-method` | 13 |
| `bitvector` | 11 |
| `std-method` | 7 |
| `match` | 5 |
| `import` | 3 |
| `const`, `exec-signed-div`, `vec-repeat` | 2 each |
| `panic`, `pattern` | 1 each |

The 159 functions that stop at an adapter are not in this table, because the reader is not asked about them. Count A
asked: `generics` alone would free 4 functions and `mut-ref-param` 1.
