# The commands, in depth

What each `dawnr` command does, how it decides what to show, and what it was measured on. The short list is in
the [README](../README.md); the install and the page are in [USER-GUIDE.md](USER-GUIDE.md). This page holds the
long account that the README carried until 2026-10-06, moved here as it was.

## The assistant: `dawnr` and `dawnr do`

`dawnr` on its own opens an assistant in that folder, using the configured
assistant model. Configure a provider first; Dawnr does not bundle weights.
It reads the files there (and in any folder you name with
`--root`): text, PDFs, Word files, spreadsheets (a sheet at a time, dates as
dates), slides, OpenDocument files, EPUB books, saved web pages and saved
emails. The folder you start it in is the only place it may change. A write or
an edit is shown first, as a plan with the exact difference, and asked for
once; every change is journaled with what it replaced, so `/undo` puts it
back. It can run any shell command, and this is how that is safe: the command
runs for real in a sandbox with no network, over a copy-on-write layer of the
folder, so the folder itself is not touched. A command that changed nothing
was a read, and you get its output. One that changed something is put to you
with exactly what it changed (which files it would create, change or remove),
and only your yes makes those changes real, through the same journal. The rest
of the disk is read-only to it and your keys are hidden. The network is off
unless you say `--online`. `dawnr do "TASK"` does one task and returns. Each
task ends with two lines the model did not write: what the journal says was
changed, and what the task cost in model calls, tokens and tokens a second.

Read-only machine diagnostics can inspect the build environment: running
processes, disk space, installed tools, and service state. Their results come
from the command output. Built-in host control has been retired: the assistant
does not expose commands for changing desktop settings or managing host
applications and services. Repository commands run through the sandbox;
missing sandbox support is a refusal, never a fallback to host execution.
Operator-configured external tools have their own trust boundaries, described
in [DAWNR-AGENT.md](DAWNR-AGENT.md).

With `--online` it can search the web and read pages, and each search and each
page is asked for. The search needs no account or key: it reads DuckDuckGo's
page for browsers without JavaScript, as a text browser would. A page is not
handed to the model whole: told what it is looking for, the fetch returns the
paragraphs about that, in the page's order and within a budget, so a long
page costs a few hundred tokens rather than thousands. A search or an
address that carries text it read from one of your files is marked as that
before you are asked.

## Code you can prove: `spec`, `prove`, `ask`, `check`, `verify`

And for a program you want proved, starting from a specification:

```bash
dawnr spec "Write a function that returns the largest element of a non-empty list." \
  --test "assert largest([1, 5, 2]) == 5" --test "assert largest([-3, -1]) == -1" --save largest.t
dawnr prove largest.t --save-python largest.py
```

`dawnr spec` shows the specifications the model proposes that hold on your
tests and at an independently written solution's answers, each with the share
of wrong results it rejects. You read them, and the one you keep is what gets
proved. `dawnr prove` asks the model for a body that keeps your specification
unchanged, lets the provers decide, tells you what else your specification
would accept if it is loose, and writes the function in Python. Give it your
own examples with `--test` and it will say so when a proved program still
fails one of them, which means the specification is not yet what you meant. You can also
write `largest.t` yourself ([the notation](../t/SYNTAX.md)). Or ask in one step
and let dawnr choose the specification:

```bash
dawnr ask "Write a function that returns the larger of two numbers." \
  --test "assert larger(3, 5) == 5" --test "assert larger(9, 2) == 9" --save-python larger.py
```

Tests may use whole numbers, strings, lists, tuples and lists of lists; when a
test uses something `t` has no value for yet (a decimal number, a dictionary),
dawnr says so before asking anything.

Give tests when you can. Without `--test`, in a terminal, `dawnr ask` runs a
few drafts on small inputs and puts their results to you as examples to accept
or correct, and what you accept becomes the tests. Measured with a benchmark's
reference solution standing in for the person, on 80 questions: two or more
examples were made for 64, and an answer was shown for 9 where the benchmark's
own tests gave 6. But 3 of the 9 were proved answers to a slightly different
question, one the accepted examples did not rule out, where all of the answers
shown with real tests were right
([the record](../t/PREDICT-2026-10-05-examples.md)).

Nobody has to take the answer on trust, including from you. Add
`--certificate larger.cert.json` to `ask` or `prove` and dawnr writes the
answer's record: the program, its specification, the tests, the Python, and
the independently written solution the specification was held against. Anyone
with dawnr installed can replay it, with no model involved:

