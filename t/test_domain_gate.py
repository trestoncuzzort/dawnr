"""Controls for the domain gate: the assumptions a domain file and the callers support, spliced into a copy of a case and checked again."""
import json
import os
from pathlib import Path
import shutil
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import domain_file
import domain_gate as gate_module
import native_case as cases
import native_run
import native_scaffold as scaffold

CBMC = os.environ.get("CBMC", "")
real = pytest.mark.skipif(not CBMC, reason="set CBMC to run the gate with the real tool")
NATIVE_REASON = native_run.unavailable()
needs_gcc = pytest.mark.skipif(bool(NATIVE_REASON), reason=NATIVE_REASON or "native execution is ready")
pytestmark = needs_gcc  # a draft starts by preprocessing C, which runs as a confined native job

LAST = "int last(const unsigned char *buf, unsigned long n)\n{\n\treturn buf[n - 1];\n}\n"
STRING = 'int has(const char *occur, int flag)\n{\n\treturn occur[0] + flag;\n}\n'
ARGUMENTS = ["(const unsigned char *)buf", "(unsigned long)buf_len"]


def draft_last(root: Path, length: int = 4, unwind: int = 6) -> Path:
    assert "refused" not in scaffold.draft(scaffold.analyse(LAST), "last", root, "last.c", max_length=length, unwind=unwind)
    return root


def item(line: str, source: str = "domain.json", kind: str = "domain", parameter=None) -> dict:
    return {"line": line, "source": source, "kind": kind, "parameter": parameter}


def case_of(tmp_path: Path) -> dict:
    return cases.load(draft_last(tmp_path / "scan"))


def parameter(position: int, belief=None, sites=(), senders=()) -> dict:
    return {"position": position, "sites": list(sites), "counts": {}, "belief": belief, "deviant": [], "senders": list(senders), "note": ""}


def counted(**parameters) -> dict:
    return {"function": "last", "public": False, "static": False, "definition": None, "parameters": parameters, "limits": []}


def site(file: str, line: int, kind: str = "constant", held=None, caller: str = "caller") -> dict:
    return {"file": file, "line": line, "caller": caller, "kind": kind, "constraint": held, "detail": ""}


def sender(entry: str, name: str, who: str, trusted: bool, source: str = "https://example.org/spec", real_expression=None) -> dict:
    return {"entry": entry, "input": name, "sender": who, "trusted": trusted, "source": source, **({"real": real_expression} if real_expression else {})}


def domain_with(senders=(), assume=()) -> dict:
    return {**domain_file.empty_domain(), "senders": list(senders), "assume": list(assume)}


# harness_arguments

def test_arguments_of_a_scaffold_call():
    assert gate_module.harness_arguments("    (void)f((const unsigned char *)buf, (unsigned long)buf_len);\n", "f") == ["(const unsigned char *)buf", "(unsigned long)buf_len"]


def test_arguments_of_a_hand_written_call():
    assert gate_module.harness_arguments("    r = coap_opt_parse(opt, room, &parsed);\n", "coap_opt_parse") == ["opt", "room", "&parsed"]


def test_arguments_come_from_the_last_call_and_ignore_commas_in_literals_and_nested_calls():
    harness = '    f(1, 2);\n    /* f(9, 9) */\n    r = f(g(a, b), "x,y", \'(\', arr[1], (c, d));\n'
    assert gate_module.harness_arguments(harness, "f") == ["g(a, b)", '"x,y"', "'('", "arr[1]", "(c, d)"]


def test_no_arguments_when_there_is_no_call_or_it_has_none():
    assert gate_module.harness_arguments("    (void)g(1);\n", "f") == []
    assert gate_module.harness_arguments("    f();\n", "f") == []
    assert gate_module.harness_arguments("    f(1, 2;\n", "f") == []


def test_a_member_or_longer_name_is_not_the_call():
    assert gate_module.harness_arguments("    s.f(1);\n    p->f(2);\n    xf(3);\n", "f") == []


# render

INPUTS = [{"name": "occur", "type": "char", "string": {"max": 4}}, {"name": "buf", "type": "unsigned char", "array": {"max": 4}}]


