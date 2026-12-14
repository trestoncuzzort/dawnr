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

## Result, 2026-12-12 04:14Z

Run on an 8-core Ubuntu 24.04 machine with rustc 1.97.1, from commit `a88e229a`. Another long check was running on
the same machine, so the count used `--jobs 4` instead of 8. The count does not depend on the number of jobs; only a
call close to its 3-second limit could come out differently under load.

| first refusal | functions |
|---|---:|
| posed | 306 |
| type not read | 163 |
| float | 139 |
| does not compile alone | 31 |
| answered fewer than two inputs | 28 |
| does not compile, alone or with i64 | 17 |
| fixed-size array | 16 |
| no parameter | 11 |
| examples are not values t holds | 5 |
| not a plain function | 5 |
| reference inside a collection | 4 |
| returns nothing | 3 |
| optional argument | 2 |
| other | 1 |
| all | 731 |

421 files, 731 free functions outside tests; every file was read. The one `other` is a second function named
`generate_index` in `sorting/bogo_sort.rs`.

- **P1: right.** 306 of 731 (41.9%) are posed; the bar was 30% to 50%, the point guess 38%.
- **P2: wrong.** The largest refusal is `type not read` (163), not `float` (139). By the type written, `type not
  read` is mostly the person's own types (`Graph` 16, `[Byte]` 11, `State` 9, `Word` 5, `[Point]` 4, `PCG32` 3),
  maps (`HashMap` 15), characters (`[char]` 9, `char` 4), `BigUint` 5 and function pointers 4.
- **P3: right.** 24 of the 228 files that hold a function whose signature is read (10.5%) do not compile alone; the
  bar was 20%. They use another module of the crate (`super::miller_rabin`, `crate::math`, `crate::sorting`) or
  another crate (`rand`, `num_bigint`, `num_traits`).

Of the 306 posed, 233 take examples drawn from the function and 73 the file's own direct assertions; 115 are posed
with an adapter (63 generic functions posed with `i64`, 58 with a changed `&mut` argument in the answer, 30 with
an error result left out; a function can have more than one); 161 have a doc comment. By folder, every function of `bit_manipulation` is posed (23 of 23), and
most of `dynamic_programming` (40 of 49) and `sorting` (44 of 60); none of `financial`, `geometry`,
`machine_learning`, `navigation` or `signal_analysis`, which work in floats.

What it changes: the next reader work that pays most is the person's own types and maps, then floats. Posing a
file together with the crate modules it uses would add at most 48 functions.

## Twins shown by one open model, registered 2026-12-12 04:33Z before it is run (P4 to P6)

**The run.** `t/verify_rs.py --reference` on each posed function above that has a doc comment: 161 functions
(dynamic programming 35, bit manipulation 23, strings 22, ciphers 17, math 15, sorting 10, the rest 39). The writer
is Qwen4-35B-A3B (`Qwen/Qwen4-35B-A3B-FP8` on Hugging Face, Apache-2.0), a model that has never seen t: the
language's reference comes first in each question. It is served by vLLM (the `vllm/vllm-openai:qwen4` image) with
thinking off (`--default-chat-template-kwargs '{"enable_thinking": false}'`, as the repo's other prompted runs ask
for it), on one cloud machine with one RTX PRO 6000 card and 32 cores. The seven provers run on the same machine,
four at a time for each function, eight functions at a time, and `T_MIN_KERNELS=7` stops the run if one is missing.
A function gets 60 minutes at most. From the repository's root, with the collection and the census's JSON as above:

