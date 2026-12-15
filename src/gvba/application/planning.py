"""Algoritmo normativo de ``status`` y planificación (§15, §12).

Unifica por ``component_id`` las identidades de B (base), S (fuente) y O
(Office), clasifica cada componente con las tablas de la sección 12 y
construye los planes ``push``/``pull`` sin modificar estado.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from gvba.application.config import Config
from gvba.application.inventory import Diagnostic, build_source_inventory
from gvba.domain import codes
from gvba.domain.canonical import hash_office_component, hash_source_artifact
from gvba.domain.components import (
    ComponentIdentity,
    ComponentTriple,
    OfficeInventory,
    ReferenceInfo,
    SourceArtifact,
)
from gvba.domain.states import (
    ComponentState,
    Direction,
    DirectionPolicy,
    adoptable,
    classify,
    decide,
    is_in_scope,
)
from gvba.domain.state_model import ProjectState, StateComponentRecord
from gvba.infrastructure.persistence import StateStatus, StateStore


# ---------------------------------------------------------------------------
# Clasificación
# ---------------------------------------------------------------------------

@dataclass
class ClassifiedComponent:
    triple: ComponentTriple
    state: ComponentState
    in_scope: bool
    tracked: bool
    base_hash: str | None = None
    source_hash: str | None = None
    office_hash: str | None = None

    @property
    def component_id(self) -> str:
        return self.triple.component_id

    @property
    def identity(self) -> ComponentIdentity:
        return self.triple.identity


@dataclass
class Classification:
    components: list[ClassifiedComponent] = field(default_factory=list)
    diagnostics: list[Diagnostic] = field(default_factory=list)
    references: list[ReferenceInfo] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        result: dict[str, int] = {}
        for comp in self.components:
            result[comp.state.value] = result.get(comp.state.value, 0) + 1
        return dict(sorted(result.items()))

    def by_state(self, *states: ComponentState) -> list[ClassifiedComponent]:
        wanted = set(states)
        return [c for c in self.components if c.state in wanted]

    @property
    def unmanaged(self) -> list[ClassifiedComponent]:
        return self.by_state(ComponentState.UNMANAGED)

    @property
    def has_identity_errors(self) -> bool:
        return bool(
            self.by_state(
                ComponentState.IDENTITY_ERROR,
                ComponentState.INVALID_ARTIFACT,
                ComponentState.UNSUPPORTED,
            )
        )


def classify_components(
    source: dict[str, SourceArtifact],
    office: OfficeInventory | None,
    state: ProjectState | None,
    config: Config,
) -> Classification:
    """Une B, S y O por ``component_id`` y clasifica (§15, pasos 8-12)."""
    office_components = {
        c.identity.component_id: c for c in (office.components if office else [])
    }
    base_records = dict(state.components) if state else {}

    all_ids = set(base_records) | set(source) | set(office_components)
    result = Classification(references=list(office.references) if office else [])

    for cid in sorted(all_ids):
        artifact = source.get(cid)
        office_comp = office_components.get(cid)
        base_rec = base_records.get(cid)
        identity = (
            artifact.identity
            if artifact is not None
            else office_comp.identity
            if office_comp is not None
            else _identity_from_base(cid, base_rec, config)
        )
        if identity is None:
            continue

        triple = ComponentTriple(
            identity=identity,
            base=base_rec,
            source=artifact,
            office=office_comp,
        )

        base_hash = base_rec.base_hash if base_rec else None
        source_hash = hash_source_artifact(artifact) if artifact else None
        office_hash = hash_office_component(office_comp) if office_comp else None

        # Overrides por artefacto inválido o identidad duplicada (§9.2, §12.2).
        if artifact is not None and artifact.invalid:
            state_value = ComponentState.INVALID_ARTIFACT
        elif artifact is not None and artifact.duplicate_identity:
            state_value = ComponentState.IDENTITY_ERROR
        else:
            state_value = classify(base_hash, source_hash, office_hash)
            if not adoptable(
                state_value,
                adoption_policy=config.sync.adoption_policy,
                in_base=base_rec is not None,
                in_source=artifact is not None and artifact.present,
            ):
                state_value = ComponentState.UNMANAGED

        in_base = base_rec is not None
        in_source = artifact is not None and artifact.present
        in_office = office_comp is not None
        tracked = in_base or in_source
        in_scope = is_in_scope(
            in_base=in_base,
            in_source=in_source,
            in_office=in_office,
            adoption_policy=config.sync.adoption_policy,
        )

        classified = ClassifiedComponent(
            triple=triple,
            state=state_value,
            in_scope=in_scope,
            tracked=tracked,
            base_hash=base_hash,
            source_hash=source_hash,
            office_hash=office_hash,
        )
        result.components.append(classified)

        if state_value is ComponentState.UNMANAGED and in_office:
            result.diagnostics.append(
                Diagnostic(
                    code=codes.W_UNMANAGED_COMPONENT,
                    message=(
                        f"componente fuera de alcance en Office (no administrado, "
                        f"política {config.sync.adoption_policy}): nunca se modifica"
                    ),
                    component_id=cid,
                )
            )
        if artifact is not None and artifact.invalid and artifact.invalid_reason:
            result.diagnostics.append(
                Diagnostic(
                    code=codes.E_INVALID_ARTIFACT,
                    message=artifact.invalid_reason,
                    component_id=cid,
                    path=artifact.rel_path,
                    severity="error",
                )
            )

    # Referencias rotas: solo diagnóstico, nunca se modifican (§9.6).
    for ref in result.references:
        if ref.broken or not ref.resolved:
            result.diagnostics.append(
                Diagnostic(
                    code=codes.W_BROKEN_REFERENCE,
                    message=(
                        f"Referencia rota: {ref.name}"
                        + (f" ({ref.guid})" if ref.guid else "")
                    ),
                )
            )
    return result


def _identity_from_base(
    cid: str, rec: StateComponentRecord | None, config: Config
) -> ComponentIdentity | None:
    if rec is None:
        return None
    from gvba.domain.components import ComponentKind

    try:
        return ComponentIdentity(
            application=config.application,
            kind=ComponentKind(rec.kind),
            internal_name=rec.internal_name,
            office_object_id=rec.office_object_id,
        )
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Planificación
# ---------------------------------------------------------------------------

@dataclass
class PlanItem:
    component_id: str
    identity: ComponentIdentity
    state: ComponentState
    action: str | None
    risk: str = "low"
    requires_confirmation: bool = False
    blocking_reason: str | None = None
    new_base_hash: str | None = None
    base_hash: str | None = None
    source_hash: str | None = None
    office_hash: str | None = None
    source_path: str | None = None

    @property
    def blocked(self) -> bool:
        return self.blocking_reason is not None

    def to_json(self) -> dict:
        data = {
            "component_id": self.component_id,
            "state": self.state.value,
            "action": self.action,
            "risk": self.risk,
        }
        if self.requires_confirmation:
            data["requires_confirmation"] = True
        if self.blocking_reason:
            data["blocking_reason"] = self.blocking_reason
        return data


@dataclass
class SyncPlan:
    direction: Direction
    bootstrap: bool
    items: list[PlanItem] = field(default_factory=list)        # procesables
    blocking: list[PlanItem] = field(default_factory=list)
    noop_count: int = 0
    unmanaged_count: int = 0

    @property
    def blocked(self) -> bool:
        return bool(self.blocking)

    @property
    def requires_confirmation(self) -> int:
        return sum(1 for i in self.items if i.requires_confirmation)

    def summary(self) -> dict:
        by_action: dict[str, int] = {}
        for item in self.items:
            if item.action:
                by_action[item.action] = by_action.get(item.action, 0) + 1
        return {
            "actions_total": sum(by_action.values()),
            "by_action": dict(sorted(by_action.items())),
            "requires_confirmation": self.requires_confirmation,
            "blocking": len(self.blocking),
            "noop": self.noop_count,
            "unmanaged": self.unmanaged_count,
        }

    def items_json(self) -> list[dict]:
        """``items[]`` del envelope: procesables + bloqueantes (§23.3)."""
        return [i.to_json() for i in self.items] + [i.to_json() for i in self.blocking]


def build_plan(
    classification: Classification,
    direction: Direction,
    config: Config,
    *,
    delete_authorized: bool = False,
    bootstrap: bool = False,
) -> SyncPlan:
    """Construye el plan inmutable para una dirección (§12.5).

    Un solo estado bloqueante invalida el plan completo: no se aplican cambios
    parciales (§12.5, regla de atomicidad de proyecto).
    """
    policy = DirectionPolicy(
        direction=direction,
        adoption_policy=config.sync.adoption_policy,
        delete_missing_components=config.sync.delete_missing_components,
        delete_authorized=delete_authorized,
    )
    plan = SyncPlan(direction=direction, bootstrap=bootstrap)

    for comp in classification.components:
        if comp.state is ComponentState.UNMANAGED:
            plan.unmanaged_count += 1
            continue
        if comp.state is ComponentState.ABSENT:
            continue
        decision = decide(
            comp.state,
            comp.identity,
            policy,
            in_scope=comp.in_scope,
            tracked=comp.tracked,
            source_hash=comp.source_hash,
            office_hash=comp.office_hash,
        )
        item = PlanItem(
            component_id=comp.component_id,
            identity=comp.identity,
            state=comp.state,
            action=decision.action,
            risk=decision.risk,
            requires_confirmation=decision.requires_confirmation,
            blocking_reason=decision.blocking_reason,
            new_base_hash=decision.new_base_hash,
            base_hash=comp.base_hash,
            source_hash=comp.source_hash,
            office_hash=comp.office_hash,
            source_path=(
                comp.triple.source.rel_path if comp.triple.source else None
            ),
        )
        if decision.blocking_reason is not None:
            plan.blocking.append(item)
        elif decision.action == "noop":
            plan.noop_count += 1
        elif decision.action is None:
            # Fuera de alcance/no procesable sin bloqueo: diagnóstico silencioso.
            plan.unmanaged_count += 1
        else:
            plan.items.append(item)
    return plan


def safe_operations(
    classification: Classification,
    config: Config,
    *,
    delete_authorized: bool = False,
    bootstrap: bool = False,
) -> dict[str, bool]:
    """Determina si ``push`` y/o ``pull`` son seguros (§15, paso 14)."""
    push_plan = build_plan(
        classification, Direction.PUSH, config,
        delete_authorized=delete_authorized, bootstrap=bootstrap,
    )
    pull_plan = build_plan(
        classification, Direction.PULL, config,
        delete_authorized=delete_authorized, bootstrap=bootstrap,
    )
    return {"push": not push_plan.blocked, "pull": not pull_plan.blocked}


# ---------------------------------------------------------------------------
# Descubrimiento (§15, pasos 1-11)
# ---------------------------------------------------------------------------

@dataclass
class Discovery:
    """Resultado del algoritmo de ``status`` sin emitir salida ni mutar."""

    root: Path
    config: Config
    document: Path | None
    state: ProjectState | None
    state_status: StateStatus
    bootstrap: bool
    source: dict[str, SourceArtifact]
    office: OfficeInventory | None
    classification: Classification
    diagnostics: list[Diagnostic] = field(default_factory=list)
    offline: bool = False
    source_diagnostics: list[Diagnostic] = field(default_factory=list)


def discover(
    root: Path,
    config: Config,
    *,
    adapter=None,
    offline: bool = False,
    strict_state: bool = False,
) -> Discovery:
    """Ejecuta los pasos 1-13 del algoritmo de ``status`` (§15).

    Con ``--offline`` se omiten los pasos 7 y 12 (Office y referencias).
    Con ``strict_state`` (mutaciones) se aplica la política estricta de la
    sección 11.3: estado corrupto, incompatible o desajustado → archiva y
    termina con 11; **nunca** se hace bootstrap.
    """
    document, missing_vars = config.resolve_document()
    diagnostics: list[Diagnostic] = []
    if missing_vars:
        diagnostics.append(
            Diagnostic(
                code=codes.E_ENV_UNDEFINED,
                message=(
                    "variable(s) de entorno sin resolver en office.document: "
                    + ", ".join(missing_vars)
                ),
                severity="error",
            )
        )

    store = StateStore(root)
    fingerprint = config.project_fingerprint()
    if strict_state:
        # Política estricta: lanza StateFatal (→ exit 11) o devuelve None.
        state = store.load_for_mutation(fingerprint)
        loaded_status = (
            StateStatus.MISSING if state is None else StateStatus.OK
        )
    else:
        loaded = store.load(fingerprint)
        state = loaded.state
        loaded_status = loaded.status
        if loaded.status is StateStatus.MISSING:
            diagnostics.append(
                Diagnostic(
                    code=codes.W_STATE_MISSING,
                    message="state.json ausente: flujo de bootstrap (§14)",
                )
            )
        elif loaded.error_code:
            diagnostics.append(
                Diagnostic(
                    code=loaded.error_code or codes.E_STATE_CORRUPT,
                    message=loaded.error_message or "estado inválido",
                    severity="error",
                )
            )

    source, source_diags = build_source_inventory(root, config)

    office: OfficeInventory | None = None
    if not offline and document is not None and not missing_vars:
        if adapter is None:
            from gvba.infrastructure.office import get_adapter

            adapter = get_adapter(config.application)
        office = adapter.read_inventory(document)

    classification = classify_components(source, office, state, config)
    diagnostics.extend(source_diags)

    return Discovery(
        root=root,
        config=config,
        document=document,
        state=state,
        state_status=loaded_status,
        bootstrap=loaded_status is StateStatus.MISSING,
        source=source,
        office=office,
        classification=classification,
        diagnostics=diagnostics,
        offline=offline,
        source_diagnostics=source_diags,
    )
