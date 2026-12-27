"""prover_skips.py REPORT.xml: fail when a test was skipped because a kernel is missing.

tests.yml installs no kernel, so every test that needs one skips there, by name. The container job runs the same
tests where all seven are installed. There such a skip means a kernel was not found, and a run with it is green
without having proved anything, so this reads pytest's JUnit report and fails on it. Other skips (a sandbox, node,
CBMC, a file that is not in the repository) are printed and allowed.
"""
import re
import sys
import xml.etree.ElementTree as ET

KERNEL = re.compile(r"\b(dafny|verus|gnatprove|spark|frama-?c|lean|rocq|coqc|coqchk|f\*|fstar(\.exe)?)(?!\w)", re.I)
MISSING = re.compile(r"not installed|not on PATH|unavailable|not found", re.I)


def skips(path):
    """(test, reason, whether the reason is a missing kernel) for every skipped test in the report at `path`."""
    rows = []
    for case in ET.parse(path).getroot().iter("testcase"):
        for node in case.findall("skipped"):
            reason = node.get("message") or ""
            rows.append((f"{case.get('classname')}::{case.get('name')}", reason,
                         bool(KERNEL.search(reason) and MISSING.search(reason))))
    return rows


def main(argv):
    if len(argv) != 2:
        print(__doc__.splitlines()[0], file=sys.stderr)
        return 2
    total = sum(1 for _ in ET.parse(argv[1]).getroot().iter("testcase"))
    if not total:
        print("the report names no test", file=sys.stderr)
        return 1
    rows = skips(argv[1])
    for name, reason, missing in rows:
        print(f"{'NO KERNEL' if missing else 'skipped'}  {name}: {reason}")
    bad = sum(missing for *_, missing in rows)
    print(f"{total} tests, {len(rows)} skipped, {bad} of them for a missing kernel")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
