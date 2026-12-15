"""Utilidades compartidas por los comandos (§22)."""

from __future__ import annotations

import argparse
from pathlib import Path

from gvba.application.config import Config, load_config
from gvba.application.paths import find_project_root
from gvba.cli.output import Envelope
from gvba.domain.components import Application
from gvba.infrastructure.journal_store import JournalStore
from gvba.infrastructure.locks import LockManager
from gvba.infrastructure.logging_ import RunLogger

#: Espera de lock para comandos de lectura (§19): ≤ 5 s → 12.
READ_LOCK_WAIT_SECONDS = 5.0


def resolve_root(args: argparse.Namespace) -> Path:
    return find_project_root(getattr(args, "project", None))


def load_project(args: argparse.Namespace) -> tuple[Path, Config]:
    root = resolve_root(args)
    config = load_config(root)
    return root, config


def make_logger(
    config: Config | None, command: str, args: argparse.Namespace,
    *, operation_id: str | None = None, root: Path | None = None,
) -> RunLogger:
    logs_dir = config.logs if config is not None else None
    return RunLogger(
        logs_dir,
        command,
        operation_id,
        project_root=root or (config.root if config else None),
        verbose=bool(getattr(args, "verbose", False)),
    )


def base_envelope(command: str, root: Path, config: Config) -> Envelope:
    envelope = Envelope(command=command)
    document, missing = config.resolve_document()
    envelope.project = {
        "name": config.name,
        "root": str(root),
        "document": str(document) if (document and not missing) else None,
    }
    return envelope


def acquire_lock(
    root: Path,
    config: Config,
    command: str,
    args: argparse.Namespace,
    *,
    operation_id: str | None,
    read: bool,
) -> LockManager:
    """Adquiere locks según la naturaleza del comando (§19).

    - Lecturas (``status``/``diff``/``validate``): espera ≤ 5 s → 12.
    - Mutaciones y ``--dry-run``: fail-fast → 12.
    """
    document, missing = config.resolve_document()
    manager = LockManager(
        root,
        command=command,
        operation_id=operation_id,
        document=document if not missing else None,
        wait_seconds=READ_LOCK_WAIT_SECONDS if read else 0.0,
    )
    manager.acquire()
    return manager


def pending_recovery_note(root: Path) -> dict | None:
    """Sección ``recovery`` para el envelope (§22.6)."""
    pending = JournalStore(root).pending()
    if not pending:
        return None
    journal = pending[0]
    return {
        "operation_id": journal.operation_id,
        "phase": journal.phase.value,
        "command": journal.command,
        "started_at_utc": journal.started_at_utc,
        "pending_count": len(pending),
    }


def parse_application(value: str | None) -> Application | None:
    if value is None:
        return None
    return Application(value)