def test_a_comparison_wraps_the_argument():
    assert gate_module.render({"op": "==", "value": 16, "parameter": "n"}, "(unsigned long)buf_len", INPUTS) == "((unsigned long)buf_len) == 16"
    assert gate_module.render({"op": ">=", "value": 1, "parameter": "n"}, "n", INPUTS) == "(n) >= 1"


def test_a_string_becomes_its_length_and_characters():
    held = {"op": "string", "value": "~1", "parameter": "occur"}
    assert gate_module.render(held, "(const char *)occur", INPUTS) == "(occur_len == 2 && occur[0] == 126 && occur[1] == 49)"
    assert gate_module.render({"op": "string", "value": "", "parameter": "occur"}, "occur", INPUTS) == "(occur_len == 0)"
    assert gate_module.render({"op": "string", "value": "a\\n", "parameter": "occur"}, "(char *)occur", INPUTS) == "(occur_len == 2 && occur[0] == 97 && occur[1] == 10)"


def test_a_string_over_anything_but_the_input_itself_is_not_written():
    held = {"op": "string", "value": "~1", "parameter": "occur"}
    assert gate_module.render(held, "occur + 1", INPUTS) is None
    assert gate_module.render(held, "(const char *)buf", INPUTS) is None
    assert gate_module.render({"op": "string", "value": "toolong", "parameter": "occur"}, "occur", INPUTS) is None
    assert gate_module.render({"op": "string", "value": "\\x41", "parameter": "occur"}, "occur", INPUTS) is None


def test_a_real_expression_names_the_argument_for_the_whole_word_only():
    assert gate_module.render({"op": "real", "value": "m < 512", "parameter": "m"}, "(int)x", INPUTS) == "((int)x) < 512"
    assert gate_module.render({"op": "real", "value": "m < max_m && s.m > 0 && p->m", "parameter": "m"}, "x", INPUTS) == "(x) < max_m && s.m > 0 && p->m"


def test_a_value_another_function_computed_is_not_written():
    assert gate_module.render({"op": "from_call", "value": "g", "parameter": "n"}, "n", INPUTS) is None
    assert gate_module.render({"op": "weird", "value": 1, "parameter": "n"}, "n", INPUTS) is None


# assumptions_for

def test_domain_assume_lines_come_out_with_kind_domain(tmp_path):
    domain = domain_with(assume=[{"function": "last", "line": "buf_len >= 1", "why": "callers check", "source": "src/a.c:10"},
                                 {"function": "other", "line": "x == 1", "why": "w", "source": "src/b.c:1"}])
    assert gate_module.assumptions_for(case_of(tmp_path), "last", counted(), domain) == [item("buf_len >= 1", "src/a.c:10", "domain", None)]


def test_a_callers_belief_is_one_or_line_that_names_every_site(tmp_path):
    belief = [{"op": "==", "value": 16, "parameter": "n"}, {"op": "==", "value": 20, "parameter": "n"}]
    sites = [site("a.c", 10), site("b.c", 20), site("a.c", 10)]
    found = gate_module.assumptions_for(case_of(tmp_path), "last", counted(n=parameter(1, belief, sites)), domain_with())
    assert found == [item("((unsigned long)buf_len) == 16 || ((unsigned long)buf_len) == 20", "a.c:10, b.c:20", "callers", "n")]


def test_a_belief_that_cannot_be_written_gives_no_line(tmp_path):
    belief = [{"op": "==", "value": 16, "parameter": "buf"}, {"op": "string", "value": "x", "parameter": "buf"}]
    assert gate_module.assumptions_for(case_of(tmp_path), "last", counted(buf=parameter(0, belief, [site("a.c", 1)])), domain_with()) == []


@pytest.mark.parametrize("who, trusted", [("person", True), ("config_file", True), ("device_file", False), ("network", False), ("program", False)])
def test_a_sender_whose_every_value_is_real_gets_no_callers_or_real_line(tmp_path, who, trusted):
    belief = [{"op": "==", "value": 16, "parameter": "n"}]
    entry = sender("last", "n", who, trusted, real_expression=None)
    info = parameter(1, belief, [site("a.c", 10)], [entry])
    domain = domain_with([entry], assume=[{"function": "last", "line": "buf_len >= 1", "why": "w", "source": "s"}])
    found = gate_module.assumptions_for(case_of(tmp_path), "last", counted(n=info), domain)
    assert [row["kind"] for row in found] == ["domain"]


