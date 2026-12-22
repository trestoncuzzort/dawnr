"""The first CLI steps work before configuration or provider-gateway startup."""
import os
from pathlib import Path
import shlex
import subprocess
import sys

import pytest

from locallm.install_runtime import check_manifest, configure, manifest_entries

ROOT = Path(__file__).resolve().parents[1]


def test_every_launcher_is_executable_in_the_repository():
    # install.sh links `dawnr` to bin/dawnr and the person runs it by name, so a checkout where bin/dawnr lost its
    # executable bit cannot start dawnr at all. An edit made from Windows can drop the bit, and every other test here
    # runs the launcher through `bash`, so only this one notices.
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-s", "--", "bin"], capture_output=True, text=True)
    if out.returncode != 0 or not out.stdout.strip():
        pytest.skip("not a git checkout")
    modes = {line.split("\t", 1)[1]: line.split()[0] for line in out.stdout.splitlines()}
    assert modes and all(mode == "100755" for mode in modes.values()), modes


@pytest.mark.parametrize('args', [[], ['--help'], ['help'], ['help', 'ask'],
                                   ['do', '--help'], ['ask', 'example', '--help'],
                                   ['serve', '--help']])
def test_help_never_loads_configuration_or_starts_the_gateway(tmp_path, args):
    data = tmp_path / 'data'
    data.mkdir()
    marker = tmp_path / 'configuration-was-read'
    (data / 'env').write_text('touch ' + shlex.quote(str(marker)) + '\nexit 99\n')
    result = subprocess.run(['bash', str(ROOT/'bin/dawnr'), *args], input='', text=True,
                            capture_output=True, env={**os.environ, 'DAWNR_HOME': str(data)}, timeout=5)
    assert result.returncode == 0, result.stderr
    assert 'Usage:' in result.stdout
    assert not marker.exists() and not (data/'run').exists()


def test_unknown_command_and_missing_setup_have_actionable_errors(tmp_path):
    env = {**os.environ, 'DAWNR_HOME': str(tmp_path/'missing')}
    bad = subprocess.run(['bash', str(ROOT/'bin/dawnr'), 'dotor'], env=env, capture_output=True, text=True)
    assert bad.returncode == 2 and 'unknown command: dotor' in bad.stderr and '--help' in bad.stderr
    missing = subprocess.run(['bash', str(ROOT/'bin/dawnr'), 'doctor'], env=env, capture_output=True, text=True)
    assert missing.returncode == 1 and './install.sh' in missing.stderr


def test_the_help_for_verify_names_the_option_to_ask_again(tmp_path):
    # `dawnr verify` hands every option after the file to t/verify_py.py or t/verify_rs.py, and both take
    # --ask-again N; a person learns of it from the launcher's help or not at all
    env = {**os.environ, 'DAWNR_HOME': str(tmp_path/'missing')}
    result = subprocess.run(['bash', str(ROOT/'bin/dawnr'), 'help', 'verify'], input='', env=env,
                            capture_output=True, text=True, timeout=5)
    assert result.returncode == 0, result.stderr
    assert '[--ask-again N]' in result.stdout.splitlines()[0]


def test_the_help_for_verify_names_both_checks_whose_refusals_are_asked_about_again(tmp_path):
    # t/ask_again.py asks about a reply the parser refused and about one the well-formed check refused; help that
    # names the parser alone tells a person less than the option does
    env = {**os.environ, 'DAWNR_HOME': str(tmp_path/'missing')}
    result = subprocess.run(['bash', str(ROOT/'bin/dawnr'), 'help', 'verify'], input='', env=env,
                            capture_output=True, text=True, timeout=5)
    assert result.returncode == 0, result.stderr
    assert 'each reply the parser or the well-formed check refused' in result.stdout


@pytest.mark.parametrize('arg', ['version', '--version'])
def test_version_prints_the_checkout_release_without_setup(tmp_path, arg):
    env = {**os.environ, 'DAWNR_HOME': str(tmp_path/'missing')}
    result = subprocess.run(['bash', str(ROOT/'bin/dawnr'), arg], env=env, capture_output=True, text=True, timeout=5)
    expected = (ROOT/'VERSION').read_text().strip()
    assert result.returncode == 0, result.stderr
    assert result.stdout == f'dawnr {expected}\n'
    assert not (tmp_path/'missing').exists()


