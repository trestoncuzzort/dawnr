# Security

## Reporting a vulnerability

Report it privately on GitHub: open this repository's **Security** tab and choose **Report a vulnerability**
(https://github.com/trestoncuzzort/dawnr/security/advisories/new). The report goes to the maintainer and is not
public; the fix can be worked out with you there before anything is published. Please do not open a public issue
for a vulnerability.

dawnr has one maintainer and no older versions kept up to date: fixes land on `main`, so the supported version
is the newest commit on `main`.

## What counts

The places where a mistake in dawnr is a security problem and not only a wrong answer:

- **A check that passes when it should not.** `dawnr check` reporting REPRODUCED for a certificate that was
  edited, or for a program its provers do not accept. People run this check in CI, so a false pass there is the
  most serious bug dawnr can have.
- **A native C case that overstates.** `t/native_case.py` calling a verdict complete, or a suite passed, when its
  controls should have failed, or checking source other than the copies its sha256 pins.
- **The sandbox.** A command run by `dawnr do` or `dawnr assistant` reading what it was meant not to see (such as
  `~/.ssh`), writing outside its writable roots, or reaching the network when it was told not to.
- **The local servers.** `dawnr serve api` or `locallm/dawnr_api.py` answering a request they should refuse: one
  without the key, one from a web page, one past the size cap, or one that crashes the server.
- **Secrets.** A provider key that dawnr writes to a file, a log, a certificate or a model's prompt.

## Not a vulnerability, but please report it

**A wrong number.** If a table here disagrees with what the scripts produce on your machine, say which table,
which script and what you got. Every number in this repository names the script that measured it, so a
disagreement is a bug in one of the two and worth finding either way. A public issue is fine.

**A soundness hole in t.** A t task that all seven checkers accept although its specification does not hold, or
a twin that should be refuted and is not. Include the task, the witness input if you have one, and the checker
versions from `t/AGREEMENT.md`. If it lets a wrong program get a certificate, report it privately as above.

The verifiers themselves (Dafny, Verus, GNATprove, Frama-C, Lean, Rocq, F\*) and CBMC are separate programs;
report bugs in them upstream.
