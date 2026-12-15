"""Comandos de versionado v1.1: ``commit``, ``log``, ``branch``, ``tag``,
``reset`` (plan §5).

- Solo lectura (``log``, listados): sin lock.
- Mutaciones de refs (``commit``, ``branch --create/--delete``, ``tag``,
  ``reset`` sin ``--hard``): lock fail-fast + RECOVERY_CHECK; protección por
  escritura atómica (plan §4.2).
- Mutaciones de árbol (``branch <nombre>``, ``reset --hard``): ciclo §13
  completo vía ``application/version_ops.py``.

Cero imports de Office (NFR-V004).
"""

from __future__ import annotations

import argparse
import sys
import uuid
from pathlib import Path

from gvba.application.config import Config
from gvba.application.version_ops import (
    E_DIRTY_TREE,
    is_tree_dirty,
    restore_tree,
    sync_pending,
)
from gvba.cli.commands.common import base_envelope, load_project, make_logger
from gvba.cli.output import Envelope
from gvba.domain import codes
from gvba.domain.versioning import (
    BranchRef,
    InvalidRefName,
    TagRef,
    build_manifest,
    build_tree,
    empty_manifest,
    validate_branch_name,
    validate_tag_name,
)
from gvba.infrastructure import fs
from gvba.infrastructure.journal_store import JournalStore
from gvba.infrastructure.locks import LockError, LockManager
from gvba.infrastructure.versions import (
    E_BRANCH_EXISTS,
    E_BRANCH_IS_HEAD,
    E_BRANCH_NOT_FOUND,
    E_BRANCH_NOT_MERGED,
    E_INVALID_REF_NAME,
    E_NO_COMMITS,
    E_TAG_EXISTS,
    E_TAG_NOT_FOUND,
    VersionError,
    VersionStore,
)

_LIMIT_MAX = 1000
_LIMIT_DEFAULT = 50


# ---------------------------------------------------------------------------
# Utilidades comunes
# ---------------------------------------------------------------------------

def _open(args: argparse.Namespace, command: str) -> tuple:
    root, config = load_project(args)
    return root, config, base_envelope(command, root, config)


def _check_branch_name(name: str) -> None:
    try:
        validate_branch_name(name)
    except InvalidRefName as exc:
        raise VersionError(E_INVALID_REF_NAME, str(exc), 2) from exc


def _check_tag_name(name: str) -> None:
    try:
        validate_tag_name(name)
    except InvalidRefName as exc:
        raise VersionError(E_INVALID_REF_NAME, str(exc), 2) from exc


def _fail(envelope: Envelope, exc: VersionError) -> Envelope:
    envelope.error(exc.code, exc.message)
    envelope.exit_code = exc.exit_code
    envelope.success = False
    return envelope


def _acquire(root: Path, command: str, envelope: Envelope):
    """Lock fail-fast (12) + RECOVERY_CHECK (10) para mutaciones (TR-03)."""
    manager = LockManager(
        root,
        command=command,
        operation_id=None,
        document=None,
        wait_seconds=0.0,
    )
    try:
        manager.acquire()
    except LockError as exc:
        envelope.error(codes.E_LOCKED, str(exc))
        envelope.exit_code = 12
        envelope.success = False
        return None, envelope
    pending = JournalStore(root).pending()
    if pending:
        journal = pending[0]
        manager.release()
        envelope.error(
            codes.E_RECOVERY_PENDING,
            f"journal incompleto {journal.operation_id} en fase "
            f"{journal.phase.value}; ejecute `gvba recover`",
        )
        envelope.operation_id = journal.operation_id
        envelope.exit_code = 10
        envelope.success = False
        return None, envelope
    return manager, envelope


def _sync_snapshot(root, config: Config) -> dict:
    """Contexto de sincronización offline para el manifest (plan §3.2)."""
    try:
        from gvba.application.planning import discover

        discovery = discover(root, config, offline=True)
        return {
            "state_status": discovery.state_status.value,
            "base_present": discovery.state is not None,
            "state_counts": discovery.classification.counts(),
        }
    except Exception:
        return {"state_status": "unknown", "base_present": False, "state_counts": {}}


def _state_reference(root: Path) -> dict:
    state = root / ".gvba" / "state.json"
    if not state.exists():
        return {"present": False}
    return {
        "present": True,
        "sha256": fs.hash_file(state),
        "note": "referencia; nunca se restaura (plan §1.3)",
    }


