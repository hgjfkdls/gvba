"""Casos de uso de proyecto: ``create-project`` y ``set-document`` (§22.3, §22.4).

Crear proyecto no requiere Office. ``set-document`` no ejecuta ``pull`` ni
``push`` automáticamente y exige un nuevo bootstrap (§22.4).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from gvba.application import paths as paths_mod
from gvba.application.config import Config, SCHEMA_VERSION, load_config
from gvba.domain import codes
from gvba.domain.components import Application
from gvba.infrastructure import fs
from gvba.infrastructure.journal_store import JournalStore
from gvba.infrastructure.locks import LockError, LockManager, RecoveryPendingError
from gvba.infrastructure.persistence import StateStore

_SEMVER = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$"
)

_APP_EXTENSIONS = {
    Application.EXCEL: {".xlsm", ".xlsb", ".xlam"},
    Application.WORD: {".docm", ".dotm"},
}

# Contenido normativo del .gitignore generado (§7.4).
GITIGNORE_CONTENT = """\
.gvba/staging/
.gvba/locks/
.gvba/operations/
logs/
backups/operations/
.env
"""

ENV_CONTENT = """\
# Variables locales del proyecto (§7.2). Nunca secretos de proyecto VBA.
# Formato: CLAVE=VALOR — sin interpolación dentro de los valores (§8.3).
"""


class ProjectError(Exception):
    """Error de caso de uso de proyecto con código de salida asociado."""

    def __init__(self, code: str, message: str, exit_code: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.exit_code = exit_code


@dataclass
class CreateProjectResult:
    root: Path
    name: str
    application: Application
    document: str
    created: list[str] = field(default_factory=list)


@dataclass
class SetDocumentResult:
    document: Path
    application: Application
    archived_state: Path | None = None
    noop: bool = False


# ---------------------------------------------------------------------------
# create-project (§22.3)
# ---------------------------------------------------------------------------

def create_project(
    target: str,
    *,
    application: Application | None = None,
    document: str | None = None,
    version: str = "0.0.1",
    description: str = "",
    force: bool = False,
) -> CreateProjectResult:
    """Crea la estructura completa de un proyecto (§7.1, §22.3)."""
    if not _SEMVER.match(version):
        raise ProjectError(
            codes.E_SEMVER_INVALID,
            f"--version debe ser SemVer MAJOR.MINOR.PATCH: {version!r}",
        )

    # Nombre simple → bajo el directorio actual; relativa → desde el actual;
    # absoluta → directa (§22.3).
    root = fs.normalize(Path(target))
    name = root.name
    if not name:
        raise ProjectError(
            codes.E_CONFIG_INVALID, f"ruta de proyecto inválida: {target!r}"
        )

    application = application or Application.EXCEL

    # Coherencia de extensión del documento vinculado (§8.3).
    if document:
        ext = Path(document).suffix.lower()
        if ext and ext not in _APP_EXTENSIONS[application]:
            raise ProjectError(
                codes.E_EXTENSION_MISMATCH,
                f"extensión {ext} incoherente con --type {application.value} "
                f"(permitidas: {sorted(_APP_EXTENSIONS[application])})",
            )

    exists = root.exists()
    if exists:
        if not root.is_dir():
            raise ProjectError(
                codes.E_PROJECT_EXISTS,
                f"{root} existe y no es un directorio",
            )
        if any(root.iterdir()) and not force:
            raise ProjectError(
                codes.E_PROJECT_EXISTS,
                f"{root} existe y no está vacía; use --force para completar "
                "solo elementos ausentes",
            )

    created: list[str] = []
    structure = [
        "src/modules",
        "src/classes",
        "src/forms",
        "src/documents",
        "backups/versions",
        "backups/operations",
        "logs",
        "scripts",
        ".gvba/operations",
        ".gvba/staging",
        ".gvba/locks",
    ]
    for rel in structure:
        directory = root / rel
        if not directory.exists():
            directory.mkdir(parents=True, exist_ok=True)
            created.append(rel + "/")

    # Archivos: --force solo completa ausentes; nunca sobrescribe (§22.3).
    def write_new(rel: str, content: str) -> None:
        path = root / rel
        if path.exists():
            return
        fs.atomic_write_text(path, content)
        created.append(rel)

    write_new(".gitignore", GITIGNORE_CONTENT)
    write_new(".env", ENV_CONTENT)
    write_new("README.md", _readme_template(name))
    write_new(
        "config.gvba.json",
        _config_template(name, application, document or "", version, description),
    )
    return CreateProjectResult(
        root=root,
        name=name,
        application=application,
        document=document or "",
        created=created,
    )


def _config_template(
    name: str, application: Application, document: str, version: str, description: str
) -> str:
    import json

    data = {
        "schema_version": SCHEMA_VERSION,
        "project": {
            "name": name,
            "version": version,
            "description": description,
        },
        "office": {
            "application": application.value,
            "document": document,
        },
        "paths": {
            "source": "./src",
            "backups": "./backups",
            "logs": "./logs",
        },
        "sync": {
            "backup_before_push": True,
            "backup_before_pull": True,
            "conflict_policy": "abort",
            "delete_missing_components": False,
            "adoption_policy": "all",
            "source_line_endings": "preserve",
        },
        "backup": {
            "enabled": True,
            "retain_operations": 20,
        },
    }
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def _readme_template(name: str) -> str:
    return f"""\
