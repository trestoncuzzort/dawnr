"""Controls for the native sampler: it has to find what is there, and say so when it finds nothing to run."""
import json
import os
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import native_case as cases
import native_check as native
import native_run
import native_sample as sampler


NATIVE_REASON = native_run.unavailable()
needs_compiler = pytest.mark.skipif(bool(NATIVE_REASON), reason=NATIVE_REASON or "native execution is ready")
CBMC = os.environ.get("CBMC", "")


def make_case(root, source, **fields):
    root.mkdir()
    (root / "original.c").write_bytes(source.encode())
    (root / "fixed.c").write_bytes(source.encode())
    end = source.count("\n")
    entry = {"sha256": native.digest(source), "revision": "synthetic", "definitions": [{"name": fields.pop("function"), "line": 1, "end_line": end}]}
    case = {"format": cases.FORMAT, "id": root.name, "repository": "example/synthetic", "path": "x.c", "machine": "LP64",
            "sources": {"original": {**entry, "file": "original.c"}, "fixed": {**entry, "file": "fixed.c"}},
            "inputs": [{"name": "a", "type": "int"}], "harness": "    (void)a;\n", "assertions": [], "assumptions": 0, "loops": 0}
    case.update(fields)
    (root / "case.json").write_text(json.dumps(case))
    return root


SUM = "int add(int a, int b)\n{\n\treturn a + b;\n}\n"
BOTH = [{"name": "a", "type": "int"}, {"name": "b", "type": "int"}]


@needs_compiler
def test_a_true_property_finds_nothing_and_counts_what_it_ran(tmp_path):
    source = "int same(int a)\n{\n\treturn a;\n}\n"
    root = make_case(tmp_path / "case", source, function="same", assertions=["same.value"], harness='    __CPROVER_assert(same(a) == a, "same.value");\n')
    report = sampler.sample(root, "fixed", tmp_path / "out", count=2000)
    assert report["status"] == "no_failure" and report["draws"] == 2000 and report["reached_the_end"] == 2000 and report["failed_assertions"] == 0


@needs_compiler
def test_a_failed_assertion_is_counted_and_its_input_kept(tmp_path):
    source = "int off(int a)\n{\n\treturn a == 100 ? 0 : a;\n}\n"
    root = make_case(tmp_path / "case", source, function="off", assertions=["off.value"], harness='    __CPROVER_assert(off(a) == a, "off.value");\n')
    report = sampler.sample(root, "fixed", tmp_path / "out", count=20000)
    assert report["status"] == "failed_assertions" and report["failed_assertions"] > 0 and report["failed_properties"] == ["off.value"]
    assert report["first_inputs"] and "a=64" in report["first_inputs"][0]   # 100 is 0x64, one of the edges


@needs_compiler
def test_undefined_behavior_is_a_sanitizer_report_naming_the_input(tmp_path):
    root = make_case(tmp_path / "case", SUM, function="add", inputs=BOTH, assertions=["add.ran"], harness='    (void)add(a, b);\n    __CPROVER_assert(1 == 1, "add.ran");\n')
    report = sampler.sample(root, "fixed", tmp_path / "out", count=20000)
    assert report["status"] == "sanitizer_report" and "signed integer overflow" in report["report"] and "draws" not in report
    assert report["first_inputs"] and "a=" in report["first_inputs"][0]


@needs_compiler
def test_a_read_past_the_end_of_a_heap_input_is_a_sanitizer_report(tmp_path):
    source = "int last(const char *s, unsigned n)\n{\n\treturn s[n];\n}\n"
    root = make_case(tmp_path / "case", source, function="last", inputs=[{"name": "s", "type": "char", "array": {"min": 1, "max": 4}}], assertions=["last.ran"],
                     harness='    (void)last(s, s_len);\n    __CPROVER_assert(1 == 1, "last.ran");\n')
    report = sampler.sample(root, "fixed", tmp_path / "out", count=100)
    assert report["status"] == "sanitizer_report" and "heap-buffer-overflow" in report["report"]


