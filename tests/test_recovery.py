"""Pruebas de diagnóstico y resolución de journals (§18.3, §22.10)."""

from __future__ import annotations

from pathlib import Path


from gvba.application.recovery import (
    CLASS_ABORTED,
    CLASS_AMBIGUOUS,
    CLASS_COMPLETED,
    CLASS_NONE,
    CLASS_ROLLED_BACK,
    diagnose,
    resolve_recovery,
)
from gvba.domain import codes
from gvba.domain.journal import JournalRecord, OperationPhase
from gvba.infrastructure import fs
from gvba.infrastructure.journal_store import JournalStore
from gvba.infrastructure.office.fake import FakeOfficeAdapter

from conftest import make_office_component
from gvba.domain.components import ComponentKind

MOD_A = 'Attribute VB_Name = "modA"\nOption Explicit\n'
MOD_A_V2 = 'Attribute VB_Name = "modA"\nOption Explicit\nPublic Sub N()\nEnd Sub\n'


def _record(root: Path, document: Path, *, phase: OperationPhase, fingerprints: dict,
            command: str = "push") -> JournalRecord:
    store = JournalStore(root)
    record = JournalRecord(
        operation_id="op-recover",
        command=command,
        tool_version="1.0.0",
        started_at_utc="2026-12-09T18:00:00Z",
        updated_at_utc="2026-12-09T18:00:00Z",
        phase=phase,
        pid=99999999,
        user="test",
        machine="test",
        project_root=str(root),
        document_path=str(document),
        fingerprints=fingerprints,
    )
    store.begin(record)
    return record


def test_sin_journals(project: Path):
    diagnosis = diagnose(project)
    assert diagnosis.classification == CLASS_NONE
    assert diagnosis.exit_code == 0
    assert diagnosis.success is True


def test_commit_no_iniciado_es_aborted(project: Path, document: Path):
    """§18.3, paso 4: commit no empezó → staging limpio y ABORTED."""
    before = fs.hash_file(document)
    staging = project / ".gvba" / "staging" / "op-recover"
    staging.mkdir(parents=True)
    (staging / "copia.xlsm").write_bytes(b"x")

    _record(
        project, document,
        phase=OperationPhase.STAGING,
        fingerprints={"document_before": before},
    )

    diagnosis = diagnose(project)
    assert diagnosis.classification == CLASS_ABORTED
    assert diagnosis.exit_code == 0

    resolved = resolve_recovery(
        project, "rolled-back", yes=True, interactive=False, confirm=None
    )
    assert resolved.resolved is True
    assert JournalStore(project).pending() == []  # journal terminal
    record = JournalStore(project).load("op-recover")
    assert record.phase is OperationPhase.ABORTED
    assert not staging.exists()  # staging limpiado


def test_commit_completado_es_completed(project: Path, document: Path, fake: FakeOfficeAdapter):
    """§18.3, paso 5: contenido coincide con el plan → completar state+journal."""
    new_bytes = b"PK\x03\x04-commit-ya-realizado-"
    document.write_bytes(new_bytes)
    staged_hash = fs.hash_bytes(new_bytes)
    before_hash = fs.hash_bytes(b"PK\x03\x04-dummy-workbook-content-")

    # Office ya refleja el contenido nuevo (commit efectivo).
    fake.register_document(
        document,
        [make_office_component(ComponentKind.STANDARD_MODULE, "modA", MOD_A_V2)],
    )
    # src también (caso push: src sin cambios; usamos S=V2 por edición previa)
    (project / "src/modules/modA.bas").write_text(MOD_A_V2, encoding="utf-8", newline="")

    _record(
        project, document,
        phase=OperationPhase.RECOVERY_REQUIRED,
        fingerprints={"document_before": before_hash, "staged_document": staged_hash},
    )

    diagnosis = diagnose(project)
    assert diagnosis.classification == CLASS_COMPLETED

    resolved = resolve_recovery(
        project, "completed", yes=True, interactive=False, confirm=None,
        adapter=fake,
    )
    assert resolved.resolved is True, resolved.message
    record = JournalStore(project).load("op-recover")
    assert record.phase is OperationPhase.COMPLETED

    # state.json reconciliado: base = contenido confirmado (§18.3, paso 5).
    from gvba.infrastructure.persistence import StateStore

    state = StateStore(project).load(None)
    assert state.status.value == "ok"
    from gvba.domain.canonical import hash_text

    assert state.state.components["excel|standard_module||modA"].base_hash == hash_text(
        MOD_A_V2
    )


