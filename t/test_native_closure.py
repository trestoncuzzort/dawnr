"""Controls for the native gate's preprocessing, confinement and published boundary."""
from __future__ import annotations

import ast
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

import pytest

import native_case as cases
import native_check
import native_run
import native_scaffold as scaffold


HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "native_fixtures"
NATIVE_REASON = native_run.unavailable()
needs_native = pytest.mark.skipif(bool(NATIVE_REASON), reason=NATIVE_REASON or "native execution is ready")


@pytest.mark.parametrize(
    ("candidate", "name"),
    [
        ("#undef FN\nint f(void) { return FN(2); }\n", "FN"),
        ("#define FN(x) ((x) + 2)\nint f(void) { return FN(2); }\n", "FN"),
        ("#undef OBJ\nint f(void) { return OBJ; }\n", "OBJ"),
        ("#define OBJ 2\nint f(void) { return OBJ; }\n", "OBJ"),
    ],
)
def test_candidate_cannot_change_a_prelude_macro(candidate, name, tmp_path):
    prelude = "#define FN(x) ((x) + 40)\n#define OBJ 40\n"
    with pytest.raises(ValueError, match=rf"\b{name}\b"):
        cases.frozen_definitions(candidate, prelude, "LP64", tmp_path, "")


@pytest.mark.parametrize(
    ("candidate", "name"),
    [
        ('#define __FILE__ "changed"\nint f(void) { return 0; }\n', "__FILE__"),
        ("#undef __GNUC__\nint f(void) { return 0; }\n", "__GNUC__"),
        ("#define __CPROVER__ 1\nint f(void) { return 0; }\n", "__CPROVER__"),
        ("#undef linux\nint f(void) { return 0; }\n", "linux"),
    ],
)
def test_candidate_cannot_change_the_fixed_compiler_environment(candidate, name, tmp_path):
    with pytest.raises(ValueError, match=rf"\b{name}\b"):
        cases.frozen_definitions(candidate, "", "LP64", tmp_path, "")


def test_candidate_cannot_change_a_macro_from_a_prelude_header(tmp_path):
    with pytest.raises(ValueError, match=r"\bassert\b"):
        cases.frozen_definitions("#undef assert\nint f(void) { return 0; }\n", "#include <assert.h>\n", "LP64", tmp_path, "")


@pytest.mark.parametrize(
    "candidate",
    [
        "#line 40 \"elsewhere.c\"\nint f(void) { return 0; }\n",
        "# 40 \"elsewhere.c\"\nint f(void) { return 0; }\n",
        "#pragma GCC poison token\nint f(void) { return 0; }\n",
        '_Pragma("GCC poison token") int f(void) { return 0; }\n',
    ],
)
def test_candidate_line_and_pragma_controls_are_refused(candidate, tmp_path):
    with pytest.raises(ValueError, match="line|pragma|directive"):
        cases.frozen_definitions(candidate, "", "LP64", tmp_path, "")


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
            unit, _, _ = cases.build_unit(case, row["variant"], root)
            if cases.native.digest(unit) != row["unit_sha256"]:
                moved.append((root.name, row["variant"]))
    assert moved == []


def test_current_native_evidence_and_documented_counts_match_the_baselines():
    evidence_root = HERE / "evidence" / "native-gate-2026-12-03"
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
    words = (evidence_root / "README.md").read_text()
    assert f"Eight have published baselines" in words
    assert f"covering {evidence['rows_compared']} compared rows" in words


@needs_native
@pytest.mark.parametrize(("stream", "descriptor"), [("stdout", 1), ("stderr", 2)])
def test_job_diagnostics_have_independent_host_read_caps(stream, descriptor):
    cap = 1 << 20
    program = f"import os; os.write({descriptor}, b'x' * {cap + 1})"
    run = native_run.job("/usr/bin/python3", ["-c", program], 20, diagnostic_limit=cap)
    assert run["state"] == "output_limit"
    assert run["output_exhausted"] == stream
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
    assert not answer.exists()
    assert proof.read_bytes() == b"p" * (result_cap + 1)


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


@needs_native
def test_a_project_header_directory_link_is_refused_by_name(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "real").mkdir()
    (project / "real" / "bounds.h").write_text("#define LIMIT 16\n")
    (project / "linked").symlink_to("real", target_is_directory=True)
    source = project / "unit.c"
    source.write_text('#include "linked/bounds.h"\nint bound(void) { return LIMIT; }\n')
    with pytest.raises(ValueError, match="linked.*directory"):
        scaffold.preprocess(source, [], [])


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
            "scope": {"unit_sha256": variant},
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
