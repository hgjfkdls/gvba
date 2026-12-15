"""Inventario de ``src/``: parsing de artefactos VBA y escritura seguro (§9, §10).

El inventario de ``src/`` se construye por contenido, no por ruta (§9.2): el
nombre del archivo es ubicación, no identidad. Un archivo cuyo nombre no
coincide con ``VB_Name`` genera el aviso ``W_NAME_MISMATCH``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from gvba.application.config import Config
from gvba.domain import codes
from gvba.domain.canonical import read_text_utf8
from gvba.domain.components import (
    ComponentIdentity,
    ComponentKind,
    SourceArtifact,
)
from gvba.domain.journal import OperationPhase  # noqa: F401  (re-export útil)
from gvba.infrastructure import fs

_ATTR_VB_NAME = re.compile(r'^Attribute\s+VB_Name\s*=\s*"([^"]+)"', re.MULTILINE)
_ATTR_VB_BASE = re.compile(r'^Attribute\s+VB_Base\s*=\s*"([^"]+)"', re.MULTILINE)
_ATTR_VB_GLOBAL = re.compile(r"^Attribute\s+VB_GlobalNameSpace", re.MULTILINE)


@dataclass
class Diagnostic:
    """Diagnóstico con código estable (envelope ``warnings[]``/``errors[]``).

    ``hint`` es una sugerencia contextual opcional (añadir campos es
    compatible con ``schema_version`` 1.0, §23.1).
    """

    code: str
    message: str
    component_id: str | None = None
    path: str | None = None
    severity: str = "warning"
    hint: str | None = None

    def to_json(self) -> dict:
        data = {"code": self.code, "message": self.message}
        if self.component_id is not None:
            data["component_id"] = self.component_id
        if self.path is not None:
            data["path"] = self.path
        if self.hint is not None:
            data["hint"] = self.hint
        return data


def parse_vb_name(text: str) -> str | None:
    match = _ATTR_VB_NAME.search(text)
    return match.group(1) if match else None


def parse_vb_base(text: str) -> str | None:
    match = _ATTR_VB_BASE.search(text)
    return match.group(1) if match else None


def expected_rel_path(identity: ComponentIdentity) -> str:
    """Ruta esperada del artefacto bajo ``src/`` (§7.1)."""
    ext = (
        ".frm"
        if identity.kind is ComponentKind.USER_FORM
        else identity.kind.extension
    )
    return f"src/{identity.kind.source_subdir}/{identity.internal_name}{ext}"


def build_source_inventory(
    root: Path, config: Config
) -> tuple[dict[str, SourceArtifact], list[Diagnostic]]:
    """Escanea ``src/`` y construye el inventario por identidad (§9.2).

    Returns:
        ``(artefactos por component_id, diagnósticos)``. Los artefactos
        inválidos quedan marcados (``INVALID_ARTIFACT``) y los duplicados con
        ``duplicate_identity`` (``IDENTITY_ERROR``).
    """
    artifacts: dict[str, SourceArtifact] = {}
    diagnostics: list[Diagnostic] = []
    duplicates: set[str] = set()

    plans: list[tuple[ComponentKind, Path]] = [
        (ComponentKind.STANDARD_MODULE, config.source / "modules"),
        (ComponentKind.CLASS_MODULE, config.source / "classes"),
        (ComponentKind.USER_FORM, config.source / "forms"),
        (ComponentKind.DOCUMENT_MODULE, config.source / "documents"),
    ]

    for kind, directory in plans:
        if not directory.is_dir():
            continue
        for file_path in sorted(directory.iterdir()):
            if not file_path.is_file():
                continue
            suffix = file_path.suffix.lower()
            if kind is ComponentKind.USER_FORM:
                if suffix not in (".frm", ".frx"):
                    continue
            elif suffix != kind.extension:
                continue
            _ingest_file(file_path, kind, config, artifacts, duplicates, diagnostics)

    for cid in duplicates:
        if cid in artifacts:
            artifacts[cid].duplicate_identity = True

    return artifacts, diagnostics


def _ingest_file(
    file_path: Path,
    kind: ComponentKind,
    config: Config,
    artifacts: dict[str, SourceArtifact],
    duplicates: set[str],
    diagnostics: list[Diagnostic],
) -> None:
    suffix = file_path.suffix.lower()

    # -- .frx huérfano: par roto (§9.3) -------------------------------------
    if kind is ComponentKind.USER_FORM and suffix == ".frx":
        frm = file_path.with_suffix(".frm")
        if not frm.exists():
            identity = ComponentIdentity(
                application=config.application,
                kind=ComponentKind.USER_FORM,
                internal_name=file_path.stem,
            )
            artifact = SourceArtifact(
                identity=identity,
                path=file_path,
                rel_path=_rel(config.root, file_path),
                invalid=True,
                invalid_reason="par .frm/.frx roto: existe .frx sin .frm",
            )
            cid = identity.component_id
            artifacts[cid] = artifact
            diagnostics.append(
                Diagnostic(
                    code=codes.E_INVALID_ARTIFACT,
                    message=artifact.invalid_reason or "",
                    component_id=cid,
                    path=artifact.rel_path,
                    severity="error",
                )
            )
        return

    # -- leer contenido ------------------------------------------------------
    try:
        text, bom = read_text_utf8(file_path)
    except (OSError, UnicodeDecodeError) as exc:
        identity = ComponentIdentity(
            application=config.application,
            kind=kind,
            internal_name=file_path.stem,
        )
        artifact = SourceArtifact(
            identity=identity,
            path=file_path,
            rel_path=_rel(config.root, file_path),
            invalid=True,
            invalid_reason=f"codificación o E/S inválida: {exc}",
        )
        artifacts[identity.component_id] = artifact
        diagnostics.append(
            Diagnostic(
                code=codes.E_INVALID_ARTIFACT,
                message=artifact.invalid_reason or "",
                component_id=identity.component_id,
                path=artifact.rel_path,
                severity="error",
            )
        )
        return

    if bom:
        diagnostics.append(
            Diagnostic(
                code=codes.W_BOM_STRIPPED,
                message=f"BOM UTF-8 detectado en {file_path.name}; se eliminará en la siguiente escritura",
                path=_rel(config.root, file_path),
            )
        )

    vb_name = parse_vb_name(text)
    if vb_name is None:
        identity = ComponentIdentity(
            application=config.application,
            kind=kind,
            internal_name=file_path.stem,
        )
        artifact = SourceArtifact(
            identity=identity,
            path=file_path,
            rel_path=_rel(config.root, file_path),
            invalid=True,
            invalid_reason="falta 'Attribute VB_Name' (parseo inválido)",
        )
        artifacts[identity.component_id] = artifact
        diagnostics.append(
            Diagnostic(
                code=codes.E_INVALID_ARTIFACT,
                message=artifact.invalid_reason or "",
                component_id=identity.component_id,
                path=artifact.rel_path,
                severity="error",
            )
        )
        return

    identity = ComponentIdentity(
        application=config.application,
        kind=kind,
        internal_name=vb_name,
        office_object_id=vb_name if kind is ComponentKind.DOCUMENT_MODULE else None,
    )
    cid = identity.component_id

    frx_bytes: bytes | None = None
    if kind is ComponentKind.USER_FORM:
        frx_path = file_path.with_suffix(".frx")
        if frx_path.exists():
            try:
                frx_bytes = fs.win_long(frx_path).read_bytes()
            except OSError as exc:
                diagnostics.append(
                    Diagnostic(
                        code=codes.E_INVALID_ARTIFACT,
                        message=f"no se pudo leer {frx_path.name}: {exc}",
                        component_id=cid,
                        path=_rel(config.root, frx_path),
                        severity="error",
                    )
                )

    artifact = SourceArtifact(
        identity=identity,
        path=file_path,
        rel_path=_rel(config.root, file_path),
        text=text,
        frx_bytes=frx_bytes,
    )

    if cid in artifacts:
        duplicates.add(cid)
        diagnostics.append(
            Diagnostic(
                code=codes.E_IDENTITY_ERROR,
                message=(
                    f"dos artefactos con el mismo VB_Name '{vb_name}' en "
                    f"{kind.source_subdir}/ (§9.2)"
                ),
                component_id=cid,
                path=artifact.rel_path,
                severity="error",
            )
        )
        # Se conserva el primero; ambos quedan marcados como duplicados.
        artifacts[cid].duplicate_identity = True
        return

    if file_path.stem != vb_name:
        artifact.name_mismatch = True
        diagnostics.append(
            Diagnostic(
                code=codes.W_NAME_MISMATCH,
                message=(
                    f"nombre de archivo '{file_path.name}' no coincide con "
                    f"VB_Name '{vb_name}'; el siguiente pull lo reescribirá "
                    f"como '{vb_name}{file_path.suffix}' (§9.2)"
                ),
                component_id=cid,
                path=artifact.rel_path,
            )
        )

    artifacts[cid] = artifact


def _rel(root: Path, path: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def apply_line_endings(text: str, policy: str, *, previous_text: str | None) -> str:
    """Aplica ``sync.source_line_endings`` a la escritura (§10.2, regla 2).

    - ``lf``: siempre LF.
    - ``crlf``: siempre CRLF.
    - ``preserve``: conserva los finales existentes del archivo destino; en
      archivos nuevos usa LF.
    """
    canonical = text.replace("\r\n", "\n").replace("\r", "\n")
    if policy == "lf":
        return canonical
    if policy == "crlf":
        return canonical.replace("\n", "\r\n")
    # preserve
    if previous_text is None:
        return canonical
    use_crlf = "\r\n" in previous_text
    return canonical.replace("\n", "\r\n") if use_crlf else canonical


def write_artifact(
    root: Path,
    identity: ComponentIdentity,
    text: str | None,
    frx_bytes: bytes | None,
    *,
    line_endings: str = "preserve",
) -> Path:
    """Escribe un artefacto en su ruta esperada (§7.1) y devuelve la ruta.

    - Texto: UTF-8 sin BOM (§10.2).
    - Formulario: escribe ``.frm`` y, si se provee, ``.frx`` (unidad lógica).
    """
    rel = expected_rel_path(identity)
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)

    if identity.kind is ComponentKind.USER_FORM:
        previous = None
        if target.exists():
            try:
                previous = fs.win_long(target).read_bytes().decode("utf-8")
            except (OSError, UnicodeDecodeError):
                previous = None
        out_text = apply_line_endings(
            text or "", line_endings, previous_text=previous
        )
        fs.atomic_write_text(target, out_text)
        frx_target = target.with_suffix(".frx")
        if frx_bytes is not None:
            fs.atomic_write_bytes(frx_target, frx_bytes)
        return target

    previous_text = None
    if target.exists():
        try:
            previous_text, _ = read_text_utf8(target)
        except (OSError, UnicodeDecodeError):
            previous_text = None
    out = apply_line_endings(text or "", line_endings, previous_text=previous_text)
    fs.atomic_write_text(target, out)
    return target


def remove_artifact(root: Path, identity: ComponentIdentity) -> list[Path]:
    """Elimina el artefacto completo; un formulario elimina ``.frm`` y ``.frx`` (§12.6)."""
    rel = expected_rel_path(identity)
    target = root / rel
    removed: list[Path] = []
    if identity.kind is ComponentKind.USER_FORM:
        frx = target.with_suffix(".frx")
        for p in (target, frx):
            if p.exists():
                fs.win_long(p).unlink()
                removed.append(p)
    elif target.exists():
        fs.win_long(target).unlink()
        removed.append(target)
    return removed


def remove_name_mismatched(
    root: Path, identity: ComponentIdentity, current_path: Path
) -> None:
    """Elimina el archivo con nombre erróneo tras reescribirlo con ``VB_Name``."""
    if current_path.exists() and not fs.same_path(current_path, root / expected_rel_path(identity)):
        try:
            fs.win_long(current_path).unlink()
        except OSError:
            pass
