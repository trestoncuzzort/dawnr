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


def tools_found(monkeypatch, native_run):
    """The compiler and systemd-run are looked for before the sandbox; with both found, its reason is the one given."""
    monkeypatch.setattr(native_run.shutil, "which", lambda name, *args, **kw: "/usr/bin/" + name)


def test_missing_native_sandbox_reports_why_and_never_starts_a_binary(tmp_path, monkeypatch):
    import native_run

    tools_found(monkeypatch, native_run)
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
    tools_found(monkeypatch, native_run)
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


# --- long inputs, words from the code, and a first state for every draw ---------------------------------------------------------------------------------

def lengths_drawn(out, count):
    return [int(line[1:]) for line in (out / "sample.stdout").read_text().splitlines() if line.startswith("L") and line[1:].isdigit()][:count]


@needs_compiler
def test_a_length_is_small_about_half_the_time_and_the_maximum_now_and_then(tmp_path):
    source = "int same(int a)\n{\n\treturn a;\n}\n"
    root = make_case(tmp_path / "case", source, function="same", prelude="#include <stdio.h>\n", inputs=[{"name": "s", "type": "char", "string": {"max": 200}}], assertions=["same.ran"],
                     harness='    dprintf(1, "L%u\\n", s_len);\n    __CPROVER_assert(same(1) == 1, "same.ran");\n')
    out = tmp_path / "out"
    report = sampler.sample(root, "fixed", out, count=4000)
    lengths = lengths_drawn(out, 4000)
    assert report["status"] == "no_failure" and len(lengths) == 4000 and max(lengths) <= 200
    assert 0.40 <= sum(length <= 8 for length in lengths) / len(lengths) <= 0.65     # uniform in 0..200 would give 4.5 percent
    assert 0.03 <= sum(length == 200 for length in lengths) / len(lengths) <= 0.12   # and 0.5 percent
    assert sum(100 < length < 200 for length in lengths) / len(lengths) > 0.15       # the middle is still drawn


@needs_compiler
def test_two_arrays_that_the_harness_ties_to_one_length_are_still_run_at_long_lengths(tmp_path):
    source = "int same(int a)\n{\n\treturn a;\n}\n"
    inputs = [{"name": "p", "type": "char", "array": {"max": 200}}, {"name": "q", "type": "char", "array": {"max": 200}}]
    root = make_case(tmp_path / "case", source, function="same", prelude="#include <stdio.h>\n", inputs=inputs, assumptions=1, assertions=["same.ran"],
                     harness='    __CPROVER_assume(q_len == p_len);\n    dprintf(1, "L%u\\n", p_len);\n    __CPROVER_assert(same(1) == 1, "same.ran");\n')
    report = sampler.sample(root, "fixed", tmp_path / "out", count=4000)
    assert report["status"] == "no_failure" and report["reached_the_end"] > 3800   # drawn independently, about 1 in 200 would agree


WORD = 'int is_enable(const char *s)\n{\n\treturn strcmp(s, "enable") == 0;\n}\n'


@needs_compiler
def test_a_word_in_the_code_is_drawn_whole_and_the_record_shows_what_was_passed(tmp_path):
    root = make_case(tmp_path / "case", WORD, function="is_enable", prelude="#include <string.h>\n", inputs=[{"name": "s", "type": "char", "string": {"max": 200}}],
                     assertions=["word.never"], harness='    __CPROVER_assert(!is_enable(s), "word.never");\n')
    report = sampler.sample(root, "fixed", tmp_path / "out", count=20000)
    assert report["status"] == "failed_assertions" and report["failed_properties"] == ["word.never"]
    first = report["first_inputs"][0]
    assert "s_len=6" in first and "s_e0=65 s_e1=6e s_e2=61 s_e3=62 s_e4=6c s_e5=65" in first   # e n a b l e, and nothing past the length


@needs_compiler
def test_a_word_is_also_drawn_into_an_array_of_bytes_and_with_other_bytes_around_it(tmp_path):
    source = 'int has_all(const unsigned char *p, unsigned n)\n{\n\tfor (unsigned i = 0; i + 3 <= n; ++i) { if (memcmp(p + i, "all", 3) == 0) { return i; } }\n\treturn -1;\n}\n'
    root = make_case(tmp_path / "case", source, function="has_all", prelude="#include <string.h>\n", inputs=[{"name": "p", "type": "unsigned char", "array": {"max": 40}}],
                     assertions=["word.inside"], harness='    __CPROVER_assert(has_all(p, p_len) <= 0, "word.inside");\n')
    report = sampler.sample(root, "fixed", tmp_path / "out", count=20000)
    assert report["status"] == "failed_assertions" and report["failed_properties"] == ["word.inside"]
    assert report["failed_assertions"] > 100   # not only the bare word: a word after other bytes is found too


