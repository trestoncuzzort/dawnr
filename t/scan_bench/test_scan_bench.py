"""The scan benchmark's own controls: nothing a scan says reaches the log, and sealed records open with the private key only."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import scan_bench

SECRET = "hidden_function"

# Stands in for native_scaffold.py: it names a function on both streams, and what it does next follows the file's name.
ENGINE = '''
import json, pathlib, sys
source, out = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[sys.argv.index("--out") + 1])
print("hidden_function is a candidate", flush=True)
print("hidden_function overflowed", file=sys.stderr, flush=True)
if source.name == "crash.c":
    raise ValueError("hidden_function")
out.mkdir()
text = "{hidden_function" if source.name == "torn.c" else json.dumps({"functions": 3, "drafted": 2, "refused": [],
    "verdicts": {"complete": 1, "counterexample": 1}, "rows": [], "candidates": [{"function": "hidden_function"}]})
(out / "scan.json").write_text(text)
'''


def bench(tmp_path, monkeypatch, files):
    """One run of plan `p` over a local project, with the stand-in engine."""
    project = tmp_path / "owner" / "project.git"
    project.mkdir(parents=True)
    git = ["git", "-C", str(project), "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    for name in files:
        (project / name).write_text("int x;\n")
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "files"], check=True)
    revision = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    plans, engine = tmp_path / "plans", tmp_path / "engine"
    plans.mkdir()
    engine.mkdir()
    (engine / "native_scaffold.py").write_text(ENGINE)
    (plans / "p").write_text(f'REPO="owner/project"\nREF="{revision}"\nFILES="{" ".join(files)}"\nPREPARE="echo {SECRET}"\n')
    monkeypatch.setattr(scan_bench, "PLANS", plans)
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", f"url.{tmp_path.as_uri()}/.insteadOf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "https://github.com/")
    records = tmp_path / "records"
    status = scan_bench.main(["run", "--engine", str(engine), "--label", "l", "--plan", "p", "--part", "0", "--records", str(records)])
    return status, records


def test_the_log_has_counts_and_no_function(tmp_path, monkeypatch, capfd):
    status, records = bench(tmp_path, monkeypatch, ["a.c", "b.c", "c.c", "d.c", "crash.c"])
    shown = "".join(capfd.readouterr())
    assert status == 0
    assert SECRET not in shown
    assert "p crash.c exit 1" in shown
    assert "4 of 5 files scanned, functions 12, drafted 8, decided 8, candidates 4" in shown
    assert SECRET in (records / "p" / "scan-crash_c.txt").read_text()
    assert json.loads((records / "p" / "scan-a_c" / "scan.json").read_text())["candidates"]


def test_a_few_files_have_no_verdict_counts_in_the_log(tmp_path, monkeypatch, capfd):
    assert bench(tmp_path, monkeypatch, ["a.c"])[0] == 0
    shown = "".join(capfd.readouterr())
    assert "1 of 1 files scanned, functions 3, drafted 2 (decided and candidates are in the sealed records only" in shown
    assert "candidates 1" not in shown and "decided 2" not in shown


def test_an_error_prints_its_kind_and_not_its_text(tmp_path, monkeypatch, capfd):
    status, records = bench(tmp_path, monkeypatch, ["torn.c"])
    shown = "".join(capfd.readouterr())
    assert status == 1
    assert "run stopped by JSONDecodeError" in shown
    assert SECRET not in shown and "Traceback" not in shown
    assert "Traceback" in (records / "jobs" / "p-0" / "error.txt").read_text()


def test_the_plans_hold_variables_only_and_every_file_is_in_one_job():
    for path in scan_bench.PLANS.iterdir():
        assert not [line for line in path.read_text().splitlines() if line.split("=")[0] not in
                    ("REPO", "REF", "FILES", "INCLUDES", "DEFINES", "PREPARE", "MACHINE", "PARTS")]
        plan = scan_bench.read_plan(path.name)
        files, parts = plan["FILES"].split(), [job["part"] for job in scan_bench.matrix([path.name])]
        assert len(plan["REF"]) == 40
        assert sorted(name for part in parts for name in files[part::len(parts)]) == sorted(files)


@pytest.mark.skipif(shutil.which("openssl") is None, reason="needs openssl")
def test_sealed_records_open_with_the_private_key(tmp_path, capfd):
    def openssl(*arguments):
        subprocess.run(["openssl", *map(str, arguments)], check=True, stdin=subprocess.DEVNULL, capture_output=True)
    records, sealed = tmp_path / "records", tmp_path / "sealed"
    records.mkdir()
    (records / "scan.json").write_text(SECRET)
    openssl("genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", tmp_path / "private")
    openssl("pkey", "-in", tmp_path / "private", "-pubout", "-out", tmp_path / "public")
    assert scan_bench.main(["seal", "--records", str(records), "--out", str(sealed), "--key", str(tmp_path / "public")]) == 0
    assert SECRET not in "".join(capfd.readouterr())
    assert sorted(path.name for path in sealed.iterdir()) == ["key.enc", "records.enc"]
    assert (sealed / "records.enc").stat().st_size % scan_bench.PAD in (0, 16)      # 16: openssl's own header
    openssl("pkeyutl", "-decrypt", "-inkey", tmp_path / "private", "-pkeyopt", "rsa_padding_mode:oaep", "-in", sealed / "key.enc", "-out", tmp_path / "key")
    assert len((tmp_path / "key").read_text().strip()) == 64
    openssl("enc", "-d", "-aes-256-ctr", "-pbkdf2", "-pass", f"file:{tmp_path / 'key'}", "-in", sealed / "records.enc", "-out", tmp_path / "plain")
    with tarfile.open(tmp_path / "plain") as archive:
        assert archive.extractfile("./scan.json").read().decode() == SECRET
