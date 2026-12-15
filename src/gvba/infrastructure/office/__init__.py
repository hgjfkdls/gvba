"""Adaptadores Office: Excel, Word, VBIDE/COM (pywin32) y fake en memoria."""

from __future__ import annotations

from gvba.infrastructure.office.base import (
    ComponentOperation,
    DocumentState,
    OfficeAdapter,
    OfficeError,
    OfficeNotAvailable,
    VerificationFailed,
    VbaAccessDenied,
)

__all__ = [
    "ComponentOperation",
    "DocumentState",
    "OfficeAdapter",
    "OfficeError",
    "OfficeNotAvailable",
    "VerificationFailed",
    "VbaAccessDenied",
    "get_adapter",
]


def get_adapter(application):
    """Devuelve el adaptador nativo (pywin32) para la aplicación indicada.

    Importa pywin32 de forma perezosa: los tests unitarios y los modos
    ``--offline`` nunca lo requieren (NFR-007).
    """
    from gvba.domain.components import Application

    if application is Application.EXCEL:
        from gvba.infrastructure.office.excel import ExcelAdapter

        return ExcelAdapter()
    if application is Application.WORD:
        from gvba.infrastructure.office.word import WordAdapter

        return WordAdapter()
    raise ValueError(f"aplicación no soportada: {application!r}")
