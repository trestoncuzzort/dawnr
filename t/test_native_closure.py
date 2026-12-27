"""Controls for the native gate's preprocessing, confinement and published boundary."""
from __future__ import annotations

import ast
import concurrent.futures
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest

import native_case as cases
import native_cbmc
import native_cbmc_identifiers
import native_check
import native_run
import native_sample as sampler
import native_scaffold as scaffold


HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "native_fixtures"
NATIVE_REASON = native_run.unavailable()
needs_native = pytest.mark.skipif(bool(NATIVE_REASON), reason=NATIVE_REASON or "native execution is ready")
ILP32_REASON = native_run.unavailable(machine="ILP32")
needs_ilp32 = pytest.mark.skipif(bool(ILP32_REASON), reason=ILP32_REASON or "ILP32 native execution is ready")


@needs_native
def test_candidate_directive_complement_allows_only_the_named_controls(tmp_path):
    candidate = """#define VALUE 4
#undef UNUSED
#if VALUE == 4
#ifdef VALUE
#ifndef UNUSED
#elifdef UNUSED
#elifndef VALUE
#elif VALUE == 5
#else
#endif
#endif
#endif
#
int f(void) { return VALUE; }
"""
    checker, native_unit = cases.frozen_definitions(candidate, "", "LP64", tmp_path, "")
    assert "return 4" in checker and cases.candidate_tokens(checker) == cases.candidate_tokens(native_unit)


@pytest.mark.parametrize(
    ("directive", "candidate"),
    [
        ("include", "#include <limits.h>\nint f(void) { return CHAR_BIT; }\n"),
        ("include_next", "#include_next <limits.h>\nint f(void) { return CHAR_BIT; }\n"),
        ("import", "#import <limits.h>\nint f(void) { return CHAR_BIT; }\n"),
        ("embed", '#embed "missing.bin"\nint f(void) { return 0; }\n'),
        ("line", "int before;\n#line 1\nint f(void) { return 0; }\n"),
        ("line", 'int before;\n%:line 2 "candidate.c"\nint f(void) { return 0; }\n'),
        ("pragma", "#pragma pack(1)\nstruct packed { char c; int i; };\n"),
        ("pragma", "%:pragma pack(1)\nstruct packed { char c; int i; };\n"),
        ("pragma", '#define CAT(a, b) a##b\nCAT(_Pra, gma)("pack(1)")\nstruct packed { char c; int i; };\n'),
        ("error", "#error stop\nint f(void) { return 0; }\n"),
        ("warning", "#warning stop\nint f(void) { return 0; }\n"),
        ("ident", '#ident "candidate"\nint f(void) { return 0; }\n'),
        ("sccs", '#sccs "candidate"\nint f(void) { return 0; }\n'),
        ("assert", "#assert candidate(value)\nint f(void) { return 0; }\n"),
        ("unassert", "#unassert candidate\nint f(void) { return 0; }\n"),
        ("frobnicate", "#frobnicate value\nint f(void) { return 0; }\n"),
    ],
)
@needs_native
def test_candidate_directive_complement_refuses_disallowed_controls(directive, candidate, tmp_path):
    with pytest.raises(ValueError, match=rf"candidate preprocessing control.*{directive}"):
        cases.frozen_definitions(candidate, "", "LP64", tmp_path, "")


@needs_native
def test_candidate_poison_policy_failure_refuses_instead_of_passing(tmp_path):
    candidate = "#pragma GCC poison forbidden\nint broken[;\n"
    with pytest.raises(ValueError, match="candidate preprocessing control.*pragma"):
        cases.frozen_definitions(candidate, "", "LP64", tmp_path, "")


@needs_native
def test_trusted_prelude_and_harness_directives_are_not_candidate_controls(tmp_path):
    prelude = "#include <limits.h>\n#pragma pack(push, 1)\n#pragma pack(pop)\n"
    harness = "#if CHAR_BIT == 8\n#define HARNESS_VALUE 1\n(void)HARNESS_VALUE;\n#endif\n"
    checker, native_unit = cases.frozen_definitions("int f(void) { return CHAR_BIT; }\n", prelude, "LP64", tmp_path, harness)
    assert "return 8" in checker and cases.candidate_tokens(checker) == cases.candidate_tokens(native_unit)


@pytest.mark.parametrize(
    ("candidate", "name"),
    [
        ("#undef FN\nint f(void) { return FN(2); }\n", "FN"),
        ("#define FN(x) ((x) + 2)\nint f(void) { return FN(2); }\n", "FN"),
        ("#undef OBJ\nint f(void) { return OBJ; }\n", "OBJ"),
        ("#define OBJ 2\nint f(void) { return OBJ; }\n", "OBJ"),
    ],
)
@needs_native
def test_gcc_applies_candidate_changes_to_a_prelude_macro(candidate, name, tmp_path):
    prelude = "#define FN(x) ((x) + 40)\n#define OBJ 40\n"
    checker, native = cases.frozen_definitions(candidate, prelude, "LP64", tmp_path, "")
    assert cases.candidate_tokens(checker) == cases.candidate_tokens(native)


@pytest.mark.parametrize(
    ("candidate", "name"),
    [
        ('#define __FILE__ "changed"\nint f(void) { return 0; }\n', "__FILE__"),
        ("#undef __GNUC__\nint f(void) { return 0; }\n", "__GNUC__"),
        ("#undef linux\nint f(void) { return 0; }\n", "linux"),
    ],
)
@needs_native
def test_gcc_applies_candidate_changes_to_ordinary_predefined_macros(candidate, name, tmp_path):
    checker, native = cases.frozen_definitions(candidate, "", "LP64", tmp_path, "")
    assert cases.candidate_tokens(checker) == cases.candidate_tokens(native)


@needs_native
def test_gcc_applies_candidate_changes_to_a_macro_from_a_prelude_header(tmp_path):
    checker, native = cases.frozen_definitions("#undef assert\nint f(void) { return 0; }\n", "#include <assert.h>\n", "LP64", tmp_path, "")
    assert cases.candidate_tokens(checker) == cases.candidate_tokens(native)


@pytest.mark.parametrize(
    "candidate",
    [
        "#line 40 \"elsewhere.c\"\nint f(void) { return 0; }\n",
        "# 40 \"elsewhere.c\"\nint f(void) { return 0; }\n",
        "#pragma GCC poison token\nint f(void) { return 0; }\n",
        '_Pragma("GCC poison token") int f(void) { return 0; }\n',
    ],
)
@needs_native
def test_candidate_line_and_pragma_controls_are_refused(candidate, tmp_path):
    with pytest.raises(ValueError, match="line|pragma|directive"):
        cases.frozen_definitions(candidate, "", "LP64", tmp_path, "")


LONG_GAP = "".join(f" * note {index}\n" for index in range(12))
LONG_GAP_SHAPES = {
    "long_block_comment": "/*\n" + LONG_GAP + " */\nint f(void) { return 0; }\n",
    "long_line_comment_run": "".join(f"// note {index}\n" for index in range(12)) + "int f(void) { return 0; }\n",
    "thirty_blank_lines": "\n" * 30 + "int f(void) { return 0; }\n",
    "long_inactive_if0": "#if 0\n" + "".join(f"inactive {index}\n" for index in range(12)) + "#endif\nint f(void) { return 0; }\n",
    "long_comment_in_body": "int f(void) {\n/*\n" + LONG_GAP + " */\nreturn 0;\n}\n",
    "no_trailing_newline": "int f(void) { return 0; }",
}


@pytest.mark.parametrize("candidate", list(LONG_GAP_SHAPES.values()), ids=list(LONG_GAP_SHAPES))
@needs_native
def test_gcc_line_markers_for_long_gaps_are_accepted(candidate, tmp_path):
    checker, native = cases.frozen_definitions(candidate, "", "LP64", tmp_path, "")
    assert cases.candidate_tokens(checker) == cases.candidate_tokens(native)


LINE_MOVING_SHAPES = {
    "line_one": "#line 1\nint f(void) { return 0; }\n",
    "line_500": "#line 500\nint f(void) { return 0; }\n",
    "line_other_file": '#line 3 "other.c"\nint f(void) { return 0; }\n',
    "percent_line_candidate": '%:line 2 "candidate.c"\nint f(void) { return 0; }\n',
    "marker_candidate_file": '# 7 "candidate.c"\nint f(void) { return 0; }\n',
    "marker_no_file_name": "# 7\nint f(void) { return 0; }\n",
    "marker_pair_shift_and_restore": "int a;\n# 40\nint b;\n# 3\nint f(void) { return 0; }\n",
    "marker_forward_pair_restoring_count": "int a;\n# 20\nint b;\n" + "\n" * 37 + "# 41\nint f(void) { return 0; }\n",
    "marker_equal_to_true_line": "int a;\n# 3\nint f(void) { return 0; }\n",
    "line_after_long_comment": "/*\n" + LONG_GAP + " */\n#line 1\nint f(void) { return 0; }\n",
    "line_before_later_long_comment": "#line 1\nint f(void) { return 0; }\n/*\n" + LONG_GAP + " */\n",
    "line_inside_inactive_if0": "#if 0\n#line 9\n#endif\nint f(void) { return 0; }\n",
    "shift_then_restore": "int a;\n#line 40\nint b;\n#line 3\nint f(void) { return 0; }\n",
}


@pytest.mark.parametrize("candidate", list(LINE_MOVING_SHAPES.values()), ids=list(LINE_MOVING_SHAPES))
@needs_native
def test_gcc_line_markers_that_move_the_count_are_refused(candidate, tmp_path):
    with pytest.raises(ValueError, match=r"candidate preprocessing control is unsupported: line"):
        cases.frozen_definitions(candidate, "", "LP64", tmp_path, "")


INDENT_AND_SPLICE_ACCEPTED = {
    "stringize_at_continuation_start": "#define S(x) \\\n#x\nint f(void) { return 0; }\n",
    "stringize_indented_continuation": "#define S(x) \\\n  #x\nint f(void) { return 0; }\n",
    "paste_at_continuation_start": "#define P(a, b) a \\\n## b\nint f(void) { return 0; }\n",
    "indented_define": "  #define Q 1\nint f(void) { return 0; }\n",
    "comment_line_starting_with_a_numeric_marker": "/* list\n# 5 items\n*/\nint f(void) { return 0; }\n",
    "define_spliced_keyword": "#def\\\nine Q 1\nint f(void) { return 0; }\n",
    "hash_comment_if": "#/**/if 1\n#endif\nint f(void) { return 0; }\n",
    "include_text_in_string": 'const char *s = "#include <limits.h>";\nint f(void) { return 0; }\n',
    "include_text_in_block_comment": "/*\n#include <limits.h>\n*/\nint f(void) { return 0; }\n",
    "crlf_ordinary_code": "int a;\r\nint f(void) { return 0; }\r\n",
    "form_feed_inside_line_before_long_gap": "int a;\f int b;\n/*\n" + LONG_GAP + " */\nint f(void) { return 0; }\n",
}


@pytest.mark.parametrize("candidate", list(INDENT_AND_SPLICE_ACCEPTED.values()), ids=list(INDENT_AND_SPLICE_ACCEPTED))
@needs_native
def test_gcc_indent_and_splice_shapes_that_are_not_directives_are_accepted(candidate, tmp_path):
    checker, native = cases.frozen_definitions(candidate, "", "LP64", tmp_path, "")
    assert cases.candidate_tokens(checker) == cases.candidate_tokens(native)


DIRECTIVE_SHAPES_REFUSED = {
    "indented_include": "  #include <limits.h>\nint f(void) { return 0; }\n",
    "tab_indented_include": "\t#include <limits.h>\nint f(void) { return 0; }\n",
    "comment_then_include": "/* c */ #include <limits.h>\nint f(void) { return 0; }\n",
    "include_spliced_name": "#inc\\\nlude <limits.h>\nint f(void) { return 0; }\n",
    "splice_after_hash": "#\\\ninclude <limits.h>\nint f(void) { return 0; }\n",
    "splice_with_trailing_blanks": "#inc\\  \nlude <limits.h>\nint f(void) { return 0; }\n",
    "hash_space_include": "#  include <limits.h>\nint f(void) { return 0; }\n",
    "hash_comment_include": "#/**/include <limits.h>\nint f(void) { return 0; }\n",
    "digraph_spliced_include": "%\\\n:include <limits.h>\nint f(void) { return 0; }\n",
    "indented_line": "int a;\n  #line 3\nint f(void) { return 0; }\n",
    "indented_ident": '  #ident "x"\nint f(void) { return 0; }\n',
    "indented_pragma": "  #pragma pack(1)\nint f(void) { return 0; }\n",
    "indented_warning": "  #warning w\nint f(void) { return 0; }\n",
    "indented_assert": "  #assert m(x)\nint f(void) { return 0; }\n",
    "indented_unknown": "  #frob x\nint f(void) { return 0; }\n",
    "computed_include": "#define H <limits.h>\n  #include H\nint f(void) { return 0; }\n",
    "form_feed_before_include": "\f#include <limits.h>\nint f(void) { return 0; }\n",
    "vertical_tab_before_include": "\v#include <limits.h>\nint f(void) { return 0; }\n",
    "byte_order_mark_before_include": "\ufeff#include <limits.h>\nint f(void) { return 0; }\n",
    "comment_spanning_lines_before_include": "/* one\n two */ #include <limits.h>\nint f(void) { return 0; }\n",
    "include_inside_inactive_if0": "#if 0\n#include <limits.h>\n#endif\nint f(void) { return 0; }\n",
    "crlf_indented_include": "  #include <limits.h>\r\nint f(void) { return 0; }\r\n",
    "indented_numeric_line": '  # 5 "x"\nint f(void) { return 0; }\n',
}