```bash
python3 -c 'import json, sys; sys.path.insert(0, "t"); import rust_read; from pathlib import Path; root = Path(sys.argv[1]); rows = json.load(open(sys.argv[2]))["rows"]; print("\n".join(r["file"] + " " + r["fn"] for r in rows if r["outcome"] == "posed" and rust_read.read_function((root / r["file"]).read_text(encoding="utf-8"), r["fn"])["doc"].strip()))' ~/corpora/thealgorithms/src ~/census.json > ~/qwen4/functions.txt
mkdir -p ~/qwen4/out && T_MIN_KERNELS=7 xargs -P 8 -L 1 sh -c 'n=$(echo "$0" | tr / _)__$1; timeout 3600 python3 t/verify_rs.py --student 127.0.0.1:8000 --student-name qwen4 --reference --jobs 4 --file "$HOME/corpora/thealgorithms/src/$0" --fn "$1" --json "$HOME/qwen4/out/$n.json" > "$HOME/qwen4/out/$n.txt" 2>&1; echo "$0 $1 $?" >> "$HOME/qwen4/exits.txt"' < ~/qwen4/functions.txt
```

- **P4, twins shown.** `MATCH` for at least 3 and at most 20 of the 161 (point guess 8). The nearest earlier number
  is `verify` on Python: dawnr's own trained model showed a proved twin for 9 of 111 MBPP functions with Dafny alone
  (`t/PREDICT-2026-10-05-verify-python.md`). Here the model has never seen t (fewer), seven provers may prove what
  one cannot (more), and the collection's functions are longer algorithms than MBPP's (fewer). Fewer than 3 or more
  than 20 proves it wrong.
- **P5, where it stops.** Of the functions without a `MATCH`, at most 30% have a refusal at the `prover` stage (a
  candidate that passed every other check and was not proved). The rest stop earlier: a reply that is no t task, a
  program that does not parse or is not well formed, a specification false at the function's own answers, a
  program that does not answer as the function does. On Python, 14 of the 102 refusals were for want of a proved
  body. More than 30% proves it wrong.
- **P6, nothing breaks.** Each of the 161 ends in `MATCH` or `NO MATCH SHOWN` (exit 0 or 1): no traceback, no run
  stopped at 60 minutes, no refusal before the model is asked. Any other end counts against it and is read by hand.

What each outcome changes:

- P4 holds: the pull request gives the count, and `docs/COMMANDS.md` says the Rust route was measured with this
  model and what it showed.
- P4 below 3: the docs say a prompted open model shows few Rust twins, and stage 2 starts from where they stopped
  (P5), not from the reader.
- P4 above 20: every shown twin is read by hand for a specification that says too little before the number is
  claimed.
- P5 fails: the provers are where Rust twins stop, and stage 2 plans the proof side (loop invariants, limits)
  before more reader work.
- P6 fails: each break is fixed, and its function run again, before the pull request.

Not measured here: whether a shown twin is what the doc comment means. The check compares with the code, not with
the words.

## A second writer, Command A through Cohere's API, registered 2026-12-12 09:00Z before it is run (P7 to P9)

**Why a second writer.** No machine with the card the run above needs was free in AWS from 04:25Z on 2026-12-12;
the tries go on until 19:12Z. A model behind an API needs no card, and the Cohere Labs Catalyst Grant pays for its
calls. The run above stays registered as it is and runs when its machine is made; nothing here changes it.

**The run.** The same 161 functions and the same command as above, with two differences only.

- The writer is Command A (`command-a-03-2025`) through Cohere's v2 Chat API. Like Qwen4-35B-A3B it has never seen
  t, so the language's reference comes first in each question. `t/recipes/cohere_proxy.py` answers in the
  chat-completions shape `verify_rs.py` asks in: it passes the temperature, top-p, seed and token limit through,
  sets no thinking budget (Command A does not think), and prices each call from Cohere's billed units in the grant's ledger. A call that fails
  after every retry is an empty reply, one candidate lost. The key is in the proxy's environment only, so no
  process that compiles or runs the collection's code holds it.
- The machine has 16 cores, 64 GiB of memory and no card (Ubuntu 24.04). Four functions run at a time, half the
  eight above for half the cores; each still runs four provers at a time and gets 60 minutes.