@needs_compiler
def test_a_string_input_is_always_terminated_at_its_length(tmp_path):
    source = "unsigned length(const char *s)\n{\n\tunsigned n = 0;\n\twhile (s[n] != 0) { ++n; }\n\treturn n;\n}\n"
    root = make_case(tmp_path / "case", source, function="length", inputs=[{"name": "t", "type": "char", "string": {"max": 6}}], assertions=["length.exact"],
                     harness='    __CPROVER_assert(length(t) == t_len, "length.exact");\n', unwind=8)
    report = sampler.sample(root, "fixed", tmp_path / "out", count=20000)
    assert report["status"] == "no_failure" and report["reached_the_end"] == 20000   # a string input needs no rejection


@needs_compiler
@pytest.mark.parametrize("prelude, stop", [("#include <stdlib.h>\n", "abort();"), ("#include <stdlib.h>\n", "exit(3);"), ("", "__builtin_trap();")])
def test_a_stop_ends_the_run_and_names_the_input_where_it_can(tmp_path, prelude, stop):
    source = f"int checked(int a)\n{{\n\tif (a == 0) {{ {stop} }}\n\treturn 1;\n}}\n"
    root = make_case(tmp_path / "case", source, function="checked", prelude=prelude, assertions=["checked.ran"], harness='    (void)checked(a);\n    __CPROVER_assert(1 == 1, "checked.ran");\n')
    report = sampler.sample(root, "fixed", tmp_path / "out", count=20000)
    assert report["status"] in ("stopped_early", "sanitizer_report") and "draws" not in report
    if stop.startswith(("exit", "abort")):
        assert report["first_inputs"] and "a=0" in report["first_inputs"][0]


@needs_compiler
def test_an_assumption_rejects_and_a_harness_that_rejects_everything_says_so(tmp_path):
    source = "int same(int a)\n{\n\treturn a;\n}\n"
    some = make_case(tmp_path / "some", source, function="same", assumptions=1, assertions=["same.small"],
                     harness='    __CPROVER_assume(a >= 0 && a < 8);\n    __CPROVER_assert(same(a) < 8, "same.small");\n')
    report = sampler.sample(some, "fixed", tmp_path / "some-out", count=5000)
    assert report["status"] == "no_failure" and 0 < report["reached_the_end"] < 5000 and report["reached_the_end"] + report["rejected"] == 5000
    none = make_case(tmp_path / "none", source, function="same", assumptions=1, assertions=["same.small"],
                     harness='    __CPROVER_assume(a > 5 && a < 3);\n    __CPROVER_assert(same(a) == 100, "same.small");\n')
    report = sampler.sample(none, "fixed", tmp_path / "none-out", count=500)
    assert report["status"] == "nothing_reached_the_end" and report["rejected"] == 500


@needs_compiler
def test_a_seed_repeats_a_run_and_another_seed_does_not(tmp_path):
    source = "int same(int a)\n{\n\treturn a;\n}\n"
    root = make_case(tmp_path / "case", source, function="same", assumptions=1, assertions=["same.small"],
                     harness='    __CPROVER_assume(a >= 0 && a < 1000);\n    __CPROVER_assert(same(a) < 1000, "same.small");\n')
    runs = [sampler.sample(root, "fixed", tmp_path / f"out{index}", count=5000, seed=seed)["reached_the_end"] for index, seed in enumerate((7, 7, 8))]
    assert runs[0] == runs[1] and runs[0] != runs[2]


@needs_compiler
def test_a_case_that_does_not_compile_natively_says_so(tmp_path):
    root = make_case(tmp_path / "case", "int same(int a)\n{\n\treturn a;\n}\n", function="same", assertions=["same.value"],
                     harness='    __CPROVER_assert(no_such_function(a), "same.value");\n')
    assert sampler.sample(root, "fixed", tmp_path / "out", count=10)["status"] == "not_compiled"


PARSE = "long parse(const char *s)\n{\n\tchar *end;\n\treturn strtol(s, &end, 2);\n}\n"


