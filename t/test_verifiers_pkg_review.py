import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

# Nine findings of the review on the verifier package (run_tree, the group reaper, flake_check, the run lock) and one on kernel discovery, each reproduced before its fix.


def test_timeout_kills_other_process_groups_before_draining():
    import subprocess
    import sys
    import time
    import verifiers as v
    if not sys.platform.startswith('linux'):
        return
    code = "import os,subprocess,sys,time; subprocess.Popen([sys.executable,'-c','import time; time.sleep(3)'], preexec_fn=os.setpgrp); time.sleep(30)"
    start = time.monotonic()
    try:
        v.run_tree([sys.executable, '-c', code], timeout=0.2)
    except subprocess.TimeoutExpired:
        pass
    else:
        raise AssertionError('expected TimeoutExpired')
    assert time.monotonic() - start < 1.5, 'timeout waited for the surviving descendant'


def _leader(folder, then, streams=''):
    """A command whose program starts a child that lives a minute, writes the child's pid down and goes on with
    `then`; and a function that waits for that child to be gone."""
    import time
    import proc
    note = Path(folder) / 'pid'
    code = (f"import subprocess,sys,time; p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']{streams}); "
            f"open({str(note)!r},'w').write(str(p.pid)); {then}")

    def child_gone():
        pid = int(note.read_text())
        end = time.monotonic() + 5
        while proc.alive(pid) and time.monotonic() < end:
            time.sleep(0.05)
        return not proc.alive(pid)
    return [sys.executable, '-c', code], child_gone


def test_the_time_limit_ends_the_prover_and_its_child():
    import subprocess
    import tempfile
    import time
    import verifiers as v
    with tempfile.TemporaryDirectory() as folder:
        cmd, child_gone = _leader(folder, 'time.sleep(60)')
        start = time.monotonic()
        try:
            v.run_tree(cmd, timeout=10)
        except subprocess.TimeoutExpired:
            pass
        else:
            raise AssertionError('expected TimeoutExpired')
        # the wait after the kill has its own 5 s limit; reaching it means something was left alive
        assert time.monotonic() - start < 14, 'the limit passed and the prover went on'
        assert child_gone(), 'the child outlived the limit'


def _joining(join):
    """Patch ctypes so that `join(real, *args)` stands in for the call that joins a process to its job."""
    import ctypes
    from unittest.mock import patch
    real = ctypes.WinDLL

    class Kernel32:
        def __init__(self):
            self.dll = real('kernel32')

        def __getattr__(self, name):
            call = getattr(self.dll, name)
            return (lambda *args: join(call, *args)) if name == 'AssignProcessToJobObject' else call
    return patch.object(ctypes, 'WinDLL', lambda name, **k: Kernel32() if name == 'kernel32' else real(name, **k))


def test_a_child_started_at_once_is_not_missed():
    import tempfile
    import time
    import verifiers as v
    if sys.platform != 'win32':
        return

    def late(real, *args):
        time.sleep(2)
        return real(*args)
    with tempfile.TemporaryDirectory() as folder, _joining(late):
        cmd, child_gone = _leader(folder, 'sys.exit(3)',
                                  ',stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL')
        assert v.run_tree(cmd, timeout=30).returncode == 3
        assert child_gone(), 'a child started before the prover joined its job outlived it'


def test_the_limit_holds_without_a_job():
    import subprocess
    import tempfile
    import verifiers as v
    if sys.platform != 'win32':
        return
    with tempfile.TemporaryDirectory() as folder, _joining(lambda real, *args: 0):
        cmd, child_gone = _leader(folder, 'time.sleep(60)')
        try:
            v.run_tree(cmd, timeout=10)
        except subprocess.TimeoutExpired:
            pass
        else:
            raise AssertionError('expected TimeoutExpired')
        assert child_gone(), 'the child outlived the limit'


def test_an_interrupt_while_starting_leaves_nothing():
    import subprocess
    import time
    from unittest.mock import patch
    import verifiers.windows as w
    if sys.platform != 'win32':
        return
    started = []
    real_popen = subprocess.Popen

    def popen(*args, **kw):
        started.append(real_popen(*args, **kw))
        return started[-1]

    def interrupted(real, *args):
        raise KeyboardInterrupt
    with patch.object(w.subprocess, 'Popen', popen), _joining(interrupted):
        try:
            w.start([sys.executable, '-c', 'import time; time.sleep(60)'])
        except KeyboardInterrupt:
            pass
        else:
            raise AssertionError('expected KeyboardInterrupt')
    end = time.monotonic() + 5
    while started[0].poll() is None and time.monotonic() < end:
        time.sleep(0.05)
    assert started[0].poll() is not None, 'the interrupted start left its process'


def test_run_tree_when_the_package_is_imported_from_the_root():
    import subprocess
    root = Path(__file__).resolve().parent.parent
    code = "import sys, t.verifiers as v; print(v.run_tree([sys.executable, '-c', 'pass'], timeout=30).returncode)"
    done = subprocess.run([sys.executable, '-B', '-c', code], cwd=root, capture_output=True, text=True, timeout=60)
    assert done.stdout.strip() == '0', done.stderr


def test_a_prover_that_exits_leaves_no_child():
    import tempfile
    import verifiers as v
    with tempfile.TemporaryDirectory() as folder:
        cmd, child_gone = _leader(folder, 'sys.exit(3)',
                                  ',stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL')
        assert v.run_tree(cmd, timeout=30).returncode == 3
        assert child_gone(), 'the child outlived the prover'


def test_normal_return_without_posix_killpg():
    import sys
    from types import SimpleNamespace
    from unittest.mock import patch
    import verifiers as v
    no_groups = SimpleNamespace(name='other', path=SimpleNamespace(isdir=lambda p: False))
    with patch.object(v, 'os', no_groups), patch.object(v, '_LIVE_GROUPS', set()):
        result = v.run_tree([sys.executable, '-c', 'pass'], timeout=5)
    assert result.returncode == 0


