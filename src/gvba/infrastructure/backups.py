"""Backups operacionales y manuales con manifiesto versionado (§21).

Estructura (§21.2)::

    backups/operations/
    └── 20261209T180000Z_<operation_id>/
        ├── manifest.json
        ├── document/Reportes.xlsm
        └── source/...

La retención no elimina el último backup válido ni backups vinculados a una
recuperación pendiente (§21.2).
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from gvba import __version__
from gvba.domain import codes
from gvba.infrastructure import fs

MANIFEST_SCHEMA_VERSION = "1.0"


class BackupError(Exception):
    """Fallo al crear un backup obligatorio (→ exit 9)."""

    def __init__(self, message: str, *, code: str = codes.E_BACKUP_FAILED) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class BackupEntry:
    path: str  # relativo al directorio del backup, con /
    role: str  # document | source
    sha256: str
    size: int

    def to_json(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "role": self.role,
            "sha256": self.sha256,
            "size": self.size,
        }


@dataclass
class BackupResult:
    backup_id: str
    directory: Path
    entries: list[BackupEntry] = field(default_factory=list)
    total_bytes: int = 0
    manifest_path: Path | None = None

    @property
    def path(self) -> Path:
        return self.directory


class BackupStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.dir = self.root / "backups" / "operations"

    # -- creación ------------------------------------------------------------
    def create(
        self,
        *,
        kind: str,  # operation | manual
        operation_id: str | None,
        command: str,
        document: Path | None = None,
        source_files: list[Path] | None = None,
        source_root: Path | None = None,
        whole_source: bool = False,
    ) -> BackupResult:
        """Copia verificable del documento y/o del árbol fuente afectado."""
        stamp = fs.utc_stamp()
        op = operation_id or "manual"
        backup_id = f"{stamp}_{op}"
        directory = self.dir / backup_id
        try:
            directory.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            directory = self.dir / f"{stamp}_{op}_{fs.sha256_hex(str(directory).encode())[:6]}"
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise BackupError(f"no se pudo crear el directorio de backup: {exc}") from exc

        result = BackupResult(backup_id=backup_id, directory=directory)

        if document is not None:
            if not document.exists():
                raise BackupError(
                    f"el documento {document} no existe para respaldar",
                    code=codes.E_DOCUMENT_MISSING,
                )
            try:
                data = fs.win_long(document).read_bytes()
            except OSError as exc:
                # Copia bloqueada por el sistema de archivos → 7 (§8.5, §22.9).
                raise BackupError(
                    f"documento bloqueado o inaccesible para backup: {exc}",
                    code=codes.E_DOCUMENT_LOCKED,
                ) from exc
            rel = f"document/{document.name}"
            target = directory / rel
            try:
                fs.atomic_write_bytes(target, data)
            except OSError as exc:
                raise BackupError(f"fallo de E/S al respaldar el documento: {exc}") from exc
            result.entries.append(
                BackupEntry(
                    path=rel,
                    role="document",
                    sha256=fs.hash_bytes(data),
                    size=len(data),
                )
            )

        if whole_source and source_root is not None:
            for p in sorted(source_root.rglob("*")):
                if p.is_file():
                    rel = "source/" + p.relative_to(source_root).as_posix()
                    self._copy_into(p, directory / rel, rel, result)
        elif source_files:
            for p in source_files:
                if p is None or not Path(p).exists():
                    continue
                p = Path(p)
                if source_root is not None:
                    try:
                        rel = "source/" + p.relative_to(source_root).as_posix()
                    except ValueError:
                        rel = "source/" + p.name
                else:
                    rel = "source/" + p.name
                self._copy_into(p, directory / rel, rel, result)

        # Verificación por rehash (§21.2: manifest.verification.method=rehash).
        ok = True
        for entry in result.entries:
            target = directory / entry.path
            try:
                if fs.hash_file(target) != entry.sha256:
                    ok = False
            except OSError:
                ok = False
        if not ok:
            raise BackupError("verificación de backup fallida (rehash)")

        manifest = {
            "manifest_schema_version": MANIFEST_SCHEMA_VERSION,
            "backup_kind": kind,
            "created_at_utc": fs.utc_now_iso(),
            "tool_version": __version__,
            "operation_id": operation_id,
            "command": command,
            "entries": [e.to_json() for e in result.entries],
            "verification": {"method": "rehash", "ok": True},
        }
        manifest_path = directory / "manifest.json"
        try:
            fs.atomic_write_json(manifest_path, manifest)
        except OSError as exc:
            raise BackupError(f"fallo de E/S al escribir el manifiesto: {exc}") from exc
        result.manifest_path = manifest_path
        result.total_bytes = sum(e.size for e in result.entries)
        return result

    def _copy_into(
        self, src: Path, dst: Path, rel: str, result: BackupResult
    ) -> None:
        try:
            data = fs.win_long(src).read_bytes()
        except OSError as exc:
            raise BackupError(f"no se pudo leer {src}: {exc}") from exc
        fs.atomic_write_bytes(dst, data)
        result.entries.append(
            BackupEntry(path=rel, role="source", sha256=fs.hash_bytes(data), size=len(data))
        )

    # -- retención -----------------------------------------------------------
    def list_backups(self) -> list[Path]:
        if not self.dir.exists():
            return []
        return sorted(
            (p for p in self.dir.iterdir() if p.is_dir()),
            key=lambda p: p.name,
        )

    def apply_retention(self, retain_operations: int, *, protected: set[str] | None = None) -> list[Path]:
        """Elimina backups antiguos tras una operación exitosa (§8.2, §21.2).

        Nunca elimina el último backup válido ni backups vinculados a una
        recuperación pendiente (``protected``: ids de backup de journals no
        terminales).
        """
        protected = protected or set()
        removed: list[Path] = []
        backups = self.list_backups()
        if retain_operations < 1 or len(backups) <= retain_operations:
            return removed
        # Se conservan los N más recientes + cualquier backup protegido.
        keep_newest = set(backups[-retain_operations:])
        for backup in backups:
            if backup in keep_newest or backup.name in protected:
                continue
            if not self._has_manifest(backup):
                continue  # nunca se elimina un backup sin manifiesto (no válido)
            try:
                shutil.rmtree(backup)
                removed.append(backup)
            except OSError:
                continue
        return removed

    @staticmethod
    def _has_manifest(backup: Path) -> bool:
        manifest = backup / "manifest.json"
        if not manifest.exists():
            return False
        try:
            data = fs.read_json(manifest)
            return data.get("manifest_schema_version") == MANIFEST_SCHEMA_VERSION
        except fs.JsonCorrupt:
            return False

    def pending_recovery_backup_ids(self, journals_pending: list[Any]) -> set[str]:
        """Ids de backup asociados a journals sin terminar (no se eliminan)."""
        ids: set[str] = set()
        for record in journals_pending:
            backup = getattr(record, "backup", None)
            if isinstance(backup, dict) and backup.get("backup_id"):
                ids.add(str(backup["backup_id"]))
        return ids