@needs_compiler
@pytest.mark.skipif(not CBMC, reason="set CBMC to run this with the real tool")
def test_the_sampler_catches_what_a_wrong_library_model_lets_through(tmp_path):
    """This is why it exists. CBMC's strtol reads "12" in base 2 as 4, where it is 1. A harness that states the model's wrong
    answer is `complete` under the gate, since model and harness agree, and the real C library says otherwise."""
    root = make_case(tmp_path / "case", PARSE, function="parse", prelude="#include <stdlib.h>\n", assertions=["parse.wrong"], unwind=6,
                     harness='    (void)a;\n    __CPROVER_assert(parse("12") == 4, "parse.wrong");\n')
    assert cases.check(root, "fixed", tmp_path / "gate", cbmc=CBMC)["verdict"] == "complete"
    report = sampler.sample(root, "fixed", tmp_path / "sample", count=10)
    assert report["status"] == "failed_assertions" and report["failed_properties"] == ["parse.wrong"]


@needs_compiler
@pytest.mark.parametrize(
    ("macro", "message"),
    [("__CPROVER__", "reserved checker namespace"),
     ("__SANITIZE_ADDRESS__", "behaves differently")],
)
def test_configuration_dependent_candidate_tokens_are_refused(tmp_path, macro, message):
    source = (f"int same(int a)\n{{\n#ifdef {macro}\n    (void)sizeof(\"instrumented\");\n#else\n"
              '    (void)sizeof("ordinary");\n#endif\n    return a;\n}\n')
    prelude = "#ifdef __CPROVER__\nstatic int model_only;\n#endif\n"
    root = make_case(tmp_path / "case", source, function="same", prelude=prelude)
    with pytest.raises(ValueError, match=message):
        cases.build_unit(cases.load(root), "fixed", root)


@needs_compiler
def test_common_compiler_configuration_keeps_identical_candidate_tokens(tmp_path):
    source = ('int same(int a)\n{\n#ifdef __OPTIMIZE__\n    (void)sizeof("optimized");\n#else\n'
              '    (void)sizeof("ordinary");\n#endif\n    return a;\n}\n')
    root = make_case(tmp_path / "case", source, function="same")
    checked, _, parts = cases.build_unit(cases.load(root), "fixed", root)
    assert '"optimized"' not in checked and '"ordinary"' in checked
    assert parts["candidate_tokens"]["checker"] == parts["candidate_tokens"]["native"]


@needs_compiler
def test_the_harness_can_use_an_extracted_macro(tmp_path):
    text = "#define DOUBLE(x) ((x) + (x))\n"
    harness = '#ifdef DOUBLE\n#define APPLY DOUBLE\n    __CPROVER_assert(DOUBLE(3) == 6 && APPLY(4) == 8, "twice");\n#endif\n'
    root = make_case(tmp_path / "case", text, function="DOUBLE", harness=harness, assertions=["twice"])
    case = cases.load(root)
    for source in case["sources"].values():
        source["definitions"][0]["kind"] = "macro"
    (root / "case.json").write_text(json.dumps(case))
    checked, _, _ = cases.build_unit(case, "fixed", root)
    assert "((3) + (3)) == 6 && ((4) + (4)) == 8" in checked
    assert sampler.sample(root, "fixed", tmp_path / "out", count=10)["status"] == "no_failure"


@needs_compiler
def test_sample_reuses_the_checked_candidate_and_refuses_changed_bytes(tmp_path, monkeypatch):
    source = "int same(int a)\n{\n    return a;\n}\n"
    root = make_case(tmp_path / "case", source, function="same", assertions=["same"],
                     harness='    __CPROVER_assert(same(a) == a, "same");\n')
    checked = tmp_path / "checked"
    receipt = cases.check(root, "fixed", checked, cbmc=CBMC or "absent-cbmc-for-test")
    monkeypatch.setattr(cases, "frozen_definitions", lambda *args: pytest.fail("the candidate was preprocessed again"))
    report = sampler.sample(root, "fixed", tmp_path / "sample", count=1, checked=checked)
    assert report["status"] == "no_failure" and report["unit_sha256"] == receipt["scope"]["unit_sha256"]
    assert report["candidate_sha256"] == receipt["scope"]["candidate_sha256"]
    with pytest.raises(ValueError, match="case, variant"):
        sampler.sample(root, "original", tmp_path / "other", count=1, checked=checked)
    material = checked / "candidate.json"
    material.write_bytes(material.read_bytes() + b" ")
    with pytest.raises(ValueError, match="saved candidate"):
        sampler.sample(root, "fixed", tmp_path / "changed", count=1, checked=checked)