@needs_compiler
def test_a_word_fills_no_input_of_another_width(tmp_path):
    source = 'int tag(int a)\n{\n\treturn a == 5 ? 1 : strcmp("zz", "zz");\n}\n'
    root = make_case(tmp_path / "case", source, function="tag", prelude="#include <string.h>\n", inputs=[{"name": "w", "type": "int", "array": {"max": 8}}],
                     assertions=["tag.ran"], harness='    __CPROVER_assert(tag(w_len) != 1 || w_len == 5, "tag.ran");\n')
    assert sampler.sample(root, "fixed", tmp_path / "out", count=3000)["status"] == "no_failure"


STATIC = "int tick(void)\n{\n\tstatic int calls;\n\treturn ++calls;\n}\n"


@needs_compiler
def test_a_static_counter_starts_from_its_initializer_in_every_draw(tmp_path):
    root = make_case(tmp_path / "case", STATIC, function="tick", assertions=["tick.once"], harness='    (void)a;\n    __CPROVER_assert(tick() < 2, "tick.once");\n')
    report = sampler.sample(root, "fixed", tmp_path / "out", count=500)
    assert report["status"] == "no_failure" and report["reached_the_end"] == 500


@needs_compiler
def test_a_fault_that_needs_fresh_statics_fails_in_every_draw_and_not_in_the_first_alone(tmp_path):
    source = "int use(int a)\n{\n\tstatic int ready;\n\tint was = ready;\n\tready = 1;\n\treturn was ? a : (a ^ 1);\n}\n"
    root = make_case(tmp_path / "case", source, function="use", assertions=["use.ready"], harness='    __CPROVER_assert(use(a) == a, "use.ready");\n')
    report = sampler.sample(root, "fixed", tmp_path / "out", count=300)
    assert report["status"] == "failed_assertions" and report["failed_assertions"] == 300


GLOBALS = """static int level = 7;
static char table[100] = {1};
static int zeros[50];
static const char *name;
"""
TOUCH = """int touch(int a)
{
	table[a & 63] = 9;
	zeros[a & 31] = 4;
	level = 9;
	name = "x";
	return level;
}
"""


@needs_compiler
def test_the_written_back_state_survives_ten_thousand_draws_without_a_report_of_its_own(tmp_path):
    check = '    __CPROVER_assert(level == 7 && table[0] == 1 && table[5] == 0 && zeros[3] == 0 && name == 0, "globals.fresh");\n    (void)touch(a);\n'
    root = make_case(tmp_path / "case", TOUCH, function="touch", prelude=GLOBALS, assertions=["globals.fresh"], harness=check)
    report = sampler.sample(root, "fixed", tmp_path / "out", count=10000, seed=3)
    assert report["status"] == "no_failure" and report["draws"] == 10000 and report["reached_the_end"] == 10000   # the counters and the stream are not written back
    again = sampler.sample(root, "fixed", tmp_path / "again", count=10000, seed=3)
    assert (again["reached_the_end"], again["status"]) == (10000, "no_failure") and again["source_sha256"] == report["source_sha256"]
    assert report["reset_bytes"] > 0


@needs_compiler
def test_the_old_way_stays_available_and_shows_what_a_leftover_state_does(tmp_path):
    root = make_case(tmp_path / "case", STATIC, function="tick", assertions=["tick.once"], harness='    (void)a;\n    __CPROVER_assert(tick() < 2, "tick.once");\n')
    report = sampler.sample(root, "fixed", tmp_path / "out", count=500, reset=False)
    assert report["status"] == "failed_assertions" and report["failed_assertions"] == 499 and report["reset_bytes"] == 0


