"""Almacenamiento del versionado v1.1: ``backups/versions/`` (plan §3).

- Índice de refs con escritura atómica y patrón archivar+retirar+11 ante
  corrupción (patrón §11.3, FR-V011).
- Commits content-addressed con verificación de integridad al leer
  (FR-V015 / §6.10).
- Resolución de refs: rama → tag → prefijo de commit (§6.3).
- Cero imports de Office (NFR-V004).
"""

from __future__ import annotations

import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Any

from gvba.domain import codes
from gvba.domain.canonical import CANONICALIZATION_VERSION
from gvba.domain.versioning import (
    Index,
    Manifest,
    RefTarget,
    is_commit_prefix,
)
from gvba.infrastructure import fs

# Códigos finos del versionado (plan §5.3).
E_INDEX_CORRUPT = "E_INDEX_CORRUPT"
E_COMMIT_CORRUPT = "E_COMMIT_CORRUPT"
E_COMMIT_NOT_FOUND = "E_COMMIT_NOT_FOUND"
E_BRANCH_NOT_FOUND = "E_BRANCH_NOT_FOUND"
E_TAG_NOT_FOUND = "E_TAG_NOT_FOUND"
E_BRANCH_EXISTS = "E_BRANCH_EXISTS"
E_TAG_EXISTS = "E_TAG_EXISTS"
E_BRANCH_NOT_MERGED = "E_BRANCH_NOT_MERGED"
E_BRANCH_IS_HEAD = "E_BRANCH_IS_HEAD"
E_INVALID_REF_NAME = "E_INVALID_REF_NAME"
E_NO_COMMITS = "E_NO_COMMITS"
E_USAGE_AMBIGUOUS = "E_USAGE"


class VersionError(Exception):
    """Error de versionado con código fino y código de salida asociado."""

    def __init__(self, code: str, message: str, exit_code: int) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.exit_code = exit_code


