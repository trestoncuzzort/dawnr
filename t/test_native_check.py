"""Negative controls for the native CBMC receipt gate; optional real-tool pilot."""
import json
import os
from pathlib import Path
import shutil
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import native_check as native

NATIVE_REASON = native.native_run.unavailable()
needs_native = pytest.mark.skipif(bool(NATIVE_REASON), reason=NATIVE_REASON or "native execution is ready")


def completed(data, code=0):
    return {"state": "finished", "exit": code, "stdout": json.dumps(data), "stderr": "", "seconds": 0.0}


def sample(loops=0):
    scope = {"expected_assertions": ["native.range"], "expected_assumptions": 1, "expected_loops": loops}
    inventory = completed([{"properties": [{"name": "harness.assertion.1", "description": "native.range"}]}])
    coverage = completed([{"goals": [
        {"goal": "harness.coverage.1", "description": "assert(false) before assume(count == 72)",
         "sourceLocation": {"function": "harness", "line": "5"}, "status": "satisfied"},
        {"goal": "harness.coverage.2", "description": "assert(false) after assume(count == 72)",
         "sourceLocation": {"function": "harness", "line": "5"}, "status": "satisfied"}],
        "totalGoals": 2, "goalsCovered": 2}])
    results = [{"property": "harness.assertion.1", "description": "native.range", "status": "SUCCESS"}]
    if loops:
        results += [{"property": "count_to.unwind.0", "description": "unwinding assertion loop 0", "status": "SUCCESS"}]
    checking = completed([{"result": results}, {"cProverStatus": "success"}])
    return inventory, coverage, checking, scope


def edit(run, change):
    payload = json.loads(run["stdout"])
    change(payload)
    run["stdout"] = json.dumps(payload)


def test_success_requires_property_inventory_coverage_and_terminal_agreement():
    assert native.interpret(*sample())["verdict"] == "complete"
    assert native.interpret(*sample(1))["verdict"] == "complete"


@pytest.mark.parametrize("failure", ["empty", "truncated", "no_results", "missing_property", "duplicate_property", "no_terminal",
                                       "duplicate_terminal", "wrong_terminal", "bad_exit", "no_assertion", "error_message",
                                       "missing_coverage", "duplicate_coverage", "coverage_total", "coverage_pair", "unknown_status", "malformed_trace", "malformed_location"])
def test_incomplete_or_inconsistent_output_never_counts_as_complete(failure):
    inventory, coverage, checking, scope = sample()
    if failure == "empty": checking["stdout"] = "[]"
    elif failure == "truncated": checking["stdout"] = checking["stdout"][:-1]
    elif failure == "no_results": edit(checking, lambda d: d.pop(0))
    elif failure == "missing_property": edit(inventory, lambda d: d[0]["properties"].append({"name": "wrap_bin.overflow.1"}))
    elif failure == "duplicate_property": edit(checking, lambda d: d[0]["result"].append(dict(d[0]["result"][0])))
    elif failure == "no_terminal": edit(checking, lambda d: d.pop())
    elif failure == "duplicate_terminal": edit(checking, lambda d: d.append({"cProverStatus": "success"}))
    elif failure == "wrong_terminal": edit(checking, lambda d: d[-1].update(cProverStatus="failure"))
    elif failure == "bad_exit": checking["exit"] = 10
    elif failure == "no_assertion": scope["expected_assertions"] = ["absent assertion"]
    elif failure == "error_message": edit(checking, lambda d: d.append({"messageType": "ERROR", "messageText": "parse failed"}))
    elif failure == "missing_coverage": edit(coverage, lambda d: d[0]["goals"].pop())
    elif failure == "duplicate_coverage": edit(coverage, lambda d: d[0]["goals"].__setitem__(1, d[0]["goals"][0]))
    elif failure == "coverage_total": edit(coverage, lambda d: d[0].update(goalsCovered=0))
    elif failure == "coverage_pair": edit(coverage, lambda d: d[0]["goals"][1].update(description="assert(false) before assume(count == 72)"))
    elif failure == "unknown_status": edit(checking, lambda d: d[0]["result"][0].update(status="looks-good"))
    elif failure == "malformed_location": edit(checking, lambda d: d[0]["result"][0].update(sourceLocation=None))
    elif failure == "malformed_trace":
        edit(checking, lambda d: d[0]["result"][0].update(status="FAILURE", trace=["not a trace step"]))
        edit(checking, lambda d: d[-1].update(cProverStatus="failure"))
        checking["exit"] = 10
    assert native.interpret(inventory, coverage, checking, scope)["verdict"] == "tool_error"