```bash
mkdir -p ~/cohere/out ~/.config/cohere
python3 -c 'import json, sys; sys.path.insert(0, "t"); import rust_read; from pathlib import Path; root = Path(sys.argv[1]); rows = json.load(open(sys.argv[2]))["rows"]; print("\n".join(r["file"] + " " + r["fn"] for r in rows if r["outcome"] == "posed" and rust_read.read_function((root / r["file"]).read_text(encoding="utf-8"), r["fn"])["doc"].strip()))' ~/corpora/thealgorithms/src ~/census.json > ~/cohere/functions.txt
python3 t/recipes/cohere_proxy.py --port 8863 --model command-a-03-2025 --concurrency 8 --ceiling 150 --tag rust-verify --log ~/cohere/proxy.jsonl &
T_MIN_KERNELS=7 xargs -P 4 -L 1 sh -c 'n=$(echo "$0" | tr / _)__$1; timeout 3600 python3 t/verify_rs.py --student 127.0.0.1:8863 --student-name command-a-03-2025 --reference --jobs 4 --file "$HOME/corpora/thealgorithms/src/$0" --fn "$1" --json "$HOME/cohere/out/$n.json" > "$HOME/cohere/out/$n.txt" 2>&1; echo "$0 $1 $?" >> "$HOME/cohere/exits.txt"' < ~/cohere/functions.txt
```

The proxy stops calling at 150 USD on its ledger. The estimate is 30 to 60 USD: at most 17 calls a function, each
about 4,000 tokens in (the reference is about 2,600) and at most 1,024 out, at Command A's 2.50 and 10 USD per
million tokens in and out. The ledger's total is reported with the result.

**Corrected 2026-12-12 09:07Z, before the run proper.** The run was started at 09:03Z and stopped at 09:05Z, after 3
of the 161 functions (all three `NO MATCH SHOWN`), because the estimate above was wrong. A call billed 20,736
tokens in on average over its first 39 calls, not about 4,000: the question carries much more than the reference.
At 524 tokens out on average a call costs about 0.057 USD, and the run could reach the 150 USD ceiling, which
would turn its last calls into empty replies. So the ceiling is 250 USD and the estimate 100 to 160 USD. The run
starts again from the first function, and nothing is kept from the stopped one: its files are set aside on the
machine, and its 2.88 USD stays on the ledger. Nothing else changes.

- **P7, twins shown.** `MATCH` for at least 3 and at most 25 of the 161 (point guess 10). Command A is larger than
  Qwen4-35B-A3B (111 billion parameters, all of them used for each token, against about 3 billion) but older
  (March 2025), and it has written t for dawnr before, as the teacher of the October runs
  (`t/PREDICT-2026-10-24-cohere-wider-pilot.md`). A larger writer gives well-formed t more often, so the guess is
  above P4's 8; the provers, not the writer, bound the count (P8). Fewer than 3 or more than 25 proves it wrong.
- **P8, where it stops.** Of the functions without a `MATCH`, at most 40% have a refusal at the `prover` stage.
  This is above P5's 30% because a stronger writer gets more candidates through the earlier checks. More than 40%
  proves it wrong.
- **P9, nothing breaks.** Each of the 161 ends in `MATCH` or `NO MATCH SHOWN` (exit 0 or 1), as in P6, and at most
  1% of the proxy's calls fail (`"ok": false` in its log, a call refused at the ceiling included). Any other end
  counts against it and is read by hand.

What each outcome changes:

- When both runs are done, they are read function by function: which twins each writer shows and where each
  stops. That says whether stage 2 should work on the writer or on the reader and the provers.
- P7 below 3 or above 25, P8 failing, P9 failing: as P4, P5 and P6 say for the run above.
- Whether this run's shown twins become training rows for dawnr's own model, as the grant allows, is decided
  separately.

## Result of the second writer, 2026-12-12 10:24Z

Run from commit `b34e0de3` on the machine described above (16 cores, 64 GiB, no card), from 09:08Z to 10:24Z on
2026-12-12: 76 minutes for the 161 functions.

| furthest stage of a function with no `MATCH` | functions |
|---|---:|
| parse | 31 |
| well formed | 12 |
| examples | 64 |
| specification check | 36 |
| same as the function | 2 |
| prover | 10 |
| all | 155 |