```bash
dawnr check larger.cert.json
```

That runs the tests again, searches for an input that breaks the
specification, runs the provers on their machine against the program and its
sabotaged twin, and runs the Python beside the proved program. It prints
`REPRODUCED`, `FAILED` with the first thing that did not hold, or
`UNDECIDED HERE` when nothing failed and no prover there finished; a prover
their machine lacks is named, never counted. A certificate
whose program, specification, Python or recorded tests no longer agree with one
another fails. The digests are in the same file, so they show a slip and not
who made it: the question's words are not checked, and somebody can write a
whole new certificate. What a replay cannot tell them is whether the specification is what
you meant, and it says so.

The Python that comes back refuses what was not proved: an input outside the
program's `requires` raises `ValueError`, an argument of another type raises
`TypeError`, and that guard is itself run beside the proved program before
the function is shown.

If you already have the function, start from it:

```bash
dawnr verify largest.py
```

dawnr runs your function in the sandbox to see what it does, asks the model
for a specification that holds at your function's own answers and then for a
`t` program that meets it, and shows the pair only when that program answers
as yours does on every input tried and the provers prove it. Annotate the
parameters (`int`, `bool`, `str`, and lists and tuples of them such as
`list[int]` or `list[tuple[str, int]]`) or give examples with `--test`. The command prints `MATCH:` when it shows a twin
and `NO MATCH SHOWN:` when it cannot show one. A match names the
proved `t` program and reports how many compared inputs your Python matched,
including your examples. The comparison keeps the ordinary draws and tries
integers from the Python source and their neighbours with a separate draw budget.
It draws them at integer positions inside collections, map keys and values,
tuples and records as well as at integer parameters.
It tries the selected function's boundaries first when it can identify a plain
definition. A literal counts as probed when its exact integer occurs in a
comparison argument that ran, including inside a collection or in a refusal
check. The report counts distinct mined integers, probed integers and skipped
integers by reason, including the draw budget. If mining fails, it gives the
reason and runs the ordinary comparison. A verify certificate saves the ordered
inputs and answers as typed JSON. Set elements and map entries can appear in
any order when counting distinct supplemental inputs. Two different `t`
constructors can require separate comparisons at the same Python argument.
The archive keeps the order used in the assertion. On replay each explicit
Python example keeps its own result type, and the `t` program must pass the
corresponding `t` test.
Each probe also saves its original `t` arguments, including constructor names
and exact fractions. Replay runs the interpreter on those arguments. For a
generated call it applies the same conversion to Python as the live comparison
and checks the result and any array writes. When the archive cannot represent a
value, verification declines that candidate and names the reason. An archive
that lacks the original `t` arguments cannot reproduce that comparison.
Python strings that contain surrogates can be stored as lists of code points.
If the Python gives a different answer on a later run, replay fails and names
the input. Older verify certificates without
a record of their inputs report the Python comparison as unchecked.

Seeding is a best effort to catch honest boundary mistakes. If the module rebinds
a function, its source hints can miss a boundary while the sandbox still calls
the function the module actually binds. A trigger computed
at run time or decoy literals inside the function can hide a wrong answer.
Only the `t` program has a proof. The Python verdict says how many inputs were
compared. The texts dawnr draws for a Python function are plain ASCII, and `t`'s
`upper` and `lower` change ASCII letters only: give an example with other text if
your function meets any. It is
not an easier way in than a question: on 111 held-out functions in one run it
found a proved twin for 9, where `dawnr ask` showed an answer for 7 of the same
questions ([the record](../t/PREDICT-2026-10-05-verify-python.md)). What it adds
is the comparison with the function you already have.

The same command takes a Rust file:

```bash
dawnr verify largest.rs
```

