"""Contrato de CLI end-to-end ejecutando la CLI como proceso externo (§26.1.5).

Valida envelope JSON, códigos de salida estables y pureza de ``stdout`` en
modo ``--json`` (§23.1).
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from conftest import run_cli

from gvba import __version__
from gvba.cli.help_texts import COMMAND_HELP


def parse_envelope(proc: subprocess.CompletedProcess) -> dict:
    """``stdout`` en modo JSON debe ser EXCLUSIVAMENTE un envelope válido."""
    return json.loads(proc.stdout.decode("utf-8"))


def test_help_exit_0():
    proc = run_cli("--help")
    assert proc.returncode == 0
    out = proc.stdout.decode("utf-8", errors="replace")
    # Todos los comandos del catálogo (no una lista fija: crece con el producto)
    for command in COMMAND_HELP:
        assert command in out


def test_version_exit_0():
    proc = run_cli("--version")
    assert proc.returncode == 0
    assert f"GVBA {__version__}" in proc.stdout.decode("utf-8", errors="replace")


def test_sin_argumentos_exit_2():
    """§23.2: uso inválido de CLI → 2."""
    proc = run_cli()
    assert proc.returncode == 2


def test_comando_desconocido_exit_2():
    proc = run_cli("comando-inexistente")
    assert proc.returncode == 2


def test_create_project_json_envelope(tmp_path: Path):
    proc = run_cli(
        "create-project", str(tmp_path / "Demo"), "--type", "excel", "--json"
    )
    assert proc.returncode == 0
    envelope = parse_envelope(proc)
    assert envelope["schema_version"] == "1.0"
    assert envelope["command"] == "create-project"
    assert envelope["success"] is True
    assert envelope["exit_code"] == 0
    assert envelope["bootstrap"] is True
    assert set(envelope) >= {
        "schema_version", "command", "success", "exit_code", "mode",
        "complete", "operation_id", "bootstrap", "project",
        "safe_operations", "summary", "items", "warnings", "errors",
    }
    assert (tmp_path / "Demo" / "config.gvba.json").exists()


def test_status_offline_json(tmp_path: Path):
    """§22.6: offline → mode offline, complete false, safe_operations false."""
    run_cli("create-project", str(tmp_path / "Demo"), "--json")
    proc = run_cli(
        "status", "--offline", "--json", "--project", str(tmp_path / "Demo")
    )
    assert proc.returncode == 0
    envelope = parse_envelope(proc)
    assert envelope["mode"] == "offline"
    assert envelope["complete"] is False
    assert envelope["safe_operations"] == {"push": False, "pull": False}
    assert envelope["bootstrap"] is True
    codes = [w["code"] for w in envelope["warnings"]]
    assert "W_OFFLINE_INCOMPLETE" in codes
    assert "W_STATE_MISSING" in codes


def test_status_sin_documento_exit_4(tmp_path: Path):
    """§22.6: modo completo sin documento → 4 sin degradar en silencio."""
    run_cli("create-project", str(tmp_path / "Demo"), "--json")
    proc = run_cli("status", "--json", "--project", str(tmp_path / "Demo"))
    assert proc.returncode == 4
    envelope = parse_envelope(proc)
    assert envelope["success"] is True  # el análisis se ejecutó (§23.1)
    assert envelope["exit_code"] == 4
    assert any(e["code"] == "E_DOCUMENT_MISSING" for e in envelope["errors"])


def test_diff_offline_con_diferencias_exit_5(tmp_path: Path):
    """§23.2: diff con diferencias sin conflicto → 5."""
    run_cli("create-project", str(tmp_path / "Demo"), "--json")
    src = tmp_path / "Demo" / "src" / "modules"
    (src / "modLocal.bas").write_text(
        'Attribute VB_Name = "modLocal"\nOption Explicit\n',
        encoding="utf-8",
        newline="",
    )
    proc = run_cli(
        "diff", "--offline", "--json", "--project", str(tmp_path / "Demo")
    )
    assert proc.returncode == 5
    envelope = parse_envelope(proc)
    assert envelope["exit_code"] == 5
    assert envelope["summary"]["added"] == 1
    assert envelope["mode"] == "offline"


def test_config_invalida_exit_3(tmp_path: Path):
    run_cli("create-project", str(tmp_path / "Demo"), "--json")
    (tmp_path / "Demo" / "config.gvba.json").write_text(
        '{"schema_version": "1.0"}', encoding="utf-8"
    )
    proc = run_cli("status", "--offline", "--json", "--project", str(tmp_path / "Demo"))
    assert proc.returncode == 3
    envelope = parse_envelope(proc)
    assert envelope["success"] is False
    assert any(e["code"] == "E_CONFIG_INVALID" for e in envelope["errors"])


def test_schema_incompatible_exit_11(tmp_path: Path):
    run_cli("create-project", str(tmp_path / "Demo"), "--json")
    config = tmp_path / "Demo" / "config.gvba.json"
    data = json.loads(config.read_text(encoding="utf-8"))
    data["schema_version"] = "9.9"
    config.write_text(json.dumps(data), encoding="utf-8")
    proc = run_cli("status", "--offline", "--json", "--project", str(tmp_path / "Demo"))
    assert proc.returncode == 11
    envelope = parse_envelope(proc)
    assert any(e["code"] == "E_SCHEMA_VERSION_MISMATCH" for e in envelope["errors"])


def test_recover_sin_pendientes_exit_0(tmp_path: Path):
    run_cli("create-project", str(tmp_path / "Demo"), "--json")
    proc = run_cli("recover", "--json", "--project", str(tmp_path / "Demo"))
    assert proc.returncode == 0
    envelope = parse_envelope(proc)
    assert envelope["command"] == "recover"
    assert envelope["summary"]["classification"] == "none"


def test_recuperacion_pendiente_status_exit_10(tmp_path: Path):
    """§23.2: status completo termina con 10 tras emitir la sección recovery."""
    from gvba.domain.journal import JournalRecord, OperationPhase
    from gvba.infrastructure.journal_store import JournalStore

    run_cli("create-project", str(tmp_path / "Demo"), "--type", "excel", "--json")
    root = tmp_path / "Demo"
    store = JournalStore(root)
    store.begin(JournalRecord(
        operation_id="op-cli",
        command="push",
        tool_version="1.0.0",
        started_at_utc="2026-12-09T18:00:00Z",
        updated_at_utc="2026-12-09T18:00:00Z",
        phase=OperationPhase.STAGING,
        pid=99999999,
        user="t",
        machine="t",
        project_root=str(root),
    ))

    proc = run_cli("status", "--offline", "--json", "--project", str(root))
    # Offline no emite 10 (§23.2: offline → 0,1,3,5,11)...
    assert proc.returncode == 0
    envelope = parse_envelope(proc)
    assert envelope["summary"]["recovery"] is None  # sección solo en modo completo

    # ...mientras que validate --operacional sí lo reporta con 10.
    proc = run_cli(
        "validate", "--operational", "--json", "--project", str(root)
    )
    assert proc.returncode == 10
    envelope = parse_envelope(proc)
    assert envelope["summary"]["recovery"]["operation_id"] == "op-cli"


def test_stdout_json_es_utf8_y_unico(tmp_path: Path):
    """§23.1: en --json, stdout contiene exclusivamente un documento JSON."""
    proc = run_cli(
        "create-project", str(tmp_path / "Proyectoñ"), "--json"
    )
    assert proc.returncode == 0
    text = proc.stdout.decode("utf-8")  # debe decodificar como UTF-8
    envelope = json.loads(text)  # un único documento JSON
    assert envelope["project"]["name"] == "Proyectoñ"
    assert envelope["schema_version"] == "1.0"


def test_ayuda_de_subcomando():
    proc = run_cli("push", "--help")
    assert proc.returncode == 0
    out = proc.stdout.decode("utf-8", errors="replace")
    assert "--dry-run" in out
    assert "--allow-signature-loss" in out
