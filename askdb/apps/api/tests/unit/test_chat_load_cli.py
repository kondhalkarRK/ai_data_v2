"""Operator CLI wire/security checks without network, passwords or database work."""

import importlib
import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def cli(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[4] / "scripts"))
    return importlib.import_module("chat_load_completeness")


@pytest.mark.parametrize(
    "command,method", [("status", "GET"), ("approve", "PUT"), ("revoke", "DELETE")]
)
def test_cli_authenticates_once_and_omits_private_inputs_from_output(
    cli, monkeypatch, capsys, command, method
):
    calls = []

    def open_response(req, timeout):
        calls.append(req)
        if len(calls) == 1:
            assert req.full_url.endswith("/auth/login")
            assert json.loads(req.data)["password"] == "PRIVATE PASSWORD"
            return io.BytesIO(b'{"user":{}}')
        assert req.get_method() == method
        assert req.full_url.endswith("/admin/chat/load-completeness")
        if method == "PUT":
            assert json.loads(req.data)["confirmAllRegions"] is True
            assert "password" not in json.loads(req.data)
        return io.BytesIO(json.dumps({
            "active": command != "revoke", "certificate": {
                "revision": "r1", "start": "2025-10-01", "end_exclusive": "2026-11-01",
                "approved_by": "PRIVATE USER", "evidence_ref": "PRIVATE EVIDENCE",
            },
        }).encode())

    monkeypatch.setattr(
        cli.request, "build_opener", lambda *args: SimpleNamespace(open=open_response)
    )
    monkeypatch.setattr(cli.getpass, "getpass", lambda _: "PRIVATE PASSWORD")
    cli.run(SimpleNamespace(
        command=command, base_url="http://localhost:8000", username="operator",
        csrf_header="X-CSRF-Token", start="2025-10-01", end_exclusive="2026-11-01",
        evidence_ref="PRIVATE EVIDENCE", hours=24,
    ))
    output = capsys.readouterr().out
    assert len(calls) == 2 and "PRIVATE" not in output
    assert json.loads(output)["revision"] == "r1"


def test_cli_rejects_insecure_remote_target_before_login(cli, monkeypatch):
    monkeypatch.setattr(cli.getpass, "getpass", lambda _: pytest.fail("Password requested"))
    with pytest.raises(ValueError):
        cli.run(SimpleNamespace(base_url="http://remote.example"))