@needs_compiler
def test_an_input_of_a_long_string_is_recorded_only_as_far_as_it_was_passed(tmp_path):
    root = make_case(tmp_path / "case", "int one(int a)\n{\n\treturn a;\n}\n", function="one", inputs=[{"name": "s", "type": "char", "string": {"max": 200}}],
                     assertions=["one.never"], harness='    __CPROVER_assert(s_len > 1000, "one.never");\n')
    report = sampler.sample(root, "fixed", tmp_path / "out", count=50)
    assert report["status"] == "failed_assertions" and all(entry.count(" s_e") <= 200 for entry in report["first_inputs"])
    assert all(entry.count(" s_e") == int(entry.split("s_len=")[1].split()[0], 16) for entry in report["first_inputs"])


@needs_compiler
def test_a_sanitizer_runtime_linked_into_the_program_is_left_alone(tmp_path):
    """Clang links its runtime in by default, and gcc does with -static-libasan: its allocator's state is in the same .data and .bss."""
    root = make_case(tmp_path / "case", STATIC, function="tick", assertions=["tick.ran"], harness='    (void)a;\n    (void)tick();\n    __CPROVER_assert(1 == 1, "tick.ran");\n')
    case = cases.load(root)
    _, _, parts = cases.build_unit(case, "fixed", root)
    work = tmp_path / "static"
    work.mkdir()
    (work / "sample.i").write_text(parts["native_unit"] + sampler.sample_unit(case, parts))
    flags = ["-std=gnu11", "-O0", "-w", "-fsanitize=undefined", "-fsanitize=address", "-static-libasan", "-static-libubsan", "-fno-sanitize-recover=all", "sample.i", "-o", "sample"]
    if native_run.tool(["gcc", *flags], work, 60, output_names=("sample",))["exit"] != 0:
        pytest.skip("this compiler cannot link the sanitizer runtimes statically")
    run = native_run.run(work / "sample", ["300", "1", "384", "1", "mark"], 60)
    counts = sampler.closing_counts(cases.marked_lines(run["stdout"], "mark"))
    assert run["exit"] == 0 and counts["reached_the_end"] == 300 and counts["reset_bytes"] == 0


def test_the_string_literals_of_a_unit_are_its_words_and_nothing_else_that_has_quotes():
    text = ('#include "project.h"\n# 12 "file.c"\n/* "in a comment" */ // "also"\nint f(const char *s) { return s[0] == \'"\' || strcmp(s, "all") == 0 || strcmp(s, "%Y-%m-%d") == 0 '
            '|| strcmp(s, "all") == 0 || strcmp(s, "") == 0 || strcmp(s, "a\\"b") == 0 || strcmp(s, "tab\\there") == 0; }\n#define NAME "defined"\n')
    assert sampler.string_literals(text) == ['"all"', '"%Y-%m-%d"', '"a\\"b"', '"tab\\there"', '"defined"']


def test_at_most_sixty_four_words_and_none_too_long_to_be_thirty_two_bytes():
    text = " ".join(f'"w{index}"' for index in range(100)) + ' "' + "x" * 200 + '"'
    words = sampler.string_literals(text)
    assert len(words) == 64 and words[0] == '"w0"' and words[-1] == '"w63"'
    assert sampler.string_literals(' "' + "x" * 200 + '" "ok"') == ['"ok"']


@needs_compiler
def test_a_word_with_escapes_is_what_the_compiler_decodes_and_one_with_a_nul_is_not_used(tmp_path):
    source = 'int f(const char *s)\n{\n\treturn memcmp(s, "ab\\0cd", 5) == 0 || strcmp(s, "a\\tb\\x41") == 0;\n}\n'
    root = make_case(tmp_path / "case", source, function="f", prelude="#include <string.h>\n", inputs=[{"name": "s", "type": "char", "string": {"max": 20}}],
                     assertions=["word.never"], harness='    __CPROVER_assert(!(s_len == 4 && f(s)), "word.never");\n')
    report = sampler.sample(root, "fixed", tmp_path / "out", count=20000)
    assert report["status"] == "failed_assertions"
    assert "s_len=4 s_e0=61 s_e1=9 s_e2=62 s_e3=41" in report["first_inputs"][0]   # a, tab, b, A


