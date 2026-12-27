"""dawnr_agent/shell.py: any command run for real over an overlay, in the sandbox; its changes asked for and applied
through the journal. These run where bubblewrap can mount an overlay (Linux 5.11+, bubblewrap 0.8+) and skip elsewhere."""
import os
import shutil
from pathlib import Path

import pytest

from locallm import dawnr_cli as cli


def agent_in(tmp_path, approve=True, **files):
    work = tmp_path / "work"
    work.mkdir()
    for name, text in files.items():
        (work / name).parent.mkdir(parents=True, exist_ok=True)
        (work / name).write_text(text)
    asked = []

    def approver(name, arguments, why):
        asked.append(why)
        return approve
    cfg = {"offline": True, "permissions": {},
           "agent": {"roots": [{"name": "here", "path": str(work), "mode": "write"}], "state": str(tmp_path / "state"), "shell": True}}
    harness, agent = cli.build_agent(cfg, approver=approver)
    if agent.shell is None:
        harness.close()
        pytest.skip("no overlay sandbox here: " + "; ".join(p for p in harness.problems if p.startswith("shell")))
    return work, harness, agent, asked


pytestmark = pytest.mark.skipif(shutil.which("bwrap") is None, reason="bubblewrap is not installed")


@pytest.fixture(autouse=True, params=["overlay", "copy"])
def mode(request, monkeypatch):
    """Every test twice: over an overlay (bubblewrap 0.11 and newer) and over a copy of the folder (older ones)."""
    monkeypatch.setenv("DAWNR_SH_MODE", request.param)
    return request.param


def test_a_command_that_changes_nothing_is_a_read_and_runs_unasked(tmp_path):
    work, harness, agent, asked = agent_in(tmp_path, **{"a.txt": "one\n", "b.txt": "two\n"})
    with harness:
        r = harness.call("sh", {"command": "cat a.txt b.txt | wc -l; ls"})
    assert not r.is_error and r.text.startswith("exit 0\n2\n") and "a.txt" in r.text and asked == []
    assert r.trust == "untrusted" and agent.ops.journal.entries() == [] and os.listdir(tmp_path / "state" / "sh") == []


def test_two_sessions_running_one_command_in_the_same_millisecond_each_get_a_scratch_folder_of_their_own(tmp_path, monkeypatch):
    # Two sessions share a state folder, so each run's scratch folder is named so that no other run can get it.
    # The same command started in the same millisecond would otherwise get the same name, and then the second run's
    # mkdir would fail (overlay) or both runs would fill one folder (copy).
    import sys
    import time as real_time
    work, harness, agent, asked = agent_in(tmp_path, **{"a.txt": "one\n"})
    shell_mod = sys.modules[type(agent.shell).__module__]          # the module the agent itself imported
    frozen = type("Clock", (), {name: getattr(real_time, name) for name in dir(real_time) if not name.startswith("__")})
    frozen.time = staticmethod(lambda: 1234.567)
    monkeypatch.setattr(shell_mod, "time", frozen)
    command = {"command": "echo more >> a.txt"}
    with harness:
        first = agent.shell.run(command)
        agent.shell.runs.clear()                     # a second session's shell has none of this session's runs
        second = agent.shell.run(command)
        try:
            assert first.id == second.id             # same command, same run id (the folder name starts with it)
            assert first.scratch != second.scratch
            assert Path(first.scratch).name.startswith(first.id + "-1234567-")
            assert Path(first.scratch).is_dir() and Path(second.scratch).is_dir()
            assert sorted(os.listdir(tmp_path / "state" / "sh")) == sorted([Path(first.scratch).name, Path(second.scratch).name])
            assert [c.kind for c in first.changes] == [c.kind for c in second.changes] and first.changes
        finally:
            shell_mod._force_remove(first.scratch)
            shell_mod._force_remove(second.scratch)
    assert os.listdir(tmp_path / "state" / "sh") == []


def test_what_a_command_changed_is_the_reason_it_is_asked_for_and_no_means_the_folder_is_as_it_was(tmp_path):
    work, harness, agent, asked = agent_in(tmp_path, approve=False, **{"a.txt": "one\n", "b.txt": "two\n"})
    with harness:
        r = harness.call("sh", {"command": "mv a.txt renamed.txt && echo x >> b.txt && mkdir new"})
    assert asked == ["it would change 4: new folder here/new; change here/b.txt; create here/renamed.txt; remove here/a.txt"]
    assert sorted(os.listdir(work)) == ["a.txt", "b.txt"] and (work / "b.txt").read_text() == "two\n"
    assert agent.ops.journal.entries() == [] and r.is_error


