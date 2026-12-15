"""Canonicalización y hashing SHA-256 (§10).

Principio: los cambios se detectan con SHA-256 sobre una representación
canónica; diferencias irrelevantes de exportación COM no deben producir
falsos cambios, sin ocultar modificaciones semánticas.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from gvba.domain.components import (
    ComponentIdentity,
    ComponentKind,
    OfficeComponent,
    SourceArtifact,
)

HASH_ALGORITHM = "sha256"
#: 1.1 (§10.3): se añadió la normalización del salto de línea final. Los
#: hashes 1.0 no se comparan con 1.1: el estado se migra archivándolo y
#: rehaciendo bootstrap (la herramienta lo hace automáticamente al detectar
#: la incompatibilidad → exit 11 con instrucciones).
CANONICALIZATION_VERSION = "1.1"

_FORM_DOMAIN = b"gvba-form-v1\0"
_DOC_DOMAIN = b"gvba-doc-v1\0"


def strip_bom(text: str) -> str:
    """Elimina un BOM UTF-8 inicial si existe (§10.2, regla 1)."""
    return text.lstrip("\ufeff") if text.startswith("\ufeff") else text


def normalize_newlines(text: str) -> str:
    """Normaliza finales de línea a LF para hashing (§10.2, regla 2)."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def canonical_text(text: str) -> str:
    """Representación canónica de texto: sin BOM, finales LF y **un único
    salto de línea final**.

    No se ignoran espacios ni líneas en el cuerpo del código (§10.2, regla 3).
    El salto final se normaliza porque VBE siempre termina la exportación con
    ``\\n`` mientras que un archivo editado a mano puede no tenerlo: es una
    variación comprobada como no semántica (§10.2, regla 4) y evita falsos
    ``SOURCE_MODIFIED``/``OFFICE_MODIFIED`` en el round-trip.
    """
    normalized = normalize_newlines(strip_bom(text))
    if normalized and not normalized.endswith("\n"):
        normalized += "\n"
    return normalized


def had_bom(text: str) -> bool:
    return text.startswith("\ufeff")


def read_text_utf8(path: Path) -> tuple[str, bool]:
    """Lee un archivo como UTF-8 tolerando BOM.

    Returns:
        ``(texto, tenía_bom)``. Un BOM presente no es error (§10.2, regla 1).
    """
    raw = path.read_bytes()
    text = raw.decode("utf-8-sig")  # utf-8-sig consume el BOM si existe
    # utf-8-sig ya elimina el BOM; detectamos sobre los bytes crudos:
    was_bom = raw.startswith(b"\xef\xbb\xbf")
    return text, was_bom


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def prefixed(hex_digest: str) -> str:
    return f"{HASH_ALGORITHM}:{hex_digest}"


def hash_bytes(data: bytes) -> str:
    """Hash con prefijo ``sha256:`` de bytes arbitrarios."""
    return prefixed(sha256_hex(data))


def hash_text(text: str) -> str:
    """Hash del texto canónico (sin BOM, finales LF)."""
    return hash_bytes(canonical_text(text).encode("utf-8"))


def hash_file(path: Path) -> str:
    """Hash de los bytes completos de un archivo (fingerprints, §11.5)."""
    return hash_bytes(path.read_bytes())


def hash_form(frm_canonical: str, frx_bytes: bytes | None) -> str:
    """Hash compuesto determinista de ``.frm`` canónico y bytes ``.frx`` (§10.2, regla 6)."""
    payload = (
        _FORM_DOMAIN
        + canonical_text(frm_canonical).encode("utf-8")
        + b"\0"
        + (frx_bytes or b"")
    )
    return hash_bytes(payload)


def hash_document_module(identity: ComponentIdentity, code: str) -> str:
    """Hash de módulo de documento: incluye kind, nombre, object id y código (§10.2, regla 7)."""
    header = (
        f"{identity.kind.value}|{identity.internal_name}|"
        f"{identity.office_object_id or ''}\n"
    )
    payload = _DOC_DOMAIN + header.encode("utf-8") + canonical_text(code).encode("utf-8")
    return hash_bytes(payload)


def hash_source_artifact(artifact: SourceArtifact) -> str | None:
    """Hash canónico de un artefacto de ``src/``; ``None`` si está ausente/inválido."""
    if not artifact.present or artifact.invalid:
        return None
    identity = artifact.identity
    if identity.kind is ComponentKind.USER_FORM:
        if artifact.text is None:
            return None
        return hash_form(artifact.text, artifact.frx_bytes)
    if artifact.text is None:
        return None
    if identity.kind is ComponentKind.DOCUMENT_MODULE:
        return hash_document_module(identity, artifact.text)
    return hash_text(artifact.text)


def hash_office_component(component: OfficeComponent) -> str | None:
    """Hash canónico de un componente Office; ``None`` si no es procesable."""
    identity = component.identity
    if identity.kind is ComponentKind.USER_FORM:
        if component.text is None:
            return None
        return hash_form(component.text, component.frx_bytes)
    if component.text is None:
        return None
    if identity.kind is ComponentKind.DOCUMENT_MODULE:
        return hash_document_module(identity, component.text)
    return hash_text(component.text)


def hashes_equal(a: str | None, b: str | None) -> bool:
    """Comparación de hashes; ``None`` nunca es igual a nada (incluido otro ``None``)."""
    if a is None or b is None:
        return False
    return a == b