def test_custom_storage_and_quoted_paths_survive_install_and_reinstall(tmp_path):
    repo = tmp_path / "Dawnr's checkout"
    data = tmp_path / 'model data $literal'
    bins = tmp_path / 'local bin'
    (repo/'bin').mkdir(parents=True)
    source = repo/'bin/dawnr'
    source.write_text('#!/usr/bin/env bash\n. "$DAWNR_HOME/env"\nprintf "%s\\n" "$DAWNR_REPO" "$T_DAFNY" "$DAWNR_MAX_ROUNDS" "$DAWNR_MAX_STEPS" "$1"\n')
    source.chmod(0o755)
    before = source.read_bytes()
    bins.mkdir()
    (bins/'dawnr').symlink_to(source)  # the installer's old layout
    data.mkdir()
    (data/'env').write_text('DAWNR_MAX_STEPS=40\nDAWNR_HOME=stale\n')
    dafny = str(data/"Dafny's path $(touch should-not-exist)")
    configure(repo, data, bins, {'T_DAFNY': dafny, 'DAWNR_MAX_ROUNDS': '5'})
    configure(repo, data, bins, {'T_DAFNY': dafny, 'DAWNR_MAX_ROUNDS': '5'})
    env = {k:v for k,v in os.environ.items() if k != 'DAWNR_HOME'}
    result = subprocess.run([str(bins/'dawnr'), 'a task with spaces'], cwd=tmp_path, env=env,
                            capture_output=True, text=True, timeout=5)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [str(repo), dafny, '5', '40', 'a task with spaces']
    assert source.read_bytes() == before and not (bins/'dawnr').is_symlink()
    assert not (tmp_path/'should-not-exist').exists()
    assert (data/'env').stat().st_mode & 0o777 == 0o600


def test_installed_launcher_configures_a_provider_without_starting_its_gateway(tmp_path):
    data, bins = tmp_path / "data", tmp_path / "bin"
    configure(ROOT, data, bins, {"DAWNR_PYTHON": sys.executable})
    env = {**os.environ, "DAWNR_HOME": str(data), "HOME": str(tmp_path)}

    def dawnr(*args):
        return subprocess.run([str(bins / "dawnr"), *args], env=env, capture_output=True, text=True, timeout=10)

    added = dawnr("model", "add", "hosted", "--url", "https://models.example/v1", "--model", "model-id",
                  "--api-key-env", "MODEL_KEY")
    assert added.returncode == 0 and "added hosted" in added.stdout, added.stderr
    selected = dawnr("model", "use", "hosted", "--role", "writer")
    assert selected.returncode == 0 and "selected hosted for writer" in selected.stdout, selected.stderr
    listing = dawnr("model", "list")
    assert listing.returncode == 0 and "writer: hosted" in listing.stdout, listing.stderr
    assert not (data / "run" / "model-gateway.pid").exists()


def test_installer_missing_home_value_is_reported_before_downloads():
    result = subprocess.run(['bash', str(ROOT/'install.sh'), '--home'], capture_output=True, text=True, timeout=5)
    assert result.returncode == 2 and '--home needs a value' in result.stderr
    assert 'unbound variable' not in result.stderr


@pytest.mark.parametrize('option', ['--model', '--student', '--release', '--build'])
def test_installer_no_longer_accepts_model_install_options(option):
    result = subprocess.run(['bash', str(ROOT/'install.sh'), option], capture_output=True, text=True, timeout=5)
    assert result.returncode == 2 and f'unknown option {option}' in result.stderr


@pytest.mark.parametrize('content', ['', 'invalid model.gguf\n',
    'a'*64+'  ../outside.gguf\n', 'a'*64+'  a.gguf\n'+'b'*64+'  a.gguf\n'])
def test_download_manifest_cannot_escape_storage_or_silently_select_conflicting_files(tmp_path, content):
    path = tmp_path/'manifest'
    path.write_text(content)
    with pytest.raises(ValueError):
        check_manifest(path)


def test_versioned_rolling_artifacts_are_accepted(tmp_path):
    path = tmp_path/'manifest'
    path.write_text('a'*64+'  dawnr-v6-00001-of-00002.gguf\n'+'b'*64+'  dawnr-v6-00002-of-00002.gguf\n')
    check_manifest(path)


def test_manifest_may_point_at_files_an_earlier_release_published(tmp_path):
    kept = 'https://github.com/trestoncuzzort/dawnr/releases/download/v6.0.0/dawnr-6.0.0-00001-of-00002.gguf'
    path = tmp_path/'manifest'
    path.write_text('A'*64+'  '+kept+'\n'+'b'*64+'  dawnr-6.1.0-00002-of-00002.gguf\n')
    assert manifest_entries(path, 'https://example.invalid/release/') == [
        ('a'*64, kept, 'dawnr-6.0.0-00001-of-00002.gguf'),
        ('b'*64, 'https://example.invalid/release/dawnr-6.1.0-00002-of-00002.gguf', 'dawnr-6.1.0-00002-of-00002.gguf')]