def test_approved_the_changes_are_applied_through_the_journal_and_go_back_together(tmp_path):
    work, harness, agent, asked = agent_in(tmp_path, **{"a.txt": "one\n", "b.txt": "two\n", "old/c.txt": "three\n"})
    with harness:
        r = harness.call("sh", {"command": "mv a.txt renamed.txt && echo x >> b.txt && mkdir -p sub/deep && printf '#!/bin/sh\\n' > sub/deep/run.sh"
                                           " && chmod +x sub/deep/run.sh && mv old gone && unlink gone/c.txt && rmdir gone"})
        assert not r.is_error and "Applied " in r.text and len(asked) == 1
        assert sorted(str(p.relative_to(work)) for p in work.rglob("*")) == ["b.txt", "renamed.txt", "sub", "sub/deep", "sub/deep/run.sh"]
        assert (work / "b.txt").read_text() == "two\nx\n" and (work / "renamed.txt").read_text() == "one\n"
        assert os.access(work / "sub/deep/run.sh", os.X_OK)
        rows = agent.ops.journal.entries()
        assert len({row["group"] for row in rows}) == 1 and {row["action"] for row in rows} == {"mkdir", "rmdir", "sh"}
        said = cli.undo(agent)                                  # the person's /undo: the whole command, last change first
        assert "not undone" not in said
        assert sorted(str(p.relative_to(work)) for p in work.rglob("*")) == ["a.txt", "b.txt", "old", "old/c.txt"]
        assert (work / "b.txt").read_text() == "two\n" and (work / "old/c.txt").read_text() == "three\n"
        assert cli.undo(agent) == "nothing to undo"


def test_what_undo_puts_back_has_the_permissions_it_had(tmp_path):
    """A private file came back readable by everyone and a script came back not runnable, both called "restored"."""
    work, harness, agent, _asked = agent_in(tmp_path, **{"run.sh": "#!/bin/sh\n", "key.txt": "k\n", "d/in.txt": "x\n", "late.sh": "echo\n"})
    was = {"run.sh": 0o755, "key.txt": 0o600, "d": 0o700, "d/in.txt": 0o640, "late.sh": 0o640}

    def modes(names):
        return {name: (work / name).stat().st_mode & 0o777 for name in names}
    for name, bits in was.items():
        (work / name).chmod(bits)
    with harness:
        r = harness.call("sh", {"command": "rm run.sh key.txt && rm -r d && chmod 755 late.sh"})
        assert not r.is_error and os.listdir(work) == ["late.sh"] and modes(["late.sh"]) == {"late.sh": 0o755}
        assert "not undone" not in cli.undo(agent)
    assert modes(was) == was


def test_a_folder_a_command_makes_has_the_permissions_the_command_gave_it(tmp_path):
    work, harness, agent, _asked = agent_in(tmp_path, **{"a.txt": "one\n"})
    with harness:
        r = harness.call("sh", {"command": "mkdir -m 700 private && cp a.txt private/ && mkdir shut && cp a.txt shut/ && chmod 500 shut"})
        assert not r.is_error, r.text
        assert [(work / d).stat().st_mode & 0o777 for d in ("private", "shut")] == [0o700, 0o500]
        assert (work / "shut" / "a.txt").read_text() == "one\n"
        (work / "shut").chmod(0o700)
        assert "not undone" not in cli.undo(agent) and os.listdir(work) == ["a.txt"]


