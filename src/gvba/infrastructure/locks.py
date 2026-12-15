"""Locks de proyecto y de documento (§19).

- Lock exclusivo de proyecto: ``.gvba/locks/sync.lock``.
- Lock exclusivo de documento: ``%LOCALAPPDATA%\\GVBA\\locks\\document-<hash16>.lock``
  indexado por hash SHA-256 de la ruta absoluta normalizada (insensible a
  mayúsculas), para detectar dos proyectos que apunten al mismo documento.
- Orden de adquisición fijo y único: project lock → document lock.
- Mutaciones y ``--dry-run``: fail-fast (→ 12). Lecturas: espera ≤ 5 s (→ 12).
- Un lock no es stale solo porque el PID no exista: también se inspecciona el
  journal (§19).
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gvba.domain import codes
from gvba.infrastructure import fs

READ_LOCK_WAIT_SECONDS = 5.0
_POLL_INTERVAL = 0.1


class LockError(Exception):
    """Lock activo o no adquirible (→ exit 12)."""

    def __init__(self, message: str, *, holder: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = codes.E_LOCKED
        self.holder = holder or {}


class RecoveryPendingError(Exception):
    """Journal incompleto detectado antes de mutar (→ exit 10)."""

    def __init__(self, message: str, *, operation_id: str | None = None) -> None:
        super().__init__(message)
        self.code = codes.E_RECOVERY_PENDING
        self.operation_id = operation_id


@dataclass
class LockHolder:
    pid: int
    started_utc: str
    machine: str
    user: str
    command: str
    operation_id: str | None = None
    project_root: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "pid": self.pid,
            "started_utc": self.started_utc,
            "machine": self.machine,
            "user": self.user,
            "command": self.command,
            "operation_id": self.operation_id,
            "project_root": self.project_root,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "LockHolder":
        return cls(
            pid=int(data.get("pid", 0)),
            started_utc=data.get("started_utc", ""),
            machine=data.get("machine", ""),
            user=data.get("user", ""),
            command=data.get("command", ""),
            operation_id=data.get("operation_id"),
            project_root=data.get("project_root"),
        )


def document_lock_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "GVBA" / "locks"


def document_lock_path(document: Path) -> Path:
    """Lock de documento indexado por ``sha256(ruta absoluta normalizada)[:16]``."""
    normalized = str(fs.normalize(document)).replace("/", "\\").lower()
    digest = fs.sha256_hex(normalized.encode("utf-8"))[:16]
    return document_lock_dir() / f"document-{digest}.lock"


class _FileLock:
    """Lock basado en creación exclusiva de archivo (O_CREAT | O_EXCL)."""

    kind = "lock"

    def __init__(self, path: Path, holder: LockHolder) -> None:
        self.path = path
        self.holder = holder
        self._acquired = False
        self.reclaimed_stale = False

    # -- lectura -------------------------------------------------------------
    def _read_holder(self) -> LockHolder | None:
        try:
            data = fs.read_json(self.path)
            return LockHolder.from_json(data)
        except (fs.JsonCorrupt, OSError, ValueError, KeyError):
            # Lock ilegible: se trata como contendiente (no se destruye evidencia).
            return LockHolder(
                pid=-1, started_utc="", machine="", user="", command="unknown"
            )

    def _is_stale(self, holder: LockHolder) -> bool:
        """Stale solo si el PID no existe Y no hay journal sin terminar (§19).

        - Lock ilegible (PID desconocido): nunca se destruye; es evidencia.
        - PID vivo: contendiente.
        - Lock de otra máquina: no verificable → contendiente.
        - Mismo equipo con PID muerto: se inspecciona el journal dueño; solo
          se reclama si no hay journals sin terminar.
        """
        if holder.pid <= 0:
            return False  # ilegible/inválido → contendiente, no stale
        if fs.pid_alive(holder.pid):
            return False
        if holder.machine != fs.current_machine():
            return False  # no se puede verificar → contendiente
        if holder.project_root:
            from gvba.infrastructure.journal_store import JournalStore

            store = JournalStore(Path(holder.project_root))
            if store.has_pending():
                return False  # hay journal sin terminar → no es stale
        return True

    def _try_create(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self.holder.to_json(), ensure_ascii=False, indent=2)
        try:
            fd = os.open(
                str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644
            )
        except FileExistsError:
            return False
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        self._acquired = True
        return True

    # -- ciclo de vida -------------------------------------------------------
    def acquire(self, *, wait_seconds: float = 0.0) -> None:
        deadline = time.monotonic() + wait_seconds
        while True:
            if self._try_create():
                return
            holder = self._read_holder()
            if holder is not None and self._is_stale(holder):
                # Se conserva como evidencia renombrándolo (§13.3, invariante 8).
                try:
                    stale_name = self.path.with_suffix(
                        f".{self.path.suffix.lstrip('.')}.stale-{fs.utc_stamp()}"
                        if self.path.suffix
                        else f".stale-{fs.utc_stamp()}"
                    )
                    os.replace(str(self.path), str(stale_name))
                    self.reclaimed_stale = True
                except OSError:
                    pass
                continue
            if time.monotonic() >= deadline:
                raise LockError(
                    self._conflict_message(holder), holder=holder.to_json() if holder else None
                )
            time.sleep(_POLL_INTERVAL)

    def _conflict_message(self, holder: LockHolder | None) -> str:
        raise NotImplementedError

    def release(self) -> None:
        if not self._acquired:
            return
        try:
            current = self._read_holder()
            if current and current.operation_id == self.holder.operation_id:
                self.path.unlink(missing_ok=True)
        except OSError:
            pass
        self._acquired = False

    def __enter__(self) -> "_FileLock":
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()


class ProjectLock(_FileLock):
    kind = "project"

    def __init__(self, root: Path, holder: LockHolder) -> None:
        super().__init__(Path(root) / ".gvba" / "locks" / "sync.lock", holder)

    def _conflict_message(self, holder: LockHolder | None) -> str:
        if holder is None:
            return "el lock del proyecto está ocupado"
        if holder.pid <= 0:
            return (
                "el lock del proyecto existe pero es ilegible; es evidencia de "
                "otra operación — inspeccione .gvba/operations/ y "
                ".gvba/locks/ manualmente (§19)"
            )
        return (
            f"otra operación está activa en este proyecto (PID {holder.pid}, "
            f"comando {holder.command}, inicio {holder.started_utc})"
        )


class DocumentLock(_FileLock):
    kind = "document"

    def __init__(self, document: Path, holder: LockHolder) -> None:
        super().__init__(document_lock_path(document), holder)
        self.document = document

    def _conflict_message(self, holder: LockHolder | None) -> str:
        if holder and holder.project_root:
            return (
                f"el documento {self.document} está bloqueado por el proyecto "
                f"{holder.project_root} (PID {holder.pid})"
            )
        return f"el documento {self.document} está bloqueado por otra operación"


class LockManager:
    """Adquiere locks en el orden fijo project → document (§19)."""

    def __init__(
        self,
        root: Path,
        *,
        command: str,
        operation_id: str | None,
        document: Path | None,
        wait_seconds: float = 0.0,
    ) -> None:
        self.root = root
        self.document = document
        self.wait_seconds = wait_seconds
        holder = LockHolder(
            pid=fs.current_pid(),
            started_utc=fs.utc_now_iso(),
            machine=fs.current_machine(),
            user=fs.current_user(),
            command=command,
            operation_id=operation_id,
            project_root=str(root),
        )
        self.project_lock = ProjectLock(root, holder)
        self.document_lock = (
            DocumentLock(document, holder) if document is not None else None
        )
        self.reclaimed_stale = False

    def acquire(self) -> None:
        self.project_lock.acquire(wait_seconds=self.wait_seconds)
        self.reclaimed_stale = self.project_lock.reclaimed_stale
        if self.document_lock is not None:
            try:
                self.document_lock.acquire(wait_seconds=self.wait_seconds)
            except LockError:
                self.project_lock.release()
                raise
            self.reclaimed_stale = (
                self.reclaimed_stale or self.document_lock.reclaimed_stale
            )

    def release(self) -> None:
        if self.document_lock is not None:
            self.document_lock.release()
        self.project_lock.release()

    def __enter__(self) -> "LockManager":
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()
