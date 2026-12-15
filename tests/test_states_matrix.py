"""Pruebas de la máquina de estados: matrices §12.3 y §12.4 (§26.2).

Debe existir al menos una prueba por fila de las matrices, para ``status``
(clasificación), ``push`` y ``pull`` (§12.5), más los casos críticos de la
sección 26.2.
"""

from __future__ import annotations

import pytest

from gvba.domain.components import (
    Application,
    ComponentIdentity,
    ComponentKind,
)
from gvba.domain.states import (
    ComponentState,
    Direction,
    DirectionPolicy,
    classify,
    decide,
    is_blocking,
)

B = "sha256:base"
S = "sha256:fuente"
O = "sha256:office"

IDENTITY = ComponentIdentity(
    application=Application.EXCEL,
    kind=ComponentKind.STANDARD_MODULE,
    internal_name="modGeneral",
)


def decide_for(
    state,
    direction,
    *,
    source_hash: str | None = None,
    office_hash: str | None = None,
    in_scope: bool = True,
    tracked: bool = True,
    **policy_kwargs,
) -> tuple[str | None, str | None]:
    policy = DirectionPolicy(direction=direction, **policy_kwargs)
    decision = decide(
        state,
        IDENTITY,
        policy,
        in_scope=in_scope,
        tracked=tracked,
        source_hash=source_hash,
        office_hash=office_hash,
    )
    return decision.action, decision.blocking_reason


# ---------------------------------------------------------------------------
# §12.3 — Matriz completa para componentes con base
# ---------------------------------------------------------------------------

_WITH_BASE = [
    # (S, O, estado esperado, acción push, acción pull)
    (B, B, ComponentState.CLEAN, "noop", "noop"),
    (S, B, ComponentState.SOURCE_MODIFIED, "update", None),       # pull bloquea
    (B, O, ComponentState.OFFICE_MODIFIED, None, "update"),       # push bloquea
    (S, S, ComponentState.BOTH_MODIFIED_EQUAL, "register_base", "register_base"),
    (S, O, ComponentState.BOTH_MODIFIED_CONFLICT, None, None),    # conflicto
    (None, B, ComponentState.SOURCE_DELETED, None, "restore"),    # push: borrado
    (B, None, ComponentState.OFFICE_DELETED, "restore", None),    # pull: borrado
    (None, None, ComponentState.DELETED_BOTH, "register_base", "register_base"),
    (None, O, ComponentState.SOURCE_DELETE_OFFICE_MODIFIED, None, None),
    (S, None, ComponentState.SOURCE_MODIFIED_OFFICE_DELETE, None, None),
]


@pytest.mark.parametrize("s, o, expected, push_action, pull_action", _WITH_BASE)
def test_matrix_con_base_status(s, o, expected, push_action, pull_action):
    """§12.3: clasificación por estado (status)."""
    assert classify(B, s, o) is expected


@pytest.mark.parametrize("s, o, expected, push_action, pull_action", _WITH_BASE)
def test_matrix_con_base_push(s, o, expected, push_action, pull_action):
    """§12.5 push: procesables y bloqueantes de la matriz 12.3."""
    state = classify(B, s, o)
    action, reason = decide_for(state, Direction.PUSH, source_hash=s, office_hash=o)
    if push_action is not None:
        assert reason is None, f"{state} no debería bloquear push: {reason}"
        assert action == push_action
    else:
        # Bloqueante: sin política de borrado / conflicto / solo-office.
        assert action is None
        assert reason is not None, f"{state} debería bloquear push"


@pytest.mark.parametrize("s, o, expected, push_action, pull_action", _WITH_BASE)
def test_matrix_con_base_pull(s, o, expected, push_action, pull_action):
    """§12.5 pull: procesables y bloqueantes de la matriz 12.3."""
    state = classify(B, s, o)
    action, reason = decide_for(state, Direction.PULL, source_hash=s, office_hash=o)
    if pull_action is not None:
        assert reason is None, f"{state} no debería bloquear pull: {reason}"
        assert action == pull_action
    else:
        assert action is None
        assert reason is not None, f"{state} debería bloquear pull"


# ---------------------------------------------------------------------------
# §12.4 — Matriz para identidades sin base
# ---------------------------------------------------------------------------

_NO_BASE = [
    (None, None, ComponentState.ABSENT, None, None),
    (S, None, ComponentState.SOURCE_ADDED, "create", None),   # pull bloquea
    (None, O, ComponentState.OFFICE_ADDED, None, "create"),   # push bloquea
    (S, S, ComponentState.BOTH_ADDED_EQUAL, "register_base", "register_base"),
    (S, O, ComponentState.BOTH_ADDED_CONFLICT, None, None),
]


