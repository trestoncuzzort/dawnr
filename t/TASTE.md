# Findings worth a maintainer's time: `dawnr triage`

A scan of a C file lists a function as a candidate when a counterexample CBMC found is confirmed by a compiled run, or
when the native sampler gets a sanitizer report ([NATIVE-CASES.md](NATIVE-CASES.md), "Drafting a case"). A candidate is
a real failure of the function as drafted, and can still be a poor thing to hand to a maintainer: the input may be one
no caller in the project ever sends, or the behaviour may be on purpose. `dawnr triage`
takes a finished scan and sorts it into what a maintainer would act on, what to hold back, and what only a person can
decide. Nothing is deleted, and no model decides a proof.

```bash
python3 t/native_scaffold.py SOURCE.c --scan --out SCAN_DIR -I include/ --cbmc cbmc
dawnr triage SCAN_DIR --project PROJECT_DIR --domain PROJECT.domain.json
```

What you get is a list: **shown** findings, **unknown** ones for you to decide, and **held** ones, each with the reason
and where the reason comes from. A held finding is hidden from the shown list and stays in the report.

This page says what the filter does. It was measured on 2026-12-17 with `t/taste_measure.py score`, on the 37 pull
request cards from 2026-12-01 on and 9 scan rows. With the rules alone, 7 of the 43 findings shown went unused; showing
everything leaves 10 of 46 unused. Adding the model first left 7 of 42, with 1 useful finding held by the model. After
the decision fix described below, the re-score of the recorded answers leaves 7 of 43, with none held by the model. The bar
in Sadowski et al. 2018 is under 10%, so the filter does not reach it yet, and the test is thin: one not-useful pull
request card, and the 9 scan rows shaped the idea ([the record](PREDICT-2026-12-17-taste-filter.md)). That one card,
Subsurface #5209, is also the source named for rule R1 and checklist item C6 below, so it is not held out; the check
showed it anyway, so the score was not helped by this.

These numbers are for the filter before R8, the rule that holds a raw finding no sender of the domain file supplies (see "The
named rules"). The filter with R8 was put to the blind-marks test on 2026-12-20, with a model's marks in place of the person's: 1 of 104 fresh raw
findings was marked useful, which is too few to tell by that test's rule, and of the 65 findings the filter showed, 64 were marked not useful (see
"The blind-marks test" below).

The same run says more about raw scan findings, the part the filter is for: it held 3 of the 9 scan rows, and all 6 it
showed went unused. The 8 raw findings behind merged fixes went through caller counting and the gate only, and the gate
held none of them; what the rules and the model would do with them was not measured. Neither set can show whether the bar is
reached: 36 of the 37 December cards were useful, so showing everything already leaves 1 of 37 unused; and since every
scan row is unused, holding every raw finding would reach the same 1 of 37 with no judgement at all, while holding the 8
raw findings behind merged fixes, which that share does not count. A real test needs
raw findings with both outcomes, each labelled by a decision about that finding, such as `--mark` given before looking at
what triage decided. The prediction file's amendment says this in full.

## Why a filter, and what it must not do

A static analysis tool is judged by whether its users act on what it says. Google's account of building such tools
(Sadowski et al., CACM 2018) counts a finding as an "effective false positive" when developers took no positive action
after seeing it, asks that analysis results shown during code review produce less than 10% effective false positives,
and says that a tool which wastes developer time with false positives and low-priority issues makes developers lose
faith and ignore its results. The paper says nothing about hiding findings. The two rules that follow are this
filter's own choices, not the paper's:

- It hides nothing for good. A held row is kept in the report with the rule that held it, so a person can overrule it
  and a wrong rule can be found out. When a hold beat a show by R4, the reason says that R4 would have shown it, and the row's
  `also` lists the other rules that fired.
- When rules disagree, the holds that rest on stated facts (R1 and R6) beat a show by R4, because a finding that does not come
  through the callers, or that the project says is intended, is not worth a maintainer's time whoever sends the input
  further up. The report keeps the fact that a sender was named: the held row's reason carries the sentence "Rule R4 would have shown it: " followed by R4's
  reason, before its "Rule from" line, its sources include R4's, and its `also` field lists R4. Nothing is deleted, so a held row can be found and overruled.

## How a finding is decided

For each finding in the scan, in this order:

1. **Caller counting.** Find the calls to the function in the project and sort what each one passes.
2. **The domain gate.** Put what the domain file and the callers support in front of the case as assumptions and
   check the proof again.
3. **The named rules** (below). The rules decide every finding. A raw finding is shown only when R4 says a real sender
   sends its input or a trusted sender's stated values still reach the failure, or R7 says the domain file is in error. Every other finding is held, by R1, R3, R6 or R8, with a reason.
4. **The checklist.** Only for a finding R4 showed, and when a provider is configured and you did not give
   `--no-model`: a model answers six questions and plain code turns the answers into show, hold or unknown. If the
   checklist holds the finding, the row is held and its `overruled` field says R4. If it shows the finding, cannot decide or cannot run (for instance
   because the model server is down), R4's show stands. A finding R7 showed is never sent to the model.