dawnr compiles the file alone with `rustc` inside the sandbox (no Cargo and no
other crates) and runs your function there. It reads one free function whose
parameters are integers, `bool`, text, `Vec`s and slices of them, and tuples;
it may also return an `Option` or a `Result`. It is compiled as a debug build:
overflow checks and debug assertions are on, so an input your function panics
on is an input it gives no answer for: those inputs are set aside and counted
in the output. A generic function is posed with
`i64`, a `Result` is compared only where it is `Ok`, and a `&mut` argument
comes back as part of the answer; the output says so each time. Examples come
from `--test` (the `assert f(...) == ...` form, or a direct
`assert_eq!(f(...), value)`), then from direct assertions in the file's own
tests, then from the function itself. Rust counts the bytes of a text and t
counts its characters, so one example is always on text that is not plain
ASCII: when none of the examples is, one more is taken from your function, and
the output says so. Where a parameter is a text, the comparison also tries the
texts written in your file, whole, and the characters written in it, your
function's own first, set inside, before and behind the text of an example,
at most 96 inputs in all: the drawn inputs alone are mostly control
characters, which a function that reads only some characters gives no answer
on. Rust files need
Linux with bubblewrap for now, and `--certificate` is not available for them
yet.

For a plain function dawnr can read the program's body out of your Rust by
rule, so that the model writes only the specification. That body is tried under
each specification your function supports before the model is asked for one, and
goes through the same checks; the output says so when it is the one shown. It
needs Dafny and a small helper built once with `python3 t/rust_syntax.py
--build` (this needs `cargo`). It reaches few functions so far: it reads 6 of
the 731 in the collection named below
([the record](../t/PREDICT-2026-12-15-rust-reader.md)), and a body with a loop
is seldom proved this way, because the loop's invariants are still missing.
Where it cannot read your function, everything goes on as without it.

The Rust route was measured with two models that had never seen `t`, each
given the language's reference with every question. On 161 documented
functions from a public collection of algorithms in Rust, Qwen4-35B-A3B showed
a proved twin for 14 and Command A for 6, 16 between them
([the record](../t/PREDICT-2026-12-12-rust-verify-posing.md)). A second run of
Qwen4-35B-A3B on the same functions showed 10, 8 of them among its first 14:
the same question got another reply in the second run more often than not, so
a count from one run is one draw. Read by hand, one of those 10 is not its
function: `infix_to_postfix` was matched by a program that returns its text
unchanged, on compared inputs that were all letters and digits
([the record](../t/PREDICT-2026-12-14-rust-ask-again.md)). The texts and
characters of the file were added to the comparison because of it. Held
again with them, that program is refused at the input `x+y`, and the other
33 twins the three runs showed still agree. Six of those are twins of
functions that take a text; the added inputs do not reach the other 27
([the record](../t/PREDICT-2026-12-14-rust-text-inputs.md)). dawnr's own
model has not been measured on Rust files yet.

With `--ask-again N`, a function for which nothing was shown gets one more
step: each reply the parser or the well-formed check refused goes back to the
model with what the check said of it, at most N times. It is off unless you
ask for it, because it asks nearly as many questions again as the two routes
do. It was measured once, with `--ask-again 2`, in that second run: 10
functions had a twin without the step and 14 with it. The 4 came at 311
questions a twin, where the routes' own came at 142 in that run and 101 in the
first. Two of the 4 had a twin in the first run without the step, so this one
run does not show that handing back the check's words finds more twins than
asking afresh would
([the record](../t/PREDICT-2026-12-14-rust-ask-again.md)).

## Findings worth a maintainer's time: `triage`

A scan of a C file (`python3 t/native_scaffold.py SOURCE.c --scan --out SCAN_DIR`, see
[NATIVE-CASES.md](../t/NATIVE-CASES.md)) lists each function where it found a failing input. Some of those inputs no
caller in the project sends, and some behaviour is on purpose. `triage` takes the finished scan and sorts it:

```bash
dawnr triage SCAN_DIR --project PROJECT_DIR --domain PROJECT.domain.json --json report.json
dawnr triage --mark 'scan:ID' useful --why "fixed in the next release"
```

What you give it is the scan folder (or a folder of `scan-*` folders), the project the scan ran on, and, if you have
one, the project's domain file: a JSON file that says who sends each input, what an internal function's callers
promise, and what the project says is intended. Each line in it carries its source.

What you get is three lists, **shown**, **unknown, a person decides** and **held**, and for each finding the reason and
where the reason comes from. A held finding is hidden from the shown list and kept in the report, so you can overrule
it. In this order, `triage`:

1. counts the callers of each function and what each passes;
2. puts the domain file's facts and the callers' beliefs in front of the case and checks the proof again, which can
   hold a finding back only when the check under those facts is complete;