def test_the_command_cannot_reach_the_network_write_outside_the_folder_or_read_a_secret(tmp_path, monkeypatch):
    # the sandbox puts an empty /tmp over the real one, so the pretend home is made beside the real one
    import tempfile
    base = Path(tempfile.mkdtemp(prefix=".dawnr-shell-test-", dir=os.path.expanduser("~")))
    try:
        home, outside = base / "home", base / "outside.txt"
        (home / ".ssh").mkdir(parents=True)
        (home / ".ssh" / "id").write_text("PRIVATE KEY\n")
        (base / "vault").mkdir()                                # a secret folder kept elsewhere, with a link to it
        (base / "vault" / "key").write_text("PRIVATE GPG KEY\n")
        os.symlink(base / "vault", home / ".gnupg")
        (home / "notes.txt").write_text("not a secret\n")
        outside.write_text("mine\n")
        monkeypatch.setenv("HOME", str(home))
        work, harness, agent, asked = agent_in(tmp_path, **{"a.txt": "one\n"})
        with harness:
            r = harness.call("sh", {"command": f"echo hacked > {outside} ; cat {home}/.s*/id ; ls {home}/.s* ; cat {home}/notes.txt ; "
                                               "python3 -c \"import urllib.request; urllib.request.urlopen('http://93.184.216.34', timeout=3)\" ; echo end"})
            named = harness.call("sh", {"command": f"ls -la {home}/.ssh/ || echo 'No SSH keys'"})
            linked = harness.call("sh", {"command": f"cat {base}/vault/key {home}/.gn*/key; ls {base}/vault"})
        assert outside.read_text() == "mine\n" and "Read-only file system" in r.text      # the rest of the disk is read-only
        assert "PRIVATE KEY" not in r.text and "not a secret" in r.text                    # read, but for the secret folders,
        assert "hidden-by-dawnr" in r.text                                                  # which are seen to be hidden, not empty
        assert "end" in r.text and "unreachable" in r.text and asked == []                  # and there is no network
        # a line that names such a place is not run at all: its "no such file" was once reported as "you have no keys"
        assert named.is_error and "names `.ssh`, a place where secrets are kept" in named.text and "No SSH keys" not in named.text
        assert "PRIVATE GPG KEY" not in linked.text and "hidden-by-dawnr" in linked.text       # hidden where the link leads
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_what_a_tool_writes_into_its_own_cache_is_not_a_change_and_removing_a_cache_still_is(tmp_path):
    work, harness, agent, asked = agent_in(tmp_path, **{"mod.py": "def f():\n    return 1\n", "t.py": "from mod import f\nprint('OK', f())\n"})
    with harness:
        r = harness.call("sh", {"command": "python3 t.py"})        # python writes __pycache__/mod.*.pyc as it imports
        assert r.text.startswith("exit 0\nOK 1") and asked == [] and sorted(os.listdir(work)) == ["mod.py", "t.py"]
        (work / "__pycache__").mkdir()
        (work / "__pycache__" / "old.pyc").write_bytes(b"x")
        r = harness.call("sh", {"command": "rm -r __pycache__ && echo kept > notes.txt"})
    assert len(asked) == 1 and "remove here/__pycache__/old.pyc" in asked[0] and "create here/notes.txt" in asked[0], asked
    assert sorted(os.listdir(work)) == ["mod.py", "notes.txt", "t.py"]


def test_a_command_about_the_running_computer_is_sent_to_sysinfo_and_the_sandboxs_walls_are_named(tmp_path):
    work, harness, agent, asked = agent_in(tmp_path, **{"a.txt": "one\n"})
    with harness:
        assert harness.call("sh", {"command": "ps aux | grep firefox"}).text.startswith("exit ")      # nowhere else to look: it runs
        agent.shell.elsewhere = "To look at the computer call `sysinfo` with this line."
        r = harness.call("sh", {"command": "ps aux | grep firefox"})
        assert r.is_error and "`ps` reports on the running computer" in r.text and r.text.endswith("call `sysinfo` with this line.")
        assert not harness.call("sh", {"command": "python3 - << 'EOF'\ntop = 1; ps = 2\nprint(top + ps)\nEOF"}).is_error
        r = harness.call("sh", {"command": "touch /etc/dawnr-test-file"})
        assert "Read-only file system" in r.text and "Only the folder can be changed from here" in r.text and asked == []


def test_long_output_comes_back_as_its_start_and_its_end_with_what_was_left_out_counted(tmp_path):
    work, harness, agent, asked = agent_in(tmp_path, **{"a.txt": "one\n"})
    with harness:
        r = harness.call("sh", {"command": "seq 1 5000; echo THE-ERROR-AT-THE-END"})
    assert len(r.text) < 4300 and r.text.startswith("exit 0\n1\n2\n") and r.text.rstrip().endswith("THE-ERROR-AT-THE-END")
    assert " lines (" in r.text and "characters) not shown]" in r.text


def test_a_secret_in_the_folder_is_not_there_for_a_command_and_is_not_taken_for_removed(tmp_path, mode):
    work, harness, agent, asked = agent_in(tmp_path, **{"a.txt": "one\n", ".env": "TOKEN=abc123\n", "keys/id_rsa": "PRIVATE\n"})
    with harness:
        assert agent.shell.mode == mode
        r = harness.call("sh", {"command": "cat .e* keys/id_r*; ls -a; echo two > b.txt"})
        assert harness.call("sh", {"command": "cat .env"}).is_error
    assert "abc123" not in r.text and "PRIVATE" not in r.text and (mode == "copy" or "hidden by dawnr" in r.text)
    assert asked == ["it would change 1: create here/b.txt"]                               # and the secrets were not "removed"
    assert (work / ".env").read_text() == "TOKEN=abc123\n" and (work / "keys/id_rsa").read_text() == "PRIVATE\n" and (work / "b.txt").exists()