@pytest.mark.parametrize("s, o, expected, push_action, pull_action", _NO_BASE)
def test_matrix_sin_base_status(s, o, expected, push_action, pull_action):
    """§12.4: identidades sin base (bootstrap, §14)."""
    assert classify(None, s, o) is expected


@pytest.mark.parametrize("s, o, expected, push_action, pull_action", _NO_BASE)
def test_matrix_sin_base_push_pull(s, o, expected, push_action, pull_action):
    """§12.5: estados sin base en ambas direcciones."""
    state = classify(None, s, o)
    action_p, reason_p = decide_for(
        state, Direction.PUSH, source_hash=s, office_hash=o
    )
    action_l, reason_l = decide_for(
        state, Direction.PULL, source_hash=s, office_hash=o
    )
    if push_action is not None:
        assert reason_p is None and action_p == push_action
    else:
        assert action_p is None and (reason_p is not None or state is ComponentState.ABSENT)
    if pull_action is not None:
        assert reason_l is None and action_l == pull_action
    else:
        assert action_l is None and (reason_l is not None or state is ComponentState.ABSENT)


# ---------------------------------------------------------------------------
# Casos críticos §26.2
# ---------------------------------------------------------------------------

def test_both_modified_equal_no_es_conflicto():
    """§26.2: BOTH_MODIFIED_EQUAL no se marca como conflicto."""
    state = classify(B, S, S)
    assert state is ComponentState.BOTH_MODIFIED_EQUAL
    assert is_blocking(state, in_scope=True, tracked=True) is False
    action, reason = decide_for(state, Direction.PUSH, source_hash=S, office_hash=S)
    assert action == "register_base" and reason is None


def test_delete_vs_modify_siempre_es_conflicto():
    """§26.2: delete vs modify siempre es conflicto (ambas direcciones)."""
    for state, direction in (
        (classify(B, None, O), Direction.PUSH),   # SOURCE_DELETE_OFFICE_MODIFIED
        (classify(B, None, O), Direction.PULL),
        (classify(B, S, None), Direction.PUSH),   # SOURCE_MODIFIED_OFFICE_DELETE
        (classify(B, S, None), Direction.PULL),
    ):
        assert state in (
            ComponentState.SOURCE_DELETE_OFFICE_MODIFIED,
            ComponentState.SOURCE_MODIFIED_OFFICE_DELETE,
        )
        assert is_blocking(state, in_scope=True, tracked=True) is True
        action, reason = decide_for(state, direction)
        assert action is None and reason is not None


def test_deleted_both_retira_base_sin_recrear_contenido():
    """§26.2: DELETED_BOTH retira la base sin recrear contenido."""
    state = classify(B, None, None)
    assert state is ComponentState.DELETED_BOTH
    action, reason = decide_for(state, Direction.PUSH)
    assert action == "register_base" and reason is None
    # La nueva base es None: el registro se elimina (§12.5).
    from gvba.domain.states import DirectionPolicy, decide as _decide

    decision = _decide(
        state, IDENTITY, DirectionPolicy(direction=Direction.PUSH),
        in_scope=True, tracked=True,
    )
    assert decision.new_base_hash is None


def test_unmanaged_nunca_bloquea():
    """§12.2: UNMANAGED es diagnóstico no bloqueante y nunca se modifica."""
    state = classify(None, None, O)  # sin base, sin src, en Office
    # Con adopción all es OFFICE_ADDED; el alcance lo decide is_in_scope.
    from gvba.domain.states import adoptable, is_in_scope

    assert state is ComponentState.OFFICE_ADDED
    assert adoptable(
        state, adoption_policy="existing_only", in_base=False, in_source=False
    ) is False
    assert is_in_scope(
        in_base=False, in_source=False, in_office=True,
        adoption_policy="existing_only",
    ) is False


def test_unsupported_solo_bloquea_si_rastreado():
    """§12.2: UNSUPPORTED bloquea únicamente si la identidad está rastreada."""
    assert classify(B, None, None, supported=False) is ComponentState.UNSUPPORTED
    assert classify(None, None, O, supported=False) is ComponentState.UNMANAGED
    unsupported = classify(B, None, None, supported=False)
    assert is_blocking(unsupported, in_scope=True, tracked=True) is True
    unmanaged = classify(None, None, O, supported=False)
    assert is_blocking(unmanaged, in_scope=False, tracked=False) is False


def test_conflicto_fuera_de_alcance_no_bloquea():
    """§12.2: un conflicto bloquea solo dentro del alcance administrado."""
    conflict = classify(None, S, O)  # BOTH_ADDED_CONFLICT
    assert conflict is ComponentState.BOTH_ADDED_CONFLICT
    # Identidad solo en Office con política existing_only → fuera de alcance
    # (aquí simulamos el caso con in_scope=False).
    assert is_blocking(conflict, in_scope=False, tracked=False) is False
    assert is_blocking(conflict, in_scope=True, tracked=True) is True
