"""Contrato de ``config.gvba.json`` (§8).

Declarativo, sin hashes, estado, resultados de operación, rutas temporales,
identificadores COM, contraseñas ni historial (§8.4). Validación estructural
sin Office (§8.5) y expansión de variables ``${NOMBRE}`` con resolución
12-factor: entorno del proceso primero, luego ``.env`` del proyecto (§8.3).
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from gvba.application import paths as paths_mod
from gvba.domain import codes
from gvba.domain.components import Application
from gvba.infrastructure import fs

SCHEMA_VERSION = "1.0"

_ENV_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_SEMVER = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$"
)
_APP_EXTENSIONS = {
    Application.EXCEL: {".xlsm", ".xlsb", ".xlam"},
    Application.WORD: {".docm", ".dotm"},
}


class ConfigError(Exception):
    """Configuración inválida o esquema incompatible."""

    def __init__(self, code: str, messages: list[str]) -> None:
        super().__init__("; ".join(messages))
        self.code = code
        self.messages = messages


@dataclass
class SyncConfig:
    backup_before_push: bool = True
    backup_before_pull: bool = True
    conflict_policy: str = "abort"
    delete_missing_components: bool = False
    adoption_policy: str = "all"
    source_line_endings: str = "preserve"


@dataclass
class BackupPolicy:
    enabled: bool = True
    retain_operations: int = 20


@dataclass
class Config:
    schema_version: str
    name: str
    version: str
    description: str
    application: Application
    document_raw: str
    source_value: str
    backups_value: str
    logs_value: str
    sync: SyncConfig
    backup: BackupPolicy
    root: Path
    source: Path
    backups: Path
    logs: Path
    raw: dict[str, Any] = field(default_factory=dict)

    # -- documento -----------------------------------------------------------
    def resolve_document(self) -> tuple[Path | None, list[str]]:
        """Expande variables y resuelve la ruta del documento (§8.3).

        Returns:
            ``(ruta | None, variables_sin_resolver)``. Una variable no
            resuelta es error operacional ``E_ENV_UNDEFINED`` (§8.3); nunca se
            sustituye por cadena vacía.
        """
        value = self.document_raw.strip()
        if not value:
            return None, []
        missing: list[str] = []
        dotenv = _load_dotenv(self.root / ".env")

        def repl(match: re.Match[str]) -> str:
            var = match.group(1)
            if var in os_environ():
                return os_environ()[var]
            if var in dotenv:
                return dotenv[var]
            missing.append(var)
            return match.group(0)

        expanded = _ENV_REF.sub(repl, value)
        if missing:
            return None, sorted(set(missing))
        p = Path(expanded)
        if not p.is_absolute():
            p = self.root / p
        return fs.normalize(p), []

    @property
    def document_resolved_or_none(self) -> Path | None:
        doc, missing = self.resolve_document()
        return doc if not missing else None

    # -- fingerprint identitario (§11.5) -------------------------------------
    def project_fingerprint(self) -> str:
        identity = {
            "office.application": self.application.value,
            "paths.source": self.source_value,
            "sync.adoption_policy": self.sync.adoption_policy,
        }
        payload = json.dumps(identity, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        return f"sha256:{digest}"

    def allowed_extensions(self) -> set[str]:
        return set(_APP_EXTENSIONS[self.application])


def os_environ() -> dict[str, str]:
    import os

    return dict(os.environ)


def _load_dotenv(path: Path) -> dict[str, str]:
    """``.env``: ``CLAVE=VALOR``, UTF-8, comentarios ``#``, comillas opcionales,
    sin interpolación dentro de los valores (§8.3). Sus valores NUNCA se
    registran en logs ni en salida ``--verbose`` (§24)."""
    values: dict[str, str] = {}
    if not path.exists():
        return values
    try:
        text = path.read_bytes().decode("utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return values
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        if key:
            values[key] = val
    return values


# --- validación estructural (§8.5) ------------------------------------------

def _type_ok(value: Any, expected: type) -> bool:
    if expected is bool:
        return isinstance(value, bool)
    if expected is int:
        return isinstance(value, int) and not isinstance(value, bool)
    if expected is str:
        return isinstance(value, str)
    return isinstance(value, expected)


def load_config(root: Path) -> Config:
    """Carga y valida ``config.gvba.json`` (estructural, sin Office, §8.5).

    Raises:
        ConfigError: ``E_CONFIG_MISSING``/``E_CONFIG_INVALID`` (→ 3) o
        ``E_SCHEMA_VERSION_MISMATCH`` (→ 11).
    """
    config_path = paths_mod.resolve_config_path(root)
    if not config_path.exists():
        raise ConfigError(
            codes.E_CONFIG_MISSING, [f"no existe {config_path}"]
        )
    try:
        data = fs.read_json(config_path)
    except fs.JsonCorrupt as exc:
        raise ConfigError(codes.E_CONFIG_INVALID, [str(exc)]) from exc
    if not isinstance(data, dict):
        raise ConfigError(
            codes.E_CONFIG_INVALID, ["config.gvba.json debe ser un objeto JSON"]
        )

    schema = data.get("schema_version")
    if schema != SCHEMA_VERSION:
        raise ConfigError(
            codes.E_SCHEMA_VERSION_MISMATCH,
            [
                f"schema_version incompatible: {schema!r} "
                f"(esperado {SCHEMA_VERSION!r})"
            ],
        )

    errors: list[str] = []

    # -- project -------------------------------------------------------------
    project = data.get("project")
    if not isinstance(project, dict):
        errors.append("falta el objeto 'project'")
        project = {}
    name = project.get("name")
    if not _type_ok(name, str) or not str(name or "").strip():
        errors.append("project.name debe ser una cadena no vacía")
        name = ""
    version = project.get("version")
    if not _type_ok(version, str) or not _SEMVER.match(str(version or "")):
        if "version" in project:
            errors.append(
                f"project.version debe ser SemVer MAJOR.MINOR.PATCH: {version!r}"
            )
        else:
            errors.append("falta project.version (SemVer)")
        version = "0.0.1"
    description = project.get("description", "")
    if not _type_ok(description, str):
        errors.append("project.description debe ser una cadena")
        description = ""

    # -- office --------------------------------------------------------------
    office = data.get("office")
    if not isinstance(office, dict):
        errors.append("falta el objeto 'office'")
        office = {}
    app_value = office.get("application")
    try:
        application = Application(str(app_value))
    except ValueError:
        errors.append(
            f"office.application debe ser 'excel' o 'word': {app_value!r}"
        )
        application = Application.EXCEL
    document = office.get("document", "")
    if not _type_ok(document, str):
        errors.append("office.document debe ser una cadena")
        document = ""

    # -- paths ---------------------------------------------------------------
    paths_obj = data.get("paths")
    if not isinstance(paths_obj, dict):
        errors.append("falta el objeto 'paths'")
        paths_obj = {}
    source_value = paths_obj.get("source", "./src")
    backups_value = paths_obj.get("backups", "./backups")
    logs_value = paths_obj.get("logs", "./logs")
    for label, val in (
        ("paths.source", source_value),
        ("paths.backups", backups_value),
        ("paths.logs", logs_value),
    ):
        if not _type_ok(val, str) or not str(val).strip():
            errors.append(f"{label} debe ser una cadena no vacía")

    # -- sync ----------------------------------------------------------------
    sync_obj = data.get("sync")
    if not isinstance(sync_obj, dict):
        errors.append("falta el objeto 'sync'")
        sync_obj = {}
    sync = SyncConfig(
        backup_before_push=_req_bool(sync_obj, "backup_before_push", True, errors, "sync."),
        backup_before_pull=_req_bool(sync_obj, "backup_before_pull", True, errors, "sync."),
        conflict_policy=_req_enum(
            sync_obj, "conflict_policy", {"abort"}, "abort", errors, "sync."
        ),
        delete_missing_components=_req_bool(
            sync_obj, "delete_missing_components", False, errors, "sync."
        ),
        adoption_policy=_req_enum(
            sync_obj, "adoption_policy", {"all", "existing_only"}, "all", errors, "sync."
        ),
        source_line_endings=_req_enum(
            sync_obj,
            "source_line_endings",
            {"preserve", "lf", "crlf"},
            "preserve",
            errors,
            "sync.",
        ),
    )

    # -- backup --------------------------------------------------------------
    backup_obj = data.get("backup")
    if not isinstance(backup_obj, dict):
        errors.append("falta el objeto 'backup'")
        backup_obj = {}
    backup_enabled = _req_bool(backup_obj, "enabled", True, errors, "backup.")
    retain = backup_obj.get("retain_operations")
    if not _type_ok(retain, int) or int(retain) < 1:
        errors.append("backup.retain_operations debe ser un entero >= 1")
        retain = 20
    backup = BackupPolicy(enabled=backup_enabled, retain_operations=int(retain))

    if errors:
        raise ConfigError(codes.E_CONFIG_INVALID, errors)

    # -- rutas resueltas contra la raíz (§7.3.3) -----------------------------
    source = paths_mod.resolve_relative(root, source_value)
    backups = paths_mod.resolve_relative(root, backups_value)
    logs = paths_mod.resolve_relative(root, logs_value)
    try:
        paths_mod.assert_internal_paths_within_root(
            root,
            {"source": source, "backups": backups, "logs": logs},
        )
    except fs.PathEscape as exc:
        raise ConfigError(codes.E_PATH_ESCAPE, [str(exc)]) from exc

    # -- extensión/aplicación coherentes (§8.3) -----------------------------
    doc_path, _missing = _resolve_document_static(root, document)
    if doc_path is not None:
        ext = doc_path.suffix.lower()
        if ext and ext not in _APP_EXTENSIONS[application]:
            raise ConfigError(
                codes.E_EXTENSION_MISMATCH,
                [
                    f"extensión {ext} incoherente con office.application="
                    f"{application.value} (permitidas: "
                    f"{sorted(_APP_EXTENSIONS[application])})"
                ],
            )

    return Config(
        schema_version=SCHEMA_VERSION,
        name=str(name),
        version=str(version),
        description=str(description),
        application=application,
        document_raw=str(document),
        source_value=str(source_value),
        backups_value=str(backups_value),
        logs_value=str(logs_value),
        sync=sync,
        backup=backup,
        root=Path(root),
        source=source,
        backups=backups,
        logs=logs,
        raw=data,
    )


def _resolve_document_static(root: Path, document: str) -> tuple[Path | None, list[str]]:
    """Resolución sin validar (para coherencia de extensión en carga)."""
    value = document.strip()
    if not value:
        return None, []
    dotenv = _load_dotenv(root / ".env")
    missing: list[str] = []

    def repl(match: re.Match[str]) -> str:
        var = match.group(1)
        env = os_environ()
        if var in env:
            return env[var]
        if var in dotenv:
            return dotenv[var]
        missing.append(var)
        return match.group(0)

    expanded = _ENV_REF.sub(repl, value)
    if missing:
        return None, sorted(set(missing))
    p = Path(expanded)
    if not p.is_absolute():
        p = root / p
    return fs.normalize(p), []


def _req_bool(obj: dict, key: str, default: bool, errors: list[str], prefix: str = "") -> bool:
    label = f"{prefix}{key}"
    if key not in obj:
        errors.append(f"falta {label}")
        return default
    value = obj[key]
    if not isinstance(value, bool):
        errors.append(f"{label} debe ser booleano")
        return default
    return value


def _req_enum(obj: dict, key: str, allowed: set[str], default: str, errors: list[str], prefix: str = "") -> str:
    label = f"{prefix}{key}"
    if key not in obj:
        errors.append(f"falta {label}")
        return default
    value = obj[key]
    if not isinstance(value, str) or value not in allowed:
        errors.append(f"{label} debe ser uno de {sorted(allowed)}: {value!r}")
        return default
    return value