def test_inside_a_command_the_folder_also_answers_to_the_name_the_file_tools_give_it(tmp_path):
    work, harness, agent, asked = agent_in(tmp_path, **{"a.txt": "one\n"})
    with harness:
        r = harness.call("sh", {"command": "cat here/a.txt && mv here/a.txt here/b.txt"})
        assert not r.is_error and "one" in r.text and sorted(os.listdir(work)) == ["b.txt"]     # and that name is no change
        assert asked == ["it would change 2: create here/b.txt; remove here/a.txt"]


def test_a_socket_under_the_home_folder_cannot_be_reached_from_inside(tmp_path, monkeypatch):
    import socket
    import tempfile
    import threading
    base = Path(tempfile.mkdtemp(prefix=".dawnr-shell-test-", dir=os.path.expanduser("~")))
    try:
        home = base / "home"
        (home / "svc").mkdir(parents=True)
        path = str(home / "svc" / "agent.sock")
        server = socket.socket(socket.AF_UNIX)
        server.bind(path)
        server.listen(1)
        server.settimeout(4)
        heard = []

        def accept():
            try:
                conn, _ = server.accept()
                heard.append(conn.recv(100))
            except OSError:
                pass
        thread = threading.Thread(target=accept)
        thread.start()
        monkeypatch.setenv("HOME", str(home))
        work, harness, agent, asked = agent_in(tmp_path, **{"a.txt": "one\n"})
        with harness:
            assert agent.shell.sockets == [path]
            r = harness.call("sh", {"command": "python3 -c \"import socket; s = socket.socket(socket.AF_UNIX); "
                                               f"s.connect('{path}'); s.send(b'out'); print('CONNECTED')\""})
        thread.join()
        server.close()
        assert r.text.startswith("exit 1") and "ConnectionRefusedError" in r.text and heard == []
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_a_change_of_permissions_alone_is_applied_only_when_it_makes_a_file_executable(tmp_path):
    # chmod -x and chmod 600 were listed as changes, asked for, and reported as applied while the permissions stayed
    # as they were: apply() carries a mode over only when it makes the file executable, and the journal keeps no
    # modes (the locallm review of 2026-12-16, finding H-9). They are listed as not applied now, with why
    work, harness, agent, asked = agent_in(tmp_path, **{"run.sh": "echo hi\n", "notes.txt": "n\n", "tool.sh": "echo t\n"})
    os.chmod(work / "run.sh", 0o755)
    os.chmod(work / "notes.txt", 0o644)
    os.chmod(work / "tool.sh", 0o644)
    command = "chmod -x run.sh; chmod 600 notes.txt; chmod +x tool.sh"
    with harness:
        lines = sorted(c.line() for c in agent.shell.run({"command": command}).changes)
        assert lines[0] == "change here/tool.sh"
        assert lines[1].startswith("not applied: here/notes.txt (only its permissions changed, 644 to 600")
        assert lines[2].startswith("not applied: here/run.sh (only its permissions changed, 755 to 644")
        r = harness.call("sh", {"command": command})
    assert not r.is_error and "Applied 1 change: change here/tool.sh" in r.text and "not applied: here/run.sh" in r.text
    modes = {name: oct(os.stat(work / name).st_mode & 0o777) for name in ("run.sh", "notes.txt", "tool.sh")}
    assert modes == {"run.sh": "0o755", "notes.txt": "0o644", "tool.sh": "0o755"}


def test_a_file_or_folder_the_person_cannot_read_does_not_stop_a_command_and_is_never_written_over(tmp_path, mode):
    # over a copy, a file the person cannot read (mode 000), a folder that cannot be listed, a read-only folder with a
    # folder in it, and a command's own chmod 000 each raised PermissionError out of sh, and the run's scratch folder
    # was left behind (the locallm review of 2026-12-16, finding H-4). Root reads them all anyway
    if mode != "copy" or os.geteuid() == 0:
        pytest.skip("over a copy, run as someone other than root")
    work, harness, agent, asked = agent_in(tmp_path, **{"a.txt": "one\n", "b.txt": "two\n", "locked.txt": "a drop box\n",
                                                        "gone.txt": "x\n", "box/in.txt": "y\n", "ro/sub/f.txt": "z\n"})
    closed = {"locked.txt": 0o000, "gone.txt": 0o000, "box": 0o000, "ro": 0o555}
    for name, bits in closed.items():
        os.chmod(work / name, bits)
    try:
        with harness:
            r = harness.call("sh", {"command": "ls; ls ro/sub; cat locked.txt"})
            assert "a.txt" in r.text and "box" in r.text and "f.txt" in r.text and "Permission denied" in r.text, r.text
            assert asked == [] and agent.ops.journal.entries() == []           # nothing changed, nothing asked
            r = harness.call("sh", {"command": "echo three > a.txt; rm -f gone.txt; chmod 000 b.txt"})
            assert not r.is_error and "Applied 1 change: change here/a.txt" in r.text, r.text
            assert "not applied: here/gone.txt" in r.text, r.text
            assert "not applied: here/b.txt (only its permissions changed, 644 to 0" in r.text, r.text
        assert os.listdir(tmp_path / "state" / "sh") == []                       # no scratch folder left behind
    finally:
        for name in closed:
            os.chmod(work / name, 0o755 if (work / name).is_dir() else 0o644)
    assert [(work / n).read_text() for n in ("a.txt", "b.txt", "locked.txt", "gone.txt", "box/in.txt")] == [
        "three\n", "two\n", "a drop box\n", "x\n", "y\n"]


