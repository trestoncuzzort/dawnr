"""Write case.json for the nvme-cli "a thousands separator of more than one byte breaks the grouping of
uint128_t_to_l10n_string()" case from the files beside this script.

  python3 make_case.py

original.c is shared/uint128-util.c of linux-nvme/nvme-cli at the pinned revision, fixed.c the same file with the
proposed change (the place of a separator is counted in digits, not in bytes of the buffer, and the buffer holds
the longest grouped number). prelude.inc holds the stand-ins, harness.inc the harness body.

The reference: C11 7.11.2.1, where thousands_sep is "the character used to separate groups of digits before the
decimal-point character" and grouping gives the size of each group; nvme-cli groups by three. What printf("%'llu")
of the same C library prints for the same number in the same locale is the second reference, used outside the
case (nvme-cli's own unit test and the comparison in the pull request).
"""
import hashlib
import json
import pathlib

root = pathlib.Path(__file__).resolve().parent
REVISION = "fdbd7dc9de32ab241f8e63e795da2d45d1842496"


def definition(lines, name, start):
    line = next(i for i, text in enumerate(lines, 1) if text.startswith(start))
    end = next(i for i, text in enumerate(lines, 1) if i > line and text == "}")
    return {"name": name, "line": line, "end_line": end, "starts_with": lines[line - 1]}


def source(name, revision):
    lines = (root / name).read_text().split("\n")
    items = [definition(lines, "uint128_to_str", "static char *uint128_to_str(")]
    return {"file": name, "sha256": hashlib.sha256((root / name).read_bytes()).hexdigest(), "revision": revision,
            "definitions": items}


bounds = json.loads((root / "bounds.json").read_text()) if (root / "bounds.json").exists() else {"unwind": 8, "loops": 0}
case = {
    "format": "dawnr-native-case-v1",
    "id": "nvme-cli-uint128-l10n-grouping",
    "repository": "linux-nvme/nvme-cli",
    "path": "shared/uint128-util.c",
    "machine": "LP64",
    "sources": {"original": source("original.c", REVISION),
                "fixed": source("fixed.c", REVISION + " with the proposed change")},
    "prelude": (root / "prelude.inc").read_text(),
    "inputs": [{"name": "number", "type": "uint32_t"},
               {"name": "sep", "type": "char", "string": {"max": 3}}],
    "harness": (root / "harness.inc").read_text(),
    "assertions": ["l10n.grouping"],
    "assumptions": 0,
    "models": ["string"],
    "input_domain": ("every number below 2^32 (up to 10 digits), with every thousands separator of 0 to 3 bytes, "
                     "each byte of any value except the terminator"),
    "limitations": ("uint128_to_str() alone, the function behind uint128_t_to_string() and "
                    "uint128_t_to_l10n_string(); the case checks where the separators go and that nothing is written "
                    "outside the buffer, not that the digits are the number's (nvme-cli's own unit test checks "
                    "those); localeconv() is a stand-in that gives the "
                    "separator the harness draws, so no real locale is loaded and a separator longer than 3 "
                    "bytes is not drawn; the upper 96 bits of the number are zero, so numbers of 11 to 39 digits "
                    "are not drawn: they go through the same loop, and the write in front of the 60-byte buffer "
                    "that the original makes from 18 digits on with a three-byte separator is outside this case; "
                    "groups are of three digits, as nvme-cli prints them, and the grouping "
                    "field of the locale (en_IN groups 3 then 2) is not looked at by either version"),
}
case.update(bounds)
(root / "case.json").write_text(json.dumps(case, indent=2) + "\n")
print(json.dumps(case["sources"], indent=1))
