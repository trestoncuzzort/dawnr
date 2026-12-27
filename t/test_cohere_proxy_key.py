"""Where t/recipes/cohere_proxy.py takes Cohere's key from: COHERE_API_KEY when it is set, so a machine can keep the
key in the proxy's own environment and out of every file; the key file only when the environment has none. A key
that could not be sent as a header is refused at the start, by where it came from and never by its value."""
from pathlib import Path
import sys

import pytest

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


def test_the_environment_wins_over_the_key_file(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch)
    monkeypatch.setenv("COHERE_API_KEY", "key-from-env")
    (tmp_path / ".config" / "cohere").mkdir(parents=True)
    (tmp_path / ".config" / "cohere" / "api_key").write_text("key-from-file\n", encoding="utf-8")
    server = _server(tmp_path)
    try:
        assert server.key == "key-from-env"
    finally:
        server.server_close()


def test_a_key_with_a_line_break_inside_is_refused_and_never_shown(tmp_path, monkeypatch):
    # http.client refuses such a header with an error that quotes the whole value, and the proxy logs a failed call's
    # error and sends it back, so the key would land in the log
    _home(tmp_path, monkeypatch)
    monkeypatch.setenv("COHERE_API_KEY", "first-half\nsecond-half")
    with pytest.raises(SystemExit) as stop:
        _server(tmp_path)
    assert "COHERE_API_KEY" in str(stop.value)
    assert "first-half" not in str(stop.value) and "second-half" not in str(stop.value)


def test_a_key_file_with_two_lines_is_refused_and_never_shown(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch)
    monkeypatch.delenv("COHERE_API_KEY", raising=False)
    (tmp_path / ".config" / "cohere").mkdir(parents=True)
    (tmp_path / ".config" / "cohere" / "api_key").write_text("key-one\nkey-two\n", encoding="utf-8")
    with pytest.raises(SystemExit) as stop:
        _server(tmp_path)
    assert "~/.config/cohere/api_key" in str(stop.value)
    assert "key-one" not in str(stop.value) and "key-two" not in str(stop.value)


def test_the_first_charge_makes_the_ledger_folder(tmp_path, monkeypatch):
    # on a machine where ~/.config/cohere did not exist yet, the first answer crashed the proxy with
    # FileNotFoundError, after the call it should have counted was already paid for
    import json
    import os
    import stat
    _home(tmp_path, monkeypatch)
    monkeypatch.setenv("COHERE_API_KEY", "key-from-env")
    ledger = tmp_path / ".config" / "cohere" / "ledger.jsonl"
    monkeypatch.setattr(proxy, "LEDGER", str(ledger))
    server = _server(tmp_path)
    try:
        server.charge(0.25, {"input_tokens": 1})
        assert json.loads(ledger.read_text(encoding="utf-8"))["usd"] == 0.25
        assert server.spent == 0.25
        if os.name == "posix":                      # the folder also holds the key file: only its owner may read it
            assert stat.S_IMODE(ledger.parent.stat().st_mode) == 0o700
    finally:
        server.server_close()