- **P7: right.** 6 of the 161 show a twin (`MATCH`); the bar was 3 to 25, the point guess 10.
- **P8: right.** 10 of the 155 without a `MATCH` (6%) have a refusal at the `prover` stage; the bar was at most 40%.
- **P9: right.** Every function ended in `MATCH` or `NO MATCH SHOWN` (exit 0 or 1), no output holds a traceback,
  and none of the proxy's 1,382 calls failed.

| `MATCH` | route | provers that proved it | same as the function on | inputs set aside |
|---|---|---:|---:|---:|
| `dynamic_programming/catalan_numbers.rs` `catalan_numbers` | answers | 4 | 43 | 7 |
| `searching/binary_search.rs` `is_asc_arr` | specification | 6 | 293 | 0 |
| `searching/ternary_search.rs` `is_asc_arr` | specification | 6 | 293 | 0 |
| `string/reverse.rs` `reverse` | answers | 7 | 54 | 0 |
| `string/z_algorithm.rs` `initialize_z_array_from_previous_match` | specification | 7 | 134 | 70 |
| `string/z_algorithm.rs` `find_full_matches` | specification | 3 | 241 | 165 |

`is_asc_arr` is the same function, byte for byte, in both searching files, so the six twins are five functions.
`answers` means a whole answer the model wrote at once (specification and body) held; `specification` means the
second route did: a specification first, then a body for it. An input is set aside when the function gives no
answer on it (a panic, an overflow, an error result, a value its parameter type cannot hold, or the time limit).

| refusals, by stage (every candidate) | refusals |
|---|---:|
| parse | 771 |
| well formed | 152 |
| examples | 280 |
| specification check | 82 |
| same as the function | 5 |
| prover | 30 |
| all | 1,320 |

Most candidates stop at the parser: 771 of the 1,320 refusals. 110 of the 1,382 replies (8%) stopped at the
1,024-token limit.

Cost on the grant's ledger: this run's 1,382 calls came to 22.42 USD (6,923,107 billed tokens in, 511,009 out). The
ledger's total is 25.78 USD over 1,436 calls: this run's, one test call (under 0.01 USD) and the stopped start's 53
calls. Those came to 3.36 USD, not the 2.88 USD the correction gave: four of its functions were still running when
it was stopped and made 14 more calls before they ended. What they wrote was set aside with the rest. The
correction's estimate, 100 to 160 USD, was wrong the other way: the first 39 calls held some of the run's largest
questions. Over all 1,382 calls a question was billed 5,010 tokens in on average (median 3,792, largest 154,748), and
a function took 8.6 calls, not the 17 the estimate counted.

What it changes: P7 to P9 hold, so nothing is fixed or run again. The function-by-function reading against the
Qwen 4 run waits for that run, which has not started: no machine with its card has been made.

## The open model's run: setup corrected 2026-12-14 01:17Z, before it is run

No AWS machine with the card the first run needs could be had: from 04:25Z on 2026-12-12 every try was refused for
want of capacity, and a request for the card's quota in a second region was refused. The card comes from Google
Cloud instead, on a second machine that serves the model and nothing else. Five things change from the setup
registered for P4 to P6. The functions, the predictions and the command, but for one number, stay as registered.

- **Two machines.** The model runs on a Google Cloud machine with one RTX PRO 6000 card and 48 cores (Ubuntu
  24.04). The seven provers run on the machine of the Command A run (16 cores, 64 GiB, no card), which reaches the
  model through an SSH tunnel at the same address, `127.0.0.1:8000`, so `--student` is unchanged.
- **Four functions at a time.** `xargs -P 4`, not `-P 8`, as in the Command A run: half the functions for half the
  cores. Each function still runs four provers at a time and gets 60 minutes.
