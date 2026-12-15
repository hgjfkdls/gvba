"""Pruebas del comando ``validate`` (§22.5, §8.5)."""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

from gvba.cli.commands.diagnostics import run_validate
from gvba.domain import codes
from gvba.domain.journal import JournalRecord, OperationPhase
from gvba.infrastructure.journal_store import JournalStore


def _args(project: Path, *, operational: bool = False) -> argparse.Namespace:
    return argparse.Namespace(
        project=str(project),
        json=True,
        verbose=False,
        dry_run=False,
        yes=False,
        offline=False,
        no_color=True,
        operational=operational,
    )


def test_estructural_valido(project: Path):
    envelope = run_validate(_args(project))
    assert envelope.exit_code == 0
    assert envelope.success is True
    assert envelope.summary["errors_count"] == 0
    assert envelope.summary["operational"] is False


def test_directorio_faltante_es_3(project: Path):
    """§7.1/§22.5: estructura obligatoria incompleta → 3."""
    shutil.rmtree(project / "logs")
    envelope = run_validate(_args(project))
    assert envelope.exit_code == 3
    assert envelope.success is False
    assert any("logs" in e.message for e in envelope.errors)


def test_state_corrupto_es_11(project: Path):
    """§11.3: state.json ilegible → reportado sin abortar el diagnóstico, exit 11."""
    (project / ".gvba/state.json").write_text("{corrupto", encoding="utf-8")
    envelope = run_validate(_args(project))
    assert envelope.exit_code == 11
    assert any(e.code == codes.E_STATE_CORRUPT for e in envelope.errors)


def test_state_stale_es_11(project: Path):
    """§11.5: fingerprint desajustado → stale, exit 11."""
    from gvba.domain.state_model import ProjectState
    from gvba.infrastructure.persistence import StateStore

    StateStore(project).save_atomically(
        ProjectState(project_fingerprint="sha256:otro")
    )
    envelope = run_validate(_args(project))
    assert envelope.exit_code == 11
    assert any(e.code == codes.E_STATE_CONFIG_MISMATCH for e in envelope.errors)


def test_operacional_sin_documento_es_4(tmp_path: Path):
    """§8.5: operaciones Office sin documento → precondición no cumplida (4)."""
    from gvba.application.project_ops import create_project
    from gvba.domain.components import Application

    root = create_project(str(tmp_path / "SinDoc"), application=Application.EXCEL).root
    envelope = run_validate(_args(root, operational=True))
    assert envelope.exit_code == 4
    assert any(e.code == codes.E_DOCUMENT_MISSING for e in envelope.errors)
    assert envelope.summary["operational"] is True


def test_operacional_con_recuperacion_pendiente_es_10(
    project: Path, document: Path, monkeypatch
):
    """§22.5/§23.2: journal incompleto → 10 (precede a 4)."""
    # Asocio documento para superar la precondición de documento (4).
    from gvba.application.project_ops import set_document

    set_document(project, str(document))

    # Aislamiento NFR-007: la validación operacional usa el adaptador fake;
    # las pruebas unitarias no requieren Office ni pywin32 reales.
    import gvba.infrastructure.office as office_pkg
    from gvba.infrastructure.office.fake import FakeOfficeAdapter

    fake = FakeOfficeAdapter()
    fake.register_document(document)
    monkeypatch.setattr(office_pkg, "get_adapter", lambda _application: fake)

    store = JournalStore(project)
    store.begin(JournalRecord(
        operation_id="op-v",
        command="push",
        tool_version="1.0.0",
        started_at_utc="2026-12-09T18:00:00Z",
        updated_at_utc="2026-12-09T18:00:00Z",
        phase=OperationPhase.STAGING,
        pid=99999999,
        user="t",
        machine="t",
        project_root=str(project),
        document_path=str(document),
    ))

    envelope = run_validate(_args(project, operational=True))
    assert envelope.exit_code == 10
    assert envelope.summary["recovery"] is not None
    assert envelope.summary["recovery"]["operation_id"] == "op-v"


def test_estado_ausente_es_solo_aviso(project: Path):
    """§11.3: state.json ausente → aviso, no error (bootstrap, §14)."""
    envelope = run_validate(_args(project))
    assert envelope.exit_code == 0
    assert any(w.code == codes.W_STATE_MISSING for w in envelope.warnings)