@pytest.mark.parametrize('ref', ['https://elsewhere.example/releases/download/v1/model.gguf',
                                 'https://github.com/someone/else/releases/download/v1/model.gguf',
                                 'https://github.com/trestoncuzzort/dawnr/releases/download/v1/../model.gguf',
                                 'https://github.com/trestoncuzzort/dawnr/releases/download/v1/model.bin'])
def test_manifest_refuses_files_from_anywhere_else(tmp_path, ref):
    path = tmp_path/'manifest'
    path.write_text('a'*64+'  '+ref+'\n')
    with pytest.raises(ValueError):
        check_manifest(path)


def test_manifest_refuses_two_entries_for_one_local_file(tmp_path):
    path = tmp_path/'manifest'
    path.write_text('a'*64+'  https://github.com/trestoncuzzort/dawnr/releases/download/v6.0.0/m.gguf\n'
                    +'b'*64+'  m.gguf\n')
    with pytest.raises(ValueError):
        check_manifest(path)


def test_the_persons_tool_folders_join_a_bare_path(tmp_path):
    # An editor's MCP client or a service starts dawnr with a PATH like /usr/local/bin:/usr/bin, where Lean and the Rust
    # toolchain Verus runs are not; two of the seven provers then read as undecided (2026-10-24). The launcher adds
    # the person's own tool folders that exist. Here `dawnr version` can only print through the stand-in `cat` that
    # lives in ~/.cargo/bin, which a bare PATH does not contain.
    home = tmp_path / 'home'
    tools = home / '.cargo' / 'bin'
    tools.mkdir(parents=True)
    for name, body in (('cat', 'echo 9.9.9-from-the-tool-folder'), ('dirname', 'exec /usr/bin/dirname "$@"'),
                       ('readlink', 'exec /usr/bin/readlink "$@"')):
        (tools / name).write_text('#!/bin/sh\n' + body + '\n')
        (tools / name).chmod(0o755)
    result = subprocess.run(['/bin/bash', str(ROOT/'bin/dawnr'), 'version'], capture_output=True, text=True, timeout=5,
                            env={'HOME': str(home), 'PATH': str(tmp_path / 'nothing-here')})
    assert result.stdout == 'dawnr 9.9.9-from-the-tool-folder\n', result.stderr


def test_a_bad_rounds_or_steps_setting_stops_the_assistant_before_the_gateway_starts(tmp_path):
    # locallm/dawnr_cli.py checks these settings before the launcher starts the provider gateway.
    data = tmp_path / 'data'
    data.mkdir()
    (data / 'env').write_text(f'DAWNR_PYTHON={shlex.quote(sys.executable)}\nDAWNR_REPO={shlex.quote(str(ROOT))}\n')
    # dawnr is started from the person's folder, and what is in it belongs to them: a module there named dawnr_cli, or
    # named like a module the launcher's check imports, must never be run by the check
    planted = tmp_path / 'a-module-in-the-folder-ran'
    for name in ('dawnr_cli', 'shlex'):
        (tmp_path / f'{name}.py').write_text(f'open({str(planted)!r}, "w").close()\n'
                                             'def settings_refused(prog="dawnr"):\n    return False\n')

    def dawnr(**settings):
        env = {k: v for k, v in os.environ.items() if not k.startswith('DAWNR_')}
        return subprocess.run(['bash', str(ROOT/'bin/dawnr'), 'do', 'Read it.'], cwd=tmp_path, capture_output=True,
                              text=True, timeout=60, env={**env, 'DAWNR_HOME': str(data), **settings})
    for name, bad, default in (('DAWNR_MAX_STEPS', '0', 40), ('DAWNR_MAX_ROUNDS', 'abc', 18)):
        result = dawnr(**{name: bad})
        assert (result.returncode, result.stdout) == (2, ''), result.stderr
        assert result.stderr == (f"dawnr: {name}={bad!r} is not a whole number above 0; set it to one, or unset it for "
                                 f"the default of {default}\n")
        assert not (data / 'run' / 'model-gateway.pid').exists() and not planted.exists()
    assert not planted.exists()


# The model that writes t is a provider's now. The installed one, trained on t, went away when providers came in
# (99aef2df), and with it the options a writer elsewhere had been asked with since 6100d8e1. Without the language's
# reference a hosted model writes something that is not t, and every answer is refused.
# The gateway answers its health check here and nothing else; the Python the launcher starts writes down what it was
# given and stops.
FAKE_PYTHON = """#!/usr/bin/env bash
case $1 in
  t/*.py) printf '%s\\n' "$@" > "$DAWNR_TEST_RECORD";;
  model_gateway.py) exit 1;;
esac
exit 0
"""