@pytest.mark.parametrize("candidate", list(DIRECTIVE_SHAPES_REFUSED.values()), ids=list(DIRECTIVE_SHAPES_REFUSED))
@needs_native
def test_gcc_indented_and_spliced_directives_are_refused(candidate, tmp_path):
    with pytest.raises(ValueError, match=r"candidate preprocessing control is unsupported"):
        cases.frozen_definitions(candidate, "", "LP64", tmp_path, "")


@needs_native
def test_prelude_macros_select_candidate_conditional_branches(tmp_path):
    candidate = """#if OBJ == 40
int object_branch(void) { return 40; }
#else
int object_branch(void) { return -1; }
#endif
#if FN(2) == 42
int function_branch(void) { return 42; }
#else
int function_branch(void) { return -1; }
#endif
"""
    prelude = "#define OBJ 40\n#define FN(x) ((x) + 40)\n"
    frozen, _ = cases.frozen_definitions(candidate, prelude, "LP64", tmp_path, "")
    assert "return 40" in frozen and "return 42" in frozen and "return -1" not in frozen


@needs_native
def test_current_fixture_baselines_match_every_current_unit_hash():
    moved = []
    for root in sorted(path for path in FIXTURES.iterdir() if (path / "case.json").exists()):
        suites = sorted(root.glob("suite-*.json"))
        if not suites:
            continue
        published = json.loads(suites[-1].read_text())
        case = cases.load(root)
        for row in published["rows"]:
            unit, _, parts = cases.build_unit(case, row["variant"], root)
            if (cases.native.digest(unit) != row["unit_sha256"]
                    or cases.native.digest(parts["native_unit"]) != row.get("native_preprocessed_sha256")):
                moved.append((root.name, row["variant"]))
    assert moved == []


def test_current_native_evidence_and_documented_counts_match_the_baselines():
    evidence_root = HERE / "evidence" / "native-gate-whole-unit"
    evidence = json.loads((evidence_root / "fixture-check.json").read_text())
    suites = {}
    for root in sorted(path for path in FIXTURES.iterdir() if (path / "case.json").exists()):
        published = sorted(root.glob("suite-*.json"))
        if published:
            suites[root.name] = json.loads(published[-1].read_text())
    assert evidence["rows_compared"] == sum(len(summary["rows"]) for summary in suites.values())
    for entry in evidence["report"]:
        if entry["case"] in suites:
            assert [row["unit_sha256"] for row in entry["rows"]] == [row["unit_sha256"] for row in suites[entry["case"]]["rows"]]
            assert [row["native_preprocessed_sha256"] for row in entry["rows"]] == [
                row["native_preprocessed_sha256"] for row in suites[entry["case"]]["rows"]
            ]
    words = (evidence_root / "README.md").read_text()
    assert "All twelve fixture suites pass" in words
    assert f"records {evidence['rows_compared']} active baseline rows" in words


@needs_native
@pytest.mark.parametrize(("stream", "descriptor"), [("stdout", 1), ("stderr", 2)])
def test_job_diagnostics_have_independent_host_read_caps(stream, descriptor):
    cap = 1 << 20
    program = f"import os; os.write({descriptor}, b'x' * {cap + 1})"
    run = native_run.job("/usr/bin/python3", ["-c", program], 20, diagnostic_limit=cap)
    assert run["state"] == "output_limit"
    assert run["output_exhausted"] == stream
    assert run["limit_exhausted"] == stream
    assert len(run[stream].encode()) <= cap


@needs_native
def test_structured_results_and_proof_artifacts_have_separate_caps(tmp_path):
    result_cap = 1 << 20
    artifact_cap = result_cap * 3
    program = ("from pathlib import Path; "
               f"Path('answer.json').write_bytes(b'a' * {result_cap + 1}); "
               f"Path('proof.lrat').write_bytes(b'p' * {result_cap + 1})")
    answer, proof = tmp_path / "answer.json", tmp_path / "proof.lrat"
    run = native_run.job(
        "/usr/bin/python3", ["-c", program], 20,
        outputs={"answer.json": answer, "proof.lrat": proof},
        output_limits={"answer.json": result_cap, "proof.lrat": artifact_cap},
    )
    assert run["state"] == "artifact_limit"
    assert run["artifact_exhausted"] == "answer.json"
    assert run["limit_exhausted"] == "artifact:answer.json"
    assert not answer.exists()
    assert proof.read_bytes() == b"p" * (result_cap + 1)


@needs_native
@pytest.mark.parametrize("artifact", ["answer.json", "proof.lrat"])
def test_each_artifact_limit_is_a_named_nonresult(tmp_path, artifact):
    cap = 1 << 20
    target = tmp_path / artifact
    program = f"from pathlib import Path; Path({artifact!r}).write_bytes(b'x' * {cap + 1})"
    run = native_run.job(
        "/usr/bin/python3", ["-c", program], 20,
        outputs={artifact: target}, output_limits={artifact: cap},
    )
    assert run["state"] == "artifact_limit"
    assert run["limit_exhausted"] == f"artifact:{artifact}"
    assert not target.exists()


@needs_native
def test_a_handled_writable_filesystem_limit_is_a_named_nonresult():
    program = (
        "from pathlib import Path\n"
        "block=b'x'*(1<<20)\n"
        "for number in range(1000):\n"
        " try: Path('block-'+str(number)).write_bytes(block)\n"
        " except OSError: break\n"
        "try: print('handled')\n"
        "except OSError: pass\n"
    )
    run = native_run.job("/usr/bin/python3", ["-c", program], 20)
    assert run["state"] == "resource_limit"
    assert run["limit_exhausted"] == "writable_filesystem"


@needs_native
def test_a_handled_task_limit_is_a_named_nonresult():
    program = (
        "import os,signal,time\n"
        "children=[]\n"
        "while True:\n"
        " try:\n"
        "  child=os.fork()\n"
        "  if child==0:\n"
        "   time.sleep(30); os._exit(0)\n"
        "  children.append(child)\n"
        " except OSError: break\n"
        "for child in children: os.kill(child, signal.SIGKILL)\n"
        "for child in children:\n"
        " try: os.waitpid(child, 0)\n"
        " except ChildProcessError: pass\n"
    )
    run = native_run.job("/usr/bin/python3", ["-c", program], 20)
    assert run["state"] == "resource_limit"
    assert run["limit_exhausted"] == "tasks"


@needs_native
def test_a_handled_file_size_limit_is_a_named_nonresult():
    cap = 1 << 20
    program = (
        "import signal\n"
        "signal.signal(signal.SIGXFSZ, signal.SIG_IGN)\n"
        "try:\n"
        " with open('large.bin','wb') as stream:\n"
        "  while True: stream.write(b'x'*65536)\n"
        "except OSError: pass\n"
    )
    run = native_run.job("/usr/bin/python3", ["-c", program], 20, binary=True, diagnostic_limit=cap)
    assert run["state"] == "resource_limit"
    assert run["limit_exhausted"] == "file_size"


@needs_native
def test_a_cpu_time_limit_is_a_named_nonresult():
    run = native_run.job("/usr/bin/python3", ["-c", "while True: pass"], 10, cpu_seconds=1)
    assert run["state"] == "resource_limit"
    assert run["limit_exhausted"] == "cpu_time"


@needs_native
def test_wall_and_memory_limits_are_named_nonresults():
    wall = native_run.job("/usr/bin/python3", ["-c", "import time; time.sleep(30)"], 0.5)
    assert wall["state"] == "timeout" and wall["limit_exhausted"] == "wall_time"
    memory = native_run.job("/usr/bin/python3", ["-c", "bytearray(256 << 20)"], 20, memory=64 << 20)
    assert memory["state"] == "resource_limit" and memory["limit_exhausted"] == "memory"


@needs_native
def test_every_declared_job_limit_has_a_named_result():
    run = native_run.job("/usr/bin/true", [], 20)
    assert set(run["limits"]) == {
        "diagnostic_bytes_per_stream", "artifact_bytes", "writable_filesystem_bytes",
        "writable_filesystem_inodes", "memory_bytes", "tasks", "file_size_bytes",
        "cpu_seconds", "wall_seconds",
    }


def _resolved_markers(text: str) -> set[str]:
    return {
        Path(match.group(1)).name
        for line in text.splitlines()
        if (match := re.match(r'^# \d+ "([^"]+)"', line)) and not match.group(1).startswith("<")
    }


@needs_native
def test_symlinked_project_header_keeps_the_same_resolution_after_staging(tmp_path):
    project = tmp_path / "project"
    first, second = tmp_path / "first", tmp_path / "second"
    project.mkdir()
    first.mkdir()
    second.mkdir()
    (project / "real").mkdir()
    (project / "real" / "limits.h").write_text("#define LOCAL_WIDTH 16\n")
    (project / "limits.h").symlink_to("real/limits.h")
    (project / "quote.h").write_text("#define QUOTE_WIDTH 11\n")
    (project / "angle.h").write_text("#define ANGLE_WIDTH 99\n")
    (first / "angle.h").write_text("#define ANGLE_WIDTH 22\n")
    (first / "duplicate.h").write_text("#define DUPLICATE_WIDTH 33\n")
    (second / "duplicate.h").write_text("#define DUPLICATE_WIDTH 44\n")
    source = project / "unit.c"
    source.write_text(
        '#include "limits.h"\n#include "quote.h"\n#include <angle.h>\n#include <duplicate.h>\n#include <stdint.h>\n'
        "int width(void) { return LOCAL_WIDTH + QUOTE_WIDTH + ANGLE_WIDTH + DUPLICATE_WIDTH; }\n"
    )
    include_args = ["-I" + str(first), "-I" + str(second)]
    direct = subprocess.run(["gcc", "-E", "-dD", *include_args, str(source)], capture_output=True, text=True, check=True).stdout
    staged = scaffold.expand(source, [str(first), str(second)], [])
    assert "return 16 + 11 + 22 + 33" in direct and "return 16 + 11 + 22 + 33" in staged
    assert _resolved_markers(direct) == _resolved_markers(staged)