def test_a_sender_one_level_up_that_is_real_blocks_the_callers_line(tmp_path):
    belief = [{"op": "==", "value": 16, "parameter": "n"}]
    above = sender("caller", "m", "person", True)
    info = parameter(1, belief, [site("a.c", 10)], [above])
    assert gate_module.assumptions_for(case_of(tmp_path), "last", counted(n=info), domain_with([above])) == []


def test_a_trusted_sender_with_a_real_expression_gives_a_real_line(tmp_path):
    entry = sender("last", "n", "program", True, "https://example.org/spec#n", "n < 512")
    found = gate_module.assumptions_for(case_of(tmp_path), "last", counted(n=parameter(1, None, [], [entry])), domain_with([entry]))
    assert found == [item("((unsigned long)buf_len) < 512", "https://example.org/spec#n", "real", "n")]


def test_every_site_passing_a_trusted_real_one_level_up_gives_one_or_line(tmp_path):
    first = sender("alpha", "m", "program", True, "https://example.org/a", "m < 512")
    second = sender("beta", "k", "program", True, "https://example.org/b", "k <= 100")
    sites = [site("a.c", 10, "passthrough", {"op": "real", "value": "m < 512", "parameter": "m"}, "alpha"),
             site("b.c", 20, "passthrough", {"op": "real", "value": "k <= 100", "parameter": "k"}, "beta"),
             site("c.c", 30, "passthrough", {"op": "real", "value": "m < 512", "parameter": "m"}, "alpha")]
    info = parameter(1, None, sites, [first, second])
    found = gate_module.assumptions_for(case_of(tmp_path), "last", counted(n=info), domain_with([first, second]))
    assert found == [item("(((unsigned long)buf_len) < 512) || (((unsigned long)buf_len) <= 100)",
                          "a.c:10 (https://example.org/a); b.c:20 (https://example.org/b); c.c:30 (https://example.org/a)", "real", "n")]


def test_a_constant_site_next_to_a_trusted_real_one_gives_neither_line(tmp_path):
    first = sender("alpha", "m", "program", True, "https://example.org/a", "m < 512")
    sites = [site("a.c", 10, "passthrough", {"op": "real", "value": "m < 512", "parameter": "m"}, "alpha"), site("b.c", 20, "constant", {"op": "==", "value": 7, "parameter": ""})]
    info = parameter(1, None, sites, [first])
    assert gate_module.assumptions_for(case_of(tmp_path), "last", counted(n=info), domain_with([first])) == []


def test_a_parameter_the_harness_does_not_pass_is_skipped(tmp_path):
    belief = [{"op": "==", "value": 16, "parameter": "n"}]
    assert gate_module.assumptions_for(case_of(tmp_path), "last", counted(n=parameter(5, belief, [site("a.c", 1)])), domain_with()) == []


# splice

def test_splice_puts_the_lines_first_and_counts_them(tmp_path):
    case = case_of(tmp_path)
    lines = [item("buf_len >= 1", "src/a.c:10"), item("buf_len <= 3", "b.c:2", "callers", "n")]
    spliced = gate_module.splice(case, lines)
    assert spliced["harness"] == "    __CPROVER_assume(buf_len >= 1);\n    __CPROVER_assume(buf_len <= 3);\n" + case["harness"]
    assert spliced["assumptions"] == case["assumptions"] + 2
    assert spliced["input_domain"].startswith(case["input_domain"])
    assert spliced["input_domain"].endswith("; assumed: buf_len >= 1 (src/a.c:10); assumed: buf_len <= 3 (b.c:2)")
    assert "__CPROVER_assume(" not in "".join(spliced["input_domain"].split("; assumed:"))
    assert case["harness"].count("__CPROVER_assume(") == case["assumptions"], "the scan's own case is not changed"


