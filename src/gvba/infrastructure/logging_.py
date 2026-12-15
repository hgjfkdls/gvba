"""Logging estructurado JSONL por ejecución (§24).

Ruta: ``logs/YYYY-MM-DD/<timestamp>_<command>_<operation_id|noid>.jsonl``.

Los logs JSONL están **fuera del contrato estable**: son solo diagnóstico y su
formato puede evolucionar sin incrementar ``schema_version`` (§24). Nunca se
registran contraseñas, contenido completo de módulos, variables de entorno no
usadas, valores del archivo ``.env`` ni datos binarios ``.frx``.
"""

from __future__ import annotations

import json
import traceback
from pathlib import Path
from typing import Any

from gvba import __version__
from gvba.infrastructure import fs

# Eventos normativos (§24).
EV_OPERATION_STARTED = "operation.started"
EV_VALIDATION_FAILED = "validation.failed"
EV_PLAN_CREATED = "plan.created"
EV_BACKUP_CREATED = "backup.created"
EV_STAGING_COMPLETED = "staging.completed"
EV_VERIFICATION_COMPLETED = "verification.completed"
EV_COMMIT_STARTED = "commit.started"
EV_COMMIT_COMPLETED = "commit.completed"
EV_STATE_UPDATED = "state.updated"
EV_OPERATION_COMPLETED = "operation.completed"
EV_OPERATION_RECOVERY_REQUIRED = "operation.recovery_required"

#: Claves que jamás se registran (§24).
_DENY_KEYS = frozenset(
    {
        "password",
        "passwd",
        "secret",
        "token",
        "env",
        "dotenv",
        "environment_values",
        "frx_bytes",
        "content",
        "code",
    }
)

_MAX_STR = 2000


def _sanitize(value: Any, *, depth: int = 0) -> Any:
    if depth > 6:
        return "<truncated>"
    if isinstance(value, dict):
        return {
            k: ("<redacted>" if str(k).lower() in _DENY_KEYS else _sanitize(v, depth=depth + 1))
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_sanitize(v, depth=depth + 1) for v in value[:50]]
    if isinstance(value, bytes):
        return f"<bytes:{len(value)}>"
    if isinstance(value, str) and len(value) > _MAX_STR:
        return value[:_MAX_STR] + "…<truncated>"
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:_MAX_STR]


class RunLogger:
    """Logger JSONL de una ejecución; ``logger=None`` cuando no hay proyecto."""

    def __init__(
        self,
        logs_dir: Path | None,
        command: str,
        operation_id: str | None = None,
        *,
        project_root: Path | None = None,
        verbose: bool = False,
    ) -> None:
        self.command = command
        self.operation_id = operation_id
        self.project_root = project_root
        self.verbose = verbose
        self._path: Path | None = None
        self._fh = None
        if logs_dir is not None:
            self._open(logs_dir)

    def _open(self, logs_dir: Path) -> None:
        day = fs.utc_now().strftime("%Y-%m-%d")
        stamp = fs.utc_now().strftime("%Y%m%dT%H%M%S.%f")[:-3] + "Z"
        op = self.operation_id or "noid"
        directory = logs_dir / day
        try:
            directory.mkdir(parents=True, exist_ok=True)
            self._path = directory / f"{stamp}_{self.command}_{op}.jsonl"
            self._fh = open(self._path, "a", encoding="utf-8")
        except OSError:
            self._path = None
            self._fh = None

    @property
    def path(self) -> Path | None:
        return self._path

    def emit(
        self,
        level: str,
        event: str,
        message: str,
        *,
        phase: str | None = None,
        component_id: str | None = None,
        duration_ms: float | None = None,
        error_code: str | None = None,
        exception: BaseException | None = None,
        **fields: Any,
    ) -> None:
        if self._fh is None:
            return
        record: dict[str, Any] = {
            "timestamp_utc": fs.utc_now_iso(),
            "level": level,
            "event": event,
            "message": message,
            "tool_version": __version__,
            "os": fs.platform.system() if hasattr(fs, "platform") else "Windows",
            "command": self.command,
            "operation_id": self.operation_id,
            "project": str(self.project_root) if self.project_root else None,
            "phase": phase,
            "component_id": component_id,
            "duration_ms": duration_ms,
            "error_code": error_code,
        }
        if exception is not None:
            record["exception"] = {
                "type": type(exception).__name__,
                "message": str(exception)[:500],
                "traceback": "".join(
                    traceback.format_exception(type(exception), exception, exception.__traceback__)
                )[-4000:],
            }
        for key, value in fields.items():
            if key.lower() in _DENY_KEYS:
                continue
            record[key] = value
        try:
            self._fh.write(
                json.dumps(_sanitize(record), ensure_ascii=False) + "\n"
            )
            self._fh.flush()
        except (OSError, ValueError):
            pass

    def info(self, event: str, message: str, **kw: Any) -> None:
        self.emit("info", event, message, **kw)

    def warning(self, event: str, message: str, **kw: Any) -> None:
        self.emit("warning", event, message, **kw)

    def error(self, event: str, message: str, **kw: Any) -> None:
        self.emit("error", event, message, **kw)

    def close(self) -> None:
        if self._fh is not None:
            try:
                self._fh.close()
            except OSError:
                pass
            self._fh = None

    def __enter__(self) -> "RunLogger":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
