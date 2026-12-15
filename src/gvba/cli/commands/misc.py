"""Comandos ``backup`` (§22.9) y ``recover`` (§22.10)."""

from __future__ import annotations

import argparse
import sys

from gvba.application.recovery import diagnose, resolve_recovery
from gvba.cli.commands.common import (
    base_envelope,
    load_project,
    make_logger,
    resolve_root,
)
from gvba.cli.output import Envelope
from gvba.domain import codes
from gvba.infrastructure.backups import BackupError, BackupStore
from gvba.infrastructure.journal_store import JournalStore
from gvba.infrastructure.locks import LockError, LockManager


# ---------------------------------------------------------------------------
# backup (§22.9): operación a nivel de archivo, no requiere Office (§8.5)
# ---------------------------------------------------------------------------

def run_backup(args: argparse.Namespace) -> Envelope:
    root, config = load_project(args)
    envelope = base_envelope("backup", root, config)

    document, missing_vars = config.resolve_document()
    if missing_vars:
        envelope.error(
            codes.E_ENV_UNDEFINED,
            "variable(s) de entorno sin resolver: " + ", ".join(missing_vars),
        )
        envelope.exit_code = 4
        envelope.success = False
        return envelope
    if document is None:
        envelope.error(
            codes.E_DOCUMENT_MISSING,
            "sin documento asociado; use `gvba set-document <ruta>`",
        )
        envelope.exit_code = 4
        envelope.success = False
        return envelope
    if not document.exists():
        envelope.error(
            codes.E_DOCUMENT_MISSING, f"el documento {document} no existe"
        )
        envelope.exit_code = 4
        envelope.success = False
        return envelope

    logger = make_logger(config, "backup", args, root=root)
    manager = None
    try:
        # Mutación (§19): fail-fast → 12; RECOVERY_CHECK → 10.
        manager = LockManager(
            root,
            command="backup",
            operation_id=None,
            document=document,
            wait_seconds=0.0,
        )
        try:
            manager.acquire()
        except LockError as exc:
            envelope.error(codes.E_LOCKED, str(exc))
            envelope.exit_code = 12
            envelope.success = False
            return envelope

        pending = JournalStore(root).pending()
        if pending:
            journal = pending[0]
            envelope.error(
                codes.E_RECOVERY_PENDING,
                f"journal incompleto {journal.operation_id} en fase "
                f"{journal.phase.value}; ejecute `gvba recover`",
            )
            envelope.exit_code = 10
            envelope.success = False
            return envelope

        store = BackupStore(root)
        backup = store.create(
            kind="manual",
            operation_id=None,
            command="backup",
            document=document,
            whole_source=True,
            source_root=config.source,
        )
        envelope.summary = {
            "backup_id": backup.backup_id,
            "path": str(backup.directory),
            "entries": len(backup.entries),
            "bytes": backup.total_bytes,
        }
        envelope.items = [
            {"path": e.path, "role": e.role, "sha256": e.sha256}
            for e in backup.entries
        ]
        envelope.success = True
        envelope.exit_code = 0
        return envelope
    except BackupError as exc:
        # §8.5: copia bloqueada → 7; fallo de E/S → 9.
        exit_code = 7 if exc.code == codes.E_DOCUMENT_LOCKED else 9
        envelope.error(exc.code, str(exc))
        envelope.exit_code = exit_code
        envelope.success = False
        return envelope
    finally:
        logger.close()
        if manager is not None:
            manager.release()


# ---------------------------------------------------------------------------
# recover (§22.10)
# ---------------------------------------------------------------------------

def run_recover(args: argparse.Namespace) -> Envelope:
    root = resolve_root(args)
    from gvba.application.config import load_config

    config = load_config(root)
    envelope = base_envelope("recover", root, config)
    logger = make_logger(config, "recover", args, root=root)

    manager = None
    try:
        # Adquiere el lock del proyecto (§22.10): fail-fast → 12.
        manager = LockManager(
            root,
            command="recover",
            operation_id=None,
            document=None,
            wait_seconds=0.0,
        )
        try:
            manager.acquire()
        except LockError as exc:
            envelope.error(codes.E_LOCKED, str(exc))
            envelope.exit_code = 12
            envelope.success = False
            return envelope

        resolve_target = getattr(args, "resolve", None)
        if resolve_target:
            interactive = sys.stdin.isatty() and not getattr(args, "json", False)

            def confirm(message: str) -> bool:
                if not interactive:
                    return False
                try:
                    answer = input(f"{message} [s/N] ").strip().lower()
                except (EOFError, OSError):
                    return False
                return answer in ("s", "si", "sí", "y", "yes")

            # --resolve completed requiere releer Office para reconciliar el
            # state.json (§18.3, paso 5); rolled-back/aborted no lo necesitan.
            adapter = None
            if resolve_target == "completed":
                from gvba.infrastructure.office import get_adapter

                adapter = get_adapter(config.application)
            diagnosis = resolve_recovery(
                root,
                resolve_target,
                yes=bool(getattr(args, "yes", False)),
                interactive=interactive,
                confirm=confirm,
                adapter=adapter,
            )
        else:
            diagnosis = diagnose(root, adapter=None)

        envelope.summary = {
            "classification": diagnosis.classification,
            "phase": diagnosis.phase,
            "operation_id": diagnosis.operation_id,
            "command": diagnosis.command,
            "resolved": diagnosis.resolved,
            "message": diagnosis.message,
        }
        envelope.items = [item.to_json() for item in diagnosis.items]
        envelope.exit_code = diagnosis.exit_code
        envelope.success = diagnosis.success
        if diagnosis.error_code:
            envelope.error(diagnosis.error_code, diagnosis.message)
        elif diagnosis.classification == "ambiguous":
            envelope.error(codes.E_AMBIGUOUS_RECOVERY, diagnosis.message)
        return envelope
    finally:
        logger.close()
        if manager is not None:
            manager.release()
