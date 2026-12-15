"""Comandos ``status`` (§22.6), ``diff`` (§22.7) y ``validate`` (§22.5)."""

from __future__ import annotations

import argparse

from gvba.application.planning import build_plan, discover, safe_operations
from gvba.application.validation import (
    Issue,
    validate_operational,
    validate_structural,
)
from gvba.cli.commands.common import (
    READ_LOCK_WAIT_SECONDS,
    acquire_lock,
    base_envelope,
    make_logger,
    pending_recovery_note,
)
from gvba.cli.exit_codes import resolve as resolve_exit
from gvba.cli.output import Envelope
from gvba.domain import codes
from gvba.domain.components import ComponentKind
from gvba.domain.diff import unified_diff
from gvba.domain.states import ComponentState, Direction
from gvba.infrastructure.locks import LockError
from gvba.infrastructure.office.base import OfficeError

#: Códigos de fallo Office → código de salida (§23.2).
_OFFICE_EXIT = {
    "E_OFFICE_NOT_AVAILABLE": 4,
    "E_DOCUMENT_MISSING": 4,
    "E_DOCUMENT_LOCKED": 7,
    "E_DOCUMENT_READONLY": 7,
    "E_VBA_ACCESS_DENIED": 8,
    "E_PROJECT_PROTECTED": 8,
}


def _office_failure(envelope: Envelope, exc: OfficeError) -> int:
    envelope.error(exc.code, str(exc))
    return _OFFICE_EXIT.get(exc.code, 4)


def _dedupe_diagnostics(envelope: Envelope) -> None:
    """Elimina advertencias/errores idénticos (mismo código y mensaje)."""
    seen: set[tuple[str, str]] = set()

    def keep(diag) -> bool:
        key = (diag.code, diag.message)
        if key in seen:
            return False
        seen.add(key)
        return True

    envelope.warnings = [d for d in envelope.warnings if keep(d)]
    # Los errores usan la misma estructura; se re-aplica con clave propia.
    error_seen: set[tuple[str, str]] = set()
    unique_errors = []
    for diag in envelope.errors:
        key = (diag.code, diag.message)
        if key not in error_seen:
            error_seen.add(key)
            unique_errors.append(diag)
    envelope.errors = unique_errors


# ---------------------------------------------------------------------------
# status (§22.6)
# ---------------------------------------------------------------------------

