import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

# Seven findings of the GPT-6 Astra review of 2026-10-13 on the SPARK adapter, each reproduced before its fix. The
# eighth (an unrelated pending check beside a proved certificate) keeps the original coherence gate: a pending
# check means the kernel did not prove the twin, so the certificate stands; see TRIAGE.md.


def test_helper_post_does_not_establish_f_theorem():
    import json
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from verifiers import spark as s
    data = {
        'entities': {
            '1': {'name': 'P.F', 'sloc': [{'file': 'p.ads'}]},
            '2': {'name': 'P.Helper', 'sloc': [{'file': 'p.ads'}]}},
        'spark': {'1': 'all', '2': 'all'},
        'proof': [{'entity': 2, 'rule': 'VC_POSTCONDITION',
                   'severity': 'info', 'file': 'p.ads', 'line': 4}]}
    with TemporaryDirectory() as td:
        work = Path(td)
        (work / 'gnatprove').mkdir()
        (work / 'gnatprove' / 'p.spark').write_text(json.dumps(data))
        audit, why = s._read_audit(work)
    assert audit is not None, why
    assert not audit['f_post']
    assert s._classify_audit(audit)[0] == s.Outcome.MALFORMED


def test_failed_escalation_cannot_verify():
    from types import SimpleNamespace
    from unittest.mock import patch
    from verifiers import spark as s
    original = {'unproved': [
        {'rule': 'VC_SUBPROGRAM_VARIANT', 'status': 'gave_up'}]}
    clean = dict(proved=1, post_proved=1, justified=0, unproved=[],
                 skips=0, assumes=0, entities={'p:1': 'all'},
                 contradictory=[], unreachable=[], f_post=['info/None'],
                 cert={'proved': 0, 'post_proved': 0, 'unproved': []})
    failed = SimpleNamespace(returncode=1, stdout='',
                             stderr='p.ads:9:1: error: invalid declaration\n')
    with patch.object(s, '_run', return_value=(failed, clean, '')):
        outcome, _ = s._escalate_variant_timeout(
            'package P is end P;', 'p.ads', original,
            s.Outcome.TIMEOUT, 'budget exhausted')
    assert outcome in (s.Outcome.TIMEOUT, s.Outcome.MALFORMED,
                       s.Outcome.TOOL_ERROR)


def test_escalated_result_records_decisive_run():
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from types import SimpleNamespace
    from unittest.mock import patch
    from verifiers import spark as s
    def audit(post_status):
        checks = [dict(how='prover', rule=rule, severity='medium',
                       status=status, cntexmp=False, at='p.ads:3')
                  for rule, status in [
                      ('VC_SUBPROGRAM_VARIANT', 'gave_up'),
                      ('VC_POSTCONDITION', post_status)]]
        return dict(proved=0, post_proved=0, justified=0, unproved=checks,
                    skips=0, assumes=0, entities={'p:1': 'all'},
                    contradictory=[], unreachable=[],
                    f_post=['medium/' + post_status],
                    cert={'proved': 0, 'post_proved': 0, 'unproved': []})
    first, second = audit('limit'), audit('gave_up')
    proc = SimpleNamespace(returncode=0, stdout='', stderr='')
    with TemporaryDirectory() as td:
        path = Path(td) / 'p.ads'
        path.write_text('package P is end P;\n')
        with patch.object(s, 'GNATPROVE', 'gnatprove'), \
             patch.object(s, 'version', return_value='test'), \
             patch.object(s, '_run', side_effect=[
                 (proc, first, ''), (proc, second, '')]):
            result = s.verify(path, budget=s.DEFAULT_STEPS)
    assert f'steps={s.ESCALATED_STEPS}' in result.budget
    assert result.extras['unproved'] == second['unproved']