def test_the_engine_loads_a_spliced_case_and_no_comment_holds_the_text(tmp_path):
    case = case_of(tmp_path)
    root = tmp_path / "copy"
    shutil.copytree(tmp_path / "scan", root)
    (root / "case.json").write_text(json.dumps(gate_module.splice(case, [item("buf_len >= 1")]), indent=1) + "\n", encoding="utf-8")
    loaded = cases.load(root)
    assert loaded["assumptions"] == case["assumptions"] + 1
    assert "/*" not in loaded["harness"] and "//" not in loaded["harness"]


# required_length

def test_required_length_reads_the_length_an_assumption_needs(tmp_path):
    inputs = case_of(tmp_path)["inputs"]
    need = gate_module.required_length
    assert need([item("((unsigned long)buf_len) == 9")], inputs) == 9
    assert need([item("buf_len >= 1")], inputs) == 1
    assert need([item("buf_len > 9")], inputs) == 10
    assert need([item("20 == buf_len")], inputs) == 20
    assert need([item("buf_len == 16 || buf_len == 20")], inputs) == 20
    assert need([item("buf_len <= 40"), item("buf_len < 50")], inputs) == 0
    assert need([item("buf[7] == 1")], inputs) == 8
    assert need([item("other_len == 9"), item("xbuf_len == 9")], inputs) == 0
    assert need([item("buf_len == 0x10")], inputs) == 16


# the outcomes, with a fake engine

def fake_check(original="complete", control="vacuous", calls=None):
    def check(root, variant, out, **options):
        if calls is not None:
            calls.append((variant, Path(root), options))
        verdict = original if variant == "original" else control
        if isinstance(verdict, Exception):
            raise verdict
        return {"verdict": verdict, "reason": f"the {variant} said {verdict}"}
    return check


def fake_sample(status="no_failure", draws=20000, rejected=0, report=None, calls=None):
    def sample(root, variant, out, **options):
        if calls is not None:
            calls.append((variant, Path(root), options))
        found = {"status": status, "report": report}
        if draws is not None:
            found.update(draws=draws, rejected=rejected)
        return found
    return sample


def run(tmp_path, assumptions=None, check=None, sample=None, **options):
    scan = draft_last(tmp_path / "scan")
    lines = [item("buf_len >= 1", "src/a.c:10")] if assumptions is None else assumptions
    return gate_module.gate(scan, "last", lines, tmp_path / "out", check=check or fake_check(), sample=sample or fake_sample(), **options)


def test_nothing_to_assume_never_calls_the_engine(tmp_path):
    calls = []
    result = run(tmp_path, [], fake_check(calls=calls), fake_sample(calls=calls))
    assert result["outcome"] == "no_assumption" and calls == []
    assert result["case"] == str(tmp_path / "scan") and result["receipt"] is None and result["sample"] is None
    assert not (tmp_path / "out").exists()


def test_held_by_domain_needs_complete_and_a_vacuous_control(tmp_path):
    calls = []
    result = run(tmp_path, check=fake_check(calls=calls))
    assert result["outcome"] == "held_by_domain"
    assert result["receipt"] == {"verdict": "complete", "reason": "the original said complete"} and result["vacuous_control"] == "vacuous"
    assert result["sample"] == {"status": "no_failure", "accepted": 20000, "report": None}
    assert "buf_len >= 1 (src/a.c:10)" in result["note"] and "too few draws" not in result["note"]
    assert [call[0] for call in calls] == ["original", "vacuous"]
    assert calls[0][1] == tmp_path / "out" / "case" == Path(result["case"]) and calls[0][1] != tmp_path / "scan"
    assert calls[0][2]["solver"] == "cadical" and calls[0][2]["timeout"] == 60.0 and calls[0][2]["memory_limit_mb"] == 2048
    case = cases.load(Path(result["case"]))
    assert case["harness"].startswith("    __CPROVER_assume(buf_len >= 1);\n")
    assert "assumed" not in cases.load(tmp_path / "scan").get("input_domain", "")


