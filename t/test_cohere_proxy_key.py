"""Where t/recipes/cohere_proxy.py takes Cohere's key from: COHERE_API_KEY when it is set, so a machine can keep the
key in the proxy's own environment and out of every file; the key file only when the environment has none."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "recipes"))
import cohere_proxy as proxy


def _server(tmp_path):
    return proxy.Server(("127.0.0.1", 0), "command-a-03-2025", 0, 1, str(tmp_path / "proxy.jsonl"), 1.0, "test")


def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))


def test_key_from_the_environment_with_no_key_file(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch)
    monkeypatch.setenv("COHERE_API_KEY", "  key-from-env\n")
    server = _server(tmp_path)
    try:
        assert server.key == "key-from-env"
    finally:
        server.server_close()


def test_key_file_when_the_environment_has_none(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch)
    monkeypatch.delenv("COHERE_API_KEY", raising=False)
    (tmp_path / ".config" / "cohere").mkdir(parents=True)
    (tmp_path / ".config" / "cohere" / "api_key").write_text("key-from-file\n", encoding="utf-8")
    server = _server(tmp_path)
    try:
        assert server.key == "key-from-file"
    finally:
        server.server_close()


def test_an_empty_environment_value_falls_back_to_the_file(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch)
    monkeypatch.setenv("COHERE_API_KEY", "   ")
    (tmp_path / ".config" / "cohere").mkdir(parents=True)
    (tmp_path / ".config" / "cohere" / "api_key").write_text("key-from-file\n", encoding="utf-8")
    server = _server(tmp_path)
    try:
        assert server.key == "key-from-file"
    finally:
        server.server_close()
