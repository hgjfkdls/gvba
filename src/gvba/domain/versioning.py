"""Modelo de dominio del versionado v1.1: árboles, manifests, índice y refs.

Content-addressed (plan §1.2): el ``commit_id`` se deriva del contenido del
manifest, de modo que cualquier corrupción se detecta al leer (FR-V015).
Los nombres de ref son claves JSON, jamás rutas del sistema de archivos
(FR-V016 / TR-10). Cero dependencias de Office (NFR-V004).
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from gvba import __version__
from gvba.domain.canonical import (
    CANONICALIZATION_VERSION,
    hash_bytes,
    hash_file,
    hash_text,
)

MANIFEST_SCHEMA_VERSION = "1.0"
INDEX_SCHEMA_VERSION = "1.0"
DEFAULT_BRANCH = "main"

#: Extensiones textuales: se hashean con la canonicalización §10 (BOM, CRLF
#: y salto de línea final no cuentan como cambios, FR-V006).
_TEXTUAL_EXTENSIONS = {".bas", ".cls", ".frm"}

#: Rama: charset seguro, sin prefijos peligrosos. Nunca se usa como ruta.
_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$")

#: SemVer con prefijo ``v`` opcional (misma regla que project.version, §8.2).
_SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$"
)

_HEX_RE = re.compile(r"^[0-9a-fA-F]{4,64}$")


class InvalidRefName(ValueError):
    """Nombre de rama/tag inválido → exit 2 (E_INVALID_REF_NAME)."""


def json_canonical(obj: Any) -> bytes:
    """Serialización canónica para hashing (clave-ordenada, compacta)."""
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


# ---------------------------------------------------------------------------
# Validación de nombres de ref (FR-V016, TR-10)
# ---------------------------------------------------------------------------

def validate_branch_name(name: str) -> None:
    if not name or not _BRANCH_RE.match(name):
        raise InvalidRefName(
            f"nombre de rama inválido: {name!r} (use letras, dígitos, '.', "
            "'_', '-' o '/', sin empezar por '-' ni terminar en '/' o '.')"
        )
    if ".." in name or "//" in name:
        raise InvalidRefName(f"nombre de rama inválido: {name!r} ('..' y '//' no permitidos)")
    if name.endswith("/") or name.endswith("."):
        raise InvalidRefName(f"nombre de rama inválido: {name!r}")


def validate_tag_name(name: str) -> None:
    core = name[1:] if name.startswith("v") else name
    if not core or not _SEMVER_RE.match(core):
        raise InvalidRefName(
            f"tag inválido: {name!r} (debe ser SemVer MAJOR.MINOR.PATCH con "
            "prefijo 'v' opcional, p. ej. v1.2.0)"
        )


def is_commit_prefix(text: str) -> bool:
    return bool(text) and bool(_HEX_RE.match(text))


# ---------------------------------------------------------------------------
# Árbol (FR-V001/FR-V006)
# ---------------------------------------------------------------------------

@dataclass
class TreeEntry:
    path: str          # relativo a la raíz del proyecto, p. ej. "src/modules/a.bas"
    size: int
    sha256: str        # bytes crudos (para restauración verificada)
    canonical_hash: str  # canónico §10 (para suciedad/no-op)

    def to_json(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "size": self.size,
            "sha256": self.sha256,
            "canonical_hash": self.canonical_hash,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "TreeEntry":
        return cls(
            path=data["path"],
            size=int(data["size"]),
            sha256=data["sha256"],
            canonical_hash=data.get("canonical_hash", data["sha256"]),
        )


@dataclass
class Tree:
    entries: list[TreeEntry] = field(default_factory=list)
    tree_hash: str = ""

    @property
    def by_path(self) -> dict[str, TreeEntry]:
        return {e.path: e for e in self.entries}

    @property
    def total_bytes(self) -> int:
        return sum(e.size for e in self.entries)


def canonical_file_hash(path: Path, data: bytes) -> str:
    """Hash canónico de un archivo: textual §10, binario por bytes (§6.1)."""
    if path.suffix.lower() in _TEXTUAL_EXTENSIONS:
        try:
            return hash_text(data.decode("utf-8-sig"))
        except UnicodeDecodeError:
            return hash_bytes(data)
    return hash_bytes(data)


def compute_tree_hash(entries: list[TreeEntry]) -> str:
    payload = [
        {"path": e.path, "canonical": e.canonical_hash} for e in sorted(entries, key=lambda e: e.path)
    ]
    return "sha256:" + hashlib.sha256(json_canonical(payload)).hexdigest()


def build_tree(root: Path, source_dir: Path) -> Tree:
    """Construye el árbol canónico de ``source_dir`` (rutas relativas a raíz)."""
    entries: list[TreeEntry] = []
    if source_dir.is_dir():
        for file_path in sorted(source_dir.rglob("*")):
            if not file_path.is_file():
                continue
            data = file_path.read_bytes()
            rel = file_path.relative_to(root).as_posix()
            entries.append(
                TreeEntry(
                    path=rel,
                    size=len(data),
                    sha256=hash_file(file_path),
                    canonical_hash=canonical_file_hash(file_path, data),
                )
            )
    entries.sort(key=lambda e: e.path)
    return Tree(entries=entries, tree_hash=compute_tree_hash(entries))


# ---------------------------------------------------------------------------
# Manifest del commit (plan §3.2)
# ---------------------------------------------------------------------------

@dataclass
class Manifest:
    message: str
    parent: str | None
    branch_at_commit: str
    created_at_utc: str
    tree_hash: str
    files: list[TreeEntry]
    sync: dict[str, Any] = field(default_factory=dict)
    state_reference: dict[str, Any] = field(default_factory=dict)
    commit_id: str = ""
    manifest_schema_version: str = MANIFEST_SCHEMA_VERSION
    canonicalization_version: str = CANONICALIZATION_VERSION
    tool_version: str = __version__

    @property
    def files_count(self) -> int:
        return len(self.files)

    @property
    def total_bytes(self) -> int:
        return sum(f.size for f in self.files)

    def to_json(self) -> dict[str, Any]:
        return {
            "manifest_schema_version": self.manifest_schema_version,
            "commit_id": self.commit_id,
            "parent": self.parent,
            "message": self.message,
            "created_at_utc": self.created_at_utc,
            "branch_at_commit": self.branch_at_commit,
            "tree_hash": self.tree_hash,
            "canonicalization_version": self.canonicalization_version,
            "tool_version": self.tool_version,
            "sync": self.sync,
            "state_reference": self.state_reference,
            "files": [f.to_json() for f in self.files],
            "files_count": self.files_count,
            "total_bytes": self.total_bytes,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "Manifest":
        if not isinstance(data, dict):
            raise ValueError("manifest no es un objeto JSON")
        if data.get("manifest_schema_version") != MANIFEST_SCHEMA_VERSION:
            raise ValueError(
                f"manifest_schema_version incompatible: "
                f"{data.get('manifest_schema_version')!r}"
            )
        files = [TreeEntry.from_json(f) for f in data.get("files", [])]
        return cls(
            message=data.get("message", ""),
            parent=data.get("parent"),
            branch_at_commit=data.get("branch_at_commit", ""),
            created_at_utc=data.get("created_at_utc", ""),
            tree_hash=data.get("tree_hash", ""),
            files=files,
            sync=data.get("sync", {}),
            state_reference=data.get("state_reference", {}),
            commit_id=data.get("commit_id", ""),
            manifest_schema_version=data["manifest_schema_version"],
            canonicalization_version=data.get(
                "canonicalization_version", CANONICALIZATION_VERSION
            ),
            tool_version=data.get("tool_version", ""),
        )

    def compute_commit_id(self) -> str:
        """``sha256(json_canónico(manifest sin commit_id))`` en hex (§3.2)."""
        data = self.to_json()
        data.pop("commit_id", None)
        return hashlib.sha256(json_canonical(data)).hexdigest()

    def seal(self) -> "Manifest":
        """Calcula y fija el ``commit_id``. Idempotente."""
        self.commit_id = self.compute_commit_id()
        return self

    def verify_id(self) -> bool:
        return bool(self.commit_id) and self.compute_commit_id() == self.commit_id


def build_manifest(
    *,
    message: str,
    parent: str | None,
    branch: str,
    tree: Tree,
    sync: dict[str, Any],
    state_reference: dict[str, Any],
    created_at_utc: str,
) -> Manifest:
    """Crea y sella un manifest (sin commit_id hasta ``seal``)."""
    return Manifest(
        message=message,
        parent=parent,
        branch_at_commit=branch,
        created_at_utc=created_at_utc,
        tree_hash=tree.tree_hash,
        files=list(tree.entries),
        sync=sync,
        state_reference=state_reference,
    ).seal()


def empty_manifest(*, branch: str, created_at_utc: str) -> Manifest:
    """Manifest de árbol vacío (para reset --hard a un head sin commits)."""
    return build_manifest(
        message="",
        parent=None,
        branch=branch,
        tree=Tree(entries=[], tree_hash=compute_tree_hash([])),
        sync={},
        state_reference={"present": False},
        created_at_utc=created_at_utc,
    )


# ---------------------------------------------------------------------------
# Índice de refs (plan §3.3)
# ---------------------------------------------------------------------------

@dataclass
class BranchRef:
    head: str | None
    created_at_utc: str
    updated_at_utc: str

    def to_json(self) -> dict[str, Any]:
        return {
            "head": self.head,
            "created_at_utc": self.created_at_utc,
            "updated_at_utc": self.updated_at_utc,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "BranchRef":
        return cls(
            head=data.get("head"),
            created_at_utc=data.get("created_at_utc", ""),
            updated_at_utc=data.get("updated_at_utc", ""),
        )


@dataclass
class TagRef:
    commit: str
    message: str
    created_at_utc: str

    def to_json(self) -> dict[str, Any]:
        return {
            "commit": self.commit,
            "message": self.message,
            "created_at_utc": self.created_at_utc,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "TagRef":
        return cls(
            commit=data["commit"],
            message=data.get("message", ""),
            created_at_utc=data.get("created_at_utc", ""),
        )


@dataclass
class Index:
    head_branch: str = DEFAULT_BRANCH
    branches: dict[str, BranchRef] = field(default_factory=dict)
    tags: dict[str, TagRef] = field(default_factory=dict)
    index_schema_version: str = INDEX_SCHEMA_VERSION

    @classmethod
    def bootstrap(cls, created_at_utc: str = "") -> "Index":
        return cls(
            head_branch=DEFAULT_BRANCH,
            branches={
                DEFAULT_BRANCH: BranchRef(
                    head=None,
                    created_at_utc=created_at_utc,
                    updated_at_utc=created_at_utc,
                )
            },
        )

    @property
    def head_ref(self) -> BranchRef:
        return self.branches[self.head_branch]

    @property
    def head_commit(self) -> str | None:
        return self.branches[self.head_branch].head

    def to_json(self) -> dict[str, Any]:
        return {
            "index_schema_version": self.index_schema_version,
            "head_branch": self.head_branch,
            "branches": {k: v.to_json() for k, v in sorted(self.branches.items())},
            "tags": {k: v.to_json() for k, v in sorted(self.tags.items())},
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "Index":
        if not isinstance(data, dict):
            raise ValueError("index no es un objeto JSON")
        if data.get("index_schema_version") != INDEX_SCHEMA_VERSION:
            raise ValueError(
                f"index_schema_version incompatible: "
                f"{data.get('index_schema_version')!r}"
            )
        head = data.get("head_branch")
        branches_raw = data.get("branches")
        tags_raw = data.get("tags", {})
        if not isinstance(head, str) or not isinstance(branches_raw, dict) or not isinstance(tags_raw, dict):
            raise ValueError("estructura de index.json inválida")
        branches = {k: BranchRef.from_json(v) for k, v in branches_raw.items()}
        if head not in branches:
            raise ValueError(f"head_branch {head!r} no existe en branches")
        tags = {k: TagRef.from_json(v) for k, v in tags_raw.items()}
        return cls(head_branch=head, branches=branches, tags=tags)


@dataclass
class RefTarget:
    kind: str  # branch | tag | commit
    name: str
    commit_id: str | None  # puede ser None (rama sin commits)