@pytest.mark.parametrize("state", ["absent", "timeout", "tool_error"])
def test_failed_stage_is_a_nonresult(state):
    args = list(sample())
    args[1]["state"] = state
    assert native.interpret(*args)["verdict"] == state


def test_unsatisfiable_assumptions_do_not_become_property_success():
    inventory, coverage, checking, scope = sample()
    edit(coverage, lambda d: d[0]["goals"][1].update(status="failed"))
    edit(coverage, lambda d: d[0].update(goalsCovered=1))
    assert native.interpret(inventory, coverage, checking, scope)["verdict"] == "vacuous"


def test_unwinding_failure_or_missing_unwinding_is_not_a_proof():
    inventory, coverage, checking, scope = sample(1)
    edit(checking, lambda d: d[0]["result"][-1].update(status="FAILURE"))
    edit(checking, lambda d: d[-1].update(cProverStatus="failure"))
    checking["exit"] = 10
    assert native.interpret(inventory, coverage, checking, scope)["verdict"] == "incomplete"
    inventory, coverage, checking, scope = sample()
    scope["expected_loops"] = 1
    assert native.interpret(inventory, coverage, checking, scope)["verdict"] == "tool_error"


def test_counterexample_requires_a_property_specific_trace():
    inventory, coverage, checking, scope = sample()
    edit(checking, lambda d: d[0]["result"][0].update(status="FAILURE"))
    edit(checking, lambda d: d[-1].update(cProverStatus="failure"))
    checking["exit"] = 10
    assert native.interpret(inventory, coverage, checking, scope)["verdict"] == "tool_error"
    edit(checking, lambda d: d[0]["result"][0].update(trace=[{"stepType": "failure", "property": "harness.assertion.1"}]))
    assert native.interpret(inventory, coverage, checking, scope)["verdict"] == "counterexample"


def test_no_source_byte_can_change_under_the_pinned_identity(tmp_path):
    for case in ("original", "fixed"):
        definition, identity = native.extract(case)
        assert native.digest(definition) == identity["definition_sha256"]
        (tmp_path / (case + ".cpp")).write_bytes((native.FIXTURES / (case + ".cpp")).read_bytes() + b"\n")
        with pytest.raises(ValueError, match="source mismatch"):
            native.extract(case, tmp_path)


def test_mutation_and_harness_assumptions_have_distinct_identities():
    generated = {case: native.build_case(case) for case in native.CASES}
    assert generated["fixed"][1]["source"]["revision"] == native.SOURCES["fixed"][0]
    assert generated["mutant"][2] == generated["original"][2]
    assert generated["mutant"][1]["source"]["mutation"]["replacement"]["revision"] == native.SOURCES["original"][0]
    assert generated["fixed"][1]["unit_sha256"] != generated["vacuous"][1]["unit_sha256"]
    assert generated["fixed"][1]["executed_definition_sha256"] != generated["mutant"][1]["executed_definition_sha256"]
    assert all(scope["unit_sha256"] == native.digest(unit) for unit, scope, _ in generated.values())