def test_over_an_overlay_a_file_a_command_made_unreadable_is_judged_by_what_it_holds(tmp_path):
    # the overlay's upper folder holds what a command changed, and one it made unreadable (chmod 000) raised
    # PermissionError when it was read to compare (the review's finding H-4). Read directly here, from an upper
    # folder made by hand: an overlay needs bubblewrap 0.11, and the reading is the same however the command ran
    work, harness, agent, asked = agent_in(tmp_path, **{"a.txt": "one\n"})
    os.chmod(work / "a.txt", 0o644)
    upper = tmp_path / "upper"
    upper.mkdir()
    (upper / "a.txt").write_text("one\n")
    os.chmod(upper / "a.txt", 0o000)
    with harness:
        lines = [c.line() for c in agent.shell._read_upper(agent.shell.roots[0], str(upper))]
    assert lines == ["not applied: here/a.txt (only its permissions changed, 644 to 0; sh carries permissions over only "
                     "when they make a file executable)"]


def test_a_pipe_in_the_folder_is_not_a_change_and_does_not_have_every_command_asked_about(tmp_path):
    # over a copy, a pipe (or a socket or a device) was left out of the copy, taken for one the command had removed,
    # and listed as "not applied" after every command, so even `ls` was asked about (the review's finding H-4)
    work, harness, agent, asked = agent_in(tmp_path, **{"a.txt": "one\n"})
    os.mkfifo(work / "pipe")
    with harness:
        r = harness.call("sh", {"command": "ls"})
    assert not r.is_error and "pipe" in r.text and asked == [] and agent.ops.journal.entries() == [], r.text


def test_every_name_in_the_folder_is_searched_for_secrets_and_a_folder_too_large_to_search_is_refused(tmp_path, monkeypatch):
    # the search stopped at 50,000 names and let the rest through: a .env past them was there for a command to read
    # (the locallm review of 2026-12-16, finding H-2). Every name is searched now, and over SECRET_SCAN names no
    # command runs, rather than one over a folder searched in part. The line names neither secret: `.e?v` and a
    # name in capitals pass the check of the line, and the search must hide them
    from dawnr_agent import shell as shell_module
    many = {f"many/f{i}.txt": "" for i in range(1500)}
    work, harness, agent, asked = agent_in(tmp_path, **many, **{"zz/deep/.env": "SECRET=1\n", "zz/Id_RSA": "KEY=2\n"})
    with harness:
        monkeypatch.setattr(shell_module, "SECRET_SCAN", 1000)
        r = harness.call("sh", {"command": "cat zz/deep/.e?v zz/Id_RSA"})
        assert r.is_error and "over 1,000 files and folders" in r.text and "SECRET=1" not in r.text, r.text
        assert os.listdir(tmp_path / "state" / "sh") == []
        monkeypatch.setattr(shell_module, "SECRET_SCAN", 10_000)
        r = harness.call("sh", {"command": "cat zz/deep/.e?v zz/Id_RSA"})
    assert not r.is_error and "SECRET=1" not in r.text and "KEY=2" not in r.text, r.text
    assert r.text.count("hidden by dawnr") == 2 and asked == [], r.text