# A callee in a linked file is compiled with the sample, and one with no body anywhere stops only the draws that reach it.
def linked_sample_case(root, callee, **fields):
    source = "int outer(int a)\n{\n\treturn inner(a) + 1;\n}\n"
    case = make_case(root, source, function="outer", prelude="int inner(int);\n", assertions=["outer.ran"], harness='    (void)outer(a);\n    __CPROVER_assert(1 == 1, "outer.ran");\n', **fields)
    entries = []
    if callee is not None:
        (case / "linked_0.c").write_bytes(callee.encode())
        entries = [{"file": "linked_0.c", "sha256": native.digest(callee), "path": "src/inner.c"}]
    data = json.loads((case / "case.json").read_text())
    data["linked"] = entries
    (case / "case.json").write_text(json.dumps(data))
    return case


@needs_compiler
def test_a_linked_callee_runs_natively_in_the_sample(tmp_path):
    sound = linked_sample_case(tmp_path / "sound", "int inner(int a)\n{\n\treturn a & 255;\n}\n")
    report = sampler.sample(sound, "original", tmp_path / "sound-out", count=2000)
    assert report["status"] == "no_failure" and report["reached_the_end"] == 2000 and report["no_body_draws"] == 0
    broken = linked_sample_case(tmp_path / "broken", "int inner(int a)\n{\n\tint table[4] = {0, 1, 2, 3};\n\treturn table[a & 7];\n}\n")
    report = sampler.sample(broken, "original", tmp_path / "broken-out", count=2000)
    assert report["status"] == "sanitizer_report" and "out of bounds" in report["report"]


@needs_compiler
def test_a_draw_that_reaches_a_function_with_no_body_is_counted_and_the_run_goes_on(tmp_path):
    root = make_case(tmp_path / "case", "int outer(int a)\n{\n\treturn a % 4 == 1 ? missing(a) : a;\n}\n", function="outer", prelude="int missing(int);\n",
                     assertions=["outer.ran"], harness='    (void)outer(a);\n    __CPROVER_assert(1 == 1, "outer.ran");\n')
    data = json.loads((root / "case.json").read_text())
    data["linked"] = []
    (root / "case.json").write_text(json.dumps(data))
    report = sampler.sample(root, "original", tmp_path / "out", count=4000)
    assert report["status"] == "reached_no_body" and report["no_body"] == "missing"
    assert report["no_body_draws"] > 0 and report["reached_the_end"] > 0 and report["reached_the_end"] + report["no_body_draws"] == 4000 and report["failed_assertions"] == 0
    assert (tmp_path / "out" / "nobody.c").exists() and report["stubs_sha256"] == native.digest((tmp_path / "out" / "nobody.c").read_text())
    assert sampler.sample(root, "original", tmp_path / "again", count=4000)["no_body_draws"] == report["no_body_draws"]


@needs_compiler
def test_a_failure_on_the_other_paths_still_outranks_a_no_body_draw(tmp_path):
    source = "int outer(int a)\n{\n\tint table[4] = {0, 1, 2, 3};\n\treturn a % 4 == 1 ? missing(a) : table[a & 7];\n}\n"
    root = make_case(tmp_path / "case", source, function="outer", prelude="int missing(int);\n", assertions=["outer.ran"], harness='    (void)outer(a);\n    __CPROVER_assert(1 == 1, "outer.ran");\n')
    data = json.loads((root / "case.json").read_text())
    data["linked"] = []
    (root / "case.json").write_text(json.dumps(data))
    assert sampler.sample(root, "original", tmp_path / "out", count=4000)["status"] == "sanitizer_report"


@needs_compiler
def test_a_case_with_no_linked_field_is_sampled_with_the_text_it_always_had(tmp_path):
    root = make_case(tmp_path / "case", SUM, function="add", inputs=BOTH, assertions=["add.ran"], harness='    __CPROVER_assume(a > 0 && a < 100 && b > 0 && b < 100);\n    (void)add(a, b);\n    __CPROVER_assert(1 == 1, "add.ran");\n', assumptions=1)
    case = cases.load(root)
    _, _, parts = cases.build_unit(case, "original", root)
    text = sampler.sample_unit(case, parts)
    assert "no_body" not in text and "++dawnr_k.rejected;" in text and '\\"reset_bytes\\": %zu}' in text
    report = sampler.sample(root, "original", tmp_path / "out", count=100)
    assert "no_body_draws" not in report and report["status"] == "no_failure"


