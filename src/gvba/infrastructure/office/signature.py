"""Detección de firma digital sin modificar el documento (§20.4, spike §30.7).

Cubre dos casos:
1. Firma de paquete OOXML (``_xmlsignatures/`` en el contenedor ZIP).
2. Firma del proyecto VBA (heurística sobre ``vbaProject.bin``: stream
   ``Signature`` en el almacen de compuestos, nombre en UTF-16LE).

La detección es solo lectura: jamás modifica el documento.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

_VBA_SIGNATURE_STREAM = "S\x00i\x00g\x00n\x00a\x00t\x00u\x00r\x00e\x00"
_VBA_SIGNATURE_MARKERS = (
    b"\x05Signature",          # nombre de stream en directory entry (UTF-8/ANSI)
    b"Signature\x00",
)


def detect_signature(path: Path) -> bool:
    """``True`` si el documento o su proyecto VBA parecen estar firmados."""
    if not path.exists():
        return False
    try:
        if _package_signed(path):
            return True
    except (OSError, zipfile.BadZipFile, ValueError):
        pass
    try:
        return _vba_project_signed(path)
    except OSError:
        return False


def _package_signed(path: Path) -> bool:
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        for name in names:
            lowered = name.lower()
            if "_xmlsignatures/" in lowered or lowered.startswith("_xmlsignatures"):
                return True
            if lowered == "[content_types].xml":
                try:
                    content = archive.read(name).decode("utf-8", errors="ignore")
                except KeyError:
                    continue
                if "digitalsignature" in content.lower():
                    return True
    return False


def _vba_project_signed(path: Path) -> bool:
    try:
        with zipfile.ZipFile(path) as archive:
            try:
                data = archive.read("xl/vbaProject.bin")
            except KeyError:
                try:
                    data = archive.read("word/vbaProject.bin")
                except KeyError:
                    return False
    except zipfile.BadZipFile:
        return False
    if _VBA_SIGNATURE_STREAM.encode("utf-16-le") in data:
        return True
    return any(marker in data for marker in _VBA_SIGNATURE_MARKERS)