# ---------------------------------------------------------------------------
# gvba commit (plan §6.4, FR-V001/FR-V012)
# ---------------------------------------------------------------------------

def run_commit(args: argparse.Namespace) -> Envelope:
    root, config, envelope = _open(args, "commit")
    logger = make_logger(config, "commit", args, root=root)
    manager, envelope = _acquire(root, "commit", envelope)
    if manager is None:
        logger.close()
        return envelope
    try:
        store = VersionStore(root)
        index = store.load_index()
        branch = index.head_branch
        tree = build_tree(root, config.source)
        parent = index.head_commit

        # Idempotencia: árbol idéntico al tip → no-op (FR-V012).
        if parent is not None:
            tip = store.read_commit(parent)
            if tip.tree_hash == tree.tree_hash:
                envelope.warn(
                    codes.W_NOTHING_TO_COMMIT,
                    "sin cambios desde el último commit de la rama "
                    f"'{branch}' (árbol idéntico)",
                )
                envelope.summary = {
                    "noop": True,
                    "commit_id": parent,
                    "branch": branch,
                    "message": tip.message,
                    "files": tip.files_count,
                    "bytes": tip.total_bytes,
                    "tree_hash": tip.tree_hash,
                    "sync_counts": tip.sync.get("state_counts", {}),
                }
                envelope.exit_code = 0
                envelope.success = True
                return envelope

        sync = _sync_snapshot(root, config)
        manifest = build_manifest(
            message=args.message,
            parent=parent,
            branch=branch,
            tree=tree,
            sync=sync,
            state_reference=_state_reference(root),
            created_at_utc=fs.utc_now_iso(),
        )
        commit_id = store.write_commit(
            root, manifest, root / ".gvba" / "state.json"
        )
        index.branches[branch].head = commit_id
        index.branches[branch].updated_at_utc = fs.utc_now_iso()
        store.save_index(index)

        logger.info(
            "versioning.commit.created",
            f"commit {commit_id[:12]} en '{branch}'",
            commit_id=commit_id, branch=branch, files=len(tree.entries),
        )
        envelope.summary = {
            "noop": False,
            "commit_id": commit_id,
            "branch": branch,
            "parent": parent,
            "message": args.message,
            "files": len(tree.entries),
            "bytes": tree.total_bytes,
            "tree_hash": tree.tree_hash,
            "sync_counts": sync.get("state_counts", {}),
        }
        envelope.items = [
            {"path": e.path, "sha256": e.sha256, "size": e.size}
            for e in tree.entries
        ]
        envelope.exit_code = 0
        envelope.success = True
        return envelope
    except VersionError as exc:
        return _fail(envelope, exc)
    finally:
        manager.release()
        logger.close()


# ---------------------------------------------------------------------------
# gvba log (plan §6.9, FR-V002)
# ---------------------------------------------------------------------------

def run_log(args: argparse.Namespace) -> Envelope:
    root, config, envelope = _open(args, "log")
    logger = make_logger(config, "log", args, root=root)
    try:
        limit = int(getattr(args, "limit", _LIMIT_DEFAULT))
        if limit < 1 or limit > _LIMIT_MAX:
            raise VersionError(
                codes.E_USAGE,
                f"--limit debe estar entre 1 y {_LIMIT_MAX}",
                2,
            )
        store = VersionStore(root)
        index = store.load_index()
        branch_opt = getattr(args, "branch", None)
        if branch_opt is not None:
            if branch_opt not in index.branches:
                raise VersionError(
                    E_BRANCH_NOT_FOUND,
                    f"la rama '{branch_opt}' no existe",
                    6,
                )
            start = index.branches[branch_opt].head
            branch_name = branch_opt
        else:
            start = index.head_commit
            branch_name = index.head_branch

        commits = store.walk(start, limit)
        if not commits:
            envelope.warn(
                codes.W_NO_COMMITS,
                "no hay commits todavía en esta rama (use `gvba commit`)",
            )
        # Tags invertidos: commit → [nombres]
        tags_by_commit: dict[str, list[str]] = {}
        for name, tag in index.tags.items():
            tags_by_commit.setdefault(tag.commit, []).append(name)

        envelope.items = [
            {
                "commit_id": c.commit_id,
                "parent": c.parent,
                "created_at_utc": c.created_at_utc,
                "message": c.message,
                "files": c.files_count,
                "total_bytes": c.total_bytes,
                "tags": sorted(tags_by_commit.get(c.commit_id, [])),
                "sync_counts": c.sync.get("state_counts", {}),
            }
            for c in commits
        ]
        envelope.summary = {
            "total": len(commits),
            "branch": branch_name,
            "head": start,
            "limit": limit,
        }
        envelope.exit_code = 0
        envelope.success = True
        return envelope
    except VersionError as exc:
        return _fail(envelope, exc)
    finally:
        logger.close()