def test_package_comment_does_not_choose_filename():
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from unittest.mock import patch
    from verifiers import spark as s
    source = ("-- package Old_Name\n"
              "package P with SPARK_Mode is\n"
              "  function F return Integer with Post => F'Result = 0;\n"
              "  function F return Integer is (0);\n"
              "end P;\n")
    with TemporaryDirectory() as td:
        path = Path(td) / 'p.ads'
        path.write_text(source)
        with patch.object(s, 'GNATPROVE', 'gnatprove'), \
             patch.object(s, 'version', return_value='test'), \
             patch.object(s, '_run', return_value=(None, None, 'timeout')) as run:
            s.verify(path)
    assert run.call_args.args[1] == 'p.ads'


def test_error_unit_name_is_not_error_severity():
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from types import SimpleNamespace
    from unittest.mock import patch
    from verifiers import spark as s
    check = dict(how='prover', rule='VC_POSTCONDITION', severity='high',
                 status='gave_up', cntexmp=True, at='error.ads:2')
    audit = dict(proved=0, post_proved=0, justified=0, unproved=[check],
                 skips=0, assumes=0, entities={'error:1': 'all'},
                 contradictory=[], unreachable=[], f_post=['high/gave_up'],
                 cert={'proved': 0, 'post_proved': 0, 'unproved': []})
    proc = SimpleNamespace(returncode=0, stderr='', stdout=
                           'error.ads:2:53: high: postcondition might fail\n')
    source = ("package Error with SPARK_Mode is\n"
              "  function F return Integer with Post => F'Result = 1;\n"
              "  function F return Integer is (0);\n"
              "end Error;\n")
    with TemporaryDirectory() as td:
        path = Path(td) / 'error.ads'
        path.write_text(source)
        with patch.object(s, 'GNATPROVE', 'gnatprove'), \
             patch.object(s, 'version', return_value='test'), \
             patch.object(s, '_run', return_value=(proc, audit, '')):
            result = s.verify(path)
    assert result.outcome == s.Outcome.REFUTED


def test_import_identifier_is_not_import_aspect():
    from verifiers import spark as s
    source = ("package P with SPARK_Mode is\n"
              "  Import : constant Integer := 0;\n"
              "  function F return Integer with Post => F'Result = 0;\n"
              "  function F return Integer is (Import);\n"
              "end P;\n")
    assert s.BANNED.search(s._active_code(source)) is None


def test_sparklib_second_in_with_clause():
    from pathlib import Path
    from types import SimpleNamespace
    from unittest.mock import patch
    from verifiers import spark as s
    source = ('with Ada.Numerics.Big_Numbers.Big_Integers, '
              'SPARK.Containers.Functional.Infinite_Sequences;\n'
              'package P with SPARK_Mode is end P;\n')
    def fake_run(cmd, **kwargs):
        project = (Path(kwargs['cwd']) / 't_work.gpr').read_text()
        assert 'with "sparklib";' in project
        return SimpleNamespace(returncode=0, stdout='', stderr='')
    with patch.object(s, 'run_tree', side_effect=fake_run):
        s._run(source, 'p.ads', 100, warnings=False)


# A counterexample in a spec function's body is one for an input of the parameter types, which the task may never pass:
# t gives a spec function no `requires`, so SPARK checks it under its default precondition, True.
SQ = """package P with SPARK_Mode is
   function Sq (A : Float; B : Float) return Float;
   function Sq (A : Float; B : Float) return Float is ((A * B));
   function T_Help (A : Float) return Float is ((A * A)) with Pre => (abs (A) <= 1.0);
   function F (X : Float) return Float is ((X * X));
end P;
"""


def _verdict_with_a_countermodel_in(*owners):
    import json
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from verifiers import spark as s
    names = ('F', 'Sq', 'T_Help')
    check = {'rule': 'VC_FP_OVERFLOW_CHECK', 'severity': 'high', 'file': 'p.ads', 'line': 3,
             'unproved_status': {'status': 'gave_up'}, 'cntexmp': {}}
    data = {'entities': {str(i): {'name': 'P.' + n, 'sloc': [{'file': 'p.ads'}]} for i, n in enumerate(names)},
            'spark': {str(i): 'all' for i in range(len(names))},
            'proof': [{'entity': 0, 'rule': 'VC_POSTCONDITION', 'severity': 'info', 'file': 'p.ads', 'line': 5}]
            + [{**check, 'entity': names.index(o)} for o in owners]}
    with TemporaryDirectory() as td:
        work = Path(td)
        (work / 'gnatprove').mkdir()
        (work / 'p.ads').write_text(SQ)
        (work / 'gnatprove' / 'p.spark').write_text(json.dumps(data))
        audit, why = s._read_audit(work)
    assert audit is not None, why
    return s._classify_audit(audit)