3. applies named rules, and the first that fires decides (a domain file error is shown first, then the holds that rest on
   stated facts, then the shows by a real sender, so a finding the callers rule out or the project calls intended stays held
   even when a real sender sends the input further up). The rules decide every
   finding: a raw finding is shown only when the domain file names a real sender of its failing input, or a trusted sender's
   stated values still reach the failure, or when the domain file is in error, and every other finding is held, with a reason that says how to show it. Most rules come from a
   maintainer's reply on a public pull request or from a paper; the rule that holds a draft the scan itself marked as a
   guess rests on that marking, and the rule that shows a domain file error rests on the engine's vacuity control;
4. for a finding the rules showed because a real sender sends its input or a trusted sender's stated values still reach the failure, when a provider is connected
   (`dawnr model connect`) and you did not give `--no-model`, has a model answer a checklist of six questions. Code turns the
   answers into show, hold or unknown. A hold from the checklist holds the finding, and the report says the rule
   overruled; a show, an unknown, or a checklist that cannot run (for instance because the model server is down) leaves the rules' show standing. The model never touches a proof or a verdict, and it can
   answer unknown. Every call it makes is recorded in your data folder.

The model runs whenever a provider is connected. The 2026-12-17 measurement first found it held a useful finding.
The cause was a contradiction in the code that turns the answers into a decision. After the fix, re-scoring the
recorded answers found it holds none, so the decision rule written before the run says it runs
([the record](../t/PREDICT-2026-12-17-taste-filter.md), its amendment).

With `--no-model`, or with no provider, triage runs on its rules alone, and the rules' show stands with no check. A finding
no sender supplies is held, with a reason that says to name who sends its inputs in the domain file. With no provider,
triage says so. `--model` is still accepted; if you give both
options, the last one counts. If a provider is configured but dawnr's model gateway cannot start, triage stops; give
`--no-model` to run on the rules alone.

The caller counting handles C only, does not see calls through function pointers or macros the preprocessor did not
expand, and counts rather than proves. Triage runs CBMC and the C compiler on your machine, which takes time on a long scan.

`--mark ID useful|not-useful` records, in your data folder, whether a finding turned out to be worth a maintainer's
time. It needs no model and changes nothing else.

The filter was measured on 2026-12-17 with `t/taste_measure.py score`, on the 37 pull request cards from 2026-12-01 on
and 9 scan rows. With the rules alone, 7 of the 43 findings shown went unused; showing everything leaves 10 of 46
unused. Adding the model first left 7 of 42, with 1 useful finding held by the model. After the decision fix, the
re-score leaves 7 of 43, with none held by the model. The bar in Sadowski et al. 2018 is
under 10%, so the filter does not reach it yet, and the test is thin: one not-useful pull request card, and the 9 scan
rows shaped the idea ([the record](../t/PREDICT-2026-12-17-taste-filter.md)). On raw scan findings alone, all 6 it
showed went unused. These sets cannot show whether the bar is reached, because the cards are almost all useful and the
scan rows all unused; a real test needs raw findings with both outcomes, such as `--mark` given before looking at what
triage decided. These numbers are for the filter before R8, the rule that holds a raw finding no sender of the domain file
supplies. The filter with R8 was put to a blind-marks test on 2026-12-20, on 104 fresh raw findings from scans of 24
projects (11 gave findings), with a model's marks in place of a person's (a swap that a study of it found unsafe for this
kind of label, so this is not the registered measure). 1 finding was marked useful, which is too few to tell by the test's own rule; of the 65
findings the filter showed, 64 were marked not useful
([the record](../t/PREDICT-2026-12-17-taste-marks.md)). A fresh test on other people's closed pull requests was
stopped before it scored anything: a trial rebuild of 167 merged pull requests from other months kept none, and of the
49 whose file preprocessed, the draft refused 42, 33 of them because they take a pointer to a struct (it builds
such pointers since 2026-12-27; neither the trial nor the numbers above were measured again). The domain file's format, the rules, the checklist, the report and
the sources are in [t/TASTE.md](../t/TASTE.md).

## Documents: `cite` and `extract`

And for documents rather than code, two commands answer only from your own
files:

```bash
dawnr cite "When is payment due?" invoice.txt
dawnr extract invoice.txt --field "total(number): the amount due" --field "due(date): when payment is due"
```