- **Thinking off by `reasoning_effort`.** In the model's chat formatter (`encoding_qwen4.py`), `enable_thinking:
  false` conflicts with its default reasoning effort, so the server turns thinking off with `{"reasoning_effort":
  "off"}` instead.
- **The longest context the card holds.** `--max-model-len auto`, not a fixed limit: 16 of the Command A run's 1,382
  questions came to more than 31,744 tokens in Cohere's count (the largest 154,748), and a 32,768-token limit would
  refuse questions like them.
- **The image by digest.** The `qwen4` tag's digest on Docker Hub (last updated 2026-12-04), below.

The server, with the options recipes.vllm.ai gives for this model on one RTX PRO 6000. `--trust-remote-code` runs the
model's own tokenizer code (`tokenization_qwen4.py`, `encoding_qwen4.py`), read before it was allowed: a tokenizer
and a chat formatter, with no network or process calls. The model's files are downloaded before the server starts.

```bash
docker run -d --name qwen4 --gpus all --ipc=host -p 127.0.0.1:8000:8000 \
  -v ~/.cache/huggingface:/root/.cache/huggingface -e VLLM_USE_RUST_FRONTEND=1 -e HF_HUB_OFFLINE=1 \
  vllm/vllm-openai@sha256:63a160daa7b2c7eac713d2097c6d84d52d4ccf9a935788acdd610a563d39d286 \
  Qwen/Qwen4-35B-A3B-FP8 --served-model-name qwen4 --trust-remote-code --enable-prefix-caching \
  --tensor-parallel-size 1 --max-model-len auto --disable-flashinfer-autotune \
  --kv-cache-dtype nvfp4 --attention-config.indexer_kv_dtype fp8 --reasoning-parser qwen4 --language-model-only \
  --speculative-config '{"method":"mtp","num_speculative_tokens":3,"index_share_for_mtp_iteration":true}' \
  --default-chat-template-kwargs '{"reasoning_effort": "off"}'