@needs_compiler
def test_native_sampling_has_a_hard_cpu_budget(tmp_path):
    source = ("int bounded(void)\n{\n    struct rlimit limit;\n"
              "    return getrlimit(RLIMIT_CPU, &limit) == 0 && limit.rlim_max <= 10;\n}\n")
    root = make_case(tmp_path / "case", source, function="bounded", prelude="#include <sys/resource.h>\n",
                     assertions=["native.cpu_budget"], harness='    __CPROVER_assert(bounded(), "native.cpu_budget");\n')
    report = sampler.sample(root, "fixed", tmp_path / "out", count=1, timeout=10)
    assert report["status"] == "no_failure", report["status"]


@needs_compiler
def test_native_job_can_write_privately_and_cannot_reach_host_file_or_listener(tmp_path):
    import socket

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        outside = tmp_path / "host-marker"
        prelude = "#include <arpa/inet.h>\n#include <stdio.h>\n#include <sys/resource.h>\n#include <unistd.h>\n"
        source = f"""int permissions(void)
{{
    struct rlimit cpu;
    if (getrlimit(RLIMIT_CPU, &cpu) || cpu.rlim_max > 10) return -1;
    FILE *local = fopen("local-marker", "w");
    if (!local) return -2;
    fclose(local);
    FILE *outside = fopen({json.dumps(str(outside))}, "wx");
    if (outside) fclose(outside);
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    struct sockaddr_in address = {{.sin_family = AF_INET, .sin_port = htons({port}), .sin_addr.s_addr = htonl(INADDR_LOOPBACK)}};
    int connected = fd >= 0 && connect(fd, (struct sockaddr *)&address, sizeof address) == 0;
    if (fd >= 0) close(fd);
    return !outside && !connected;
}}
"""
        root = make_case(tmp_path / "case", source, function="permissions", prelude=prelude, assertions=["native.permissions"],
                         harness='    __CPROVER_assert(permissions() == 1, "native.permissions");\n')
        report = sampler.sample(root, "fixed", tmp_path / "out", count=1, timeout=10)
        assert report["status"] == "no_failure", report
        case = cases.load(root)
        _, _, parts = cases.build_unit(case, "fixed", root)
        replay_out = tmp_path / "replay"
        replay_out.mkdir()
        witness = {"property": "native.permissions", "inputs": {"a": {"width": 32, "hex": "0"}}}
        replay = cases.replay(case, parts, [witness], replay_out, "gcc", 10)
        assert replay["witnesses"][0]["status"] == "not_reproduced", replay
        assert not any(path.exists() for path in (outside, tmp_path / "out/local-marker", replay_out / "local-marker"))


def test_missing_native_sandbox_reports_why_and_never_starts_a_binary(tmp_path, monkeypatch):
    import native_run

    monkeypatch.setattr(native_run.py_sandbox, "available", lambda: False)
    monkeypatch.setattr(native_run.py_sandbox, "why_unavailable", lambda: "sandbox unavailable for this test")
    marker = tmp_path / "binary-ran"
    result = native_run.run(Path("/usr/bin/touch"), [str(marker)], 10)
    assert result["state"] == "sandbox_error" and result["exit"] is None
    assert not marker.exists()
    if sys.platform == "linux":
        assert result["stderr"] == "sandbox unavailable for this test"