@needs_native
def test_missing_tool_writes_explicit_nonresult_and_retains_harness(tmp_path):
    result = native.check("fixed", tmp_path / "run", cbmc="/no-such-cbmc-for-this-test")
    assert result["verdict"] == "absent"
    assert (tmp_path / "run" / "unit.c").is_file()
    assert json.loads((tmp_path / "run" / "receipt.json").read_text())["verdict"] == "absent"


def test_timeout_cannot_return_a_successful_exit(tmp_path):
    result = native.run_process([sys.executable, "-c", "import time; time.sleep(10)"], tmp_path, 0.02)
    assert result["state"] == "timeout" and result["exit"] != 0


def test_public_locations_omit_working_directory():
    raw = {"sourceLocation": {"file": "unit.c", "workingDirectory": "private-machine-path"}, "nested": [{"workingDirectory": "private"}]}
    assert "private" not in json.dumps(native.clean(raw))


CBMC = os.environ.get("CBMC", "")


@pytest.mark.skipif(not CBMC or bool(NATIVE_REASON), reason=NATIVE_REASON or "set CBMC to run the native pilot")
@pytest.mark.parametrize("case,unwind,verdict", [("original", 4, "counterexample"), ("fixed", 4, "complete"),
                                               ("mutant", 4, "counterexample"), ("vacuous", 4, "vacuous"),
                                               ("loop", 1, "incomplete"), ("loop", 4, "complete")])
def test_real_cbmc_pilot(case, unwind, verdict, tmp_path):
    result = native.check(case, tmp_path / "run", cbmc=CBMC, unwind=unwind)
    assert result["verdict"] == verdict, result
    assert all(stage["state"] == "finished" for stage in result["stages"].values())
    if case in ("original", "mutant") and shutil.which("gcc"):
        statuses = {witness["status"] for witness in result["native_replay"]["witnesses"]}
        assert {"range_counterexample", "undefined_behavior"} <= statuses


def fail_with(checking, result):
    """Add a failed property and make the terminal status and the exit code agree with it."""
    edit(checking, lambda d: d[0]["result"].append(result))
    edit(checking, lambda d: d[-1].update(cProverStatus="failure"))
    checking["exit"] = 10


def traced(name, description=""):
    return {"property": name, "description": description, "status": "FAILURE", "trace": [{"stepType": "failure", "property": name}]}


def test_a_recursion_bound_is_not_a_counterexample():
    inventory, coverage, checking, scope = sample()
    fail_with(checking, traced("depth.recursion", "recursion unwinding assertion"))
    assert native.interpret(inventory, coverage, checking, scope)["verdict"] == "incomplete"


def test_a_recursion_property_counts_as_a_bound_and_is_not_replayed():
    inventory, coverage, checking, scope = sample()
    edit(checking, lambda d: d[0]["result"].append({"property": "depth.recursion", "status": "SUCCESS"}))
    scope["expected_loops"] = 1
    assert native.interpret(inventory, coverage, checking, scope)["verdict"] == "complete"
    assert native.bound_property({"property": "depth.recursion"}) and native.bound_property({"property": "f.unwind.3"})
    assert not native.bound_property({"property": "harness.assertion.1"}) and not native.bound_property({"property": "recursion.overflow.1"})
    assert native.witnesses({"properties": [{**traced("depth.recursion"), "trace": []}, {**traced("f.no-body.g"), "trace": []}]}) == []


def test_a_real_failure_beside_a_short_bound_is_still_a_counterexample():
    inventory, coverage, checking, scope = sample()
    fail_with(checking, traced("depth.recursion"))
    fail_with(checking, traced("harness.overflow.1"))
    assert native.interpret(inventory, coverage, checking, scope)["verdict"] == "counterexample"


def test_a_callee_without_a_body_is_incomplete_and_named_even_beside_another_failure():
    for others in ([], [traced("harness.overflow.1")]):
        inventory, coverage, checking, scope = sample()
        fail_with(checking, traced("harness.no-body.helper", "no body for callee helper"))
        for other in others:
            fail_with(checking, other)
        result = native.interpret(inventory, coverage, checking, scope)
        assert result["verdict"] == "incomplete" and "helper" in result["reason"]


