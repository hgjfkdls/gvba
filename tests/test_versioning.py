"""Puerta A — Modelo e infraestructura del versionado (plan §8, Fase A)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from gvba.domain.versioning import (
    DEFAULT_BRANCH,
    INDEX_SCHEMA_VERSION,
    BranchRef,
    Index,
    InvalidRefName,
    Manifest,
    build_manifest,
    build_tree,
    compute_tree_hash,
    validate_branch_name,
    validate_tag_name,
)
from gvba.infrastructure import fs
from gvba.infrastructure.versions import (
    E_COMMIT_CORRUPT,
    E_COMMIT_NOT_FOUND,
    E_INDEX_CORRUPT,
    E_USAGE_AMBIGUOUS,
    VersionError,
    VersionStore,
)
from gvba.domain.versioning import TagRef


@pytest.fixture
def store(project: Path) -> VersionStore:
    return VersionStore(project)


def _commit(store: VersionStore, project: Path, message: str, parent: str | None,
            branch: str = DEFAULT_BRANCH) -> str:
    """Simula un commit completo: snapshot + state de referencia + avance del
    puntero de rama (como hace el comando `gvba commit`, plan §6.4)."""
    tree = build_tree(project, project / "src")
    state_path = project / ".gvba" / "state.json"
    state_reference: dict = {"present": False}
    if state_path.exists():
        state_reference = {
            "present": True,
            "sha256": fs.hash_file(state_path),
            "note": "referencia; nunca se restaura (plan §1.3)",
        }
    manifest = build_manifest(
        message=message,
        parent=parent,
        branch=branch,
        tree=tree,
        sync={"state_status": "missing", "base_present": False, "state_counts": {}},
        state_reference=state_reference,
        created_at_utc="2026-12-14T18:00:00Z",
    )
    cid = store.write_commit(project, manifest, state_path)
    # Avance del puntero de la rama (atómico), como el comando real.
    idx = store.load_index()
    if branch not in idx.branches:
        idx.branches[branch] = BranchRef(None, "t", "t")
    idx.branches[branch].head = cid
    idx.branches[branch].updated_at_utc = "t1"
    store.save_index(idx)
    return cid


# ---------------------------------------------------------------------------
# Manifest e id content-addressed (FR-V001, FR-V015)
# ---------------------------------------------------------------------------

def test_manifest_round_trip_y_id_determinista(project: Path, store: VersionStore):
    tree = build_tree(project, project / "src")
    m = build_manifest(
        message="inicial", parent=None, branch="main", tree=tree,
        sync={}, state_reference={"present": False},
        created_at_utc="2026-12-14T18:00:00Z",
    )
    data = m.to_json()
    restaurado = Manifest.from_json(data)
    assert restaurado.commit_id == m.commit_id
    assert restaurado.compute_commit_id() == m.commit_id

    # Id estable ante reordenamiento de claves (json_canonical ordena).
    reordered = dict(reversed(list(data.items())))
    assert (
        Manifest.from_json(reordered).compute_commit_id() == m.commit_id
    )


def test_manifest_tampering_detectado(project: Path, store: VersionStore):
    """FR-V015: alterar el manifest invalida su commit_id."""
    cid = _commit(store, project, "msg", None)
    path = store.commits_dir / cid / "manifest.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["message"] = "alterado"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(VersionError) as exc:
        store.read_commit(cid)
    assert exc.value.code == E_COMMIT_CORRUPT
    assert exc.value.exit_code == 11
    # La copia ilegítima se archiva para diagnóstico (patrón §11.3).
    assert list(store.operations_dir.glob("commit-corrupt-*.json"))


def test_commit_schema_incompatible_es_11(project: Path, store: VersionStore):
    cid = _commit(store, project, "msg", None)
    path = store.commits_dir / cid / "manifest.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["manifest_schema_version"] = "9.9"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(VersionError) as exc:
        store.read_commit(cid)
    assert exc.value.exit_code == 11


def test_commit_canonicalization_incompatible_es_11(project: Path, store: VersionStore):
    """§10.3 / plan §3.5.3: no se comparan canonicalizaciones distintas."""
    cid = _commit(store, project, "msg", None)
    path = store.commits_dir / cid / "manifest.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["canonicalization_version"] = "0.9"
    # recalcular id para que solo falle por canonicalización
    m = Manifest.from_json(data)
    data["commit_id"] = m.compute_commit_id()
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(VersionError) as exc:
        store.read_commit(cid)
    assert exc.value.exit_code == 11


def test_commit_y_estado_de_referencia(project: Path, store: VersionStore):
    """FR-V001: snapshot de src + state.json de referencia (nunca restaurado)."""
    state = project / ".gvba" / "state.json"
    state.write_text('{"state_schema_version": "1.0"}', encoding="utf-8")
    cid = _commit(store, project, "con estado", None)
    commit_dir = store.commits_dir / cid
    assert (commit_dir / "state.json").exists()
    assert (commit_dir / "manifest.json").exists()
    manifest = store.read_commit(cid)
    assert manifest.state_reference["present"] is True
    assert manifest.state_reference["sha256"].startswith("sha256:")


def test_commit_vacio_permitido(project: Path, store: VersionStore):
    """Plan §10: árbol src vacío → commit legítimo de 0 archivos."""
    for p in (project / "src").rglob("*"):
        if p.is_file():
            p.unlink()
    cid = _commit(store, project, "vacío", None)
    manifest = store.read_commit(cid)
    assert manifest.files_count == 0
    assert manifest.tree_hash == compute_tree_hash([])


# ---------------------------------------------------------------------------
# Árbol canónico (FR-V006)
# ---------------------------------------------------------------------------

def test_tree_hash_canonico(project: Path):
    archivo = project / "src" / "modules" / "modA.bas"
    base = 'Attribute VB_Name = "modA"\nOption Explicit\n'
    archivo.write_text(base, encoding="utf-8", newline="")
    t1 = build_tree(project, project / "src")

    # CRLF no ensucia
    archivo.write_bytes(base.replace("\n", "\r\n").encode("utf-8"))
    t2 = build_tree(project, project / "src")
    assert t2.tree_hash == t1.tree_hash

    # BOM no ensucia
    archivo.write_bytes(b"\xef\xbb\xbf" + base.encode("utf-8"))
    t3 = build_tree(project, project / "src")
    assert t3.tree_hash == t1.tree_hash

    # Salto final no ensucia (canonicalización 1.1)
    archivo.write_bytes(base.rstrip("\n").encode("utf-8"))
    t4 = build_tree(project, project / "src")
    assert t4.tree_hash == t1.tree_hash

    # Cambio de contenido SÍ ensucia
    archivo.write_bytes((base + "' comentario\n").encode("utf-8"))
    t5 = build_tree(project, project / "src")
    assert t5.tree_hash != t1.tree_hash

    # Cambio en binario (.frx) SÍ ensucia
    frm = project / "src" / "forms" / "frmX.frm"
    frx = project / "src" / "forms" / "frmX.frx"
    frm.write_text("VERSION 5.00\n", encoding="utf-8", newline="")
    frx.write_bytes(b"\x00\x01")
    h1 = build_tree(project, project / "src").tree_hash
    frx.write_bytes(b"\x00\x02")
    h2 = build_tree(project, project / "src").tree_hash
    assert h1 != h2


def test_tree_paths_relativos_a_raiz(project: Path):
    """FR-V016: los paths del manifiesto son relativos a la raíz (posix)."""
    tree = build_tree(project, project / "src")
    for entry in tree.entries:
        assert not entry.path.startswith("/")
        assert "\\" not in entry.path
        assert entry.path.startswith("src/")


# ---------------------------------------------------------------------------
# Índice (FR-V011, plan §6.2)
# ---------------------------------------------------------------------------

def test_indice_bootstrap_y_round_trip(store: VersionStore):
    idx = store.load_index()
    assert idx.head_branch == DEFAULT_BRANCH
    assert idx.branches[DEFAULT_BRANCH].head is None
    assert idx.tags == {}

    idx.branches["fix-1"] = BranchRef("abc", "t0", "t1")
    idx.tags["v1.0.0"] = TagRef("abc", "release", "t0")
    store.save_index(idx)
    recargado = store.load_index()
    assert recargado.branches["fix-1"].head == "abc"
    assert recargado.tags["v1.0.0"].commit == "abc"
    assert recargado.index_schema_version == INDEX_SCHEMA_VERSION


def test_indice_corrupto_archiva_y_retira_11(store: VersionStore, project: Path):
    store.index_path.parent.mkdir(parents=True, exist_ok=True)
    store.index_path.write_text("{esto no es json", encoding="utf-8")

    with pytest.raises(VersionError) as exc:
        store.load_index()
    assert exc.value.code == E_INDEX_CORRUPT
    assert exc.value.exit_code == 11
    # Copia archivada + original retirado (patrón §11.3 / plan §3.5.4)
    assert list(store.operations_dir.glob("index-corrupt-*.json"))
    assert not store.index_path.exists()


def test_indice_version_incompatible_archiva_y_11(store: VersionStore):
    store.index_path.parent.mkdir(parents=True, exist_ok=True)
    store.index_path.write_text(
        json.dumps({"index_schema_version": "9.9", "head_branch": "main",
                    "branches": {"main": {"head": None}}}),
        encoding="utf-8",
    )
    with pytest.raises(VersionError) as exc:
        store.load_index()
    assert exc.value.exit_code == 11
    assert list(store.operations_dir.glob("index-version-*.json"))
    assert not store.index_path.exists()


def test_indice_estructura_invalida_es_corrupto(store: VersionStore):
    store.index_path.parent.mkdir(parents=True, exist_ok=True)
    store.index_path.write_text(
        json.dumps({"index_schema_version": "1.0", "head_branch": "fantasma",
                    "branches": {}}),
        encoding="utf-8",
    )
    with pytest.raises(VersionError) as exc:
        store.load_index()
    assert exc.value.code == E_INDEX_CORRUPT
    assert exc.value.exit_code == 11


# ---------------------------------------------------------------------------
# Resolución de refs (plan §6.3)
# ---------------------------------------------------------------------------

def test_resolve_rama_tag_y_commit(store: VersionStore, project: Path):
    cid = _commit(store, project, "inicial", None)
    idx = store.load_index()  # recargado tras el commit (avanza el head)

    rama = store.resolve_ref(DEFAULT_BRANCH, idx)
    assert rama.kind == "branch" and rama.commit_id == cid

    idx.tags["v1.1.0"] = TagRef(cid, "release", "t0")
    tag = store.resolve_ref("v1.1.0", idx)
    assert tag.kind == "tag" and tag.commit_id == cid

    prefijo = store.resolve_ref(cid[:10], idx)
    assert prefijo.kind == "commit" and prefijo.commit_id == cid


def test_resolve_inexistente_y_ambiguo(store: VersionStore, project: Path):
    idx = store.load_index()
    with pytest.raises(VersionError) as exc:
        store.resolve_ref("rama-que-no-existe", idx)
    assert exc.value.exit_code == 6

    with pytest.raises(VersionError) as exc:
        store.resolve_ref("deadbeef", idx)
    assert exc.value.code == E_COMMIT_NOT_FOUND
    assert exc.value.exit_code == 6

    # Prefijo ambiguo → exit 2 (sin leer manifests).
    store.commits_dir.mkdir(parents=True, exist_ok=True)
    (store.commits_dir / ("abcd1111" + "0" * 56)).mkdir(parents=True)
    (store.commits_dir / ("abcd2222" + "0" * 56)).mkdir(parents=True)
    with pytest.raises(VersionError) as exc:
        store.resolve_ref("abcd", idx)
    assert exc.value.code == E_USAGE_AMBIGUOUS
    assert exc.value.exit_code == 2


# ---------------------------------------------------------------------------
# Historial y fusión (plan §6.5.1, §6.9)
# ---------------------------------------------------------------------------

def test_walk_padres_con_limite(store: VersionStore, project: Path):
    c1 = _commit(store, project, "uno", None)
    c2 = _commit(store, project, "dos", c1)
    c3 = _commit(store, project, "tres", c2)

    cadena = store.walk(c3, limit=10)
    assert [c.message for c in cadena] == ["tres", "dos", "uno"]
    assert store.walk(c3, limit=2)[1].commit_id == c2
    assert store.walk(None, limit=5) == []


def test_is_merged(store: VersionStore, project: Path):
    c1 = _commit(store, project, "uno", None)
    c2 = _commit(store, project, "dos", c1)
    idx = store.load_index()
    idx.branches[DEFAULT_BRANCH] = BranchRef(c2, "t", "t")
    # rama cuyo tip es ancestro del HEAD → fusionada
    idx.branches["fusionada"] = BranchRef(c1, "t", "t")
    # rama con commits no alcanzables desde HEAD
    c3 = _commit(store, project, "otro", c1, branch="lateral")
    idx.branches["lateral"] = BranchRef(c3, "t", "t")

    assert store.is_merged(idx, "fusionada") is True
    assert store.is_merged(idx, "lateral") is False
    # Rama sin commits → fusionada (no hay nada que perder)
    idx.branches["vacia"] = BranchRef(None, "t", "t")
    assert store.is_merged(idx, "vacia") is True


# ---------------------------------------------------------------------------
# Validación de nombres (FR-V016 / plan §9 unidad)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("nombre", ["main", "fix-1", "fix/a.b", "release_2", "a" * 100])
def test_nombres_de_rama_validos(nombre: str):
    validate_branch_name(nombre)


@pytest.mark.parametrize(
    "nombre",
    ["../x", "-x", "x..y", "con//doble", "termina/", "termina.", "", "con espacios",
     "con:comodin", "a" * 101],
)
def test_nombres_de_rama_invalidos(nombre: str):
    with pytest.raises(InvalidRefName):
        validate_branch_name(nombre)


@pytest.mark.parametrize("nombre", ["1.0.0", "v1.0.0", "v1.2.3-rc.1", "1.2.3+build"])
def test_tags_semver_validos(nombre: str):
    validate_tag_name(nombre)


@pytest.mark.parametrize("nombre", ["v1.0", "release", "1.0.0.0", "version1", "vx.y.z"])
def test_tags_semver_invalidos(nombre: str):
    with pytest.raises(InvalidRefName):
        validate_tag_name(nombre)


def test_refs_no_se_materializan_como_rutas(store: VersionStore):
    """FR-V016/TR-10: los refs son claves JSON; nada de rutas."""
    idx = Index.bootstrap("t")
    # nombres hostiles para rutas pero válidos como claves
    validate_branch_name("fix/a.b")
    idx.branches["fix/a.b"] = BranchRef(None, "t", "t")
    store.save_index(idx)
    reloaded = store.load_index()
    assert "fix/a.b" in reloaded.branches
    # y no existe ningún directorio/archivo con ese nombre fuera de index.json
    assert not (store.versions_dir / "fix").exists()


# ---------------------------------------------------------------------------
# NFR-V004 — cero imports de Office en los módulos de versionado
# ---------------------------------------------------------------------------

def test_imports_sin_office():
    forbidden = ("win32com", "pythoncom", "pywintypes")
    base = Path(__file__).resolve().parents[1] / "src" / "gvba"
    modulos = [
        base / "domain" / "versioning.py",
        base / "infrastructure" / "versions.py",
        base / "cli" / "commands" / "versioning.py",
    ]
    revisados = 0
    for modulo in modulos:
        if not modulo.exists():
            continue  # se crea en fases posteriores
        texto = modulo.read_text(encoding="utf-8")
        for token in forbidden:
            assert token not in texto, f"{modulo.name} no debe referir {token}"
        revisados += 1
    assert revisados >= 2  # domain + infrastructure al menos (fase A)