@needs_compiler
def test_a_program_state_over_one_mebibyte_is_not_written_back(tmp_path):
    body = "int touch(int a)\n{\n\tbig[a & 4095] = (char)a;\n\treturn big[0];\n}\n"
    root = make_case(tmp_path / "case", body, function="touch", prelude="static char big[2 << 20];\n", assertions=["big.fresh"], harness='    (void)touch(a);\n    __CPROVER_assert(big[0] == 0 || a != 0, "big.fresh");\n')
    report = sampler.sample(root, "fixed", tmp_path / "out", count=200, seed=3)
    assert report["reset_bytes"] == 0


GROWING = "int f(int x)\n{\n\tif (!cache) {\n\t\tcache = malloc(65536);\n\t\tmemset(cache, 1, 65536);\n\t}\n\treturn cache[x & 100];\n}\n"


@needs_compiler
def test_a_run_that_grows_past_the_memory_limit_stops_drawing_and_says_so(tmp_path):
    root = make_case(tmp_path / "case", GROWING, function="f", prelude="#include <stdlib.h>\n#include <string.h>\nstatic char *cache;\n", assertions=["f.never"], harness='    (void)f(a);\n')
    stopped = sampler.sample(root, "fixed", tmp_path / "out", count=200000, seed=1, memory_limit_mb=64)
    assert stopped["memory_stop"] is True and 0 < stopped["draws"] < 200000 and stopped["draws"] == stopped["reached_the_end"] + stopped["rejected"]
    calm = sampler.sample(root, "fixed", tmp_path / "calm", count=200, seed=1)
    assert calm["memory_stop"] is False


@needs_compiler
def test_an_input_the_harness_ties_to_another_is_not_given_a_word(tmp_path):
    source = 'int same(const char *p)\n{\n\treturn strcmp(p, "enable") == 0;\n}\n'
    inputs = [{"name": "p", "type": "char", "array": {"max": 20}}, {"name": "q", "type": "char", "array": {"max": 20}}]
    root = make_case(tmp_path / "case", source, function="same", prelude="#include <string.h>\n", inputs=inputs, assumptions=1, assertions=["same.ran"],
                     harness='    __CPROVER_assume(q_len == p_len);\n    __CPROVER_assert(1 == 1, "same.ran");\n')
    case = cases.load(root)
    _, _, parts = cases.build_unit(case, "original", root)
    text = sampler.sample_unit(case, parts)
    assert "dawnr_targets0" in text and "&dawnr_k.in.p_e0" in text
    assert "dawnr_targets1" not in text and text.count("dawnr_fill_word(") == 2   # its definition and the leader's call


def test_a_word_is_decoded_as_the_compiler_does_and_one_a_string_cannot_hold_is_dropped():
    decoded = {'"all"': b"all", r'"a\tb\x41"': b"a\tbA", r'"\101\60"': b"A0", r'"\\ \" \' \? \a\b\f\n\r\v"': b"\\ \" ' ? \a\b\f\n\r\v", '"\u00e9"': "\u00e9".encode(), r'"\u20ac"': "\u20ac".encode()}
    assert {literal: sampler.word_bytes(literal) for literal in decoded} == decoded
    for literal in ('""', r'"ab\0cd"', '"' + "x" * 33 + '"', r'"\x1ff"', r'"\q"', r'"\ud800"', '"a\\\nb"'):
        assert sampler.word_bytes(literal) is None, literal


@needs_compiler
def test_the_sampler_holds_the_words_of_the_code_as_numbers_and_none_of_its_text(tmp_path):
    root = make_case(tmp_path / "case", WORD, function="is_enable", prelude="#include <string.h>\n", inputs=[{"name": "s", "type": "char", "string": {"max": 20}}],
                     harness="    (void)is_enable(s);\n")
    _, _, parts = cases.build_unit(cases.load(root), "fixed", root)
    assert "dawnr_word_0[] = {101, 110, 97, 98, 108, 101};" in parts["sample"] and "enable" not in parts["sample"]
    assert not [line for line in parts["sample"].splitlines() if line.lstrip().startswith("#")], "it follows GCC's output, so nothing preprocesses it"


@needs_compiler
def test_a_function_that_prints_a_line_like_the_closing_one_is_sampled_as_any_other(tmp_path):
    """sysstat's print_json_line_id prints {"UID": ...}; its text was once read as the sampler's own closing line."""
    source = 'int show(int a)\n{\n\tprintf("{\\"UID\\": %d", a);\n\treturn a;\n}\n'
    root = make_case(tmp_path / "case", source, function="show", prelude="#include <stdio.h>\n", assertions=["show.value"], harness='    __CPROVER_assert(show(a) == a, "show.value");\n')
    report = sampler.sample(root, "fixed", tmp_path / "out", count=500)
    assert report["status"] == "no_failure" and report["reached_the_end"] == 500 and '{"UID": ' in (tmp_path / "out" / "sample.stdout").read_text()