def run_status(args: argparse.Namespace) -> Envelope:
    from gvba.cli.commands.common import load_project

    root, config = load_project(args)
    offline = bool(getattr(args, "offline", False))
    envelope = base_envelope("status", root, config)
    envelope.mode = "offline" if offline else "full"
    envelope.complete = not offline

    logger = make_logger(config, "status", args, root=root)
    manager = None
    try:
        # --offline: sin locks ni recuperación (§23.2: códigos 0,1,3,11).
        if not offline:
            try:
                manager = acquire_lock(
                    root, config, "status", args, operation_id=None, read=True
                )
            except LockError as exc:
                envelope.error(codes.E_LOCKED, str(exc))
                envelope.exit_code = 12
                envelope.success = False
                envelope.summary = {"aborted": "lock"}
                return envelope
            if manager.reclaimed_stale:
                envelope.warn(
                    codes.W_LOCK_STALE_RECLAIMED,
                    "lock stale reclamado (PID inexistente y journal terminal)",
                )

        # Validez estructural (§22.6: "Validez estructural/operacional").
        _config, struct_issues = validate_structural(root)
        structural_valid = not any(i.severity == "error" for i in struct_issues)
        for issue in struct_issues:
            if issue.severity == "error":
                envelope.error(issue.code, issue.message, component_id=None)
            else:
                envelope.warn(issue.code, issue.message)

        try:
            discovery = discover(root, config, offline=offline)
        except OfficeError as exc:
            envelope.exit_code = _office_failure(envelope, exc)
            envelope.success = False
            envelope.summary = {
                "valid": structural_valid,
                "aborted": "office_unavailable",
            }
            return envelope

        envelope.extend_warnings(discovery.diagnostics)
        # Deduplicar diagnósticos idénticos (estructura + descubrimiento).
        _dedupe_diagnostics(envelope)

        # Documento abierto/bloqueado en modo completo (§8.5, §20.2).
        if (
            not offline
            and discovery.office is not None
            and (discovery.office.document_open or discovery.office.document_readonly)
        ):
            envelope.error(
                codes.E_DOCUMENT_LOCKED,
                "el documento está abierto o en solo lectura; cierre Office "
                "para operar (§20.2)",
            )
            envelope.exit_code = 7
            envelope.success = False
            envelope.summary = {
                "valid": structural_valid,
                "state_status": discovery.state_status.value,
                "last_sync": (
                    discovery.state.last_successful_operation
                    if discovery.state
                    else None
                ),
                "state_counts": discovery.classification.counts(),
                "recovery": pending_recovery_note(root),
                "aborted": "document_open",
            }
            envelope.bootstrap = discovery.bootstrap
            return envelope

        classification = discovery.classification

        # safe_operations (§22.6).
        if offline:
            envelope.safe_operations = {"push": False, "pull": False}
            envelope.warn(
                codes.W_OFFLINE_INCOMPLETE,
                "vista offline incompleta: solo B y S; no se evaluó Office (§22.6)",
            )
        else:
            envelope.safe_operations = safe_operations(
                classification,
                config,
                delete_authorized=config.sync.delete_missing_components,
                bootstrap=discovery.bootstrap,
            )

        # Recuperación pendiente (§22.6) — se reporta siempre; exit 10 al final.
        recovery = None if offline else pending_recovery_note(root)

        # Precondiciones operacionales del modo completo (§22.6: termina con
        # 4 sin degradar en silencio cuando falta documento u Office).
        doc_candidates: list[int] = []
        if not offline:
            if any(d.code == codes.E_ENV_UNDEFINED for d in discovery.diagnostics):
                doc_candidates.append(4)
            elif discovery.document is None:
                envelope.error(
                    codes.E_DOCUMENT_MISSING,
                    "sin documento asociado; use `gvba set-document <ruta>` "
                    "antes de operar en modo completo",
                )
                doc_candidates.append(4)

        # items[] (§23.3): {component_id, kind, state, managed, in_base,
        # in_source, in_office} + blocking_reason cuando bloquea alguna dirección.
        push_plan = build_plan(
            classification, Direction.PUSH, config,
            delete_authorized=config.sync.delete_missing_components,
            bootstrap=discovery.bootstrap,
        )
        pull_plan = build_plan(
            classification, Direction.PULL, config,
            delete_authorized=config.sync.delete_missing_components,
            bootstrap=discovery.bootstrap,
        )
        blocking_map: dict[str, str] = {}
        if not offline:
            for item in list(push_plan.blocking) + list(pull_plan.blocking):
                blocking_map.setdefault(
                    item.component_id,
                    item.blocking_reason or "estado bloqueante",
                )

        items = []
        for comp in classification.components:
            state = comp.state
            if state in (ComponentState.ABSENT,):
                continue
            entry = {
                "component_id": comp.component_id,
                "kind": comp.identity.kind.value,
                "state": state.value,
                "managed": state is not ComponentState.UNMANAGED,
                "in_base": comp.triple.in_base,
                "in_source": comp.triple.in_source,
                "in_office": comp.triple.in_office,
            }
            if comp.component_id in blocking_map:
                entry["blocking_reason"] = blocking_map[comp.component_id]
            items.append(entry)
        envelope.items = items

        last_sync = None
        if discovery.state and discovery.state.last_successful_operation:
            last_sync = discovery.state.last_successful_operation

        envelope.summary = {
            "valid": structural_valid,
            "state_status": discovery.state_status.value,
            "last_sync": last_sync,
            "state_counts": classification.counts(),
            "blocking_count": len(blocking_map),
            "recovery": recovery,
            "references_broken": sum(
                1 for d in discovery.diagnostics if d.code == codes.W_BROKEN_REFERENCE
            ),
            "unmanaged_count": len(classification.unmanaged),
            "structural_issues": len(struct_issues),
        }
        envelope.bootstrap = discovery.bootstrap

        # -- códigos de salida (§23.2, orden normativo) ----------------------
        exit_candidates: list[int] = list(doc_candidates)
        if recovery is not None:
            exit_candidates.append(10)
        if discovery.state_status.value in ("corrupt", "stale"):
            exit_candidates.append(11)
        if not offline and blocking_map:
            # Hay al menos un estado bloqueante para alguna dirección → 6.
            exit_candidates.append(6)
        envelope.exit_code = resolve_exit(*exit_candidates)
        envelope.success = True  # el análisis se ejecutó (§23.1)
        return envelope
    finally:
        logger.close()
        if manager is not None:
            manager.release()


