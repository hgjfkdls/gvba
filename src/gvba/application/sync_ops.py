"""Transacciones ``push`` (§16) y ``pull`` (§17).

Flujo transaccional completo: journal durable, fingerprints, plan inmutable,
backup operacional, staging, aplicación exclusivamente en staging, verificación,
commit recuperable, escritura atómica de estado y retención. Un error pre-commit
termina en ``ABORTED`` conservando el original; desde ``COMMITTING`` el
resultado es ``RECOVERY_REQUIRED`` (§16.3, §13.3).
"""

from __future__ import annotations

import shutil
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from gvba import __version__
from gvba.application.config import Config
from gvba.application.inventory import Diagnostic
from gvba.application.planning import (
    Discovery,
    SyncPlan,
    build_plan,
    discover,
)
from gvba.domain import codes
from gvba.domain.canonical import hash_file, hash_text, read_text_utf8
from gvba.domain.components import ComponentKind
from gvba.domain.journal import JournalRecord, OperationPhase
from gvba.domain.states import Direction
from gvba.domain.state_model import ProjectState, StateComponentRecord
from gvba.infrastructure import fs
from gvba.infrastructure.backups import BackupError, BackupStore
from gvba.infrastructure.journal_store import JournalStore
from gvba.infrastructure.locks import LockError, LockManager
from gvba.infrastructure.logging_ import (
    EV_BACKUP_CREATED,
    EV_COMMIT_COMPLETED,
    EV_COMMIT_STARTED,
    EV_OPERATION_COMPLETED,
    EV_OPERATION_RECOVERY_REQUIRED,
    EV_OPERATION_STARTED,
    EV_PLAN_CREATED,
    EV_STAGING_COMPLETED,
    EV_STATE_UPDATED,
    EV_VALIDATION_FAILED,
    EV_VERIFICATION_COMPLETED,
    RunLogger,
)
from gvba.infrastructure.office.base import (
    ComponentOperation,
    DocumentInaccessible,
    OfficeError,
    OfficeNotAvailable,
    VerificationFailed,
    VbaAccessDenied,
)
from gvba.infrastructure.persistence import StateFatal, StateStore

ConfirmFn = Callable[[str], bool]


@dataclass
class SyncOptions:
    dry_run: bool = False
    yes: bool = False
    allow_signature_loss: bool = False
    interactive: bool = False


@dataclass
class SyncResult:
    command: str
    success: bool
    exit_code: int
    phase: OperationPhase
    operation_id: str | None = None
    plan: SyncPlan | None = None
    backup_id: str | None = None
    document: Path | None = None
    bootstrap: bool = False
    error_code: str | None = None
    error_message: str | None = None
    diagnostics: list[Diagnostic] = field(default_factory=list)
    dry_run: bool = False