def test_a_closing_line_that_cannot_be_read_is_no_record_and_no_error():
    whole = '{"draws": 2, "reached_the_end": 2, "rejected": 0, "failed_assertions": 0}'
    assert sampler.closing_counts(["native-sample: reset_bytes 0", whole])["draws"] == 2
    for said in ([], ["native-sample: reset_bytes 0"], [whole, "native-sample: died on draw 1:"], [whole[:-9]], ['{"UID": 1000'], ['{"UID": 1000}'], [whole.replace("2", '"2"')], ["{}"]):
        assert sampler.closing_counts(said) == {}, said


@needs_compiler
def test_a_run_whose_closing_line_cannot_be_read_stopped_early(tmp_path, monkeypatch):
    root = make_case(tmp_path / "case", "int same(int a)\n{\n\treturn a;\n}\n", function="same")
    original = native_run.run
    def cut_short(*args, **kwargs):
        run = original(*args, **kwargs)
        return {**run, "stdout": run["stdout"].replace('"rejected"', '"rejec')}
    monkeypatch.setattr(native_run, "run", cut_short)
    report = sampler.sample(root, "fixed", tmp_path / "out", count=10)
    assert report["status"] == "stopped_early" and "draws" not in report


@needs_compiler
def test_draws_counts_the_draws_that_were_made_and_not_the_number_asked_for(tmp_path):
    source = "int keep(int a)\n{\n\tchar *block = malloc(65536);\n\tif (block) { block[0] = 1; }\n\treturn a;\n}\n"
    root = make_case(tmp_path / "case", source, function="keep", prelude="#include <stdlib.h>\n", assertions=["keep.ran"],
                     harness='    (void)keep(a);\n    __CPROVER_assert(1 == 1, "keep.ran");\n')
    report = sampler.sample(root, "fixed", tmp_path / "out", count=100000, memory_limit_mb=64)
    assert report["memory_stop"] is True and 0 < report["draws"] < 100000
    assert report["draws"] == report["reached_the_end"] + report["rejected"]
    whole = sampler.sample(root, "fixed", tmp_path / "whole", count=100)
    assert whole["memory_stop"] is False and whole["draws"] == whole["reached_the_end"] == 100


def test_what_contradicts_a_complete_receipt_and_what_was_only_not_sampled():
    against = sampler.against_complete
    assert "off.value" in against({"status": "failed_assertions", "failed_properties": ["off.value"]})
    assert "overflow" in against({"status": "sanitizer_report", "report": "runtime error: signed integer overflow"})
    assert "did not end" in against({"status": "timeout"})
    assert "did not end" in against({"status": "resource_limit", "jobs": {"execute": {"limit_exhausted": "cpu_time"}}})
    assert "ended before" in against({"status": "stopped_early", "exit": 0, "first_inputs": ["6: x=7"]})
    assert "status 132" in against({"status": "stopped_early", "exit": 132, "first_inputs": []})
    for report in ({"status": "no_failure"}, {"status": "not_compiled"}, {"status": "sampler_error"}, {"status": "sandbox_error"}, {"status": "output_limit"}, {"status": "reached_no_body"},
                   {"status": "nothing_reached_the_end"}, {"status": "resource_limit", "jobs": {"execute": {"limit_exhausted": "memory"}}}, {"status": "stopped_early", "exit": 0, "first_inputs": []}):
        assert against(report) is None, report


def test_a_stop_the_case_allows_is_no_contradiction():
    aborted, stopped = {"status": "sanitizer_report", "report": "ERROR: AddressSanitizer: ABRT on unknown address"}, {"status": "stopped_early", "exit": 0, "first_inputs": ["6: x=7"]}
    assert sampler.against_complete(aborted) and sampler.against_complete(aborted, ["exit"]) and sampler.against_complete(aborted, ["abort"]) is None
    assert sampler.against_complete(stopped) and sampler.against_complete(stopped, ["exit"]) is None
    assert sampler.against_complete({"status": "sanitizer_report", "report": "ERROR: AddressSanitizer: SEGV"}, ["abort"])