def test_the_search_for_secret_names_finds_what_the_file_tools_refuse(tmp_path):
    # the search matches each name once, against every pattern joined into one expression, and does not enter a
    # secret folder; what it finds must be what the file tools refuse (Space.secret_reason), names in capitals and
    # a pattern with a slash (matched against the whole path) included
    from dawnr_agent.paths import Target
    work = tmp_path / "work"
    names = ["a.txt", ".env", "x/.ENV.local", "x/y/Id_RSA.pub", "x/y/z.PEM", "cfg/prod/db.yml", "cfg/dev/db.yml",
             ".aws/config", "x/.Ssh/known", "x/credentials.json", "keep/notes.md", "keep/env.txt"]
    for n in names:
        (work / n).parent.mkdir(parents=True, exist_ok=True)
        (work / n).write_text("x\n")
    cfg = {"offline": True, "permissions": {},
           "agent": {"roots": [{"name": "here", "path": str(work), "mode": "write"}], "state": str(tmp_path / "state"),
                     "shell": True, "secrets": [*cli_secrets(), "cfg/prod/*"]}}
    harness, agent = cli.build_agent(cfg, approver=lambda *a: True)
    with harness:
        if agent.shell is None:
            pytest.skip("no sandbox here")
        files, dirs = agent.shell._find_secrets()
    root = agent.space.roots[0]

    def refused(path):
        return bool(agent.space.secret_reason(Target(root, tuple(os.path.relpath(path, work).split(os.sep)))))
    found = [p for p in files + dirs]
    assert all(refused(p) for p in found)
    hidden = {n for n in names if any(str(work / n) == p or str(work / n).startswith(p + os.sep) for p in found)}
    assert hidden == {n for n in names if refused(str(work / n))}
    assert hidden == {".env", "x/.ENV.local", "x/y/Id_RSA.pub", "x/y/z.PEM", "cfg/prod/db.yml", ".aws/config",
                      "x/.Ssh/known", "x/credentials.json"}


def cli_secrets() -> list:
    from dawnr_agent.paths import DEFAULT_SECRETS
    return list(DEFAULT_SECRETS)


def test_a_file_changed_before_the_apply_stops_all_of_it_and_the_same_call_runs_the_command_again(tmp_path):
    # the apply wrote a.txt, then stopped at b.txt, which the person had edited, and said "Run the command again";
    # the same call answered from the run already made, whose a.txt was now out of date, and failed the same way
    # until four other runs pushed it out (the locallm review of 2026-12-16, finding H-3)
    work, harness, agent, asked = agent_in(tmp_path, **{"a.txt": "1\n", "b.txt": "2\n"})
    command = {"command": "echo x >> a.txt; echo y >> b.txt"}
    with harness:
        agent.shell.run(command)
        (work / "b.txt").write_text("changed by the person\n")
        r = harness.call("sh", command)
        assert r.is_error and "changed since the command ran" in r.text and "nothing was applied" in r.text
        assert (work / "a.txt").read_text() == "1\n"                         # not half applied
        r = harness.call("sh", command)                                       # as the answer says
        assert not r.is_error and "Applied 2 changes" in r.text, r.text
    assert (work / "a.txt").read_text() == "1\nx\n" and (work / "b.txt").read_text() == "changed by the person\ny\n"


def test_a_file_that_moved_since_the_command_ran_stops_the_apply_and_a_link_is_never_applied(tmp_path):
    work, harness, agent, asked = agent_in(tmp_path, **{"a.txt": "one\n"})
    with harness:
        run = agent.shell.run({"command": "echo two > a.txt; ln -s /etc/passwd link"})
        assert [c.line() for c in run.changes] == ["change here/a.txt", "not applied: here/link (a link is not applied)"]
        (work / "a.txt").write_text("the person edited it meanwhile\n")
        r = harness.call("sh", {"command": "echo two > a.txt; ln -s /etc/passwd link"})
    assert r.is_error and "changed since the command ran" in r.text
    assert (work / "a.txt").read_text() == "the person edited it meanwhile\n" and not (work / "link").exists()


def test_in_a_plan_the_dry_run_is_the_run_and_a_command_after_another_change_is_sent_back(tmp_path):
    work, harness, agent, asked = agent_in(tmp_path, **{"a.txt": "one\n"})
    with harness:
        p = agent.preview("sh", {"command": "sed -i s/one/uno/ a.txt"}, {})
        assert p.error is None and "it would change 1: change here/a.txt" in p.summary and p.writes == {("here", ("a.txt",)): b"uno\n"}
        assert (work / "a.txt").read_text() == "one\n"            # the dry run ran it, over the overlay
        later = agent.preview("sh", {"command": "cat a.txt"}, {("here", ("a.txt",)): b"x"})
        assert later.error and "a plan of its own" in later.error
        assert agent.preview("sh", {"command": ""}, {}).error and agent.shell.decide({"command": "true"})[0] == "allow"


def test_a_command_may_come_again_after_something_changed_but_not_the_changing_one_straight_after_itself(tmp_path):
    from dawnr_agent import AgentLoop, Budget, ScriptedPlanner
    work, harness, agent, asked = agent_in(tmp_path, **{"a.txt": "one\n"})
    more = {"steps": [{"tool": "sh", "arguments": {"command": "echo x >> a.txt"}}]}
    look = {"steps": [{"tool": "sh", "arguments": {"command": "cat a.txt"}}]}
    with harness:
        res = AgentLoop(agent, ScriptedPlanner([look, more, look, more, more, more, look]), budget=Budget(max_rounds=10)).run("x")
    assert (res.stop, len(res.rounds), res.steps_run) == ("no progress", 6, 4) and (work / "a.txt").read_text() == "one\nx\nx\n"