```

The run, from the repository's root on the provers' machine, with `~/qwen4/functions.txt` made as above (161 lines):

```bash
mkdir -p ~/qwen4/out && T_MIN_KERNELS=7 xargs -P 4 -L 1 sh -c 'n=$(echo "$0" | tr / _)__$1; timeout 3600 python3 t/verify_rs.py --student 127.0.0.1:8000 --student-name qwen4 --reference --jobs 4 --file "$HOME/corpora/thealgorithms/src/$0" --fn "$1" --json "$HOME/qwen4/out/$n.json" > "$HOME/qwen4/out/$n.txt" 2>&1; echo "$0 $1 $?" >> "$HOME/qwen4/exits.txt"' < ~/qwen4/functions.txt
```

Nothing else changes.

**Corrected 2026-12-14 01:25Z, before the run proper.** The run was started at 01:21:00Z and ended at 01:21:05Z:
each of the 161 functions stopped before the model was asked (`no Rust compiler was found`), because the shell it
ran in lacked the PATH under which the compiler and the seven provers are installed, which the Command A run's
shell had. The model got no question from it: its server counted one request, a test made before the start.
Nothing is kept from that start; its files are set aside on the machine. The run starts again from the first
function with that PATH set. Nothing else changes.

## Result of the open model's run, 2026-12-14 02:32Z

Run from commit `f54008d3` on the two machines described above, from 01:23Z to 02:32Z on 2026-12-14: 69 minutes for
the 161 functions.

| furthest stage of a function with no `MATCH` | functions |
|---|---:|
| parse | 13 |
| well formed | 9 |
| examples | 55 |
| specification check | 40 |
| prover | 30 |
| all | 147 |

- **P4: right.** 14 of the 161 show a twin (`MATCH`); the bar was 3 to 20, the point guess 8.
- **P5: right.** 30 of the 147 without a `MATCH` (20%) have a refusal at the `prover` stage; the bar was at most
  30%.
- **P6: right.** Every function ended in `MATCH` or `NO MATCH SHOWN` (exit 0 or 1), no output holds a traceback,
  none was stopped at 60 minutes, and none was refused before the model was asked: the record of each of the 161
  counts the five whole answers it asked for.

| `MATCH` | route | provers that proved it | same as the function on | inputs set aside |
|---|---|---:|---:|---:|
| `bit_manipulation/hamming_distance.rs` `bit_count` | specification | 6 | 47 | 0 |
| `bit_manipulation/sum_of_two_integers.rs` `add_two_integers` | answers | 7 | 406 | 0 |
| `ciphers/base16.rs` `base16_encode` | answers | 6 | 171 | 122 |
| `ciphers/base85.rs` `base85_to_10` | answers | 1 | 241 | 0 |
| `ciphers/caesar.rs` `caesar` | answers | 6 | 314 | 0 |
| `conversions/ipv4_conversion.rs` `decimal_to_ipv4` | answers | 4 | 87 | 0 |
| `math/factors.rs` `factors` | answers | 1 | 66 | 0 |
| `math/pascal_triangle.rs` `pascal_triangle` | specification | 2 | 14 | 0 |
| `searching/binary_search.rs` `is_asc_arr` | specification | 6 | 293 | 0 |
| `searching/ternary_search.rs` `is_asc_arr` | specification | 6 | 293 | 0 |
| `sorting/heap_sort.rs` `heapify` | specification | 2 | 386 | 0 |
| `string/reverse.rs` `reverse` | answers | 4 | 54 | 0 |
| `string/z_algorithm.rs` `initialize_z_array_from_previous_match` | specification | 7 | 134 | 210 |
| `string/z_algorithm.rs` `match_pattern` | specification | 2 | 406 | 0 |

`is_asc_arr` is one function in two files, as in the second writer's run, so the 14 twins are 13 functions. Seven
came by each route.

The 14 were read by hand, which P4 asks for only above 20. Two are proved by one prover only (`base85_to_10` by F*,
`factors` by SPARK). In `bit_count` and `heapify` the specification function and the body are the same recursion,
and the body of `pascal_triangle` takes each entry from its specification function, so in these three the proof
shows little that the comparison with the Rust does not. The specifications of `factors` and `match_pattern` leave
the order of the answer open: 74% and 88% of changed answers were rejected, against all of them for the other
twelve.

| refusals, by stage (every candidate) | refusals |
|---|---:|
| reply | 1 |
| parse | 648 |
| well formed | 160 |
| examples | 303 |
| specification check | 121 |
| same as the function | 8 |
| prover | 80 |
| all | 1,321 |

The parser stops more candidates than any other stage: 648 of the 1,321 refusals. The one `reply` refusal is an
answer with no task in it. The run asked the model 1,418 questions, and the server's own counters show every one
answered: it counted 1,419 requests, the run's and the test made before the first start, none failed and none cut
off. 145 of the 1,418 replies (10%) stopped at the 1,024-token limit. A question was 4,980 tokens on average
(7,061,183 in all) and a reply 435 (616,677 in all); a function took 8.8 questions. A reply took 1.8 seconds on
average, 42 minutes in all out of the 276 the functions ran for (four at a time for 69 minutes), so most of a
function's time went to compiling, running and proving on the other machine.

The two notes before this result give the times 01:17Z and 01:25Z. Their commits were made at 01:16Z and 01:22Z,
both before the run proper started at 01:23Z; the notes are left as written. Nothing from the start at 01:21Z is in
the counts above.

The card machine ran for 94 minutes and the provers' machine for 132. At the two clouds' listed prices that is
about 3.90 USD and 1.80 USD: an estimate, not a bill.

What it changes: P4 to P6 hold, so nothing is fixed or run again. `docs/COMMANDS.md` gives the two counts (P4), and
the two runs are read function by function below.

## The two runs read function by function, 2026-12-14

As registered with P7 to P9. Both runs put the same 161 functions through the same reader, checks and provers on
the same machine; only the writer differs. Rows are the furthest stage a function reached with Command A, columns
with Qwen4-35B-A3B (no function stopped at `same as the function` with it).

| Command A \ Qwen 4 | parse | well formed | examples | specification check | prover | `MATCH` | all |
|---|---:|---:|---:|---:|---:|---:|---:|
| parse | 7 | 1 | 8 | 10 | 3 | 2 | 31 |
| well formed | 1 | 1 | 2 | 2 | 5 | 1 | 12 |
| examples | 5 | 5 | 31 | 13 | 9 | 1 | 64 |
| specification check | 0 | 2 | 13 | 14 | 4 | 3 | 36 |
| same as the function | 0 | 0 | 0 | 0 | 1 | 1 | 2 |
| prover | 0 | 0 | 1 | 0 | 7 | 2 | 10 |
| `MATCH` | 0 | 0 | 0 | 1 | 1 | 4 | 6 |
| all | 13 | 9 | 55 | 40 | 30 | 14 | 161 |

- **Twins.** 16 of the 161 have a twin from at least one writer, 15 functions with `is_asc_arr` counted once: 4
  from both (`is_asc_arr` in its two files, `reverse`, `initialize_z_array_from_previous_match`), 10 from Qwen 4
  alone and 2 from Command A alone (`catalan_numbers`, where Qwen 4 stopped at the prover, and `find_full_matches`,
  where it stopped at the specification check). On Qwen 4's ten, Command A stopped at the specification check
  three times, at the parser twice, at the prover twice, and once each at a program that is not well formed, at
  the examples and at the comparison with the function.
- **Which went further.** Qwen 4's furthest stage is later than Command A's on 68 functions, earlier on 29 and the
  same on 64. 44 functions reached the prover or a twin with Qwen 4 and 16 with Command A; 46 with either.
- **Where both stop.** 145 functions have no twin from either writer. On 61 of them neither writer got a candidate
  past the function's own examples.
- **The parser.** In both runs the parser refuses more than any other stage (648 of 1,321 and 771 of 1,320), before
  any check looks at the function. Of Qwen 4's 648, 123 have a specification function or a `gate` line where the
  parser wants the task or the program's end (`expected 'task', found 'spec'` and the like), 89 a quantifier, an
  `if` or a `var` where an expression must start, 58 a program that ends early or leaves a block or a text open, 55
  a `datatype`, and 41 the name `t`, which is a word of the language. Of Command A's 771, 122 have `^` or `&`,
  operators t does not have (33 of Qwen 4's), and 34 the misplaced specification function.

What it says for stage 2, which this reading was to decide between the writer and the reader and provers:

- **The writer first.** One reader and one set of provers showed 6 twins with one writer and 14 with the other,
  4 of them in common, and 61% and 70% of the two writers' refusals are programs that do not parse or are not well
  formed. A writer that has seen t, a second try that is shown the parser's refusal, and a reference that says
  where a specification function goes are the nearest gains.
- **The proofs second.** 30 functions with Qwen 4 and 10 with Command A stop at the prover, with a candidate that
  agreed with the function on every input compared.
- **The reader limits the pool, not these counts.** No function in either run was refused before the model was
  asked. The reader poses 306 of the collection's 731 functions, and both runs took the 161 of those that have a
  doc comment.

## How the tables are counted, added 2026-12-14

The tables under the two results and in the reading come from each run's folder: the functions asked, each one's
exit code and the record `--json` wrote for it. `t/verify_rs_tally.py` counts them:

```bash
python3 t/verify_rs_tally.py ~/qwen4 --against ~/cohere
python3 t/verify_rs_tally.py ~/cohere
```

It was added to the repository after both runs. The counting that made the tables above was the same, not yet
tracked; the tracked script gives the same numbers on both runs' records. It does not count tokens or failed calls:
those are the model server's own counters for the open model's run and the proxy's log for the second writer's.

Added later on 2026-12-14: both runs' records are in the repository, as
`release/evidence/verify-rs-run-2026-12-14-qwen4/` and `release/evidence/verify-rs-run-2026-12-12-command-a/`: the two
lists and one record per function. What each run printed is not kept there; every function has a record, and the
tables are counted from the records. From a clone:

```bash
python3 t/verify_rs_tally.py release/evidence/verify-rs-run-2026-12-14-qwen4 --against release/evidence/verify-rs-run-2026-12-12-command-a
python3 t/verify_rs_tally.py release/evidence/verify-rs-run-2026-12-12-command-a
```

`t/test_verify_rs_tally.py` holds the counts of both results and of the reading to those files.