# ---------------------------------------------------------------------------
# gvba branch (plan §6.5/§6.6, FR-V003)
# ---------------------------------------------------------------------------

def run_branch(args: argparse.Namespace) -> Envelope:
    root, config, envelope = _open(args, "branch")
    logger = make_logger(config, "branch", args, root=root)
    name = getattr(args, "nombre", None)
    create = bool(getattr(args, "create", False))
    delete = bool(getattr(args, "delete", False))

    if create and delete:
        envelope.error(
            codes.E_USAGE, "no combine --create y --delete en la misma invocación"
        )
        envelope.exit_code = 2
        envelope.success = False
        logger.close()
        return envelope

    action = (
        "list" if name is None
        else "create" if create
        else "delete" if delete
        else "switch"
    )

    try:
        if action == "list":
            store = VersionStore(root)
            index = store.load_index()
            envelope.items = [
                {
                    "name": branch_name,
                    "head": ref.head,
                    "current": branch_name == index.head_branch,
                    "created_at_utc": ref.created_at_utc,
                }
                for branch_name, ref in sorted(index.branches.items())
            ]
            envelope.summary = {
                "action": "list",
                "head": index.head_branch,
                "branches": len(index.branches),
            }
            envelope.exit_code = 0
            envelope.success = True
            return envelope

        # --- mutaciones: lock + RECOVERY_CHECK (TR-03) ---
        manager, envelope = _acquire(root, "branch", envelope)
        if manager is None:
            logger.close()
            return envelope
        try:
            store = VersionStore(root)
            index = store.load_index()

            if action == "create":
                _check_branch_name(name)
                if name in index.branches:
                    raise VersionError(
                        E_BRANCH_EXISTS, f"la rama '{name}' ya existe", 6
                    )
                now = fs.utc_now_iso()
                # Nueva rama apunta al HEAD actual (como git, plan §6.5).
                index.branches[name] = BranchRef(
                    head=index.head_commit, created_at_utc=now, updated_at_utc=now
                )
                store.save_index(index)
                logger.info(
                    "versioning.branch.created", f"rama '{name}' creada",
                    branch=name, head=index.head_commit,
                )
                envelope.summary = {
                    "action": "create",
                    "name": name,
                    "head": index.head_commit,
                    "head_branch": index.head_branch,
                }
                envelope.items = [
                    {"name": name, "head": index.head_commit,
                     "current": False, "created_at_utc": now}
                ]
                envelope.exit_code = 0
                envelope.success = True
                return envelope

            if action == "delete":
                _check_branch_name(name)
                if name not in index.branches:
                    raise VersionError(
                        E_BRANCH_NOT_FOUND, f"la rama '{name}' no existe", 6
                    )
                if name == index.head_branch:
                    raise VersionError(
                        E_BRANCH_IS_HEAD,
                        f"no se puede borrar la rama actual "
                        f"('{index.head_branch}'); cambie primero con "
                        f"`gvba branch <otra>`",
                        6,
                    )
                if index.branches[name].head is not None and not store.is_merged(
                    index, name
                ):
                    raise VersionError(
                        E_BRANCH_NOT_MERGED,
                        f"la rama '{name}' no está totalmente fusionada en "
                        f"'{index.head_branch}'; no existe --force en v1.1 "
                        "(los commits se conservan; puede volver a crearla)",
                        6,
                    )
                del index.branches[name]
                store.save_index(index)
                logger.info(
                    "versioning.branch.deleted", f"rama '{name}' eliminada",
                    branch=name,
                )
                envelope.summary = {
                    "action": "delete",
                    "name": name,
                    "head_branch": index.head_branch,
                }
                envelope.exit_code = 0
                envelope.success = True
                return envelope

            # --- switch (árbol) ---
            _check_branch_name(name)
            if name not in index.branches:
                raise VersionError(
                    E_BRANCH_NOT_FOUND, f"la rama '{name}' no existe", 6
                )
            if name == index.head_branch:
                envelope.summary = {
                    "action": "switch",
                    "name": name,
                    "noop": True,
                    "head": name,
                }
                envelope.exit_code = 0
                envelope.success = True
                return envelope  # no-op (plan §6.6)

            dirty, _tree, _tip = is_tree_dirty(root, config, store, index)
            if dirty:
                raise VersionError(
                    E_DIRTY_TREE,
                    f"hay cambios sin commit en src/ respecto de "
                    f"'{index.head_branch}'; haga `gvba commit -m \"...\"` "
                    "primero (nunca se descarta trabajo, plan FR-V007)",
                    6,
                )

            branch_head = index.branches[name].head
            target = (
                store.read_commit(branch_head)
                if branch_head is not None
                else empty_manifest(
                    branch=name, created_at_utc=fs.utc_now_iso()
                )
            )
            operation_id = str(uuid.uuid4())
            outcome = restore_tree(
                root=root,
                config=config,
                store=store,
                target=target,
                command="branch-switch",
                operation_id=operation_id,
                logger=logger,
                new_head_branch=name,
            )
            envelope.operation_id = outcome.operation_id
            envelope.exit_code = outcome.exit_code
            envelope.success = outcome.success
            envelope.summary = {
                "action": "switch",
                "name": name,
                "head": name if outcome.success else index.head_branch,
                "noop": False,
                "restored_files": outcome.restored_files,
                "backup_id": outcome.backup_id,
                "sync_pending": outcome.sync_pending or {},
                "target": target.commit_id,
            }
            if outcome.error_code:
                envelope.error(outcome.error_code, outcome.error_message or "")
            else:
                logger.info(
                    "versioning.branch.switched",
                    f"cambiado a '{name}'",
                    branch=name, operation_id=outcome.operation_id,
                )
            return envelope
        finally:
            manager.release()
    except VersionError as exc:
        return _fail(envelope, exc)
    finally:
        logger.close()