@pytest.fixture
def gateway_health():
    import http.server
    import threading

    class Health(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = b'{"service":"dawnr-model-gateway","ok":true}'
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Health)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()


@pytest.mark.parametrize('command, script, options', [
    (['ask', 'Double a number.', '--test', 'assert double(3) == 6'], 't/answer.py', ['--reference', '--max-new', '3072']),
    (['spec', 'Double a number.', '--test', 'assert double(3) == 6'], 't/prove.py', ['--reference', '--max-new', '3072']),
    (['prove', 'double.t', '--test', 'assert double(3) == 6'], 't/prove.py', ['--reference', '--max-new', '3072']),
    (['verify', 'double.py'], 't/verify_py.py', ['--reference', '--max-new', '3072']),
    (['verify', 'double.rs'], 't/verify_rs.py', ['--reference', '--max-new', '3072']),
    (['serve', 'api'], 't/serve_api.py', ['--reference']),
])
def test_every_command_that_has_a_model_write_t_sends_it_the_language_reference(tmp_path, gateway_health, command, script,
                                                                                options):
    data, record, python = tmp_path / 'data', tmp_path / 'argv.txt', tmp_path / 'python'
    data.mkdir()
    python.write_text(FAKE_PYTHON)
    python.chmod(0o755)
    (data / 'env').write_text(f'DAWNR_PYTHON={shlex.quote(str(python))}\nDAWNR_REPO={shlex.quote(str(ROOT))}\n')
    for name in ('double.t', 'double.py', 'double.rs'):
        (tmp_path / name).write_text('')
    env = {k: v for k, v in os.environ.items() if not k.startswith('DAWNR_')}
    env.update(DAWNR_HOME=str(data), DAWNR_MODEL_PORT=str(gateway_health), DAWNR_TEST_RECORD=str(record))
    result = subprocess.run(['bash', str(ROOT / 'bin/dawnr'), *command], cwd=tmp_path, env=env, capture_output=True,
                            text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    argv = record.read_text().splitlines()
    assert argv[0] == script
    start = argv.index(options[0])
    assert argv[start:start + len(options)] == options, argv
    # what the person adds comes after, so an option of theirs (a larger --max-new) is the one that counts
    if command[0] != 'serve':
        assert start < argv.index('--test' if '--test' in command else '--file'), argv


# `dawnr forget` as the person runs it. Every folder it is told about (HOME, XDG_STATE_HOME, DAWNR_HOME) is the test's
# own, and no process id is written, so the model servers it stops first are none.

def forget_place(tmp_path):
    """(home, data folder, environment, the default state folder) for one run of the launcher."""
    home, data = tmp_path / 'home', tmp_path / 'data'
    home.mkdir()
    data.mkdir()
    (data / 'env').write_text('')                      # the launcher reads its settings before any command
    env = {**os.environ, 'HOME': str(home), 'XDG_STATE_HOME': str(tmp_path / 'state home'), 'DAWNR_HOME': str(data)}
    default = (home / 'Library' / 'Application Support' if sys.platform == 'darwin' else tmp_path / 'state home')
    return home, data, env, default / 'dawnr-agent'


def forget(env, *args):
    return subprocess.run(['bash', str(ROOT/'bin/dawnr'), 'forget', *args], env=env, capture_output=True, text=True,
                          timeout=60)


def assistant_session(tmp_path, env, *options):
    """One session of the assistant as `dawnr do` starts it (locallm/dawnr_cli.py), against a model server that is not
    there: it makes its state folder, and stops at its first call to the model."""
    work = tmp_path / 'work'
    work.mkdir(exist_ok=True)
    got = subprocess.run([sys.executable, str(ROOT/'locallm/dawnr_cli.py'), '--host', '127.0.0.1:9', '--cwd', str(work),
                          *options, 'list the files'], cwd=work, env=env, capture_output=True, text=True, timeout=120)
    assert got.returncode == 0, got.stderr


def journal_a_change(state):
    """What a session that changed a file adds to its state folder, written by the journal itself
    (locallm/dawnr_agent/journal.py): the replaced bytes under backups/ and a line in journal.jsonl."""
    code = ('import sys; sys.path[:0] = [sys.argv[1], sys.argv[2]]; from dawnr_agent.journal import Journal\n'
            'j = Journal(sys.argv[3]); old = j.keep(b"the bytes the change replaced\\n")\n'
            'j.record(action="write", root="here", path="notes.txt", before=old, after=None)')
    subprocess.run([sys.executable, '-c', code, str(ROOT/'locallm'), str(ROOT/'t'), str(state)], check=True, timeout=60)


def snapshot(top):
    """Every name under `top`, links not followed: a file's bytes, a link's target, a folder's existence."""
    out = {}
    for at, dirs, files in os.walk(top):
        for name in dirs + files:
            path = os.path.join(at, name)
            rel = os.path.relpath(path, top)
            if os.path.islink(path):
                out[rel] = 'link to ' + os.readlink(path)
            elif os.path.isdir(path):
                out[rel] = 'folder'
            else:
                out[rel] = Path(path).read_bytes()
    return out


def test_a_folder_given_with_state_is_erased_by_forget(tmp_path):
    _home, data, env, _default = forget_place(tmp_path)
    given = tmp_path / 'my state'
    assistant_session(tmp_path, env, '--state', '../my state')       # relative to the folder it is started in
    journal_a_change(given)
    assert (given / 'journal.jsonl').is_file() and (given / 'backups').is_dir()
    got = forget(env)
    assert got.returncode == 0, got.stderr
    assert f'erased {given}' in got.stdout.splitlines(), got.stdout
    assert not os.path.lexists(given)
    assert not os.path.lexists(data / 'state-folders')               # and the record of it


@pytest.mark.parametrize('args', [[], ['--all']])
def test_forget_leaves_nothing_of_what_dawnr_kept_in_any_place_it_keeps_it(tmp_path, args):
    # Each place PRIVACY.md lists as erased by `dawnr forget` (and by `--all`), with what dawnr itself writes there.
    _home, data, env, default = forget_place(tmp_path)
    given = tmp_path / 'given state'
    assistant_session(tmp_path, env)                                 # the default state folder
    assistant_session(tmp_path, env, '--state', str(given))          # a folder given with --state, and its record
    for state in (default, given):
        journal_a_change(state)
    # the page's and the API's jobs (t/serve_api.py: a folder a job, the files given to it, what it printed)
    job = data / 'jobs' / '0123456789abcdef'
    (job / 'files').mkdir(parents=True)
    (job / 'files' / 'invoice.txt').write_text('Total due: 120\n')
    (job / 'stdout.txt').write_text('the answer\n')
    # triage's record of every model call, and the marks given with `dawnr triage --mark` (t/triage.py)
    (data / 'taste').mkdir()
    (data / 'taste' / 'record.jsonl').write_text('{"prompt": "the finding card", "reply": "{}"}\n')
    (data / 'taste' / 'marks.jsonl').write_text('{"id": "scan:x", "value": "useful"}\n')
    # the run folder: a gateway log, the API's token, and the file that opens the page; no process id
    (data / 'run').mkdir(exist_ok=True)
    for name in ('model-gateway.log', 'api.token', 'open.html'):
        (data / 'run' / name).write_text('kept\n')
    # current tools and legacy model-runtime paths that `dawnr forget --all` must remove
    installed = ['models/dawnr.gguf', 'downloads/llama.tar.gz.part', 'llama.cpp/llama-server', 'provers/dafny/dafny',
                 'pylib/pypdfium2/__init__.py', 'llama.cpp.tmp/llama-server', 'cudart.tmp/libcudart.so',
                 'pylib.tmp/pypdfium2/__init__.py']
    for rel in installed:
        (data / rel).parent.mkdir(parents=True, exist_ok=True)
        (data / rel).write_text('installed\n')
    assert (default / 'journal.jsonl').is_file() and (given / 'journal.jsonl').is_file()
    got = forget(env, *args)
    assert got.returncode == 0, got.stderr
    # what is left: of the two state folders nothing, of the data folder only what install.sh put there (or nothing)
    left = [str(p) for p in (default, given) if os.path.lexists(p)] + sorted(p.name for p in data.iterdir())
    assert left == ([] if args else sorted({rel.split('/')[0] for rel in installed} | {'env'})), f'left: {left}\n{got.stdout}'
    assert 'PRIVACY.md (What leaves this machine)' in got.stdout.splitlines()[-1]


def test_forget_erases_triages_record_and_marks_by_name(tmp_path):
    _home, data, env, _default = forget_place(tmp_path)
    (data / 'taste').mkdir()
    (data / 'taste' / 'record.jsonl').write_text('a model call\n')
    (data / 'taste' / 'marks.jsonl').write_text('a mark\n')
    got = forget(env)
    assert got.returncode == 0, got.stderr
    assert f'erased {data / "taste"}' in got.stdout.splitlines(), got.stdout
    assert not os.path.lexists(data / 'taste') and (data / 'env').is_file()


def test_the_forget_help_and_the_summary_line_name_what_triage_keeps():
    help_line = subprocess.run(['bash', str(ROOT/'bin/dawnr'), 'forget', '--help'], capture_output=True, text=True, timeout=60).stdout
    summary = next(line for line in (ROOT/'bin/dawnr').read_text().splitlines() if line.startswith('#   dawnr forget'))
    assert 'triage' in help_line and 'triage' in summary


def test_forget_keeps_a_recorded_folder_that_is_not_a_dawnr_state_folder(tmp_path):
    home, data, env, _default = forget_place(tmp_path)
    mixed = tmp_path / 'project'                    # the journal beside a file of the person's own
    journal_a_change(mixed)
    (mixed / 'thesis.tex').write_text('my own words\n')
    real = tmp_path / 'real state'                  # a dawnr state folder, named through a link to it
    journal_a_change(real)
    link = tmp_path / 'linked state'
    link.symlink_to(real, target_is_directory=True)
    elsewhere = tmp_path / 'elsewhere'              # a state folder reached through a link above it
    journal_a_change(elsewhere / 'state')
    (tmp_path / 'linked parent').symlink_to(elsewhere, target_is_directory=True)
    through = tmp_path / 'linked parent' / 'state'
    journal_a_change(home)                          # the home folder itself, holding nothing but a journal
    recorded = [mixed, link, through, home, 'relative/state']
    (data / 'state-folders').write_text(''.join(f'{p}\n' for p in recorded))
    before = {str(top): snapshot(top) for top in (mixed, real, elsewhere, home)}
    got = forget(env)
    assert got.returncode == 0, got.stderr
    for p in recorded:
        assert f'kept {p}: it does not look like a dawnr state folder' in got.stdout.splitlines(), got.stdout
    assert {str(top): snapshot(top) for top in (mixed, real, elsewhere, home)} == before
    assert os.path.islink(link) and os.path.islink(tmp_path / 'linked parent')
    assert not os.path.lexists(data / 'state-folders')


def test_forget_erases_a_state_folder_holding_the_copy_a_cut_of_the_plan_log_left_when_it_was_stopped(tmp_path):
    # Trimming the plan log writes the shortened copy beside it (.plans.jsonl.XXXXXXXX.tmp, dawnr_agent/config.py)
    # and then swaps it in. If the computer stops between the two, the copy stays; it is dawnr's own file.
    _home, data, env, _default = forget_place(tmp_path)
    left, odd = tmp_path / 'left', tmp_path / 'odd'
    for state in (left, odd):
        journal_a_change(state)
        (state / 'plans.jsonl').write_text('{}\n')
    (left / '.plans.jsonl.0a1b2c3d.tmp').write_text('{}\n')
    (odd / '.plans.jsonl.notes.tmp').write_text('my own file\n')              # a similar name that is not the agent's
    (data / 'state-folders').write_text(f'{left}\n{odd}\n')
    before = snapshot(odd)
    got = forget(env)
    assert got.returncode == 0, got.stderr
    assert f'erased {left}' in got.stdout.splitlines(), got.stdout
    assert not os.path.lexists(left)
    assert f'kept {odd}: it does not look like a dawnr state folder' in got.stdout.splitlines(), got.stdout
    assert snapshot(odd) == before


def test_forget_erases_a_state_folder_holding_the_lock_file_and_keeps_one_where_that_name_is_something_else(tmp_path):
    # Every write to the plan log and the journal holds a lock on `.lock` in the state folder
    # (locallm/dawnr_agent/statelock.py). It is an empty file of dawnr's own, so a folder holding it is still dawnr's.
    _home, data, env, _default = forget_place(tmp_path)
    locked, linked, folder = tmp_path / 'locked', tmp_path / 'linked', tmp_path / 'folder'
    for state in (locked, linked, folder):
        journal_a_change(state)
    (locked / '.lock').write_bytes(b'')                                       # empty, as the journal's writes leave it
    for state in (linked, folder):
        (state / '.lock').unlink(missing_ok=True)                             # remove the real one, then replace it
    (tmp_path / 'theirs.txt').write_text('my own file\n')
    (linked / '.lock').symlink_to(tmp_path / 'theirs.txt')                    # a link there is not dawnr's file
    (folder / '.lock').mkdir()                                                # a folder there is not dawnr's file
    (data / 'state-folders').write_text(f'{locked}\n{linked}\n{folder}\n')
    before = {str(top): snapshot(top) for top in (linked, folder)}
    got = forget(env)
    assert got.returncode == 0, got.stderr
    assert f'erased {locked}' in got.stdout.splitlines(), got.stdout
    assert not os.path.lexists(locked)
    for kept in (linked, folder):
        assert f'kept {kept}: it does not look like a dawnr state folder' in got.stdout.splitlines(), got.stdout
    assert {str(top): snapshot(top) for top in (linked, folder)} == before
    assert (tmp_path / 'theirs.txt').read_text() == 'my own file\n'


# `dawnr triage` puts t/triage.py behind the launcher. Findings go through caller counting, the domain gate and the
# named rules first; a model is asked only about what R4 showed, and runs whenever a provider is configured
# unless the person gives --no-model.

@pytest.mark.parametrize('args', [['help', 'triage'], ['triage', '--help']])
def test_the_help_for_triage_names_its_options_and_never_starts_the_gateway(tmp_path, args):
    data = tmp_path / 'data'
    data.mkdir()
    marker = tmp_path / 'configuration-was-read'
    (data / 'env').write_text('touch ' + shlex.quote(str(marker)) + '\nexit 99\n')
    result = subprocess.run(['bash', str(ROOT/'bin/dawnr'), *args], input='', text=True, capture_output=True,
                            env={**os.environ, 'DAWNR_HOME': str(data)}, timeout=5)
    assert result.returncode == 0, result.stderr
    assert 'Usage: dawnr triage' in result.stdout
    for option in ('--project', '--domain', '--no-model', '--mark'):
        assert option in result.stdout, option
    assert not marker.exists() and not (data / 'run').exists()


def triage_place(tmp_path, python=None):
    """(data folder, environment) for one run of `dawnr triage`; the launcher's settings name `python`, or the real one."""
    data = tmp_path / 'data'
    data.mkdir(exist_ok=True)
    (data / 'env').write_text(f'DAWNR_PYTHON={shlex.quote(str(python or sys.executable))}\n'
                              f'DAWNR_REPO={shlex.quote(str(ROOT))}\n')
    env = {k: v for k, v in os.environ.items() if not k.startswith('DAWNR_')}
    env.update(DAWNR_HOME=str(data))
    return data, env


def fake_python(tmp_path):
    python = tmp_path / 'python'
    python.write_text(FAKE_PYTHON)
    python.chmod(0o755)
    return python


def test_triage_mark_writes_under_the_data_folder_without_a_model(tmp_path):
    import json
    data, env = triage_place(tmp_path)
    env['DAWNR_MODEL_PORT'] = '9'     # nothing answers here: a gateway start would fail the run
    result = subprocess.run(['bash', str(ROOT/'bin/dawnr'), 'triage', '--mark', 'scan:x@y:f', 'useful', '--why', 'a maintainer fixed it'],
                            cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    lines = (data / 'taste' / 'marks.jsonl').read_text(encoding='utf-8').splitlines()
    assert len(lines) == 1
    line = json.loads(lines[0])
    assert (line['format'], line['id'], line['value'], line['why']) == ('dawnr-taste-mark/1', 'scan:x@y:f', 'useful', 'a maintainer fixed it')
    assert not (data / 'run' / 'model-gateway.pid').exists()


def triage_run(tmp_path, port, provider, *extra):
    """Run `dawnr triage scans --project proj ...` with the fake Python; (result, the argv t/triage.py got, whether the gateway was started)."""
    data, env = triage_place(tmp_path, fake_python(tmp_path))
    record = tmp_path / 'argv.txt'
    env.update(DAWNR_TEST_RECORD=str(record), DAWNR_MODEL_PORT=str(port))
    if provider:
        (data / 'providers.json').write_text('{}')
    (tmp_path / 'scans').mkdir(exist_ok=True)
    (tmp_path / 'proj').mkdir(exist_ok=True)
    (tmp_path / 'proj.json').write_text('{}')
    result = subprocess.run(['bash', str(ROOT/'bin/dawnr'), 'triage', 'scans', '--project', 'proj', *extra], cwd=tmp_path,
                            env=env, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return result, record.read_text().splitlines(), (data / 'run' / 'model-gateway.pid').exists()


def test_triage_with_a_provider_and_no_option_asks_the_gateway_and_passes_the_model_and_the_student(tmp_path, gateway_health):
    # t/PREDICT-2026-12-17-taste-filter.md, amendment: the model runs whenever a provider is configured.
    result, argv, _ = triage_run(tmp_path, gateway_health, True, '--domain', 'proj.json', '--json', 'out/report.json')
    assert argv[0] == 't/triage.py'
    assert argv[1:3] == [str(tmp_path / 'scans'), str(tmp_path / 'proj')], argv
    assert argv[argv.index('--domain') + 1] == str(tmp_path / 'proj.json')
    assert argv[argv.index('--json') + 1] == str(tmp_path / 'out' / 'report.json')
    assert '--model' in argv and '--no-model' not in argv
    assert argv[argv.index('--student') + 1] == f'127.0.0.1:{gateway_health}'
    assert 'no model provider' not in result.stderr


def test_triage_with_a_provider_and_no_model_runs_on_its_rules_alone_and_starts_nothing(tmp_path):
    # Port 9 answers nothing, so a gateway start would fail the run.
    result, argv, started = triage_run(tmp_path, 9, True, '--no-model')
    assert '--no-model' in argv and '--model' not in argv and '--student' not in argv
    assert 'no model provider' not in result.stderr
    assert not started


def test_triage_with_no_provider_and_no_option_says_so_and_runs_on_its_rules_alone(tmp_path):
    result, argv, started = triage_run(tmp_path, 9, False)
    assert 'dawnr: no model provider; triage runs on its rules alone\n' in result.stderr
    assert '--no-model' in argv and '--model' not in argv and '--student' not in argv
    assert not started


def test_triage_with_model_and_no_provider_says_so_and_runs_on_its_rules_alone(tmp_path):
    result, argv, started = triage_run(tmp_path, 9, False, '--model')
    assert 'dawnr: no model provider; triage runs on its rules alone\n' in result.stderr
    assert '--no-model' in argv and '--model' not in argv and '--student' not in argv
    assert not started


def test_triage_with_no_model_and_no_provider_runs_on_its_rules_alone_without_a_word(tmp_path):
    result, argv, started = triage_run(tmp_path, 9, False, '--no-model')
    assert 'no model provider' not in result.stderr
    assert '--no-model' in argv and '--student' not in argv
    assert not started


def test_triage_takes_model_and_no_model_and_the_last_of_the_two_options_wins(tmp_path, gateway_health):
    result, argv, _ = triage_run(tmp_path, gateway_health, True, '--model')
    assert '--model' in argv and '--student' in argv and '--no-model' not in argv
    result, argv, _ = triage_run(tmp_path, gateway_health, True, '--no-model', '--model')
    assert '--model' in argv and '--student' in argv and '--no-model' not in argv
    result, argv, _ = triage_run(tmp_path, gateway_health, True, '--model', '--no-model')
    assert '--no-model' in argv and '--student' not in argv and '--model' not in argv


def test_triage_needs_a_scan_and_a_project(tmp_path):
    data, env = triage_place(tmp_path, fake_python(tmp_path))
    for args in (['triage'], ['triage', 'scans'], ['triage', 'scans', '--project']):
        result = subprocess.run(['bash', str(ROOT/'bin/dawnr'), *args], cwd=tmp_path, env=env, capture_output=True,
                                text=True, timeout=60)
        assert result.returncode == 2 and 'usage: dawnr triage' in result.stderr, (args, result.stderr)


def test_a_file_option_written_with_an_equals_sign_is_the_callers_path_too(tmp_path):
    # dawnr runs the Python from its own checkout, so `--json=report.json` wrote the report there and `--spec=my.t`
    # was looked for there
    text = (ROOT/'bin/dawnr').read_text(encoding='utf-8')
    parts = [next(line for line in text.splitlines() if line.startswith('abspath()')),
             text[text.index('own_paths() {'):text.index('gateway_up() {')]]
    script = '\n'.join(parts) + '\nown_paths "$@"; printf "%s\\n" "${ARGS[@]}"'
    def run(*args):
        return subprocess.run(['bash', '-c', script, 'x', *args], cwd=tmp_path, capture_output=True, text=True, timeout=5)
    here = run('--json', 'a b.json').stdout.splitlines()[1].removesuffix('/a b.json')
    for option in ('--json', '--spec', '--save', '--save-t', '--save-python', '--certificate'):
        assert run(f'{option}=a=b.json', '--test=x').stdout.splitlines() == [option, f'{here}/a=b.json', '--test=x']
    assert run('--json=/tmp/x').stdout.splitlines() == ['--json', '/tmp/x']
    empty = run('--json=')
    assert empty.returncode == 2 and '--json needs a file name' in empty.stderr


def test_every_command_the_help_lists_has_help_of_its_own(tmp_path):
    env = {**os.environ, 'DAWNR_HOME': str(tmp_path/'missing')}
    result = subprocess.run(['bash', str(ROOT/'bin/dawnr'), 'help', 'version'], input='', env=env, capture_output=True, text=True, timeout=5)
    assert result.returncode == 0 and 'Usage: dawnr version' in result.stdout, result.stderr
