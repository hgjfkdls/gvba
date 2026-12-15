"""Pruebas de transacciones push/pull con adaptador fake (§16, §17, §26.3).

Cubren: bootstrap, round-trip, abort por conflicto, dry-run, idempotencia
(NFR-011), política de borrado, firma, recuperación pendiente, cambio externo
y fallo de backup. Sin Office (NFR-007).
"""

from __future__ import annotations

import json

from gvba.application.config import load_config
from gvba.domain.canonical import hash_text
from gvba.domain.components import ComponentKind, OfficeInventory
from gvba.domain.journal import OperationPhase
from gvba.domain.states import Direction
from gvba.infrastructure.journal_store import JournalStore
from gvba.infrastructure.persistence import StateStore

from conftest import make_office_component, rewrite_config, run_op

MOD_A = 'Attribute VB_Name = "modA"\nOption Explicit\nPublic Sub A()\nEnd Sub\n'
MOD_A_V2 = 'Attribute VB_Name = "modA"\nOption Explicit\nPublic Sub A2()\nEnd Sub\n'
MOD_B = 'Attribute VB_Name = "modB"\nOption Explicit\n'


def _office_with(*components):
    return OfficeInventory(components=list(components))


# ---------------------------------------------------------------------------
# Bootstrap y round-trip
# ---------------------------------------------------------------------------