def library_goals(coverage, status="failed", file="<builtin-library-malloc>"):
    edit(coverage, lambda d: d[0]["goals"].extend([
        {"goal": "malloc.coverage.1", "description": "max allocation size exceeded", "sourceLocation": {"file": file, "function": "malloc", "line": "31"}, "status": status},
        {"goal": "malloc.coverage.2", "description": "max allocation may fail", "sourceLocation": {"file": file, "function": "malloc", "line": "36"}, "status": status}]))
    edit(coverage, lambda d: d[0].update(totalGoals=4, goalsCovered=2 + (2 if status == "satisfied" else 0)))


def test_assumptions_in_a_library_model_are_recorded_apart():
    inventory, coverage, checking, scope = sample()
    library_goals(coverage)
    result = native.interpret(inventory, coverage, checking, scope)
    assert result["verdict"] == "complete" and len(result["assumption_goals"]) == 2 and len(result["library_assumption_goals"]) == 2


def test_a_library_goal_does_not_stand_in_for_a_harness_assumption():
    inventory, coverage, checking, scope = sample()
    library_goals(coverage)
    scope["expected_assumptions"] = 2  # the harness has one, and the two library goals must not make up the second
    assert native.interpret(inventory, coverage, checking, scope)["verdict"] == "tool_error"
    inventory, coverage, checking, scope = sample()
    library_goals(coverage, status="satisfied")
    edit(coverage, lambda d: d[0]["goals"][1].update(status="failed"))
    edit(coverage, lambda d: d[0].update(goalsCovered=3))
    assert native.interpret(inventory, coverage, checking, scope)["verdict"] == "vacuous"


def test_a_goal_outside_the_library_is_counted_as_the_harness_s_own():
    inventory, coverage, checking, scope = sample()
    library_goals(coverage, file="builtin-library-malloc")
    assert native.interpret(inventory, coverage, checking, scope)["verdict"] == "tool_error"


def pointer_call(inventory, coverage, checking, description, function="cr_free", line="7054", goals=True):
    """A call through a function pointer as CBMC 6.11.0 reports it: a property at the call, and an ASSUME false at the
    same place that ends the branch where the pointer is none of the targets."""
    where = {"file": "unit.c", "function": function, "line": line}
    name = f"{function}.pointer_dereference.1"
    if description:
        edit(inventory, lambda d: d[0]["properties"].append({"name": name, "description": description, "sourceLocation": where}))
        edit(checking, lambda d: d[0]["result"].append({"property": name, "description": description, "status": "SUCCESS", "sourceLocation": where}))
    if goals:
        edit(coverage, lambda d: d[0]["goals"].extend([
            {"goal": f"{function}.coverage.1", "description": "assert(false) before assume(FALSE)", "sourceLocation": where, "status": "failed"},
            {"goal": f"{function}.coverage.2", "description": "assert(false) after assume(FALSE)", "sourceLocation": where, "status": "failed"}]))
        edit(coverage, lambda d: d[0].update(totalGoals=len(d[0]["goals"])))


SEVERAL_TARGETS = "dereferenced function pointer must be one of [cr_default_realloc, lre_realloc]"
ONE_TARGET = "dereferenced function pointer must be dawnr_read"  # the same property when only one function can be meant


@pytest.mark.parametrize("description", [SEVERAL_TARGETS, ONE_TARGET])
def test_the_no_target_branch_of_a_call_through_a_function_pointer_is_recorded_apart(description):
    inventory, coverage, checking, scope = sample()
    pointer_call(inventory, coverage, checking, description)
    result = native.interpret(inventory, coverage, checking, scope)
    assert result["verdict"] == "complete", result["reason"]
    assert len(result["assumption_goals"]) == 2 and len(result["function_pointer_assumption_goals"]) == 2