def test_the_scans_own_case_is_never_changed(tmp_path):
    scan = draft_last(tmp_path / "scan")
    before = {path.name: path.read_bytes() for path in scan.iterdir()}
    gate_module.gate(scan, "last", [item("buf_len >= 1")], tmp_path / "out", check=fake_check(), sample=fake_sample())
    assert {path.name: path.read_bytes() for path in scan.iterdir()} == before


def test_a_control_that_is_not_vacuous_is_never_held(tmp_path):
    result = run(tmp_path, check=fake_check(control="complete"))
    assert result["outcome"] == "unknown_at_bound" and result["vacuous_control"] == "complete" and result["sample"] is None


def test_a_counterexample_survives(tmp_path):
    calls = []
    result = run(tmp_path, check=fake_check("counterexample", calls=calls))
    assert result["outcome"] == "survives" and result["receipt"]["verdict"] == "counterexample"
    assert [call[0] for call in calls] == ["original"]


def test_a_vacuous_original_is_a_domain_error(tmp_path):
    result = run(tmp_path, check=fake_check("vacuous"))
    assert result["outcome"] == "vacuous_domain" and "buf_len >= 1" in result["note"]


@pytest.mark.parametrize("verdict", ["incomplete", "timeout", "out_of_memory"])
def test_an_undecided_engine_is_unknown_at_the_bound(tmp_path, verdict):
    result = run(tmp_path, check=fake_check(verdict))
    assert result["outcome"] == "unknown_at_bound" and result["receipt"]["verdict"] == verdict and result["sample"] is None


def test_a_tool_that_did_not_run_is_a_gate_error(tmp_path):
    assert run(tmp_path, check=fake_check("absent"))["outcome"] == "gate_error"


def test_an_engine_error_is_a_gate_error_with_its_message(tmp_path):
    result = run(tmp_path, check=fake_check(ValueError("the pinned file is not the one named")))
    assert result["outcome"] == "gate_error" and "the pinned file is not the one named" in result["note"]


def test_a_sanitizer_report_in_an_accepted_draw_survives_and_notes_the_disagreement(tmp_path):
    result = run(tmp_path, sample=fake_sample("sanitizer_report", draws=1000, rejected=990, report="heap-buffer-overflow"))
    assert result["outcome"] == "survives" and "disagree" in result["note"] and result["sample"]["accepted"] == 10
    assert result["sample"]["report"] == "heap-buffer-overflow"


def test_a_sanitizer_report_without_counts_ended_a_draw_that_met_the_assumptions(tmp_path):
    result = run(tmp_path, sample=fake_sample("sanitizer_report", draws=None, report="heap-buffer-overflow"))
    assert result["outcome"] == "survives" and result["sample"]["accepted"] == 1


def test_a_sanitizer_report_with_no_accepted_draw_does_not_decide(tmp_path):
    result = run(tmp_path, sample=fake_sample("sanitizer_report", draws=50, rejected=50, report="x"))
    assert result["outcome"] == "held_by_domain" and result["sample"]["accepted"] == 0 and "too few draws" in result["note"]


def test_few_accepted_draws_are_reported_and_still_held(tmp_path):
    result = run(tmp_path, sample=fake_sample(draws=20000, rejected=19901))
    assert result["outcome"] == "held_by_domain" and result["sample"]["accepted"] == 99 and "too few draws" in result["note"]
    assert "too few draws" not in run(tmp_path / "again", sample=fake_sample(draws=20000, rejected=19900))["note"]


def test_the_sampler_gets_the_count_and_the_copy(tmp_path):
    calls = []
    run(tmp_path, sample=fake_sample(calls=calls), sample_count=500, compiler="cc")
    assert calls[0][0] == "original" and calls[0][1] == tmp_path / "out" / "case"
    assert calls[0][2]["count"] == 500 and calls[0][2]["compiler"] == "cc"


def redrafted(calls):
    def redraft(length, unwind, root):
        calls.append((length, unwind, root))
        return draft_last(root, length, unwind)
    return redraft


def test_arrays_longer_than_a_redraft_may_go_are_unknown_at_the_bound(tmp_path):
    calls = []
    result = run(tmp_path, [item("buf_len == 80")], check=fake_check(calls=calls), redraft=redrafted(calls))
    assert result["outcome"] == "unknown_at_bound" and "64" in result["note"] and calls == []


