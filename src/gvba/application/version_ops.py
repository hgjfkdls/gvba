"""Operaciones de versionado que modifican archivos de usuario (plan Fase D).

``branch switch`` y ``reset --hard`` ejecutan el ciclo §13 completo: journal,
backup operacional, staging, manifiesto por archivo (§17), verificación y refs
atómicas. Las operaciones puras de refs (commit/create/delete/tag/puntero)
viven en ``cli/commands/versioning.py`` y se protegen por escritura atómica
(plan §4.2).

Cero imports de Office (NFR-V004).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from gvba import __version__
from gvba.application.config import Config
from gvba.application.planning import discover
from gvba.domain.canonical import hash_file
from gvba.domain.journal import JournalRecord, OperationPhase
from gvba.domain.versioning import (
    Manifest,
    Tree,
    build_tree,
)
from gvba.infrastructure import fs
from gvba.infrastructure.backups import BackupError, BackupStore
from gvba.infrastructure.journal_store import JournalStore
from gvba.infrastructure.logging_ import (
    EV_BACKUP_CREATED,
    EV_COMMIT_STARTED,
    EV_OPERATION_COMPLETED,
    EV_OPERATION_RECOVERY_REQUIRED,
    EV_STAGING_COMPLETED,
    RunLogger,
)
from gvba.infrastructure.versions import VersionError, VersionStore

# Códigos (plan §5.3 / §23.2).
E_DIRTY_TREE = "E_DIRTY_TREE"
E_EXTERNAL_CHANGE = "E_EXTERNAL_CHANGE"
E_STAGING_FAILED = "E_STAGING_FAILED"
E_VERIFICATION_FAILED = "E_VERIFICATION_FAILED"
E_BACKUP_FAILED = "E_BACKUP_FAILED"


class _Abort(Exception):
    """Fallo pre-escritura: el árbol del usuario queda intacto (→ ABORTED)."""

    def __init__(self, exit_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.exit_code = exit_code
        self.code = code
        self.message = message


class _Uncertain(Exception):
    """Escritura iniciada sin verificación (→ RECOVERY_REQUIRED, exit 10)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class RestoreOutcome:
    success: bool
    exit_code: int
    phase: OperationPhase
    operation_id: str | None = None
    backup_id: str | None = None
    restored_files: int = 0
    error_code: str | None = None
    error_message: str | None = None
    sync_pending: dict | None = None


def is_tree_dirty(
    root: Path, config: Config, store: VersionStore, index
) -> tuple[bool, Tree, Manifest | None]:
    """¿Difiere ``src/`` del tip actual? (FR-V006, plan §6.1/§6.6).

    Con tip ``null`` (sin commits): sucio si el árbol no está vacío.
    """
    tree = build_tree(root, config.source)
    head = index.head_commit
    if head is None:
        return (len(tree.entries) > 0, tree, None)
    tip = store.read_commit(head)
    return (tree.tree_hash != tip.tree_hash, tree, tip)


def sync_pending(root: Path, config: Config) -> dict:
    """Estados de sincronización en modo offline (FR-V013, §15 sin Office)."""
    try:
        discovery = discover(root, config, offline=True)
        return discovery.classification.counts()
    except Exception:
        return {}