def test_a_function_pointer_goal_does_not_stand_in_for_a_harness_assumption():
    inventory, coverage, checking, scope = sample()
    pointer_call(inventory, coverage, checking, SEVERAL_TARGETS)
    scope["expected_assumptions"] = 2  # the harness has one, and the tool's ASSUME false must not make up the second
    assert native.interpret(inventory, coverage, checking, scope)["verdict"] == "tool_error"


def test_an_assume_false_without_the_function_pointer_property_still_counts():
    inventory, coverage, checking, scope = sample()
    pointer_call(inventory, coverage, checking, None)
    assert native.interpret(inventory, coverage, checking, scope)["verdict"] == "tool_error"


def test_the_harness_s_own_assumption_on_the_line_of_a_call_through_a_pointer_still_counts():
    inventory, coverage, checking, scope = sample()
    pointer_call(inventory, coverage, checking, SEVERAL_TARGETS, function="harness", line="5", goals=False)
    result = native.interpret(inventory, coverage, checking, scope)
    assert result["verdict"] == "complete" and len(result["assumption_goals"]) == 2 and "function_pointer_assumption_goals" not in result


def inlined_preconditions(inventory, coverage, checking, inventoried=True):
    """memcpy expanded at its call site: CBMC 6.11.0 lists its preconditions among the coverage goals, located in the
    unit and not in a library file, and they are properties of the other two stages too."""
    where = {"file": "unit.c", "function": "put_u32", "line": "23"}
    for index, description in enumerate(("memcpy src/dst overlap", "memcpy source region readable", "memcpy destination region writeable"), 1):
        name = f"put_u32.precondition_instance.{index}"
        if inventoried:
            edit(inventory, lambda d: d[0]["properties"].append({"name": name, "description": description, "sourceLocation": where}))
            edit(checking, lambda d: d[0]["result"].append({"property": name, "description": description, "status": "SUCCESS", "sourceLocation": where}))
        edit(coverage, lambda d: d[0]["goals"].append({"goal": name, "description": description, "sourceLocation": where, "status": "failed"}))
    edit(coverage, lambda d: d[0].update(totalGoals=len(d[0]["goals"])))


def test_the_preconditions_of_an_inlined_library_call_are_not_assumptions():
    inventory, coverage, checking, scope = sample()
    inlined_preconditions(inventory, coverage, checking)
    result = native.interpret(inventory, coverage, checking, scope)
    assert result["verdict"] == "complete", result["reason"]
    assert len(result["assumption_goals"]) == 2 and len(result["coverage_goals_that_are_not_assumptions"]) == 3


def test_a_goal_that_is_no_inventoried_property_still_counts_as_the_harness_s_own():
    inventory, coverage, checking, scope = sample()
    inlined_preconditions(inventory, coverage, checking, inventoried=False)
    assert native.interpret(inventory, coverage, checking, scope)["verdict"] == "tool_error"


def test_a_goal_that_is_not_an_assumption_does_not_stand_in_for_one():
    inventory, coverage, checking, scope = sample()
    inlined_preconditions(inventory, coverage, checking)
    scope["expected_assumptions"] = 2
    assert native.interpret(inventory, coverage, checking, scope)["verdict"] == "tool_error"


def test_a_harness_goal_that_is_neither_side_of_an_assumption_still_breaks_the_count():
    inventory, coverage, checking, scope = sample()
    edit(coverage, lambda d: d[0]["goals"][1].update(description="assert(false) somewhere else"))
    assert native.interpret(inventory, coverage, checking, scope)["verdict"] == "tool_error"