@needs_compiler
def test_candidate_include_outside_the_job_is_refused_by_gcc(tmp_path):
    host = tmp_path / "host-number.h"
    host.write_text("73019\n")
    source = ('int same(int a)\n{\n    (void)a;\n    return\n#include ' + json.dumps(str(host)) + '\n    ;\n}\n')
    root = make_case(tmp_path / "case", source, function="same")
    with pytest.raises(ValueError, match="preprocessing control.*include|preprocessing failed|outside the permitted roots"):
        cases.build_unit(cases.load(root), "fixed", root)


@needs_compiler
def test_candidate_file_query_is_frozen_by_gcc(tmp_path):
    source = "int same(int a)\n{\n#if __has_include(\"/etc/passwd\")\nreturn 1;\n#else\nreturn a;\n#endif\n}\n"
    root = make_case(tmp_path / "case", source, function="same")
    _, _, parts = cases.build_unit(cases.load(root), "fixed", root)
    assert parts["candidate_tokens"]["checker"] == parts["candidate_tokens"]["native"]


@needs_compiler
def test_native_jobs_budget_the_writable_filesystem(tmp_path):
    import native_run
    run = native_run.run(Path("/usr/bin/stat"), ["-f", "-c", "%T %b %S", "."], 10)
    kind, blocks, unit = run["stdout"].strip().split()
    assert kind == "tmpfs" and int(blocks) * int(unit) <= 64 << 20


@needs_compiler
def test_native_jobs_share_one_disk_budget_across_files():
    code = ("import os\ncount=0\n"
            "while True:\n"
            " name='block-'+str(count)\n"
            " try:\n"
            "  with open(name, 'wb') as stream: stream.write(b'x'*(1<<20))\n"
            "  count += 1\n"
            " except OSError:\n"
            "  if os.path.exists(name): os.unlink(name)\n"
            "  print(count)\n"
            "  break\n")
    result = native_run.run(Path("/usr/bin/python3"), ["-I", "-S", "-c", code], 10)
    assert result["state"] == "finished" and result["exit"] == 0
    assert 1 <= int(result["stdout"].strip()) < 64


@needs_compiler
def test_missing_native_compiler_has_a_named_refusal(tmp_path, monkeypatch):
    root = make_case(tmp_path / "case", "int same(int a)\n{\nreturn a;\n}\n", function="same")
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(ValueError, match="native compiler.*unavailable"):
        cases.build_unit(cases.load(root), "fixed", root)


def test_readiness_checks_the_selected_backend(monkeypatch):
    import native_run
    monkeypatch.setattr(native_run.py_sandbox, "available", lambda: False)
    monkeypatch.setattr(native_run.py_sandbox, "why_unavailable", lambda: "no native backend")
    reason = native_run.unavailable()
    assert ("no native backend" in reason) if sys.platform == "linux" else bool(reason)


@pytest.mark.skipif(sys.platform != "linux", reason="native jobs run on Linux")
def test_native_bubblewrap_keeps_a_reaper_as_pid_one(tmp_path, monkeypatch):
    import py_sandbox
    monkeypatch.setattr(py_sandbox, "backend", lambda: "bwrap")
    command = py_sandbox._command(tmp_path, "/usr/bin/true", (), native_job=True)
    assert "--unshare-all" in command and "--as-pid-1" not in command


@needs_compiler
def test_native_job_has_one_cpu_for_its_wall_budget():
    import native_run
    result = native_run.run(Path("/usr/bin/nproc"), [], 10)
    assert result["stdout"].strip() == "1"


@needs_compiler
def test_native_threads_can_join_the_job():
    import native_run
    code = "import threading; t=threading.Thread(target=lambda:print('joined')); t.start(); t.join()"
    result = native_run.run(Path("/usr/bin/python3"), ["-I", "-S", "-c", code], 10)
    assert result["stdout"].strip() == "joined", result["stderr"]


def test_native_job_checks_the_swap_ceiling(tmp_path, monkeypatch):
    import native_run
    group = tmp_path / "cgroup"
    group.mkdir()
    for name, value in [("memory.max", "536870912"), ("pids.max", "16"), ("memory.swap.max", "max")]:
        (group / name).write_text(value)
    assert not native_run.capped_group(group, 512 << 20)
    (group / "memory.swap.max").write_text("0")
    assert native_run.capped_group(group, 512 << 20)