# ---------------------------------------------------------------------------
# gvba tag (plan §6.8, FR-V005/FR-V017)
# ---------------------------------------------------------------------------

def run_tag(args: argparse.Namespace) -> Envelope:
    root, config, envelope = _open(args, "tag")
    logger = make_logger(config, "tag", args, root=root)
    name = getattr(args, "nombre", None)
    delete = bool(getattr(args, "delete", False))
    action = "list" if name is None else ("delete" if delete else "create")

    try:
        if action == "list":
            store = VersionStore(root)
            index = store.load_index()
            envelope.items = [
                {
                    "name": tag_name,
                    "commit": tag.commit,
                    "message": tag.message,
                    "created_at_utc": tag.created_at_utc,
                }
                for tag_name, tag in sorted(index.tags.items())
            ]
            envelope.summary = {
                "action": "list",
                "total": len(index.tags),
                "head": index.head_branch,
            }
            envelope.exit_code = 0
            envelope.success = True
            return envelope

        manager, envelope = _acquire(root, "tag", envelope)
        if manager is None:
            logger.close()
            return envelope
        try:
            store = VersionStore(root)
            index = store.load_index()
            _check_tag_name(name)

            if action == "delete":
                if name not in index.tags:
                    raise VersionError(
                        E_TAG_NOT_FOUND, f"el tag '{name}' no existe", 6
                    )
                # Solo la etiqueta: el commit subyacente queda intacto.
                del index.tags[name]
                store.save_index(index)
                logger.info(
                    "versioning.tag.deleted", f"tag '{name}' eliminado",
                    tag=name,
                )
                envelope.summary = {"action": "delete", "name": name}
                envelope.exit_code = 0
                envelope.success = True
                return envelope

            # create
            commit_ref = getattr(args, "commit", None)
            if commit_ref is not None:
                target_ref = store.resolve_ref(commit_ref, index)
                target_commit = target_ref.commit_id
            else:
                target_commit = index.head_commit
            if target_commit is None:
                raise VersionError(
                    E_NO_COMMITS,
                    "no hay commits en HEAD; haga `gvba commit` antes de "
                    "etiquetar",
                    6,
                )
            if name in index.tags:
                raise VersionError(
                    E_TAG_EXISTS,
                    f"el tag '{name}' ya existe (los tags son inmutables; "
                    "no hay --force en v1.1)",
                    6,
                )
            store.read_commit(target_commit)  # integridad (§6.10)
            now = fs.utc_now_iso()
            index.tags[name] = TagRef(
                commit=target_commit,
                message=getattr(args, "message", "") or "",
                created_at_utc=now,
            )
            store.save_index(index)
            logger.info(
                "versioning.tag.created", f"tag '{name}' → {target_commit[:12]}",
                tag=name, commit=target_commit,
            )
            envelope.summary = {
                "action": "create",
                "name": name,
                "commit": target_commit,
                "message": getattr(args, "message", "") or "",
            }
            envelope.items = [
                {"name": name, "commit": target_commit,
                 "message": getattr(args, "message", "") or "",
                 "created_at_utc": now}
            ]
            envelope.exit_code = 0
            envelope.success = True
            return envelope
        finally:
            manager.release()
    except VersionError as exc:
        return _fail(envelope, exc)
    finally:
        logger.close()


