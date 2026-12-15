"""Fases y modelo del journal de operaciones (§13, §18).

El journal es durable: se crea al inicio de cada mutación y registra cada
fase. Un journal no terminal indica una operación interrumpida que ``recover``
debe diagnosticar antes de permitir otra mutación.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class OperationPhase(str, Enum):
    IDLE = "IDLE"
    ACQUIRING_LOCK = "ACQUIRING_LOCK"
    RECOVERY_CHECK = "RECOVERY_CHECK"
    DISCOVERING = "DISCOVERING"
    VALIDATING = "VALIDATING"
    PLANNING = "PLANNING"
    BLOCKED = "BLOCKED"
    READY = "READY"
    BACKING_UP = "BACKING_UP"
    STAGING = "STAGING"
    APPLYING = "APPLYING"
    VERIFYING = "VERIFYING"
    COMMITTING = "COMMITTING"
    UPDATING_STATE = "UPDATING_STATE"
    COMPLETED = "COMPLETED"
    ABORTED = "ABORTED"
    RECOVERY_REQUIRED = "RECOVERY_REQUIRED"
    ROLLED_BACK = "ROLLED_BACK"


#: Fases que finalizan una operación sin dejar recuperación pendiente.
TERMINAL_PHASES: frozenset[OperationPhase] = frozenset(
    {
        OperationPhase.COMPLETED,
        OperationPhase.ABORTED,
        OperationPhase.ROLLED_BACK,
    }
)

JOURNAL_SCHEMA_VERSION = "1.0"


@dataclass
class JournalRecord:
    """Contenido mínimo del journal (§18.2)."""

    operation_id: str
    command: str
    tool_version: str
    started_at_utc: str
    updated_at_utc: str
    phase: OperationPhase
    pid: int
    user: str
    machine: str
    project_root: str
    document_path: str | None = None
    intent: dict[str, Any] = field(default_factory=dict)
    fingerprints: dict[str, Any] = field(default_factory=dict)
    plan: list[dict[str, Any]] | None = None
    manifest: list[dict[str, Any]] | None = None
    backup: dict[str, Any] | None = None
    completed_steps: list[str] = field(default_factory=list)
    verification: dict[str, Any] | None = None
    result: dict[str, Any] | None = None
    error: dict[str, Any] | None = None
    journal_schema_version: str = JOURNAL_SCHEMA_VERSION

    @property
    def is_terminal(self) -> bool:
        return self.phase in TERMINAL_PHASES

    def to_json(self) -> dict[str, Any]:
        return {
            "journal_schema_version": self.journal_schema_version,
            "operation_id": self.operation_id,
            "command": self.command,
            "tool_version": self.tool_version,
            "started_at_utc": self.started_at_utc,
            "updated_at_utc": self.updated_at_utc,
            "phase": self.phase.value,
            "pid": self.pid,
            "user": self.user,
            "machine": self.machine,
            "project_root": self.project_root,
            "document_path": self.document_path,
            "intent": self.intent,
            "fingerprints": self.fingerprints,
            "plan": self.plan,
            "manifest": self.manifest,
            "backup": self.backup,
            "completed_steps": self.completed_steps,
            "verification": self.verification,
            "result": self.result,
            "error": self.error,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "JournalRecord":
        if not isinstance(data, dict):
            raise ValueError("journal no es un objeto JSON")
        version = data.get("journal_schema_version")
        if version != JOURNAL_SCHEMA_VERSION:
            raise ValueError(f"journal_schema_version incompatible: {version!r}")
        try:
            phase = OperationPhase(data["phase"])
        except (KeyError, ValueError) as exc:
            raise ValueError(f"fase de journal inválida: {data.get('phase')!r}") from exc
        return cls(
            operation_id=data["operation_id"],
            command=data.get("command", ""),
            tool_version=data.get("tool_version", ""),
            started_at_utc=data.get("started_at_utc", ""),
            updated_at_utc=data.get("updated_at_utc", ""),
            phase=phase,
            pid=int(data.get("pid", 0)),
            user=data.get("user", ""),
            machine=data.get("machine", ""),
            project_root=data.get("project_root", ""),
            document_path=data.get("document_path"),
            intent=data.get("intent") or {},
            fingerprints=data.get("fingerprints") or {},
            plan=data.get("plan"),
            manifest=data.get("manifest"),
            backup=data.get("backup"),
            completed_steps=list(data.get("completed_steps") or []),
            verification=data.get("verification"),
            result=data.get("result"),
            error=data.get("error"),
            journal_schema_version=version,
        )