# ---------------------------------------------------------------------------
# diff (§22.7)
# ---------------------------------------------------------------------------

_CHANGE_TYPE = {
    ComponentState.SOURCE_MODIFIED: "changed",
    ComponentState.OFFICE_MODIFIED: "changed",
    ComponentState.BOTH_MODIFIED_EQUAL: "changed",
    ComponentState.SOURCE_ADDED: "added",
    ComponentState.OFFICE_ADDED: "added",
    ComponentState.BOTH_ADDED_EQUAL: "added",
    ComponentState.SOURCE_DELETED: "deleted",
    ComponentState.OFFICE_DELETED: "deleted",
    ComponentState.DELETED_BOTH: "deleted",
    ComponentState.BOTH_ADDED_CONFLICT: "conflicted",
    ComponentState.BOTH_MODIFIED_CONFLICT: "conflicted",
    ComponentState.SOURCE_DELETE_OFFICE_MODIFIED: "conflicted",
    ComponentState.SOURCE_MODIFIED_OFFICE_DELETE: "conflicted",
    ComponentState.IDENTITY_ERROR: "conflicted",
    ComponentState.INVALID_ARTIFACT: "conflicted",
    ComponentState.UNSUPPORTED: "conflicted",
}


def run_diff(args: argparse.Namespace) -> Envelope:
    from gvba.cli.commands.common import load_project

    root, config = load_project(args)
    offline = bool(getattr(args, "offline", False))
    envelope = base_envelope("diff", root, config)
    envelope.mode = "offline" if offline else "full"
    envelope.complete = not offline

    logger = make_logger(config, "diff", args, root=root)
    manager = None
    try:
        if not offline:
            try:
                manager = acquire_lock(
                    root, config, "diff", args, operation_id=None, read=True
                )
            except LockError as exc:
                envelope.error(codes.E_LOCKED, str(exc))
                envelope.exit_code = 12
                envelope.success = False
                envelope.summary = {"aborted": "lock"}
                return envelope

        try:
            discovery = discover(root, config, offline=offline)
        except OfficeError as exc:
            envelope.exit_code = _office_failure(envelope, exc)
            envelope.success = False
            envelope.summary = {"aborted": "office_unavailable"}
            return envelope

        envelope.extend_warnings(discovery.diagnostics)
        classification = discovery.classification

        if offline:
            envelope.safe_operations = {"push": False, "pull": False}
            envelope.warn(
                codes.W_OFFLINE_INCOMPLETE,
                "vista offline incompleta: solo B y S (§22.7)",
            )
        else:
            envelope.safe_operations = safe_operations(
                classification,
                config,
                delete_authorized=config.sync.delete_missing_components,
                bootstrap=discovery.bootstrap,
            )

        items, summary = _diff_items(discovery, offline=offline)
        envelope.items = items
        recovery = None if offline else pending_recovery_note(root)
        summary["recovery"] = recovery
        envelope.summary = summary
        envelope.bootstrap = discovery.bootstrap

        exit_candidates: list[int] = []
        if not offline:
            if any(d.code == codes.E_ENV_UNDEFINED for d in discovery.diagnostics):
                exit_candidates.append(4)
            elif discovery.document is None:
                envelope.error(
                    codes.E_DOCUMENT_MISSING,
                    "sin documento asociado; use `gvba set-document <ruta>` "
                    "antes de operar en modo completo",
                )
                exit_candidates.append(4)
        if recovery is not None:
            exit_candidates.append(10)
        if discovery.state_status.value in ("corrupt", "stale"):
            exit_candidates.append(11)
        has_conflicts = summary["conflicted"] > 0
        has_differences = bool(items)
        if offline:
            # §23.2: offline → 0,1,3,5,11 (sin 6).
            if has_differences:
                exit_candidates.append(5)
        else:
            if has_conflicts:
                exit_candidates.append(6)
            elif has_differences:
                exit_candidates.append(5)
        envelope.exit_code = resolve_exit(*exit_candidates)
        envelope.success = True
        return envelope
    finally:
        logger.close()
        if manager is not None:
            manager.release()


