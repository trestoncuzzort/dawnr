# dawnr

[![tests](https://github.com/trestoncuzzort/dawnr/actions/workflows/tests.yml/badge.svg)](https://github.com/trestoncuzzort/dawnr/actions/workflows/tests.yml)
[![README commands](https://github.com/trestoncuzzort/dawnr/actions/workflows/readme.yml/badge.svg)](https://github.com/trestoncuzzort/dawnr/actions/workflows/readme.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**Send the fix with its proof.** dawnr checks code with real verifiers and trusts no model, not even
the one that wrote the code. Point it at a C function and it finds an input that breaks the old
code, then checks that the fixed code has no such input within the bounds you state. Give it a small
program with a specification and up to seven provers check it, and you get a certificate that your
CI can replay with no model at all.

- **Before you open a pull request:** show that the bug is real and that the fix holds: a failing
  input on the old code, replayed as a real compiled program, and a complete bounded check of the new code.
- **Beside the AI assistant you already use:** `dawnr mcp` gives Claude Code, Cursor or any MCP client
  a checker. Its verdict comes from provers, so the assistant cannot talk its way past it.
- **In CI:** `dawnr check` fails the build when a proof no longer reproduces or a certificate's parts no longer match.

## Merged upstream: 36 fixes in 28 projects

Each of these fixes was checked with dawnr before the pull request went out, and the projects' maintainers merged
all 36.

**How the bugs were found:** by reading code, with AI assistants helping; each pull request says which ones. dawnr
did not find them by itself. **What dawnr added:** the proof sent with each fix. For a C function, that is a case for
the [CBMC](https://github.com/diffblue/cbmc) model checker:
- an input that breaks the original code, which must also break it when compiled and run under AddressSanitizer
  and UndefinedBehaviorSanitizer;
- no breaking input for the fixed code, within the inputs and bounds the case states;
- controls that must fail: a harness that rules out every input, and a bound too short to finish a loop.

Most of the pull requests also added a test to the project's own suite that fails before the fix.

| Project | Merged pull request | dawnr's check |
|---|---|---|
| libuv | [#5414](https://github.com/libuv/libuv/pull/5414) idna: reject truncated UTF-8 sequences | [case in this repo](t/native_fixtures/libuv-utf8-decode1) |
| libuv | [#5529](https://github.com/libuv/libuv/pull/5529) linux: report every CPU model in `uv_cpu_info` | case |
| c-ares | [#1482](https://github.com/c-ares/c-ares/pull/1482) `ares_getaddrinfo`: look up a service name in the requested protocol | case |
| OpenSC | [#4009](https://github.com/OpenSC/OpenSC/pull/4009) `sc_format_oid`: refuse arcs that are not stored as written | case |
| json-c | [#1035](https://github.com/json-c/json-c/pull/1035) `json_parse_uint64`: set `errno` when refusing a negative number | case |
| mruby | [#8026](https://github.com/mruby/mruby/pull/8026) mrbc: append `.mrb` to an input name that has no dot | case |
| mruby | [#8030](https://github.com/mruby/mruby/pull/8030) `Array#fill`: tell a `nil` argument from a missing one | case |
| open62541 | [#8686](https://github.com/open62541/open62541/pull/8686) do not truncate the year in `UA_DateTime_parse` to 16 bits | [case in this repo](t/native_fixtures/open62541-datetime-parse-year) |
| msgpack-c | [#1209](https://github.com/msgpack/msgpack-c/pull/1209) print empty bin/ext in `msgpack_object_print_buffer` | [case in this repo](t/native_fixtures/msgpack-c-print-buffer-empty-bin) |
| libcoap | [#2230](https://github.com/obgm/libcoap/pull/2230) reject an option delta above 65535 | [case in this repo](t/native_fixtures/libcoap-opt-parse-delta) |
| Betaflight | [#15979](https://github.com/betaflight/betaflight/pull/15979) fix the uvarint encoding of the value 128 | [case in this repo](t/native_fixtures/betaflight-uvarint-encode) |
| INAV | [#12206](https://github.com/iNavFlight/inav/pull/12206) fix `uvarintEncode()` for the value 128 | [case in this repo](t/native_fixtures/inav-uvarint-encode) |
| fwupd | [#11580](https://github.com/fwupd/fwupd/pull/11580) skip repeated separators in `fu_kernel_parse_cmdline()` | case |
| fwupd | [#11582](https://github.com/fwupd/fwupd/pull/11582) ihex: refuse data that overlaps the previous record by one byte | case |
| keepalived | [#2782](https://github.com/acassen/keepalived/pull/2782) ignore an invalid `vrrp_script` weight | case |
| keepalived | [#2783](https://github.com/acassen/keepalived/pull/2783) accept numeric `ipproto` values up to 255 | case |
| kamailio | [#5264](https://github.com/kamailio/kamailio/pull/5264) usrloc: refuse an invalid `ka_reply_codes` value | case |
| kamailio-tests | [#34](https://github.com/kamailio/kamailio-tests/pull/34) a unit test for `is_in_subnet()`, whose fix was checked | case |
| lldpd | [#839](https://github.com/lldpd/lldpd/pull/839) keep the sign of LLDP-MED coordinates between -1 and 1 | case |
| lldpd | [#841](https://github.com/lldpd/lldpd/pull/841) refuse out-of-range tx-hold, fast-start interval and max-neighbors | case |
| btrfs-progs | [#1239](https://github.com/kdave/btrfs-progs/pull/1239) `parse_u64`: reject an empty string | case |
| btrfs-progs | [#1242](https://github.com/kdave/btrfs-progs/pull/1242) `fi defrag`: check the compression type for `--nocomp` | case |
| nvme-cli | [#4509](https://github.com/linux-nvme/nvme-cli/pull/4509) fix perf-characteristics crashes without `--paid` or `--vs-data` | case |
| nvme-cli | [#4514](https://github.com/linux-nvme/nvme-cli/pull/4514) refuse `format --block-size` for all namespaces | case |
| cyrus-sasl | [#1019](https://github.com/cyrusimap/cyrus-sasl/pull/1019) stop `parse_mechlist_file` looping on a line that ends early | case |
| cyrus-sasl | [#1021](https://github.com/cyrusimap/cyrus-sasl/pull/1021) saslauthd: reject a negative or too large `-t` and `-s` | case |
| conmon | [#738](https://github.com/containers/conmon/pull/738) drop a rejected line instead of retrying it | case |
| ostree | [#3718](https://github.com/ostreedev/ostree/pull/3718) reject an empty, too large or non-numeric INDEX | case |
| audit-userspace | [#576](https://github.com/linux-audit/audit-userspace/pull/576) reject non-numeric sessionid and saddr_fam values | case |
| net-snmp | [#1197](https://github.com/net-snmp/net-snmp/pull/1197) fix port truncation in `netsnmp_parse_ep_str()` | case |
| p11-kit | [#812](https://github.com/p11-glue/p11-kit/pull/812) accept an object-id with the digit 8 | case |
| sysstat | [#479](https://github.com/sysstat/sysstat/pull/479) refuse a number too large for an int in `parse_valstr()` | case |
| libblockdev | [#1235](https://github.com/storaged-project/libblockdev/pull/1235) compare the whole device name in `bd_swap_swapstatus` | case |
| Boost.ICL | [#60](https://github.com/boostorg/icl/pull/60) avoid endpoint overflow when measuring discrete intervals | model of the arithmetic, 7 provers |
| Boost.Integer | [#40](https://github.com/boostorg/integer/pull/40) avoid an overflowing remainder for minimum-value GCD with -1 | model of the arithmetic, 7 provers |
| Boost.Random | [#169](https://github.com/boostorg/random/pull/169) handle degenerate negative-binomial parameters before sampling | model of the arithmetic, 7 provers |

"Case in this repo" means the case ships here and you can run it yourself (below). The other cases ran before
sending and are not published. For Boost, dawnr proved a model of the guard's arithmetic with seven provers. That
does not prove the C++, and those pull requests say so.

## Quick start

You need Git, Python 3.10 or newer, and Linux, macOS, or Windows through WSL2. The installer sets up Dafny 4.11.0
and dawnr's Python parts. It downloads no model weights.

```bash
git clone https://github.com/trestoncuzzort/dawnr
cd dawnr
./install.sh
export PATH="$HOME/.local/bin:$PATH"
dawnr doctor
```

On Ubuntu or Debian, first run `sudo apt install unzip bubblewrap`. Ubuntu 23.10 and newer also need, once,
`sudo bash t/apparmor-bwrap.sh`: dawnr runs model-written code only inside that sandbox.

### 1. Replay a proof: no model, no key

[`examples/`](examples/) holds two certificates. A certificate is an
[in-toto](https://github.com/in-toto/attestation) statement that carries everything needed to find the proof again.

```bash
dawnr check examples/larger.cert.json
```

```text
REPRODUCED: proved here by 4 provers (dafny, fstar, lean, spark), the sabotaged twin refuted, and nothing recorded failed.

  ok               each part is the text its digest was taken of
  ok               the program parses and is well formed
  ok               the specification listed is the program's own
  ok               the recorded tests pass: 3 pass
  ok               the search for an input that breaks the specification: none found
  ok               the provers on this machine: proved by dafny, fstar, lean, spark, the sabotaged twin refuted
  ok               the Python handed back: the same answer as the proved program on 203 inputs
  ok               what was said of the specification: the specification holds at the recorded Python's answer on 100 drawn inputs and rejects 100% of near-output mutants and 100% of wrong outputs from other inputs
```

That run had four provers installed. After `install.sh` alone, Dafny proves it, and the provers you lack are listed
as not checked, never counted. Now change one line of the program inside the certificate:

```bash
sed 's/r := a;/r := b;/' examples/larger.cert.json > edited.cert.json
dawnr check edited.cert.json
```

```text
FAILED: each part is the text its digest was taken of: program.t is not the text its digest was taken of.
```

`dawnr check` exits 0 when the proof reproduces, 1 when it fails, and 2 when nothing installed could decide it.

### 2. Have a model write code that must prove itself

```bash
dawnr model connect
dawnr ask "Return the larger of two integers." \
  --test "assert larger(3, 5) == 5" --test "assert larger(-2, -1) == -1" --test "assert larger(4, 4) == 4" \
  --save-python larger.py --certificate larger.cert.json
```

`dawnr model connect` sets up OpenAI, OpenRouter, Gemini, Amazon Bedrock, Anthropic, Ollama, LM Studio or any
OpenAI-compatible address. It reads the API key from an environment variable and never stores it. With Command A
through Cohere's API, the question above gave:

```text
SHOWN: proved by 4 of 7 provers (dafny, fstar, lean, spark); none refutes it. Undecided: framac, rocq, verus.
Its specification passes the question's 3 test(s), holds at an independently written Python solution's answer on 100 drawn inputs, and rejects 100% of near-output mutants and 100% of wrong outputs from other inputs.
What the proof is of: the specification constrains the result without giving it.

t 0
task larger(a: int, b: int) returns (r: int)
  ensures r == a or r == b
  ensures r >= a
  ensures r >= b
{
  if a >= b {
    r := a;
  } else {
    r := b;
  }
}
```

The model writes the program in t, a small language made to be proved, and separately writes a Python solution. dawnr
trusts none of it. The tests run, the specification is held against the Python on drawn inputs, the provers prove the
program, and a deliberately broken twin of it must be refuted. If any of that fails, you get a refusal that names the
check instead of an answer. Then dawnr hands back the same function in Python, tested against the proved program. The
prompts go to the provider you chose; [docs/PRIVACY.md](docs/PRIVACY.md) says what leaves your machine.

### 3. Give your coding assistant a checker

```bash
claude mcp add dawnr -- dawnr mcp
```

Any MCP client works the same way. The assistant gets five tools: `t_reference` (t on one page), `prove`,
`check_certificate`, `compute` (exact arithmetic) and `check_quotes`. With `prove`, the assistant writes the t program
and, if it wants, its own Python solution. dawnr runs the same checks as above and returns a certificate or the check
that stopped it. No dawnr model and no provider are involved. [`examples/clamp.cert.json`](examples/clamp.cert.json)
was made this way, and Dafny, F*, Lean and SPARK proved it.

### 4. Check a C fix with CBMC

The native gate needs CBMC 6.11.0, the version it pins (the GitHub Actions recipe below shows the download and its
SHA-256). Run one of the shipped cases, with its controls:

```bash
python3 t/native_case.py t/native_fixtures/libuv-utf8-decode1 --suite --cbmc cbmc --out /tmp/libuv-case
```

It took one second. The summary, one row per run:

| run | expected | got |
|---|---|---|
| `original` | a counterexample | the bytes `F1 9F BF` are accepted as UTF-8, and the compiled code fails on them too |
| `fixed` | complete | all 282 properties hold for every input of 1 to 5 bytes |
| `vacuous` (control) | vacuous | caught: a harness that rules out every input proves nothing |

To check your own function, [t/NATIVE-CASES.md](t/NATIVE-CASES.md) shows how to write a case, and
`t/native_scaffold.py` drafts one. To make a `complete` verdict independent of the SAT solver, give `--cadical` and
`--lrat-check`: CaDiCaL writes a proof, and a small separate checker checks it.

A scan (`t/native_scaffold.py FILE --scan`) drafts and checks every function of a C file. On 111 files of nine open-source
projects, measured on 2026-12-27 with commit `777b9424`, it scanned 106 files, drafted 1,547 of their 2,105 functions (73.5%) and
reached a verdict on 594 (28.2%) ([run 52140031652](https://github.com/trestoncuzzort/dawnr/actions/runs/52140031652)).
It listed 293 candidates, and none has been read yet, so that is not a count of bugs. The same measurement before that
day's work, and what the figures leave out, are in [docs/LIMITS.md](docs/LIMITS.md).

A scan lists each function where it found a failing input, and a maintainer would not act on all of
them. `dawnr triage SCAN_DIR --project DIR` sorts a finished scan into the findings worth showing, the ones a person has
to decide and the ones held back, each with its reason. A raw finding is shown only when the domain file names a real
sender of its failing input, or a trusted sender's stated values still reach the failure (or the domain file is in error);
everything else is held, with a reason that says how to show it. Held findings stay in the report. When a model provider is configured, a model checks the findings that are
shown (`--no-model` for the rules alone), and it never touches a proof.
It does not yet reach the under-10% bar for shown findings a maintainer would not use: measured on 2026-12-17 with
`t/taste_measure.py score`, 7 of 43 shown findings went unused, with the rules alone and with the model, and on raw
scan findings alone all 6 it showed went unused ([the record](t/PREDICT-2026-12-17-taste-filter.md)). What it does and
what it needs are in [t/TASTE.md](t/TASTE.md). Those numbers are for the filter before the rule that holds a raw finding no domain
file sender supplies. The filter with that rule was put to a blind-marks test on 2026-12-20, on 104 fresh raw findings from
scans of 24 projects (11 gave findings), with a model's marks in place of a person's, which a study of that swap found
unsafe for this kind of label. So it is not the registered measure: 1 finding was marked useful, which is too few to tell by the test's own rule,
and of the 65 findings the filter showed, 64 were marked not useful
([the record](t/PREDICT-2026-12-17-taste-marks.md)). A fresh test on other people's pull requests
was stopped before it scored anything: a trial rebuild of 167 merged pull requests from other months kept none, and of
the 49 whose file preprocessed, the draft refused 42, 33 of them because they take a pointer to a struct (it builds such pointers since
2026-12-27, and the trial was not repeated)
([t/TASTE.md](t/TASTE.md), "The fresh test").

## GitHub Actions

Both recipes run in this repository whenever this README, the examples or the code they use change
([`.github/workflows/readme.yml`](.github/workflows/readme.yml)), so they stay true. Each checks dawnr out beside your
code. Pin `ref` to a commit if you want runs you can repeat exactly.

### Replay your certificates on every push

Commit the certificates you make (step 1 or 3) to `proofs/`:

```yaml
name: proofs
on: [push, pull_request]
permissions:
  contents: read
jobs:
  replay:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@v7
      - uses: actions/checkout@v7
        with:
          repository: trestoncuzzort/dawnr
          ref: main
          path: .dawnr
      - name: install dawnr
        run: |
          sudo apt-get update -q
          sudo apt-get install -y bubblewrap unzip
          sudo bash .dawnr/t/apparmor-bwrap.sh
          .dawnr/install.sh
      - name: replay every certificate
        run: |
          for cert in proofs/*.cert.json; do
            ~/.local/bin/dawnr check "$cert"
          done
```

The job fails if any certificate fails or nothing installed can decide it. On GitHub's Ubuntu 24.04 runner it took
40 seconds, install included, and Dafny reproduced both examples. `install.sh` installs Dafny; to replay with more
provers, add them as [t/README.md](t/README.md) describes.

### Rerun your C cases on every push

Commit each case folder to `proofs/native/`:

```yaml
name: native cases
on: [push, pull_request]
permissions:
  contents: read
jobs:
  cases:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@v7
      - uses: actions/checkout@v7
        with:
          repository: trestoncuzzort/dawnr
          ref: main
          path: .dawnr
      - name: install the sandbox a C case runs in
        run: |
          sudo apt-get update -q
          sudo apt-get install -y bubblewrap
          sudo bash .dawnr/t/apparmor-bwrap.sh
          sudo loginctl enable-linger "$USER"
          sudo systemctl start "user@$(id -u).service"
      - name: install the pinned CBMC
        run: |
          curl -fsSL -o cbmc.deb https://github.com/diffblue/cbmc/releases/download/cbmc-6.11.0/ubuntu-24.04-cbmc-6.11.0-Linux.deb
          echo 'b3721aa541038384d7801ea3aeabbcddc3e8845ac8f1cbff637cf8dec7481ac8  cbmc.deb' | sha256sum -c -
          dpkg-deb -x cbmc.deb "$RUNNER_TEMP/cbmc"
      - name: run every case and its controls
        run: |
          for case in proofs/native/*/; do
            python3 .dawnr/t/native_case.py "$case" --suite --cbmc "$RUNNER_TEMP/cbmc/usr/bin/cbmc" \
              --out "$RUNNER_TEMP/cases/$(basename "$case")"
          done
```

The gate compiles and runs the code of a case, so it runs it confined: in bubblewrap, with no network and no write
access to the machine.

A case pins exact copies of the function before and after the fix by SHA-256. Rerunning it keeps the evidence for a
fix honest as dawnr, CBMC and the compiler change. When the function itself changes, rebuild the case from the new
code.

## What dawnr does not do

- **It does not know what you meant.** A proof shows that the code meets its specification. dawnr measures how much a
  specification says: how many wrong outputs it rejects, and whether it agrees with a separately written solution.
  Whether it says what you intended is still yours to judge.
- **A C case covers one function**, the inputs and bounds it states, and one machine model (ILP32 or LP64). It says
  nothing about callers or the rest of the program. CBMC's translation of C is trusted, and so is the SAT solver
  unless you ask for a checked proof.
- **t is a small language for self-contained functions.** [t/SYNTAX.md](t/SYNTAX.md) lists what it has, and
  [t/WRITING-T.md](t/WRITING-T.md) how to write it so that more provers accept it. Not every prover supports
  every construct, and a prover that cannot decide is reported as undecided, never as a pass.
- **`dawnr verify` on code you already have** finds a proved twin for only some functions. In the recorded runs it
  found one for 6 to 14 of 161 Rust functions from TheAlgorithms/Rust, depending on the model
  ([t/PREDICT-2026-12-12-rust-verify-posing.md](t/PREDICT-2026-12-12-rust-verify-posing.md)).
- **It does not ship a model of its own.** [`locallm/`](locallm/) can train a small model on programs that pass these
  checks, and none trained so far has beaten the Phi-4-mini baseline on the recorded benchmark. So everything above
  runs with the model you connect, or with no model at all. [docs/LIMITS.md](docs/LIMITS.md),
  [docs/CORRECTIONS.md](docs/CORRECTIONS.md) and [docs/MEASURED.md](docs/MEASURED.md) record what failed and what
  changed.

## Everything else

| Command | What it does |
|---|---|
| `dawnr`, `dawnr do "TASK"` | An assistant for the folder you start it in. It shows each edit before making it and can undo it with `/undo`. Shell commands run in a sandbox with no network. |
| `dawnr spec`, `dawnr prove SPEC.t` | Have a model write a specification from a question, or prove a specification you wrote; the model writes the body when it has none. |
| `dawnr verify FILE.py` or `FILE.rs` | Look for a proved t twin of a function you already have. |
| `dawnr ui`, `dawnr serve api` | The same checks in a browser page, or as a local HTTP API. |
| `dawnr cite`, `dawnr extract`, `dawnr calc` | Answers from your documents with exact quotations, values with their source sentence, and arithmetic computed exactly. |
| `dawnr doctor`, `dawnr forget` | What is installed and configured, and erasing what dawnr kept. |

[docs/COMMANDS.md](docs/COMMANDS.md) has every command and option, and [docs/USER-GUIDE.md](docs/USER-GUIDE.md) covers
setup, providers and privacy.

## Status

dawnr is under active development. The latest release is 6.0.2 ([release/ROLLING.md](release/ROLLING.md)), and
`main` changes often, so pin a commit in CI. The t engine is kept
here as a pinned copy ([t/ENGINE.md](t/ENGINE.md)).

| Path | Contents |
|---|---|
| [`bin/dawnr`](bin/dawnr), [`install.sh`](install.sh) | The command and the installer |
| [`t/`](t/README.md) | The t language, the provers' gate, the native C gate and their tests |
| [`locallm/`](locallm/) | The assistant, the provider gateway, document tools, training and evaluation code |
| [`examples/`](examples/) | Certificates to replay |
| [`docs/`](docs/) | The user guide, the command reference and measured results |
| [`release/`](release/) | Release records and model cards |

Issues and pull requests are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md), and report security problems as
[SECURITY.md](SECURITY.md) says. dawnr is released under the [MIT License](LICENSE); see also [NOTICE](NOTICE) and
[docs/DISCLAIMERS.md](docs/DISCLAIMERS.md).
