"""Fixtures compartidas de la suite GVBA (§26).

Las pruebas de dominio/aplicación no requieren Office ni pywin32 (NFR-007):
se usa el adaptador fake en memoria.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from gvba.application.config import Config, load_config
from gvba.application.project_ops import create_project
from gvba.application.sync_ops import SyncOptions, run_sync
from gvba.domain.components import (
    Application,
    ComponentIdentity,
    ComponentKind,
    OfficeComponent,
)
from gvba.domain.states import Direction
from gvba.infrastructure.logging_ import RunLogger
from gvba.infrastructure.office.fake import FakeOfficeAdapter

DOC_NAME = "Reportes.xlsm"
DOC_BYTES = b"PK\x03\x04-dummy-workbook-content-"


def run_cli(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    """Ejecuta la CLI como proceso externo (``python -m gvba``)."""
    return subprocess.run(
        [sys.executable, "-m", "gvba", *args],
        capture_output=True,
        cwd=str(cwd) if cwd else None,
        env=dict(os.environ),
        timeout=120,
    )


@pytest.fixture
def document(tmp_path: Path) -> Path:
    doc = tmp_path / DOC_NAME
    doc.write_bytes(DOC_BYTES)
    return doc


@pytest.fixture
def project(tmp_path: Path, document: Path) -> Path:
    result = create_project(
        str(tmp_path / "Proyecto1"),
        application=Application.EXCEL,
        document=str(document),
    )
    return result.root


@pytest.fixture
def config(project: Path) -> Config:
    return load_config(project)


@pytest.fixture
def fake(document: Path) -> FakeOfficeAdapter:
    adapter = FakeOfficeAdapter()
    adapter.register_document(document)
    return adapter


@pytest.fixture
def logger() -> RunLogger:
    return RunLogger(None, "test")


def make_office_component(
    kind: ComponentKind,
    name: str,
    text: str,
    *,
    application: Application = Application.EXCEL,
    frx_bytes: bytes | None = None,
) -> OfficeComponent:
    identity = ComponentIdentity(
        application=application,
        kind=kind,
        internal_name=name,
        office_object_id=name if kind is ComponentKind.DOCUMENT_MODULE else None,
    )
    return OfficeComponent(identity=identity, text=text, frx_bytes=frx_bytes)


def run_op(
    project: Path,
    config: Config,
    adapter,
    direction: Direction,
    *,
    yes: bool = True,
    dry_run: bool = False,
    allow_signature_loss: bool = False,
    confirm_result: bool = False,
):
    """Ejecuta una mutación con opciones de prueba."""
    options = SyncOptions(
        dry_run=dry_run,
        yes=yes,
        allow_signature_loss=allow_signature_loss,
        interactive=False,
    )
    logger = RunLogger(None, direction.value)
    return run_sync(
        project,
        config,
        direction,
        adapter,
        options=options,
        logger=logger,
        confirm=lambda _message: confirm_result,
    )


def rewrite_config(project: Path, **overrides) -> Config:
    """Actualiza campos de ``config.gvba.json`` para escenarios de prueba."""
    import json

    path = project / "config.gvba.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    for dotted, value in overrides.items():
        parts = dotted.split(".")
        target = data
        for part in parts[:-1]:
            target = target.setdefault(part, {})
        target[parts[-1]] = value
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return load_config(project)