def test_running_out_of_memory_is_a_named_nonresult():
    inventory, coverage, checking, scope = sample()
    coverage.update(exit=6, stdout=json.dumps([{"messageType": "ERROR", "messageText": "Out of memory"}]))
    assert native.interpret(inventory, coverage, checking, scope)["verdict"] == "out_of_memory"
    inventory, coverage, checking, scope = sample()
    coverage.update(state="resource_limit", exit=137, stdout="", memory_exhausted=True)
    assert native.interpret(inventory, coverage, checking, scope)["verdict"] == "out_of_memory"
    # The same words in a successful run are only words.
    inventory, coverage, checking, scope = sample()
    edit(checking, lambda d: d.insert(0, {"messageType": "STATUS-MESSAGE", "messageText": "Out of memory"}))
    assert native.interpret(inventory, coverage, checking, scope)["verdict"] == "complete"


def test_a_tool_error_carries_the_tool_s_own_message():
    inventory, coverage, checking, scope = sample()
    edit(checking, lambda d: d.append({"messageType": "ERROR", "messageText": "too many addressed objects"}))
    result = native.interpret(inventory, coverage, checking, scope)
    assert result["verdict"] == "tool_error" and "too many addressed objects" in result["reason"]


@pytest.mark.skipif(not native.MEMORY_LIMIT_ENFORCED, reason="the address space limit is enforced on Linux")
def test_the_memory_ceiling_stops_a_child_and_only_when_asked(tmp_path):
    code = "b = bytearray(1024 * 1024 * 1024); print(len(b))"
    assert native.run_process([sys.executable, "-c", code], tmp_path, 60)["stdout"].strip() == str(1024 ** 3)
    capped = native.run_process([sys.executable, "-c", code], tmp_path, 60, memory_limit_mb=256)
    assert capped["exit"] != 0 and "MemoryError" in capped["stderr"]


def test_where_the_ceiling_is_not_enforced_the_run_still_happens(tmp_path, monkeypatch):
    monkeypatch.setattr(native, "MEMORY_LIMIT_ENFORCED", False)
    run = native.run_process([sys.executable, "-c", "print('ran')"], tmp_path, 60, memory_limit_mb=1)
    assert run["exit"] == 0 and run["stdout"].strip() == "ran"


@needs_native
def test_pilot_replay_reports_a_missing_sandbox(tmp_path, monkeypatch):
    from native_run import py_sandbox

    monkeypatch.setattr(py_sandbox, "available", lambda: False)
    monkeypatch.setattr(py_sandbox, "why_unavailable", lambda: "no sandbox for this test")
    definition, _ = native.extract("fixed")
    report = native.replay(definition, [{"property": "range", "bin": 1, "bin_count": 72}], tmp_path, "gcc", 10)
    assert report["witnesses"][0]["status"] == "sandbox_error"


def test_only_cbmcs_own_goals_at_a_pointer_call_leave_the_assumption_count():
    inventory, coverage, checking, scope = sample()
    location = {"file": "unit.i", "function": "f", "line": "3"}
    pointer = {"name": "f.pointer_dereference.1", "description": "dereferenced function pointer must be one of [g, h]", "sourceLocation": location}
    goals = [{"goal": f"f.coverage.{index}", "description": f"assert(false) {side} assume({text})", "sourceLocation": location, "status": status}
             for index, (side, text, status) in enumerate((("before", "x != 5", "satisfied"), ("after", "x != 5", "satisfied"),
                                                           ("before", "FALSE", "failed"), ("after", "FALSE", "failed")))]
    edit(inventory, lambda d: d[0]["properties"].append(pointer))
    edit(checking, lambda d: d[0]["result"].append({"property": pointer["name"], "description": pointer["description"], "status": "SUCCESS"}))
    edit(coverage, lambda d: (d[0]["goals"].extend(goals), d[0].update(totalGoals=6, goalsCovered=4)))
    # An assumption that is not the harness's, on the line of a pointer call, is an assumption all the same.
    assert native.interpret(inventory, coverage, checking, scope)["verdict"] == "tool_error"
    counted = native.interpret(inventory, coverage, checking, {**scope, "expected_assumptions": 2})
    assert counted["verdict"] == "complete" and len(counted["function_pointer_assumption_goals"]) == 2
