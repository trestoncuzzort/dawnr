"""Prepare C inside the native tool sandbox and return the named result."""
from pathlib import Path
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import native_case
import native_scaffold as scaffold
import re


def project(action: str, request: dict):
    if action == "draft":
        unit = request.pop("unit")
        types = scaffold.Types([])
        types.typedefs = unit["types"]
        unit["types"] = types
        folder = Path("draft")
        result = scaffold.draft_staged(unit, root=folder, **request)
        if "case" in result:
            result.update({name: (folder / name).read_text() for name in ("case.json", "original.c")})
        return result
    for root in ("project", *request["includes"]):
        for source in Path(root).rglob("*"):
            if source.is_file():
                text = re.sub(r"\\[^\S\n]*\n", "", source.read_text())
                plain = native_case.skeleton(text)
                if "%:" in plain or "??" in plain:
                    raise ValueError("alternative project directives are unsupported")
                for start, end, word in native_case.directives(plain):
                    if word in ("include", "include_next", "import", "embed"):
                        match = re.fullmatch(r'\s*#\s*include\s*[<"]([\w./+-]+)[>"]\s*', text[start:end])
                        if not match or Path(match[1]).is_absolute() or ".." in Path(match[1]).parts:
                            raise ValueError(f"unsupported project directive: {text[start:end].strip()}")
    request["source"] = Path(request["source"])
    expanded = scaffold.expand_staged(**request)
    if action == "expand":
        return expanded
    dirs = scaffold.search_directories(request["compiler"], request["machine"], request["timeout"])
    stripped = scaffold.strip_system_headers(expanded, dirs)
    if action == "preprocess":
        return stripped
    unit = scaffold.analyse(stripped, expanded)
    return {**unit, "types": unit["types"].typedefs, "own": sorted(scaffold.own_functions(expanded))}


def main(action: str) -> None:
    request = json.loads(Path("request.json").read_bytes())
    try:
        if action == "prepare":
            value = native_case.prepared_unit(request["case"], request["variant"], Path("case"),
                                              Path("checked") if request["checked"] else None)
        else:
            value = project(action, request)
        result = {"value": value}
    except (ValueError, KeyError, TypeError, OSError) as error:
        result = {"error": str(error)}
    Path("answer.json").write_text(json.dumps(result))


if __name__ == "__main__":
    main(sys.argv[1])