def test_contenido_igual_al_respaldo_es_rolled_back(project: Path, document: Path):
    """§18.3, paso 6: contenido idéntico al respaldo → ROLLED_BACK."""
    before = fs.hash_file(document)
    _record(
        project, document,
        phase=OperationPhase.COMMITTING,
        fingerprints={"document_before": before, "staged_document": "sha256:otro"},
    )

    diagnosis = diagnose(project)
    assert diagnosis.classification == CLASS_ROLLED_BACK

    resolved = resolve_recovery(
        project, "rolled-back", yes=True, interactive=False, confirm=None
    )
    assert resolved.resolved is True
    assert JournalStore(project).load("op-recover").phase is OperationPhase.ROLLED_BACK


def test_resultado_ambiguo(project: Path, document: Path):
    """§18.3, paso 7: ambiguo → diagnóstico seguro; --resolve → 6 + docs."""
    document.write_bytes(b"contenido-inesperado-que-no-coincide")
    _record(
        project, document,
        phase=OperationPhase.RECOVERY_REQUIRED,
        fingerprints={
            "document_before": "sha256:antes",
            "staged_document": "sha256:plan",
        },
    )

    diagnosis = diagnose(project)
    assert diagnosis.classification == CLASS_AMBIGUOUS
    assert diagnosis.exit_code == 0  # el diagnóstico es el resultado (§22.10)
    assert "docs/recovery.md" in diagnosis.items[0].next_step

    resolved = resolve_recovery(
        project, "completed", yes=True, interactive=False, confirm=None
    )
    assert resolved.exit_code == 6
    assert resolved.error_code == codes.E_AMBIGUOUS_RECOVERY
    # Nunca marca el journal como terminal si es ambiguo.
    assert JournalStore(project).pending()


def test_resolve_exige_yes(project: Path, document: Path):
    """§22.10: --resolve en modo no interactivo exige --yes."""
    _record(
        project, document,
        phase=OperationPhase.STAGING,
        fingerprints={"document_before": fs.hash_file(document)},
    )
    resolved = resolve_recovery(
        project, "rolled-back", yes=False, interactive=False, confirm=None
    )
    assert resolved.exit_code == 6
    assert JournalStore(project).pending()


def test_resolve_destino_no_coincide(project: Path, document: Path):
    """§22.10: el destino debe coincidir con la clasificación unívoca."""
    _record(
        project, document,
        phase=OperationPhase.STAGING,
        fingerprints={"document_before": fs.hash_file(document)},
    )
    resolved = resolve_recovery(
        project, "completed", yes=True, interactive=False, confirm=None
    )
    assert resolved.exit_code == 6
    assert JournalStore(project).pending()


def test_recuperacion_pull_por_archivos(project: Path, config, document: Path,
                                        fake: FakeOfficeAdapter):
    """Clasificación de pull comparando archivos vs plan/antes (§18.3.3)."""
    src_file = project / "src/modules/modA.bas"
    src_file.write_text(MOD_A, encoding="utf-8", newline="")
    before_hash = fs.hash_file(src_file)

    # Simula un pull interrumpido tras escribir el archivo nuevo:
    # Office ya tenía el contenido nuevo y el commit de archivos terminó.
    fake.register_document(
        document,
        [make_office_component(ComponentKind.STANDARD_MODULE, "modA", MOD_A_V2)],
    )
    src_file.write_text(MOD_A_V2, encoding="utf-8", newline="")
    plan_hash = fs.hash_file(src_file)

    _record(
        project, document,
        phase=OperationPhase.COMMITTING,
        fingerprints={
            "files_before": {str(src_file): before_hash},
            "files_plan": {str(src_file): plan_hash},
        },
        command="pull",
    )

    diagnosis = diagnose(project)
    assert diagnosis.classification == CLASS_COMPLETED

    resolved = resolve_recovery(
        project, "completed", yes=True, interactive=False, confirm=None,
        adapter=fake,
    )
    assert resolved.resolved is True, resolved.message
    assert JournalStore(project).load("op-recover").phase is OperationPhase.COMPLETED

    # state.json reconciliado con la base nueva (§18.3, paso 5).
    from gvba.domain.canonical import hash_text
    from gvba.infrastructure.persistence import StateStore

    state = StateStore(project).load(None)
    assert state.status.value == "ok"
    assert state.state.components["excel|standard_module||modA"].base_hash == hash_text(
        MOD_A_V2
    )