def test_arrays_longer_than_the_draft_with_no_redraft_are_unknown_at_the_bound(tmp_path):
    calls = []
    result = run(tmp_path, [item("buf_len == 9")], check=fake_check(calls=calls))
    assert result["outcome"] == "unknown_at_bound" and "draft again" in result["note"] and calls == []


def test_a_redraft_covers_the_length_and_unwind_the_assumption_needs(tmp_path):
    calls = []
    result = run(tmp_path, [item("buf_len == 9")], check=fake_check(), redraft=redrafted(calls))
    assert result["outcome"] == "held_by_domain"
    assert calls == [(9, 11, tmp_path / "out" / "redraft")]
    case = cases.load(Path(result["case"]))
    assert case["inputs"][0]["array"]["max"] == 9 and case["unwind"] == 11 and Path(result["case"]) == tmp_path / "out" / "case"
    assert case["harness"].startswith("    __CPROVER_assume(buf_len == 9);\n")


def test_a_redraft_never_lowers_the_unwind_of_the_case(tmp_path):
    calls = []
    scan = draft_last(tmp_path / "scan", 4, 30)
    gate_module.gate(scan, "last", [item("buf_len == 9")], tmp_path / "out", check=fake_check(), sample=fake_sample(), redraft=redrafted(calls))
    assert calls[0][:2] == (9, 30)


def test_a_redraft_that_still_draws_short_arrays_is_unknown(tmp_path):
    result = run(tmp_path, [item("buf_len == 9")], redraft=lambda length, unwind, root: draft_last(root, 4, unwind))
    assert result["outcome"] == "unknown_at_bound" and "still draws shorter" in result["note"]


def test_a_failing_redraft_is_a_gate_error(tmp_path):
    def broken(length, unwind, root):
        raise ValueError("the draft was refused")
    result = run(tmp_path, [item("buf_len == 9")], redraft=broken)
    assert result["outcome"] == "gate_error" and "the draft was refused" in result["note"]


# lines the gate refuses

@pytest.mark.parametrize("line, why", [
    ("buf_len >= 1\n&& buf_len <= 3", "newline"),
    ("buf_len >= 1 // callers check", "comment"),
    ("buf_len >= 1 /* callers check */", "comment"),
    ("buf_len = 5", "assignment"),
    ("(buf_len += 1) > 0", "assignment"),
    ("(buf_len <<= 1) > 0", "assignment"),
    ("(buf_len >>= 1) > 0", "assignment"),
    ("(buf_len %= 3) > 0", "assignment"),
    ("buf_len++ > 0", "increment"),
    ("--buf_len > 0", "increment"),
    ("buf_len >= 1; abort()", "';'"),
    ("buf_len >= 1) || (1", "parentheses"),
    ("__CPROVER_assume(1)", "__CPROVER"),
    ("", "empty"),
])
def test_a_line_that_is_not_one_plain_condition_is_refused_before_anything_runs(tmp_path, line, why):
    calls = []
    result = run(tmp_path, [item("buf_len >= 1"), item(line)], check=fake_check(calls=calls), sample=fake_sample(calls=calls))
    assert result["outcome"] == "gate_error" and why in result["note"] and calls == []
    assert result["case"] == str(tmp_path / "scan") and not (tmp_path / "out").exists()


@pytest.mark.parametrize("line", ["buf_len == 1 && buf_len != 2", "buf_len >= 1 && buf_len <= 3", "(buf_len <= 3) == (buf_len >= 1)", "occur[0] == '='"])
def test_a_plain_condition_is_not_refused(line):
    assert gate_module.refusal(line) is None


# the real engine

@pytest.fixture
def last_case(tmp_path):
    return draft_last(tmp_path / "scan")


def real_gate(tmp_path, scan, line, **options):
    return gate_module.gate(scan, "last", [item(line, "test")], tmp_path / "out", cbmc=CBMC, **options)