def test_yes_does_not_answer_for_a_plan_that_loses_a_files_contents(tmp_path):
    import json

    def turn(command):
        return {"choices": [{"message": {"role": "assistant", "content": "", "tool_calls": [
            {"id": "c", "type": "function", "function": {"name": "sh", "arguments": json.dumps({"command": command})}}]}}]}
    wrong, worse, right = "mv c.txt b.txt && mv b.txt c.txt", "cp c.txt b.txt && cp b.txt c.txt", "cp b.txt t && mv c.txt b.txt && mv t c.txt"
    replies = [turn("mv a.txt c.txt"), {"choices": [{"message": {"content": "Renamed."}}]},
               turn(wrong), turn(worse), turn(right), {"choices": [{"message": {"content": "Swapped."}}]},
               turn(wrong), turn(wrong), {"choices": [{"message": {"content": "Swapped."}}]}]
    bodies = []
    work = tmp_path / "work"
    work.mkdir()
    (work / "a.txt").write_text("alpha\n")
    (work / "b.txt").write_text("beta\n")
    said, asked = [], []

    def ask(prompt):
        asked.append(prompt)
        return "n"
    approve = cli.plan_approver(ask, said.append, yes=True)
    harness, agent = cli.build_agent(cli.default_config(work, state=tmp_path / "state"), plan_approver=approve)
    if agent.shell is None:
        harness.close()
        pytest.skip("no overlay sandbox here")
    approve.agent = agent
    with harness:
        meter = cli.Meter(lambda url, body, timeout=0: bodies.append(body) or replies.pop(0))
        planner = cli.Planner(harness, agent, "x:1", "base", post=meter, look_first=False)
        cli.run_task(agent, planner, meter, "Rename a.txt to c.txt.", [], said.append)
        assert asked == [] and sorted(os.listdir(work)) == ["b.txt", "c.txt"]          # a rename loses nothing: --yes covers it
        # the model's wrong swap: it hears what the plan would lose before anybody is asked, and sends a right one
        cli.run_task(agent, planner, meter, "Swap b.txt and c.txt.", [], said.append)
        heard, again = bodies[3]["messages"][-1]["content"], bodies[4]["messages"][-1]["content"]
        # an order that destroys a file and then uses it is called a mistake, with the way out, and no "send it again"
        assert heard.removeprefix(cli.FROM_DAWNR).startswith("Nothing has run: the steps are in an order that destroys what here/b.txt holds now and then uses it.")
        assert "each file is moved away before another takes its name" in heard and "send exactly" not in heard
        assert again.removeprefix(cli.FROM_DAWNR).startswith("Nothing has run: the steps are in an order that destroys what here/b.txt holds now")   # a copy over it loses it as well
        assert asked == [] and (work / "b.txt").read_text() == "alpha\n" and (work / "c.txt").read_text() == "beta\n" and sorted(os.listdir(work)) == ["b.txt", "c.txt"]
        # sent again as it was, it is the person's to answer, and --yes does not answer for them
        cli.run_task(agent, planner, meter, "Swap b.txt and c.txt.", [], said.append)
        assert len(asked) == 1 and any("This removes here/b.txt and its contents are kept in no other file" in line for line in said)
        assert (work / "b.txt").read_text() == "alpha\n" and (work / "c.txt").read_text() == "beta\n"     # no: nothing ran
        # asked to remove, nothing is said twice: the request has the word for it
        assert cli.second_look(agent, type("Dry", (), {"views": []})(), "Delete b.txt.") == ""


def test_the_assistant_offers_sh_by_default_and_not_the_tools_it_replaces(tmp_path):
    work = tmp_path / "w"
    work.mkdir()
    harness, agent = cli.build_agent(cli.default_config(work, state=tmp_path / "state"), plan_approver=lambda dry: False)
    with harness:
        names = harness.visible_names()
        assert {"fs_read", "fs_write", "fs_edit", "fs_list", "fs_search"} <= set(names) and "plan" not in names and "t" not in names
        assert ("sh" in names) == (agent.shell is not None)


