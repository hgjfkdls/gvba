"""Pruebas de locks y concurrencia (§19)."""

from __future__ import annotations

from pathlib import Path

import pytest

from gvba.infrastructure import fs
from gvba.infrastructure.locks import (
    DocumentLock,
    LockError,
    LockHolder,
    LockManager,
    ProjectLock,
    document_lock_path,
)


def _holder(**kwargs) -> LockHolder:
    defaults = dict(
        pid=99999999,
        started_utc="2026-12-09T18:00:00Z",
        machine="otra-maquina",
        user="otro",
        command="push",
    )
    defaults.update(kwargs)
    return LockHolder(**defaults)


def test_project_lock_exclusivo(project: Path):
    """§19: lock exclusivo por proyecto; contendiente → LockError (12)."""
    first = ProjectLock(project, _holder(operation_id="op-1"))
    first.acquire()
    try:
        second = ProjectLock(project, _holder(operation_id="op-2"))
        with pytest.raises(LockError):
            second.acquire(wait_seconds=0.0)
        # El error indica al contendiente (PID/comando/inicio).
        holder = second._read_holder()
        assert holder is not None and holder.operation_id == "op-1"
    finally:
        first.release()

    # Liberado: vuelve a ser adquirible.
    third = ProjectLock(project, _holder())
    third.acquire()
    third.release()


def test_lock_stale_se_reclama_con_evidencia(project: Path):
    """§19/§13.3.8: PID muerto sin journal pendiente → stale; se conserva evidencia."""
    lock = ProjectLock(project, _holder(machine=fs.current_machine()))
    lock.acquire()
    # Simulo proceso muerto editando el PID del lock en disco.
    import json

    data = json.loads(lock.path.read_text(encoding="utf-8"))
    data["pid"] = 99999999
    lock.path.write_text(json.dumps(data), encoding="utf-8")

    fresh = ProjectLock(project, _holder())
    fresh.acquire(wait_seconds=0.0)
    try:
        assert fresh.reclaimed_stale is True
        # Evidencia renombrada, no destruida (§13.3, invariante 8).
        stale_files = list(lock.path.parent.glob("*.stale-*"))
        assert stale_files, "el lock stale debe conservarse como evidencia"
    finally:
        fresh.release()


def test_document_lock_indexado_por_hash_insensible_a_caso(tmp_path: Path):
    """§19: hash SHA-256 de la ruta normalizada, insensible a mayúsculas."""
    a = tmp_path / "Doc.xlsm"
    b = tmp_path / "doc.XLSM"
    assert document_lock_path(a) == document_lock_path(b)
    assert document_lock_path(a).name.startswith("document-")
    assert document_lock_path(a).suffix == ".lock"
    # Distinta ruta → distinto lock.
    c = tmp_path / "otro" / "Doc.xlsm"
    assert document_lock_path(a) != document_lock_path(c)


def test_document_lock_detecta_otro_proyecto(tmp_path: Path, project: Path):
    """§19: si lo retiene otro proyecto → 12 indicando la ruta que lo usa."""
    doc = tmp_path / "Compartido.xlsm"
    doc.write_bytes(b"x")
    lock = DocumentLock(doc, _holder(project_root=str(project)))
    lock.acquire()
    try:
        other = DocumentLock(doc, _holder(project_root=str(tmp_path / "Otro")))
        with pytest.raises(LockError) as exc:
            other.acquire(wait_seconds=0.0)
        assert str(project) in str(exc.value)
    finally:
        lock.release()


def test_orden_adquisicion_project_luego_document(tmp_path: Path, project: Path):
    """§19: orden fijo y único project lock → document lock."""
    doc = tmp_path / "Doc.xlsm"
    doc.write_bytes(b"x")
    manager = LockManager(
        project,
        command="push",
        operation_id="op-1",
        document=doc,
        wait_seconds=0.0,
    )
    manager.acquire()
    try:
        assert (project / ".gvba/locks/sync.lock").exists()
        assert document_lock_path(doc).exists()
    finally:
        manager.release()
    assert not (project / ".gvba/locks/sync.lock").exists()
    assert not document_lock_path(doc).exists()


def test_lock_ilegible_se_trata_como_contendiente(project: Path):
    """§19: un lock ilegible no se destruye (es evidencia de otra operación)."""
    lock_path = project / ".gvba" / "locks" / "sync.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.write_text("esto no es json", encoding="utf-8")

    lock = ProjectLock(project, _holder())
    with pytest.raises(LockError):
        lock.acquire(wait_seconds=0.0)
    assert lock_path.exists()  # intacto
