"""Almacenamiento durable del journal de operaciones (§18).

``.gvba/operations/<operation_id>.json`` — se escribe en cada avance de fase
para que la recuperación pueda clasificar el estado real de una operación
interrumpida (§18.3).
"""

from __future__ import annotations

from pathlib import Path

from gvba.domain.journal import JournalRecord, OperationPhase, TERMINAL_PHASES
from gvba.infrastructure import fs


class JournalCorrupt(Exception):
    """Journal ilegible o con versión incompatible (→ exit 11 en diagnóstico)."""


class JournalStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.dir = self.root / ".gvba" / "operations"

    def path_for(self, operation_id: str) -> Path:
        return self.dir / f"{operation_id}.json"

    def save(self, record: JournalRecord) -> None:
        record.updated_at_utc = fs.utc_now_iso()
        self.dir.mkdir(parents=True, exist_ok=True)
        fs.atomic_write_json(self.path_for(record.operation_id), record.to_json())

    def begin(self, record: JournalRecord) -> JournalRecord:
        self.save(record)
        return record

    def advance(
        self, record: JournalRecord, phase: OperationPhase, **fields: object
    ) -> None:
        record.phase = phase
        for key, value in fields.items():
            setattr(record, key, value)
        self.save(record)

    def step(self, record: JournalRecord, step: str) -> None:
        record.completed_steps.append(step)
        self.save(record)

    def complete(self, record: JournalRecord, result: dict) -> None:
        record.result = result
        record.phase = OperationPhase.COMPLETED
        self.save(record)

    def load(self, operation_id: str) -> JournalRecord:
        path = self.path_for(operation_id)
        try:
            data = fs.read_json(path)
        except fs.JsonCorrupt as exc:
            raise JournalCorrupt(str(exc)) from exc
        try:
            return JournalRecord.from_json(data)
        except ValueError as exc:
            raise JournalCorrupt(str(exc)) from exc

    def list_all(self) -> list[JournalRecord]:
        if not self.dir.exists():
            return []
        records: list[JournalRecord] = []
        for path in sorted(self.dir.glob("*.json")):
            try:
                records.append(self.load(path.stem))
            except JournalCorrupt:
                continue
        return records

    def pending(self) -> list[JournalRecord]:
        """Journals no terminales: operación interrumpida pendiente (§18.3)."""
        return [r for r in self.list_all() if r.phase not in TERMINAL_PHASES]

    def has_pending(self) -> bool:
        """¿Existe algún journal sin terminar? (§19: inspección de stale)."""
        if not self.dir.exists():
            return False
        for path in self.dir.glob("*.json"):
            try:
                rec = self.load(path.stem)
            except JournalCorrupt:
                # Un journal ilegible también exige atención antes de mutar.
                return True
            if rec.phase not in TERMINAL_PHASES:
                return True
        return False

    def latest_terminal(self) -> JournalRecord | None:
        """Última operación completada (para ``last_successful_operation``, §11.2)."""
        candidates = [
            r
            for r in self.list_all()
            if r.phase is OperationPhase.COMPLETED
        ]
        if not candidates:
            return None
        return sorted(candidates, key=lambda r: r.updated_at_utc)[-1]
