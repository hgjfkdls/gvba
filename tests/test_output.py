"""Contrato de salida: ANSI seguro, sin bytes crudos y renders correctos.

Congela los arreglos de la incidencia "caracteres extraños `←[1m` en consola":

1. Sin TTY / sin soporte VT / ``NO_COLOR`` → nunca se emiten secuencias ANSI.
2. ``Errores (N):`` sin paréntesis extra.
3. Los abortos tempranos de ``status``/``diff`` publican ``summary`` en vez
   de mostrar "Válido: no" engañoso.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from conftest import run_cli
from gvba.cli import output
from gvba.cli.commands import diagnostics as diag_mod
from gvba.cli.commands.diagnostics import run_status
from gvba.cli.output import (
    Envelope,
    _use_color,
    enable_windows_vt,
    render_human,
)


# ---------------------------------------------------------------------------
# 1. Nunca bytes crudos de ANSI
# ---------------------------------------------------------------------------

def test_salida_pipe_no_contiene_ansi(tmp_path: Path):
    """Por canalización (no TTY) la salida es texto plano: cero ``\\x1b``."""
    proc = run_cli("create-project", str(tmp_path / "Demo"), "--json")
    assert proc.returncode == 0
    assert b"\x1b" not in proc.stdout

    proc = run_cli("status", "--offline", "--project", str(tmp_path / "Demo"))
    assert proc.returncode == 0
    assert b"\x1b" not in proc.stdout, "no debe emitir ANSI sin TTY"
    assert "Estado:" in proc.stdout.decode("utf-8", errors="replace")


def test_use_color_requiere_tty(monkeypatch):
    """Sin TTY → sin color, aunque ANSI esté soportado."""
    monkeypatch.setattr(output, "ANSI_SUPPORTED", True)
    monkeypatch.delenv("NO_COLOR", raising=False)

    class _Pipe:
        def isatty(self) -> bool:
            return False

    monkeypatch.setattr(output.sys, "stdout", _Pipe())
    assert _use_color(False) is False


def test_use_color_con_ansi_no_soportado(monkeypatch):
    """Si la consola no demostró soporte VT → sin color (nunca crudo)."""
    monkeypatch.setattr(output, "ANSI_SUPPORTED", False)
    monkeypatch.delenv("NO_COLOR", raising=False)

    class _Tty:
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr(output.sys, "stdout", _Tty())
    assert _use_color(False) is False
    assert _use_color(True) is False


def test_use_color_no_color_env(monkeypatch):
    """Convención NO_COLOR (no-color.org) desactiva el color."""
    monkeypatch.setattr(output, "ANSI_SUPPORTED", True)
    monkeypatch.setenv("NO_COLOR", "1")

    class _Tty:
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr(output.sys, "stdout", _Tty())
    assert _use_color(False) is False


def test_use_color_en_tty_con_soporte(monkeypatch):
    monkeypatch.setattr(output, "ANSI_SUPPORTED", True)
    monkeypatch.delenv("NO_COLOR", raising=False)

    class _Tty:
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr(output.sys, "stdout", _Tty())
    assert _use_color(False) is True
    assert _use_color(True) is False


def test_enable_windows_vt_devuelve_bool():
    """Debe poder llamarse en cualquier contexto (pipe en tests → False)."""
    result = enable_windows_vt()
    assert isinstance(result, bool)
    assert isinstance(output.ANSI_SUPPORTED, bool)


# ---------------------------------------------------------------------------
# 2. Typo del bloque de errores
# ---------------------------------------------------------------------------

def test_errores_sin_parentesis_extra():
    envelope = Envelope(command="status", success=False, exit_code=6)
    envelope.error("E_CONFLICT", "conflicto de prueba")
    text = render_human(envelope, no_color=True)
    assert "Errores (1):" in text
    assert "Errores (1)):" not in text


# ---------------------------------------------------------------------------
# 3. Resumen en abortos tempranos de status/diff
# ---------------------------------------------------------------------------

def _args(project: Path) -> argparse.Namespace:
    return argparse.Namespace(
        project=str(project),
        json=False,
        verbose=False,
        dry_run=False,
        yes=False,
        offline=False,
        no_color=True,
        operational=False,
        resolve=None,
        type=None,
        document=None,
        semver=None,
        description="",
        force=False,
        allow_signature_loss=False,
    )


def test_status_documento_abierto_publica_resumen(project, config, document, fake, monkeypatch):
    """§22.6: el early-run por documento abierto muestra el estado real."""
    from gvba.application.planning import discover

    fake.register_document(document, [], is_open=True)
    real_discovery = discover(project, config, adapter=fake, offline=False)
    monkeypatch.setattr(
        diag_mod, "discover", lambda *a, **k: real_discovery
    )

    envelope = run_status(_args(project))
    assert envelope.exit_code == 7
    assert envelope.success is False
    # Resumen presente y veraz (antes: "Válido: no" engañoso por clave ausente).
    assert envelope.summary["valid"] is True
    assert envelope.summary["aborted"] == "document_open"
    assert "state_status" in envelope.summary

    text = render_human(envelope, no_color=True)
    assert "Válido: sí" in text
    assert "Análisis abortado: document_open" in text
    assert "Válido: no" not in text


def test_status_office_no_disponible_publica_resumen(project, config, monkeypatch):
    """Early-run por Office no disponible → summary con valid + aborted."""
    from gvba.infrastructure.office.base import OfficeNotAvailable

    def _raise(*a, **k):
        raise OfficeNotAvailable("Office no disponible en el test")

    monkeypatch.setattr(diag_mod, "discover", _raise)
    envelope = run_status(_args(project))
    assert envelope.exit_code == 4
    assert envelope.summary["valid"] is True
    assert envelope.summary["aborted"] == "office_unavailable"
    assert any(e.code == "E_OFFICE_NOT_AVAILABLE" for e in envelope.errors)


def test_status_offline_con_exito_tiene_last_sync(project, config):
    """El camino normal sí publica last_sync (regresión del guard)."""
    envelope = run_status(argparse.Namespace(
        project=str(project), json=False, verbose=False, dry_run=False,
        yes=False, offline=True, no_color=True, operational=False,
        resolve=None, type=None, document=None, semver=None, description="",
        force=False, allow_signature_loss=False,
    ))
    assert envelope.exit_code == 0
    assert "last_sync" in envelope.summary
    assert "valid" in envelope.summary
