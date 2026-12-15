"""Pruebas de ``create-project`` y ``set-document`` (§22.3, §22.4, §27.2)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from gvba.application.config import load_config
from gvba.application.project_ops import (
    GITIGNORE_CONTENT,
    ProjectError,
    create_project,
    set_document,
)
from gvba.domain import codes
from gvba.domain.components import Application
from gvba.infrastructure.journal_store import JournalStore, JournalRecord, OperationPhase
from gvba.infrastructure.persistence import StateStore

_REQUIRED = [
    "src/modules",
    "src/classes",
    "src/forms",
    "src/documents",
    "backups/versions",
    "backups/operations",
    "logs",
    "scripts",
    ".gvba/operations",
    ".gvba/staging",
    ".gvba/locks",
    "README.md",
    ".env",
    ".gitignore",
    "config.gvba.json",
]


def test_create_project_estructura_completa(tmp_path: Path):
    """§27.2: produce exactamente la estructura y archivos requeridos."""
    result = create_project(str(tmp_path / "Demo"), application=Application.EXCEL)
    for rel in _REQUIRED:
        assert (result.root / rel).exists(), f"falta {rel}"
    config = load_config(result.root)
    assert config.application is Application.EXCEL
    assert config.name == "Demo"
    assert config.version == "0.0.1"


def test_gitignore_normativo(tmp_path: Path):
    """§7.4: contenido normativo del .gitignore generado."""
    result = create_project(str(tmp_path / "Demo"))
    content = (result.root / ".gitignore").read_text(encoding="utf-8")
    assert content == GITIGNORE_CONTENT
    for line in (".gvba/staging/", ".gvba/locks/", ".gvba/operations/", "logs/",
                 "backups/operations/", ".env"):
        assert line in content
    # Se commitean state.json y backups/versions/ (§7.4): no aparecen aquí.
    assert ".gvba/state.json" not in content
    assert "backups/versions/" not in content


def test_create_project_existente_aborta(tmp_path: Path):
    """§22.3: existe y no vacía → aborta salvo --force."""
    result = create_project(str(tmp_path / "Demo"))
    (result.root / "extra.txt").write_text("x", encoding="utf-8")
    with pytest.raises(ProjectError) as exc:
        create_project(str(tmp_path / "Demo"))
    assert exc.value.code == codes.E_PROJECT_EXISTS


def test_force_completa_solo_ausentes(tmp_path: Path):
    """§22.3: --force completa ausentes sin sobrescribir existentes."""
    result = create_project(str(tmp_path / "Demo"))
    readme = result.root / "README.md"
    readme.write_text("MI README", encoding="utf-8")
    (result.root / "scripts").rmdir()  # elimino un elemento

    again = create_project(str(tmp_path / "Demo"), force=True)
    assert readme.read_text(encoding="utf-8") == "MI README"  # intacto
    assert (again.root / "scripts").is_dir()  # recreado


def test_semver_invalido(tmp_path: Path):
    with pytest.raises(ProjectError) as exc:
        create_project(str(tmp_path / "Demo"), version="1.0")
    assert exc.value.code == codes.E_SEMVER_INVALID


def test_extension_documento_incoherente(tmp_path: Path):
    with pytest.raises(ProjectError) as exc:
        create_project(
            str(tmp_path / "Demo"),
            application=Application.EXCEL,
            document=str(tmp_path / "doc.docm"),
        )
    assert exc.value.code == codes.E_EXTENSION_MISMATCH


def test_set_document_asocia_y_archiva_estado(tmp_path: Path):
    """§22.4: actualiza el vínculo y archiva el estado anterior."""
    doc = tmp_path / "Libro.xlsm"
    doc.write_bytes(b"PK dummy")
    result = create_project(str(tmp_path / "Demo"), application=Application.EXCEL)

    # Estado previo simulado
    from gvba.domain.state_model import ProjectState

    store = StateStore(result.root)
    store.save_atomically(ProjectState(project_fingerprint="sha256:x"))

    outcome = set_document(result.root, str(doc))
    assert outcome.noop is False
    assert outcome.archived_state is not None
    assert outcome.archived_state.name.startswith("state-invalidated-")
    # El estado original se RETIRA: exige un nuevo bootstrap (§22.4).
    assert not store.path.exists()

    config = load_config(result.root)
    resolved, missing = config.resolve_document()
    assert missing == []
    assert resolved == doc.resolve()

    # Envoltura de razón (§22.4)
    payload = json.loads(outcome.archived_state.read_text(encoding="utf-8"))
    assert payload["reason"] == "document_changed"
    assert "state" in payload


def test_set_document_noop_si_misma_ruta(tmp_path: Path):
    """NFR-011: misma ruta normalizada → no-op exit 0, sin archivar."""
    doc = tmp_path / "Libro.xlsm"
    doc.write_bytes(b"PK dummy")
    result = create_project(
        str(tmp_path / "Demo"), application=Application.EXCEL, document=str(doc)
    )
    outcome = set_document(result.root, str(doc))
    assert outcome.noop is True
    assert outcome.archived_state is None


def test_set_document_ruta_inexistente(tmp_path: Path):
    result = create_project(str(tmp_path / "Demo"))
    with pytest.raises(ProjectError) as exc:
        set_document(result.root, str(tmp_path / "no-existe.xlsm"))
    assert exc.value.code == codes.E_DOCUMENT_MISSING


def test_set_document_con_recuperacion_pendiente_es_10(tmp_path: Path):
    """§22.4: journal incompleto → exit 10."""
    doc = tmp_path / "Libro.xlsm"
    doc.write_bytes(b"PK dummy")
    result = create_project(str(tmp_path / "Demo"), application=Application.EXCEL)

    store = JournalStore(result.root)
    record = JournalRecord(
        operation_id="op-1",
        command="push",
        tool_version="1.0.0",
        started_at_utc="2026-12-09T18:00:00Z",
        updated_at_utc="2026-12-09T18:00:00Z",
        phase=OperationPhase.STAGING,
        pid=999999,
        user="test",
        machine="test",
        project_root=str(result.root),
    )
    store.begin(record)

    from gvba.infrastructure.locks import RecoveryPendingError

    with pytest.raises(RecoveryPendingError):
        set_document(result.root, str(doc))