@real
@needs_gcc
def test_a_length_of_at_least_one_holds_the_function_safe(tmp_path, last_case):
    result = real_gate(tmp_path, last_case, "buf_len >= 1")
    assert result["outcome"] == "held_by_domain", result
    assert result["receipt"]["verdict"] == "complete" and result["vacuous_control"] == "vacuous" and result["sample"]["accepted"] >= 100


@real
@needs_gcc
def test_a_length_of_at_most_four_does_not_hold_it(tmp_path, last_case):
    result = real_gate(tmp_path, last_case, "buf_len <= 4")
    assert result["outcome"] == "survives", result
    assert result["receipt"]["verdict"] == "counterexample"


@real
@needs_gcc
def test_contradictory_lengths_are_a_domain_error(tmp_path, last_case):
    result = real_gate(tmp_path, last_case, "buf_len == 2 && buf_len == 3")
    assert result["outcome"] == "vacuous_domain", result


@real
@needs_gcc
def test_a_length_of_nine_is_drafted_again_and_held(tmp_path, last_case):
    unit = scaffold.analyse(LAST)

    def redraft(length, unwind, root):
        assert "refused" not in scaffold.draft(unit, "last", root, "last.c", max_length=length, unwind=unwind)
        return root

    result = real_gate(tmp_path, last_case, "buf_len == 9", redraft=redraft)
    assert result["outcome"] == "held_by_domain", result
    assert cases.load(Path(result["case"]))["inputs"][0]["array"]["max"] == 9


# fix round 1: a lower bound draws a window of the original width, and a length the gate cannot read is never held

def test_a_lower_bound_redrafts_a_window_as_wide_as_the_original_draw(tmp_path):
    calls = []
    result = run(tmp_path, [item("buf_len >= 9")], redraft=redrafted(calls))
    assert calls == [(13, 15, tmp_path / "out" / "redraft")]
    assert result["outcome"] == "held_by_domain" and "buf: lengths 9 to 13 explored" in result["note"]


def test_a_strict_lower_bound_starts_one_higher(tmp_path):
    calls = []
    result = run(tmp_path, [item("buf_len > 9")], redraft=redrafted(calls))
    assert calls[0][0] == 14 and "buf: lengths 10 to 14 explored" in result["note"]


def test_a_window_never_goes_past_64_and_a_lower_bound_over_64_is_unknown(tmp_path):
    calls = []
    assert run(tmp_path, [item("buf_len >= 62")], redraft=redrafted(calls))["outcome"] == "held_by_domain"
    assert calls[0][0] == 64
    result = run(tmp_path / "over", [item("buf_len >= 65")], redraft=redrafted(calls))
    assert result["outcome"] == "unknown_at_bound" and "64" in result["note"] and len(calls) == 1


def test_an_upper_bound_beside_the_lower_one_ends_the_window(tmp_path):
    calls = []
    result = run(tmp_path, [item("buf_len >= 9 && buf_len <= 11")], redraft=redrafted(calls))
    assert calls[0][0] == 11 and "buf: lengths 9 to 11 explored" in result["note"]


def test_exact_lengths_redraft_at_the_largest_and_say_which(tmp_path):
    calls = []
    result = run(tmp_path, [item("buf_len == 16 || buf_len == 20")], redraft=redrafted(calls))
    assert calls[0][0] == 20 and "buf: lengths 16, 20 explored" in result["note"]
    assert "buf: length 9 explored" in run(tmp_path / "one", [item("buf_len == 9")], redraft=redrafted([]))["note"]


@pytest.mark.parametrize("line", ["(buf_len & 3) == 0", "buf_len % 16 == 0 || buf_len == 2", "(buf_len + 1) == 16 || buf_len == 2", "buf_len == 16 + 1",
                                  "buf_len << 1 == 8", "foo(buf_len) == 3", "buf[buf_len - 1] == 0", "2 * 8 == buf_len"])
def test_a_length_in_a_form_the_gate_cannot_read_is_never_held(tmp_path, line):
    calls = []
    result = run(tmp_path, [item(line)], check=fake_check(calls=calls), sample=fake_sample(calls=calls), redraft=redrafted(calls))
    assert result["outcome"] == "unknown_at_bound" and line in result["note"] and calls == []


