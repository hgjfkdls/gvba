"""Pruebas de inventario, identidad y planificación (§9, §15)."""

from __future__ import annotations

from pathlib import Path

from gvba.application.config import load_config
from gvba.application.inventory import build_source_inventory, write_artifact
from gvba.application.planning import (
    build_plan,
    classify_components,
    safe_operations,
)
from gvba.domain import codes
from gvba.domain.components import (
    Application,
    ComponentIdentity,
    ComponentKind,
)
from gvba.domain.states import ComponentState, Direction
from gvba.domain.state_model import ProjectState, StateComponentRecord

from conftest import make_office_component

MOD = "Option Explicit\nPublic Sub Hola()\nEnd Sub\n"


def _identity(name="modGeneral", kind=ComponentKind.STANDARD_MODULE):
    return ComponentIdentity(
        application=Application.EXCEL, kind=kind, internal_name=name
    )


def test_inventario_por_contenido_no_por_ruta(project: Path, config):
    """§9.2: el nombre del archivo es ubicación, no identidad."""
    # Archivo con nombre distinto de VB_Name
    target = project / "src/modules/NombreCualquiera.bas"
    target.write_text('Attribute VB_Name = "modReal"\n' + MOD, encoding="utf-8")

    artifacts, diagnostics = build_source_inventory(project, config)
    cid = "excel|standard_module||modReal"
    assert cid in artifacts
    assert artifacts[cid].name_mismatch is True
    assert any(d.code == codes.W_NAME_MISMATCH for d in diagnostics)
    # El siguiente pull lo reescribirá como modReal.bas (§9.2).
    assert artifacts[cid].path.name == "NombreCualquiera.bas"


def test_identidad_estable_component_id():
    """§9.2: component_id = application + kind + office_object_id + internal_name."""
    identity = _identity()
    assert identity.component_id == "excel|standard_module||modGeneral"
    doc = ComponentIdentity(
        application=Application.EXCEL,
        kind=ComponentKind.DOCUMENT_MODULE,
        internal_name="ThisWorkbook",
        office_object_id="ThisWorkbook",
    )
    assert doc.component_id == "excel|document_module|ThisWorkbook|ThisWorkbook"
    assert ComponentIdentity.parse(doc.component_id) == doc


def test_duplicados_son_identity_error(project: Path, config):
    """§9.2: dos artefactos con el mismo VB_Name en una categoría."""
    for name in ("a", "b"):
        (project / "src/modules" / f"{name}.bas").write_text(
            'Attribute VB_Name = "modDup"\n' + MOD, encoding="utf-8"
        )
    artifacts, diagnostics = build_source_inventory(project, config)
    cid = "excel|standard_module||modDup"
    assert artifacts[cid].duplicate_identity is True
    assert any(d.code == codes.E_IDENTITY_ERROR for d in diagnostics)

    classification = classify_components(artifacts, None, None, config)
    states = {c.component_id: c.state for c in classification.components}
    assert states[cid] is ComponentState.IDENTITY_ERROR


def test_artefacto_invalido(project: Path, config):
    """§12.2: parseo/codificación inválida → INVALID_ARTIFACT."""
    (project / "src/modules/malo.bas").write_bytes(b"Attribute VB_Name = \"malo\"\n\xff\xfe\x00")
    artifacts, diagnostics = build_source_inventory(project, config)
    cid = "excel|standard_module||malo"
    assert artifacts[cid].invalid is True
    classification = classify_components(artifacts, None, None, config)
    states = {c.component_id: c.state for c in classification.components}
    assert states[cid] is ComponentState.INVALID_ARTIFACT


def test_par_formulario_roto(project: Path, config):
    """§9.3: .frx sin .frm → artefacto inválido."""
    (project / "src/forms/huerfano.frx").write_bytes(b"\x00")
    artifacts, diagnostics = build_source_inventory(project, config)
    assert any(d.code == codes.E_INVALID_ARTIFACT for d in diagnostics)


def test_adopcion_existing_only(project: Path, config):
    """§9.5/§14: existing_only deja componentes Office sin src como UNMANAGED."""
    config = _set_adoption(project, "existing_only")
    src_text = 'Attribute VB_Name = "modExistente"\nOption Explicit\n'
    office = [
        make_office_component(ComponentKind.STANDARD_MODULE, "modNuevo", "Option Explicit\n"),
        make_office_component(ComponentKind.STANDARD_MODULE, "modExistente", src_text),
    ]
    (project / "src/modules/modExistente.bas").write_text(src_text, encoding="utf-8")
    from gvba.domain.components import OfficeInventory

    source, _ = build_source_inventory(project, config)
    inventory = OfficeInventory(components=office)
    classification = classify_components(source, inventory, None, config)
    states = {c.component_id: c.state for c in classification.components}
    assert states["excel|standard_module||modNuevo"] is ComponentState.UNMANAGED
    assert states["excel|standard_module||modExistente"] is ComponentState.BOTH_ADDED_EQUAL