def restore_tree(
    *,
    root: Path,
    config: Config,
    store: VersionStore,
    target: Manifest,
    command: str,
    operation_id: str,
    logger: RunLogger,
    new_head_branch: str | None = None,
    new_branch_head: str | None = None,
) -> RestoreOutcome:
    """Ciclo §13 para reescribir ``src/`` hacia el árbol de ``target`` (§6.6).

    - ``new_head_branch``: mover HEAD a otra rama (switch).
    - ``new_branch_head``: mover el puntero de la rama actual (reset --hard).
    - Fases previas a la primera escritura → ``ABORTED`` (src intacto);
      desde ``COMMITTING`` → ``RECOVERY_REQUIRED`` (exit 10, §16.3).
    """
    journals = JournalStore(root)
    source = config.source
    index_before = store.index_fingerprint()
    record = JournalRecord(
        operation_id=operation_id,
        command=command,
        tool_version=__version__,
        started_at_utc=fs.utc_now_iso(),
        updated_at_utc=fs.utc_now_iso(),
        phase=OperationPhase.BACKING_UP,
        pid=fs.current_pid(),
        user=fs.current_user(),
        machine=fs.current_machine(),
        project_root=str(root),
        intent={
            "target_commit": target.commit_id,
            "new_head_branch": new_head_branch,
            "new_branch_head": new_branch_head,
        },
        fingerprints={
            "index_before": index_before,
            "target_commit": target.commit_id,
            "new_head_branch": new_head_branch,
            "set_branch_head": new_branch_head,
        },
    )

    def _fail(phase: OperationPhase, code: str, message: str, exit_code: int,
              *, recovery: bool = False) -> RestoreOutcome:
        if recovery:
            journals.advance(
                record, OperationPhase.RECOVERY_REQUIRED,
                error={"code": code, "message": message},
            )
            logger.error(
                EV_OPERATION_RECOVERY_REQUIRED, message,
                phase=OperationPhase.RECOVERY_REQUIRED.value, error_code=code,
            )
        else:
            journals.advance(
                record, OperationPhase.ABORTED,
                error={"code": code, "message": message},
            )
        return RestoreOutcome(
            success=False,
            exit_code=exit_code,
            phase=OperationPhase.RECOVERY_REQUIRED if recovery
            else OperationPhase.ABORTED,
            operation_id=operation_id,
            error_code=code,
            error_message=message,
        )

    backup_id: str | None = None
    writes_started = False  # primera escritura sobre archivos del usuario
    try:
        # Journal durable: primer paso del ciclo §13 (si falla, nada mutado).
        journals.begin(record)

        # ---------------------------------------------------------- BACKING_UP
        journals.advance(record, OperationPhase.BACKING_UP)
        try:
            backup = BackupStore(root).create(
                kind="operation",
                operation_id=operation_id,
                command=command,
                whole_source=True,
                source_root=source,
            )
        except BackupError as exc:
            return _fail(
                OperationPhase.BACKING_UP, exc.code, str(exc), exc.exit_code
                if hasattr(exc, "exit_code") else 9,
            )
        backup_id = backup.backup_id
        record.backup = {"backup_id": backup.backup_id, "path": str(backup.directory)}
        journals.save(record)
        logger.info(
            EV_BACKUP_CREATED, "backup operacional creado",
            phase=OperationPhase.BACKING_UP.value, backup_id=backup.backup_id,
        )

        # ----------------------------------------------------------- STAGING
        journals.advance(record, OperationPhase.STAGING)
        staging = root / ".gvba" / "staging" / operation_id
        current: dict[str, Path] = {}
        if source.is_dir():
            for f in source.rglob("*"):
                if f.is_file():
                    current[f.relative_to(root).as_posix()] = f
        target_paths = {e.path for e in target.files}
        deletions = sorted(p for p in current if p not in target_paths)
        commit_dir = store.commits_dir / target.commit_id
        entries: list[dict] = []
        try:
            for entry in target.files:
                original = root / entry.path
                before = hash_file(original) if original.exists() else None
                if before == entry.sha256:
                    continue  # idéntico: fuera del manifiesto (FR-V012)
                data = fs.win_long(commit_dir / entry.path).read_bytes()
                fs.atomic_write_bytes(staging / entry.path, data)
                entries.append(
                    {
                        "original_path": str(original),
                        "staging_path": str(staging / entry.path),
                        "hash_before": before,
                        "hash_after": entry.sha256,
                        "operation": "replace" if before is not None else "create",
                        "completed": False,
                        "backup_path": str(backup.directory),
                    }
                )
            for rel in deletions:
                original = root / rel
                entries.append(
                    {
                        "original_path": str(original),
                        "staging_path": None,
                        "hash_before": hash_file(original),
                        "hash_after": None,
                        "operation": "delete",
                        "completed": False,
                        "backup_path": str(backup.directory),
                    }
                )
        except OSError as exc:
            shutil_clean(staging)
            return _fail(
                OperationPhase.STAGING, E_STAGING_FAILED, str(exc), 9
            )
        record.manifest = entries
        journals.save(record)
        logger.info(
            EV_STAGING_COMPLETED, "árbol destino en staging",
            phase=OperationPhase.STAGING.value, files=len(entries),
        )

        # ----------------------------------------------------------- APPLYING
        # Verificación del staging (nada del usuario se ha tocado aún).
        journals.advance(record, OperationPhase.APPLYING)
        for entry in entries:
            if entry["staging_path"] is None:
                continue
            staged = Path(entry["staging_path"])
            if not staged.exists() or hash_file(staged) != entry["hash_after"]:
                shutil_clean(staging)
                return _fail(
                    OperationPhase.APPLYING, E_VERIFICATION_FAILED,
                    f"staging no coincide con el manifest para {staged.name}", 9,
                )

        # ----------------------------------------------------------- VERIFYING
        # Los originales no cambiaron desde la planificación (§19).
        journals.advance(record, OperationPhase.VERIFYING)
        for entry in entries:
            original = Path(entry["original_path"])
            current_hash = hash_file(original) if original.exists() else None
            if current_hash != entry["hash_before"]:
                shutil_clean(staging)
                return _fail(
                    OperationPhase.VERIFYING, E_EXTERNAL_CHANGE,
                    f"{original} cambió externamente durante la operación (§19)",
                    6,
                )

        # ----------------------------------------------------------- COMMITTING
        # Primera escritura sobre archivos del usuario: desde aquí un fallo
        # deja estado incierto → RECOVERY_REQUIRED (§13.3).
        journals.advance(record, OperationPhase.COMMITTING)
        writes_started = True
        logger.info(
            EV_COMMIT_STARTED, "reescritura del árbol iniciada",
            phase=OperationPhase.COMMITTING.value,
        )
        try:
            for entry in entries:
                original = Path(entry["original_path"])
                if entry["operation"] == "delete":
                    if original.exists():
                        fs.win_long(original).unlink()
                else:
                    data = fs.win_long(Path(entry["staging_path"])).read_bytes()
                    fs.atomic_write_bytes(original, data)
                    if hash_file(original) != entry["hash_after"]:
                        raise _Uncertain(
                            E_VERIFICATION_FAILED,
                            f"hash posterior distinto del esperado en {original}",
                        )
                entry["completed"] = True
            record.manifest = entries
            journals.save(record)

            new_tree = build_tree(root, source)
            if new_tree.tree_hash != target.tree_hash:
                raise _Uncertain(
                    E_VERIFICATION_FAILED,
                    "el árbol resultante no coincide con el tree_hash destino",
                )
        except _Uncertain as exc:
            return _fail(
                OperationPhase.COMMITTING, exc.code, exc.message, 10,
                recovery=True,
            )
        except OSError as exc:
            return _fail(
                OperationPhase.COMMITTING, E_STAGING_FAILED, str(exc), 10,
                recovery=True,
            )

        # ---------------------------------------------------- UPDATING_STATE
        journals.advance(record, OperationPhase.UPDATING_STATE)
        index = store.load_index()
        if new_head_branch is not None:
            if new_head_branch not in index.branches:
                return _fail(
                    OperationPhase.UPDATING_STATE, "E_BRANCH_NOT_FOUND",
                    f"la rama {new_head_branch} dejó de existir", 6,
                )
            index.head_branch = new_head_branch
        if new_branch_head is not None:
            index.branches[index.head_branch].head = new_branch_head
        index.branches[index.head_branch].updated_at_utc = fs.utc_now_iso()
        store.save_index(index)

        journals.complete(
            record,
            {
                "success": True,
                "backup_id": backup_id,
                "restored_files": len(entries),
                "target": target.commit_id,
            },
        )
        logger.info(
            EV_OPERATION_COMPLETED, f"{command} completado",
            phase=OperationPhase.COMPLETED.value, operation_id=operation_id,
        )
        # Retención de respaldos operacionales (§21.2); nunca toca versions/.
        try:
            bstore = BackupStore(root)
            protected = bstore.pending_recovery_backup_ids(journals.pending())
            bstore.apply_retention(
                config.backup.retain_operations, protected=protected
            )
        except Exception:
            pass
        shutil_clean(staging)
        return RestoreOutcome(
            success=True,
            exit_code=0,
            phase=OperationPhase.COMPLETED,
            operation_id=operation_id,
            backup_id=backup_id,
            restored_files=len(entries),
            sync_pending=sync_pending(root, config),
        )

    except BackupError as exc:
        return _fail(OperationPhase.BACKING_UP, E_BACKUP_FAILED, str(exc), 9)
    except VersionError as exc:
        return _fail(
            OperationPhase.ABORTED if not writes_started
            else OperationPhase.COMMITTING,
            exc.code, exc.message, exc.exit_code,
            recovery=writes_started,
        )
    except Exception as exc:  # errores → ABORTED salvo que ya se haya escrito
        return _fail(
            OperationPhase.ABORTED if not writes_started
            else OperationPhase.COMMITTING,
            "E_INTERNAL", f"error interno: {exc}", 1 if not writes_started else 10,
            recovery=writes_started,
        )


def shutil_clean(path: Path) -> None:
    import shutil

    shutil.rmtree(path, ignore_errors=True)
