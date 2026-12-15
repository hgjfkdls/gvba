"""Identidad estable y artefactos de componentes VBA (§9).

La ruta NO es identidad suficiente: cada componente se identifica con
``application + component_kind + office_object_id + internal_name`` (§9.2).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path


class Application(str, Enum):
    EXCEL = "excel"
    WORD = "word"

    @property
    def display(self) -> str:
        return "Excel" if self is Application.EXCEL else "Word"


class ComponentKind(str, Enum):
    STANDARD_MODULE = "standard_module"
    CLASS_MODULE = "class_module"
    USER_FORM = "user_form"
    DOCUMENT_MODULE = "document_module"

    @property
    def source_subdir(self) -> str:
        return {
            ComponentKind.STANDARD_MODULE: "modules",
            ComponentKind.CLASS_MODULE: "classes",
            ComponentKind.USER_FORM: "forms",
            ComponentKind.DOCUMENT_MODULE: "documents",
        }[self]

    @property
    def extension(self) -> str:
        return {
            ComponentKind.STANDARD_MODULE: ".bas",
            ComponentKind.CLASS_MODULE: ".cls",
            ComponentKind.USER_FORM: ".frm",
            ComponentKind.DOCUMENT_MODULE: ".cls",
        }[self]

    @property
    def is_textual(self) -> bool:
        return self is not ComponentKind.USER_FORM


@dataclass(frozen=True)
class ComponentIdentity:
    """Identidad estable de un componente (§9.2)."""

    application: Application
    kind: ComponentKind
    internal_name: str
    office_object_id: str | None = None

    @property
    def component_id(self) -> str:
        oid = self.office_object_id or ""
        return (
            f"{self.application.value}|{self.kind.value}|{oid}|{self.internal_name}"
        )

    @classmethod
    def parse(cls, component_id: str) -> "ComponentIdentity":
        parts = component_id.split("|")
        if len(parts) != 4:
            raise ValueError(f"component_id inválido: {component_id!r}")
        app, kind, oid, name = parts
        return cls(
            application=Application(app),
            kind=ComponentKind(kind),
            internal_name=name,
            office_object_id=oid or None,
        )


@dataclass
class SourceArtifact:
    """Artefacto presente en ``src/`` (o ausente, marcado como ``present=False``)."""

    identity: ComponentIdentity
    path: Path | None
    rel_path: str | None
    present: bool = True
    text: str | None = None          # texto canónico para tipos textuales
    frx_bytes: bytes | None = None   # par .frx del formulario
    invalid: bool = False
    invalid_reason: str | None = None
    name_mismatch: bool = False      # nombre de archivo != VB_Name (§9.2)
    duplicate_identity: bool = False  # dos artefactos con mismo VB_Name (§9.2)


@dataclass
class OfficeComponent:
    """Componente presente en el proyecto VBA del documento Office."""

    identity: ComponentIdentity
    text: str | None = None
    frx_bytes: bytes | None = None
    protected: bool = False


@dataclass
class BaseRecord:
    """Registro de la base común para una identidad (§11)."""

    kind: ComponentKind
    internal_name: str
    office_object_id: str | None
    source_path: str | None
    base_hash: str | None
    source_hash_at_commit: str | None
    office_hash_at_commit: str | None
    tracked: bool = True


@dataclass
class ComponentTriple:
    """Unión por ``component_id`` de B, S y O (§15, paso 10)."""

    identity: ComponentIdentity
    base: BaseRecord | None = None
    source: SourceArtifact | None = None
    office: OfficeComponent | None = None

    @property
    def component_id(self) -> str:
        return self.identity.component_id

    @property
    def in_base(self) -> bool:
        return self.base is not None

    @property
    def in_source(self) -> bool:
        return self.source is not None and self.source.present

    @property
    def in_office(self) -> bool:
        return self.office is not None


@dataclass
class ReferenceInfo:
    """Referencia VBA inventariada (§9.6): solo lectura, nunca se modifica."""

    name: str
    guid: str | None
    version: str | None
    resolved: bool
    broken: bool


@dataclass
class OfficeInventory:
    """Resultado de ``OfficeAdapter.read_inventory``."""

    components: list[OfficeComponent] = field(default_factory=list)
    references: list[ReferenceInfo] = field(default_factory=list)
    document_fingerprint: str | None = None  # sha256 de los bytes del documento
    signature_detected: bool = False
    protected: bool = False
    document_open: bool = False
    document_readonly: bool = False