With `--no-model`, or with no provider, R4's show stands with no check. No finding is left without a rule, so none is shown
for lack of one: a finding no sender supplies is held by R8, and its reason says how to show it, which is to name who sends
its inputs in the domain file.
The model runs by default. The 2026-12-17 measurement first found the model step held a useful finding. Both of its
holds came from a contradiction in the decision code, which C6 below now settles. The re-score of the recorded answers
found it holds none, so the decision rule written before the run says the model runs. The numbers, and the amendment
that re-scores them, are in [t/PREDICT-2026-12-17-taste-filter.md](PREDICT-2026-12-17-taste-filter.md).

## The domain file

A domain file is a JSON document that states what the code does not hold: who sends each input, what a function's
callers promise, and what the project says is intended. Each line carries its source. Reading the file never runs
anything. It is checked when it is read: a file with an unknown key, a missing field or an assumption that is not one
plain C condition is refused with the field named. A byte-order mark and Windows line endings are accepted.

This example is **illustrative**: the names are real libcoap functions; the line numbers and the callers' values are
illustrative, not checked.

```json
{
  "format": "dawnr-domain/1",
  "project": "obgm/libcoap",
  "revision": "dbe1ca0",
  "public_headers": ["include/coap3"],
  "senders": [
    {"entry": "coap_pdu_parse", "input": "data", "sender": "network", "trusted": false,
     "source": "https://datatracker.ietf.org/doc/html/rfc7252"}
  ],
  "assume": [
    {"function": "coap_base64_encode_buffer", "line": "src_len == 16 || src_len == 20",
     "why": "internal; its two callers pass 16 and 20 bytes", "source": "src/coap_oscore.c:123"}
  ],
  "intended": [
    {"function": "hashlittle", "what": "reads whole words past the key end; a separate path exists for memory checkers",
     "source": "lookup3.c comment"}
  ]
}
```