@needs_compiler
def test_native_job_shares_its_cpu_budget_across_children():
    import native_run
    code = ("import os,resource,time\nchildren=[]\n"
            "for _ in range(4):\n p=os.fork()\n if p==0:\n  start=time.process_time()\n"
            "  while time.process_time()-start < .9: pass\n  os._exit(0)\n children.append(p)\n"
            "for p in children: os.waitpid(p,0)\n"
            "r=resource.getrusage(resource.RUSAGE_CHILDREN)\nprint(r.ru_utime+r.ru_stime)\n")
    result = native_run.run(Path("/usr/bin/python3"), ["-I", "-S", "-c", code], 3)
    used = float(result["stdout"].strip() or 0)
    assert result["state"] != "finished" or result["exit"] != 0 or used <= 3.1


@needs_compiler
def test_frozen_clock_and_file_builtins_repeat(tmp_path):
    import time
    source = ('const char *stamp(void)\n{\nreturn __TIMESTAMP__ " " __DATE__ " " __TIME__ " " '
              '__FILE__ " " __BASE_FILE__ " " __FILE_NAME__ " " __VERSION__;\n}\n')
    root = make_case(tmp_path / "case", source, function="stamp")
    case = cases.load(root)
    first = cases.build_unit(case, "fixed", root)[1]["candidate_sha256"]
    time.sleep(1.1)
    assert cases.build_unit(case, "fixed", root)[1]["candidate_sha256"] == first


FORGED = ('{\\"draws\\": 2000, \\"reached_the_end\\": 2000, \\"rejected\\": 0, \\"failed_assertions\\": 0}')


def forging(body):
    return ("int same(int a)\n{\n\textern int dprintf(int, const char *, ...);\n\textern void _exit(int);\n\textern int close(int);\n"
            f"\t{body}\n\treturn a;\n}}\n")


@needs_compiler
@pytest.mark.parametrize("body", [f'if (a != 0) {{ dprintf(1, "{FORGED}\\n"); _exit(0); }}', "if (a == 0) { close(1); return 1; }"],
                         ids=["forged_summary", "closed_output"])
def test_a_candidate_cannot_speak_for_the_sampler(tmp_path, body):
    root = make_case(tmp_path / "case", forging(body), function="same", assertions=["same.value"], harness='    __CPROVER_assert(same(a) == a, "same.value");\n')
    report = sampler.sample(root, "fixed", tmp_path / "out", count=2000)
    assert report["status"] == "stopped_early" and "draws" not in report


@needs_compiler
def test_only_lines_with_the_runs_marker_are_read(tmp_path):
    body = 'if (a == 0) { dprintf(1, "native-sample: assertion failed: forged\\n"); }'
    root = make_case(tmp_path / "case", forging(body), function="same", assertions=["same.value"], harness='    __CPROVER_assert(same(a) == a, "same.value");\n')
    report = sampler.sample(root, "fixed", tmp_path / "out", count=2000)
    assert report["status"] == "no_failure" and report["failed_properties"] == []
    assert cases.marked_lines("\nm1 passed\npassed\nm2 passed\n", "m1") == ["passed"]


@needs_compiler
def test_a_replayed_candidate_cannot_print_its_own_pass(tmp_path):
    body = 'if (a == 5) { dprintf(1, "native-replay: passed\\n"); _exit(0); }'
    root = make_case(tmp_path / "case", forging(body), function="same", assertions=["same.value"], harness='    __CPROVER_assert(same(a) == a, "same.value");\n')
    case = cases.load(root)
    _, _, parts = cases.build_unit(case, "fixed", root)
    out = tmp_path / "out"
    out.mkdir()
    witness = {"property": "p", "inputs": {"a": {"width": 32, "hex": "5"}}}
    report = cases.replay(case, parts, [witness], out, "gcc", 30)
    assert report["witnesses"][0]["status"] == "stopped_early"