class _Abort(Exception):
    """Aborto controlado con código de salida (pre-commit)."""

    def __init__(self, exit_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.exit_code = exit_code
        self.code = code
        self.message = message


class _RecoveryRequired(Exception):
    """Commit iniciado sin resultado consistente (→ exit 10)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


#: Fallo Office → código de salida (§23.2).
_OFFICE_EXIT: dict[str, int] = {
    "E_OFFICE_NOT_AVAILABLE": 4,
    "E_DOCUMENT_MISSING": 4,
    "E_DOCUMENT_LOCKED": 7,
    "E_DOCUMENT_READONLY": 7,
    "E_VBA_ACCESS_DENIED": 8,
    "E_PROJECT_PROTECTED": 8,
}


def _office_exit(exc: OfficeError) -> int:
    return _OFFICE_EXIT.get(exc.code, 4)


def run_sync(
    root: Path,
    config: Config,
    direction: Direction,
    adapter,
    *,
    options: SyncOptions,
    logger: RunLogger,
    confirm: ConfirmFn | None = None,
) -> SyncResult:
    """Ejecuta la transacción completa de ``push`` o ``pull`` (§16/§17)."""
    command = direction.value
    document, missing_vars = config.resolve_document()
    if missing_vars:
        return SyncResult(
            command=command,
            success=False,
            exit_code=4,
            phase=OperationPhase.VALIDATING,
            error_code=codes.E_ENV_UNDEFINED,
            error_message=(
                "variable(s) de entorno sin resolver en office.document: "
                + ", ".join(missing_vars)
            ),
            dry_run=options.dry_run,
        )
    if document is None:
        return SyncResult(
            command=command,
            success=False,
            exit_code=4,
            phase=OperationPhase.VALIDATING,
            error_code=codes.E_DOCUMENT_MISSING,
            error_message="no hay documento asociado; use `gvba set-document <ruta>`",
            dry_run=options.dry_run,
        )
    if not document.exists():
        return SyncResult(
            command=command,
            success=False,
            exit_code=4,
            phase=OperationPhase.VALIDATING,
            error_code=codes.E_DOCUMENT_MISSING,
            error_message=f"el documento {document} no existe",
            dry_run=options.dry_run,
        )

    # --dry-run no genera operation_id durable ni journal (§23.3).
    operation_id = None if options.dry_run else str(uuid.uuid4())

    manager = LockManager(
        root,
        command=command,
        operation_id=operation_id,
        document=document,
        wait_seconds=0.0,  # mutaciones: fail-fast (§19)
    )
    try:
        manager.acquire()
    except LockError as exc:
        return SyncResult(
            command=command,
            success=False,
            exit_code=12,
            phase=OperationPhase.ACQUIRING_LOCK,
            error_code=codes.E_LOCKED,
            error_message=str(exc),
            document=document,
            dry_run=options.dry_run,
        )

    try:
        return _run_locked(
            root,
            config,
            direction,
            adapter,
            options=options,
            logger=logger,
            confirm=confirm,
            document=document,
            operation_id=operation_id,
        )
    finally:
        manager.release()


def _run_locked(
    root: Path,
    config: Config,
    direction: Direction,
    adapter,
    *,
    options: SyncOptions,
    logger: RunLogger,
    confirm: ConfirmFn | None,
    document: Path,
    operation_id: str | None,
) -> SyncResult:
    command = direction.value
    journals = JournalStore(root)
    record: JournalRecord | None = None

    # -- RECOVERY_CHECK (§13.1) --------------------------------------------
    pending = journals.pending()
    if pending:
        journal = pending[0]
        return SyncResult(
            command=command,
            success=False,
            exit_code=10,
            phase=OperationPhase.RECOVERY_REQUIRED,
            operation_id=journal.operation_id,
            document=document,
            error_code=codes.E_RECOVERY_PENDING,
            error_message=(
                f"recuperación pendiente: journal {journal.operation_id} en fase "
                f"{journal.phase.value}; ejecute `gvba recover` antes de mutar"
            ),
            dry_run=options.dry_run,
        )

    logger.info(
        EV_OPERATION_STARTED,
        f"{command} iniciado",
        phase=OperationPhase.DISCOVERING.value,
    )

    # -- Journal durable (§16.2, paso 1) ------------------------------------
    if operation_id is not None:
        record = JournalRecord(
            operation_id=operation_id,
            command=command,
            tool_version=__version__,
            started_at_utc=fs.utc_now_iso(),
            updated_at_utc=fs.utc_now_iso(),
            phase=OperationPhase.DISCOVERING,
            pid=fs.current_pid(),
            user=fs.current_user(),
            machine=fs.current_machine(),
            project_root=str(root),
            document_path=str(document),
            intent={
                "dry_run": options.dry_run,
                "yes": options.yes,
                "allow_signature_loss": options.allow_signature_loss,
            },
        )
        journals.begin(record)

    phase = OperationPhase.DISCOVERING
    try:
        # -- DISCOVERING / VALIDATING (§15) ---------------------------------
        try:
            discovery = discover(
                root, config, adapter=adapter, offline=False, strict_state=True
            )
        except OfficeNotAvailable as exc:
            raise _Abort(4, exc.code, str(exc)) from exc
        except VbaAccessDenied as exc:
            raise _Abort(8, exc.code, str(exc)) from exc
        except DocumentInaccessible as exc:
            raise _Abort(7, exc.code, str(exc)) from exc
        except OfficeError as exc:
            raise _Abort(4, exc.code, str(exc)) from exc

        phase = OperationPhase.VALIDATING
        if record:
            journals.advance(record, phase)
        try:
            _preflight(
                config, document, adapter, direction, options, discovery
            )
        except OfficeError as exc:
            raise _Abort(_office_exit(exc), exc.code, str(exc)) from exc

        # -- PLANNING (§12.5) ------------------------------------------------
        phase = OperationPhase.PLANNING
        if record:
            journals.advance(record, phase)

        authorized = config.sync.delete_missing_components and options.yes
        plan = build_plan(
            discovery.classification,
            direction,
            config,
            delete_authorized=authorized,
            bootstrap=discovery.bootstrap,
        )

        # Confirmación interactiva de eliminaciones (§12.6).
        if (
            not authorized
            and config.sync.delete_missing_components
            and plan.blocking
            and all(
                "confirmación explícita" in (i.blocking_reason or "")
                for i in plan.blocking
            )
            and options.interactive
            and confirm is not None
        ):
            if confirm(
                "El plan incluye eliminaciones (sync.delete_missing_components=true). "
                "¿Confirmar propagación de borrados?"
            ):
                authorized = True
                plan = build_plan(
                    discovery.classification,
                    direction,
                    config,
                    delete_authorized=True,
                    bootstrap=discovery.bootstrap,
                )

        logger.info(
            EV_PLAN_CREATED,
            f"plan {command} construido",
            phase=phase.value,
            blocking=len(plan.blocking),
            actions=plan.summary()["actions_total"],
        )

        # Firma digital: push bloquea por defecto (§20.4).
        signature_block = None
        if direction is Direction.PUSH and discovery.office is not None:
            if discovery.office.signature_detected:
                if not options.allow_signature_loss:
                    signature_block = (
                        "documento con firma digital detectada; push bloqueado "
                        "por defecto (§20.4). Use --allow-signature-loss con "
                        "respaldo y confirmación"
                    )
                elif not (options.yes or (options.interactive and confirm)):
                    signature_block = (
                        "--allow-signature-loss exige confirmación explícita "
                        "(--yes en modo no interactivo, §20.4)"
                    )

        if plan.blocked or signature_block:
            reasons = [i.blocking_reason for i in plan.blocking if i.blocking_reason]
            if signature_block:
                reasons.append(signature_block)
            message = "; ".join(str(r) for r in reasons)
            if record:
                journals.advance(
                    record,
                    OperationPhase.BLOCKED,
                    plan=plan.items_json(),
                    error={"code": codes.E_BLOCKED_PLAN, "message": message},
                )
                journals.advance(record, OperationPhase.ABORTED)
            logger.error(
                EV_VALIDATION_FAILED,
                f"plan {command} bloqueado",
                phase=OperationPhase.BLOCKED.value,
                error_code=codes.E_BLOCKED_PLAN,
            )
            code = (
                codes.E_SIGNATURE_DETECTED
                if signature_block
                else codes.E_BLOCKED_PLAN
            )
            return SyncResult(
                command=command,
                success=False,
                exit_code=6,
                phase=OperationPhase.BLOCKED,
                operation_id=operation_id,
                plan=plan,
                document=document,
                bootstrap=discovery.bootstrap,
                error_code=code,
                error_message=message,
                diagnostics=discovery.diagnostics,
                dry_run=options.dry_run,
            )

        # -- READY (§13.1) ---------------------------------------------------
        if options.dry_run:
            return SyncResult(
                command=command,
                success=True,
                exit_code=0,
                phase=OperationPhase.READY,
                plan=plan,
                document=document,
                bootstrap=discovery.bootstrap,
                diagnostics=discovery.diagnostics,
                dry_run=True,
            )

        if plan.requires_confirmation and not options.yes and not (
            options.interactive and confirm
        ):
            if record:
                journals.advance(record, OperationPhase.BLOCKED)
                journals.advance(record, OperationPhase.ABORTED)
            return SyncResult(
                command=command,
                success=False,
                exit_code=6,
                phase=OperationPhase.BLOCKED,
                operation_id=operation_id,
                plan=plan,
                document=document,
                bootstrap=discovery.bootstrap,
                error_code=codes.E_DELETE_NOT_AUTHORIZED,
                error_message=(
                    "el plan requiere confirmación explícita de eliminaciones; "
                    "use --yes"
                ),
                diagnostics=discovery.diagnostics,
            )

        assert record is not None and operation_id is not None
        record.plan = plan.items_json()

        if direction is Direction.PUSH:
            return _execute_push(
                root,
                config,
                discovery,
                plan,
                adapter,
                options,
                logger,
                record,
                journals,
                document=document,
                authorized=authorized,
            )
        return _execute_pull(
            root,
            config,
            discovery,
            plan,
            options,
            logger,
            record,
            journals,
            document=document,
            authorized=authorized,
        )

    except _Abort as exc:
        if record:
            journals.advance(
                record,
                OperationPhase.ABORTED,
                error={"code": exc.code, "message": exc.message},
            )
        logger.error(
            EV_VALIDATION_FAILED,
            exc.message,
            phase=phase.value,
            error_code=exc.code,
        )
        return SyncResult(
            command=command,
            success=False,
            exit_code=exc.exit_code,
            phase=OperationPhase.ABORTED,
            operation_id=operation_id,
            document=document,
            error_code=exc.code,
            error_message=exc.message,
            dry_run=options.dry_run,
        )
    except _RecoveryRequired as exc:
        if record:
            journals.advance(
                record,
                OperationPhase.RECOVERY_REQUIRED,
                error={"code": exc.code, "message": exc.message},
            )
            logger.error(
                EV_OPERATION_RECOVERY_REQUIRED,
                exc.message,
                phase=OperationPhase.RECOVERY_REQUIRED.value,
                error_code=exc.code,
            )
        return SyncResult(
            command=command,
            success=False,
            exit_code=10,
            phase=OperationPhase.RECOVERY_REQUIRED,
            operation_id=operation_id,
            document=document,
            error_code=exc.code,
            error_message=exc.message,
            dry_run=options.dry_run,
        )
    except BackupError as exc:
        if record:
            journals.advance(
                record,
                OperationPhase.ABORTED,
                error={"code": exc.code, "message": str(exc)},
            )
        return SyncResult(
            command=command,
            success=False,
            exit_code=9,
            phase=OperationPhase.ABORTED,
            operation_id=operation_id,
            document=document,
            error_code=exc.code,
            error_message=str(exc),
            dry_run=options.dry_run,
        )
    except StateFatal as exc:
        if record:
            journals.advance(
                record,
                OperationPhase.ABORTED,
                error={"code": exc.code, "message": exc.message},
            )
        return SyncResult(
            command=command,
            success=False,
            exit_code=11,
            phase=OperationPhase.ABORTED,
            operation_id=operation_id,
            document=document,
            error_code=exc.code,
            error_message=exc.message,
            dry_run=options.dry_run,
        )
    except Exception as exc:  # fallback: exit 1 (§23.2)
        if record:
            journals.advance(
                record,
                OperationPhase.ABORTED,
                error={"code": "E_INTERNAL", "message": str(exc)},
            )
        logger.error(
            "operation.failed",
            f"error interno en {command}",
            phase=phase.value,
            exception=exc,
        )
        return SyncResult(
            command=command,
            success=False,
            exit_code=1,
            phase=OperationPhase.ABORTED,
            operation_id=operation_id,
            document=document,
            error_code="E_INTERNAL",
            error_message=f"error interno: {exc}",
            dry_run=options.dry_run,
        )


# ---------------------------------------------------------------------------
# Preflight (§16.1, §8.5)
# ---------------------------------------------------------------------------

def _preflight(
    config: Config,
    document: Path,
    adapter,
    direction: Direction,
    options: SyncOptions,
    discovery: Discovery,
) -> None:
    """Precondiciones operacionales; lanza ``_Abort`` con el código exacto."""
    adapter.check_office()

    state = adapter.probe_document(document)
    if not state.exists:
        raise _Abort(
            4, codes.E_DOCUMENT_MISSING, f"el documento {document} no existe"
        )
    # §8.5: documento no bloqueado, no abierto en otra instancia, no solo lectura.
    if state.is_open or state.locked:
        raise _Abort(
            7,
            codes.E_DOCUMENT_LOCKED,
            f"el documento {document} está abierto o bloqueado por otra "
            "aplicación; ciérrelo antes de operar (§20.2)",
        )
    if state.readonly:
        raise _Abort(
            7,
            codes.E_DOCUMENT_READONLY,
            f"el documento {document} es de solo lectura",
        )

    # Acceso a VBProject / proyecto protegido (§20.3).
    adapter.check_vba_access(document)

    # Firma digital solo bloquea push (§20.4) — evaluado en el plan.


# ---------------------------------------------------------------------------
# push (§16)
# ---------------------------------------------------------------------------

def _execute_push(
    root: Path,
    config: Config,
    discovery: Discovery,
    plan: SyncPlan,
    adapter,
    options: SyncOptions,
    logger: RunLogger,
    record: JournalRecord,
    journals: JournalStore,
    *,
    document: Path,
    authorized: bool,
) -> SyncResult:
    operation_id = record.operation_id
    # Fingerprint del original en bytes (preflight, §16.2, paso 2): se compara
    # de nuevo justo antes del commit para detectar cambios externos (§19).
    try:
        document_fingerprint_before = hash_file(document)
    except OSError as exc:
        raise _Abort(
            9, codes.E_VERIFICATION_FAILED, f"no se pudo fingerprintar: {exc}"
        ) from exc
    record.fingerprints["document_before"] = document_fingerprint_before

    # -- BACKING_UP (§16.2, paso 5) ----------------------------------------
    journals.advance(record, OperationPhase.BACKING_UP)
    backup_id = None
    if config.backup.enabled and config.sync.backup_before_push:
        store = BackupStore(root)
        backup = store.create(
            kind="operation",
            operation_id=operation_id,
            command="push",
            document=document,
        )
        backup_id = backup.backup_id
        record.backup = {
            "backup_id": backup.backup_id,
            "path": str(backup.directory),
        }
        journals.step(record, "backup")
        logger.info(
            EV_BACKUP_CREATED,
            "backup operacional creado",
            phase=OperationPhase.BACKING_UP.value,
            backup_id=backup.backup_id,
        )

    # -- STAGING (§16.2, paso 6) -------------------------------------------
    journals.advance(record, OperationPhase.STAGING)
    staging_dir = root / ".gvba" / "staging" / operation_id
    try:
        staging_dir.mkdir(parents=True, exist_ok=True)
        staged_document = staging_dir / document.name
        shutil.copy2(fs.win_long(document), fs.win_long(staged_document))
    except OSError as exc:
        raise _Abort(
            9, codes.E_STAGING_FAILED, f"staging falló: {exc}"
        ) from exc
    journals.step(record, "staged_document")
    logger.info(
        EV_STAGING_COMPLETED,
        "copia del documento en staging",
        phase=OperationPhase.STAGING.value,
    )

    # -- APPLYING (§16.2, paso 8-10) ---------------------------------------
    journals.advance(record, OperationPhase.APPLYING)
    operations = _push_operations(discovery, plan, config)
    try:
        adapter.apply_plan(staged_document, operations)
    except OfficeError as exc:
        raise _Abort(9, exc.code, str(exc)) from exc
    except Exception as exc:
        raise _Abort(
            9, codes.E_STAGING_FAILED, f"falló la aplicación en staging: {exc}"
        ) from exc
    journals.step(record, "applied")
    # Fingerprint del contenido planificado (§18.2): permite clasificar la
    # recuperación comparando "contenido actual vs plan" (§18.3, paso 5).
    try:
        record.fingerprints["staged_document"] = hash_file(staged_document)
        journals.save(record)
    except OSError:
        pass

    # -- VERIFYING (§16.2, paso 12-13) -------------------------------------
    journals.advance(record, OperationPhase.VERIFYING)
    expected = _expected_office_hashes(discovery, plan)
    try:
        adapter.verify(staged_document, expected)
    except VerificationFailed as exc:
        raise _Abort(9, exc.code, str(exc)) from exc
    except OfficeError as exc:
        raise _Abort(9, exc.code, str(exc)) from exc

    # El original no cambió desde el preflight (§16.2, paso 13).
    try:
        current_fingerprint = hash_file(document)
    except OSError as exc:
        raise _Abort(
            9, codes.E_VERIFICATION_FAILED, f"no se pudo releer: {exc}"
        ) from exc
    if current_fingerprint != document_fingerprint_before:
        raise _Abort(
            6,
            codes.E_EXTERNAL_CHANGE,
            "el documento cambió externamente entre el preflight y el "
            "commit; operación abortada (§19)",
        )
    journals.step(record, "verified_original_unchanged")
    logger.info(
        EV_VERIFICATION_COMPLETED,
        "verificación de staging correcta",
        phase=OperationPhase.VERIFYING.value,
    )

    # -- COMMITTING (§16.2, paso 14) ---------------------------------------
    journals.advance(record, OperationPhase.COMMITTING)
    logger.info(
        EV_COMMIT_STARTED,
        "commit del documento iniciado",
        phase=OperationPhase.COMMITTING.value,
    )
    try:
        staged_bytes = fs.win_long(staged_document).read_bytes()
        fs.atomic_write_bytes(document, staged_bytes)
    except OSError as exc:
        raise _RecoveryRequired(
            codes.E_STAGING_FAILED,
            f"commit interrumpido: {exc}; ejecute `gvba recover`",
        ) from exc

    # -- VERIFY committed (§16.2, paso 15) ----------------------------------
    try:
        adapter.verify(document, expected)
    except (VerificationFailed, OfficeError) as exc:
        raise _RecoveryRequired(
            codes.E_VERIFICATION_FAILED,
            f"verificación post-commit fallida: {exc}; ejecute `gvba recover`",
        ) from exc

    # -- UPDATING_STATE (§16.2, paso 16-17) --------------------------------
    journals.advance(record, OperationPhase.UPDATING_STATE)
    new_document_fingerprint = hash_file(document)
    new_state = compute_new_state(
        discovery, plan, config,
        document_fingerprint=new_document_fingerprint,
        operation_id=operation_id,
        kind="push",
    )
    _save_state(root, new_state, logger)
    journals.step(record, "state_updated")
    logger.info(
        EV_STATE_UPDATED,
        "state.json actualizado atómicamente",
        phase=OperationPhase.UPDATING_STATE.value,
    )

    # -- COMPLETED (§16.2, paso 18-19) --------------------------------------
    journals.complete(
        record,
        {
            "success": True,
            "backup_id": backup_id,
            "actions": plan.summary()["actions_total"],
        },
    )
    logger.info(
        EV_COMMIT_COMPLETED,
        "commit completado",
        phase=OperationPhase.COMMITTING.value,
    )
    _retention(root, config, journals, logger)
    _cleanup_staging(staging_dir)
    logger.info(
        EV_OPERATION_COMPLETED,
        "push completado",
        phase=OperationPhase.COMPLETED.value,
        operation_id=operation_id,
    )
    return SyncResult(
        command="push",
        success=True,
        exit_code=0,
        phase=OperationPhase.COMPLETED,
        operation_id=operation_id,
        plan=plan,
        backup_id=backup_id,
        document=document,
        bootstrap=discovery.bootstrap,
    )


def _push_operations(
    discovery: Discovery, plan: SyncPlan, config: Config
) -> list[ComponentOperation]:
    operations: list[ComponentOperation] = []
    for item in plan.items:
        if item.action in ("create", "update", "restore", "delete"):
            artifact = discovery.source.get(item.component_id)
            operations.append(
                ComponentOperation(
                    component_id=item.component_id,
                    identity=item.identity,
                    action=item.action,
                    text=artifact.text if artifact else None,
                    frx_bytes=artifact.frx_bytes if artifact else None,
                )
            )
    return operations


def _expected_office_hashes(discovery: Discovery, plan: SyncPlan) -> dict[str, str | None]:
    """Hashes esperados tras el apply: componentes del plan + no administrados (§9.5).

    ``None`` = componente que DEBE estar ausente (borrado confirmado).
    """
    expected: dict[str, str | None] = {}
    planned_ids: set[str] = set()
    for item in plan.items:
        planned_ids.add(item.component_id)
        if item.action == "delete":
            expected[item.component_id] = None
        elif item.source_hash:
            expected[item.component_id] = item.source_hash
    # Componentes no administrados: sin modificar (§9.5).
    for comp in discovery.classification.components:
        if comp.component_id in planned_ids:
            continue
        if comp.state.value == "UNMANAGED" and comp.office_hash:
            expected[comp.component_id] = comp.office_hash
    return expected


# ---------------------------------------------------------------------------
# pull (§17)
# ---------------------------------------------------------------------------

def _execute_pull(
    root: Path,
    config: Config,
    discovery: Discovery,
    plan: SyncPlan,
    options: SyncOptions,
    logger: RunLogger,
    record: JournalRecord,
    journals: JournalStore,
    *,
    document: Path,
    authorized: bool,
) -> SyncResult:
    operation_id = record.operation_id
    staging_dir = root / ".gvba" / "staging" / operation_id
    source_root = config.source

    # Fingerprints de los archivos fuente afectados (§17.1, paso 1).
    affected = _affected_source_paths(discovery, plan, root)
    fingerprints_before = {
        str(path): (hash_file(path) if path.exists() else None)
        for path in affected
    }
    record.fingerprints["files_before"] = dict(fingerprints_before)

    # -- STAGING: exportar Office a staging y construir el árbol final (§17.2)
    journals.advance(record, OperationPhase.STAGING)
    try:
        (staging_dir / "src").mkdir(parents=True, exist_ok=True)
        _build_pull_staging(discovery, plan, root, staging_dir, config)
    except OSError as exc:
        raise _Abort(9, codes.E_STAGING_FAILED, f"staging falló: {exc}") from exc
    journals.step(record, "staging_tree")
    logger.info(
        EV_STAGING_COMPLETED,
        "árbol fuente construido en staging",
        phase=OperationPhase.STAGING.value,
    )

    # Verificación de la exportación: hashes de staging == inventario (§17.1, paso 3).
    journals.advance(record, OperationPhase.VERIFYING)
    _verify_pull_staging(discovery, plan, root, staging_dir, config)
    journals.step(record, "staging_verified")

    # Fingerprint del árbol planificado (§18.2): "contenido actual vs plan".
    plan_map: dict[str, str | None] = {}
    for path in affected:
        rel = _rel_or_none(path, root)
        staged = (staging_dir / rel) if rel else None
        plan_map[str(path)] = (
            fs.hash_file(staged) if staged and staged.exists() else None
        )
    record.fingerprints["files_plan"] = plan_map
    journals.save(record)

    # -- BACKING_UP (§17.1, paso 5) ----------------------------------------
    journals.advance(record, OperationPhase.BACKING_UP)
    backup_id = None
    if config.backup.enabled and config.sync.backup_before_pull:
        store = BackupStore(root)
        backup = store.create(
            kind="operation",
            operation_id=operation_id,
            command="pull",
            source_files=[p for p in affected if p.exists()],
            source_root=source_root,
        )
        backup_id = backup.backup_id
        record.backup = {
            "backup_id": backup.backup_id,
            "path": str(backup.directory),
        }
        journals.step(record, "backup")
        logger.info(
            EV_BACKUP_CREATED,
            "backup de archivos fuente creado",
            phase=OperationPhase.BACKING_UP.value,
            backup_id=backup.backup_id,
        )

    # -- Verificar que src/ no cambió desde el preflight (§17.1, paso 6) ----
    for path_str, before in fingerprints_before.items():
        path = Path(path_str)
        after = hash_file(path) if path.exists() else None
        if after != before:
            raise _Abort(
                6,
                codes.E_EXTERNAL_CHANGE,
                f"el archivo {path} cambió externamente entre el preflight y "
                "el commit; operación abortada (§19)",
            )
    journals.step(record, "source_unchanged")

    # -- APPLYING/COMMITTING: manifiesto por archivo (§17.2) ----------------
    journals.advance(record, OperationPhase.APPLYING)
    manifest: list[dict] = []
    record.manifest = manifest

    journals.advance(record, OperationPhase.COMMITTING)
    logger.info(
        EV_COMMIT_STARTED,
        "commit de archivos fuente iniciado",
        phase=OperationPhase.COMMITTING.value,
    )
    committed: list[tuple[Path, str | None]] = []
    try:
        for path in affected:
            rel = _rel_or_none(path, root)
            staging_candidate = staging_dir / rel if rel else None
            entry = {
                "original_path": str(path),
                "staging_path": str(staging_candidate) if staging_candidate else None,
                "hash_before": fingerprints_before.get(str(path)),
                "operation": None,
                "completed": False,
                "backup_path": record.backup.get("path") if record.backup else None,
            }
            will_exist = staging_candidate is not None and staging_candidate.exists()
            if will_exist:
                data = fs.win_long(staging_candidate).read_bytes()
                entry["hash_after"] = fs.hash_bytes(data)
                entry["operation"] = "replace" if path.exists() else "create"
                fs.atomic_write_bytes(path, data)
                committed.append((path, fs.hash_bytes(data)))
            elif path.exists():
                entry["hash_after"] = None
                entry["operation"] = "delete"
                fs.win_long(path).unlink()
                committed.append((path, None))
            else:
                entry["operation"] = "noop"
            entry["completed"] = True
            manifest.append(entry)
    except OSError as exc:
        record.manifest = manifest
        raise _RecoveryRequired(
            codes.E_STAGING_FAILED,
            f"commit multiarchivo interrumpido: {exc}; ejecute `gvba recover`",
        ) from exc

    # -- Verificación del árbol comprometido (§17.1, paso 9) ----------------
    for path, expected_hash in committed:
        if expected_hash is None:
            if path.exists():
                raise _RecoveryRequired(
                    codes.E_VERIFICATION_FAILED,
                    f"el archivo {path} debía haberse eliminado",
                )
            continue
        actual = hash_file(path)
        if actual != expected_hash:
            raise _RecoveryRequired(
                codes.E_VERIFICATION_FAILED,
                f"hash comprometido distinto del esperado en {path}",
            )
    journals.step(record, "tree_verified")
    logger.info(
        EV_VERIFICATION_COMPLETED,
        "árbol fuente verificado",
        phase=OperationPhase.VERIFYING.value,
    )

    # -- UPDATING_STATE (§17.1, paso 10) -----------------------------------
    journals.advance(record, OperationPhase.UPDATING_STATE)
    new_state = compute_new_state(
        discovery,
        plan,
        config,
        document_fingerprint=(
            discovery.office.document_fingerprint if discovery.office else None
        ),
        operation_id=operation_id,
        kind="pull",
    )
    _save_state(root, new_state, logger)
    journals.step(record, "state_updated")
    logger.info(
        EV_STATE_UPDATED,
        "state.json actualizado atómicamente",
        phase=OperationPhase.UPDATING_STATE.value,
    )

    # -- COMPLETED (§17.1, paso 11) ----------------------------------------
    journals.complete(
        record,
        {
            "success": True,
            "backup_id": backup_id,
            "actions": plan.summary()["actions_total"],
        },
    )
    logger.info(
        EV_COMMIT_COMPLETED,
        "commit completado",
        phase=OperationPhase.COMMITTING.value,
    )
    _retention(root, config, journals, logger)
    _cleanup_staging(staging_dir)
    logger.info(
        EV_OPERATION_COMPLETED,
        "pull completado",
        phase=OperationPhase.COMPLETED.value,
        operation_id=operation_id,
    )
    return SyncResult(
        command="pull",
        success=True,
        exit_code=0,
        phase=OperationPhase.COMPLETED,
        operation_id=operation_id,
        plan=plan,
        backup_id=backup_id,
        document=document,
        bootstrap=discovery.bootstrap,
    )


def _affected_source_paths(
    discovery: Discovery, plan: SyncPlan, root: Path
) -> list[Path]:
    """Archivos fuente tocados por el plan (crear/actualizar/restaurar/borrar)."""
    from gvba.application.inventory import expected_rel_path

    paths: list[Path] = []
    for item in plan.items:
        if item.action in ("create", "update", "restore"):
            target = root / expected_rel_path(item.identity)
            paths.append(target)
            # El formulario es una unidad lógica: .frm y .frx viajan juntos (§9.3).
            if item.identity.kind is ComponentKind.USER_FORM:
                paths.append(target.with_suffix(".frx"))
            # Archivo con nombre erróneo: el siguiente pull lo reescribe como
            # <VB_Name>.<ext> y elimina el anterior (§9.2).
            artifact = discovery.source.get(item.component_id)
            if artifact and artifact.path and artifact.name_mismatch:
                paths.append(artifact.path)
        elif item.action == "delete":
            artifact = discovery.source.get(item.component_id)
            if artifact and artifact.path:
                paths.append(artifact.path)
            else:
                paths.append(root / expected_rel_path(item.identity))
    # Duplicados preservando orden
    seen: set[str] = set()
    unique: list[Path] = []
    for p in paths:
        key = str(p).lower()
        if key not in seen:
            seen.add(key)
            unique.append(p)
    return unique


def _build_pull_staging(
    discovery: Discovery,
    plan: SyncPlan,
    root: Path,
    staging_dir: Path,
    config: Config,
) -> None:
    """Construye en staging los archivos que el pull escribirá (§17.1, paso 4).

    El árbol de staging refleja la raíz: ``.gvba/staging/<op>/src/...``.
    """
    from gvba.application.inventory import apply_line_endings, expected_rel_path

    office_by_id = {
        c.component_id: c.triple.office for c in discovery.classification.components
    }
    for item in plan.items:
        if item.action in ("create", "update", "restore"):
            office_comp = office_by_id.get(item.component_id)
            if office_comp is None:
                continue
            rel = expected_rel_path(item.identity)
            target = staging_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            previous = None
            original = root / rel
            if original.exists():
                try:
                    previous, _ = read_text_utf8(original)
                except (OSError, UnicodeDecodeError):
                    previous = None
            text = office_comp.text or ""
            out = apply_line_endings(
                text,
                config.sync.source_line_endings,
                previous_text=previous,
            )
            fs.atomic_write_text(target, out)
            if (
                item.identity.kind is ComponentKind.USER_FORM
                and office_comp.frx_bytes is not None
            ):
                fs.atomic_write_bytes(target.with_suffix(".frx"), office_comp.frx_bytes)


def _verify_pull_staging(
    discovery: Discovery,
    plan: SyncPlan,
    root: Path,
    staging_dir: Path,
    config: Config,
) -> None:
    """Canonicaliza la exportación y verifica hashes (§17.1, paso 3)."""
    from gvba.application.inventory import expected_rel_path
    from gvba.domain.canonical import hash_document_module, hash_form

    for item in plan.items:
        if item.action not in ("create", "update", "restore"):
            continue
        office_comp = next(
            (
                c.triple.office
                for c in discovery.classification.components
                if c.component_id == item.component_id
            ),
            None,
        )
        if office_comp is None:
            continue
        rel = expected_rel_path(item.identity)
        staged = staging_dir / rel
        if not staged.exists():
            raise _Abort(
                9,
                codes.E_VERIFICATION_FAILED,
                f"la exportación no produjo {rel}",
            )
        text, _bom = read_text_utf8(staged)
        kind = item.identity.kind
        if kind is ComponentKind.USER_FORM:
            frx = staged.with_suffix(".frx")
            frx_bytes = fs.win_long(frx).read_bytes() if frx.exists() else None
            actual = hash_form(text, frx_bytes)
        elif kind is ComponentKind.DOCUMENT_MODULE:
            actual = hash_document_module(item.identity, text)
        else:
            actual = hash_text(text)
        expected = item.office_hash or item.source_hash
        if expected and actual != expected:
            raise _Abort(
                9,
                codes.E_VERIFICATION_FAILED,
                f"hash de exportación distinto del inventario para {rel}",
            )


# ---------------------------------------------------------------------------
# Base común y utilidades compartidas
# ---------------------------------------------------------------------------

def compute_new_state(
    discovery: Discovery,
    plan: SyncPlan,
    config: Config,
    *,
    document_fingerprint: str | None,
    operation_id: str,
    kind: str,
) -> ProjectState:
    """Calcula la nueva base únicamente para componentes confirmados (§16.2)."""
    new_state = ProjectState(
        project_fingerprint=config.project_fingerprint(),
        document_fingerprint=document_fingerprint,
    )
    plan_by_id = {item.component_id: item for item in plan.items}
    plan_by_id.update({item.component_id: item for item in plan.blocking})

    for comp in discovery.classification.components:
        cid = comp.component_id
        if comp.state.value == "UNMANAGED":
            continue  # los no administrados nunca entran en la base
        item = plan_by_id.get(cid)
        action = item.action if item else None
        new_base = item.new_base_hash if item else None

        if action == "delete" or (action == "register_base" and new_base is None):
            # Borrado propagado o DELETED_BOTH: retirar de la base (§12.5).
            continue

        # Acciones que confirman base: create/update/restore/register_base/noop.
        if action in ("create", "update", "restore"):
            # Tras el commit, ambos extremos coinciden con el contenido
            # confirmado (push: S; pull: O).
            confirmed = comp.source_hash if kind == "push" else comp.office_hash
            if confirmed is None:
                continue
            base_hash = confirmed
            source_hash_at = confirmed
            office_hash_at = confirmed
        elif action == "register_base":
            base_hash = new_base or comp.source_hash or comp.office_hash
            source_hash_at = comp.source_hash
            office_hash_at = comp.office_hash
        else:  # noop / None (sin cambios): conservar base, refrescar hashes
            base_hash = comp.base_hash
            source_hash_at = comp.source_hash
            office_hash_at = comp.office_hash
            if base_hash is None:
                continue

        if base_hash is None:
            continue

        source_path = (
            comp.triple.source.rel_path if comp.triple.source else None
        )
        if source_path is None and discovery.state and cid in discovery.state.components:
            source_path = discovery.state.components[cid].source_path

        new_state.components[cid] = StateComponentRecord(
            kind=comp.identity.kind.value,
            internal_name=comp.identity.internal_name,
            office_object_id=comp.identity.office_object_id,
            source_path=source_path,
            base_hash=base_hash,
            source_hash_at_commit=source_hash_at,
            office_hash_at_commit=office_hash_at,
            tracked=True,
        )

    # Última operación exitosa (§11.2): esta misma operación, ya confirmada.
    new_state.last_successful_operation = {
        "id": operation_id,
        "kind": kind,
        "completed_at_utc": fs.utc_now_iso(),
    }
    return new_state


def _save_state(root: Path, state: ProjectState, logger: RunLogger) -> None:
    store = StateStore(root)
    store.save_atomically(state)


def _retention(
    root: Path, config: Config, journals: JournalStore, logger: RunLogger
) -> None:
    """Retención solo después del éxito (§8.2, §21.2)."""
    if not config.backup.enabled:
        return
    store = BackupStore(root)
    protected = store.pending_recovery_backup_ids(journals.pending())
    removed = store.apply_retention(
        config.backup.retain_operations, protected=protected
    )
    if removed:
        logger.info(
            "backup.retention",
            f"retención eliminó {len(removed)} backups antiguos",
            removed=[str(p) for p in removed],
        )


def _cleanup_staging(staging_dir: Path) -> None:
    try:
        shutil.rmtree(staging_dir, ignore_errors=True)
    except OSError:
        pass


def _rel_or_none(path: Path, root: Path) -> str | None:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return None