# {name}

Proyecto administrado con [GVBA](https://github.com/hgjfkdls/gvba).

## Uso

```powershell
gvba status --project .
gvba diff --project .
gvba pull --dry-run --project .
gvba pull --project .
gvba push --dry-run --project .
gvba push --project .
```

## Estructura

- `src/` — código VBA administrado (`modules/`, `classes/`, `forms/`, `documents/`).
- `backups/` — respaldos operacionales (`operations/`) y futuras versiones (`versions/`).
- `logs/` — logs de ejecución (no editar).
- `scripts/` — automatizaciones propias; **nunca** se ejecutan automáticamente.
- `.gvba/` — estado interno, journals, staging y locks (no editar a mano).
- `config.gvba.json` — contrato declarativo de configuración.

`.gvba/state.json` se versiona: la base común debe viajar con el repositorio
para que la comparación de tres vías funcione entre clonaciones.
"""


# ---------------------------------------------------------------------------
# set-document (§22.4)
# ---------------------------------------------------------------------------

def set_document(
    root: Path,
    document_target: str,
    *,
    application: Application | None = None,
    dry_run: bool = False,
) -> SetDocumentResult:
    """Asocia o cambia el único documento del proyecto (§22.4)."""
    config = load_config(root)  # errores → ConfigError (3/11)

    document = fs.normalize(Path(document_target), base=Path.cwd())
    if not document.exists():
        raise ProjectError(
            codes.E_DOCUMENT_MISSING,
            f"el documento {document} no existe",
        )
    if not document.is_file():
        raise ProjectError(
            codes.E_DOCUMENT_MISSING,
            f"{document} no es un archivo",
        )

    ext = document.suffix.lower()
    effective_app = application or config.application
    if ext not in _APP_EXTENSIONS[effective_app]:
        raise ProjectError(
            codes.E_EXTENSION_MISMATCH,
            f"extensión {ext} incoherente con la aplicación "
            f"{effective_app.value} (permitidas: "
            f"{sorted(_APP_EXTENSIONS[effective_app])})",
        )
    # No-op si la ruta resuelta coincide con la actual (NFR-011).
    current, missing = config.resolve_document()
    if (
        not missing
        and current is not None
        and fs.same_path(current, document)
    ):
        return SetDocumentResult(document=document, application=effective_app, noop=True)

    if dry_run:
        return SetDocumentResult(document=document, application=effective_app)

    # Lock del proyecto (§22.4): 12 si ocupado; 10 si hay recuperación pendiente.
    manager = LockManager(
        root, command="set-document", operation_id=None, document=None,
        wait_seconds=0.0,
    )
    try:
        manager.acquire()
    except LockError as exc:
        raise ProjectError(codes.E_LOCKED, str(exc)) from exc
    try:
        journal = JournalStore(root)
        pending = journal.pending()
        if pending:
            raise RecoveryPendingError(
                f"recuperación pendiente: journal {pending[0].operation_id} "
                f"en fase {pending[0].phase.value}; ejecute `gvba recover`",
                operation_id=pending[0].operation_id,
            )
        archived = _write_document_link(root, config, document, effective_app)
        return SetDocumentResult(
            document=document,
            application=effective_app,
            archived_state=archived,
        )
    finally:
        manager.release()


def _write_document_link(
    root: Path, config: Config, document: Path, application: Application
) -> Path | None:
    """Actualiza ``office.document`` (y ``application`` si cambió) atómicamente.

    Archiva el ``state.json`` anterior como
    ``state-invalidated-<timestamp>_<uuid>.json`` con envoltura de razón (§22.4).
    """
    data = dict(config.raw)
    office = dict(data.get("office") or {})
    previous_document = config.document_raw
    office["document"] = str(document)
    if application is not config.application:
        office["application"] = application.value
    data["office"] = office
    fs.atomic_write_json(paths_mod.resolve_config_path(root), data)

    store = StateStore(root)
    if store.path.exists():
        return store.archive(
            reason="invalidated",
            extra={
                "reason": "document_changed",
                "previous_document": previous_document,
            },
        )
    return None