@pytest.mark.parametrize("line", ["buf_len != 0", "((unsigned long)buf_len) < 512", "buf_len <= 3", "0 != buf_len", "512 > buf_len && buf_len >= 1", "buf[0] == 1 && buf[2] == 3"])
def test_the_six_comparisons_and_a_literal_index_are_read(tmp_path, line):
    result = run(tmp_path, [item(line)])
    assert result["outcome"] == "held_by_domain", result


def test_a_lower_bound_that_the_draft_already_covers_is_not_redrafted(tmp_path):
    calls = []
    assert run(tmp_path, [item("buf_len >= 3")], redraft=redrafted(calls))["outcome"] == "held_by_domain" and calls == []


LAST9 = "int last9(const unsigned char *buf, unsigned long n)\n{\n\treturn n == 11 ? buf[n] : 0;\n}\n"


@real
@needs_gcc
def test_a_bug_inside_the_window_of_a_lower_bound_survives(tmp_path):
    unit = scaffold.analyse(LAST9)

    def draft_last9(length, unwind, root):
        assert "refused" not in scaffold.draft(unit, "last9", root, "last9.c", max_length=length, unwind=unwind)
        return root

    scan = draft_last9(4, 6, tmp_path / "scan")
    result = gate_module.gate(scan, "last9", [item("buf_len >= 9", "test")], tmp_path / "out", cbmc=CBMC, redraft=draft_last9)
    assert result["outcome"] == "survives", result
    assert result["receipt"]["verdict"] == "counterexample"
    assert cases.load(Path(result["case"]))["inputs"][0]["array"]["max"] == 13


# fix round 2: an upper bound inside an OR or a conditional does not cut the window, and exact lengths beside a lower bound are named

@pytest.mark.parametrize("line", ["buf_len <= 5 || buf_len >= 9", "x ? buf_len >= 9 : buf_len <= 2", "buf_len >= 9 && (buf_len <= 11 || flag)"])
def test_an_upper_bound_inside_an_or_or_a_conditional_does_not_cut_the_window(tmp_path, line):
    calls = []
    result = run(tmp_path, [item(line)], redraft=redrafted(calls))
    assert calls[0][0] == 13 and "buf: lengths 9 to 13 explored" in result["note"]


def test_exact_lengths_beside_a_lower_bound_are_named_and_the_bound_gets_its_window(tmp_path):
    calls = []
    result = run(tmp_path, [item("buf_len == 16 || buf_len >= 20")], redraft=redrafted(calls))
    assert calls[0][0] == 24 and "buf: 16, and 20 to 24 explored" in result["note"]


def test_an_upper_bound_in_a_pure_conjunction_still_cuts_the_window(tmp_path):
    calls = []
    result = run(tmp_path, [item("buf_len >= 9 && buf_len <= 11")], redraft=redrafted(calls))
    assert calls[0][0] == 11 and "buf: lengths 9 to 11 explored" in result["note"]
    assert run(tmp_path / "two", [item("buf_len >= 9"), item("buf_len <= 11")], redraft=redrafted(calls))["note"].count("9 to 11 explored") == 1


def test_an_exact_length_inside_the_window_is_not_listed_twice(tmp_path):
    result = run(tmp_path, [item("buf_len == 10 || buf_len >= 9")], redraft=redrafted([]))
    assert "buf: lengths 9 to 14 explored" in result["note"]


@pytest.mark.parametrize("drawn", [fake_sample("timeout", draws=None), fake_sample("resource_limit", draws=None), fake_sample("no_failure")])
def test_a_native_run_that_does_not_end_holds_nothing(tmp_path, drawn):
    def sample(*args, **options):
        found = drawn(*args, **options)
        return {**found, "jobs": {"execute": {"limit_exhausted": "cpu_time"}}}
    result = run(tmp_path, sample=sample)
    if result["sample"]["status"] == "no_failure":
        assert result["outcome"] == "held_by_domain"
    else:
        assert result["outcome"] == "unknown_at_bound" and "disagree" in result["note"] and result["receipt"]["verdict"] == "complete"
