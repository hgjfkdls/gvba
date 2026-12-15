"""Validación estructural y operacional (§8.5, §22.5).

Sin ``--operational``: validación estructural (sin Office). Con la opción:
incluye Office, documento, seguridad y acceso VBProject. ``validate`` reporta
**todos** los problemas detectados y termina con el código de mayor
precedencia (§23.2).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from gvba.application.config import Config, ConfigError, load_config
from gvba.application.inventory import build_source_inventory
from gvba.domain import codes
from gvba.infrastructure.journal_store import JournalStore
from gvba.infrastructure.locks import LockError, LockManager
from gvba.infrastructure.persistence import StateStatus, StateStore

#: Mapeo código de problema → código de salida (§23.2, mapeo por comando).
_ISSUE_EXIT: dict[str, int] = {
    codes.E_CONFIG_MISSING: 3,
    codes.E_CONFIG_INVALID: 3,
    codes.E_PATH_ESCAPE: 3,
    codes.E_EXTENSION_MISMATCH: 3,
    codes.E_SEMVER_INVALID: 3,
    codes.E_INVALID_ARTIFACT: 3,
    codes.E_IDENTITY_ERROR: 3,
    codes.E_ENV_UNDEFINED: 4,
    codes.E_DOCUMENT_MISSING: 4,
    codes.E_OFFICE_NOT_AVAILABLE: 4,
    codes.E_DOCUMENT_LOCKED: 7,
    codes.E_DOCUMENT_READONLY: 7,
    codes.E_VBA_ACCESS_DENIED: 8,
    codes.E_PROJECT_PROTECTED: 8,
    codes.E_RECOVERY_PENDING: 10,
    codes.E_STATE_CORRUPT: 11,
    codes.E_STATE_VERSION_MISMATCH: 11,
    codes.E_STATE_CONFIG_MISMATCH: 11,
    codes.E_SCHEMA_VERSION_MISMATCH: 11,
    codes.E_LOCKED: 12,
}

_REQUIRED_DIRS = [
    "src",
    "src/modules",
    "src/classes",
    "src/forms",
    "src/documents",
    "backups",
    "backups/versions",
    "backups/operations",
    "logs",
    "scripts",
    ".gvba",
    ".gvba/operations",
    ".gvba/staging",
    ".gvba/locks",
]

_REQUIRED_FILES = ["README.md", ".gitignore"]


@dataclass
class Issue:
    code: str
    message: str
    severity: str = "error"
    path: str | None = None

    @property
    def exit_code(self) -> int | None:
        if self.severity != "error":
            return None
        return _ISSUE_EXIT.get(self.code)

    def to_json(self) -> dict:
        data = {"code": self.code, "severity": self.severity, "message": self.message}
        if self.path:
            data["path"] = self.path
        return data


def validate_structural(root: Path) -> tuple[Config | None, list[Issue]]:
    """Validación estructural completa sin Office (§8.5)."""
    issues: list[Issue] = []

    config: Config | None = None
    try:
        config = load_config(root)
    except ConfigError as exc:
        severity = "error"
        for message in exc.messages:
            issues.append(Issue(code=exc.code, message=message, severity=severity))
        return None, issues

    # Estructura mínima presente (§7.1).
    for rel in _REQUIRED_DIRS:
        if not (root / rel).is_dir():
            issues.append(
                Issue(
                    code=codes.E_CONFIG_INVALID,
                    message=f"falta el directorio obligatorio {rel}/ (§7.1)",
                    path=rel,
                )
            )
    for rel in _REQUIRED_FILES:
        if not (root / rel).exists():
            issues.append(
                Issue(
                    code=codes.E_CONFIG_INVALID,
                    message=f"falta el archivo obligatorio {rel} (§7.1)",
                    path=rel,
                )
            )

    # Estado real: ok | missing | corrupt | stale (§11.3) sin abortar.
    store = StateStore(root)
    loaded = store.load(config.project_fingerprint())
    if loaded.status is StateStatus.CORRUPT:
        issues.append(
            Issue(
                code=loaded.error_code or codes.E_STATE_CORRUPT,
                message=loaded.error_message or "state.json corrupto",
                path=".gvba/state.json",
            )
        )
    elif loaded.status is StateStatus.STALE:
        issues.append(
            Issue(
                code=loaded.error_code or codes.E_STATE_CONFIG_MISMATCH,
                message=loaded.error_message or "state.json desajustado",
                path=".gvba/state.json",
            )
        )
    elif loaded.status is StateStatus.MISSING:
        issues.append(
            Issue(
                code=codes.W_STATE_MISSING,
                message="state.json ausente: flujo de bootstrap (§14)",
                severity="warning",
                path=".gvba/state.json",
            )
        )

    # Artefactos de src/: inválidos, duplicados o con nombre erróneo.
    _source, source_diags = build_source_inventory(root, config)
    for diag in source_diags:
        issues.append(
            Issue(
                code=diag.code,
                message=diag.message,
                severity=diag.severity if diag.severity == "error" else "warning",
                path=diag.path,
            )
        )

    return config, issues


def validate_operational(
    root: Path,
    config: Config,
    issues: list[Issue],
    *,
    adapter=None,
    wait_locks: float = 0.0,
) -> None:
    """Añade las precondiciones operacionales (§8.5). Modifica ``issues``."""
    document, missing_vars = config.resolve_document()

    # Variables de entorno resueltas (§8.3): nunca cadena vacía.
    if missing_vars:
        issues.append(
            Issue(
                code=codes.E_ENV_UNDEFINED,
                message=(
                    "variable(s) de entorno sin resolver en office.document: "
                    + ", ".join(missing_vars)
                ),
            )
        )

    # Documento resuelto, existente y accesible.
    if document is None:
        if not missing_vars:
            issues.append(
                Issue(
                    code=codes.E_DOCUMENT_MISSING,
                    message=(
                        "office.document vacío; use `gvba set-document <ruta>` "
                        "antes de operaciones Office"
                    ),
                )
            )
    elif not document.exists():
        issues.append(
            Issue(
                code=codes.E_DOCUMENT_MISSING,
                message=f"el documento {document} no existe",
            )
        )
    else:
        # Oficina instalada y automatizable + acceso VBProject + estado doc.
        if adapter is None:
            from gvba.infrastructure.office import get_adapter

            adapter = get_adapter(config.application)
        try:
            adapter.check_office()
        except Exception as exc:  # OfficeNotAvailable u otro
            issues.append(
                Issue(
                    code=getattr(exc, "code", codes.E_OFFICE_NOT_AVAILABLE),
                    message=str(exc),
                )
            )
            return
        try:
            adapter.check_vba_access(document)
        except Exception as exc:
            issues.append(
                Issue(
                    code=getattr(exc, "code", codes.E_VBA_ACCESS_DENIED),
                    message=str(exc),
                )
            )
        try:
            state = adapter.probe_document(document)
            if state.is_open or state.locked:
                issues.append(
                    Issue(
                        code=codes.E_DOCUMENT_LOCKED,
                        message=f"el documento {document} está abierto o bloqueado (§20.2)",
                    )
                )
            if state.readonly:
                issues.append(
                    Issue(
                        code=codes.E_DOCUMENT_READONLY,
                        message=f"el documento {document} es de solo lectura",
                    )
                )
        except Exception as exc:
            issues.append(
                Issue(
                    code=getattr(exc, "code", codes.E_DOCUMENT_LOCKED),
                    message=str(exc),
                )
            )

    # Sin otra operación activa: probe del lock de proyecto (§19).
    manager = LockManager(
        root,
        command="validate",
        operation_id=None,
        document=document,
        wait_seconds=wait_locks,
    )
    try:
        manager.acquire()
        manager.release()
    except LockError as exc:
        issues.append(Issue(code=codes.E_LOCKED, message=str(exc)))

    # Sin recuperación pendiente (§11.3, §18.3).
    pending = JournalStore(root).pending()
    if pending:
        journal = pending[0]
        issues.append(
            Issue(
                code=codes.E_RECOVERY_PENDING,
                message=(
                    f"journal incompleto {journal.operation_id} en fase "
                    f"{journal.phase.value}; ejecute `gvba recover`"
                ),
            )
        )