The files can be plain text in any common encoding, Word documents, saved
web pages or PDFs (read with `pdftotext` when your machine has it and with
dawnr's own copy of PDFium when it does not; a quote from a PDF is shown with
its page), in any script: sentences are found by
Unicode's rules, so a Chinese, Arabic or Hindi document is read sentence by
sentence, and an amount written `1.250,00` is read as a person there would
read it. Only English has been measured. `cite` answers in claims that each quote
one of your sentences word for word, or says the files do not hold the answer. When the model's reply cannot be
used, both commands say that, and do not report it as missing from your files. A number is read as it is written: a
minus sign counts, but a word after it does not (`1.2 million` is 1.2), nor do the brackets accounts put around a
loss. `extract` fills each field
with words that are in one of your sentences and prints that sentence
beside it; a number or date field is offered only words that read as one; a
field nothing states is left empty. Neither can write a value that is not in
your files. Whether the words picked are the right ones for the field is
what the printed sentence is for: measured on 600 questions (SQuAD 2.0, half
of them about something the paragraph does not say), two values in three
that `extract` showed were exactly right, the same as the model filling a
JSON schema, and it stayed silent on 77% of the absent ones where the schema
did on 72% ([DISCLAIMERS.md](DISCLAIMERS.md)).

## Numbers: `calc`

And for a question with numbers in it:

```bash
dawnr calc "A recipe needs 2.5 cups of flour for 12 muffins. How many cups for 30?"
```

The model reasons its way to a number in words, as it does best. It is then
asked separately, three times, to write the working as a few lines of
arithmetic, which dawnr computes exactly (in fractions, so no rounding error
creeps in). The number is shown only when a working computes that same
number, and that working is printed, because it is the reading of your
question that was computed. On 300 grade-school word problems it had not
seen (GSM8K) it answered 260, and 254 of those were right; the same model
answering in words alone was right on 282 of the 300. So it shows one wrong
answer where the model alone shows three, and withholds about one right
answer in ten.

## Tools for a model: `tools`

And for programs that give a model tools to call:

```bash
dawnr tools tools.json "Book me a table at Luigi's."
```

A model offered a tool fills in every value the tool requires, whether you
gave one or not. dawnr hands a call back only when each value it passes was
said in the conversation, or is the tool's own default, or is a choice among
the tool's listed values that the conversation makes; otherwise it asks for
the parameter by name and shows what the model proposed. On 300 requests
with a required value missing (When2Call), the model alone called a tool 203
times and 50 with the check; of its 214 right calls on complete requests,
203 were still handed back. The same check runs behind the local API for
any chat request that offers `tools` (model `dawnr-tools`), so a program
written for OpenAI's tool calling gets it by changing the address.

## Model providers

```bash
dawnr model connect
# Or configure a provider non-interactively:
dawnr model connect --provider bedrock --name work --region us-east-1 \
  --model YOUR_BEDROCK_MODEL_ID
# Set AWS_BEARER_TOKEN_BEDROCK through your shell or secret manager.
dawnr model list
dawnr model test work
dawnr ask "..." --test "..."
```

Profiles can be selected for `assistant`, `writer`, or `reference`; the default
`dawnr model connect` selects the new profile for all three. `dawnr model use
NAME --role ROLE` changes one role. Presets cover OpenAI, OpenRouter, Gemini,
Amazon Bedrock API keys, Anthropic, Ollama and LM Studio. The gateway also
supports custom OpenAI-compatible endpoints. `dawnr model models NAME` lists
models where the upstream supports it; Bedrock's recommended runtime endpoint
does not provide this operation, so use the model ID from the Bedrock console.

Every model response remains untrusted: tests and proof checks run locally.
`dawnr model test NAME` probes chat, tool calling, and JSON Schema output with
three small provider requests; `--quick` checks chat only. Unsupported
capabilities are reported as "not confirmed" and make the full test fail.
Streaming, image messages, and provider-specific controls without an explicit
translation are rejected. Remote endpoints must use HTTPS. Read
[PRIVACY.md](PRIVACY.md) to see what a hosted provider receives.

## As a checker for the assistant you already use: `mcp`

If you already use an AI assistant that speaks the Model Context Protocol
(Claude Code, Claude Desktop, Cursor and others), dawnr can be its checker,
with no dawnr model involved:

```bash
claude mcp add dawnr -- dawnr mcp
```

