"""The README's claims hold. The script that checks them was red on five of nineteen for weeks, because nothing ran it
(found 2026-12-19). A fixed list of checks is worth what its last run is worth, so the tests run it."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import verify_claims  # noqa: E402


def test_every_checked_claim_of_the_readme_holds(capsys):
    verify_claims.RESULTS.clear()
    assert verify_claims.main() == 0, capsys.readouterr().out


def test_the_trainer_is_the_table_and_what_it_imports_and_not_the_tools_beside_it():
    names = {p.name for p in verify_claims.trainer_files()}
    assert {"train.py", "ingest.py", "chat_pane.py"} <= names
    assert not names & {"model_gateway.py", "bedrock_proxy.py", "dawnr_cli.py"}


def test_an_import_inside_a_function_is_not_needed_to_load_the_file(tmp_path):
    f = tmp_path / "x.py"
    f.write_text("import json\ntry:\n    import zzz\nexcept ImportError:\n    zzz = None\ndef g():\n    from yyy.a import b\n")
    assert verify_claims.imported(f) == {"json": True, "zzz": True, "yyy": False}