class VersionStore:
    """``VersionStore`` (plan §3.4): commits + índice de refs."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.versions_dir = self.root / "backups" / "versions"
        self.commits_dir = self.versions_dir / "commits"
        self.index_path = self.versions_dir / "index.json"
        self.operations_dir = self.root / ".gvba" / "operations"
        self.staging_root = self.root / ".gvba" / "staging"

    # ------------------------------------------------------------------ índice
    def index_fingerprint(self) -> str | None:
        """Hash del índice actual (fingerprints de journal, TR-04)."""
        if not self.index_path.exists():
            return None
        return fs.hash_file(self.index_path)

    def load_index(self) -> Index:
        """Carga el índice; corrupto/incompatible → archiva + retira + 11."""
        if not self.index_path.exists():
            return Index.bootstrap(fs.utc_now_iso())
        try:
            data = fs.read_json(self.index_path)
        except fs.JsonCorrupt as exc:
            self._archive_index("corrupt", str(exc))
            raise VersionError(
                E_INDEX_CORRUPT,
                f"index.json ilegible: {exc}; copia archivada y original "
                f"retirado en {self.operations_dir}. Reconstruya las refs "
                "manualmente (docs/12-versionado.md §7).",
                11,
            ) from exc
        try:
            return Index.from_json(data)
        except ValueError as exc:
            reason = "corrupt" if "incompatible" not in str(exc) else "version"
            self._archive_index(reason, str(exc))
            code = (
                codes.E_SCHEMA_VERSION_MISMATCH
                if reason == "version"
                else E_INDEX_CORRUPT
            )
            raise VersionError(
                code,
                f"index.json inválido: {exc}; copia archivada y original "
                f"retirado en {self.operations_dir}.",
                11,
            ) from exc

    def save_index(self, index: Index) -> None:
        fs.atomic_write_json(self.index_path, index.to_json())

    def _archive_index(self, reason: str, detail: str) -> None:
        """Copia al archivo y RETIRA el original (patrón §11.3, §3.5.4)."""
        self.operations_dir.mkdir(parents=True, exist_ok=True)
        name = f"index-{reason}-{fs.utc_stamp()}_{uuid.uuid4().hex[:8]}.json"
        payload: dict[str, Any] = {
            "archived_at_utc": fs.utc_now_iso(),
            "reason": reason,
            "detail": detail,
        }
        try:
            payload["raw"] = fs.read_json(self.index_path)
        except fs.JsonCorrupt as exc:
            payload["error"] = str(exc)
        fs.atomic_write_json(self.operations_dir / name, payload)
        try:
            fs.win_long(self.index_path).unlink(missing_ok=True)
        except OSError:
            pass

    # ---------------------------------------------------------------- commits
    def write_commit(
        self,
        root: Path,
        manifest: Manifest,
        state_path: Path | None = None,
    ) -> str:
        """Escribe el snapshot en staging y lo renombra atómicamente (§6.4).

        Un fallo antes del renombrado deja solo un directorio de staging
        (inalcanzable como commit); nunca un commit a medias.
        """
        commit_id = manifest.commit_id
        staging = self.staging_root / f"commit-{commit_id}"
        target = self.commits_dir / commit_id
        if target.exists():
            # Idempotencia (NFR-V003): el mismo contenido ya está commiteado.
            shutil.rmtree(staging, ignore_errors=True)
            return commit_id
        shutil.rmtree(staging, ignore_errors=True)
        try:
            for entry in manifest.files:
                data = fs.win_long(root / entry.path).read_bytes()
                fs.atomic_write_bytes(staging / entry.path, data)
            fs.atomic_write_json(staging / "manifest.json", manifest.to_json())
            if state_path is not None and state_path.exists():
                fs.atomic_write_bytes(
                    staging / "state.json", fs.win_long(state_path).read_bytes()
                )
        except OSError as exc:
            shutil.rmtree(staging, ignore_errors=True)
            raise VersionError(
                "E_INTERNAL", f"no se pudo escribir el commit: {exc}", 1
            ) from exc

        # FR-V015: verificar el manifest escrito antes de publicarlo.
        written = Manifest.from_json(fs.read_json(staging / "manifest.json"))
        if not written.verify_id() or written.commit_id != commit_id:
            shutil.rmtree(staging, ignore_errors=True)
            raise VersionError(
                E_COMMIT_CORRUPT,
                "el manifest escrito no supera la verificación de integridad",
                11,
            )

        self.commits_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.replace(
                str(fs.win_long(staging)), str(fs.win_long(target))
            )
        except OSError as exc:
            shutil.rmtree(staging, ignore_errors=True)
            raise VersionError(
                "E_INTERNAL",
                f"no se pudo publicar el commit (renombrado): {exc}",
                1,
            ) from exc
        return commit_id

    def read_commit(self, commit_id: str) -> Manifest:
        """Lee y verifica la integridad de un commit (§6.10, FR-V015)."""
        if not commit_id or not re.fullmatch(r"[0-9a-f]{64}", commit_id):
            raise VersionError(
                E_COMMIT_NOT_FOUND, f"commit no encontrado: {commit_id!r}", 6
            )
        path = self.commits_dir / commit_id / "manifest.json"
        if not path.exists():
            raise VersionError(
                E_COMMIT_NOT_FOUND, f"commit no encontrado: {commit_id}", 6
            )
        try:
            data = fs.read_json(path)
        except fs.JsonCorrupt as exc:
            self._archive_commit_manifest(commit_id, str(exc))
            raise VersionError(
                E_COMMIT_CORRUPT,
                f"manifest ilegible del commit {commit_id[:12]}: {exc}",
                11,
            ) from exc
        try:
            manifest = Manifest.from_json(data)
        except ValueError as exc:
            self._archive_commit_manifest(commit_id, str(exc))
            raise VersionError(
                codes.E_SCHEMA_VERSION_MISMATCH
                if "incompatible" in str(exc)
                else E_COMMIT_CORRUPT,
                f"manifest inválido del commit {commit_id[:12]}: {exc}",
                11,
            ) from exc
        if manifest.commit_id != commit_id:
            raise VersionError(
                E_COMMIT_CORRUPT,
                f"commit_id del manifest ({manifest.commit_id[:12]}...) no "
                f"coincide con su directorio ({commit_id[:12]}...)",
                11,
            )
        if not manifest.verify_id():
            self._archive_commit_manifest(commit_id, "id no verificable")
            raise VersionError(
                E_COMMIT_CORRUPT,
                f"integridad del commit {commit_id[:12]} no verificable "
                "(commit_id ≠ sha256 del manifest)",
                11,
            )
        if manifest.canonicalization_version != CANONICALIZATION_VERSION:
            raise VersionError(
                codes.E_SCHEMA_VERSION_MISMATCH,
                f"commit {commit_id[:12]} usa canonicalization_version "
                f"{manifest.canonicalization_version} != {CANONICALIZATION_VERSION}; "
                "no se compara ni se restaura (§10.3)",
                11,
            )
        return manifest

    def _archive_commit_manifest(self, commit_id: str, detail: str) -> None:
        try:
            self.operations_dir.mkdir(parents=True, exist_ok=True)
            src = self.commits_dir / commit_id / "manifest.json"
            payload = {
                "archived_at_utc": fs.utc_now_iso(),
                "reason": "commit-corrupt",
                "commit_id": commit_id,
                "detail": detail,
                "raw": None,
            }
            try:
                payload["raw"] = fs.read_json(src)
            except fs.JsonCorrupt as exc:
                payload["error"] = str(exc)
            name = (
                f"commit-corrupt-{commit_id[:12]}-{fs.utc_stamp()}_"
                f"{uuid.uuid4().hex[:8]}.json"
            )
            fs.atomic_write_json(self.operations_dir / name, payload)
        except OSError:
            pass

    def commit_exists(self, commit_id: str) -> bool:
        return bool(commit_id) and (
            self.commits_dir / commit_id / "manifest.json"
        ).exists()

    # ------------------------------------------------------------------- refs
    def resolve_ref(self, entrada: str, index: Index) -> RefTarget:
        """Resolución §6.3: rama → tag → prefijo de commit."""
        if entrada in index.branches:
            return RefTarget("branch", entrada, index.branches[entrada].head)
        if entrada in index.tags:
            return RefTarget("tag", entrada, index.tags[entrada].commit)
        if is_commit_prefix(entrada):
            low = entrada.lower()
            matches = []
            if self.commits_dir.is_dir():
                matches = sorted(
                    p.name
                    for p in self.commits_dir.iterdir()
                    if p.is_dir() and p.name.startswith(low)
                )
            if not matches:
                raise VersionError(
                    E_COMMIT_NOT_FOUND,
                    f"no existe ningún commit con prefijo {entrada!r}",
                    6,
                )
            if len(matches) > 1:
                raise VersionError(
                    E_USAGE_AMBIGUOUS,
                    f"prefijo ambiguo {entrada!r}: coincide con "
                    + ", ".join(m[:12] for m in matches),
                    2,
                )
            self.read_commit(matches[0])  # verifica integridad (§6.10)
            return RefTarget("commit", entrada, matches[0])
        raise VersionError(
            E_BRANCH_NOT_FOUND,
            f"{entrada!r} no es una rama, un tag ni un commit válido",
            6,
        )

    def walk(self, start: str | None, limit: int) -> list[Manifest]:
        """Historial siguiendo ``parent`` (O(limit), TR-09)."""
        out: list[Manifest] = []
        actual = start
        while actual and len(out) < limit:
            manifest = self.read_commit(actual)
            out.append(manifest)
            actual = manifest.parent
        return out

    def is_merged(self, index: Index, branch_name: str) -> bool:
        """¿El tip de la rama es alcanzable desde el HEAD actual? (§6.5.1)."""
        target = index.branches[branch_name].head
        if target is None:
            return True  # sin commits: no hay nada que perder
        actual = index.head_commit
        seen: set[str] = set()
        while actual and actual not in seen:
            if actual == target:
                return True
            seen.add(actual)
            actual = self.read_commit(actual).parent
        return False
