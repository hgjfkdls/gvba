"""Modelo de ``.gvba/state.json`` (§11).

Es interno, versionado por esquema y escrito atómicamente por GVBA. La base
común permite la comparación de tres vías; nunca contiene rutas absolutas,
mtimes, PIDs ni identificadores de máquina (§11.4).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from gvba.domain.canonical import CANONICALIZATION_VERSION, HASH_ALGORITHM

STATE_SCHEMA_VERSION = "1.0"


class StateVersionError(Exception):
    """Versión de esquema/canonicalización/hash incompatible (→ exit 11)."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass
class StateComponentRecord:
    kind: str
    internal_name: str
    office_object_id: str | None
    source_path: str | None
    base_hash: str | None
    source_hash_at_commit: str | None
    office_hash_at_commit: str | None
    tracked: bool = True

    def to_json(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "internal_name": self.internal_name,
            "office_object_id": self.office_object_id,
            "source_path": self.source_path,
            "base_hash": self.base_hash,
            "source_hash_at_commit": self.source_hash_at_commit,
            "office_hash_at_commit": self.office_hash_at_commit,
            "tracked": self.tracked,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "StateComponentRecord":
        return cls(
            kind=data["kind"],
            internal_name=data["internal_name"],
            office_object_id=data.get("office_object_id"),
            source_path=data.get("source_path"),
            base_hash=data.get("base_hash"),
            source_hash_at_commit=data.get("source_hash_at_commit"),
            office_hash_at_commit=data.get("office_hash_at_commit"),
            tracked=bool(data.get("tracked", True)),
        )


@dataclass
class ProjectState:
    """Base común persistida en ``.gvba/state.json`` (§11.2)."""

    project_fingerprint: str | None = None
    document_fingerprint: str | None = None
    last_successful_operation: dict[str, Any] | None = None
    components: dict[str, StateComponentRecord] = field(default_factory=dict)
    state_schema_version: str = STATE_SCHEMA_VERSION
    canonicalization_version: str = CANONICALIZATION_VERSION
    hash_algorithm: str = HASH_ALGORITHM

    # --- conversión ---------------------------------------------------------
    def to_json(self) -> dict[str, Any]:
        return {
            "state_schema_version": self.state_schema_version,
            "project_fingerprint": self.project_fingerprint,
            "document_fingerprint": self.document_fingerprint,
            "canonicalization_version": self.canonicalization_version,
            "hash_algorithm": self.hash_algorithm,
            "last_successful_operation": self.last_successful_operation,
            "components": {
                cid: rec.to_json() for cid, rec in sorted(self.components.items())
            },
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "ProjectState":
        if not isinstance(data, dict):
            raise StateVersionError(
                "E_STATE_CORRUPT", "state.json no es un objeto JSON"
            )
        schema = data.get("state_schema_version")
        if schema != STATE_SCHEMA_VERSION:
            raise StateVersionError(
                "E_STATE_VERSION_MISMATCH",
                f"state_schema_version incompatible: {schema!r} (esperado {STATE_SCHEMA_VERSION!r})",
            )
        canon = data.get("canonicalization_version")
        if canon != CANONICALIZATION_VERSION:
            raise StateVersionError(
                "E_STATE_VERSION_MISMATCH",
                f"canonicalization_version incompatible: {canon!r} "
                f"(esperado {CANONICALIZATION_VERSION!r}); requiere migración explícita (§10.3)",
            )
        algo = data.get("hash_algorithm")
        if algo != HASH_ALGORITHM:
            raise StateVersionError(
                "E_STATE_VERSION_MISMATCH",
                f"hash_algorithm incompatible: {algo!r} (esperado {HASH_ALGORITHM!r})",
            )
        raw_components = data.get("components", {})
        if not isinstance(raw_components, dict):
            raise StateVersionError("E_STATE_CORRUPT", "components no es un objeto")
        try:
            components = {
                cid: StateComponentRecord.from_json(rec)
                for cid, rec in raw_components.items()
            }
        except (KeyError, TypeError) as exc:
            raise StateVersionError(
                "E_STATE_CORRUPT", f"registro de componente inválido: {exc}"
            ) from exc
        return cls(
            project_fingerprint=data.get("project_fingerprint"),
            document_fingerprint=data.get("document_fingerprint"),
            last_successful_operation=data.get("last_successful_operation"),
            components=components,
            state_schema_version=schema,
            canonicalization_version=canon,
            hash_algorithm=algo,
        )

    # --- utilidades ---------------------------------------------------------
    def base_hash_of(self, component_id: str) -> str | None:
        rec = self.components.get(component_id)
        return rec.base_hash if rec else None

    def tracked_ids(self) -> set[str]:
        return {cid for cid, rec in self.components.items() if rec.tracked}