# ---------------------------------------------------------------------------
# gvba reset (plan §6.7, FR-V004)
# ---------------------------------------------------------------------------

def _confirm_reset(args: argparse.Namespace) -> bool:
    if getattr(args, "yes", False):
        return True
    if not sys.stdin.isatty() or getattr(args, "json", False):
        return False
    try:
        answer = input(
            "reset --hard reescribirá src/ desde el commit destino "
            "(se creará respaldo). ¿Continuar? [s/N] "
        ).strip().lower()
    except (EOFError, OSError):
        return False
    return answer in ("s", "si", "sí", "y", "yes")


def run_reset(args: argparse.Namespace) -> Envelope:
    root, config, envelope = _open(args, "reset")
    logger = make_logger(config, "reset", args, root=root)
    hard = bool(getattr(args, "hard", False))
    manager, envelope = _acquire(root, "reset", envelope)
    if manager is None:
        logger.close()
        return envelope
    try:
        store = VersionStore(root)
        index = store.load_index()
        destino = args.destino
        ref = store.resolve_ref(destino, index)

        if not hard:
            # Solo puntero: escritura atómica única, sin journal (plan §4.2).
            index.branches[index.head_branch].head = ref.commit_id
            index.branches[index.head_branch].updated_at_utc = fs.utc_now_iso()
            store.save_index(index)
            logger.info(
                "versioning.reset.applied",
                f"puntero '{index.head_branch}' → "
                f"{(ref.commit_id or 'sin commits')[:12]}",
                mode="pointer", target=ref.commit_id,
            )
            envelope.summary = {
                "mode": "pointer",
                "target": ref.commit_id,
                "target_kind": ref.kind,
                "target_name": ref.name,
                "branch": index.head_branch,
                "restored_files": 0,
                "sync_pending": sync_pending(root, config),
            }
            envelope.exit_code = 0
            envelope.success = True
            return envelope

        # --- hard ---
        target = (
            store.read_commit(ref.commit_id)
            if ref.commit_id is not None
            else empty_manifest(
                branch=index.head_branch, created_at_utc=fs.utc_now_iso()
            )
        )
        dirty, _tree, _tip = is_tree_dirty(root, config, store, index)
        if dirty:
            raise VersionError(
                E_DIRTY_TREE,
                "hay cambios sin commit en src/; haga `gvba commit -m \"...\"` "
                "primero (reset --hard nunca descarta trabajo, FR-V007)",
                6,
            )
        if not _confirm_reset(args):
            raise VersionError(
                codes.E_DELETE_NOT_AUTHORIZED,
                "reset --hard reescribe src/ y exige confirmación: use --yes "
                "en modo no interactivo (§12.6)",
                6,
            )

        operation_id = str(uuid.uuid4())
        outcome = restore_tree(
            root=root,
            config=config,
            store=store,
            target=target,
            command="reset-hard",
            operation_id=operation_id,
            logger=logger,
            new_branch_head=ref.commit_id,
        )
        envelope.operation_id = outcome.operation_id
        envelope.exit_code = outcome.exit_code
        envelope.success = outcome.success
        envelope.summary = {
            "mode": "hard",
            "target": ref.commit_id,
            "target_kind": ref.kind,
            "target_name": ref.name,
            "branch": index.head_branch,
            "restored_files": outcome.restored_files,
            "backup_id": outcome.backup_id,
            "sync_pending": outcome.sync_pending or {},
        }
        if outcome.success:
            envelope.items = [
                {"path": e.path, "sha256": e.sha256, "size": e.size}
                for e in target.files
            ]
        if outcome.error_code:
            envelope.error(outcome.error_code, outcome.error_message or "")
        else:
            logger.info(
                "versioning.reset.applied",
                f"hard reset → {target.commit_id[:12]}",
                mode="hard", target=target.commit_id,
                operation_id=outcome.operation_id,
            )
        return envelope
    except VersionError as exc:
        return _fail(envelope, exc)
    finally:
        manager.release()
        logger.close()