def test_pull_bootstrap_crea_src_y_estado(project, config, document, fake):
    """§14.2/§26.3.2: el primer pull establece la base inicial."""
    fake.register_document(
        document,
        [make_office_component(ComponentKind.STANDARD_MODULE, "modA", MOD_A)],
    )
    result = run_op(project, config, fake, Direction.PULL)
    assert result.success, result.error_message
    assert result.exit_code == 0
    assert result.bootstrap is True

    artifact = project / "src/modules/modA.bas"
    assert artifact.exists()
    assert artifact.read_text(encoding="utf-8") == MOD_A

    state = StateStore(project).load(None)
    assert state.status.value == "ok"
    assert state.state.components["excel|standard_module||modA"].base_hash == hash_text(MOD_A)

    # Journal terminal (§18.3): no queda recuperación pendiente.
    assert JournalStore(project).pending() == []

    # Respaldo operacional de pull (§17.1, paso 5).
    backups = list((project / "backups/operations").glob("*"))
    assert len(backups) == 1
    manifest = json.loads((backups[0] / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["manifest_schema_version"] == "1.0"
    assert manifest["command"] == "pull"
    assert manifest["verification"]["ok"] is True


def test_push_actualiza_office_y_estado(project, config, document, fake):
    """§26.3.3: modificar .bas y hacer push."""
    fake.register_document(
        document,
        [make_office_component(ComponentKind.STANDARD_MODULE, "modA", MOD_A)],
    )
    assert run_op(project, config, fake, Direction.PULL).success

    # Edito en src/ (newline="" para conservar LF como en la exportación)
    (project / "src/modules/modA.bas").write_text(
        MOD_A_V2, encoding="utf-8", newline=""
    )

    result = run_op(project, config, fake, Direction.PUSH)
    assert result.success, result.error_message

    # Office refleja el nuevo código (vía verificación post-commit del fake).
    office_comp = fake.docs[str(document)].components["excel|standard_module||modA"]
    assert office_comp.text == MOD_A_V2

    state = StateStore(project).load(None).state
    assert state.components["excel|standard_module||modA"].base_hash == hash_text(MOD_A_V2)

    # Idempotencia (NFR-011): repetir es no-op.
    second = run_op(project, config, fake, Direction.PUSH)
    assert second.success
    assert second.plan is not None
    assert second.plan.summary()["actions_total"] == 0
    assert second.plan.noop_count >= 1


def test_pull_actualiza_src_desde_office(project, config, document, fake):
    """§26.3.4: modificar Office y hacer pull."""
    fake.register_document(
        document,
        [make_office_component(ComponentKind.STANDARD_MODULE, "modA", MOD_A)],
    )
    assert run_op(project, config, fake, Direction.PULL).success

    # Cambio en Office
    fake.docs[str(document)].components["excel|standard_module||modA"] = (
        make_office_component(ComponentKind.STANDARD_MODULE, "modA", MOD_A_V2)
    )

    result = run_op(project, config, fake, Direction.PULL)
    assert result.success, result.error_message
    artifact = project / "src/modules/modA.bas"
    assert artifact.read_text(encoding="utf-8") == MOD_A_V2

    state = StateStore(project).load(None).state
    assert state.components["excel|standard_module||modA"].base_hash == hash_text(MOD_A_V2)


def test_round_trip_clase_y_formulario(project, config, document, fake):
    """§26.3.6-7: round-trip de clase y formulario con .frx."""
    cls_text = (
        "VERSION 1.0 CLASS\nBEGIN\n  MultiUse = -1  'True\nEND\n"
        'Attribute VB_Name = "clsRuta"\nAttribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"\n'
        "Option Explicit\n"
    )
    frm_text = (
        "VERSION 5.00\nBegin {C62A69F0-16DC-11CE-9E98-00AA00574A4F} frmDemo\n"
        '   Caption         =   "Demo"\nEnd\n'
        'Attribute VB_Name = "frmDemo"\nOption Explicit\n'
    )
    frx_bytes = b"\x00\x01\x02FRX-BINARY"
    fake.register_document(
        document,
        [
            make_office_component(ComponentKind.CLASS_MODULE, "clsRuta", cls_text),
            make_office_component(
                ComponentKind.USER_FORM, "frmDemo", frm_text, frx_bytes=frx_bytes
            ),
        ],
    )
    assert run_op(project, config, fake, Direction.PULL).success

    cls_file = project / "src/classes/clsRuta.cls"
    frm_file = project / "src/forms/frmDemo.frm"
    frx_file = project / "src/forms/frmDemo.frx"
    assert cls_file.exists()
    assert frm_file.exists()
    assert frx_file.read_bytes() == frx_bytes

    # push de vuelta sin cambios
    result = run_op(project, config, fake, Direction.PUSH)
    assert result.success
    assert result.plan.noop_count == 2


def test_modulo_documento_preserva_identidad(project, config, document, fake):
    """§26.3.8: ThisWorkbook conserva CodeName/identidad."""
    doc_text = (
        'Attribute VB_Name = "ThisWorkbook"\n'
        'Attribute VB_Base = "0{00020819-0000-0000-C000-000000000046}"\n'
        "Option Explicit\n"
    )
    fake.register_document(
        document,
        [make_office_component(
            ComponentKind.DOCUMENT_MODULE, "ThisWorkbook", doc_text
        )],
    )
    assert run_op(project, config, fake, Direction.PULL).success
    artifact = project / "src/documents/ThisWorkbook.cls"
    assert artifact.exists()

    # Cambio en src → push reemplaza código sin recrear el objeto.
    new_text = doc_text + "Private Sub Workbook_Open()\nEnd Sub\n"
    artifact.write_text(new_text, encoding="utf-8", newline="")
    result = run_op(project, config, fake, Direction.PUSH)
    assert result.success, result.error_message
    cid = "excel|document_module|ThisWorkbook|ThisWorkbook"
    assert fake.docs[str(document)].components[cid].text == new_text


# ---------------------------------------------------------------------------
# Conflictos y atomicidad
# ---------------------------------------------------------------------------

def test_conflicto_aborta_sin_cambios(project, config, document, fake):
    """§26.3.5: cambios distintos en ambos extremos → abort, sin pérdida."""
    fake.register_document(
        document,
        [make_office_component(ComponentKind.STANDARD_MODULE, "modA", MOD_A)],
    )
    assert run_op(project, config, fake, Direction.PULL).success

    state_before = (project / ".gvba/state.json").read_bytes()
    src_file = project / "src/modules/modA.bas"

    # Cambios divergentes
    src_file.write_text(MOD_A_V2, encoding="utf-8")
    src_before = src_file.read_bytes()  # tras la edición del test
    fake.docs[str(document)].components["excel|standard_module||modA"] = (
        make_office_component(
            ComponentKind.STANDARD_MODULE,
            "modA",
            'Attribute VB_Name = "modA"\nOption Explicit\n\' oficina\n',
        )
    )

    result = run_op(project, config, fake, Direction.PUSH)
    assert result.success is False
    assert result.exit_code == 6
    assert result.plan is not None and result.plan.blocked

    # Nada modificado (§12.5: sin cambios parciales)
    assert src_file.read_bytes() == src_before
    assert (project / ".gvba/state.json").read_bytes() == state_before
    office_text = fake.docs[str(document)].components[
        "excel|standard_module||modA"
    ].text
    assert "' oficina" in office_text  # intacto
    # Journal terminal en ABORTED (no deja recuperación pendiente).
    assert JournalStore(project).pending() == []


def test_dry_run_no_modifica_nada(project, config, document, fake):
    """§27.13/§22.8: --dry-run no modifica ningún archivo ni estado."""
    fake.register_document(
        document,
        [make_office_component(ComponentKind.STANDARD_MODULE, "modA", MOD_A)],
    )
    assert run_op(project, config, fake, Direction.PULL).success

    (project / "src/modules/modA.bas").write_text(MOD_A_V2, encoding="utf-8")
    state_before = (project / ".gvba/state.json").read_bytes()
    office_before = dict(fake.docs[str(document)].components)
    journals_before = set((project / ".gvba/operations").glob("*.json"))
    backups_before = set((project / "backups/operations").glob("*"))

    result = run_op(project, config, fake, Direction.PUSH, dry_run=True)
    assert result.success
    assert result.dry_run is True
    assert result.operation_id is None  # sin operation_id durable (§23.3)
    assert result.plan is not None
    assert result.plan.summary()["actions_total"] == 1

    assert (project / ".gvba/state.json").read_bytes() == state_before
    assert fake.docs[str(document)].components == office_before
    assert JournalStore(project).pending() == []
    # Sin journals nuevos, sin backups nuevos y sin staging residual.
    assert set((project / ".gvba/operations").glob("*.json")) == journals_before
    assert set((project / "backups/operations").glob("*")) == backups_before
    assert list((project / ".gvba/staging").glob("*")) == []


def test_cambio_externo_aborta_precommit(project, config, document, fake):
    """§19/§26.3.14: cambio externo entre plan y commit → abort."""
    fake.register_document(
        document,
        [make_office_component(ComponentKind.STANDARD_MODULE, "modA", MOD_A)],
    )
    assert run_op(project, config, fake, Direction.PULL).success
    (project / "src/modules/modA.bas").write_text(MOD_A_V2, encoding="utf-8")

    original_apply = fake.apply_plan

    def apply_and_touch(staged, operations):
        result = original_apply(staged, operations)
        # Un actor externo modifica el documento original durante la operación.
        document.write_bytes(document.read_bytes() + b"EXTERNAL")
        return result

    fake.apply_plan = apply_and_touch

    result = run_op(project, config, fake, Direction.PUSH)
    assert result.success is False
    assert result.exit_code == 6
    assert result.error_code == "E_EXTERNAL_CHANGE"
    # Estado sin actualizar (fallo pre-commit conserva el original, §13.3.6).
    state = StateStore(project).load(None).state
    assert state.components["excel|standard_module||modA"].base_hash == hash_text(MOD_A)
    # Journal terminal: ABORTED.
    assert JournalStore(project).pending() == []


def test_verificacion_fallida_es_9(project, config, document, fake):
    """§16.2: verificación fallida antes del commit → exit 9, original intacto."""
    fake.register_document(
        document,
        [make_office_component(ComponentKind.STANDARD_MODULE, "modA", MOD_A)],
    )
    assert run_op(project, config, fake, Direction.PULL).success
    (project / "src/modules/modA.bas").write_text(MOD_A_V2, encoding="utf-8")

    from gvba.infrastructure.office.base import VerificationFailed

    fake.fail_on["verify"] = VerificationFailed("verificación rota")
    result = run_op(project, config, fake, Direction.PUSH)
    assert result.success is False
    assert result.exit_code == 9

    state = StateStore(project).load(None).state
    assert state.components["excel|standard_module||modA"].base_hash == hash_text(MOD_A)
    assert JournalStore(project).pending() == []


# ---------------------------------------------------------------------------
# Políticas (§12.6, §20.4)
# ---------------------------------------------------------------------------

def test_bloqueado_sin_politica_de_borrado(project, config, document, fake):
    """§12.6: delete_missing_components=false → ausencia no se propaga."""
    fake.register_document(
        document,
        [
            make_office_component(ComponentKind.STANDARD_MODULE, "modA", MOD_A),
            make_office_component(ComponentKind.STANDARD_MODULE, "modB", MOD_B),
        ],
    )
    assert run_op(project, config, fake, Direction.PULL).success

    (project / "src/modules/modA.bas").unlink()  # SOURCE_DELETED

    result = run_op(project, config, fake, Direction.PUSH)
    assert result.exit_code == 6
    assert "delete_missing_components" in (result.error_message or "")
    # Office intacto: el componente sigue ahí.
    assert "excel|standard_module||modA" in fake.docs[str(document)].components


def test_borrado_autorizado_se_propaga(project, config, document, fake):
    """§12.6: política activa + --yes → el borrado se propaga verificado."""
    fake.register_document(
        document,
        [
            make_office_component(ComponentKind.STANDARD_MODULE, "modA", MOD_A),
            make_office_component(ComponentKind.STANDARD_MODULE, "modB", MOD_B),
        ],
    )
    assert run_op(project, config, fake, Direction.PULL).success
    (project / "src/modules/modA.bas").unlink()

    config = rewrite_config(project, **{"sync.delete_missing_components": True})
    result = run_op(project, config, fake, Direction.PUSH, yes=True)
    assert result.success, result.error_message

    assert "excel|standard_module||modA" not in fake.docs[str(document)].components
    state = StateStore(project).load(None).state
    assert "excel|standard_module||modA" not in state.components


def test_borrado_sin_yes_en_no_interactivo(project, config, document, fake):
    """§12.6: en ejecución no interactiva la eliminación exige --yes."""
    fake.register_document(
        document,
        [make_office_component(ComponentKind.STANDARD_MODULE, "modA", MOD_A)],
    )
    assert run_op(project, config, fake, Direction.PULL).success
    (project / "src/modules/modA.bas").unlink()
    config = rewrite_config(project, **{"sync.delete_missing_components": True})

    result = run_op(project, config, fake, Direction.PUSH, yes=False)
    assert result.exit_code == 6
    assert "confirmación" in (result.error_message or "").lower() or (
        result.error_code == "E_DELETE_NOT_AUTHORIZED"
    )


def test_firma_bloquea_push_por_defecto(project, config, document, fake):
    """§20.4: documento firmado bloquea push; --allow-signature-loss lo autoriza."""
    fake.register_document(
        document,
        [make_office_component(ComponentKind.STANDARD_MODULE, "modA", MOD_A)],
        signature=True,
    )
    assert run_op(project, config, fake, Direction.PULL).success
    (project / "src/modules/modA.bas").write_text(MOD_A_V2, encoding="utf-8")

    blocked = run_op(project, config, fake, Direction.PUSH)
    assert blocked.exit_code == 6
    assert blocked.error_code == "E_SIGNATURE_DETECTED"

    allowed = run_op(
        project, config, fake, Direction.PUSH,
        yes=True, allow_signature_loss=True,
    )
    assert allowed.success, allowed.error_message
    # Exige respaldo previo (§20.4).
    assert list((project / "backups/operations").glob("*"))


# ---------------------------------------------------------------------------
# Precondiciones y recuperación
# ---------------------------------------------------------------------------

def test_recuperacion_pendiente_bloquea_mutacion(project, config, document, fake):
    """§18.3/§23.2: journal incompleto → exit 10 antes de mutar."""
    from gvba.domain.journal import JournalRecord

    store = JournalStore(project)
    store.begin(JournalRecord(
        operation_id="op-pendiente",
        command="push",
        tool_version="1.0.0",
        started_at_utc="2026-12-09T18:00:00Z",
        updated_at_utc="2026-12-09T18:00:00Z",
        phase=OperationPhase.COMMITTING,
        pid=999999,
        user="t",
        machine="t",
        project_root=str(project),
        document_path=str(document),
    ))

    result = run_op(project, config, fake, Direction.PUSH)
    assert result.exit_code == 10
    assert result.error_code == "E_RECOVERY_PENDING"
    assert result.operation_id == "op-pendiente"


def test_documento_bloqueado_es_7(project, config, document, fake):
    """§8.5/§20.2: documento abierto → exit 7 sin forzar cierre."""
    fake.register_document(
        document,
        [make_office_component(ComponentKind.STANDARD_MODULE, "modA", MOD_A)],
        is_open=True,
    )
    result = run_op(project, config, fake, Direction.PULL)
    assert result.exit_code == 7
    assert result.error_code == "E_DOCUMENT_LOCKED"


def test_proyecto_protegido_es_8(project, config, document, fake):
    """§20.3: proyecto VBA protegido → push/pull abortan con 8."""
    fake.register_document(
        document,
        [make_office_component(ComponentKind.STANDARD_MODULE, "modA", MOD_A)],
        protected=True,
    )
    result = run_op(project, config, fake, Direction.PULL)
    assert result.exit_code == 8
    assert result.error_code in ("E_PROJECT_PROTECTED", "E_VBA_ACCESS_DENIED")


def test_sin_documento_es_4(project, tmp_path):
    """§14: proyecto sin documento no puede ejecutar operaciones Office."""
    from gvba.application.project_ops import create_project
    from gvba.domain.components import Application

    root = create_project(str(tmp_path / "SinDoc"), application=Application.EXCEL).root
    config = load_config(root)
    result = run_op(root, config, None, Direction.PULL)
    assert result.exit_code == 4
    assert result.error_code == "E_DOCUMENT_MISSING"


def test_lock_ocupado_es_12(project, config, document, fake):
    """§19: mutación con lock activo → fail-fast exit 12."""
    from gvba.infrastructure.locks import LockHolder, ProjectLock

    holder = LockHolder(
        pid=99999999,
        started_utc="2026-12-09T18:00:00Z",
        machine="otro",
        user="otro",
        command="push",
        project_root=str(project),
    )
    lock = ProjectLock(project, holder)
    lock.acquire()

    try:
        result = run_op(project, config, fake, Direction.PUSH)
        assert result.exit_code == 12
        assert result.error_code == "E_LOCKED"
    finally:
        lock.release()


def test_backup_manual_sin_office(project, config, document, fake):
    """§22.9/§27: backup manual con manifiesto, sin abrir Office."""
    from gvba.infrastructure.backups import BackupStore

    # Componente en src para que el árbol tenga contenido.
    (project / "src/modules/modA.bas").write_text(MOD_A, encoding="utf-8")

    store = BackupStore(project)
    backup = store.create(
        kind="manual",
        operation_id=None,
        command="backup",
        document=document,
        whole_source=True,
        source_root=config.source,
    )
    manifest = json.loads(backup.manifest_path.read_text(encoding="utf-8"))
    assert manifest["backup_kind"] == "manual"
    roles = {e["role"] for e in manifest["entries"]}
    assert roles == {"document", "source"}
    assert manifest["verification"] == {"method": "rehash", "ok": True}
    # Sin Office: el adaptador no fue invocado.
    assert fake.calls == []