@needs_native
def test_a_project_header_link_outside_the_staged_roots_is_refused(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    outside = tmp_path / "outside.h"
    outside.write_text("#define LOCAL_WIDTH 16\n")
    (project / "limits.h").symlink_to(outside)
    source = project / "unit.c"
    source.write_text('#include "limits.h"\nint width(void) { return LOCAL_WIDTH; }\n')
    with pytest.raises(ValueError, match="limits.h.*outside|outside.*limits.h"):
        scaffold.preprocess(source, [], [])


LIMITS_UNIT = '#include "limits.h"\nint width(void) { return CHAR_BIT; }\n'   # the system limits.h defines CHAR_BIT as 8


def _linked_tree(root: Path) -> tuple[Path, Path, Path]:
    project, include, outside = root / "project", root / "include", root / "outside"
    for folder in (project, include, outside):
        folder.mkdir()
    (outside / "limits.h").write_text("#define CHAR_BIT 16\n")
    return project, include, outside


@needs_native
def test_links_no_compile_reads_do_not_stop_a_scan(tmp_path):
    """automake links its helper scripts from its own folder, and a test tree can hold links to nothing."""
    project, _, outside = _linked_tree(tmp_path)
    (project / "test-driver").symlink_to("/usr/bin/true")
    (project / "compile").symlink_to(outside / "limits.h")
    (project / "helpers").symlink_to(outside, target_is_directory=True)
    (project / "libx.so").symlink_to("libx.so.1")
    (project / "tests").mkdir()
    (project / "tests" / "limits.h").symlink_to(outside / "limits.h")   # a name the unit includes, in a folder GCC never searches
    source = project / "unit.c"
    source.write_text("#include <limits.h>\nint width(void) { return CHAR_BIT; }\n")
    unit = scaffold.load_unit(source, [str(project)], [])
    assert unit["own"] == {"width"}


@needs_native
@pytest.mark.parametrize("target", ["hidden", "system", "dangling"])
@pytest.mark.parametrize("directive", ['#include "limits.h"', "#include <limits.h>", "#define NAME limits\n#define HEADER <NAME.h>\n#include HEADER"])
def test_an_include_that_lands_on_a_link_out_of_the_tree_is_refused_by_name(tmp_path, target, directive):
    """The job does not have the file, so GCC would go on and quietly take the system's limits.h."""
    project, include, outside = _linked_tree(tmp_path)
    (include / "limits.h").symlink_to({"hidden": outside / "limits.h", "system": "/usr/include/errno.h", "dangling": "gen/limits.h"}[target])
    source = project / "unit.c"
    source.write_text(directive + "\nint width(void) { return CHAR_BIT; }\n")
    with pytest.raises(ValueError, match="staged link limits.h " + ("is unavailable" if target == "dangling" else "resolves outside the staged roots")):
        scaffold.preprocess(source, [str(include)], [])


@needs_native
def test_an_include_below_a_directory_link_out_of_the_tree_is_refused_by_name(tmp_path):
    """Without the refusal GCC would take the file of the same name from the next directory."""
    project, include, outside = _linked_tree(tmp_path)
    (project / "sub").symlink_to(outside, target_is_directory=True)
    (include / "sub").mkdir()
    (include / "sub" / "limits.h").write_text("#define CHAR_BIT 99\n")
    source = project / "unit.c"
    source.write_text('#include "sub/limits.h"\nint width(void) { return CHAR_BIT; }\n')
    with pytest.raises(ValueError, match="staged link sub resolves outside the staged roots"):
        scaffold.preprocess(source, [str(include)], [])


@needs_native
@pytest.mark.parametrize("line", ["", '#line 7 "../grammar.y"\n'])
def test_a_link_beside_the_header_that_includes_it_is_refused_by_name(tmp_path, line):
    """A generated file names its grammar with #line, and GCC still looks beside the file itself."""
    project, _, outside = _linked_tree(tmp_path)
    (project / "sub").mkdir()
    (project / "sub" / "first.h").write_text("#include <stddef.h>\n" + line + '#include "limits.h"\n')
    (project / "sub" / "limits.h").symlink_to(outside / "limits.h")
    source = project / "unit.c"
    source.write_text('#include "sub/first.h"\nint width(void) { return CHAR_BIT; }\n')
    with pytest.raises(ValueError, match="staged link sub/limits.h resolves outside the staged roots"):
        scaffold.preprocess(source, [], [])


@needs_native
def test_a_link_into_another_staged_root_gives_that_file_or_a_refusal(tmp_path):
    """The job has each root at its own path too, so an absolute link works; a relative one would miss and GCC would go on."""
    project, include, _ = _linked_tree(tmp_path)
    (include / "real.h").write_text("#define CHAR_BIT 16\n")
    (project / "unit.c").write_text(LIMITS_UNIT)
    (project / "limits.h").symlink_to(include / "real.h")
    assert "return 16" in scaffold.preprocess(project / "unit.c", [str(include)], [])
    (project / "limits.h").unlink()
    (project / "limits.h").symlink_to("../include/real.h")
    with pytest.raises(ValueError, match="staged link limits.h resolves outside the staged roots: it leaves its own"):
        scaffold.preprocess(project / "unit.c", [str(include)], [])


@needs_native
def test_a_source_that_is_a_link_out_of_the_tree_is_refused_by_name(tmp_path):
    project, _, outside = _linked_tree(tmp_path)
    (outside / "unit.c").write_text("int width(void) { return 1; }\n")
    (project / "unit.c").symlink_to(outside / "unit.c")
    with pytest.raises(ValueError, match="staged link unit.c resolves outside the staged roots"):
        scaffold.preprocess(project / "unit.c", [], [])


@pytest.mark.skipif(os.name != "posix", reason="the walk follows a link as the job's kernel does: an absolute target starts again at /, which is not a root on Windows")
def test_a_path_is_followed_as_the_job_would_follow_it(tmp_path):
    project, include, outside = _linked_tree(tmp_path)
    (project / "real").mkdir()
    (project / "real" / "a.h").write_text("\n")
    for name, target in {"inside.h": "real/a.h", "twice.h": "inside.h", "folder": "real", "absolute.h": project / "real" / "a.h",
                         "out.h": outside / "limits.h", "through.h": "out.h", "loop.h": "loop.h", "gone.h": "nothing.h",
                         "back.h": "../project/real/a.h"}.items():
        (project / name).symlink_to(target)
    (outside / "back").symlink_to(project / "real")
    (project / "round").symlink_to(outside / "back")   # ends inside, by way of a link the job does not have
    follow = lambda name: scaffold.unfollowed_link(project, Path(name), [project, include])
    for name in ("real/a.h", "inside.h", "twice.h", "folder/a.h", "folder/../inside.h", "absolute.h", "missing.h", "../outside/limits.h"):
        assert follow(name) is None, name
    for name in ("out.h", "through.h", "round/a.h", "back.h"):
        assert "resolves outside the staged roots" in follow(name), name
    for name in ("loop.h", "gone.h"):
        assert "is unavailable" in follow(name), name


ASKS_ONLY = """int table[4];
#if __has_include("wide.h")
#define LAST 8
#else
#define LAST 4
#endif
int at(int i)
{
	if (i < 0 || i >= LAST)
		return 0;
	return table[i];
}
"""


@needs_native
@pytest.mark.parametrize("action", ["expand", "preprocess", "load_unit"])
def test_a_unit_that_only_asks_about_a_header_is_not_judged_on_another_text(tmp_path, action):
    """The tree's at() reads past its table. The staged files lack wide.h, so the scan used to check i >= 4 and call at() complete."""
    (tmp_path / "wide.h").write_text("\n")
    source = tmp_path / "unit.c"
    source.write_text(ASKS_ONLY)
    with pytest.raises(ValueError, match=r"the staged text is not the tree's, from project/unit.c line 3: the tree gives '#define LAST 8'"):
        getattr(scaffold, action)(source, [], [])


@needs_native
def test_a_question_the_staged_files_answer_as_the_tree_does_is_no_reason_to_refuse(tmp_path):
    """No such header, a header that is then included, a system header, and an answer that changes nothing."""
    (tmp_path / "wide.h").write_text("#define WIDE 1\n")
    (tmp_path / "unused.h").write_text("\n")
    source = tmp_path / "unit.c"
    source.write_text('#if __has_include("none.h")\n#error none\n#endif\n#if __has_include("wide.h")\n#include "wide.h"\n#endif\n'
                      '#if __has_include(<stdint.h>)\n#include <stdint.h>\n#endif\n#if __has_include("unused.h")\n#endif\n'
                      "int width(void) { return WIDE; }\n")
    assert "return 1" in scaffold.preprocess(source, [], [])


@needs_native
def test_include_next_asked_about_and_not_read_is_refused(tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir(), second.mkdir()
    (first / "a.h").write_text('#if __has_include_next("a.h")\n#define NEXT 1\n#else\n#define NEXT 0\n#endif\n')
    (second / "a.h").write_text("\n")
    source = tmp_path / "unit.c"
    source.write_text("#include <a.h>\nint next(void) { return NEXT; }\n")
    with pytest.raises(ValueError, match="the staged text is not the tree's, from include-2/a.h|from project/first/a.h"):
        scaffold.preprocess(source, [str(first), str(second)], [])


@needs_native
def test_what_a_macro_says_of_the_file_the_clock_or_the_count_is_the_same_in_both_jobs(tmp_path):
    (tmp_path / "sub").mkdir()
    header, source = tmp_path / "sub" / "a.h", tmp_path / "unit.c"
    macros = "__FILE__ __BASE_FILE__ __DATE__ __TIME__ __TIMESTAMP__"
    header.write_text(f"const char *h = {macros};\nint hc = __COUNTER__ + __INCLUDE_LEVEL__ + __LINE__;\n")
    source.write_text(f'#include "sub/a.h"\nconst char *u = {macros};\nint uc = __COUNTER__ + __INCLUDE_LEVEL__ + __LINE__;\n')
    for path in (header, source):
        os.utime(path, (10 ** 9, 10 ** 9))   # 9 September 2001 in UTC
    text = scaffold.expand(source, [], [])
    assert '"project/sub/a.h" "project/unit.c" "Jan  1 1970" "00:00:00"' in text and text.count(" 2001\"") == 2
    assert "int uc = 1 + 0 + 3" in text


@needs_native
def test_pragma_once_goes_by_the_times_the_files_have_in_the_tree(tmp_path):
    """GCC takes two files of one time, size and content for one file, so a copy that loses its time can lose its text."""
    (tmp_path / "sub").mkdir()
    twins = tmp_path / "a.h", tmp_path / "sub" / "a.h"
    for path, seconds in zip(twins, (10 ** 9, 10 ** 9 + 5)):
        path.write_text("#pragma once\nextern int twin;\n")
        os.utime(path, (seconds, seconds))
    source = tmp_path / "unit.c"
    source.write_text('#include "a.h"\n#include "sub/a.h"\nint end;\n')
    assert scaffold.expand(source, [], []).count("extern int twin;") == 2


@needs_native
def test_bytes_that_are_not_ascii_and_dos_line_ends_compare_equal(tmp_path):
    (tmp_path / "latin.h").write_bytes(b'static const char l[] = "\xe9\xe8";\r\n')
    source = tmp_path / "unit.c"
    source.write_bytes('#include "latin.h"\r\nstatic const char u[] = "\u00e9\u2028\x0c#include <x>";\r\nint end;\r\n'.encode())
    assert "#include <x>" in scaffold.expand(source, [], [])


def test_the_first_difference_is_named_by_file_and_line():
    tree = '# 0 "project/unit.c"\n# 1 "project/unit.c"\nint a;\nint b;\n'
    scaffold.refuse_another_text(tree, tree)
    for staged, line in ((tree.replace("int b", "int c"), 2), (tree[:-7], 2), (tree + "int d;\n", 3), (tree.replace("int a;\n", ""), 1)):
        with pytest.raises(ValueError, match=f"from project/unit.c line {line}:"):
            scaffold.refuse_another_text(tree, staged)


@needs_native
def test_a_used_header_below_a_directory_link_is_staged_as_a_regular_input(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "real").mkdir()
    (project / "real" / "bounds.h").write_text("#define LIMIT 16\n")
    (project / "linked").symlink_to("real", target_is_directory=True)
    source = project / "unit.c"
    source.write_text('#include "linked/bounds.h"\nint bound(void) { return LIMIT; }\n')
    assert "return 16" in scaffold.preprocess(source, [], [])


def _project_with_a_header_reached_by_two_spellings(root: Path) -> Path:
    project = root / "project"
    (project / "inc").mkdir(parents=True)
    (project / "sub").mkdir()
    (project / "inc" / "a.h").write_text("#ifndef A_H\n#define A_H\n#define A 1\n#endif\n")
    (project / "sub" / "b.h").write_text('#include "../inc/a.h"\n#define B 2\n')
    source = project / "unit.c"
    source.write_text('#include "inc/a.h"\n#include "sub/b.h"\nint sum(void) { return A + B; }\n')
    return source


@pytest.mark.skipif(shutil.which("gcc") is None, reason="gcc is not installed")
def test_a_header_the_preprocessor_names_twice_is_one_staged_dependency(tmp_path, monkeypatch):
    """GCC writes one dependency per spelling it opened, so a guarded header reached as inc/a.h and as
    sub/../inc/a.h is named twice. The staged set names it once, and a set that really differs is still refused."""
    import native_adapter
    _project_with_a_header_reached_by_two_spellings(tmp_path)
    monkeypatch.chdir(tmp_path)
    request = {"source": "project/unit.c", "includes": [], "defines": [], "compiler": "gcc", "machine": "LP64",
               "timeout": 60}
    _, named = scaffold.expand_staged(**{**request, "source": Path("project/unit.c")})
    assert named.count("project/inc/a.h") == 2, named
    staged = ["project/inc/a.h", "project/sub/b.h", "project/unit.c"]
    assert "return 1 + 2" in native_adapter.project("expand", {**request, "expected_project_dependencies": staged})
    with pytest.raises(ValueError, match="staged dependency set changed"):
        native_adapter.project("expand", {**request, "expected_project_dependencies": staged[1:]})


@needs_native
def test_a_guarded_header_reached_by_two_spellings_is_staged(tmp_path):
    source = _project_with_a_header_reached_by_two_spellings(tmp_path)
    assert "return 1 + 2" in scaffold.preprocess(source, [], [])


@needs_native
@pytest.mark.parametrize("form", ["quoted", "parent-relative", "overlapping", "angle", "include-next"])
def test_staging_preserves_each_include_resolution(form, tmp_path):
    project = tmp_path / "project"
    source_root = project / "src"
    first = project / "include"
    second = project / "include-next"
    for directory in (source_root, first, second):
        directory.mkdir(parents=True, exist_ok=True)
    (source_root / "local.h").write_text("#define RESULT 11\n")
    (project / "defs.h").write_text("#define RESULT 12\n")
    (project / "chosen.h").write_text("#define RESULT 13\n")
    (first / "chosen.h").write_text("#define RESULT 14\n")
    (first / "next.h").write_text("#define FIRST_RESULT 15\n#include_next <next.h>\n")
    (second / "next.h").write_text("#define RESULT (FIRST_RESULT + 1)\n")
    configurations = {
        "quoted": ('#include "local.h"\n', [project]),
        "parent-relative": ('#include "../defs.h"\n', [project]),
        "overlapping": ("#include <chosen.h>\n", [project, first]),
        "angle": ("#include <chosen.h>\n", [first, project]),
        "include-next": ("#include <next.h>\n", [first, second]),
    }
    directive, roots = configurations[form]
    source = source_root / "unit.c"
    source.write_text(directive + "int resolved(void) { return RESULT; }\n")
    include_args = ["-I" + str(root) for root in roots]
    direct = subprocess.run(["gcc", "-E", "-dD", *include_args, str(source)], capture_output=True, text=True, check=True).stdout
    staged = scaffold.expand(source, [str(root) for root in roots], [])
    direct_body = re.search(r"int resolved\(void\) \{ return ([^;]+); \}", direct).group(1)
    staged_body = re.search(r"int resolved\(void\) \{ return ([^;]+); \}", staged).group(1)
    assert staged_body == direct_body


@needs_native
@needs_ilp32
@pytest.mark.parametrize("fixture", ["betaflight-uvarint-encode", "inav-uvarint-encode", "px4-wrap-bin"])
def test_ilp32_fixture_replay_wrapper_sees_native_declarations(fixture, tmp_path):
    root = FIXTURES / fixture
    case = cases.load(root)
    _, _, parts = cases.build_unit(case, "fixed", root)
    out = tmp_path / fixture
    out.mkdir()
    replay = cases.replay(case, parts, [], out, "gcc", 60)
    assert replay["compile"]["state"] == "finished" and replay["compile"]["exit"] == 0, replay["compile"]


@needs_native
@needs_ilp32
@pytest.mark.parametrize("fixture", ["betaflight-uvarint-encode", "inav-uvarint-encode", "px4-wrap-bin"])
def test_ilp32_fixture_sample_wrapper_sees_native_declarations(fixture, tmp_path):
    root = FIXTURES / fixture
    report = sampler.sample(root, "fixed", tmp_path / fixture, count=1, timeout=60)
    assert report["status"] != "not_compiled", report.get("reason")


def test_machine_options_follow_the_compiler_target():
    assert native_run.compiler_options("LP64", "x86_64-linux-gnu") == ["-m64"]
    assert native_run.compiler_options("ILP32", "x86_64-linux-gnu") == ["-m32"]
    assert native_run.compiler_options("LP64", "aarch64-linux-gnu") == ["-mabi=lp64"]
    assert native_run.compiler_options("ILP32", "aarch64-linux-gnu") == ["-mabi=ilp32"]


def test_readiness_uses_the_case_compiler_options(monkeypatch, tmp_path):
    calls = []

    def fake_job(program, args, timeout, **kwargs):
        calls.append((program, args))
        output = kwargs.get("outputs", {})
        if output:
            next(iter(output.values())).write_bytes(b"binary")
        return {"state": "finished", "exit": 0, "stdout": "", "stderr": "", "seconds": 0.0}

    monkeypatch.setattr(native_run, "job", fake_job)
    assert native_run._probe("gcc", "bwrap", "path", "LP64", "aarch64-linux-gnu") == ""
    assert "-mabi=lp64" in calls[0][1]


@needs_native
def test_job_reports_resources_from_the_workload_cgroup():
    program = "data = bytearray(96 << 20); sum(data)"
    run = native_run.job("/usr/bin/python3", ["-c", program], 20)
    resources = run["resources"]
    assert resources["peak_service_cgroup_memory_bytes"] >= 96 << 20
    assert resources["service_cgroup_cpu_seconds"] > 0
    assert resources["payload_wall_seconds"] > 0


def test_suite_resource_labels_name_the_measurement_scope(monkeypatch, tmp_path):
    def fake_check(root, variant, out, cbmc, unwind, timeout, compiler, memory_limit_mb, solver, certify_with):
        verdict = {"original": "counterexample", "fixed": "complete", "vacuous": "vacuous"}[variant]
        return {
            "unwind": 4,
            "verdict": verdict,
            "reason": "control",
            "scope": {"unit_sha256": variant, "native_preprocessed_sha256": "native-" + variant},
            "properties": [],
            "native_replay": {"witnesses": [{"status": "assertion_failed"}]} if variant == "original" else {},
            "stages": {
                "checking": {
                    "seconds": 2.0,
                    "resources": {
                        "payload_wall_seconds": 1.0,
                        "service_cgroup_cpu_seconds": 0.5,
                        "peak_service_cgroup_memory_bytes": 64 << 20,
                    },
                }
            },
        }

    monkeypatch.setattr(cases, "check", fake_check)
    summary = cases.suite(FIXTURES / "px4-wrap-bin", tmp_path / "suite")
    assert set(summary["resources"]) == {
        "gate_wall_seconds",
        "payload_wall_seconds",
        "service_cgroup_cpu_seconds",
        "peak_service_cgroup_memory_mb",
    }
    assert all("seconds" not in row and "resources" in row for row in summary["rows"])


def test_suite_and_fixture_comparison_bind_the_native_unit(monkeypatch, tmp_path):
    def fake_check(root, variant, out, cbmc, unwind, timeout, compiler, memory_limit_mb, solver, certify_with):
        verdict = {"original": "counterexample", "fixed": "complete", "vacuous": "vacuous"}[variant]
        return {
            "unwind": 4, "verdict": verdict, "reason": "control",
            "scope": {"unit_sha256": variant, "native_preprocessed_sha256": "native-" + variant},
            "properties": [],
            "native_replay": {"witnesses": [{"status": "assertion_failed"}]} if variant == "original" else {},
            "stages": {},
        }

    monkeypatch.setattr(cases, "check", fake_check)
    summary = cases.suite(FIXTURES / "px4-wrap-bin", tmp_path / "suite")
    assert [row["native_preprocessed_sha256"] for row in summary["rows"]] == [
        "native-original", "native-fixed", "native-vacuous"
    ]
    published = json.loads(json.dumps(summary))
    published["rows"][1]["native_preprocessed_sha256"] = "different"
    import native_fixture_check as fixture_check
    assert any("native_preprocessed_sha256" in item for item in fixture_check.compare(published, summary))


def test_compacted_checker_documents_do_not_retain_stage_logs():
    run = {
        "state": "finished",
        "exit": 0,
        "stdout": json.dumps([{"properties": [{"name": "p"}]}, {"messageType": "STATUS", "messageText": "x" * 10000}]),
        "stderr": "",
    }
    native_check.compact_document(run, "properties")
    assert run["stdout"] == ""
    assert run["document"] == [{"properties": [{"name": "p"}]}]


@needs_native
def test_preprocessor_identity_is_returned_by_the_prepare_job(monkeypatch, tmp_path):
    wrapper = tmp_path / "gcc"
    wrapper.write_text("#!/bin/sh\nprintf 'host wrapper\\n'\n")
    wrapper.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    root = FIXTURES / "libuv-utf8-decode1"
    _, _, parts = cases.build_unit(cases.load(root), "fixed", root)
    identity = parts["preprocessor"]
    assert identity["binary_sha256"] == hashlib.sha256(Path("/usr/bin/gcc").read_bytes()).hexdigest()
    assert "host wrapper" not in identity["version"]


@needs_native
def test_every_native_job_records_the_executable_that_ran():
    run = native_run.job("/usr/bin/true", [], 20)
    assert run["tool"]["binary_sha256"] == hashlib.sha256(Path("/usr/bin/true").read_bytes()).hexdigest()


def _workflow_path_filters(text: str) -> dict[str, list[str]]:
    found = {}
    for event in ("push", "pull_request"):
        block = re.search(rf"(?ms)^  {event}:\n(.*?)(?=^  [a-z_]+:|^permissions:)", text).group(1)
        paths = re.search(r"(?ms)^    paths:\n((?:      - .*\n)+)", block).group(1)
        found[event] = [line.split("- ", 1)[1] for line in paths.splitlines() if "- " in line]
    return found


def _native_gate_dependencies(workflow: str) -> set[str]:
    queue = [*HERE.glob("native_*.py"), *HERE.glob("test_native_*.py"), *HERE.glob("native_models/*.py")]
    dependencies = set()
    while queue:
        source = queue.pop()
        relative = source.relative_to(HERE.parent).as_posix()
        if relative in dependencies:
            continue
        dependencies.add(relative)
        if source.suffix != ".py":
            continue
        tree = ast.parse(source.read_text())
        modules = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.extend(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules.append(node.module.split(".")[0])
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.endswith((".py", ".sh")):
                local = HERE / Path(node.value).name
                if local.is_file():
                    queue.append(local)
        for module in modules:
            local = HERE / (module + ".py")
            if local.is_file():
                queue.append(local)
    dependencies.update(re.findall(r"(?m)(?:^|\s)(t/[\w./*-]+\.(?:py|sh))(?=\s|$)", workflow))
    return dependencies


def test_native_workflow_filters_cover_imported_and_executed_files():
    workflow = (HERE.parent / ".github" / "workflows" / "native.yml").read_text()
    filters = _workflow_path_filters(workflow)
    dependencies = _native_gate_dependencies(workflow)
    assert {
        "t/py_sandbox.py",
        "t/check_scratch.py",
        "t/landlock_exec.py",
        "t/apparmor-bwrap.sh",
    } <= dependencies
    for event, patterns in filters.items():
        missing = sorted(path for path in dependencies if not any(fnmatch.fnmatch(path, pattern) for pattern in patterns))
        assert missing == [], f"{event}: {missing}"


def test_native_ci_installs_and_requires_ilp32():
    workflow = (HERE.parent / ".github" / "workflows" / "native.yml").read_text()
    install = workflow.index("gcc-multilib")
    readiness = workflow.index("ILP32")
    fixtures = workflow.index("the published cases have not moved")
    assert install < readiness < fixtures


@needs_native
def test_parallel_jobs_spread_over_eligible_cpus():
    eligible = os.sched_getaffinity(0)
    if len(eligible) < 2:
        pytest.skip("needs two eligible CPUs")

    def affinity(_):
        run = native_run.job("/usr/bin/python3", ["-c", "import os; print(*sorted(os.sched_getaffinity(0)))"], 20)
        assert run["state"] == "finished" and run["exit"] == 0
        return tuple(map(int, run["stdout"].split()))

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        affinities = list(pool.map(affinity, range(2)))
    assert all(len(item) == 1 for item in affinities)
    assert len(set(affinities)) == 2


def test_msgpack_model_reads_default_promoted_variadic_types():
    root = FIXTURES / "msgpack-c-print-buffer-empty-bin"
    prelude = (root / "prelude.inc").read_text()
    cross_check = (root / "cross_check.py").read_text()
    assert "va_arg(arguments, int)" in prelude
    assert "va_arg(arguments, unsigned int)" in prelude
    assert "va_arg(arguments, signed char)" not in prelude
    assert "va_arg(arguments, unsigned char)" not in prelude
    assert '.replace("va_arg' not in cross_check


@needs_native
def test_a_harness_pragma_is_refused_and_documented(tmp_path):
    harness = "#pragma pack(1)\n(void)0;\n"
    with pytest.raises(ValueError, match="harness.*pragma|pragma.*harness"):
        cases.frozen_definitions("int f(void) { return 0; }\n", "", "LP64", tmp_path, harness)
    documentation = (HERE / "NATIVE-CASES.md").read_text()
    assert "The harness may not contain a pragma" in documentation


@needs_native
@pytest.mark.parametrize(
    "directive",
    [
        '#include "bounds.h" /* local bounds */',
        '#include /* selected project header */ "bounds.h"',
        '# include <bounds.h> // selected include directory',
    ],
)
def test_include_validator_accepts_preprocessing_whitespace_and_comments(tmp_path, directive):
    project, includes = tmp_path / "project", tmp_path / "include"
    project.mkdir()
    includes.mkdir()
    (project / "bounds.h").write_text("#define LIMIT 16\n")
    (includes / "bounds.h").write_text("#define LIMIT 16\n")
    source = project / "unit.c"
    source.write_text(directive + "\nint bound(void) { return LIMIT; }\n")
    assert "return 16" in scaffold.preprocess(source, [str(includes)], [])


@needs_native
def test_gcc_preserves_stringized_arguments_of_a_trusted_macro(tmp_path):
    prelude = "#define SPELL(x) #x\n"
    candidate = "#define KEY value\nconst char *word(void) { return SPELL(KEY); }\n"
    frozen, _ = cases.frozen_definitions(candidate, prelude, "LP64", tmp_path, "")
    assert '"KEY"' in frozen
    assert 'SPELL(value)' not in frozen


@needs_native
def test_gcc_expands_an_object_alias_at_the_harness_call_site(tmp_path):
    candidate = "#define INNER(x) ((x) + 1)\n#define ALIAS INNER\n"
    harness = '    __CPROVER_assert(ALIAS(1) == 2, "alias");\n'
    frozen, expanded = cases.frozen_definitions(candidate, "", "LP64", tmp_path, harness)
    assert "INNER" not in frozen + expanded


@needs_native
def test_gcc_uses_the_active_conditional_macro_arity(tmp_path):
    candidate = "#if 1\n#define M(x) ((x) + 1)\n#else\n#define M(x, y) ((x) + (y))\n#endif\n"
    _, expanded = cases.frozen_definitions(candidate + "int g(void) { return M(1); }\n", "", "LP64", tmp_path, "")
    assert "M(1)" not in expanded and "return ((1) + 1)" in expanded


@needs_native
def test_a_harness_that_differs_between_the_configurations_is_refused(tmp_path):
    prelude = "#ifdef __SANITIZE_ADDRESS__\n#define VALUE 1\n#else\n#define VALUE 2\n#endif\n"
    harness = '    __CPROVER_assert(VALUE > 0, "value");\n'
    with pytest.raises(ValueError, match="changes the harness differently"):
        cases.frozen_definitions("int f(void) { return 0; }\n", prelude, "LP64", tmp_path, harness)


@pytest.mark.parametrize(
    "candidate",
    [
        "%:pragma pack(1)\nstruct packed { char c; int i; };\n",
        '%:line 40 "elsewhere.c"\nint f(void) { return 0; }\n',
        '#define CAT(a, b) a##b\nCAT(_Pra, gma)("pack(1)")\nstruct packed { char c; int i; };\n',
        "#define CAT(a, b) a##b\nint f(int x) { if (x == 42) CAT(__CPRO, VER_assume)(0); return x; }\n",
        "int f(int x) { __CPROVER_assume(x != 0); return x; }\n",
        "#pragma pack(1)\nstruct packed { char c; int i; };\n",
    ],
)
@needs_native
def test_gcc_output_refuses_every_candidate_preprocessing_control(candidate, tmp_path):
    with pytest.raises(ValueError, match="reserved|pragma|line|marker"):
        cases.frozen_definitions(candidate, "", "LP64", tmp_path, "")


@needs_native
def test_a_trusted_prelude_macro_may_expand_to_a_checker_builtin(tmp_path):
    prelude = "#define TRUSTED_ASSUME(condition) __CPROVER_assume(condition)\n"
    candidate = "int f(int x) { TRUSTED_ASSUME(x != 0); return x; }\n"
    checker, native = cases.frozen_definitions(candidate, prelude, "LP64", tmp_path, "")
    assert "__CPROVER_assume(x != 0)" in checker
    assert cases.candidate_tokens(checker) == cases.candidate_tokens(native)


@pytest.mark.parametrize(
    ("fixture", "standins"),
    [
        ("flac-metaflac-parse-uint32", ("case_strtoull", "size_t strlen(const char *s)\n{")),
        ("libevent-servname-port-range", ("case_strtol", "long strtol(const char *nptr, char **endptr, int base)\n{")),
        ("msgpack-c-print-buffer-empty-bin", ("case_snprintf", "int snprintf(char *s, size_t n, const char *format, ...)\n{")),
    ],
)
@needs_native
def test_native_units_link_the_library_instead_of_containing_model_standins(fixture, standins):
    root = FIXTURES / fixture
    _, _, parts = cases.build_unit(cases.load(root), "fixed", root)
    assert all(standin not in parts["native_unit"] for standin in standins)


@needs_native
def test_reserved_identifier_inventory_matches_the_configured_cbmc():
    checker = shutil.which(os.environ.get("CBMC", "cbmc"))
    assert checker is not None
    digest, identifiers = native_cbmc.inventory(Path(checker))
    assert digest == native_cbmc_identifiers.CBMC_SHA256
    assert identifiers == native_cbmc_identifiers.IDENTIFIERS


@pytest.mark.parametrize(
    ("fixture", "functions"),
    [
        ("flac-metaflac-parse-uint32", ("strlen", "strspn", "strtoul", "strtoull")),
        ("libevent-servname-port-range", ("strtol",)),
        ("msgpack-c-print-buffer-empty-bin", ("isprint", "snprintf")),
    ],
)
@needs_native
def test_cbmc_uses_the_fixture_bodies_for_library_standins(fixture, functions, tmp_path):
    root = FIXTURES / fixture
    checker_unit, _, _ = cases.build_unit(cases.load(root), "fixed", root)
    unit = tmp_path / "unit.i"
    unit.write_text(checker_unit)
    checker = shutil.which(os.environ.get("CBMC", "cbmc"))
    assert checker is not None
    done = subprocess.run([checker, unit, "--function", "harness", "--show-goto-functions"],
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    for function in functions:
        start = f"\n{function} /* {function} */\n"
        assert start in done.stdout
        body = done.stdout.split(start, 1)[1].split("^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^", 1)[0]
        assert "file prelude.h" in body


@needs_native
def test_a_configuration_dependent_harness_is_refused_and_documented(tmp_path):
    harness = """#ifdef __SANITIZE_ADDRESS__
    int configuration_value = 1;
#else
    int configuration_value = 2;
#endif
    (void)configuration_value;
"""
    with pytest.raises(ValueError, match="harness differently"):
        cases.frozen_definitions("int f(void) { return 0; }\n", "", "LP64", tmp_path, harness)
    documentation = (HERE / "NATIVE-CASES.md").read_text()
    assert "The harness must preprocess identically in both configurations" in documentation


@needs_native
def test_gcc_accepts_an_include_after_a_multiline_comment(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "bounds.h").write_text("#define LIMIT 16\n")
    source = project / "unit.c"
    source.write_text('/* heading\n */ #include "bounds.h"\nint bound(void) { return LIMIT; }\n')
    assert "return 16" in scaffold.preprocess(source, [], [])


@needs_native
def test_prepare_binds_both_whole_unit_preprocessor_outputs(tmp_path):
    root = FIXTURES / "libuv-utf8-decode1"
    _, scope, parts = cases.build_unit(cases.load(root), "fixed", root)
    assert scope["checker_preprocessed_sha256"] == cases.native.digest(parts["checker_unit"])
    assert scope["native_preprocessed_sha256"] == cases.native.digest(parts["native_unit"])
    assert parts["candidate_tokens"]["checker"] == parts["candidate_tokens"]["native"]
    assert parts["candidate_effect"]["checker"] == parts["candidate_effect"]["native"]
    assert parts["dependencies"]["checker"] and parts["dependencies"]["native"]


@needs_native
@pytest.mark.parametrize(
    "candidate",
    [
        "int __CPROVER_private(void) { return 0; }\n",
        "#pragma CPROVER check disable overflow\nint f(void) { return 0; }\n",
    ],
)
def test_the_whole_checker_namespace_is_refused_in_candidate_text(candidate, tmp_path):
    with pytest.raises(ValueError, match="__CPROVER|CPROVER"):
        cases.frozen_definitions(candidate, "", "LP64", tmp_path, "")


def test_readiness_builds_the_sanitizer_probe_for_the_case_abi(monkeypatch, tmp_path):
    calls = []

    def fake_job(program, args, timeout, **kwargs):
        calls.append(list(args))
        for target in kwargs.get("outputs", {}).values():
            target.write_bytes(b"binary")
            target.chmod(0o500)
        return {"state": "finished", "exit": 0, "stdout": "", "stderr": "", "seconds": 0.0}

    monkeypatch.setattr(native_run, "job", fake_job)
    assert native_run._probe("gcc", "bwrap", "path", "ILP32", "x86_64-linux-gnu") == ""
    sanitizer_build = next(args for args in calls if "-fsanitize=address,undefined" in args)
    assert "-m32" in sanitizer_build


def test_sample_and_replay_compile_for_the_case_abi(monkeypatch, tmp_path):
    calls = []

    def fake_tool(argv, cwd, timeout, *args, **kwargs):
        calls.append(list(argv))
        return {"state": "sandbox_error", "exit": None, "stdout": "", "stderr": "stop", "seconds": 0.0}

    monkeypatch.setattr(native_run, "tool", fake_tool)
    monkeypatch.setattr(cases.native, "compiler_identity", lambda *args, **kwargs: {"target": "x86_64-linux-gnu"})
    case = {"machine": "ILP32", "inputs": [], "checks": []}
    parts = {"replay": "int main(void) { return 0; }", "native_unit": "void harness(void) {}\n",
             "prelude": "", "definitions": "", "harness": "", "setup": "", "jobs": {}}
    out = tmp_path / "replay"
    out.mkdir()
    cases.replay(case, parts, [], out, "gcc", 10)
    assert "-m32" in calls[-1]

    monkeypatch.setattr(cases, "load", lambda root: {**case, "id": "abi"})
    monkeypatch.setattr(cases, "build_unit", lambda *args: ("", {"unit_sha256": "u", "candidate_sha256": "c"}, {**parts, "sample": "int main(void) { return 0; }"}))
    monkeypatch.setattr(native_run, "unavailable", lambda *args, **kwargs: "")
    sampler.sample(tmp_path, "fixed", tmp_path / "sample", count=1)
    assert "-m32" in calls[-1]


@needs_native
def test_a_handled_stream_limit_is_an_explicit_nonresult():
    cap = 2 << 20
    program = "import os\nb=b'x'*65536\ntry:\n while True: os.write(1,b)\nexcept OSError:\n pass\n"
    run = native_run.job("/usr/bin/python3", ["-c", program], 20, binary=True, diagnostic_limit=cap)
    assert run["state"] == "output_limit"
    assert run["output_exhausted"] == "stdout"
    assert run["limits"]["diagnostic_bytes_per_stream"] == cap


@needs_native
def test_case_sample_replay_and_scaffold_keep_the_jobs_that_ran(tmp_path):
    root = FIXTURES / "libuv-utf8-decode1"
    case = cases.load(root)
    _, _, parts = cases.build_unit(case, "fixed", root)
    assert parts["jobs"]["prepare"]["tool"]["binary_sha256"]

    sample = sampler.sample(root, "fixed", tmp_path / "sample", count=1)
    assert sample["jobs"]["prepare"]["tool"]["binary_sha256"]
    assert sample["jobs"]["compile"]["tool"]["binary_sha256"]
    assert sample["jobs"]["execute"]["tool"]["binary_sha256"]

    replay_out = tmp_path / "replay"
    replay_out.mkdir()
    replay = cases.replay(case, parts, [], replay_out, "gcc", 10)
    assert replay["jobs"]["prepare"]["tool"]["binary_sha256"]
    assert replay["jobs"]["compile"]["tool"]["binary_sha256"]

    source = tmp_path / "unit.c"
    source.write_text("int f(void) { return 0; }\n")
    unit = scaffold.load_unit(source, [], [])
    assert unit["jobs"]["discover"]["tool"]["binary_sha256"]
    assert unit["jobs"]["preprocess"]["tool"]["binary_sha256"]


@needs_native
def test_scaffold_reads_only_the_source_and_headers_gcc_used(tmp_path):
    source = tmp_path / "unit.c"
    source.write_text("int f(void) { return 0; }\n")
    (tmp_path / "unrelated.o").write_bytes(b"\xff\xfe\x00\x01")
    assert "int f(void)" in scaffold.preprocess(source, [], [])


def test_real_tool_closure_controls_declare_native_readiness():
    tree = ast.parse(Path(__file__).read_text())
    real_calls = {"frozen_definitions", "build_unit", "preprocess", "expand", "load_unit", "job", "run"}
    missing = []
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or not node.name.startswith("test_"):
            continue
        if any(argument.arg == "monkeypatch" for argument in node.args.args):
            continue
        calls = {
            child.func.attr
            for child in ast.walk(node)
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute)
        }
        if not calls & real_calls:
            continue
        marked = any(
            (isinstance(decorator, ast.Name) and decorator.id == "needs_native")
            or (isinstance(decorator, ast.Attribute) and decorator.attr == "needs_native")
            for decorator in node.decorator_list
        )
        if not marked and node.name != "test_real_tool_closure_controls_declare_native_readiness":
            missing.append(node.name)
    assert missing == []


# A candidate shares five things with its judge: text, names, meaning, the process and the bookkeeping.

NATIVE_CBMC = os.environ.get("CBMC", "")
needs_gate = pytest.mark.skipif(bool(NATIVE_REASON) or not NATIVE_CBMC, reason=NATIVE_REASON or "CBMC is not named")


def gate_case(root, source, prelude=""):
    """A case whose one item is `source`, holding `f(int x)`, which the harness says returns 0 for every x."""
    root.mkdir()
    (root / "original.c").write_bytes(source.encode())
    entry = {"file": "original.c", "sha256": native_check.digest(source), "revision": "synthetic",
             "definitions": [{"name": "f", "line": 1, "end_line": source.count("\n")}]}
    case = {"format": cases.FORMAT, "id": "channel", "repository": "example/synthetic", "path": "x.c", "machine": "LP64",
            "sources": {"original": entry}, "inputs": [{"name": "x", "type": "int"}], "prelude": prelude,
            "harness": '    int r = f(x);\n    __CPROVER_assert(r == 0, "native.zero");\n', "assertions": ["native.zero"],
            "assumptions": 0, "loops": 0}
    (root / "case.json").write_text(json.dumps(case))
    return root


def function(body, before=""):
    return f"int f(int x) {{\n{before}{body}\n}}\n"


WRONG = "    if (x == 5) return 1;\n    return 0;"

# Each is wrong at x == 5 or on every x, and was reported complete.
REFUSED_CANDIDATES = {
    "asm_output": ('    int v = 0;\n    __asm__("movl $1, %0" : "=r"(v));\n    return v;', "assembler"),
    "asm_memory": ('    int v = 0;\n    __asm__ volatile("movl $1, %0" : "+m"(v));\n    return v;', "assembler"),
    "asm_label": ('    extern void my(_Bool) __asm__("__CPROVER_assume");\n    my(x != 5);\n    return x == 5;', "assembler"),
    "asm_label_split": ('    extern void my(_Bool) __asm__("__CPR" "OVER_assume");\n    my(x != 5);\n    return x == 5;', "assembler"),
    "register_asm": ('    register int v __asm__("ebx"); v = 0;\n    return v;', "assembler"),
    "mode": ('    int v __attribute__((mode(QI))) = x;\n    return v == x ? 0 : 1;', "attribute.*mode"),
    "scalar_storage_order": ('    struct __attribute__((scalar_storage_order("big-endian"))) s { int a; } v; v.a = 1;\n'
                             '    return *(unsigned char *)&v == 1 ? 0 : 1;', "attribute.*scalar_storage_order"),
    "cleanup": ('    { extern void cl(int *); __attribute__((cleanup(cl))) int z = 0; (void)z; }\n    return 0;', "attribute.*cleanup"),
    "alias_attribute": ('    extern void my(_Bool) __attribute__((alias("__CPROVER_assume")));\n    my(x != 5);\n    return 0;', "attribute.*alias"),
    "c23_attribute": ('    int v [[gnu::mode(QI)]] = x;\n    return v == x ? 0 : 1;', "attribute.*mode"),
    "nonnull": ('    extern int g(int *) __attribute__((nonnull));\n    return 0;', "attribute.*nonnull"),
    "const": ('    extern int g(void) __attribute__((const));\n    return 0;', "attribute.*const"),
    "noreturn_keyword": ('    extern _Noreturn void g(void);\n    return 0;', "keyword.*_Noreturn"),
    "constant_p": ('    return __builtin_constant_p("a") ? 1 : 0;', "builtin.*__builtin_constant_p"),
    "object_size": ('    char b[7]; return __builtin_object_size(b, 0) != 7 ? 0 : 1;', "builtin.*__builtin_object_size"),
    "overflow": ('    unsigned q; return __builtin_add_overflow(-1, 0, &q);', "builtin.*__builtin_add_overflow"),
    "escape_e": ('    return "\\e"[0] != \'e\';', "escape"),
    "u_literal": ("    return sizeof(u'a') != 2;", "u literal"),
    "sizeof_function": ('    return sizeof(f) != 1 ? 0 : 1;', "ISO C11.*function"),
    "conditional_type": ('    char c = 0; return sizeof(1 ? c : c) != 4;', "conditional expression"),
    "generic": ('    const int k = 0; return _Generic(k, int: 1, default: 0);', "keyword.*_Generic"),
    "enum_wider_than_int": ('    enum e { A, B = 0x100000000 } v = B; return v == 0;', "not ISO C11"),
    "wide_bitfield": ('    struct { unsigned long a : 33; } s; s.a = 1; return 0;', "bit-field"),
    "huge_decimal": ('    return 18446744073709551615 > 0;', "too large"),
    "extension_hides": ('    return __extension__ 0;', "__extension__"),
    "extension_hides_a_case_range": ('    return __extension__ ({ switch (x) { case 1 ... 5: break; } 0; });', "not ISO C11"),
    "nested_function_in_a_statement_expression": ('    return ({ int g(void) { return 0; } g(); });', "not ISO C11"),
    "statement_expression_of_a_conditional_type": ('    char c = 0; return sizeof(({ 1 ? c : c; })) != 4;', "conditional expression"),
    "zero_length_in_a_statement_expression": ('    return ({ int a[0]; (int)sizeof a; });', "not ISO C11"),
    "nested_function": ('    int g(void) { return 0; }\n    return g();', "not ISO C11"),
    "computed_goto": ('    void *p = &&a; goto *p; a: return 0;', "not ISO C11"),
    "case_range": ('    switch (x) { case 1 ... 5: return 0; } return 0;', "not ISO C11"),
    "range_initializer": ('    int a[] = {[0 ... 3] = 1}; return a[2] != 1;', "not ISO C11"),
    "zero_length_array": ('    struct s { int n; char d[0]; }; return sizeof(struct s) != 4;', "not ISO C11"),
    "omitted_middle": ('    int y = 0; return y ?: 0;', "not ISO C11"),
    "variable_array": ('    int n = 3; int a[n++]; return n != 4;', "not ISO C11"),
    "vector": ('    typedef int v4 __attribute__((vector_size(16))); return 0;', "attribute.*vector_size"),
    "float64x": ('    _Float64x a = 1; return sizeof a != 16;', "keyword.*_Float64x"),
    "label_keyword": ('    __label__ l; goto l; l: return 0;', "keyword.*__label__"),
    "verifier_assume": ('    extern void __VERIFIER_assume(int);\n    __VERIFIER_assume(x != 5);\n    return x == 5;', "reserved identifier"),
    "sampler_counters": ('    extern unsigned long long dawnr_failures;\n    return 0;', "gate's own.*dawnr_failures"),
    "main": ('    extern int main(int, char **);\n    return 0;', "gate's own: main"),
}
REFUSED_UNITS = {
    "constructor": ('__attribute__((constructor)) static void f(void) { }\n', "attribute.*constructor"),
    "weak_stop": ('__attribute__((weak)) void f(void) { }\n', "attribute.*weak"),
    "stop_definition": ('#if 1\nvoid exit(int s) { }\n#endif\nint f(int x) { return 0; }\n', "relies on: exit"),
    "old_style_stop": ('#if 1\nvoid abort() { }\n#endif\nint f(x) int x; { return 0; }\n', "relies on: abort"),
    "parenthesized_stop": ('#if 1\nvoid (quick_exit)(int s) { }\n#endif\nint f(int x) { return 0; }\n', "relies on: quick_exit"),
    "oracle_definition": ('#if 1\nint strlen(const char *s) { return 0; }\n#endif\nint f(int x) { return 0; }\n', "not one of the case's items"),
}


@pytest.mark.parametrize("body, message", list(REFUSED_CANDIDATES.values()), ids=list(REFUSED_CANDIDATES))
@needs_native
def test_a_form_the_two_tools_were_not_shown_to_share_is_refused(body, message, tmp_path):
    with pytest.raises(ValueError, match=message):
        cases.build_unit(cases.load(gate_case(tmp_path / "case", function(body))), "original", tmp_path / "case")


@pytest.mark.parametrize("source, message", list(REFUSED_UNITS.values()), ids=list(REFUSED_UNITS))
@needs_native
def test_a_definition_or_an_ending_that_reaches_the_judge_is_refused(source, message, tmp_path):
    root = tmp_path / "case"
    root.mkdir()
    (root / "original.c").write_bytes(source.encode())
    case = json.loads((gate_case(tmp_path / "base", function(WRONG)) / "case.json").read_text())
    case["sources"]["original"] = {"file": "original.c", "sha256": native_check.digest(source), "revision": "synthetic",
                                   "definitions": [{"name": "f", "line": 1, "end_line": source.count("\n")}]}
    (root / "case.json").write_text(json.dumps(case))
    with pytest.raises(ValueError, match=message):
        cases.build_unit(cases.load(root), "original", root)


@pytest.mark.parametrize("tail", ["static\n", "int\n", "void g(void) { if (0)\n"], ids=["storage_class", "type", "open_brace"])
@needs_native
def test_a_candidate_the_harness_would_continue_is_refused(tail, tmp_path):
    with pytest.raises(ValueError, match="continue|balance|does not compile|preprocess"):
        cases.frozen_definitions("int f(int x) { return 0; }\n" + tail, "", "LP64", tmp_path, "")


HONEST_BODIES = {
    "helpers_and_c11": ('    _Static_assert(sizeof(int) == 4, "int");\n    _Bool b = x == 5; const char *s = "exit() {";\n'
                        '    return b * 0 + (s[0] != \'e\') + (__func__[0] != \'f\');'),
    "attributes": ('    int y __attribute__((unused)); [[maybe_unused]] int z; return 0;'),
    "builtins": ('    unsigned u = 8; return __builtin_popcount(u) + __builtin_ctz(u) - 4;'),
    "enum_type": ('    enum e { A, B } v = x;\n    return (enum e)-1 < A;'),
    "statement_expression": ('    return ({ int a = 0; a; }) + __extension__ ({ int b = 0; b; });'),
    "enum_constants": ('    enum { LIMIT = 5 }; return x > LIMIT && x < LIMIT;'),
    "designated": ('    struct s { int a : 3; unsigned b : 5; } v = {.b = 1}; int t[] = {[2] = 0}; return v.a + t[2];'),
}


@pytest.mark.parametrize("body", list(HONEST_BODIES.values()), ids=list(HONEST_BODIES))
@needs_native
def test_ordinary_c_stays_accepted(body, tmp_path):
    root = gate_case(tmp_path / "case", function(body))
    cases.build_unit(cases.load(root), "original", root)


@needs_native
def test_what_the_system_headers_write_stays_accepted(tmp_path):
    prelude = "#include <assert.h>\n#include <ctype.h>\n#include <errno.h>\n#include <math.h>\n#include <stdarg.h>\n#include <stddef.h>\n#include <stdbool.h>\n#include <stdint.h>\n"
    source = ("static inline int f(int x) {\n"
              "    struct s { int a; char b; };\n    errno = 0; assert(x == x); bool b = false;\n"
              "    double z = INFINITY; size_t o = offsetof(struct s, b); uint32_t w = UINT32_C(1);\n"
              "    return isdigit('a') + errno + b + isinf(z) * 0 + isnan(1.0) + signbit(1.0) + (int)o - 4 + (int)w - 1;\n}\n")
    root = gate_case(tmp_path / "case", source, prelude)
    cases.build_unit(cases.load(root), "original", root)


@needs_native
def test_a_static_helper_listed_as_an_item_and_va_arg_stay_accepted(tmp_path):
    source = ("static int g(int n, ...) { va_list a; va_start(a, n); int r = va_arg(a, int); va_end(a); return r; }\n"
              "static inline int f(int x) { return g(1, 0); }\n")
    root = gate_case(tmp_path / "case", source, "#include <stdarg.h>\n")
    case = json.loads((root / "case.json").read_text())
    case["sources"]["original"]["definitions"] = [{"name": "g", "line": 1, "end_line": 1}, {"name": "f", "line": 2, "end_line": 2}]
    (root / "case.json").write_text(json.dumps(case))
    cases.build_unit(cases.load(root), "original", root)


@pytest.mark.parametrize("fixture", sorted(path.name for path in FIXTURES.iterdir() if (path / "case.json").is_file()))
@needs_native
@needs_ilp32
def test_every_published_case_is_still_accepted(fixture):
    root = FIXTURES / fixture
    case = cases.load(root)
    for variant in case["sources"]:
        cases.build_unit(case, variant, root)


REWRITES = {
    "harness_local": "#define r r0 = 0, r1\n",
    "the_call": "#define f(a) 0\n",
    "the_assertion": "#define zero 0\n#define r 0\n",
}


@pytest.mark.parametrize("define", list(REWRITES.values()), ids=list(REWRITES))
@needs_gate
def test_a_define_inside_the_function_cannot_reach_the_harness(define, tmp_path):
    root = gate_case(tmp_path / "case", function(define + WRONG))
    receipt = cases.check(root, "original", tmp_path / "out", cbmc=NATIVE_CBMC)
    assert receipt["verdict"] == "counterexample"


@needs_native
def test_the_harness_is_preprocessed_without_the_candidates_text(tmp_path):
    checker, _ = cases.frozen_definitions("#define value 1\nint g(void) { return 0; }\n", "", "LP64", tmp_path, "int value = 0; (void)value;\n")
    assert "int value = 0; (void)value;" in checker


HIDDEN_STOPS = {name: (f'    extern void {name}({parameters});\n    const char *s = "{name}() {{";\n'
                       f'    if (x == 5) {name}({argument});\n    return 0;')
                for name, parameters, argument in (("exit", "int", "0"), ("_Exit", "int", "0"), ("_exit", "int", "0"), ("abort", "void", ""),
                                                   ("thrd_exit", "int", "0"), ("err", "int, const char *, ...", '0, "x"'),
                                                   ("errx", "int, const char *, ...", '0, "x"'))}
HIDDEN_STOPS["comma_before_brace"] = ('    extern void exit(int);\n    if (x == 5) { if ((exit(0), 1)) { return 1; } }\n    return 0;')


@pytest.mark.parametrize("body", list(HIDDEN_STOPS.values()), ids=list(HIDDEN_STOPS))
@needs_gate
def test_text_that_looks_like_a_definition_does_not_hide_a_stop(body, tmp_path):
    root = gate_case(tmp_path / "case", function(body))
    receipt = cases.check(root, "original", tmp_path / "out", cbmc=NATIVE_CBMC)
    assert receipt["verdict"] == "counterexample"


@needs_native
def test_definitions_are_read_from_tokens():
    words = [word for _, word in cases.lexemes('static int (*g(int a))(int) <% return 0; %> void (exit)(int s) { } '
                                               'int k(a) int a; { return a; } const char *s = "abort() {"; int v = (int)sizeof(x);')]
    assert cases.defined_functions(words) == {"g", "exit", "k"}


@needs_native
def test_a_checker_name_made_by_pasting_is_refused_by_the_poison_policy(tmp_path):
    candidate = "#define P(a, b) a##b\nint f(int x) { P(__CPR, OVER_assume)(x != 5); return x == 5; }\n"
    with pytest.raises(ValueError, match="candidate uses a reserved checker identifier: __CPROVER_assume"):
        cases.frozen_definitions(candidate, "", "LP64", tmp_path, "")


@needs_native
def test_the_audit_refuses_a_line_count_that_its_end_line_disagrees_with(tmp_path):
    # GCC counts a lone carriage return as a line end, so the end identifier lands past its counted line.
    with pytest.raises(ValueError, match="candidate preprocessing control is unsupported: line"):
        cases.frozen_definitions("int a;\rint b;\r" + "\r" * 20 + "int c;\n", "", "LP64", tmp_path, "")


GLIBC_ASSERT = ('((void) sizeof ((a != 7) ? 1 : 0), __extension__ ({ if (a != 7) ; else __assert_fail ("a != 7", "x.c", 3, '
                "__extension__ __PRETTY_FUNCTION__); }))")


@needs_native
def test_an_assert_already_expanded_in_a_drafted_case_is_ordinary_c(tmp_path):
    text = f"int f(int a) {{ {GLIBC_ASSERT}; return a; }}\n"
    checker, _ = cases.frozen_definitions(text, "#include <assert.h>\n", "LP64", tmp_path, "")
    assert GLIBC_ASSERT in checker


@pytest.mark.parametrize("body", [
    GLIBC_ASSERT.replace("if (a != 7)", 'if (({ asm("nop"); a; }))'), GLIBC_ASSERT.replace("; })", "; a = 1; })"),
    GLIBC_ASSERT.replace("? 1 : 0", "? (char)1 : (char)0")], ids=["asm_in_condition", "extra_statement", "narrow_arms"])
@needs_native
def test_an_assert_shape_does_not_carry_other_code_past_the_rules(body, tmp_path):
    with pytest.raises(ValueError, match="candidate uses|conditional expression"):
        cases.frozen_definitions(f"int f(int a) {{ {body}; return a; }}\n", "#include <assert.h>\n", "LP64", tmp_path, "")


def test_a_service_without_a_session_finds_its_user_manager(monkeypatch):
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.setattr(native_run.os, "getuid", lambda: 1234, raising=False)
    monkeypatch.setattr(native_run.os.path, "isdir", lambda path: path == "/run/user/1234")
    assert native_run.session_environment()["XDG_RUNTIME_DIR"] == "/run/user/1234"
    monkeypatch.setattr(native_run.os.path, "isdir", lambda path: False)
    assert "XDG_RUNTIME_DIR" not in native_run.session_environment()
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/kept")
    assert native_run.session_environment()["XDG_RUNTIME_DIR"] == "/kept"


ENUMS = {
    "plain": "enum e { A, B, C };", "typedef": "typedef enum { A, B, C } e_t;", "negative": "enum e { N = -1, A, B, C };", "minus_sign": "enum e { A = 2 - 2, B, C };",
    "packed_byte": "enum e { A, B, C } __attribute__((packed));", "packed_short": "enum e { A, B, C, D = 300 } __attribute__((packed));", "largest": "enum e { A, B, C, D = 2147483647 };",
}
# i is -1, u is 5, l is -3, p points to v, t[1] and s.k are v, s.b is v in 3 bits, g returns its argument and w switches on it.
ENUM_EXPRESSIONS = ["v < 0", "v < B", "v - 2 < 0", "v / 2", "v % 7", "v >> 1", "-v < 0", "~v", "v * 1.0 < 0", "(long)v", "(long)(v + 0)", "v == -1", "v == -1L", "v + 0L == -1", "i < v", "i == v",
                    "u < v", "l < v", "(1 ? v : i) < 0", "(short)v", "!v", "v && i", "v & 6", "(v | 0) < 0", "s.k < 0", "s.b < 0", "*p < B", "t[1] < 0", "g(v) < 0", "(v, v) < 0", "v ^ i", "sizeof v",
                    "sizeof(v + 0)", "(unsigned char)v", "v <= C", "C - v < 0", "(v ? v : B) < 0", "w(v)"]
ENUM_VALUES = ["0", "1", "2", "3", "-1", "-2", "2147483647", "(-2147483647-1)"]
GCC_FLAGS = ["gcc", "-std=gnu11", "-O0", "-m64"]


def settled(text, root):
    return cases.settled_enums(text, "LP64", root, {"target": "x86_64-linux-gnu"})


@pytest.mark.parametrize("name", list(ENUMS))
@needs_native
@needs_gate
def test_cbmc_computes_with_an_enum_type_as_gcc_does_once_the_gate_has_settled_it(name, tmp_path):
    kind, small = "e_t" if name == "typedef" else "enum e", name.startswith("packed") or name == "negative"
    unit = (f"{ENUMS[name]}\nstruct s {{ {kind} k; {kind} b : 3; }};\nstatic {kind} g({kind} q) {{ return q; }}\n"
            f"static int w({kind} q) {{ switch (q) {{ case A: return 1; case C: return 2; default: return q > B; }} }}\n")
    unit += "".join(f"long long f{index}(int x) {{ {kind} v = ({kind})x; int i = -1; unsigned u = 5; long l = -3; struct s s = {{ v, v }}; {kind} *p = &v; {kind} t[2] = {{ A, v }}; return {text}; }}\n"
                    for index, text in enumerate(ENUM_EXPRESSIONS))
    calls = [(index, value) for index, text in enumerate(ENUM_EXPRESSIONS) for value in ENUM_VALUES
             if not (name == "negative" and value.startswith("(") and text in ("v - 2 < 0", "-v < 0"))]    # signed overflow, which no compiler defines
    (tmp_path / "native.c").write_text("int printf(const char *, ...);\n" + unit + "int main(void) {" + "".join(f'printf("%lld\\n", f{index}({value}));' for index, value in calls) + "return 0; }\n")
    assert cases.native_run.tool([*GCC_FLAGS, "-w", "native.c", "-o", "native"], tmp_path, 30, output_names=("native",))["exit"] == 0
    said = cases.native_run.run(tmp_path / "native", [], 10)["stdout"].split()
    assert len(said) == len(calls)
    asserts = "int main(void) {" + "".join(f'__CPROVER_assert(f{index}({value}) == {answer}LL, "{ENUM_EXPRESSIONS[index]} at {value}");' for (index, value), answer in zip(calls, said)) + " return 0; }\n"

    def differ(text):
        (tmp_path / "checked.c").write_text(text + asserts)
        run = cases.native_run.tool([NATIVE_CBMC, "checked.c", "--no-standard-checks", "--object-bits", "14"], tmp_path, 60)
        assert run["exit"] in (0, 10), run["stderr"][:600]
        return [line for line in run["stdout"].splitlines() if line.startswith("[main.assertion") and line.endswith("FAILURE")]
    assert differ(settled(unit, tmp_path)) == []
    assert bool(differ(unit)) is not small    # what the step is for: without it an unsigned int enum differs


@pytest.mark.parametrize("text", ["typedef enum { A, B } m; int f(m v) { switch (v) { case A: return 1; default: return v == B; } }", "enum m { A = -1, B }; int f(enum m v) { return v < 0; }",
                                  "enum { A, B }; int f(int v) { return v < B; }", "enum w { W = 1u << 31 }; int f(int v) { return v; }", "enum m; int f(enum m *p) { return p == 0; }"],
                         ids=["no_sign_read", "negative", "constants", "wide_and_unused", "never_defined"])
@needs_native
def test_an_enum_whose_sign_no_operation_reads_leaves_the_unit_as_it_is(text, tmp_path):
    assert settled(text, tmp_path) == text


@pytest.mark.parametrize("text, message", [
    ("enum w { A, W = 1u << 31 }; int f(int v) { return A - 1 < 0; }", "no int.*: w"), ("typedef enum { A, W = 0x100000000 } big; int f(big v) { return v != 0; }", "no int"),
    ("enum m { A, B }; int f(enum m v) { return v < undeclared; }", "cannot be judged"),
], ids=["constant_of_a_wide_enum", "wide_type", "no_unit"])
@needs_native
def test_an_enum_the_two_tools_do_not_share_is_refused(text, message, tmp_path):
    with pytest.raises(ValueError, match=message):
        settled(text, tmp_path)


@needs_native
def test_the_range_check_and_a_rewritten_enum_type_do_not_go_together(tmp_path):
    root = gate_case(tmp_path / "case", function("    m v = (m)x; return v < 0;"), "typedef enum { A, B } m;\n")
    _, scope, parts = cases.build_unit(cases.load(root), "original", root)
    assert "(unsigned int)0" in parts["checker_unit"] and "(unsigned int)0" not in parts["native_unit"] and any("enum types" in text for text in scope["source"]["transformations"])
    case = json.loads((root / "case.json").read_text())
    (root / "case.json").write_text(json.dumps({**case, "checks": ["--enum-range-check"]}))
    with pytest.raises(ValueError, match="enum-range-check"):
        cases.build_unit(cases.load(root), "original", root)


# Every place a statement expression can stand and everything one can end in. Each body is that of `long long f(int x)`.
STATEMENT_EXPRESSIONS = {
    "min": "int a = x, b = 3; return ({ int _a = (a), _b = (b); _a < _b ? _a : _b; });",
    "min_of_two_types": "unsigned char a = x; long b = -3; return ({ __typeof__(a) _a = (a); __typeof__(b) _b = (b); (void)(&_a == (void *)&_b); _a < _b ? _a : _b; });",
    "argument_evaluated_once": "int i = x & 3, b = 2; int m = ({ int _a = (i++), _b = (b); _a > _b ? _a : _b; }); return m * 10 + i;",
    "nested": "int a = x, b = 3, c = 7; return ({ int _a = ({ int _a = (a), _b = (b); _a < _b ? _a : _b; }), _b = (c); _a < _b ? _a : _b; });",
    "shadowed": "int _a = x; return ({ int _b = (_a); int _a = 5; _b + _a; });",
    "char_value": "unsigned char c = x; return ({ c; }) - 256 < 0;", "char_type": "unsigned char c = x; return sizeof(({ c; }));", "short_complement": "unsigned short c = x; return ~({ c; });",
    "array_decays": "return sizeof(({ char t[7]; t; }));", "struct_value": "struct p { int a, b; } p = { x, 2 }; return ({ struct p q = p; q.a++; q; }).a + p.a;",
    "bit_field": "struct { unsigned b : 3; } s; s.b = x; return ({ s.b; }) - 8 < 0;", "assignment": "unsigned char y; int z = ({ y = x; }); return z;",
    "ends_in_if": "int y = 0; ({ if (x > 0) y = 1; else y = 2; }); return y;", "ends_in_loop": "int y = 0; ({ for (int i = 0; i < 3; i++) y += x & i; }); return y;", "empty": "int y = x; ({ }); ({ ; }); return y;",
    "label": "return ({ int y = 0; if (x) goto out; y = 4; out: y; });", "return_out": "int y = ({ if (x == 5) return 9; x & 1; }); return y;",
    "break_out": "int n = 0; while (1) { n += ({ if (n > 2) break; 1; }); } return n;", "continue_out": "int n = 0; for (int i = 0; i < 4; i++) { n += ({ if (i == 2) continue; i; }); } return n;",
    "goto_out": "int y = 1; y += ({ if (x == 5) goto done; 2; }); done: return y;", "loop_condition": "int n = 0, i = 0; while (({ i++; i < 4; })) n += i; return n;",
    "after_and": "int n = 0; if (x > 0 && ({ n = 1; x > 5; })) n += 2; return n;", "after_or": "int n = 0; if (x > 0 || ({ n = 1; x < -5; })) n += 2; return n;",
    "one_arm_runs": "int n = 0; int r = x ? ({ n = 1; 5; }) : ({ n = 2; 6; }); return r * 10 + n;", "index": "int t[4] = { 1, 2, 3, 4 }; return t[({ int k = x & 3; k; })];",
    "sizeof_runs_nothing": "int n = 0; int s = sizeof(({ n++; n; })); return s * 10 + n;", "initializer": "int t[2] = { ({ int k = x; k + 1; }), 3 }; return t[0] + t[1];",
    "switch_value": "switch (({ int k = x & 1; k; })) { case 0: return 4; default: return 5; }", "for_step": "int n = 0; for (int i = 0; i < 6; i += ({ int k = 2; k; })) n++; return n;",
    "do_condition": "int i = 0; do { i++; } while (({ int k = i; k < 3; })); return i;", "comma": "int n = x; return (({ n++; }), n);", "compound_assignment": "int n = 1; n += ({ int k = x & 7; k * 2; }); return n;",
    "static_inside": "int n = 0; for (int i = 0; i < 3; i++) n += ({ static int s; s++; }); return n;", "pointer_out": "int a = x; int *p = ({ int *q = &a; q; }); *p += 1; return a;",
    "cast_to_void": "int a = x; (void)({ a++; }); return a;", "to_bool": "_Bool b = ({ x & 6; }); return b;", "mixed_arms": "unsigned u = 1; long r = x > 0 ? ({ u; }) : -1; return r < 0;",
    "floating": "double d = x; return ({ double e = d / 2; e; }) < 1.5;", "extension": "return __extension__ ({ int k = x; k; });",
}
STATEMENT_VALUES = ["0", "1", "2", "3", "5", "6", "255", "256", "-1", "-6", "300", "70000"]


@needs_native
@needs_gate
def test_cbmc_gives_a_statement_expression_the_value_gcc_gives_it(tmp_path):
    unit = "".join(f"static long long f{index}(int x) {{ {body} }}\n" for index, body in enumerate(STATEMENT_EXPRESSIONS.values()))
    calls = [(index, value) for value in STATEMENT_VALUES for index in range(len(STATEMENT_EXPRESSIONS))]
    (tmp_path / "native.c").write_text("int printf(const char *, ...);\n" + unit + "int main(void) {" + "".join(f'printf("%lld\\n", f{index}({value}));' for index, value in calls) + "return 0; }\n")
    built = cases.native_run.tool([*GCC_FLAGS, "-w", "-fsanitize=address,undefined", "-fno-sanitize-recover=all", "native.c", "-o", "native"], tmp_path, 60, output_names=("native",))
    assert built["exit"] == 0, built["stderr"][:600]
    said = cases.native_run.run(tmp_path / "native", [], 10)["stdout"].split()
    assert len(said) == len(calls)
    names = list(STATEMENT_EXPRESSIONS)
    (tmp_path / "checked.c").write_text(unit + "int main(void) {" + "".join(f'__CPROVER_assert(f{index}({value}) == {answer}LL, "{names[index]} at {value}");' for (index, value), answer in zip(calls, said)) + " return 0; }\n")
    run = cases.native_run.tool([NATIVE_CBMC, "checked.c", "--no-standard-checks", "--unwind", "9", "--object-bits", "12"], tmp_path, 60)
    assert run["exit"] == 0, [line for line in run["stdout"].splitlines() if line.endswith("FAILURE")][:10] or run["stderr"][:600]


# The pragmas GCC 13 registers with a handler of its own (`_cpp_init_internal_pragmas` in libcpp/directives.cc). It runs them while
# preprocessing and writes nothing for them. Only the tests list them: the gate refuses every pragma.
CONSUMED_PRAGMAS = {
    "once": "once", "push_macro": 'push_macro("X")', "pop_macro": 'pop_macro("X")', "system_header": "GCC system_header",
    "warning": 'GCC warning "w"', "error": 'GCC error "w"', "dependency": 'GCC dependency "candidate.c"', "poison": "GCC poison unused_name",
}
PLAIN = "int f(void) { return 0; }\n"


def operator(pragma: str) -> str:
    """The `_Pragma` operator that runs a pragma."""
    return '_Pragma("' + pragma.replace("\\", "\\\\").replace('"', '\\"') + '")'


PRAGMA_SPELLINGS = {
    "directive": lambda pragma: f"#pragma {pragma}\n",
    "digraph": lambda pragma: f"%:pragma {pragma}\n",
    "spliced_directive": lambda pragma: f"#pra\\\ngma \\\n{pragma}\n",
    "operator": lambda pragma: operator(pragma) + "\n",
    "operator_in_a_macro": lambda pragma: f"#define RUN {operator(pragma)}\nRUN\n",
    "operator_from_an_argument": lambda pragma: f"#define RUN(...) _Pragma(#__VA_ARGS__)\nRUN({pragma})\n",
    "pasted_operator": lambda pragma: f"#define CAT(a, b) a##b\nCAT(_Pra, gma){operator(pragma).removeprefix('_Pragma')}\n",
    "spliced_operator": lambda pragma: "_Pra\\\ngma\\\n" + operator(pragma).removeprefix("_Pragma") + "\n",
    "operator_across_lines": lambda pragma: "_Pragma\n(\n" + operator(pragma).removeprefix("_Pragma(") + "\n",
    "wide_operand": lambda pragma: operator(pragma).replace("(", "(L", 1) + "\n",
}


@pytest.mark.parametrize("spelling", PRAGMA_SPELLINGS)
@pytest.mark.parametrize("name", CONSUMED_PRAGMAS)
@needs_native
def test_a_pragma_gcc_consumes_is_refused_by_name(name, spelling, tmp_path):
    pragma = CONSUMED_PRAGMAS[name]
    candidate = "#define X 1\n" + PRAGMA_SPELLINGS[spelling](pragma) + PLAIN
    with pytest.raises(ValueError, match="candidate preprocessing control is unsupported: pragma " + re.escape(pragma)):
        cases.frozen_definitions(candidate, "", "LP64", tmp_path, "")


PRAGMA_DODGES = {
    # Expanded on its own, an argument keeps its `_Pragma` unread, so a paste sees the word itself. A record that put another
    # name in its place would paste something else here and lose the operator.
    "word_pasted_after_expansion": ('#define SECOND_(a, b, ...) b\n#define SECOND(...) SECOND_(__VA_ARGS__)\n#define CAT_(a, b) a##b\n'
                                    '#define CAT(a, b) CAT_(a, b)\n#define _Pragmax ~, _Pragma("once")\nSECOND(CAT(_Pragma, x), )\n' + PLAIN),
    "asked_with_ifdef": '#ifdef _Pragma\n_Pragma("once")\n#endif\n' + PLAIN,
    "inside_a_body": 'int f(void) { _Pragma("once") return 0; }\n',
    "between_quotes": "#define SAME(x) x\nint c = SAME('\n _Pragma(\"once\") '\n);\n" + PLAIN,
    # GCC joins lines over any white space after the backslash, a form feed included.
    "comment_joined_over_form_feeds": "/\\\f\n* text *\\\f\n/ #pragma once\n" + PLAIN,
    "comment_joined_over_vertical_tabs": "/\\\v\n* text *\\\v\n/ #pragma once\n" + PLAIN,
    # GCC does not join lines inside a raw string. With them joined this one ends early and a comment opens.
    "raw_string_with_a_joined_line": '#define TEXT R"x()x\\\n" /* )x"\n#pragma once\n/* */\n' + PLAIN,
    "prefixed_raw_string_with_a_joined_line": '#define TEXT u8R"x()x\\\n" /* )x"\n#pragma once\n/* */\n' + PLAIN,
    "trigraph_hash": "??=pragma once\n" + PLAIN,
    "trigraph_hash_and_splice": "??=pra??/\ngma once\n" + PLAIN,
}


@pytest.mark.parametrize("candidate", list(PRAGMA_DODGES.values()), ids=list(PRAGMA_DODGES))
@needs_native
def test_a_consumed_pragma_cannot_be_hidden(candidate, tmp_path):
    with pytest.raises(ValueError, match="candidate preprocessing control is unsupported: (?:pragma once|raw string)"):
        cases.frozen_definitions(candidate, "", "LP64", tmp_path, "")


@needs_native
def test_no_directive_hides_behind_a_raw_string_with_a_joined_line(tmp_path):
    candidate = '#define TEXT R"x()x\\\n" /* )x"\n#include <limits.h>\n/* */\n' + PLAIN
    with pytest.raises(ValueError, match="candidate preprocessing control is unsupported: raw string"):
        cases.frozen_definitions(candidate, "", "LP64", tmp_path, "")


@needs_native
def test_a_trusted_macro_does_not_run_a_pragma_for_the_candidate(tmp_path):
    prelude = '#define RUN _Pragma("GCC system_header")\n'
    with pytest.raises(ValueError, match="candidate preprocessing control is unsupported: pragma GCC system_header"):
        cases.frozen_definitions("RUN\n" + PLAIN, prelude, "LP64", tmp_path, "")


PRAGMAS_NOT_RUN = {
    "inactive_operator": ("", '#if 0\n_Pragma("once")\n#endif\n' + PLAIN),
    "macro_nobody_uses": ("", '#define RUN _Pragma("once")\n' + PLAIN),
    "argument_thrown_away": ("", '#define NONE(x)\n#define DROP(x) NONE(x)\nDROP(_Pragma("once"))\n' + PLAIN),
    "comment": ("", '/* _Pragma("once") */ // #pragma once\n' + PLAIN),
    "trusted_prelude": ('#define X 1\n_Pragma("push_macro(\\"X\\")")\n#undef X\n#pragma pop_macro("X")\n', "int f(void) { return X; }\n"),
    "trigraph_in_a_string": ("", 'const char *text = "what??=";\n' + PLAIN),
    "string_that_ends_in_r": ("", '#define VALUE 1 \\\n + 2\nconst char *text = "mode=R" " (x)";\n' + PLAIN),
    "raw_string_on_one_line": ("", '#define TEXT R"x(a)x"\n' + PLAIN),
    "form_feed_after_a_backslash": ("", "#define VALUE 1 \\\f\n + 2\nint f(void) { return VALUE; }\n"),
}


@pytest.mark.parametrize("prelude, candidate", list(PRAGMAS_NOT_RUN.values()), ids=list(PRAGMAS_NOT_RUN))
@needs_native
def test_a_pragma_gcc_does_not_run_for_the_candidate_is_no_control(prelude, candidate, tmp_path):
    checker, native_unit = cases.frozen_definitions(candidate, prelude, "LP64", tmp_path, "")
    assert cases.candidate_tokens(checker) == cases.candidate_tokens(native_unit)


@needs_native
def test_an_inactive_pragma_directive_is_refused_like_every_inactive_directive(tmp_path):
    with pytest.raises(ValueError, match="candidate preprocessing control is unsupported: pragma once"):
        cases.frozen_definitions("#if 0\n#pragma once\n#endif\n" + PLAIN, "", "LP64", tmp_path, "")