def test_a_countermodel_in_a_function_with_no_contract_does_not_refute_the_task():
    from verifiers import spark as s
    outcome, why = _verdict_with_a_countermodel_in('Sq')
    assert outcome == s.Outcome.UNPROVED and 'no contract' in why


def test_a_countermodel_in_the_task_or_in_a_function_with_a_contract_still_refutes():
    from verifiers import spark as s
    for owners in (('F',), ('T_Help',), ('Sq', 'F')):
        assert _verdict_with_a_countermodel_in(*owners)[0] == s.Outcome.REFUTED, owners


def test_spark_does_not_refute_a_true_task_with_a_partial_spec_function():
    from pathlib import Path
    from tempfile import TemporaryDirectory
    import pytest
    import surface
    import tlib
    from verifiers import spark as s
    if not s.GNATPROVE:
        pytest.skip('gnatprove is not installed')
    source = ('t 1\ntask f(x: float32) returns (r: float32)\n{}  ensures r == sq(x)\n'
              'spec fun sq(a: float32): float32 = a * a\n{{\n  r := x * x;\n}}\n')
    for requires, refuted in (('  requires abs(x) <= float32(1000)\n', False), ('', True)):
        with TemporaryDirectory() as td:
            path = Path(td) / 'f.ads'
            path.write_text(tlib.lower(surface.parse(source.format(requires)), 'spark'))
            result = s.verify(path)
        assert (result.outcome == s.Outcome.REFUTED) == refuted, (requires, result.outcome, result.error)
        assert result.outcome != s.Outcome.VERIFIED


def _calls(post, params='X : Float', pre='', body="(Big_Integer'(0))", helper='A : Float'):
    from verifiers import spark as s
    return s._always_calls(s._active_code(
        f"""package P with SPARK_Mode is
   function G ({helper}) return Float;
   function G ({helper}) return Float is ((A * A));
   function F ({params}) return Big_Integer
   with
     {pre}Post => {post};
   function F ({params}) return Big_Integer is
     {body};
end P;
"""), 'G')


def test_f_always_calls_a_function_only_where_the_text_says_so():
    two = {'params': 'X : Float; Y : Float', 'helper': 'A : Float; B : Float'}
    for post, more in [('(G (X) = G (X))', {}), ("(F'Result = Big_Integer'(0))\n       and then (G (X) = G (X))", {}),
                       ('(G (Y, X) > 0.0)', two), ('True', {'body': '(To_Big (G (X)))'})]:
        assert _calls(post, **more), (post, more)
    for post, more in [('(G (X) = G (X))', {'pre': 'Pre => (X <= 1.0),\n     '}),            # F does not take every input
                       ('(if (X < 1.0) then (G (X) = G (X)) else True)', {}),               # the call may not be reached
                       ('((X > 1.0) or else (G (X) = G (X)))', {}), ('(not ((X > 1.0) and then (G (X) > 0.0)))', {}),
                       ('(for all I in 0 .. 3 => (G (X) = G (X)))', {}),
                       ('(G ((X / 2.0)) > 0.0)', {}), ('(G (X, X) > 0.0)', two), ('(G (Z) > 0.0)', {}),   # not on every value
                       ('(G (X) > 0.0)', {'params': 'X : Long_Float'}), ('True', {}),
                       ('True', {'body': "((X > 1.0) and then (G (X) > 0.0))"})]:
        assert not _calls(post, **more), (post, more)
