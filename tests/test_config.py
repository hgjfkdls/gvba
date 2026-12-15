"""Pruebas del contrato de ``config.gvba.json`` (§8)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from gvba.application.config import ConfigError, load_config
from gvba.domain import codes
from gvba.domain.components import Application


def _write_config(root: Path, data: dict) -> Path:
    path = root / "config.gvba.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _minimal(tmp_path: Path) -> dict:
    return {
        "schema_version": "1.0",
        "project": {"name": "P", "version": "1.0.0", "description": ""},
        "office": {"application": "excel", "document": ""},
        "paths": {"source": "./src", "backups": "./backups", "logs": "./logs"},
        "sync": {
            "backup_before_push": True,
            "backup_before_pull": True,
            "conflict_policy": "abort",
            "delete_missing_components": False,
            "adoption_policy": "all",
            "source_line_endings": "preserve",
        },
        "backup": {"enabled": True, "retain_operations": 20},
    }


def test_config_valida_carga(tmp_path: Path):
    _write_config(tmp_path, _minimal(tmp_path))
    config = load_config(tmp_path)
    assert config.name == "P"
    assert config.application is Application.EXCEL
    assert config.sync.adoption_policy == "all"
    assert config.source == (tmp_path / "src").resolve()
    assert config.backup.retain_operations == 20


def test_schema_version_incompatible_es_11(tmp_path: Path):
    data = _minimal(tmp_path)
    data["schema_version"] = "2.0"
    _write_config(tmp_path, data)
    with pytest.raises(ConfigError) as exc:
        load_config(tmp_path)
    assert exc.value.code == codes.E_SCHEMA_VERSION_MISMATCH


def test_json_invalido_es_3(tmp_path: Path):
    (tmp_path / "config.gvba.json").write_text("{no json", encoding="utf-8")
    with pytest.raises(ConfigError) as exc:
        load_config(tmp_path)
    assert exc.value.code == codes.E_CONFIG_INVALID


def test_campos_ausentes_es_3(tmp_path: Path):
    data = _minimal(tmp_path)
    del data["sync"]
    del data["project"]["version"]
    _write_config(tmp_path, data)
    with pytest.raises(ConfigError) as exc:
        load_config(tmp_path)
    assert exc.value.code == codes.E_CONFIG_INVALID
    assert any("sync" in m for m in exc.value.messages)
    assert any("version" in m for m in exc.value.messages)


def test_semver_invalido_es_3(tmp_path: Path):
    data = _minimal(tmp_path)
    data["project"]["version"] = "1.0"
    _write_config(tmp_path, data)
    with pytest.raises(ConfigError) as exc:
        load_config(tmp_path)
    assert exc.value.code == codes.E_CONFIG_INVALID
    assert any("SemVer" in m for m in exc.value.messages)


@pytest.mark.parametrize("application", ["excel", "word"])
def test_aplicaciones_validas(tmp_path: Path, application: str):
    data = _minimal(tmp_path)
    data["office"]["application"] = application
    _write_config(tmp_path, data)
    assert load_config(tmp_path).application is Application(application)


def test_aplicacion_invalida_es_3(tmp_path: Path):
    data = _minimal(tmp_path)
    data["office"]["application"] = "powerpoint"
    _write_config(tmp_path, data)
    with pytest.raises(ConfigError) as exc:
        load_config(tmp_path)
    assert exc.value.code == codes.E_CONFIG_INVALID


def test_extension_incoherente_es_3(tmp_path: Path):
    data = _minimal(tmp_path)
    data["office"]["document"] = str(tmp_path / "doc.docm")  # excel + .docm
    _write_config(tmp_path, data)
    with pytest.raises(ConfigError) as exc:
        load_config(tmp_path)
    assert exc.value.code == codes.E_EXTENSION_MISMATCH


def test_ruta_que_escapa_de_raiz_es_error(tmp_path: Path):
    data = _minimal(tmp_path)
    data["paths"]["source"] = "../fuente"
    _write_config(tmp_path, data)
    with pytest.raises(ConfigError) as exc:
        load_config(tmp_path)
    assert exc.value.code == codes.E_PATH_ESCAPE


def test_expansion_variable_entorno_precede_a_env(tmp_path: Path, monkeypatch):
    """§8.3: la variable de entorno real prevalece sobre .env (12-factor)."""
    data = _minimal(tmp_path)
    data["office"]["document"] = "${VBA_DOC}"
    _write_config(tmp_path, data)
    (tmp_path / ".env").write_text("VBA_DOC=desde-env\n", encoding="utf-8")
    monkeypatch.setenv("VBA_DOC", str(tmp_path / "real.xlsm"))
    config = load_config(tmp_path)
    doc, missing = config.resolve_document()
    assert missing == []
    assert doc == (tmp_path / "real.xlsm").resolve()


def test_expansion_desde_dotenv(tmp_path: Path):
    data = _minimal(tmp_path)
    data["office"]["document"] = "${VBA_DOC}"
    _write_config(tmp_path, data)
    (tmp_path / ".env").write_text(
        "# comentario\nVBA_DOC='desde.env.xlsm'\n", encoding="utf-8"
    )
    config = load_config(tmp_path)
    doc, missing = config.resolve_document()
    assert missing == []
    assert doc.name == "desde.env.xlsm"


def test_variable_sin_resolver_es_error(tmp_path: Path):
    """§8.3: E_ENV_UNDEFINED con el nombre; nunca cadena vacía."""
    data = _minimal(tmp_path)
    data["office"]["document"] = "${NO_EXISTE_ESTA_VAR}"
    _write_config(tmp_path, data)
    config = load_config(tmp_path)
    doc, missing = config.resolve_document()
    assert doc is None
    assert missing == ["NO_EXISTE_ESTA_VAR"]


def test_project_fingerprint_identitario(tmp_path: Path):
    """§11.5: fingerprint solo de campos identitarios."""
    data = _minimal(tmp_path)
    _write_config(tmp_path, data)
    fp1 = load_config(tmp_path).project_fingerprint()

    data["project"]["name"] = "OtroNombre"  # no identitario
    data["backup"]["retain_operations"] = 5
    _write_config(tmp_path, data)
    fp2 = load_config(tmp_path).project_fingerprint()
    assert fp1 == fp2

    data["sync"]["adoption_policy"] = "existing_only"  # identitario
    _write_config(tmp_path, data)
    fp3 = load_config(tmp_path).project_fingerprint()
    assert fp1 != fp3
    assert fp1.startswith("sha256:")


def test_config_ausente_es_3(tmp_path: Path):
    with pytest.raises(ConfigError) as exc:
        load_config(tmp_path)
    assert exc.value.code == codes.E_CONFIG_MISSING
