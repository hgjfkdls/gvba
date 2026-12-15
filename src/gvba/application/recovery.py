"""Diagnóstico y resolución de journals de operaciones interrumpidas (§18.3, §22.10).

``gvba recover`` sin ``--resolve`` es solo diagnóstico (siempre seguro); con
``--resolve`` marca el journal como terminal **solo** cuando la clasificación
es unívoca (pasos 4-6). Si es ambigua, termina con ``6`` y remite a
``docs/recovery.md``. Nunca resuelve conflictos de sincronización ni modifica
el documento o ``src/`` salvo la finalización del journal (§18.3).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from gvba.application.config import Config, ConfigError, load_config
from gvba.application.planning import build_plan, discover
from gvba.domain import codes
from gvba.domain.journal import JournalRecord, OperationPhase
from gvba.domain.states import Direction
from gvba.infrastructure import fs
from gvba.infrastructure.journal_store import JournalCorrupt, JournalStore
from gvba.infrastructure.locks import LockManager
from gvba.infrastructure.persistence import StateStore

#: Clasificaciones (§18.3, pasos 4-6).
CLASS_NONE = "none"
CLASS_ABORTED = "aborted"
CLASS_COMPLETED = "completed"
CLASS_ROLLED_BACK = "rolled_back"
CLASS_AMBIGUOUS = "ambiguous"

_PRE_COMMIT_PHASES = {
    OperationPhase.DISCOVERING,
    OperationPhase.VALIDATING,
    OperationPhase.PLANNING,
    OperationPhase.BLOCKED,
    OperationPhase.READY,
    OperationPhase.BACKING_UP,
    OperationPhase.STAGING,
    OperationPhase.APPLYING,
    OperationPhase.VERIFYING,
    OperationPhase.ACQUIRING_LOCK,
    OperationPhase.RECOVERY_CHECK,
    OperationPhase.IDLE,
}


@dataclass
class RecoveryItem:
    component_id: str
    registered: dict = field(default_factory=dict)
    observed: dict = field(default_factory=dict)
    next_step: str = ""

    def to_json(self) -> dict:
        return {
            "component_id": self.component_id,
            "registered": self.registered,
            "observed": self.observed,
            "next_step": self.next_step,
        }


@dataclass
class RecoveryDiagnosis:
    classification: str = CLASS_NONE
    phase: str | None = None
    operation_id: str | None = None
    command: str | None = None
    items: list[RecoveryItem] = field(default_factory=list)
    exit_code: int = 0
    success: bool = True
    error_code: str | None = None
    message: str = ""
    resolved: bool = False


def diagnose(root: Path, *, adapter=None) -> RecoveryDiagnosis:
    """Clasifica journals pendientes sin mutar (§18.3)."""
    journals = JournalStore(root)
    try:
        pending = journals.pending()
    except JournalCorrupt as exc:
        return RecoveryDiagnosis(
            classification=CLASS_AMBIGUOUS,
            exit_code=11,
            success=False,
            error_code=codes.E_STATE_CORRUPT,
            message=f"journal ilegible: {exc}",
        )
    if not pending:
        return RecoveryDiagnosis(classification=CLASS_NONE)

    try:
        config = load_config(root)
    except ConfigError as exc:
        return RecoveryDiagnosis(
            classification=CLASS_AMBIGUOUS,
            exit_code=exc.code == codes.E_SCHEMA_VERSION_MISMATCH and 11 or 3,
            success=False,
            error_code=exc.code,
            message="; ".join(exc.messages),
        )

    # Se clasifica el journal más antiguo pendiente (solo hay una mutación
    # activa por proyecto, §13.3).
    record = pending[0]
    classification, item = _classify(root, config, record, adapter)

    diagnosis = RecoveryDiagnosis(
        classification=classification,
        phase=record.phase.value,
        operation_id=record.operation_id,
        command=record.command,
        items=[item] + [
            RecoveryItem(
                component_id="journal",
                registered={"operation_id": r.operation_id, "phase": r.phase.value},
                observed={},
                next_step="otros journals pendientes; resuélvalos en orden",
            )
            for r in pending[1:]
        ],
        message=_message_for(classification),
    )
    if classification == CLASS_AMBIGUOUS:
        diagnosis.exit_code = 0  # el diagnóstico es el resultado (§22.10)
    return diagnosis


def resolve_recovery(
    root: Path,
    target: str,
    *,
    yes: bool,
    interactive: bool = False,
    confirm: Callable[[str], bool] | None = None,
    adapter=None,
) -> RecoveryDiagnosis:
    """``--resolve completed|rolled-back``: solo clasificación unívoca (§22.10)."""
    journals = JournalStore(root)
    pending = journals.pending()
    if not pending:
        return RecoveryDiagnosis(classification=CLASS_NONE)

    if not yes and not (interactive and confirm is not None):
        return RecoveryDiagnosis(
            classification=CLASS_AMBIGUOUS,
            exit_code=6,
            success=False,
            error_code=codes.E_DELETE_NOT_AUTHORIZED,
            message="--resolve exige --yes en modo no interactivo (§22.10)",
        )

    try:
        config = load_config(root)
    except ConfigError as exc:
        return RecoveryDiagnosis(
            classification=CLASS_AMBIGUOUS,
            exit_code=11 if exc.code == codes.E_SCHEMA_VERSION_MISMATCH else 3,
            success=False,
            error_code=exc.code,
            message="; ".join(exc.messages),
        )

    record = pending[0]
    classification, item = _classify(root, config, record, adapter)

    if classification == CLASS_AMBIGUOUS:
        return RecoveryDiagnosis(
            classification=classification,
            phase=record.phase.value,
            operation_id=record.operation_id,
            command=record.command,
            items=[item],
            exit_code=6,
            success=False,
            error_code=codes.E_AMBIGUOUS_RECOVERY,
            message=(
                "resultado ambiguo: no se puede determinar commit completado "
                "vs rollback; siga el procedimiento manual de docs/recovery.md"
            ),
        )

    # El destino solicitado debe coincidir con la clasificación unívoca.
    expected_target = {
        CLASS_COMPLETED: "completed",
        CLASS_ROLLED_BACK: "rolled-back",
        CLASS_ABORTED: "rolled-back",  # nada sucedió: original intacto
    }.get(classification)
    if target != expected_target:
        return RecoveryDiagnosis(
            classification=classification,
            phase=record.phase.value,
            operation_id=record.operation_id,
            command=record.command,
            items=[item],
            exit_code=6,
            success=False,
            error_code=codes.E_AMBIGUOUS_RECOVERY,
            message=(
                f"la clasificación unívoca es '{classification}' y no coincide "
                f"con --resolve {target}"
            ),
        )

    store = JournalStore(root)
    if classification == CLASS_COMPLETED:
        # Paso 5: completar state.json y journal (§18.3).
        try:
            if record.command in ("branch-switch", "reset-hard"):
                # Versionado (plan TR-05): completa refs si faltan.
                _complete_versioning(root, record)
            else:
                _complete_state(root, config, record, adapter)
        except Exception as exc:
            return RecoveryDiagnosis(
                classification=classification,
                phase=record.phase.value,
                operation_id=record.operation_id,
                command=record.command,
                items=[item],
                exit_code=1,
                success=False,
                error_code="E_INTERNAL",
                message=f"no se pudo completar state.json: {exc}",
            )
        record.phase = OperationPhase.COMPLETED
        record.result = {"recovered": True, "classification": classification}
        store.save(record)
        _cleanup_staging(root, record.operation_id)
        return RecoveryDiagnosis(
            classification=classification,
            phase=record.phase.value,
            operation_id=record.operation_id,
            command=record.command,
            items=[item],
            resolved=True,
            message="journal completado y state.json reconciliado",
        )

    if classification == CLASS_ABORTED:
        _cleanup_staging(root, record.operation_id)
        record.phase = OperationPhase.ABORTED
        record.result = {"recovered": True, "classification": classification}
        store.save(record)
        return RecoveryDiagnosis(
            classification=classification,
            phase=record.phase.value,
            operation_id=record.operation_id,
            command=record.command,
            items=[item],
            resolved=True,
            message="commit no iniciado: staging limpiado y journal marcado ABORTED",
        )

    # rolled_back
    _cleanup_staging(root, record.operation_id)
    record.phase = OperationPhase.ROLLED_BACK
    record.result = {"recovered": True, "classification": classification}
    store.save(record)
    return RecoveryDiagnosis(
        classification=classification,
        phase=record.phase.value,
        operation_id=record.operation_id,
        command=record.command,
        items=[item],
        resolved=True,
        message="contenido idéntico al respaldo: journal marcado ROLLED_BACK",
    )


# ---------------------------------------------------------------------------
# Clasificación (§18.3, pasos 3-7)
# ---------------------------------------------------------------------------

def _classify(
    root: Path, config: Config, record: JournalRecord, adapter
) -> tuple[str, RecoveryItem]:
    registered = {
        "phase": record.phase.value,
        "command": record.command,
        "started_at_utc": record.started_at_utc,
        "fingerprints": record.fingerprints,
        "backup": record.backup,
    }
    try:
        observed, matches_plan, matches_before = _observe(root, config, record, adapter)
    except Exception as exc:
        return CLASS_AMBIGUOUS, RecoveryItem(
            component_id="journal",
            registered=registered,
            observed={"error": str(exc)},
            next_step="consulte docs/recovery.md para comparación manual de hashes",
        )

    item = RecoveryItem(
        component_id="journal",
        registered=registered,
        observed=observed,
        next_step="",
    )

    if matches_plan:
        item.next_step = (
            "el contenido coincide con el plan: use "
            "`gvba recover --resolve completed --yes` para completar state.json"
        )
        return CLASS_COMPLETED, item

    if matches_before:
        pre_commit = record.phase in _PRE_COMMIT_PHASES
        if pre_commit:
            item.next_step = (
                "el commit no empezó y el original está intacto: use "
                "`gvba recover --resolve rolled-back --yes`"
            )
            return CLASS_ABORTED, item
        item.next_step = (
            "el contenido coincide con el respaldo: use "
            "`gvba recover --resolve rolled-back --yes`"
        )
        return CLASS_ROLLED_BACK, item

    item.next_step = (
        "resultado ambiguo: compare hashes manualmente según docs/recovery.md "
        "(Get-FileHash) y elija entre restaurar el backup o aceptar el resultado "
        "en staging"
    )
    return CLASS_AMBIGUOUS, item


def _observe(
    root: Path, config: Config, record: JournalRecord, adapter
) -> tuple[dict, bool, bool]:
    """Compara original, staging, backup y estado con los fingerprints (§18.3.3).

    Returns:
        ``(observado, coincide_con_plan, coincide_con_antes)``.
    """
    fingerprints = record.fingerprints or {}

    # --- Versionado v1.1 (plan TR-05): switch/reset --hard ---
    if record.command in ("branch-switch", "reset-hard"):
        return _observe_versioning(root, record)

    if record.command == "push":
        document = Path(record.document_path or "")
        before = fingerprints.get("document_before")
        plan_hash = fingerprints.get("staged_document")
        current = fs.hash_file(document) if document.exists() else None
        observed = {
            "document_current": current,
            "document_before": before,
            "plan(staged)": plan_hash,
        }
        matches_plan = bool(plan_hash) and current == plan_hash
        matches_before = bool(before) and current == before
        if not matches_before and record.backup:
            backup_doc = Path(record.backup.get("path", "")) / "document" / document.name
            if backup_doc.exists():
                backup_hash = fs.hash_file(backup_doc)
                observed["backup"] = backup_hash
                matches_before = current == backup_hash
        return observed, matches_plan, matches_before

    # pull: archivos fuente
    before_map: dict[str, str | None] = fingerprints.get("files_before") or {}
    plan_map: dict[str, str | None] = fingerprints.get("files_plan") or {}
    observed_files: dict[str, str | None] = {}
    matches_plan = bool(plan_map)
    matches_before = bool(before_map)

    all_paths = set(before_map) | set(plan_map)
    if not all_paths:
        return {"error": "sin fingerprints de archivos"}, False, False

    for path_str in sorted(all_paths):
        path = Path(path_str)
        current = fs.hash_file(path) if path.exists() else None
        observed_files[path_str] = current
        if path_str in plan_map:
            if current != plan_map[path_str]:
                matches_plan = False
        if path_str in before_map:
            if current != before_map[path_str]:
                matches_before = False
    # Un archivo del plan ausente o presente fuera de lugar invalida ambos.
    for path_str, expected in plan_map.items():
        if Path(path_str).exists() != (expected is not None):
            matches_plan = False
    return observed_files, matches_plan, matches_before


def _observe_versioning(root: Path, record: JournalRecord) -> tuple[dict, bool, bool]:
    """Clasificación de journals de versionado (plan TR-05, §18.3.3).

    - Árbol == commit destino → ``completed`` (aunque falte actualizar refs).
    - Archivos == ``hash_before`` → ``aborted``/``rolled_back`` según fase.
    - Estado mixto → ambiguo.
    """
    from gvba.domain.versioning import build_tree
    from gvba.infrastructure.versions import VersionStore

    fp = record.fingerprints or {}
    entries = record.manifest or []

    index_path = root / "backups" / "versions" / "index.json"
    index_now = fs.hash_file(index_path) if index_path.exists() else None

    after_ok = True
    before_ok = True
    for entry in entries:
        original = Path(entry.get("original_path", ""))
        current = fs.hash_file(original) if original.exists() else None
        if current != entry.get("hash_after"):
            after_ok = False
        if current != entry.get("hash_before"):
            before_ok = False

    tree_ok = False
    target_id = fp.get("target_commit")
    if target_id:
        try:
            config = load_config(root)
            store = VersionStore(root)
            target = store.read_commit(str(target_id))
            tree_ok = (
                build_tree(root, config.source).tree_hash == target.tree_hash
            )
        except Exception:
            tree_ok = False

    observed = {
        "index_changed": index_now != fp.get("index_before"),
        "files_total": len(entries),
        "files_match_after": after_ok,
        "files_match_before": before_ok,
        "tree_matches_target": tree_ok,
        "target_commit": target_id,
    }
    if tree_ok:
        return observed, True, False
    if before_ok:
        return observed, False, True
    return observed, False, False


def _complete_versioning(root: Path, record: JournalRecord) -> None:
    """Completa refs tras un commit de árbol verificado (plan TR-05, §18.3.5)."""
    from gvba.domain.versioning import build_tree
    from gvba.infrastructure.versions import VersionStore

    fp = record.fingerprints or {}
    target_id = fp.get("target_commit")
    if not target_id:
        raise ValueError("journal de versionado sin target_commit")
    config = load_config(root)
    store = VersionStore(root)
    target = store.read_commit(str(target_id))
    if build_tree(root, config.source).tree_hash != target.tree_hash:
        raise ValueError(
            "el árbol actual no coincide con el commit destino; "
            "use el procedimiento manual de docs/recovery.md"
        )
    index = store.load_index()
    if fp.get("new_head_branch"):
        branch = str(fp["new_head_branch"])
        if branch not in index.branches:
            raise ValueError(f"la rama '{branch}' ya no existe")
        index.head_branch = branch
    if "set_branch_head" in fp:
        index.branches[index.head_branch].head = fp.get("set_branch_head")
    index.branches[index.head_branch].updated_at_utc = fs.utc_now_iso()
    store.save_index(index)


def _complete_state(
    root: Path, config: Config, record: JournalRecord, adapter
) -> None:
    """Reconcilia ``state.json`` tras un commit verificado (§18.3, paso 5).

    El contenido ya coincide con el plan: la clasificación resultante es
    ``BOTH_*_EQUAL``/``DELETED_BOTH`` y el plan solo registra base.
    """
    from gvba.application.sync_ops import compute_new_state

    discovery = discover(root, config, adapter=adapter, offline=False)
    direction = Direction(record.command) if record.command in ("push", "pull") else Direction.PUSH
    plan = build_plan(
        discovery.classification,
        direction,
        config,
        delete_authorized=config.sync.delete_missing_components,
        bootstrap=discovery.bootstrap,
    )
    document_fingerprint = (
        discovery.office.document_fingerprint if discovery.office else None
    )
    new_state = compute_new_state(
        discovery,
        plan,
        config,
        document_fingerprint=document_fingerprint,
        operation_id=record.operation_id,
        kind=record.command,
    )
    StateStore(root).save_atomically(new_state)


def _cleanup_staging(root: Path, operation_id: str) -> None:
    import shutil

    staging = root / ".gvba" / "staging" / operation_id
    if staging.exists():
        try:
            shutil.rmtree(staging, ignore_errors=True)
        except OSError:
            pass


def _message_for(classification: str) -> str:
    return {
        CLASS_NONE: "sin journals pendientes",
        CLASS_ABORTED: "commit no iniciado; original intacto",
        CLASS_COMPLETED: "commit finalizado y contenido coincide con el plan",
        CLASS_ROLLED_BACK: "contenido idéntico al respaldo",
        CLASS_AMBIGUOUS: "resultado ambiguo; requiere intervención manual",
    }.get(classification, classification)


def lock_for_recovery(root: Path) -> LockManager:
    """Lock de proyecto para ``recover`` (§22.10): fail-fast → 12."""
    return LockManager(
        root, command="recover", operation_id=None, document=None, wait_seconds=0.0
    )
