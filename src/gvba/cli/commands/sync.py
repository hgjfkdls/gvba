"""Comandos ``push`` (§22.8) y ``pull`` (§22.8)."""

from __future__ import annotations

import argparse
import sys

from gvba.application.sync_ops import SyncOptions, run_sync
from gvba.cli.commands.common import base_envelope, load_project, make_logger
from gvba.cli.output import Envelope
from gvba.domain.states import Direction
from gvba.infrastructure.office import get_adapter


def _make_confirm(args: argparse.Namespace):
    """Confirmación interactiva; ``--yes`` responde afirmativamente (§12.6)."""
    if getattr(args, "yes", False):
        return lambda _message: True

    def confirm(message: str) -> bool:
        if not sys.stdin.isatty() or getattr(args, "json", False):
            return False
        try:
            answer = input(f"{message} [s/N] ").strip().lower()
        except (EOFError, OSError):
            return False
        return answer in ("s", "si", "sí", "y", "yes")

    return confirm


def _run_sync_command(args: argparse.Namespace, direction: Direction) -> Envelope:
    root, config = load_project(args)
    envelope = base_envelope(direction.value, root, config)

    dry_run = bool(getattr(args, "dry_run", False))
    envelope.mode = "dry_run" if dry_run else "full"

    logger = make_logger(config, direction.value, args, root=root)
    adapter = get_adapter(config.application)
    options = SyncOptions(
        dry_run=dry_run,
        yes=bool(getattr(args, "yes", False)),
        allow_signature_loss=bool(getattr(args, "allow_signature_loss", False)),
        interactive=sys.stdin.isatty() and not getattr(args, "json", False),
    )
    try:
        result = run_sync(
            root,
            config,
            direction,
            adapter,
            options=options,
            logger=logger,
            confirm=_make_confirm(args),
        )
    finally:
        try:
            adapter.close()
        except Exception:
            pass
        logger.close()

    # -- envelope (§23.3: contrato push/pull) -------------------------------
    envelope.success = result.success
    envelope.exit_code = result.exit_code
    envelope.operation_id = result.operation_id
    envelope.bootstrap = result.bootstrap
    envelope.mode = "dry_run" if result.dry_run else "full"
    if result.plan is not None:
        envelope.items = result.plan.items_json()
        summary = result.plan.summary()
        summary["phase"] = result.phase.value
        if result.backup_id:
            summary["backup_id"] = result.backup_id
        if not result.success and result.error_code:
            summary["error_code"] = result.error_code
        envelope.summary = summary
    else:
        envelope.summary = {
            "phase": result.phase.value,
            "error_code": result.error_code,
        }
    if result.error_code:
        envelope.error(result.error_code, result.error_message or "")
    envelope.extend_warnings(result.diagnostics)
    return envelope


def run_push(args: argparse.Namespace) -> Envelope:
    return _run_sync_command(args, Direction.PUSH)


def run_pull(args: argparse.Namespace) -> Envelope:
    return _run_sync_command(args, Direction.PULL)