- **`senders`**: who sends one input of one entry function. `sender` is one of `person`, `config_file`,
  `device_file`, `program`, `network`, `internal` or `tests`.
  - `person`: someone types it, such as a flag, a config key or a mission plan.
  - `device_file`: a file written by a device, such as a dive log.
  - `program`: another program, over a protocol.
  - `trusted` matters for `program` and `network`. An untrusted network peer can send any value, as in
    [libcoap #2230](https://github.com/obgm/libcoap/pull/2230), an option delta above 65535, which was merged. A trusted
    program peer sends only what real senders send, as in
    [PX4 #29134](https://github.com/PX4/PX4-Autopilot/pull/29134), which was closed.
  - A trusted sender may carry `real`, a C expression for what real senders send. A person, a config file, a device
    file or an untrusted sender never gets `real`: every value from them is real, so there is nothing to narrow, and
    the file is refused if it says otherwise.
- **`assume`**: a C condition over the case's input names, for one function. The gate checks it. It is never taken on
  trust.
- **`intended`**: behaviour the project says is on purpose.
- **`public_headers`**: directories whose headers make a function public, besides `include/`. A function is public when
  it is not `static` and a header under `include/`, or under a listed directory, declares it.

Without `--domain`, nothing is stated except that `include/` is public.

## Caller counting, and its limits

A function's callers show what its users believe about it: a caller that checks a length before the call and one that
does not are two beliefs about the same input. The idea comes from Engler et al., SOSP 2001, which reads such beliefs
off the code, and the sites that break a belief most callers hold are the ones to look at (Kremenek and Engler, SAS
2003). For each parameter the count lists the call sites, what each passes, the belief every caller holds, and the
deviant sites.

A belief forms only when there is at least one call site, every site passes something with a known bound, and the
function is not public and its name is not used as a value. A public function has callers outside the project, so the
callers seen here prove nothing about it and make no assumption for the gate. A function whose name stands in an
initializer, an assignment, an argument, a return or `&f` can be called through that value, and those calls are not
seen, so it forms no belief either, and the parameter's note names the place. A file with a call is run through the C preprocessor, so a macro that calls the
function counts as a call. A file that does not preprocess, for instance because a generated header is missing, is read
as plain text, and its sites say so.

The limits, the first three of which every report repeats:

- C only.
- Calls through function pointers and macros the preprocessor did not expand are not seen.
- It counts. It does not prove. The gate and the proof tools decide what is proved.
- R4 reads the senders of all the function's parameters, because a witness names every input of the case, not the ones the failure needs.

## The gate's outcomes

The gate copies the case, adds the assumptions to the top of its harness, and runs the engine's check on the copy and
on its `vacuous` control. A sampler then takes a second look. The outcome is one of:

| outcome | meaning |
|---|---|
| `held_by_domain` | the check is complete under the assumptions, and the control that contradicts them says vacuous |
| `survives` | a counterexample remains, or the sampler finds a sanitizer report in a draw that meets the assumptions |
| `vacuous_domain` | the assumptions rule out every input: a domain file error |
| `unknown_at_bound` | incomplete, a timeout, or arrays the assumptions need are longer than a redraft may go: never held on the gate's account (R8 may still hold it as latent, and its reason says the check did not finish) |
| `no_assumption` | nothing applies |
| `gate_error` | a line the gate refuses, or a case or tool that did not run |

Only `held_by_domain` lets a rule hold a finding on the gate's account, and `unknown_at_bound` is never held. If triage
stops on a row, the row is kept as unknown with the error named in its reason, so a row nobody could gate is never read
as one nothing was wrong with.

## The named rules

R1, R4 and R5 come from a maintainer's reply on a public pull request, R2 and R8 from published papers, and R6 from a
project's own comment in its source. R3 rests on the scan's own marking of a draft as a guess, and R7 on the engine's
vacuity control ([NATIVE-CASES.md](NATIVE-CASES.md)); neither has a reply or a paper behind it. A rule that fires decides, except that the checklist may hold a row R4 showed.
The order of precedence is R7 (show), then R1 and R6 (hold), then R4 (show), then R3 (hold). R8 holds what none of them decided,
so every finding has a rule. R1 and R6 come before R4 because Pulse-X counts a bug as latent when it depends on the calling
context: when the check is complete under the callers' beliefs or the documented preconditions (R1), the failing value does not
come through the callers, even if a real sender sends the input further up, and a behaviour the project lists as intended (R6) is
held whoever sends the input. R4 comes before R3 because R3's own reason says no domain fact supports the failing input, which is
false when R4 fires. The decision names the rule that decided and lists every other rule that fired, then R2 when it fired.

R8 follows Pulse-X (Le et al., OOPSLA 2022), which reports a bug only when it is manifest, that is, when it does not
depend on the calling context. A dawnr finding fails for inputs dawnr chose itself, so it is latent unless something real
supplies the failing input, and in dawnr that is a sender the domain file names. R2 used to show a finding because some call
sites guard an input and others do not. That is deviance, and it does not show that anything real sends the failing value,
so R2 is now a note: it is listed in `also`, and R8's reason names the deviant sites.

R8's reason says what is true of the row. With no domain file it says there is no domain file to say who sends the inputs. With a
domain file that names senders for the row but none of them real (all trusted, `internal` or `tests`), it says the file names only
senders that are not real for them and does not show that they send a failing value. Otherwise it says no sender in the domain file sends them. When the gate's outcome is `gate_error` or `unknown_at_bound`,
it adds that the check under the domain file did not finish, so the file's assumptions were not tested on this finding (with no domain
file, that the check did not finish, so the callers' beliefs were not tested). The inputs it
names are the keys of the scan's witness, or else the names in the sampler's first draw (a line `N: name=hex ...`).

| rule | decision | the rule | where it comes from |
|---|---|---|---|
| R1 | hold | The domain file and the callers state assumptions that rule out the failing input, and the check under them is complete. | [subsurface #5209](https://github.com/subsurface/subsurface/pull/5209) |
| R2 | note, never decides | Some call sites guard the input and others do not. It is listed in `also`, and R8's reason names the deviant sites. | [Engler et al. 2001](https://web.stanford.edu/~engler/deviant-sosp-01.pdf) |
| R3 | hold | The scan marked its own draft as a guess, and no caller or domain fact supports the failing input. | the scan's own marking, [native_scaffold.py](native_scaffold.py) |
| R4 | show | A person, a config file, a device file or an untrusted program or network sends the input, so any value is real; or the gate's outcome is `survives` under a trusted sender's `real` values, so the values the domain file says that sender sends still reach the failure. | [PX4 #29121](https://github.com/PX4/PX4-Autopilot/pull/29121), [libcoap #2230](https://github.com/obgm/libcoap/pull/2230), and for the second case [Pulse-X](https://discovery.ucl.ac.uk/id/eprint/10146384/1/3527325.pdf) |
| R5 | (the reason R1 gives) | A trusted program sends the input and the failing value is outside what that program records sending. | [PX4 #29134](https://github.com/PX4/PX4-Autopilot/pull/29134) |
| R6 | hold | The domain file lists the behaviour as intended. | [json-c linkhash.c](https://github.com/json-c/json-c/blob/master/linkhash.c) |
| R7 | show | The assumptions rule out every input, so the file or the callers' reading is wrong: shown as a domain file error. | [NATIVE-CASES.md](NATIVE-CASES.md) |
| R8 | hold | Held as latent: the finding fails only for some values of its inputs, and no sender in the domain file sends them. | [Pulse-X, Le et al. 2022](https://discovery.ucl.ac.uk/id/eprint/10146384/1/3527325.pdf) |

R4's second case rests on the same paper: a real caller passes the failing input. Its reason says the stated values still reach the
failure "for the inputs it names", and its source is Pulse-X alone. The inputs no sender is named for are still dawnr's own draws, so
when a model runs, the checklist (C1 and C2) is the check on them; without one, nothing is.

R5 never decides on its own. When R1 holds a row because of a trusted sender's `real` expression, the reason says R5:
the value is outside what real senders send.

## The checklist, and what the model may and may not do

For a finding R4 showed, a model answers six questions. Each answer comes from a fixed list, and `unknown` is
always allowed:

| item | question | answers | where it comes from |
|---|---|---|---|
| C1 | Who sends the input that triggers it? | person, config_file, device_file, program, network, internal, tests, unknown | [PX4 #29134](https://github.com/PX4/PX4-Autopilot/pull/29134) |
| C2 | Does a real sender send that value? | yes, no, unknown | [PX4 #29134](https://github.com/PX4/PX4-Autopilot/pull/29134) |
| C3 | Is there an exact wrong result a user would see, not "could be stricter"? | yes, no, unknown | [PX4 #29128](https://github.com/PX4/PX4-Autopilot/pull/29128) |
| C4 | Is it reachable only by breaking a documented rule, such as misconfiguration or misuse of the API? | yes, no, unknown | [PX4 #29661](https://github.com/PX4/PX4-Autopilot/pull/29661) |
| C5 | Is it documented or intended behaviour? | yes, no, unknown | [json-c linkhash.c](https://github.com/json-c/json-c/blob/master/linkhash.c) |
| C6 | Do the callers already rule the input out? The caller counting is given as text. | yes, no, unknown | [subsurface #5209](https://github.com/subsurface/subsurface/pull/5209), [Engler et al. 2001](https://web.stanford.edu/~engler/deviant-sosp-01.pdf) |

Code makes the decision from the answers alone:

- **Hold**, in this order: C3 no; C4 yes; C5 yes; C6 yes, unless C2 is yes and C1 is a real sender or a program
  (when the answers say a real sender sends that value, it outranks the callers inside the checklist, because a model's reading of the callers' code is weaker evidence than R1's
  complete check under stated beliefs; among the rules a complete check under the callers' beliefs beats a named sender, so the two
  layers differ on purpose; the code reads the answers' labels and does not check that the reason names the sender); or the sender is a program and C2 is no.
- **Show**: C3 yes, none of those hold cases true (an unknown C4, C5 or C6 does not make its hold case true), and a real
  sender: a person, a config file, a device file or a network peer, or a program when C2 is yes.
- **Unknown** otherwise, naming the first item that blocks a decision.

What the model may not do, and what is kept:

- The model never touches a proof or a verdict. The prompt states the proof result as a fact, and the reply has no field
  a verdict could travel in.
- It can always answer unknown, which is how it abstains when unsure (Geifman and El-Yaniv, NeurIPS 2017). An answer
  outside an item's list counts as unknown.
- A reply with prose around the JSON is read from its first JSON object. When there is none, it is asked once more, and
  then the finding is unknown.
- It sees the finding's card (where, input, sender, what is wrong, evidence, the caller count and the gate's outcome) and
  the domain file. With `--corpus FILE`, it also sees up to 5 earlier findings and how they came out, chosen by BM25
  word match (Robertson and Zaragoza 2009), as nearest examples are chosen for in-context use (Liu et al. 2022). Only
  findings created before this one's date are eligible, and findings in its own group of twins never are (Kang et al.,
  ICSE 2022, on later text leaking labels). The filter is on the day an example was created, not the day it closed, so an
  example created before this finding but closed after it can show an outcome that was not yet known on this finding's day.
- Every model call is recorded, with its prompt and reply, by a hash of the model and the messages, in
  `taste/record.jsonl` under your data folder (`--record FILE` changes it). The recorder in
  `t/taste_record.py` can replay from that file with no model, so a number computed from it can be recomputed. The
  launcher has no replay option yet.
- With a provider connected and no `--no-model`, the prompt goes to that provider, as with every other command that
  asks a model ([PRIVACY.md](../docs/PRIVACY.md)). With `--no-model`, or with no provider, no model is started.

## The report

On the terminal: a line of counts, then **Shown**, **Unknown, a person decides** and **Held, hidden from the shown
list and kept here with the reason**. Each row is the function and its file, the rule that decided it if one did, its
reason, the other rules that fired when there are any (a line "also fired"), and its sources, and the report ends with its limits.

With `--json OUT`, the same report in full, as `dawnr-triage/1`: for each row its id (`scan:REPOSITORY@REVISION:FUNCTION`),
the scan's own row, the caller count, the gate's result, the rule, `also` (the other rules that fired, R2 last; empty when a model decided), `overruled` (R4 when the checklist held a finding R4 had shown,
otherwise null), `model_error` (the error when the checklist could not run on a finding R4 showed, otherwise null), the checklist's
answers when a model was asked, the decision, the reason and the sources; also the counts, the model used and how many questions it was asked, and the
limits.

If the checklist cannot run on a finding R4 showed, for instance because the model server is down, the finding stays shown by R4, its
reason ends with a sentence naming the error, `model_error` holds the error, and the report's limits say so. A model that is down never
holds a finding.

Two things a person should know when reading it:

- The day a scan ran decides which earlier findings a model may see. It is `--date YYYY-MM-DD`, or else the day
  `scan.json` was last modified, in UTC, so give `--date` for a scan you downloaded.
- Two files in the project with the scanned file's name, such as two `util.c`, are refused with both named. Give
  `--source FILE` to say which one the scan ran on.

A scan folder made on another machine works: each case is found by function name beside `scan.json`. A folder of
`scan-*` folders is triaged as a whole.

## Marks: what turned out useful

```bash
dawnr triage --mark 'scan:obgm/libcoap@dbe1ca0:coap_pdu_parse' useful --why "fixed upstream"
dawnr triage --mark 'scan:obgm/libcoap@dbe1ca0:coap_pdu_parse' not-useful --why "no real sender sends it"
```

A mark adds one line (`dawnr-taste-mark/1`: the id, `useful` or `not-useful`, your sentence and the time) to
`taste/marks.jsonl` under your data folder. It needs no model and changes no report. It is your record of whether a
finding was worth a maintainer's time. Triage does not read marks back.

## Options

`dawnr help triage` lists them. Besides `--project`, `--domain`, `--no-model` (the rules alone, with R4's show unchecked; the model runs by
default when a provider is configured, `--model` is still accepted and, of the two, the last one wins), `--source`, `--json`, `--corpus`, `--record` and `--date` above: `-I DIR` and `-D MACRO` for the preprocessor, `--compiler`, `--machine ILP32|LP64`,
`--cbmc`, `--timeout SECONDS` for each stage of each gate (default 60), `--memory-limit-mb`, `--solver` and `--out DIR`
(where the gate works). Triage runs CBMC and the C compiler on this machine.

## The fresh test

The test described here was stopped before it labelled or scored anything; see "What happened when it ran" below.

`t/taste_fresh.py` is the script for a test of the filter on real outcomes, built because the first measurement could not
test it (every raw finding was unused and almost every pull request card was useful, so the source decided the label). It
takes other people's closed C pull requests that change exactly one non-test `.c` file and fix a bounds defect, rebuilds
dawnr's raw finding for the changed function at the commit before the change, and labels the finding by what the
maintainers did: merged is useful, and closed by a maintainer saying the change is not needed is not useful. The closed
ones are labelled by a person reading the thread (`threads` writes it), never by the script. It keeps a finding only when
the function is a candidate at the base and the head scan ran clean: not a candidate, a verdict of complete or incomplete,
and a sampler that found no failure. A head scan that timed out, ran out of memory or could not read the file proves nothing
about the fix, so that pair is dropped as `head_not_clean`. A base whose failure the native replay could not carry
is dropped as `base_failure_not_replayed`: nothing confirmed it and nothing ruled it out. Then it runs `dawnr triage` on the kept findings and scores it.

The steps are `collect`, `sample`, `threads`, `fetch`, `rebuild`, `table`, `triage-all` and `score`. The three that ask
GitHub (`collect`, `sample`, `threads`) run where `gh` is signed in. `fetch` runs git in WSL and runs no project code.
Everything that runs a project's own build steps or functions runs in bubblewrap through `t/recipes/taste_sandbox.sh`: no
network, a read-only system, a cleared environment, and only the folders it is given. The base and the head of a pair are
scanned in two separate sandboxes, each holding only its own tree and its own result folder, and the head runs only when the
base gave a candidate; the script joins the two results outside any sandbox and applies the keep rule there. A model server
is reached through one socket and nothing else, and its key stays outside; in a run with the model each row has its own
empty record folder, and its calls are appended to the run's record file after the row. Every step that loops over pull
requests skips what it already wrote, so it can be run again after a stop.

The prepare policy for a file that will not preprocess by itself
has two parts. Inside every step the script looks for a header the preprocessor misses, first in the tree (not `.git`, `_dawnr_build` or `_dawnr_scan`) and then (except in P0) in the system
folders, and adds its folder; it gives up when the header is not found, the same name comes back, or 64 folders are added. The steps are P0 (nothing run, the tree only),
P1 (`cmake`, reading `compile_commands.json`), P1m (`meson setup`, the same file), P2 (`autoreconf -fi` if there is no `configure`, `sh ./configure`, then a
`make -n -B -k -w` dry run read for the file's compile line) and P3 (the dry run alone, when there is a Makefile and P2 did not run), then P0s (P0 again with the system folders searched, tried only after every build step, so that another
package's `config.h` in a system folder cannot stand in for a project's own generated one, and a project with no build system keeps its coverage). From a compile command
only the include folders and the `-D` macros are used; the macros are passed on to triage with the includes. A build that wants the network fails inside the
sandbox, and that is the step's outcome. When the build has no command for the file (a module that is not built by default has no entry), the command of the
closest other `.c` file is borrowed, as LLVM's InterpolatingCompilationDatabase does for the same reason
(https://github.com/llvm/llvm-project/blob/main/clang/lib/Tooling/InterpolatingCompilationDatabase.cpp): the most leading folders shared with the file, then the same
file name without its extension, then the shortest path, then the first in sorted order; the step log says `borrowed_from`, and the table row carries it for the base side's chosen step. Generated sources under `_dawnr_build` (and `_dawnr_scan` and
`.git`) and commands that set `-x` to another language are never borrowed from. A borrowed command at P1 or P1m is used before P2 and P3 are tried, because the
steps stop at the first one where the file preprocesses. Dry run lines that end in a backslash are
joined, a leading `ccache`, `distcc` or `libtool --mode=compile` is taken off, and the includes follow gcc's search order. The base's and the head's prepare steps,
includes and defines are both kept, and a row says `prepare_differs` when they differ. The first line with `error:` is kept in the step log and in the drop detail. When GitHub says the hourly limit is
exceeded, a call waits for the reset and goes on, and `sample` and `threads` look at the calls left before the first pull request and then every 100 and wait when fewer than 400 remain. The search API's limit is its
own, and a call to it waits for its reset, not the core's; the same words with calls left are a secondary limit and keep the backoff.

`score` compares each run with two plain baselines (`show_all` and `hide_all`), states a pass or a fail only when there
are enough useful and enough not useful rows, and gives a Wilson 95% interval beside each share. It refuses a run with a
missing report, a failed triage row, or, in a run that used the model, a row whose `model_error` is set or whose checklist
got no JSON object (`taste.parsed` false: a failed request is an empty reply, and an unreachable model server would
otherwise score as showing everything). A row the model answered, but not in JSON, that was read by hand in the record can
be given to `--accept-unparsed`; it scores as triage decided it, and the output lists it. The summary also counts the rows
whose gate gave `gate_error`, and the kept rows by head verdict. A fix that appears twice in the sample is one row, and
the extra copies are counted and left out of the estimate's fetched counts. A subset of the rows whose head verdict is
complete is printed with its own baselines as an exploratory view only; the verdict above it governs. Each verdict is
printed with the upper end of the unused share's interval. That interval ignores the clustering of pull requests by
repository and the stratified weighting, and the all-pull-request estimate has no interval at all.
It also estimates the unused share at the mix of all pull requests in the frame, because the sample holds more unmerged
ones on purpose. The script's inputs and per-row outputs (the pull requests, the labels, the rows) are private and stay out
of the repository; only counts leave them. A check that GitHub would not answer (`gh_error`, `unavailable`) is left out of
a stratum's pass rate and counted beside it, and the unbiased form of the rate (Haldane 1945) is used only where the
stratum's passes equal its quota.

### What happened when it ran (2026-12-17)

The test was stopped before any pull request of its population was labelled, fetched, rebuilt or triaged, so it has no score. The reasons are in amendment 2 of [`PREDICT-2026-12-17-taste-round2.md`](PREDICT-2026-12-17-taste-round2.md).

- **The funnel.** The rebuild was first tried on 167 merged pull requests outside the population that passed the checks (`taste_fresh.py funnel` counts each stage):
  - 83 changed one function with a linear history;
  - 49 of those preprocessed with prepare policy v2;
  - 7 were drafted;
  - 1 gave a candidate at the base;
  - none was kept.
- **Why.** The engine's draft does not take a function whose parameters include a struct, a pointer to a struct, a pointer to a pointer or a function pointer. Functions that fix bounds defects mostly take a context struct: 33 of the 49 were refused for a pointer to a struct alone.
- **What it means.** The rate measured on the merged trial pull requests, at the upper end of its interval (2.25% rows per pull request), can be applied to the population's unmerged pull requests. With December's pass rate, and if half of those were labelled not useful, it gives about 4 not useful rows. With all of them not useful it gives about 7.6. The test needs 8. This is an estimate: the rate comes from merged pull requests of other months.
- **What remains.** The script, the prepare policy and the package list (`t/recipes/taste_fresh_packages.txt`) stay. A draft that takes structs would make the test possible, with about a year of pull requests.

## The blind-marks test

`t/taste_marks.py` measures the filter the way Sadowski et al. define the bar: a finding counts against it when the person who saw it would not
act on it. The person gives that answer for each finding without knowing what triage decided, so the answer cannot lean towards the filter (blind
analysis, Klein and Roodman 2005; Sigweni and Shepperd 2015). The plan and its predictions were committed before any finding existed:
[`PREDICT-2026-12-17-taste-marks.md`](PREDICT-2026-12-17-taste-marks.md).

The steps, in WSL (everything that runs a project's code runs in the sandbox):

```bash
python3 t/taste_marks.py fetch --projects t/taste/marks-projects.json --work WORK
python3 t/taste_marks.py pick --projects t/taste/marks-projects.json --work WORK --per-project 8 --seed taste-marks-1 --out WORK/picked.jsonl
python3 t/taste_marks.py scan --picked WORK/picked.jsonl --work WORK --out WORK/scans --jobs 2 --resume
python3 t/taste_marks.py rows --picked WORK/picked.jsonl --work WORK --scans WORK/scans --out WORK/rows.jsonl
python3 t/taste_fresh.py triage-all --rows WORK/rows.jsonl --dawnr t --name run4 --out WORK/run4 --domains DOMAINS --model \
    --student-port PORT --student-name command-a-03-2025 --record WORK/run4-calls.jsonl --corpus t/taste/corpus.jsonl
python3 t/taste_marks.py seal --rows WORK/rows.jsonl --run WORK/run4 --head FROZEN_COMMIT --out WORK/sealed.json
python3 t/taste_marks.py sheet --rows WORK/rows.jsonl --seed taste-marks-1 --sealed WORK/sealed.json --out SHEET
python3 t/taste_marks.py score --sealed WORK/sealed.json --sha DIGEST --key SHEET/key.json --marks SHEET/marks.csv --out WORK/score.json
python3 t/taste_marks.py counts --work WORK --scans WORK/scans
```

If the first set has too few useful or not useful rows, the prediction extends the test once with `pick --start 8`. The second set is a test of its own up to
the sheet, and its files go to their own folders: `scan --out WORK/scans2` (not `WORK/scans`: a second `scan` into the same folder without `--resume` empties each
project's scan log and overwrites the list of picked files, so set 1 would no longer count), then `rows`, `triage-all`, `seal` and `sheet` with their own
paths. Both sets are scored together, and the funnel is summed over both scans folders:

```bash
python3 t/taste_marks.py score --set WORK/sealed.json DIGEST1 SHEET/key.json SHEET/marks.csv --set WORK2/sealed.json DIGEST2 SHEET2/key.json SHEET2/marks.csv --out WORK/score.json
python3 t/taste_marks.py counts --work WORK --scans WORK/scans --scans WORK/scans2
```

Do not run `rows` again while a triage run reads its folders, and not after triage over scans that changed: `seal` compares each report's scan row with the
candidate in its row's scan folder and refuses a difference.

- **pick** takes each project's C files that git tracks, leaving out test, example, fuzz and vendored folders, in an order set by a hash of the seed,
  the project and the path.
- **scan** runs prepare policy v2 and the engine's whole-file scan, one sandbox per project.
- **rows** makes one row of each candidate, with its own scan folder, so triage reads that finding alone.
- **seal** writes the decisions of run 4 (the filter with blind domain files and the model) and of run 5 (the same decisions before the checklist) to one
  file, with the gate's outcome of each row and a `triage` block (the frozen commit, the student model, model and domain files used), and prints its SHA-256.
  It reads the run's `run.json` and refuses a run that did not use the model or the domain files, did not end, or has a `git_head` that is not `--head` (a prefix
  match either way, at least 7 hex characters). It also refuses a row with no report, a failed or unchecked row, a report
  made without a domain file, and a report about another scan row than the row's own.
  The digest is published before the sheet exists, and `score` refuses a file with another digest.
- **sheet** writes one card for each finding, in an order set by a hash, with the project, the file, the function, a link to the code, the failure,
  the input and the sanitizer's line, each value as code. It holds nothing from triage, and it reads only the ids of `--sealed`, which it needs to exist and to
  hold these rows. `marks.csv` takes yes, no or skip for each card, and only `key.json` links a card to its row. `sheet` will not write over a marks.csv that holds
  a mark or a key.json that differs, and refuses a marks.csv whose first line is not exactly `number,mark`.
- **score** joins the marks with the sealed decisions and gives round 2's measures and pass rule, with the counts of the sealed decisions over every row (including
  `gate_errors`, the rows whose gate did not finish: a gate error or unknown at its bound, whatever the rules then decided), and the shares the prediction states. With `--set` for each set it checks
  every digest, requires the sets to have no row in common and the same `triage` block, and names a card `SET:NUMBER`.
- **counts** gives the funnel, with the files never reached and the shares the prediction states. Every number of the test comes from `counts` or `score`.

The findings, the domain files, the decisions, the sheet and the marks are about other people's code, so they stay out of this repository.

### What happened when it ran (2026-12-20)

The full record, with every prediction checked, is the "Result" section of [`PREDICT-2026-12-17-taste-marks.md`](PREDICT-2026-12-17-taste-marks.md).

- **Who marked.** Not the person the test registered. They asked for the marks to be given for them, so Claude, a language model, gave them. Amendment 3
  of the prediction says so, and it was committed before any mark existed.
  - A study of this swap found it unsafe for this kind of label: Ahmed et al. measured an agreement of 0.15 between a person and a model on
    labels of static analysis warnings, against 0.80 between two people.
  - So the numbers below are the filter against a model's marks. They are not the measure Sadowski et al. define, and the under-10% target stays
    unmeasured on a person's marks.
- **How.** The marker saw each card and the project's source, and nothing of triage. For each card a helper read the function and its callers and
  wrote down the lines its proposal rests on; Claude read every one and checked the code itself on about a third. The rule for yes and no was fixed in
  amendment 3.
- **The marks.** Set 1: 63 findings, none marked useful. So the test was extended once, as registered: set 2, 41 findings, 1 marked useful. No
  finding was skipped.
- **The score**, both sets together (104 findings; 24 projects were scanned and 11 gave findings):
  - the filter with the model showed 65 and held 39; 64 of the 65 shown were marked not useful (98.5%, Wilson 95% interval 91.8% to 99.7%);
  - of the 103 marked not useful it held 39 (0.38);
  - for 15 of the 104 the gate did not finish; the filter showed 9 of those and held 6;
  - the rules alone showed 70; showing everything leaves 103 of 104 not useful (99.0%);
  - the one finding marked useful was shown.
- **The verdict.** With 1 useful finding where the rule asks for 8, the test's own word is "too few to tell".
- **What it says anyway.** On these marks, 103 of these 104 raw findings were not ones to act on, and the filter did not tell them apart: it
  showed 64 of the 103. The marker's rule asks whether a function's callers already rule the failing shape out, where the filter asks whether a
  sender is named. Whether that is why the filter shows so much is a guess for the next test, not something this one shows.
- **Limits.** One marker, a model of the same family as the helpers that wrote the domain files. 82 of the 104 findings are from one project.
  The rule counts a finding as not useful when no caller sends the input, even where a maintainer might take a patch that hardens the function.
- **What would check it.** The person's own marks on the same cards: their marks file is still empty, and the sealed decisions have not changed.

## Sources

Each was opened at its address and checked on 2026-12-17, except Ahmed et al. and Calderon et al., which were opened on 2026-12-20.

- Sadowski et al., CACM 2018, "Lessons from Building Static Analysis Tools at Google", doi:10.1145/3188720: https://6826.csail.mit.edu/2020/papers/google-analysis-cacm.pdf
- Klein and Roodman, Annual Review of Nuclear and Particle Science 2005, "Blind Analysis in Nuclear and Particle Physics": https://doi.org/10.1146/annurev.nucl.55.090704.151521
- Sigweni and Shepperd, EASE 2015, "Using blind analysis for software engineering experiments": https://doi.org/10.1145/2745802.2745832
- Schulz and Grimes, The Lancet 2002, "Blinding in randomised trials: hiding who got what", read in its abstract only: https://doi.org/10.1016/S0140-6736(02)07816-9
- Sadowski et al., ICSE 2015, "Tricorder: Building a Program Analysis Ecosystem": https://static.googleusercontent.com/media/research.google.com/en//pubs/archive/43322.pdf
- Bessey et al., CACM 2010, "A Few Billion Lines of Code Later": https://www.cs.columbia.edu/~junfeng/17sp-e6121/papers/coverity.pdf
- Ramos and Engler, USENIX Security 2015, "Under-Constrained Symbolic Execution": https://www.usenix.org/system/files/conference/usenixsecurity15/sec15-paper-ramos.pdf
- Engler et al., SOSP 2001, "Bugs as Deviant Behavior": https://web.stanford.edu/~engler/deviant-sosp-01.pdf
- Kremenek and Engler, SAS 2003, "Z-Ranking": https://web.stanford.edu/~engler/sas-camera-ready.pdf
- Kim and Ernst, FSE 2007, "Which Warnings Should I Fix First?": https://homes.cs.washington.edu/~mernst/pubs/prioritize-warnings-fse2007.pdf
- Ruthruff et al., ICSE 2008, "Predicting Accurate and Actionable Static Analysis Warnings": https://web.archive.org/web/2022if_/https://digitalcommons.unl.edu/cgi/viewcontent.cgi?article=1127&context=cseconfwork
- Petrović et al., TSE 2022, "Practical Mutation Testing at Scale": https://arxiv.org/abs/2102.11378
- Ernst et al., TSE 2001, Daikon: https://homes.cs.washington.edu/~mernst/pubs/invariants-tse2001.pdf
- LLM4SA, TKDD 2024, a model that triages checker reports: https://wcventure.github.io/pdf/TKDD2024_LLM4SA.pdf
- IRIS, a model that triages checker reports: https://arxiv.org/abs/2405.17238
- LLift, a model that triages checker reports: https://arxiv.org/abs/2308.00245
- Ahmed, Devanbu, Treude and Pradel, "Can LLMs Replace Manual Annotation of Software Engineering Artifacts?": https://arxiv.org/abs/2408.05534
- Calderon, Reichart and Dror, "The Alternative Annotator Test for LLM-as-a-Judge", read in its first sections: https://arxiv.org/abs/2501.10970
- Du et al. 2026, a model that triages checker reports: https://arxiv.org/abs/2601.18844
- Gousios et al., ICSE 2014, "An Exploratory Study of the Pull-based Software Development Model": https://pure.tudelft.nl/ws/portalfiles/portal/7416754/TUD_SERG_2014_005.pdf
- Gousios et al., ICSE 2015, the integrator's view of pull-based development: https://repository.tudelft.nl/file/File_656204d3-25e9-4d4b-a4ec-094d3928e60d
- Watanabe et al. 2025, agentic pull requests on GitHub: https://arxiv.org/abs/2509.14745
- Kang et al., ICSE 2022, "Detecting False Alarms from Automatic Static Analysis Tools: How Far are We?": https://arxiv.org/abs/2202.05982
- Le et al., OOPSLA 2022, "Finding Real Bugs in Big Programs with Incorrectness Logic" (Pulse-X; its reporting policy, page 3, is to report bugs only if they are manifest, and page 7 defines a latent error): https://discovery.ucl.ac.uk/id/eprint/10146384/1/3527325.pdf
- O'Hearn, POPL 2020, "Incorrectness Logic": https://discovery.ucl.ac.uk/10095439/1/IL.pdf
- Liu et al. 2022, "What Makes Good In-Context Examples for GPT-3?": https://arxiv.org/abs/2101.06804
- Geifman and El-Yaniv, NeurIPS 2017, "Selective Classification for Deep Neural Networks": https://arxiv.org/abs/1705.08500
- Pendlebury et al., USENIX Security 2019, "TESSERACT": https://arxiv.org/abs/1807.07838
- Chong et al., ICSE-SEIP 2020, "Code-Level Model Checking in the Software Development Workflow": https://angelhof.github.io/files/papers/model-checking-2020-icse-seip.pdf
- Robertson and Zaragoza 2009, "The Probabilistic Relevance Framework: BM25 and Beyond": https://staff.city.ac.uk/~sbrp622/papers/foundations_bm25_review.pdf
- Christakis and Bird, ASE 2016, "What Developers Want and Need from Program Analysis": https://www.microsoft.com/en-us/research/wp-content/uploads/2016/07/ase-2016.pdf
- Johnson et al., ICSE 2013, "Why Don't Software Developers Use Static Analysis Tools to Find Bugs?": https://web.archive.org/web/2020/http://people.engr.ncsu.edu/ermurph3/papers/icse13b.pdf

The rules' pull requests, each public: [subsurface #5209](https://github.com/subsurface/subsurface/pull/5209),
[PX4 #29121](https://github.com/PX4/PX4-Autopilot/pull/29121), [PX4 #29128](https://github.com/PX4/PX4-Autopilot/pull/29128),
[PX4 #29134](https://github.com/PX4/PX4-Autopilot/pull/29134), [PX4 #29661](https://github.com/PX4/PX4-Autopilot/pull/29661),
[libcoap #2230](https://github.com/obgm/libcoap/pull/2230), and
[json-c's linkhash.c](https://github.com/json-c/json-c/blob/master/linkhash.c).