def test_adopcion_all_adopta_en_bootstrap(project: Path, config):
    """§14.7: con adoption_policy=all el primer pull adopta todo lo soportado."""
    office = [
        make_office_component(ComponentKind.STANDARD_MODULE, "modA", "Option Explicit\n"),
    ]
    from gvba.domain.components import OfficeInventory

    inventory = OfficeInventory(components=office)
    classification = classify_components({}, inventory, None, config)
    states = {c.component_id: c.state for c in classification.components}
    assert states["excel|standard_module||modA"] is ComponentState.OFFICE_ADDED
    plan = build_plan(classification, Direction.PULL, config, bootstrap=True)
    assert not plan.blocked
    assert [i.action for i in plan.items] == ["create"]


def test_rename_no_es_delete_add(project: Path, config):
    """§9.2: renombrar archivo conserva identidad; no es delete+add."""
    # Base con hash del contenido actual
    text = 'Attribute VB_Name = "modGen"\n' + MOD
    write_artifact(project, _identity("modGen"), text, None)
    from gvba.domain.canonical import hash_text

    state = ProjectState(project_fingerprint=config.project_fingerprint())
    cid = "excel|standard_module||modGen"
    state.components[cid] = StateComponentRecord(
        kind="standard_module",
        internal_name="modGen",
        office_object_id=None,
        source_path="src/modules/modGen.bas",
        base_hash=hash_text(text),
        source_hash_at_commit=hash_text(text),
        office_hash_at_commit=hash_text(text),
    )
    # Renombro el archivo (mismo contenido, distinto nombre de archivo)
    old = project / "src/modules/modGen.bas"
    old.rename(project / "src/modules/renombrado.bas")

    artifacts, _ = build_source_inventory(project, config)
    from gvba.domain.components import OfficeInventory

    office = [
        make_office_component(ComponentKind.STANDARD_MODULE, "modGen", text),
    ]
    classification = classify_components(
        artifacts, OfficeInventory(components=office), state, config
    )
    states = {c.component_id: c.state for c in classification.components}
    # Identidad conservada: CLEAN (no SOURCE_DELETED + OFFICE_ADDED).
    assert states[cid] is ComponentState.CLEAN
    assert "excel|standard_module||renombrado" not in states


def test_safe_operations_bloquea_por_direccion(project: Path, config):
    """§15.14: push/pull seguros independientes."""
    office = [
        make_office_component(ComponentKind.STANDARD_MODULE, "modOffice", "Option Explicit\n"),
    ]
    (project / "src/modules/modSrc.bas").write_text(
        'Attribute VB_Name = "modSrc"\nOption Explicit\n', encoding="utf-8"
    )
    from gvba.domain.components import OfficeInventory

    source, _ = build_source_inventory(project, config)
    classification = classify_components(
        source, OfficeInventory(components=office), None, config
    )
    safe = safe_operations(classification, config)
    # modSrc bloquea pull (solo-en-fuente); modOffice bloquea push (solo-Office).
    assert safe["push"] is False
    assert safe["pull"] is False

    plan_push = build_plan(classification, Direction.PUSH, config)
    blocking_ids = {i.component_id for i in plan_push.blocking}
    assert "excel|standard_module||modOffice" in blocking_ids
    assert "excel|standard_module||modSrc" not in blocking_ids


def test_estado_bloqueante_no_produce_acciones_parciales(project: Path, config):
    """§12.5: un solo conflicto invalida el plan completo (sin acciones)."""
    src_modx = 'Attribute VB_Name = "modX"\nOption Explicit\n'
    src_mody = 'Attribute VB_Name = "modY"\nOption Explicit\n'
    (project / "src/modules/modX.bas").write_text(src_modx, encoding="utf-8")
    (project / "src/modules/modY.bas").write_text(src_mody, encoding="utf-8")
    office = [
        # modX divergente → conflicto; modY idéntico → procesable (register_base).
        make_office_component(
            ComponentKind.STANDARD_MODULE,
            "modX",
            'Attribute VB_Name = "modX"\nOption Explicit\n\' divergente\n',
        ),
        make_office_component(
            ComponentKind.STANDARD_MODULE, "modY", src_mody
        ),
    ]
    from gvba.domain.components import OfficeInventory

    source, _ = build_source_inventory(project, config)
    classification = classify_components(
        source, OfficeInventory(components=office), None, config
    )
    states = {c.component_id: c.state for c in classification.components}
    assert states["excel|standard_module||modX"] is ComponentState.BOTH_ADDED_CONFLICT
    assert states["excel|standard_module||modY"] is ComponentState.BOTH_ADDED_EQUAL

    plan = build_plan(classification, Direction.PULL, config)
    assert plan.blocked is True
    assert any(
        i.component_id.endswith("modX") for i in plan.blocking
    ), "el conflicto debe listarse como bloqueante"
    # modY sería procesable, pero el plan global está bloqueado (§12.5):
    # la ejecución no aplica ninguna acción parcial.
    assert any(
        i.action == "register_base" and i.component_id.endswith("modY")
        for i in plan.items
    )
    assert plan.summary()["blocking"] == 1


def _set_adoption(project: Path, policy: str):
    import json

    path = project / "config.gvba.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["sync"]["adoption_policy"] = policy
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return load_config(project)
