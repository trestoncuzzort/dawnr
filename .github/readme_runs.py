#!/usr/bin/env python3
"""The README's GitHub Actions recipes are the ones .github/workflows/readme.yml runs: every `run:` block in a ```yaml
block of README.md must appear, word for word, as a `run:` block of that workflow. Readers copy these recipes, so a
README step that no workflow runs could stop working unseen. Run from the repository's root; exit 0 when they agree.
"""
import re
import sys
import textwrap
from pathlib import Path

RUN = re.compile(r"^(\s*)(?:- )?run: ?(.*)$")


def runs(text: str) -> list[str]:
    """The `run:` blocks of a workflow's text, each dedented, in order."""
    lines, out, i = text.splitlines(), [], 0
    while i < len(lines):
        m = RUN.match(lines[i])
        i += 1
        if not m:
            continue
        indent, rest = len(m.group(1)), m.group(2).strip()
        if rest not in ("|", ">"):
            out.append(rest)
            continue
        body = []
        while i < len(lines) and (not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip()) > indent):
            body.append(lines[i])
            i += 1
        out.append(textwrap.dedent("\n".join(body)).strip())
    return out


def main() -> int:
    readme = Path("README.md").read_text(encoding="utf-8")
    flow = Path(".github/workflows/readme.yml").read_text(encoding="utf-8")
    wanted = [r for block in re.findall(r"```yaml\n(.*?)```", readme, re.S) for r in runs(block)]
    have = set(runs(flow))
    missing = [r for r in wanted if r not in have]
    if not wanted:
        print("README.md has no `run:` block in a ```yaml block")
        return 1
    for r in missing:
        print("README.md runs this, and .github/workflows/readme.yml does not:\n" + textwrap.indent(r, "    "))
    if missing:
        return 1
    print(f"all {len(wanted)} `run:` blocks of README.md's recipes are run by .github/workflows/readme.yml")
    return 0


if __name__ == "__main__":
    sys.exit(main())