def test_repository_reads_work_and_metadata_changes_have_no_host_fallback(tmp_path, mode):
    import subprocess
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    work = tmp_path / "work"
    work.mkdir()
    git = lambda *a: subprocess.run(["git", "-c", "user.email=x@example.org", "-c", "user.name=x", *a], cwd=work, capture_output=True, text=True)
    git("init", "-q")
    (work / "a.py").write_text("x = 1\n")
    (work / ".env").write_text("TOKEN=abc123\n")
    git("add", "-f", "a.py", ".env")
    git("commit", "-q", "-m", "first")
    (work / "a.py").write_text("x = 2\n")
    (work / ".env").write_text("TOKEN=zzz999\n")
    (work / "b.py").write_text("y = 1\n")
    asked = []
    cfg = cli.default_config(work, state=tmp_path / "state")
    harness, agent = cli.build_agent(cfg, approver=lambda name, arguments, why: asked.append((name, arguments.get("command"))) or True)
    if agent.shell is None:
        harness.close()
        pytest.skip("no sandbox here")
    planner = cli.Planner(harness, agent, "x:1", "base", look_first=False)
    with harness:
        status = harness.call("sh", {"command": "git status --short"})
        assert status.text.startswith("exit 0\n") and " M a.py" in status.text and "?? b.py" in status.text and "here" not in status.text and asked == []
        shown = harness.call("sh", {"command": "git diff; git log -p --all | cat"}).text       # read unasked; no secret's text, old or new
        assert "+x = 2" in shown and "abc123" not in shown and "zzz999" not in shown and asked == []
        # what changes the repository is not carried out of the sandbox, in whole or in part
        for line in ("git add -A && git commit -q -m second", "git stash"):
            r = harness.call("sh", {"command": line})
            assert r.is_error and "changes the repository itself" in r.text and "not done from here" in r.text, line
        assert (work / "a.py").read_text() == "x = 2\n" and git("log", "--oneline").stdout.count("\n") == 1 and asked == []
        # A refused metadata change is never rerouted to an unsandboxed executor.
        assert planner.route("sh", "git add -A && git commit -m second") == "sh"
        assert planner.route("pc", "git log --oneline") == "pc"
        assert planner.route("sh", "git diff | head") == "sh" and planner.route("sh", "git reset --hard") == "sh"
        for line in ("git add a.py b.py && git commit -q -m second", "git reset --hard HEAD~1", "git clean -fd",
                     "git checkout -- a.py", "git push --force", "git push"):
            assert harness.call("pc", {"command": line}).is_error
        assert git("log", "--oneline").stdout.count("\n") == 1
        assert asked == [] and (work / "b.py").exists()


def test_a_loop_of_moves_that_loses_contents_is_called_an_order_mistake_and_the_right_order_runs(tmp_path):
    import json

    def turn(command):
        return {"choices": [{"message": {"role": "assistant", "content": "", "tool_calls": [
            {"id": "c", "type": "function", "function": {"name": "sh", "arguments": json.dumps({"command": command})}}]}}]}
    upwards = 'for n in 2 3 4; do mv "part-0$n.txt" "part-0$((n + 1)).txt"; done'
    downwards = 'for n in 4 3 2; do mv "part-0$n.txt" "part-0$((n + 1)).txt"; done'
    replies = [turn(upwards), turn(downwards), {"choices": [{"message": {"content": "Made room."}}]}]
    bodies = []
    work = tmp_path / "work"
    work.mkdir()
    for n in (1, 2, 3, 4):
        (work / f"part-0{n}.txt").write_text(f"part {n}\n")
    said, asked = [], []
    approve = cli.plan_approver(lambda prompt: asked.append(prompt) or "n", said.append, yes=True)
    harness, agent = cli.build_agent(cli.default_config(work, state=tmp_path / "state"), plan_approver=approve)
    if agent.shell is None:
        harness.close()
        pytest.skip("no overlay sandbox here")
    approve.agent = agent
    with harness:
        meter = cli.Meter(lambda url, body, timeout=0: bodies.append(body) or replies.pop(0))
        planner = cli.Planner(harness, agent, "x:1", "base", post=meter, look_first=False)
        cli.run_task(agent, planner, meter, "A new part 2 is coming: rename part-02.txt and every later one so that each number goes up by one.", [], said.append)
    heard = bodies[1]["messages"][-1]["content"].removeprefix(cli.FROM_DAWNR)
    # no word of the line says rm, and two files' contents would be gone: written over by a move, then moved on
    assert heard.startswith("Nothing has run: the steps are in an order that destroys what here/part-03.txt, here/part-04.txt hold now and then uses them.")
    assert asked == [] and sorted(p.name for p in work.iterdir()) == ["part-01.txt", "part-03.txt", "part-04.txt", "part-05.txt"]
    assert [(work / f"part-0{n}.txt").read_text() for n in (3, 4, 5)] == ["part 2\n", "part 3\n", "part 4\n"]
