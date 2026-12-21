# nvme-cli: a thousands separator of more than one byte breaks the grouping of 128-bit numbers

| | |
|---|---|
| Project | [linux-nvme/nvme-cli](https://github.com/linux-nvme/nvme-cli) |
| Function | `uint128_to_str()` in `shared/uint128-util.c`, behind `uint128_t_to_l10n_string()` |
| Revision | `fdbd7dc9de32ab241f8e63e795da2d45d1842496` (master on 2026-12-21). The tags `v2.6` and `v2.11` carry the same lines |
| Sent upstream | [linux-nvme/nvme-cli#4557](https://github.com/linux-nvme/nvme-cli/pull/4557), 2026-12-21 |
| Run on | 2026-12-21, CBMC 6.11.0, GCC 13.3.0, glibc 2.39, x86-64 |

## The defect

`uint128_to_str()` writes a number from its last digit to its first and puts the locale's thousands separator in
front of a digit whenever `(sizeof(str) - idx) % (3 + cl)` is zero, with `cl` fixed at 1. That is a count of the
bytes written so far, and it is right only when the separator is one byte. In a UTF-8 locale whose separator is
longer (three bytes in glibc 2.39: U+202F NARROW NO-BREAK SPACE in `fr_FR`, `ru_RU`, `sv_SE` and `pl_PL`, U+2019 in `de_CH`)
the count is a multiple of four after every further digit, so every digit after the third gets a separator of
its own: 10 000 is printed as `1 0 000`. From 18 digits on, the function writes in front of its 60-byte static
buffer.

nvme-cli keeps the locale only with `--verbose` or `--human-readable`, so this is what a French, Russian,
Swedish or Polish user sees in `nvme smart-log --verbose` and `nvme id-ctrl --human-readable` for every
128-bit field of five digits or more (data units read and written, host commands, power-on hours, capacity).

## What dawnr did, in the order it happened

1. **The scan did not list it.** [`scan-2026-12-21.json`](scan-2026-12-21.json): `native_scaffold.py --scan` on the
   file drafted 2 of its 7 functions and refused the other 5, each with "takes an aggregate by value". The two
   candidates it did list (`le128_to_cpu`, `int128_to_double`) are the draft drawing a buffer shorter than the 16
   bytes every caller passes. So the defect was found by reading the function, not by the scan. Two things
   stood in the scan's way: a union passed by value, and behaviour that depends on the locale of the process.
2. **The case.** `localeconv()` is a stand-in that gives the separator the harness draws. Inputs: every number
   below 2^32 (up to 10 digits) and every separator of 0 to 3 bytes of any value. The one assertion,
   `l10n.grouping`, reads the result from its end: three digits, the whole separator, three digits, and so on,
   with one to three digits at the front. The model checker also checks every array index and pointer of the
   function. The limits are in `case.json` under `limitations`.
3. **The suite**, [`suite-2026-12-21.json`](suite-2026-12-21.json):

   | control | expected | verdict | properties |
   |---|---|---|---|
   | original | counterexample | counterexample, 1 witness confirmed by the native replay | 348 |
   | fixed | complete | complete | 348 |
   | fixed with a contradictory assumption | vacuous | vacuous | 342 |
   | fixed with the loop bound cut to 1 | incomplete or vacuous | vacuous | 345 |

   The witness: the number 8051842 (`0x7adc82`) with the three-byte separator `34 ff 80`. The original
   puts the separator after each of the first four digits; the replay under ASan and UBSan fails the same
   assertion.
4. **The real code over many inputs**, [`sample-2026-12-21.json`](sample-2026-12-21.json): the same harness run
   natively on 200,000 drawn inputs. The original fails 40,981 of them, the fixed version none. No draw was
   rejected.
5. **The published-case check** (`native_fixture_check.py`, the command of the `native gate` workflow): the four
   rows come back the same, the `complete` verdict has a checked LRAT proof, and the original's formula has a
   solution. On GitHub's runner the same:
   [run 50787131535](https://github.com/trestoncuzzort/dawnr/actions/runs/50787131535), 10 cases, 33 rows compared,
   none moved.

Two shapes of the case were given up before this one, because the model checker did not finish them: one that
compared every digit with a second division chain in the harness (no answer in 5 minutes for 10 digits), and one
over all numbers below 2^64 (stopped after 5 minutes without an answer). The digits themselves are therefore not checked here.

## Outside the case: the real locales and the real program

- **nvme-cli's own unit test** (`shared/tests/test-uint128-util.c`) with three rows added, `fr_FR.UTF-8` installed:
  on the original two rows fail (`got "1 0 0 0 000", want "1 000 000"`), on the fixed file all pass.
- **Against `printf("%'llu")` of the same C library**, for 10^0 to 10^18:

  | locale | bytes in the separator | rows of 19 that differ, original | fixed |
  |---|---|---|---|
  | `fr_FR`, `ru_RU`, `sv_SE`, `pl_PL`, `de_CH` | 3 | 15 | 0 |
  | `en_US`, `de_DE` | 1 | 0 | 0 |
  | `en_IN` (groups of 3, then 2) | 1 | 14 | 14 |

  `en_IN` is not part of this change: neither version reads the locale's `grouping` field.
- **The `nvme` binary** against the mocked controller of nvme-cli's own tests, `LC_ALL=fr_FR.UTF-8`:

  | command | original | fixed |
  |---|---|---|
  | `nvme smart-log --verbose`, data units read 24499797 | `2 4 4 9 9 797 (12,54 TB)` | `24 499 797 (12,54 TB)` |
  | the same, host read commands 494914710 | `4 9 4 9 1 4 710` | `494 914 710` |
  | `nvme id-ctrl --human-readable`, capacity 1000204886016 | `1 0 0 0 2 0 4 8 8 6 016` | `1 000 204 886 016` |

  (The spaces are U+202F in the real output.)
- **The write in front of the buffer**: the original, built with UBSan and run in `fr_FR.UTF-8` on 10^17, reports
  `index -1 out of bounds for type 'char [60]'`. Numbers that long are outside the case above.
- nvme-cli's test suite on the fixed tree: 246 passed, 2 expected failures, 2 skipped, none failed.

## Run it again

```bash
python3 t/native_case.py t/native_fixtures/nvme-cli-uint128-l10n-grouping --suite --cbmc cbmc --solver cadical --out /tmp/nvme-case
python3 t/native_sample.py t/native_fixtures/nvme-cli-uint128-l10n-grouping --variant original --count 200000 --out /tmp/nvme-sample
```

`original.c` and `fixed.c` are nvme-cli's file (LGPL-2.1-or-later, notices kept) before and after the change.