def test_explicit_stdout_redirection():
    import subprocess
    import sys
    import verifiers as v
    result = v.run_tree(
        [sys.executable, '-c', "print('ok')"],
        timeout=5, capture_output=False, stdout=subprocess.PIPE, text=True)
    assert result.returncode == 0
    assert result.stdout == 'ok\n'


def test_stale_takeover_has_only_one_winner():
    import os
    import tempfile
    from pathlib import Path
    from unittest.mock import patch
    import verifiers as v
    with tempfile.TemporaryDirectory() as directory:
        dead_pid = os.getpid() + 1000000
        (Path(directory) / '.run.lock').write_text(str(dead_pid) + '\n')
        entered = False
        acquisitions = []
        def probe(pid, sig):
            nonlocal entered
            if pid != dead_pid:
                return None
            if not entered:
                entered = True
                acquisitions.append(v.acquire_run_lock(directory))
            raise ProcessLookupError()
        try:
            with patch('os.kill', side_effect=probe):
                acquisitions.append(v.acquire_run_lock(directory))
            assert sum(callable(x) for x in acquisitions) == 1
        finally:
            for acquisition in acquisitions:
                if callable(acquisition):
                    acquisition()


def test_different_source_hashes_do_not_agree():
    import os
    from pathlib import Path
    from unittest.mock import patch
    import verifiers as v
    samples = iter([
        v.Result('test', 'v1', 'a' * 64, v.Outcome.VERIFIED, ok=True),
        v.Result('test', 'v1', 'b' * 64, v.Outcome.VERIFIED, ok=True),
    ])
    with patch.dict(os.environ, {'T_CELL_SERIAL': '1'}):
        _, agreed = v.flake_check(lambda path: next(samples), Path('changing.dfy'), n=2)
    assert not agreed, 'different source snapshots were counted as repeated verification'


def test_exit_reaper_kills_other_groups_in_session():
    import os
    import signal
    import subprocess
    import sys
    import time
    from pathlib import Path
    from unittest.mock import patch
    import verifiers as v
    if not sys.platform.startswith('linux'):
        return
    code = "import os,subprocess,sys,time; p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)'], preexec_fn=os.setpgrp); print(p.pid,flush=True); time.sleep(30)"
    leader = subprocess.Popen([sys.executable, '-c', code], start_new_session=True, stdout=subprocess.PIPE, text=True)
    descendant = None
    try:
        descendant = int(leader.stdout.readline())
        def running():
            try:
                stat = Path('/proc/%d/stat' % descendant).read_text()
            except (FileNotFoundError, ProcessLookupError):  # gone before the open, or between it and the read
                return False
            return stat.rsplit(')', 1)[1].split()[0] not in ('Z', 'X')
        with patch.object(v, '_LIVE_GROUPS', {leader.pid}):
            v._kill_live_groups()
        leader.wait(timeout=3)
        deadline = time.monotonic() + 1
        while running() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert not running(), 'same-session descendant survived the reaper'
    finally:
        if descendant is not None:
            try:
                os.kill(descendant, signal.SIGKILL)
            except ProcessLookupError:
                pass
        leader.kill()
        leader.wait(timeout=3)
        leader.stdout.close()


def test_forked_worker_does_not_kill_parent_prover():
    import os
    import signal
    import subprocess
    import sys
    from unittest.mock import patch
    import verifiers as v
    if not hasattr(os, 'fork'):
        return
    prover = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'], start_new_session=True)
    try:
        with patch.object(v, '_LIVE_GROUPS', {prover.pid}):
            worker = os.fork()
            if worker == 0:
                v._kill_live_groups_and_die(signal.SIGTERM, None)
                os._exit(0)
            os.waitpid(worker, 0)
            try:
                prover.wait(timeout=0.3)
            except subprocess.TimeoutExpired:
                pass
            assert prover.poll() is None, 'worker cleanup killed a parent-owned prover'
    finally:
        prover.kill()
        prover.wait(timeout=3)


def test_windows_liveness_resource_error_fails_closed():
    import ctypes
    import os
    import sys
    import tempfile
    from pathlib import Path
    from types import SimpleNamespace
    from unittest.mock import patch
    import verifiers as v
    kernel32 = SimpleNamespace(OpenProcess=lambda *args: 0, GetLastError=lambda: 8)
    with tempfile.TemporaryDirectory() as directory:
        lock = Path(directory) / '.run.lock'
        lock.write_text(str(os.getpid()) + '\n')
        with patch.object(sys, 'platform', 'win32'), patch.object(ctypes, 'windll', SimpleNamespace(kernel32=kernel32), create=True):
            result = v.acquire_run_lock(directory)
        try:
            assert isinstance(result, str), 'inconclusive liveness error stole an active lock'
        finally:
            if callable(result):
                result()


def test_invalid_lock_encoding_is_a_named_refusal():
    import tempfile
    from pathlib import Path
    import verifiers as v
    with tempfile.TemporaryDirectory() as directory:
        lock = Path(directory) / '.run.lock'
        lock.write_bytes(b'\xff')
        result = v.acquire_run_lock(directory)
        assert isinstance(result, str)
        assert '.run.lock' in result


def test_find_rejects_directory_override():
    import os
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from unittest.mock import patch
    from verifiers.discover import find

    with TemporaryDirectory() as tmp:
        installation = Path(tmp) / 'verus'
        installation.mkdir()
        with patch.dict(os.environ, {'T_VERUS_BIN': str(installation)}):
            assert find('T_VERUS_BIN', ['verus']) is None