The assistant then has five tools: the `t` language on one page, `prove` (a
program it wrote goes through the same gate and comes back with a
certificate, or with the check that stopped it), `check_certificate`,
`compute` (its arithmetic computed exactly, and used only if separate
workings agree on your question's own numbers) and `check_quotes` (is each
quoted sentence in your text word for word). Its model is the writer and is
trusted exactly as far as dawnr's own: not at all.

## The page and the API: `ui` and `serve api`

If you would rather not use a terminal, `dawnr ui` starts Dawnr's local gateway
and opens a page in your browser (`dawnr serve api` does the same and prints the
link instead of opening it). The page has everything above (ask, check a
function you have, prove a specification, answer from your files, numbers,
replay a certificate), and the same address is an HTTP API for programs:
`POST /v1/jobs` with `{"kind": "ask", "question": ..., "tests": [...]}`
returns a job to poll, cancel, and fetch a certificate from. It listens on
your machine only, and every request needs the token in that link. A chat
program that takes an OpenAI-compatible address and key can use it as well:
give it `http://127.0.0.1:8713/v1` and the token, and its model picker lists
`dawnr-ask`, `dawnr-verify`, `dawnr-calc` and the rest; what you type is read
as that kind of question and the reply is the gate's own.

## Every option

`dawnr help COMMAND` prints the same for one command.

| command | options |
|---|---|
| `dawnr`, `dawnr do "TASK"` | `--read-only` reads and explains, and changes nothing. `--root DIR` lets it read another folder (repeat it). `--online` turns the web tools on. `--yes` applies proposed changes without asking |
| `ask "QUESTION"` | `--test` an example (repeat it). `--save-python FILE`, `--save-t FILE`, `--certificate FILE` write what was shown |
| `prove SPEC.t` | `--test`, `--save-python FILE`, `--certificate FILE` |
| `spec "QUESTION"` | `--test`, `--save SPEC.t` |
| `verify FILE.py` or `FILE.rs` | `--fn NAME` when the file has more than one function. `--test`. `--ask-again N`. `--edition YEAR` for Rust, 2021 if left out. `--save-python FILE`, `--save-t FILE`, `--json FILE`. `--certificate FILE` for Python only |
| `check CERTIFICATE.json` | `--spec SPEC.t` also requires that the program keeps this specification unchanged. `--json REPORT.json` |
| `triage SCAN_DIR` | `--project DIR`, `--domain FILE`, `--model`, `--no-model`, `--json OUT.json`. `--source FILE` names the file the scan ran on when its name is not one file under the project. `--mark ID useful` or `not-useful`, with `--why TEXT` |
| `cite "QUESTION" FILE ...` | none |
| `extract FILE ...` | `--field "name: description"` (repeat it), `--json OUT.json` |
| `calc "QUESTION"`, `tools TOOLS.json "REQUEST"` | `--json OUT.json` |
| `model connect` | `--provider`, `--name`, `--region`, `--url`, `--model`, `--api-key-env`, `--context-tokens` |
| `model add NAME` | `--url`, `--model`, `--api-key-env`, `--context-tokens`, `--adapter openai-compatible` or `anthropic` |
| `model use NAME`, `model test NAME` | `--role assistant`, `writer`, `reference` or `all`; `--quick` |
| `model list`, `models NAME`, `remove NAME`, `adapters` | none |
| `serve start`, `stop`, `status`, `api` | none |
| `forget` | erases saved journals, jobs, triage records and marks, and run files. `--all` also removes provider settings and installed tools |
| `ui`, `mcp`, `doctor`, `version` | none |

The scan that `triage` reads is `t/native_scaffold.py`: `--project-root DIR` links callees from the project's other files, and `--sample-length N` sets how
long the arrays and strings of the native draws may be (at most 256). [t/NATIVE-CASES.md](../t/NATIVE-CASES.md) has both, and what the verdict `disagreement` means.

## Time, provers and the sandbox

How long a question takes depends on your model provider and on which provers
are installed: every draft that passes its tests waits for them. `dawnr doctor` shows what is installed and
which provider profiles are configured. dawnr runs code the models write only inside a sandbox
(bubblewrap on Linux, Apple's Seatbelt on macOS). On Ubuntu 23.10 and newer,
which restrict the sandbox by default, run once: `sudo bash t/apparmor-bwrap.sh`.
The installer sets up Dafny; adding the other six
provers (see [t/README.md](../t/README.md)) lets an answer be proved up to seven

