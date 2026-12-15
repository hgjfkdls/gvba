"""Máquina de estados de sincronización por componente (§12).

Las matrices de la sección 12.3 (con base) y 12.4 (sin base) son normativas;
este módulo las implementa sin dependencias de COM ni de archivos. Las
identidades fuera de alcance (§9.5) se clasifican ``UNMANAGED`` y nunca entran
en las matrices de conflicto bloqueante.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from gvba.domain.components import ComponentIdentity, ComponentKind


class ComponentState(str, Enum):
    ABSENT = "ABSENT"
    CLEAN = "CLEAN"
    SOURCE_ADDED = "SOURCE_ADDED"
    OFFICE_ADDED = "OFFICE_ADDED"
    BOTH_ADDED_EQUAL = "BOTH_ADDED_EQUAL"
    BOTH_ADDED_CONFLICT = "BOTH_ADDED_CONFLICT"
    SOURCE_MODIFIED = "SOURCE_MODIFIED"
    OFFICE_MODIFIED = "OFFICE_MODIFIED"
    BOTH_MODIFIED_EQUAL = "BOTH_MODIFIED_EQUAL"
    BOTH_MODIFIED_CONFLICT = "BOTH_MODIFIED_CONFLICT"
    SOURCE_DELETED = "SOURCE_DELETED"
    OFFICE_DELETED = "OFFICE_DELETED"
    DELETED_BOTH = "DELETED_BOTH"
    SOURCE_DELETE_OFFICE_MODIFIED = "SOURCE_DELETE_OFFICE_MODIFIED"
    SOURCE_MODIFIED_OFFICE_DELETE = "SOURCE_MODIFIED_OFFICE_DELETE"
    IDENTITY_ERROR = "IDENTITY_ERROR"
    INVALID_ARTIFACT = "INVALID_ARTIFACT"
    UNSUPPORTED = "UNSUPPORTED"
    UNMANAGED = "UNMANAGED"


#: Estados con ``¿Conflicto? = Sí`` en la tabla 12.2.
CONFLICT_STATES: frozenset[ComponentState] = frozenset(
    {
        ComponentState.BOTH_ADDED_CONFLICT,
        ComponentState.BOTH_MODIFIED_CONFLICT,
        ComponentState.SOURCE_DELETE_OFFICE_MODIFIED,
        ComponentState.SOURCE_MODIFIED_OFFICE_DELETE,
        ComponentState.IDENTITY_ERROR,
        ComponentState.INVALID_ARTIFACT,
        ComponentState.UNSUPPORTED,
    }
)

#: Estados que describen eliminación en un extremo (§12.2: bloqueantes salvo
#: autorización explícita de borrado o restauración según la dirección).
DELETION_STATES: frozenset[ComponentState] = frozenset(
    {
        ComponentState.SOURCE_DELETED,
        ComponentState.OFFICE_DELETED,
        ComponentState.DELETED_BOTH,
    }
)


def classify(
    base_hash: str | None,
    source_hash: str | None,
    office_hash: str | None,
    *,
    supported: bool = True,
) -> ComponentState:
    """Clasifica una identidad según las matrices 12.3 y 12.4.

    Args:
        base_hash: B de la última sincronización confirmada; puede no existir.
        source_hash: S actual en ``src/``; puede no existir.
        office_hash: O actual en Office; puede no existir.
        supported: ``False`` si el tipo/formato no es compatible (§12.2).
    """
    if not supported:
        # UNSUPPORTED solo si está rastreada (en base o en src); si no, es
        # diagnóstico no bloqueante UNMANAGED (§12.2, regla de alcance).
        if base_hash is not None or source_hash is not None:
            return ComponentState.UNSUPPORTED
        return ComponentState.UNMANAGED

    has_b = base_hash is not None
    has_s = source_hash is not None
    has_o = office_hash is not None

    if has_b:
        b, s, o = base_hash, source_hash, office_hash
        if has_s and has_o:
            if s == b and o == b:
                return ComponentState.CLEAN
            if s != b and o == b:
                return ComponentState.SOURCE_MODIFIED
            if s == b and o != b:
                return ComponentState.OFFICE_MODIFIED
            if s == o:
                return ComponentState.BOTH_MODIFIED_EQUAL
            return ComponentState.BOTH_MODIFIED_CONFLICT
        if not has_s and not has_o:
            return ComponentState.DELETED_BOTH
        if not has_s:  # existe O
            return (
                ComponentState.SOURCE_DELETED
                if o == b
                else ComponentState.SOURCE_DELETE_OFFICE_MODIFIED
            )
        # existe S, no O
        return (
            ComponentState.OFFICE_DELETED
            if s == b
            else ComponentState.SOURCE_MODIFIED_OFFICE_DELETE
        )

    # Sin base (§12.4)
    if has_s and has_o:
        return (
            ComponentState.BOTH_ADDED_EQUAL
            if source_hash == office_hash
            else ComponentState.BOTH_ADDED_CONFLICT
        )
    if has_s:
        return ComponentState.SOURCE_ADDED
    if has_o:
        return ComponentState.OFFICE_ADDED
    return ComponentState.ABSENT


def adoptable(
    state: ComponentState,
    *,
    adoption_policy: str,
    in_base: bool,
    in_source: bool,
) -> bool:
    """Decide si ``pull`` puede incorporar una identidad sin base (§9.5, §14).

    - ``all`` (predeterminado): todo componente soportado presente en Office es
      ``OFFICE_ADDED`` y se adopta con un ``pull`` confirmado (bootstrap, §14).
    - ``existing_only``: solo se adoptan las identidades presentes en ``src/``;
      el resto queda ``UNMANAGED``.
    """
    if state is not ComponentState.OFFICE_ADDED:
        return True
    if adoption_policy == "all":
        return True
    # existing_only: requiere identidad presente en src/ (o en base, que para
    # OFFICE_ADDED no existe por definición).
    return in_source or in_base


def is_in_scope(
    *,
    in_base: bool,
    in_source: bool,
    in_office: bool,
    adoption_policy: str,
) -> bool:
    """Alcance administrado de una identidad (§12.2, regla de alcance)."""
    if in_base or in_source:
        return True
    # Identidad solo en Office: en alcance si es adoptable con la política vigente.
    if in_office:
        return adoption_policy == "all"
    return False


def is_blocking(
    state: ComponentState,
    *,
    in_scope: bool,
    tracked: bool,
) -> bool:
    """¿El estado bloquea la operación? (§12.2, regla de alcance).

    - Conflicto bloquea solo si la identidad pertenece al alcance administrado.
    - ``UNSUPPORTED`` bloquea únicamente si la identidad está rastreada.
    - ``UNMANAGED`` nunca bloquea (diagnóstico no bloqueante).
    """
    if state is ComponentState.UNMANAGED or state is ComponentState.ABSENT:
        return False
    if state in CONFLICT_STATES:
        if state is ComponentState.UNSUPPORTED:
            return tracked
        return in_scope
    return False


class Direction(str, Enum):
    PUSH = "push"
    PULL = "pull"


@dataclass(frozen=True)
class DirectionPolicy:
    """Políticas que gobiernan lo que una dirección puede hacer (§12.5, §12.6)."""

    direction: Direction
    adoption_policy: str = "all"
    delete_missing_components: bool = False
    delete_authorized: bool = False  # confirmación explícita (--yes / interactiva)


@dataclass
class PlanDecision:
    """Decisión por componente para una dirección concreta."""

    action: str | None  # create|update|restore|delete|register_base|noop|None
    blocking_reason: str | None = None
    new_base_hash: str | None = None  # para register_base; None = retirar de base
    risk: str = "low"
    requires_confirmation: bool = False


_NOOP = PlanDecision(action="noop", risk="low")


def decide(
    state: ComponentState,
    identity: ComponentIdentity,
    policy: DirectionPolicy,
    *,
    in_scope: bool,
    tracked: bool,
    source_hash: str | None = None,
    office_hash: str | None = None,
) -> PlanDecision:
    """Decide la acción permitida para un estado en la dirección dada (§12.5).

    Returns:
        ``PlanDecision`` con ``action`` o con ``blocking_reason``.
    """
    # Fuera de alcance o ausente: nunca se modifica (§9.5, §12.2).
    if state in (ComponentState.UNMANAGED, ComponentState.ABSENT):
        return PlanDecision(action=None)

    # Conflictos y errores: bloquean solo si están en alcance (§12.2).
    if state in CONFLICT_STATES:
        if not is_blocking(state, in_scope=in_scope, tracked=tracked):
            return PlanDecision(action=None)
        reason = {
            ComponentState.BOTH_ADDED_CONFLICT: "alta divergente en ambos extremos",
            ComponentState.BOTH_MODIFIED_CONFLICT: "cambio divergente en ambos extremos",
            ComponentState.SOURCE_DELETE_OFFICE_MODIFIED: "borrado en fuente vs cambio en Office",
            ComponentState.SOURCE_MODIFIED_OFFICE_DELETE: "cambio en fuente vs borrado en Office",
            ComponentState.IDENTITY_ERROR: "identidad ambigua o inválida",
            ComponentState.INVALID_ARTIFACT: "artefacto inválido",
            ComponentState.UNSUPPORTED: "tipo/formato no soportado y rastreado",
        }[state]
        return PlanDecision(action=None, blocking_reason=reason)

    push = policy.direction is Direction.PUSH

    if state is ComponentState.CLEAN:
        return _NOOP

    if state is ComponentState.BOTH_ADDED_EQUAL:
        # Registrar base sin reescritura innecesaria (§12.5).
        return PlanDecision(
            action="register_base",
            new_base_hash=source_hash or office_hash,
            risk="low",
        )

    if state is ComponentState.BOTH_MODIFIED_EQUAL:
        return PlanDecision(
            action="register_base",
            new_base_hash=source_hash or office_hash,
            risk="low",
        )

    if state is ComponentState.DELETED_BOTH:
        # Retirar de base sin tocar contenido (§12.5).
        return PlanDecision(action="register_base", new_base_hash=None, risk="low")

    # --- push (src/ → Office) ------------------------------------------------
    if push:
        if state is ComponentState.SOURCE_ADDED:
            return PlanDecision(action="create", risk="medium")
        if state is ComponentState.SOURCE_MODIFIED:
            return PlanDecision(action="update", risk="medium")
        if state is ComponentState.OFFICE_DELETED:
            # Restaurar Office desde fuente (§12.5).
            return PlanDecision(action="restore", risk="medium")
        if state is ComponentState.OFFICE_ADDED:
            return PlanDecision(
                action=None,
                blocking_reason="cambio válido solo en Office; push lo ignoraría o sobrescribiría (use pull)",
            )
        if state is ComponentState.OFFICE_MODIFIED:
            return PlanDecision(
                action=None,
                blocking_reason="cambio válido solo en Office; push lo sobrescribiría (use pull)",
            )
        if state is ComponentState.SOURCE_DELETED:
            return _deletion_decision(state, identity, policy, deleting_in="office")
        return PlanDecision(action=None, blocking_reason=f"estado {state.value} no procesable en push")

    # --- pull (Office → src/) ------------------------------------------------
    if state is ComponentState.OFFICE_ADDED:
        return PlanDecision(action="create", risk="medium")
    if state is ComponentState.OFFICE_MODIFIED:
        return PlanDecision(action="update", risk="medium")
    if state is ComponentState.SOURCE_DELETED:
        # Restaurar fuente desde Office (§12.5).
        return PlanDecision(action="restore", risk="medium")
    if state is ComponentState.SOURCE_ADDED:
        return PlanDecision(
            action=None,
            blocking_reason="cambio válido solo en fuente; pull lo ignoraría o sobrescribiría (use push)",
        )
    if state is ComponentState.SOURCE_MODIFIED:
        return PlanDecision(
            action=None,
            blocking_reason="cambio válido solo en fuente; pull lo sobrescribiría (use push)",
        )
    if state is ComponentState.OFFICE_DELETED:
        return _deletion_decision(state, identity, policy, deleting_in="source")
    return PlanDecision(action=None, blocking_reason=f"estado {state.value} no procesable en pull")


def _deletion_decision(
    state: ComponentState,
    identity: ComponentIdentity,
    policy: DirectionPolicy,
    *,
    deleting_in: str,
) -> PlanDecision:
    """Propagación de borrado: exige política activa y autorización explícita (§12.6)."""
    # Los módulos de documento nunca se eliminan (§12.6).
    if identity.kind is ComponentKind.DOCUMENT_MODULE:
        return PlanDecision(
            action=None,
            blocking_reason=(
                f"módulo de documento {state.value}: nunca se elimina; "
                "restáurelo con la dirección opuesta"
            ),
        )
    if not policy.delete_missing_components:
        return PlanDecision(
            action=None,
            blocking_reason=(
                f"{state.value}: sync.delete_missing_components=false; "
                "una ausencia no se propaga como eliminación"
            ),
        )
    if not policy.delete_authorized:
        return PlanDecision(
            action=None,
            blocking_reason=(
                f"{state.value}: eliminación requiere confirmación explícita (--yes)"
            ),
        )
    return PlanDecision(action="delete", risk="high", requires_confirmation=True)
