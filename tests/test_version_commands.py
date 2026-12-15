"""Puertas B/C/D — Comandos de versionado (plan §8 y §9: matriz de pruebas).

E2E por proceso externo para contrato, e in-process para flujos largos.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest

from conftest import run_cli
from gvba.cli.commands.versioning import run_branch, run_commit, run_log, run_reset, run_tag
from gvba.domain import codes
from gvba.infrastructure.journal_store import JournalStore
from gvba.infrastructure.locks import LockHolder, ProjectLock
from gvba.infrastructure.persistence import StateStore
from gvba.infrastructure.versions import VersionStore
from gvba.domain.versioning import build_tree


def _ns(project: Path, command: str, **kw) -> argparse.Namespace:
    base = dict(
        project=str(project), json=False, verbose=False, dry_run=False,
        yes=False, offline=False, no_color=True,
        # commit / tag
        message="", commit=None,
        # log
        limit=50, branch=None,
        # branch
        nombre=None, create=False, delete=False,
        # reset
        destino=None, hard=False,
    )
    base.update(kw)
    return argparse.Namespace(**base)


def _write(project: Path, rel: str, content: str) -> Path:
    path = project / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="")
    return path


MOD_A = 'Attribute VB_Name = "modA"\nOption Explicit\n'
MOD_B = 'Attribute VB_Name = "modB"\nOption Explicit\n'


# ===========================================================================
# Fase B — solo lectura
# ===========================================================================

def test_log_vacio_e2e(tmp_path: Path):
    """Escenario 1 del plan §9: proyecto vacío → log exit 0 con items=[]."""
    run_cli("create-project", str(tmp_path / "P"), "--json")
    proc = run_cli("log", "--json", "--project", str(tmp_path / "P"))
    assert proc.returncode == 0
    envelope = json.loads(proc.stdout.decode("utf-8"))
    assert envelope["command"] == "log"
    assert envelope["items"] == []
    assert envelope["summary"]["total"] == 0
    assert any(w["code"] == codes.W_NO_COMMITS for w in envelope["warnings"])


def test_contrato_json_versionado(tmp_path: Path):
    """FR-V014: contrato completo de los5 comandos por proceso externo."""
    root = tmp_path / "P"
    run_cli("create-project", str(root), "--json")

    checks = [
        (("commit", "-m", "inicial"), "commit", {"commit_id", "branch", "files", "tree_hash", "noop"}),
        (("log",), "log", {"total", "branch", "head", "limit"}),
        (("branch",), "branch", {"action", "head", "branches"}),
        (("tag",), "tag", {"action", "total", "head"}),
        (("reset", "main"), "reset", {"mode", "target", "sync_pending"}),
    ]
    for argv, command, keys in checks:
        proc = run_cli(*argv, "--json", "--project", str(root))
        envelope = json.loads(proc.stdout.decode("utf-8"))
        assert envelope["schema_version"] == "1.0"
        assert envelope["command"] == command
        assert envelope["exit_code"] == proc.returncode
        assert set(envelope["summary"]) >= keys, f"summary incompleto en {command}"
        # Sin ANSI en la salida por canalización
        assert b"\x1b" not in proc.stdout


def test_ayuda_de_comandos_versionados():
    for command in ("commit", "log", "branch", "tag", "reset"):
        proc = run_cli(command, "--help")
        assert proc.returncode == 0
        out = proc.stdout.decode("utf-8", errors="replace")
        assert "Ejemplos:" in out
        assert "docs/12-versionado.md" in out


# ===========================================================================
# Fase C — mutaciones de refs
# ===========================================================================

def test_commit_crea_snapshot_y_avanza_head(project: Path):
    """FR-V001: snapshot + avance del puntero + state de referencia."""
    _write(project, "src/modules/modA.bas", MOD_A)
    result = run_commit(_ns(project, "commit", message="inicial"))
    assert result.exit_code == 0 and result.success
    assert result.summary["files"] == 1
    assert result.summary["parent"] is None
    assert result.summary["sync_counts"] is not None

    store = VersionStore(project)
    index = store.load_index()
    cid = index.branches["main"].head
    assert cid == result.summary["commit_id"]
    manifest = store.read_commit(cid)
    assert manifest.files[0].path == "src/modules/modA.bas"
    assert manifest.state_reference["present"] is False  # FR-V010 / esc.10

    # El snapshot contiene los bytes exactos
    snapshot = store.commits_dir / cid / "src/modules/modA.bas"
    assert snapshot.read_text(encoding="utf-8") == MOD_A


def test_commit_con_state_de_referencia(project: Path):
    """FR-V001: state.json se copia como referencia (nunca se restaura)."""
    StateStore(project).save_atomically(
        __import__("gvba.domain.state_model", fromlist=["ProjectState"]).ProjectState(
            project_fingerprint="sha256:x"
        )
    )
    _write(project, "src/modules/modA.bas", MOD_A)
    result = run_commit(_ns(project, "commit", message="con state"))
    assert result.exit_code == 0
    store = VersionStore(project)
    cid = store.load_index().head_commit
    assert (store.commits_dir / cid / "state.json").exists()
    assert store.read_commit(cid).state_reference["present"] is True


def test_commit_no_op_w_nothing_to_commit(project: Path):
    """FR-V012: árbol idéntico al tip → no-op exit 0 + W_NOTHING_TO_COMMIT."""
    _write(project, "src/modules/modA.bas", MOD_A)
    assert run_commit(_ns(project, "commit", message="uno")).exit_code == 0
    segunda = run_commit(_ns(project, "commit", message="dos"))
    assert segunda.exit_code == 0
    assert segunda.summary["noop"] is True
    assert any(w.code == codes.W_NOTHING_TO_COMMIT for w in segunda.warnings)
    # Solo un commit en el historial
    log = run_log(_ns(project, "log"))
    assert log.summary["total"] == 1


def test_branch_create_list_delete_fusion(project: Path):
    """FR-V003: crear no cambia; borrar exige fusión y no ser HEAD."""
    _write(project, "src/modules/modA.bas", MOD_A)
    run_commit(_ns(project, "commit", message="base"))

    creada = run_branch(_ns(project, "branch", nombre="hotfix", create=True))
    assert creada.exit_code == 0
    assert creada.summary["action"] == "create"

    lista = run_branch(_ns(project, "branch"))
    names = {i["name"]: i for i in lista.items}
    assert names["hotfix"]["current"] is False
    assert names["main"]["current"] is True
    # hotfix nace apuntando al HEAD (fusionada por construcción)
    assert names["hotfix"]["head"] == names["main"]["head"]

    # rama actual → no se borra
    actual = run_branch(_ns(project, "branch", nombre="main", delete=True))
    assert actual.exit_code == 6

    # fusionada (tip compartido) → se borra
    ok = run_branch(_ns(project, "branch", nombre="hotfix", delete=True))
    assert ok.exit_code == 0
    assert "hotfix" not in {i["name"] for i in run_branch(_ns(project, "branch")).items}


def test_branch_delete_no_fusionada(project: Path):
    """Escenario 8: rama con commits no alcanzables → exit 6, sin --force."""
    _write(project, "src/modules/modA.bas", MOD_A)
    run_commit(_ns(project, "commit", message="base"))
    run_branch(_ns(project, "branch", nombre="lateral", create=True))
    # cambiar a lateral PRIMERO (create no cambia de rama) y commitear allí
    assert run_branch(_ns(project, "branch", nombre="lateral")).exit_code == 0
    _write(project, "src/modules/modB.bas", MOD_B)
    assert run_commit(_ns(project, "commit", message="en lateral")).exit_code == 0
    # volver a main (limpio vs tip actual de lateral)
    volver = run_branch(_ns(project, "branch", nombre="main"))
    assert volver.exit_code == 0, volver.error_message
    # lateral ya no está fusionada en main → delete bloqueado
    borrar = run_branch(_ns(project, "branch", nombre="lateral", delete=True))
    assert borrar.exit_code == 6
    assert borrar.errors[0].code == "E_BRANCH_NOT_MERGED"


def test_branch_create_duplicada(project: Path):
    run_branch(_ns(project, "branch", nombre="x", create=True))
    dup = run_branch(_ns(project, "branch", nombre="x", create=True))
    assert dup.exit_code == 6


def test_ref_name_invalido_es_2(project: Path):
    r = run_branch(_ns(project, "branch", nombre="../hacker", create=True))
    assert r.exit_code == 2
    assert r.errors[0].code == "E_INVALID_REF_NAME"


def test_tag_semver_inmutable(project: Path):
    """FR-V005: tags SemVer, inmutables, listables y borrables."""
    _write(project, "src/modules/modA.bas", MOD_A)
    run_commit(_ns(project, "commit", message="base"))

    creado = run_tag(_ns(project, "tag", nombre="v1.1.0", message="release"))
    assert creado.exit_code == 0
    assert creado.summary["commit"] == VersionStore(project).load_index().head_commit

    # FR-V017: project.version no cambia
    config = json.loads((project / "config.gvba.json").read_text(encoding="utf-8"))
    assert config["project"]["version"] == "0.0.1"

    dup = run_tag(_ns(project, "tag", nombre="v1.1.0", message="dup"))
    assert dup.exit_code == 6  # inmutable: mismo nombre → sin sobrescritura

    invalido = run_tag(_ns(project, "tag", nombre="release-cualquiera"))
    assert invalido.exit_code == 2

    lista = run_tag(_ns(project, "tag"))
    assert [i["name"] for i in lista.items] == ["v1.1.0"]

    borrado = run_tag(_ns(project, "tag", nombre="v1.1.0", delete=True))
    assert borrado.exit_code == 0
    assert run_tag(_ns(project, "tag")).items == []


def test_tag_en_head_vacio_es_6(project: Path):
    r = run_tag(_ns(project, "tag", nombre="v1.0.0"))
    assert r.exit_code == 6
    assert r.errors[0].code == "E_NO_COMMITS"


def test_tag_sobre_commit_por_prefijo(project: Path):
    _write(project, "src/modules/modA.bas", MOD_A)
    run_commit(_ns(project, "commit", message="base"))
    cid = VersionStore(project).load_index().head_commit
    r = run_tag(_ns(project, "tag", nombre="v2.0.0", commit=cid[:8]))
    assert r.exit_code == 0
    assert r.summary["commit"] == cid


def test_lock_ocupado_es_12(project: Path):
    """Escenario 6: lock de proyecto activo → fail-fast 12."""
    holder = LockHolder(
        pid=99999999, started_utc="2026-12-14T00:00:00Z", machine="otro",
        user="otro", command="push", project_root=str(project),
    )
    lock = ProjectLock(project, holder)
    lock.acquire()
    try:
        r = run_commit(_ns(project, "commit", message="x"))
        assert r.exit_code == 12
        assert r.errors[0].code == codes.E_LOCKED
    finally:
        lock.release()


def test_journal_pendiente_es_10(project: Path):
    """Escenario 6: recovery pendiente → 10 antes de mutar."""
    from gvba.domain.journal import JournalRecord, OperationPhase

    JournalStore(project).begin(JournalRecord(
        operation_id="op-p", command="push", tool_version="1.0.0",
        started_at_utc="2026-12-14T00:00:00Z",
        updated_at_utc="2026-12-14T00:00:00Z",
        phase=OperationPhase.STAGING, pid=99999999, user="t",
        machine="t", project_root=str(project),
    ))
    r = run_commit(_ns(project, "commit", message="x"))
    assert r.exit_code == 10
    assert r.errors[0].code == codes.E_RECOVERY_PENDING


def test_indice_corrupto_es_11_e2e(tmp_path: Path):
    """Escenario 7: JSON roto → archivado + retirado + exit 11."""
    root = tmp_path / "P"
    run_cli("create-project", str(root), "--json")
    index = root / "backups" / "versions" / "index.json"
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text("{roto", encoding="utf-8")

    proc = run_cli("log", "--json", "--project", str(root))
    assert proc.returncode == 11
    envelope = json.loads(proc.stdout.decode("utf-8"))
    assert envelope["errors"][0]["code"] == "E_INDEX_CORRUPT"
    assert envelope["errors"][0]["hint"]
    assert not index.exists()
    assert list((root / ".gvba" / "operations").glob("index-corrupt-*.json"))


def test_indice_atomico_no_queda_a_medias(project: Path, monkeypatch):
    """TR-01: fallo en os.replace → el índice queda intacto."""
    import os as os_module

    store = VersionStore(project)
    idx = store.load_index()
    idx.branches["nueva"] = idx.branches["main"].__class__(None, "t", "t")
    before = store.index_path.read_bytes() if store.index_path.exists() else None

    def _fail(*a, **k):
        raise OSError("simulación de fallo atómico")

    monkeypatch.setattr(os_module, "replace", _fail)
    with pytest.raises(OSError):
        store.save_index(idx)
    monkeypatch.undo()
    after = store.index_path.read_bytes() if store.index_path.exists() else None
    assert before == after  # sin cambios parciales


def test_commit_interrumpido_no_deja_commit_parcial(project: Path, monkeypatch):
    """Escenario 5 (commit): fallo en el renombrado → sin commit accesible."""
    import os as os_module

    _write(project, "src/modules/modA.bas", MOD_A)
    store = VersionStore(project)

    def _fail(*a, **k):
        raise OSError("simulación de interrupción")

    monkeypatch.setattr(os_module, "replace", _fail)
    r = run_commit(_ns(project, "commit", message="interrumpido"))
    monkeypatch.undo()
    assert r.exit_code == 1
    assert list(store.commits_dir.glob("*")) == []  # ningún commit parcial


# ===========================================================================
# Fase D — restauración (switch / reset --hard)
# ===========================================================================

def test_reset_puntero_no_modifica_archivos(project: Path):
    """FR-V004: sin --hard solo se mueve el puntero."""
    _write(project, "src/modules/modA.bas", MOD_A)
    run_commit(_ns(project, "commit", message="base"))
    run_branch(_ns(project, "branch", nombre="otra", create=True))
    run_branch(_ns(project, "branch", nombre="otra"))  # switch (sin cambios)

    antes = {p: p.read_bytes() for p in (project / "src").rglob("*") if p.is_file()}
    r = run_reset(_ns(project, "reset", destino="main"))
    assert r.exit_code == 0
    assert r.summary["mode"] == "pointer"
    # El puntero se mueve en la rama ACTUAL ('otra'); HEAD no cambia de rama.
    index = VersionStore(project).load_index()
    assert index.head_branch == "otra"
    assert index.branches["otra"].head == index.branches["main"].head
    despues = {p: p.read_bytes() for p in (project / "src").rglob("*") if p.is_file()}
    assert antes == despues  # idéntico byte a byte


def test_suciedad_bloquea_switch_y_reset_hard(project: Path):
    """Escenario 3 / FR-V007: nada se modifica ante árbol sucio."""
    _write(project, "src/modules/modA.bas", MOD_A)
    run_commit(_ns(project, "commit", message="base"))
    run_branch(_ns(project, "branch", nombre="f", create=True))
    # cambiar a f primero (create no cambia de rama) y dejar el árbol sucio
    assert run_branch(_ns(project, "branch", nombre="f")).exit_code == 0
    _write(project, "src/modules/sucio.bas", 'Attribute VB_Name = "sucio"\n')

    estado_previo = {
        "tree": build_tree(project, project / "src").tree_hash,
        "index": VersionStore(project).index_fingerprint(),
        "journals": len(list((project / ".gvba" / "operations").glob("*.json"))),
    }

    switch = run_branch(_ns(project, "branch", nombre="main"))
    assert switch.exit_code == 6
    assert switch.errors[0].code == "E_DIRTY_TREE"
    assert "gvba commit" in switch.errors[0].hint

    hard = run_reset(_ns(project, "reset", destino="main", hard=True, yes=True))
    assert hard.exit_code == 6
    assert hard.errors[0].code == "E_DIRTY_TREE"

    assert build_tree(project, project / "src").tree_hash == estado_previo["tree"]
    assert VersionStore(project).index_fingerprint() == estado_previo["index"]
    assert (
        len(list((project / ".gvba" / "operations").glob("*.json")))
        == estado_previo["journals"]
    )


def test_switch_restaura_archivos_con_backup(project: Path):
    """FR-V008/FR-V013: backup + manifiesto + árbol destino + sync_pending."""
    # main: modA ; luego rama f con modB
    _write(project, "src/modules/modA.bas", MOD_A)
    run_commit(_ns(project, "commit", message="main-1"))
    run_branch(_ns(project, "branch", nombre="f", create=True))
    run_branch(_ns(project, "branch", nombre="f"))
    _write(project, "src/modules/modB.bas", MOD_B)
    assert run_commit(_ns(project, "commit", message="f-1")).exit_code == 0

    # volver a main: modB desaparece, modA permanece
    r = run_branch(_ns(project, "branch", nombre="main"))
    assert r.exit_code == 0, r.error_message
    assert r.summary["restored_files"] == 1  # modB eliminado
    assert not (project / "src/modules/modB.bas").exists()
    assert (project / "src/modules/modA.bas").read_text(encoding="utf-8") == MOD_A

    # backup operacional del src/ con manifiesto verificado
    backups = list((project / "backups/operations").glob("*"))
    assert backups, "debe existir backup operacional"
    manifest = json.loads((backups[-1] / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["verification"]["ok"] is True
    assert any(e["role"] == "source" for e in manifest["entries"])

    # árbol destino alcanzado (tree_hash del tip de main)
    store = VersionStore(project)
    tip = store.read_commit(store.load_index().head_commit)
    assert build_tree(project, project / "src").tree_hash == tip.tree_hash

    # sync_pending publicado (FR-V013)
    assert isinstance(r.summary["sync_pending"], dict)


def test_switch_dos_veces_segunda_noop(project: Path):
    """NFR-V003: cambiar a la rama actual es no-op."""
    _write(project, "src/modules/modA.bas", MOD_A)
    run_commit(_ns(project, "commit", message="base"))
    r = run_branch(_ns(project, "branch", nombre="main"))
    assert r.exit_code == 0
    assert r.summary["noop"] is True


def test_reset_hard_exige_yes_no_interactivo(project: Path):
    _write(project, "src/modules/modA.bas", MOD_A)
    run_commit(_ns(project, "commit", message="base"))
    r = run_reset(_ns(project, "reset", destino="main", hard=True, yes=False))
    assert r.exit_code == 6
    assert r.errors[0].code == codes.E_DELETE_NOT_AUTHORIZED


def test_reset_hard_restaura_desde_tag(project: Path):
    """Escenario 4: tag → reset --hard restaura el árbol."""
    _write(project, "src/modules/modA.bas", MOD_A)
    run_commit(_ns(project, "commit", message="v1"))
    run_tag(_ns(project, "tag", nombre="v1.0.0", message="release"))
    # segundo commit con otro archivo
    _write(project, "src/modules/modB.bas", MOD_B)
    run_commit(_ns(project, "commit", message="v2"))

    r = run_reset(_ns(project, "reset", destino="v1.0.0", hard=True, yes=True))
    assert r.exit_code == 0, r.error_message
    assert r.summary["mode"] == "hard"
    assert not (project / "src/modules/modB.bas").exists()
    assert (project / "src/modules/modA.bas").exists()
    assert VersionStore(project).load_index().head_commit == (
        VersionStore(project).load_index().tags["v1.0.0"].commit
    )


def test_ciclo_completo_escenario_2(project: Path):
    """Escenario 2 del plan §9: ciclo commit/rama/reset completo."""
    # A
    assert run_commit(_ns(project, "commit", message="A")).exit_code == 0
    # editar + B
    _write(project, "src/modules/modA.bas", MOD_A)
    assert run_commit(_ns(project, "commit", message="B")).exit_code == 0
    # rama f + editar + C en f
    run_branch(_ns(project, "branch", nombre="f", create=True))
    run_branch(_ns(project, "branch", nombre="f"))
    _write(project, "src/modules/modB.bas", MOD_B)
    assert run_commit(_ns(project, "commit", message="C")).exit_code == 0
    # de vuelta a main (limpio vs tip de f) + D
    volver = run_branch(_ns(project, "branch", nombre="main"))
    assert volver.exit_code == 0, volver.error_message
    _write(project, "src/modules/modA.bas", MOD_A + "' D\n")
    assert run_commit(_ns(project, "commit", message="D")).exit_code == 0
    # a f (limpio vs tip de main) y reset --hard a main sobre f
    assert run_branch(_ns(project, "branch", nombre="f")).exit_code == 0
    r = run_reset(_ns(project, "reset", destino="main", hard=True, yes=True))
    assert r.exit_code == 0, r.error_message

    # árbol == commit D
    store = VersionStore(project)
    index = store.load_index()
    assert index.head_branch == "f"
    assert index.branches["f"].head == index.branches["main"].head
    d = store.read_commit(index.branches["main"].head)
    assert d.message == "D"
    assert build_tree(project, project / "src").tree_hash == d.tree_hash
    assert (project / "src/modules/modB.bas").exists() is False


def test_fallo_en_escritura_es_recovery_required(project: Path, monkeypatch):
    """Escenario 5: fallo en COMMITTING → exit 10 + journal pendiente."""
    import gvba.infrastructure.fs as fs_mod

    _write(project, "src/modules/modA.bas", MOD_A)
    run_commit(_ns(project, "commit", message="base"))
    run_branch(_ns(project, "branch", nombre="f", create=True))
    run_branch(_ns(project, "branch", nombre="f"))
    _write(project, "src/modules/modB.bas", MOD_B)
    run_commit(_ns(project, "commit", message="f-1"))

    real_write = fs_mod.atomic_write_bytes

    def _fail_en_src(path, data):
        s = str(path)
        # Solo se inyecta fallo en escrituras sobre src/ (no staging/backups/journal)
        if "staging" in s or "backups" in s or "operations" in s:
            return real_write(path, data)
        raise OSError("simulación de fallo en COMMITTING")

    # Además se bloquea la eliminación sobre src/ (el plan de este caso es un
    # borrado: modB no está en el destino).
    import pathlib

    real_unlink = pathlib.Path.unlink

    def _fail_unlink(self, *a, **k):
        s = str(self)
        if "staging" in s or "backups" in s or ".gvba" in s:
            return real_unlink(self, *a, **k)
        raise OSError("simulación de fallo en COMMITTING (delete)")

    monkeypatch.setattr(fs_mod, "atomic_write_bytes", _fail_en_src)
    monkeypatch.setattr(pathlib.Path, "unlink", _fail_unlink)
    r = run_branch(_ns(project, "branch", nombre="main"))
    monkeypatch.undo()

    assert r.exit_code == 10
    assert JournalStore(project).pending(), "journal debe quedar RECOVERY_REQUIRED"

    # recover clasifica: los archivos previos siguen intactos → rolled_back
    from gvba.application.recovery import diagnose, resolve_recovery

    diag = diagnose(project)
    assert diag.classification == "rolled_back"
    res = resolve_recovery(
        project, "rolled-back", yes=True, interactive=False, confirm=None
    )
    assert res.resolved is True
    assert JournalStore(project).pending() == []


def test_recuperacion_completa_versionado(project: Path, monkeypatch):
    """TR-05: fallo al guardar refs tras escribir → diagnose completed →
    resolve completa las refs."""
    from gvba.application.recovery import diagnose, resolve_recovery
    from gvba.infrastructure.versions import VersionStore as VS

    _write(project, "src/modules/modA.bas", MOD_A)
    run_commit(_ns(project, "commit", message="base"))
    run_branch(_ns(project, "branch", nombre="f", create=True))
    run_branch(_ns(project, "branch", nombre="f"))
    _write(project, "src/modules/modB.bas", MOD_B)
    run_commit(_ns(project, "commit", message="f-1"))

    # vuelve a main y prepara cambios para restaurar en f... mejor: reset --hard
    # dentro de f hacia su propio tip no cambia nada; usemos switch a main con
    # fallo puntual en save_index (refs sin actualizar tras escribir árbol).
    run_branch(_ns(project, "branch", nombre="main"))

    def _fail(*a, **k):
        raise OSError("simulación de fallo guardando refs")

    monkeypatch.setattr(VS, "save_index", _fail)
    r = run_branch(_ns(project, "branch", nombre="f"))
    monkeypatch.undo()
    assert r.exit_code == 10
    assert JournalStore(project).pending()

    diag = diagnose(project)
    assert diag.classification == "completed", diag.message

    res = resolve_recovery(
        project, "completed", yes=True, interactive=False, confirm=None
    )
    assert res.resolved is True, res.message
    assert JournalStore(project).pending() == []
    # refs completados: HEAD en f
    assert VersionStore(project).load_index().head_branch == "f"


def test_journal_solo_en_mutaciones_de_arbol(project: Path):
    """FR-V009 / plan §4.2: las refs se protegen por atomicidad; el journal
    existe solo cuando se modifican archivos del usuario."""
    operations = project / ".gvba" / "operations"

    _write(project, "src/modules/modA.bas", MOD_A)
    run_commit(_ns(project, "commit", message="base"))          # refs → sin journal
    run_branch(_ns(project, "branch", nombre="r1", create=True))  # refs → sin journal
    run_tag(_ns(project, "tag", nombre="v1.0.0"))               # refs → sin journal
    run_reset(_ns(project, "reset", destino="main"))            # puntero → sin journal
    assert list(operations.glob("*.json")) == []

    # Cambio de rama (reescribe src/) → journal durable y terminal
    run_branch(_ns(project, "branch", nombre="r1"))
    journals = list(operations.glob("*.json"))
    assert journals, "switch debe crear journal"
    assert JournalStore(project).pending() == []  # terminal (COMPLETED)


def test_state_ausente_no_bloquea_commit(tmp_path: Path):
    """Escenario 10: sin state.json el commit funciona (referencia ausente)."""
    root = tmp_path / "P"
    run_cli("create-project", str(root), "--json")
    assert not (root / ".gvba" / "state.json").exists()
    proc = run_cli("commit", "-m", "inicial", "--json", "--project", str(root))
    assert proc.returncode == 0
    envelope = json.loads(proc.stdout.decode("utf-8"))
    assert envelope["summary"]["noop"] is False