def _diff_items(discovery, *, offline: bool) -> tuple[list[dict], dict]:
    items: list[dict] = []
    summary = {"changed": 0, "added": 0, "deleted": 0, "conflicted": 0, "binary": 0}
    classification = discovery.classification

    for comp in classification.components:
        state = comp.state
        if state in (ComponentState.ABSENT, ComponentState.UNMANAGED):
            continue
        change_type = _CHANGE_TYPE.get(state)
        if change_type is None:
            continue  # CLEAN: sin diferencias

        entry: dict = {
            "component_id": comp.component_id,
            "state": state.value,
            "change_type": change_type,
            "base_hash": comp.base_hash,
            "source_hash": comp.source_hash,
            "office_hash": comp.office_hash,
        }
        summary[change_type] = summary.get(change_type, 0) + 1

        source = comp.triple.source
        office = comp.triple.office
        identity = comp.identity

        if identity.kind is ComponentKind.USER_FORM:
            # Binario: solo metadata, nunca volcado (§15, §22.7).
            frx = None
            if source and source.frx_bytes:
                frx = source.frx_bytes
            elif office and office.frx_bytes:
                frx = office.frx_bytes
            if frx is not None:
                from gvba.domain.canonical import hash_bytes

                entry["binary"] = {"size": len(frx), "sha256": hash_bytes(frx)}
                summary["binary"] += 1
            # El texto .frm sí puede difundirse como diff.
            src_text = source.text if source else None
            off_text = office.text if office else None
            if not offline and src_text is not None and off_text is not None and src_text != off_text:
                entry["diff"] = unified_diff(
                    src_text,
                    off_text,
                    old_label=f"src/{comp.component_id}",
                    new_label=f"office/{comp.component_id}",
                )
            items.append(entry)
            continue

        if offline:
            # Sin Office no hay texto del otro extremo; se reporta el estado.
            items.append(entry)
            continue

        src_text = source.text if source else None
        off_text = office.text if office else None
        if src_text is None and off_text is None:
            items.append(entry)
            continue
        entry["diff"] = unified_diff(
            src_text or "",
            off_text or "",
            old_label=f"src/{source.rel_path if source else comp.component_id}",
            new_label=f"office/{comp.component_id}",
        )
        items.append(entry)

    return items, summary


# ---------------------------------------------------------------------------
# validate (§22.5)
# ---------------------------------------------------------------------------

def run_validate(args: argparse.Namespace) -> Envelope:
    from gvba.cli.commands.common import load_project

    root, config = load_project(args)
    operational = bool(getattr(args, "operational", False))
    envelope = base_envelope("validate", root, config)

    issues: list[Issue] = []
    config_loaded, struct_issues = validate_structural(root)
    issues.extend(struct_issues)

    if operational:
        validate_operational(
            root, config, issues, wait_locks=READ_LOCK_WAIT_SECONDS
        )

    for issue in issues:
        if issue.severity == "error":
            envelope.error(issue.code, issue.message)
        else:
            envelope.warn(issue.code, issue.message)

    envelope.items = [i.to_json() for i in issues]
    errors_count = sum(1 for i in issues if i.severity == "error")
    warnings_count = sum(1 for i in issues if i.severity != "error")

    recovery = None
    if operational:
        recovery = pending_recovery_note(root)
        if recovery:
            envelope.error(
                codes.E_RECOVERY_PENDING,
                f"journal incompleto {recovery['operation_id']} en fase "
                f"{recovery['phase']}; ejecute `gvba recover`",
            )

    envelope.summary = {
        "errors_count": errors_count,
        "warnings_count": warnings_count,
        "operational": operational,
        "recovery": recovery,
    }

    # Códigos de validate (§23.2): 0,1,3,4,10,11 (+12 por lock, §19).
    # Los fallos 7/8 del preflight operacional se reportan como 4
    # ("precondición operacional no cumplida") en este comando.
    candidates: list[int] = []
    for issue in issues:
        code = issue.exit_code
        if code is None:
            continue
        if code in (7, 8):
            code = 4
        candidates.append(code)
    if recovery:
        candidates.append(10)
    envelope.exit_code = resolve_exit(*candidates)
    envelope.success = errors_count == 0
    return envelope
