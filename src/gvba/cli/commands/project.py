"""Comandos ``create-project`` (§22.3) y ``set-document`` (§22.4)."""

from __future__ import annotations

import argparse

from gvba.application.project_ops import (
    create_project,
    set_document,
)
from gvba.cli.commands.common import base_envelope, make_logger, resolve_root
from gvba.cli.output import Envelope
from gvba.domain import codes


def run_create_project(args: argparse.Namespace) -> Envelope:
    application = None
    if getattr(args, "type", None):
        from gvba.domain.components import Application

        application = Application(args.type)

    result = create_project(
        args.ruta,
        application=application,
        document=getattr(args, "document", None),
        version=getattr(args, "semver", None) or "0.0.1",
        description=getattr(args, "description", "") or "",
        force=bool(getattr(args, "force", False)),
    )

    envelope = Envelope(command="create-project")
    envelope.project = {"name": result.name, "root": str(result.root)}
    envelope.summary = {
        "project": {"name": result.name, "root": str(result.root)},
        "created_elements": result.created,
        "application": result.application.value,
        "document": result.document or None,
    }
    envelope.bootstrap = True
    envelope.success = True
    envelope.exit_code = 0
    return envelope


def run_set_document(args: argparse.Namespace) -> Envelope:
    root = resolve_root(args)
    config = None
    from gvba.application.config import load_config

    config = load_config(root)
    application = None
    if getattr(args, "type", None):
        from gvba.domain.components import Application

        application = Application(args.type)

    logger = make_logger(config, "set-document", args, root=root)
    try:
        result = set_document(
            root,
            args.ruta_documento,
            application=application,
            dry_run=bool(getattr(args, "dry_run", False)),
        )
    finally:
        logger.close()

    envelope = base_envelope("set-document", root, config)
    envelope.summary = {
        "document": str(result.document),
        "application": result.application.value,
        "archived_state": str(result.archived_state) if result.archived_state else None,
        "noop": result.noop,
    }
    if getattr(args, "dry_run", False):
        envelope.mode = "dry_run"
    if result.noop:
        envelope.warn(
            codes.W_NON_IDENTITY_CHANGE,
            "la ruta del documento no cambió; no-op (NFR-011)",
        )
    if result.archived_state:
        envelope.warn(
            codes.W_STATE_ARCHIVED,
            f"state.json anterior archivado en {result.archived_state} (§22.4)",
        )
    envelope.success = True
    envelope.exit_code = 0
    return envelope
