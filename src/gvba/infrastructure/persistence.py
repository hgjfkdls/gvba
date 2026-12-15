"""Persistencia de ``.gvba/state.json`` (§11).

Estado real ``ok | missing | corrupt | stale`` reportado por ``status`` y
``validate`` sin abortar el diagnóstico (§11.3). Las mutaciones aplican la
política estricta: nunca bootstrap ante estado corrupto o incompatible.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

from gvba.domain import codes
from gvba.domain.state_model import ProjectState, StateVersionError
from gvba.infrastructure import fs


class StateStatus(str, Enum):
    OK = "ok"
    MISSING = "missing"
    CORRUPT = "corrupt"
    STALE = "stale"


@dataclass
class LoadedState:
    status: StateStatus
    path: Path
    state: ProjectState | None = None
    error_code: str | None = None
    error_message: str | None = None

    @property
    def usable(self) -> bool:
        return self.status in (StateStatus.OK, StateStatus.STALE, StateStatus.MISSING)


class StateFatal(Exception):
    """Estado que impide mutar: corrupto, incompatible o desajustado (→ exit 11)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class StateStore:
    """``IStateStore``: carga y guardado atómico del estado (§6.3)."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.path = self.root / ".gvba" / "state.json"
        self.operations_dir = self.root / ".gvba" / "operations"

    def load(self, project_fingerprint: str | None = None) -> LoadedState:
        """Carga y clasifica el estado (§11.3): ok | missing | corrupt | stale."""
        if not self.path.exists():
            return LoadedState(status=StateStatus.MISSING, path=self.path)
        try:
            data = fs.read_json(self.path)
        except fs.JsonCorrupt as exc:
            return LoadedState(
                status=StateStatus.CORRUPT,
                path=self.path,
                error_code=codes.E_STATE_CORRUPT,
                error_message=str(exc),
            )
        try:
            state = ProjectState.from_json(data)
        except StateVersionError as exc:
            return LoadedState(
                status=StateStatus.CORRUPT
                if exc.code == codes.E_STATE_CORRUPT
                else StateStatus.CORRUPT,
                path=self.path,
                error_code=exc.code,
                error_message=exc.detail,
            )
        if (
            project_fingerprint is not None
            and state.project_fingerprint is not None
            and state.project_fingerprint != project_fingerprint
        ):
            return LoadedState(
                status=StateStatus.STALE,
                path=self.path,
                state=state,
                error_code=codes.E_STATE_CONFIG_MISMATCH,
                error_message=(
                    "project_fingerprint desajustado: la configuración identitaria "
                    "cambió desde la última sincronización (§11.5)"
                ),
            )
        return LoadedState(status=StateStatus.OK, path=self.path, state=state)

    def load_for_mutation(self, project_fingerprint: str | None) -> ProjectState | None:
        """Política estricta para mutaciones (§11.3).

        Returns:
            El estado utilizable, o ``None`` si falta (bootstrap permitido, §14).

        Raises:
            StateFatal: estado corrupto, versión incompatible o fingerprint
            desajustado. **Nunca** se hace bootstrap en estos casos (→ exit 11).
        """
        loaded = self.load(project_fingerprint)
        if loaded.status is StateStatus.MISSING:
            return None
        if loaded.status in (StateStatus.CORRUPT, StateStatus.STALE):
            self.archive(
                reason="corrupt"
                if loaded.error_code != codes.E_STATE_CONFIG_MISMATCH
                else "invalidated"
            )
            raise StateFatal(
                loaded.error_code or codes.E_STATE_CORRUPT,
                (loaded.error_message or "estado inválido")
                + f"; copia archivada y estado original retirado en "
                f"{self.operations_dir}"
                + ". La siguiente operación podrá hacer bootstrap consciente "
                "(§14); si prefiere restaurarlo, recópielo desde el archivo.",
            )
        return loaded.state

    def save_atomically(self, state: ProjectState) -> None:
        """Escritura atómica; solo después de commit y verificación (§11.3)."""
        fs.atomic_write_json(self.path, state.to_json())

    def archive(self, *, reason: str, extra: dict[str, Any] | None = None) -> Path:
        """Archiva el estado actual en ``.gvba/operations/`` (§11.3, §22.4).

        - ``corrupt`` → ``state-corrupt-<timestamp>_<uuid>.json``
        - ``invalidated`` → ``state-invalidated-<timestamp>_<uuid>.json``
          con envoltura ``{"reason", "previous_document", "archived_at_utc", "state"}``.
        """
        import uuid

        self.operations_dir.mkdir(parents=True, exist_ok=True)
        stamp = fs.utc_stamp()
        uid = uuid.uuid4().hex[:8]
        if reason == "corrupt":
            name = f"state-corrupt-{stamp}_{uid}.json"
            payload: dict[str, Any] = {
                "archived_at_utc": fs.utc_now_iso(),
                "raw": None,
            }
            try:
                payload["raw"] = fs.read_json(self.path)
            except fs.JsonCorrupt as exc:
                payload["error"] = str(exc)
        else:
            name = f"state-invalidated-{stamp}_{uid}.json"
            payload = {
                "reason": (extra or {}).get("reason", "document_changed"),
                "previous_document": (extra or {}).get("previous_document"),
                "archived_at_utc": fs.utc_now_iso(),
                "state": None,
            }
            try:
                payload["state"] = fs.read_json(self.path)
            except fs.JsonCorrupt as exc:
                payload["error"] = str(exc)
        if extra:
            payload.update({k: v for k, v in extra.items() if k != "state"})
        out = self.operations_dir / name
        fs.atomic_write_json(out, payload)
        # Se RETIRA el original (se mueve al archivo): tras archivar, el
        # estado deja de estar disponible para que la siguiente operación
        # pueda hacer un bootstrap consciente (§11.3, §22.4 "exige un nuevo
        # bootstrap"). Si el retiro falla, el estado permanece y la próxima
        # operación sigue fallando con 11 (dirección segura).
        try:
            fs.win_long(self.path).unlink(missing_ok=True)
        except OSError:
            pass
        return out
