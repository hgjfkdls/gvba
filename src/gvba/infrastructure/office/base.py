"""Protocolo ``OfficeAdapter`` y tipos compartidos (§6.3).

Las implementaciones de dominio NO DEBEN depender directamente de tipos COM:
este protocolo es la frontera. Los adaptadores trabajan sobre rutas de
documento (el original o la copia en staging) y devuelven inventarios ya
canonicalizados por hashing fuera de COM.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, runtime_checkable

from gvba.domain.components import ComponentIdentity, OfficeInventory


class OfficeError(Exception):
    """Error base de adaptadores Office."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


class OfficeNotAvailable(OfficeError):
    """Office instalado/automatizable no disponible (→ exit 4)."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="E_OFFICE_NOT_AVAILABLE")


class VbaAccessDenied(OfficeError):
    """Acceso a VBProject denegado o proyecto protegido (→ exit 8)."""

    def __init__(self, message: str, *, protected: bool = False) -> None:
        super().__init__(
            message,
            code="E_PROJECT_PROTECTED" if protected else "E_VBA_ACCESS_DENIED",
        )
        self.protected = protected


class DocumentInaccessible(OfficeError):
    """Documento bloqueado, abierto o de solo lectura (→ exit 7)."""

    def __init__(self, message: str, *, readonly: bool = False) -> None:
        super().__init__(
            message, code="E_DOCUMENT_READONLY" if readonly else "E_DOCUMENT_LOCKED"
        )
        self.readonly = readonly


class VerificationFailed(OfficeError):
    """Verificación post-apply fallida (→ exit 9)."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="E_VERIFICATION_FAILED")


@dataclass
class DocumentState:
    """Resultado de ``probe_document`` sin modificar el archivo."""

    exists: bool
    is_open: bool = False
    readonly: bool = False
    locked: bool = False
    signature_detected: bool = False
    vba_protected: bool = False
    vba_access: bool = True
    detail: str = ""


@dataclass
class ComponentOperation:
    """Operación individual de un plan ``push``/``pull`` para el adaptador."""

    component_id: str
    identity: ComponentIdentity
    action: str  # create | update | restore | delete
    text: str | None = None
    frx_bytes: bytes | None = None


@dataclass
class ApplyResult:
    applied: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


@runtime_checkable
class OfficeAdapter(Protocol):
    """Interfaz mínima de adaptación Office (§6.3)."""

    def read_inventory(self, document: Path) -> OfficeInventory:
        """Inventario en modo controlado y solo lectura lógica (§15, paso 7)."""
        ...

    def apply_plan(
        self, staged_document: Path, operations: list[ComponentOperation]
    ) -> ApplyResult:
        """Aplica altas/modificaciones/eliminaciones sobre una copia en staging."""
        ...

    def verify(
        self, document: Path, expected: dict[str, str | None]
    ) -> None:
        """Reabre/relee y verifica identidades y hashes esperados (§16.2, paso 12).

        ``expected`` mapea ``component_id`` → hash canónico esperado, o ``None``
        cuando el componente DEBE estar ausente (borrado confirmado). Se
        confirma únicamente presencia/ausencia e identidad de los componentes
        del plan y el hash de cada componente administrado; la reapertura
        correcta del documento también es responsabilidad de este método (§9.5).
        """
        ...

    def probe_document(self, document: Path) -> DocumentState:
        """Estado del documento sin abrirlo para modificar (preflight, §16.1)."""
        ...

    def check_office(self) -> None:
        """Comprueba que Office esté instalado y automatizable (§8.5)."""
        ...

    def check_vba_access(self, document: Path) -> None:
        """Comprueba acceso programático a VBProject (§8.5)."""
        ...

    def close(self) -> None:
        """Libera todos los objetos COM creados (§16.2, paso 11)."""
        ...
