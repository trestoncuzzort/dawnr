#!/usr/bin/env python3
"""The domain file: who sends each input of a project, what the project documents as assumptions, and what it says is intended.

A finding in C code is only worth showing if a maintainer would act on it, and that depends on facts the code does not hold: whether an input
comes from a person or from the network, whether callers promise a bound, whether the odd behaviour is on purpose. A domain file is a JSON
document that states those facts, each with a source. Reading it never runs anything.

    {"format": "dawnr-domain/1", "project": "obgm/libcoap", "revision": "dbe1ca0", "public_headers": ["include/coap3"],
     "senders": [{"entry": "coap_pdu_parse", "input": "data", "sender": "network", "trusted": false, "source": "https://..."}],
     "assume": [{"function": "f", "line": "n >= 1", "why": "callers check", "source": "src/a.c:10"}],
     "intended": [{"function": "hashlittle", "what": "reads whole words", "source": "linkhash.c:300"}]}

Prior art: Engler et al. 2001, "Bugs as Deviant Behavior", takes the beliefs a program states about itself as the thing to check
(https://web.stanford.edu/~engler/deviant-sosp-01.pdf). Chong et al. 2020, "Code-level model checking in the software development workflow",
states every precondition of a function as an assumption of its harness (https://angelhof.github.io/files/papers/model-checking-2020-icse-seip.pdf).
INVENTED: the file layout, the sender vocabulary, and the rule that a sender whose every value is real may not say what real values are.
"""
from __future__ import annotations

import json
from pathlib import Path
import re

FORMAT = "dawnr-domain/1"
SENDERS = ("person", "config_file", "device_file", "program", "network", "internal", "tests")
# Senders whose every value is real: a person, a config file or a device file may send anything, so there is nothing to narrow.
# An untrusted `network` or `program` is treated the same.
REAL_SENDERS = {"person", "config_file", "device_file"}
DEFAULT_PUBLIC_HEADERS = ["include"]
TOP_KEYS = {"format", "project", "revision", "public_headers", "senders", "assume", "intended", "note"}
# Required keys per list, and the optional ones.
SENDER_KEYS = ({"entry", "input", "sender", "trusted", "source"}, {"real"})
ASSUME_KEYS = ({"function", "line", "why", "source"}, set())
INTENDED_KEYS = ({"function", "what", "source"}, set())
# An expression goes into a harness as one condition, so it may not hold a statement, a block, a directive or a CBMC call.
FORBIDDEN_IN_EXPRESSION = (";", "{", "}", "#", "__CPROVER")
COMMENT = re.compile(r"/\*.*?\*/|//[^\n]*", re.S)


def empty_domain() -> dict:
    """The domain of a project with no file: `include` is public and nothing else is stated."""
    return {"format": FORMAT, "project": "", "revision": "", "public_headers": list(DEFAULT_PUBLIC_HEADERS), "senders": [], "assume": [], "intended": []}


def _text(value, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value


def _expression(value, field: str) -> str:
    """Refuse anything that is not one plain C condition."""
    text = _text(value, field)
    for bad in FORBIDDEN_IN_EXPRESSION:
        if bad in text:
            raise ValueError(f"{field} may not hold {bad!r}: {text!r}")
    depth = 0
    for char in text:
        depth += (char == "(") - (char == ")")
        if depth < 0:
            break
    if depth != 0:
        raise ValueError(f"{field} has unbalanced parentheses: {text!r}")
    return text


def _rows(data: dict, name: str, keys: tuple[set, set]) -> list[dict]:
    required, optional = keys
    rows = data.get(name)
    if not isinstance(rows, list):
        raise ValueError(f"{name} must be a list")
    for index, row in enumerate(rows):
        where = f"{name}[{index}]"
        if not isinstance(row, dict):
            raise ValueError(f"{where} must be an object")
        for key in sorted(set(row) - required - optional):
            raise ValueError(f"{where} has the unknown key {key!r}")
        for key in sorted(required - set(row)):
            raise ValueError(f"{where}.{key} is missing")
        for key in required | optional:
            if key in row and key not in ("line", "real", "trusted"):
                _text(row[key], f"{where}.{key}")
    return rows


def _check_sender(row: dict, where: str) -> None:
    if row["sender"] not in SENDERS:
        raise ValueError(f"{where}.sender {row['sender']!r} is not one of {', '.join(SENDERS)}")
    if not isinstance(row["trusted"], bool):
        raise ValueError(f"{where}.trusted must be true or false")
    if "real" in row:
        if row["sender"] in REAL_SENDERS or not row["trusted"]:
            raise ValueError(f"{where}.real is refused: every value from this sender is real, so there is nothing to narrow")
        _expression(row["real"], f"{where}.real")


def load_domain(path: Path | None) -> dict:
    """Read a domain file, or give the default when there is none. Raises ValueError naming the bad field."""
    if path is None:
        return empty_domain()
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as error:
        raise ValueError(f"{path} is not JSON: {error}") from error
    if not isinstance(data, dict):
        raise ValueError("the domain file must be one JSON object")
    for key in sorted(set(data) - TOP_KEYS):
        raise ValueError(f"unknown key {key!r}; the keys are {', '.join(sorted(TOP_KEYS))}")
    if data.get("format") != FORMAT:
        raise ValueError(f"format must be {FORMAT!r}, not {data.get('format')!r}")
    for key in ("project", "revision"):
        _text(data.get(key), key)
    headers = data.get("public_headers")
    if not isinstance(headers, list) or not all(isinstance(item, str) and item.strip() for item in headers):
        raise ValueError("public_headers must be a list of directory names")
    for index, row in enumerate(_rows(data, "senders", SENDER_KEYS)):
        _check_sender(row, f"senders[{index}]")
    for index, row in enumerate(_rows(data, "assume", ASSUME_KEYS)):
        _expression(row["line"], f"assume[{index}].line")
    _rows(data, "intended", INTENDED_KEYS)
    if "note" in data:
        _text(data["note"], "note")
    return data


def senders_for(domain: dict, function: str, parameter: str) -> list[dict]:
    """The sender facts for one input of one entry function."""
    return [row for row in domain["senders"] if row["entry"] == function and row["input"] == parameter]


def intended_for(domain: dict, function: str) -> dict | None:
    """The first intended-behaviour fact for a function, or None."""
    return next((row for row in domain["intended"] if row["function"] == function), None)


def assume_for(domain: dict, function: str) -> list[dict]:
    """The assumptions the project states for a function."""
    return [row for row in domain["assume"] if row["function"] == function]


def is_public(function: str, project: Path, domain: dict, static: bool) -> bool:
    """A function is public when it is not static and a header under `include` or under a listed public directory declares it."""
    if static:
        return False
    call = re.compile(r"\b" + re.escape(function) + r"\s*\(")
    for directory in dict.fromkeys([*DEFAULT_PUBLIC_HEADERS, *domain["public_headers"]]):
        for header in sorted((Path(project) / directory).rglob("*.h")):
            text = COMMENT.sub(" ", header.read_text(encoding="utf-8", errors="replace"))
            if call.search(text):
                return True
    return False
