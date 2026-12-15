"""Pruebas de canonicalización y hashing (§10)."""

from __future__ import annotations

from pathlib import Path

from gvba.domain.canonical import (
    CANONICALIZATION_VERSION,
    HASH_ALGORITHM,
    canonical_text,
    hash_document_module,
    hash_form,
    hash_source_artifact,
    hash_text,
    read_text_utf8,
    strip_bom,
)
from gvba.domain.components import (
    Application,
    ComponentIdentity,
    ComponentKind,
    SourceArtifact,
)

MOD_ID = ComponentIdentity(
    application=Application.EXCEL,
    kind=ComponentKind.STANDARD_MODULE,
    internal_name="modGeneral",
)
DOC_ID = ComponentIdentity(
    application=Application.EXCEL,
    kind=ComponentKind.DOCUMENT_MODULE,
    internal_name="ThisWorkbook",
    office_object_id="ThisWorkbook",
)


def _artifact(identity, text, frx=None, path=None):
    return SourceArtifact(
        identity=identity,
        path=path,
        rel_path="src/modules/modGeneral.bas" if path else None,
        text=text,
        frx_bytes=frx,
    )


def test_hash_independiente_de_bom_crlf_y_lf():
    """§10.2.2: el hash no depende de BOM, CRLF ni LF."""
    base = "Option Explicit\nPublic Sub Hello()\nEnd Sub\n"
    variants = [
        base,
        base.replace("\n", "\r\n"),
        "\ufeff" + base,
        "\ufeff" + base.replace("\n", "\r\n"),
        base.replace("\n", "\r"),
    ]
    hashes = {hash_text(v) for v in variants}
    assert len(hashes) == 1
    assert hashes.pop().startswith("sha256:")


def test_hash_normaliza_salto_final():
    """§10.2.2 (canonicalización 1.1): un único salto de línea final.

    VBE siempre termina la exportación con ``\\n``; un archivo editado a mano
    puede no tenerlo. La variación no es semántica y no debe producir
    ``SOURCE_MODIFIED``/``OFFICE_MODIFIED`` en el round-trip.
    """
    con_salto = "Option Explicit\nPublic Sub X()\nEnd Sub\n"
    sin_salto = "Option Explicit\nPublic Sub X()\nEnd Sub"
    assert hash_text(con_salto) == hash_text(sin_salto)
    # Variaciones internas siguen siendo cambios reales.
    assert hash_text(con_salto) != hash_text("Option Explicit\nPublic Sub X()\nEnd Sub \n")
    # Vacío sigue siendo vacío (no se inventa contenido).
    assert canonical_text("") == ""


def test_no_ignora_espacios_ni_lineas():
    """§10.2.3: no se ignoran espacios ni líneas en el cuerpo."""
    a = "Sub X()\nEnd Sub\n"
    b = "Sub X( )\nEnd Sub\n"
    c = "Sub X()\n\nEnd Sub\n"
    assert len({hash_text(a), hash_text(b), hash_text(c)}) == 3


def test_hash_form_compuesto_determinista():
    """§10.2.6: hash compuesto de .frm canónico + bytes .frx."""
    frm = "VERSION 5.00\nBegin ...\r\nEnd\r\n"
    frx = b"\x00\x01binary"
    h1 = hash_form(frm, frx)
    h2 = hash_form(frm.replace("\r\n", "\n"), frx)
    assert h1 == h2
    # Un cambio en .frx cambia el hash del formulario (§9.3.3).
    assert h1 != hash_form(frm, b"\x00\x01other")
    # Un cambio en .frm también.
    assert h1 != hash_form(frm + "'x", frx)
    # Sin .frx es distinto de con .frx.
    assert h1 != hash_form(frm, None)


def test_hash_modulo_documento_incluye_identidad():
    """§10.2.7: el hash incluye kind, internal_name, office_object_id y código."""
    code = "Option Explicit\n"
    other = ComponentIdentity(
        application=Application.EXCEL,
        kind=ComponentKind.DOCUMENT_MODULE,
        internal_name="Hoja1",
        office_object_id="Hoja1",
    )
    assert hash_document_module(DOC_ID, code) != hash_document_module(other, code)
    assert hash_document_module(DOC_ID, code) != hash_document_module(
        DOC_ID, code + "'x\n"
    )
    # Mismo código en módulo estándar → hash distinto por dominio/kind.
    assert hash_document_module(DOC_ID, code) != hash_text(code)


def test_artefacto_ausente_o_invalido_no_tiene_hash():
    """§12: S/O ausentes → None (nunca igual a otro None, §12.1)."""
    artifact = _artifact(MOD_ID, None)
    artifact.present = False
    assert hash_source_artifact(artifact) is None
    invalid = _artifact(MOD_ID, "Option Explicit")
    invalid.invalid = True
    assert hash_source_artifact(invalid) is None


def test_read_text_utf8_detecta_bom(tmp_path: Path):
    """§10.2.1: leer con BOM no es error; se reporta para limpieza posterior."""
    path = tmp_path / "a.bas"
    path.write_bytes(b"\xef\xbb\xbfAttribute VB_Name = \"a\"\n")
    text, bom = read_text_utf8(path)
    assert bom is True
    assert text.startswith("Attribute")
    assert strip_bom(text) == text


def test_canonical_text_normaliza():
    assert canonical_text("a\r\nb\rc") == "a\nb\nc\n"
    assert canonical_text("a\nb\n") == "a\nb\n"
    assert canonical_text("\ufeffabc") == "abc\n"
    assert canonical_text("") == ""


def test_constantes_de_compatibilidad():
    """§10.2.8 y §10.3: algoritmo y versión de canonicalización registrados."""
    assert HASH_ALGORITHM == "sha256"
    assert CANONICALIZATION_VERSION == "1.1"
