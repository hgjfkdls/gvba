"""Contrato del sistema de ayuda por comando (niveles 1-3).

- Nivel 1: `gvba --help` global agrupado.
- Nivel 2: `gvba <comando> --help` con secciones estándar.
- Nivel 3: hints contextuales en errores (JSON `errors[].hint` y salida
  humana) y en uso inválido (stderr).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import run_cli
from gvba.cli.help_texts import (
    COMMAND_HELP,
    EXIT_ORDER_TEXT,
    GLOBAL_EPILOG,
    format_epilog,
    hint_for,
)

COMMANDS = list(COMMAND_HELP)


# ---------------------------------------------------------------------------
# Nivel 1 — ayuda global
# ---------------------------------------------------------------------------

def test_help_global_exit_0():
    proc = run_cli("--help")
    assert proc.returncode == 0


def test_help_global_agrupado():
    """§N1: comandos agrupados por categoría con transversales y exit order."""
    out = run_cli("--help").stdout.decode("utf-8", errors="replace")
    assert "comandos por categoría:" in out
    for category in ("Proyecto:", "Sincronización:", "Diagnóstico y mantenimiento:"):
        assert category in out
    for command in COMMANDS:
        assert command in out
    # Opciones transversales y orden de evaluación normativo.
    assert "--dry-run" in out and "--offline" in out
    assert EXIT_ORDER_TEXT in out
    assert "docs/README.md" in out
    # Sin duplicado: la sección automática de argparse queda como metavar.
    assert out.count("comandos por categoría:") == 1


# ---------------------------------------------------------------------------
# Nivel 2 — ayuda por comando
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("command", COMMANDS)
def test_ayuda_por_comando_exit_0(command: str):
    proc = run_cli(command, "--help")
    assert proc.returncode == 0


@pytest.mark.parametrize("command", COMMANDS)
def test_ayuda_por_comando_secciones(command: str):
    """Cada `--help` incluye códigos, ejemplos y referencias a docs/."""
    out = run_cli(command, "--help").stdout.decode("utf-8", errors="replace")
    info = COMMAND_HELP[command]

    # Secciones estándar del epílogo.
    assert "Códigos de salida:" in out
    assert "Ejemplos:" in out
    assert "Ver también:" in out
    assert EXIT_ORDER_TEXT in out

    # Todos los códigos reales del comando aparecen.
    for code in info.exit_codes:
        assert str(code) in out.split("Códigos de salida:")[1].split("Ejemplos:")[0]

    # Al menos dos ejemplos reales.
    example_count = sum(1 for ex in info.examples if ex in out)
    assert example_count >= 2

    # Referencias a documentación.
    assert any(doc in out for doc in info.see_also)
    assert "docs/" in out

    # La descripción no se duplica (arriba como description; sin "Qué hace:"
    # en el epílogo).
    assert "Qué hace:" not in out
    first_line = info.description.strip().splitlines()[0]
    assert out.count(first_line) == 1


def test_ayuda_push_contenido_especifico():
    """La ayuda de push menciona sus reglas distintivas."""
    out = run_cli("push", "--help").stdout.decode("utf-8", errors="replace")
    assert "OPERACIÓN COMPLETA" in out
    assert "--allow-signature-loss" in out
    assert "docs/08-conflictos.md" in out


def test_ayuda_recover_menciona_resolve():
    out = run_cli("recover", "--help").stdout.decode("utf-8", errors="replace")
    assert "--resolve" in out
    assert "docs/recovery.md" in out


def test_format_epilog_sin_descripcion():
    """El epílogo no repite la descripción (la muestra argparse arriba)."""
    for command in COMMANDS:
        epilog = format_epilog(command)
        assert "Qué hace:" not in epilog
        assert "Ejemplos:" in epilog


def test_global_es_epilog_estatico():
    assert "comandos por categoría:" in GLOBAL_EPILOG
    assert EXIT_ORDER_TEXT in GLOBAL_EPILOG


# ---------------------------------------------------------------------------
# Nivel 3 — hints contextuales
# ---------------------------------------------------------------------------

def _broken_project(tmp_path: Path) -> Path:
    proc = run_cli("create-project", str(tmp_path / "Demo"), "--json")
    assert proc.returncode == 0
    (tmp_path / "Demo" / "config.gvba.json").write_text(
        '{"schema_version": "1.0"}', encoding="utf-8"
    )
    return tmp_path / "Demo"


def test_hint_en_json(tmp_path: Path):
    """errors[0].hint en el envelope JSON (campo opcional compatible)."""
    root = _broken_project(tmp_path)
    proc = run_cli("status", "--offline", "--json", "--project", str(root))
    assert proc.returncode == 3
    envelope = json.loads(proc.stdout.decode("utf-8"))
    first = envelope["errors"][0]
    assert first["code"] == "E_CONFIG_INVALID"
    assert first["hint"]
    assert "docs/05-configuracion.md" in first["hint"]


def test_hint_en_salida_humana(tmp_path: Path):
    root = _broken_project(tmp_path)
    proc = run_cli("status", "--offline", "--project", str(root))
    assert proc.returncode == 3
    out = proc.stdout.decode("utf-8", errors="replace")
    assert "-> Detalle por campo: docs/05-configuracion.md" in out


def test_hint_uso_invalido_en_stderr():
    """Uso inválido (exit 2) → pista hacia la ayuda del comando (nivel 3)."""
    proc = run_cli("push", "--bandera-fantasma")
    assert proc.returncode == 2
    err = proc.stderr.decode("utf-8", errors="replace")
    assert "gvba push --help" in err
    assert "error" in err


def test_hint_uso_invalido_comando_requerido():
    proc = run_cli("create-project")
    assert proc.returncode == 2
    err = proc.stderr.decode("utf-8", errors="replace")
    assert "gvba create-project --help" in err


@pytest.mark.parametrize(
    "error_code, expected_doc",
    [
        ("E_BLOCKED_PLAN", "docs/08-conflictos.md"),
        ("E_SIGNATURE_DETECTED", "docs/10-seguridad.md"),
        ("E_RECOVERY_PENDING", "docs/09-respaldos-y-recuperacion.md"),
        ("E_ENV_UNDEFINED", "docs/05-configuracion.md"),
        ("E_VBA_ACCESS_DENIED", "docs/10-seguridad.md"),
        ("E_LOCKED", "docs/11-solucion-de-problemas.md"),
        ("E_AMBIGUOUS_RECOVERY", "docs/recovery.md"),
        ("E_STATE_CORRUPT", "docs/09-respaldos-y-recuperacion.md"),
    ],
)
def test_hint_por_codigo_fino(error_code: str, expected_doc: str):
    hint = hint_for(error_code, 6)
    assert hint is not None
    assert expected_doc in hint


@pytest.mark.parametrize(
    "exit_code, expected_doc",
    [
        (4, "docs/11-solucion-de-problemas.md"),
        (6, "docs/08-conflictos.md"),
        (7, "docs/11-solucion-de-problemas.md"),
        (8, "docs/10-seguridad.md"),
        (10, "docs/09-respaldos-y-recuperacion.md"),
        (12, "docs/11-solucion-de-problemas.md"),
    ],
)
def test_hint_fallback_por_exit_code(exit_code: int, expected_doc: str):
    hint = hint_for(None, exit_code)
    assert hint is not None
    assert expected_doc in hint


def test_hint_none_para_exito():
    assert hint_for(None, 0) is None
    assert hint_for(None, 5) is None
