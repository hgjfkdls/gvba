"""Punto de entrada de GVBA: parseo, despacho y códigos de salida (§22, §23).

En ``--json``, ``stdout`` contiene exclusivamente un documento JSON válido;
``stderr`` se reserva para fallos que impidan construir el envelope (§23.1).
"""

from __future__ import annotations

import argparse
import sys
from typing import Callable

from gvba import __version__
from gvba.cli import exit_codes
from gvba.cli.help_texts import (
    COMMAND_HELP,
    GLOBAL_EPILOG,
    format_epilog,
    hint_for,
)
from gvba.cli.commands import diagnostics, misc, project, sync, versioning
from gvba.cli.output import Envelope, emit, enable_windows_vt
from gvba.application.config import ConfigError
from gvba.application.paths import ProjectRootError
from gvba.application.project_ops import ProjectError
from gvba.domain import codes
from gvba.infrastructure.locks import LockError, RecoveryPendingError
from gvba.infrastructure.office.base import OfficeError
from gvba.infrastructure.persistence import StateFatal

_DESCRIPTION = (
    "GVBA — Modern Development for VBA.\n"
    "Modern VBA development made simple: sync, version, and manage\n"
    "Microsoft Office VBA projects from the command line."
)

#: Valores por defecto de las opciones transversales (§22.2).
_COMMON_DEFAULTS: dict[str, object] = {
    "project": None,
    "json": False,
    "verbose": False,
    "dry_run": False,
    "yes": False,
    "offline": False,
    "no_color": False,
}


def _common_options() -> argparse.ArgumentParser:
    """Opciones transversales con ``SUPPRESS`` para no pisar valores del padre."""
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--project", metavar="ruta", default=argparse.SUPPRESS,
        help="raíz del proyecto; si se omite usa el directorio actual",
    )
    common.add_argument(
        "--json", action="store_true", default=argparse.SUPPRESS,
        help="salida JSON estable; sin prompts",
    )
    common.add_argument(
        "--verbose", action="store_true", default=argparse.SUPPRESS,
        help="diagnóstico adicional, sin secretos",
    )
    common.add_argument(
        "--dry-run", action="store_true", default=argparse.SUPPRESS,
        help="plan completo sin cambios, backup ni estado",
    )
    common.add_argument(
        "--yes", action="store_true", default=argparse.SUPPRESS,
        help="confirma decisiones ya descritas por el plan",
    )
    common.add_argument(
        "--offline", action="store_true", default=argparse.SUPPRESS,
        help="status/diff: solo B y S; no toca Office",
    )
    common.add_argument(
        "--no-color", action="store_true", default=argparse.SUPPRESS,
        help="desactiva ANSI",
    )
    return common


class GvbaArgumentParser(argparse.ArgumentParser):
    """ArgumentParser con ayuda contextual cuando el uso es inválido (nivel 3).

    Además del mensaje estándar de argparse, imprime la pista
    ``gvba <comando> --help`` apuntando a la ayuda específica del comando.
    """

    _raw_args: list[str] = []

    def parse_args(self, args=None, namespace=None):  # type: ignore[override]
        # Se conservan los argumentos crudos para localizar el subcomando en
        # el mensaje de error (el error "unrecognized arguments" lo emite el
        # parser principal, cuyo prog es solo "gvba").
        self._raw_args = list(sys.argv[1:] if args is None else args)
        return super().parse_args(args, namespace)

    def error(self, message: str):  # type: ignore[override]
        self.print_usage(sys.stderr)
        subcommand = next(
            (t for t in self._raw_args if t in COMMAND_HELP), None
        )
        if subcommand:
            hint = f"Para ayuda específica: gvba {subcommand} --help"
        elif " " in self.prog:  # error emitido por el subparser ("gvba push")
            hint = f"Para ayuda específica: {self.prog} --help"
        else:
            hint = "Para ayuda específica: gvba <comando> --help"
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        print(hint, file=sys.stderr)
        raise SystemExit(exit_codes.INVALID_USAGE)


def build_parser() -> argparse.ArgumentParser:
    common = _common_options()
    parser = GvbaArgumentParser(
        prog="gvba",
        description=_DESCRIPTION,
        epilog=GLOBAL_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        parents=[common],
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"GVBA {__version__}",
        help="versión del ejecutable",
    )
    sub = parser.add_subparsers(
        dest="command",
        title="comandos",
        required=True,
        parser_class=GvbaArgumentParser,
    )

    # create-project (§22.3)
    p = sub.add_parser(
        "create-project",
        parents=[common],
        help="Crear proyecto",
        description="Crea la estructura completa de un proyecto GVBA.",
    )
    p.add_argument("ruta", help="nombre, ruta relativa o absoluta del proyecto")
    p.add_argument("--type", choices=["excel", "word"], help="aplicación objetivo")
    p.add_argument("--document", help="documento a vincular (no lo modifica)")
    p.add_argument(
        "--version", dest="semver", metavar="semver",
        help="versión SemVer del proyecto (predeterminado 0.0.1)",
    )
    p.add_argument("--description", default="", help="descripción del proyecto")
    p.add_argument(
        "--force", action="store_true", default=argparse.SUPPRESS,
        help="completa solo elementos ausentes; no sobrescribe",
    )

    # set-document (§22.4)
    p = sub.add_parser(
        "set-document",
        parents=[common],
        help="Asociar o cambiar el único documento",
        description="Asocia o cambia el documento Office del proyecto.",
    )
    p.add_argument(
        "ruta_documento", help="ruta del documento .xlsm/.docm/..."
    )
    p.add_argument("--type", choices=["excel", "word"], help="aplicación coherente")

    # validate (§22.5)
    p = sub.add_parser(
        "validate",
        parents=[common],
        help="Validar estructura/configuración",
        description="Validación estructural; con --operational incluye Office.",
    )
    p.add_argument(
        "--operational", action="store_true", default=argparse.SUPPRESS,
        help="incluye documento, Office, seguridad y acceso VBProject",
    )

    # status (§22.6)
    sub.add_parser(
        "status",
        parents=[common],
        help="Mostrar estados, conflictos y recuperación",
        description="Clasifica componentes y muestra conflictos y recuperación.",
    )

    # diff (§22.7)
    sub.add_parser(
        "diff",
        parents=[common],
        help="Mostrar diferencias sin modificar",
        description="Compara base, fuente y Office sin modificar nada.",
    )

    # push / pull (§22.8)
    p = sub.add_parser(
        "push",
        parents=[common],
        help="src/ hacia Office",
        description="Importa componentes desde src/ hacia Office.",
    )
    p.add_argument(
        "--allow-signature-loss", action="store_true", default=argparse.SUPPRESS,
        help="autoriza empujar sobre documento firmado (§20.4)",
    )
    sub.add_parser(
        "pull",
        parents=[common],
        help="Office hacia src/",
        description="Exporta componentes desde Office hacia src/.",
    )

    # backup (§22.9)
    sub.add_parser(
        "backup",
        parents=[common],
        help="Crear backup manual",
        description="Backup manual coherente del documento y de src/ (sin Office).",
    )

    # recover (§22.10)
    p = sub.add_parser(
        "recover",
        parents=[common],
        help="Diagnosticar y resolver journals interrumpidos",
        description=(
            "Diagnostica operaciones interrumpidas; --resolve solo con "
            "clasificación unívoca."
        ),
    )
    p.add_argument(
        "--resolve",
        choices=["completed", "rolled-back"],
        help="marca el journal como terminal si la clasificación es unívoca",
    )

    # --- versionado (v1.1, plan §5.1) ---
    p = sub.add_parser(
        "commit",
        parents=[common],
        help="Snapshot del src/ actual",
    )
    p.add_argument(
        "-m", "--message", required=True,
        help="mensaje del commit (obligatorio)",
    )

    p = sub.add_parser(
        "log",
        parents=[common],
        help="Historial de commits",
    )
    p.add_argument(
        "--limit", type=int, default=50,
        help="máximo de commits (1-1000; predeterminado 50)",
    )
    p.add_argument(
        "--branch", metavar="nombre",
        help="historial de otra rama (predeterminado: actual)",
    )

    p = sub.add_parser(
        "branch",
        parents=[common],
        help="Ramas: listar/crear/cambiar/borrar",
    )
    p.add_argument(
        "nombre", nargs="?",
        help="rama destino: se crea (--create), se borra (--delete) o se cambia",
    )
    p.add_argument(
        "--create", action="store_true", default=argparse.SUPPRESS,
        help="crear la rama desde HEAD (no cambia de rama)",
    )
    p.add_argument(
        "--delete", action="store_true", default=argparse.SUPPRESS,
        help="borrar solo si está totalmente fusionada (sin --force)",
    )

    p = sub.add_parser(
        "tag",
        parents=[common],
        help="Etiquetas SemVer sobre commits",
    )
    p.add_argument(
        "nombre", nargs="?",
        help="tag SemVer con 'v' opcional (p. ej. v1.2.0)",
    )
    p.add_argument(
        "-m", "--message", default="",
        help="mensaje del tag",
    )
    p.add_argument(
        "--commit", metavar="ref",
        help="commit/rama/tag destino (predeterminado: HEAD)",
    )
    p.add_argument(
        "--delete", action="store_true", default=argparse.SUPPRESS,
        help="borrar la etiqueta (el commit se conserva)",
    )

    p = sub.add_parser(
        "reset",
        parents=[common],
        help="Mover puntero / restaurar src/",
    )
    p.add_argument(
        "destino",
        help="commit (prefijo), rama o tag destino",
    )
    p.add_argument(
        "--hard", action="store_true", default=argparse.SUPPRESS,
        help="restaurar src/ desde el destino (exige --yes en no interactivo)",
    )

    # Ayuda específica por comando (nivel 2): una sola fuente de contenido
    # (help_texts) para no duplicar texto entre argparse, hints y JSON.
    # Nota: `_name_parser_map` y `_choices_actions` son API privada de
    # argparse; se usan de forma deliberada y están cubiertas por
    # tests/test_help.py (si cambia la API, la suite lo avisa).
    for name, info in COMMAND_HELP.items():
        sub_parser = sub._name_parser_map[name]
        sub_parser.description = info.description
        sub_parser.epilog = format_epilog(name)
        sub_parser.formatter_class = argparse.RawDescriptionHelpFormatter
    # Se ocultan las pseudo-acciones de la sección automática: la lista
    # agrupada del epílogo (GLOBAL_EPILOG) es la única presentación de
    # comandos, evitando duplicarlos en `gvba --help`.
    sub._choices_actions = []

    return parser


_HANDLERS: dict[str, Callable[[argparse.Namespace], Envelope]] = {
    "create-project": project.run_create_project,
    "set-document": project.run_set_document,
    "validate": diagnostics.run_validate,
    "status": diagnostics.run_status,
    "diff": diagnostics.run_diff,
    "push": sync.run_push,
    "pull": sync.run_pull,
    "backup": misc.run_backup,
    "recover": misc.run_recover,
    "commit": versioning.run_commit,
    "log": versioning.run_log,
    "branch": versioning.run_branch,
    "tag": versioning.run_tag,
    "reset": versioning.run_reset,
}

#: ProjectError → código de salida (§23.2, mapeo por comando).
_PROJECT_EXIT: dict[str, int] = {
    codes.E_SEMVER_INVALID: exit_codes.INVALID_CONFIG,
    codes.E_PROJECT_EXISTS: exit_codes.INVALID_CONFIG,
    codes.E_CONFIG_INVALID: exit_codes.INVALID_CONFIG,
    codes.E_EXTENSION_MISMATCH: exit_codes.INVALID_CONFIG,
    codes.E_DOCUMENT_MISSING: exit_codes.INVALID_CONFIG,  # set-document
    codes.E_LOCKED: exit_codes.LOCK_ACTIVE,
    codes.E_RECOVERY_PENDING: exit_codes.RECOVERY_REQUIRED,
}

_OFFICE_EXIT: dict[str, int] = {
    "E_OFFICE_NOT_AVAILABLE": exit_codes.OPERATIONAL_PRECONDITION,
    "E_DOCUMENT_MISSING": exit_codes.OPERATIONAL_PRECONDITION,
    "E_DOCUMENT_LOCKED": exit_codes.DOCUMENT_LOCKED,
    "E_DOCUMENT_READONLY": exit_codes.DOCUMENT_LOCKED,
    "E_VBA_ACCESS_DENIED": exit_codes.VBA_ACCESS_DENIED,
    "E_PROJECT_PROTECTED": exit_codes.VBA_ACCESS_DENIED,
    "E_VERIFICATION_FAILED": exit_codes.BACKUP_STAGING_FAILURE,
}


def _apply_defaults(args: argparse.Namespace) -> None:
    for name, value in _COMMON_DEFAULTS.items():
        if not hasattr(args, name):
            setattr(args, name, value)
    for name, value in {
        "dry_run": False,
        "yes": False,
        "offline": False,
        "no_color": False,
        "json": False,
        "verbose": False,
        "project": None,
        "operational": False,
        "force": False,
        "allow_signature_loss": False,
        "resolve": None,
        "type": None,
        "document": None,
        "semver": None,
        "description": "",
    }.items():
        if not hasattr(args, name):
            setattr(args, name, value)


def _error_envelope(
    command: str, code: str, messages: list[str], exit_code: int
) -> Envelope:
    envelope = Envelope(command=command, success=False, exit_code=exit_code)
    for message in messages:
        envelope.error(code, message)
    envelope.summary = {"error_code": code}
    return envelope


def _build_failure_envelope(
    command: str, exc: BaseException
) -> tuple[Envelope, int]:
    """Construye el envelope para una excepción de caso de uso (§23.2)."""
    if isinstance(exc, ConfigError):
        exit_code = (
            exit_codes.SCHEMA_INCOMPATIBLE
            if exc.code == codes.E_SCHEMA_VERSION_MISMATCH
            else exit_codes.INVALID_CONFIG
        )
        return _error_envelope(command, exc.code, exc.messages, exit_code), exit_code
    if isinstance(exc, ProjectRootError):
        return (
            _error_envelope(
                command, exc.code, [str(exc)], exit_codes.INVALID_CONFIG
            ),
            exit_codes.INVALID_CONFIG,
        )
    if isinstance(exc, ProjectError):
        exit_code = exc.exit_code or _PROJECT_EXIT.get(
            exc.code, exit_codes.INVALID_CONFIG
        )
        return (
            _error_envelope(command, exc.code, [exc.message], exit_code),
            exit_code,
        )
    if isinstance(exc, LockError):
        return (
            _error_envelope(
                command, codes.E_LOCKED, [str(exc)], exit_codes.LOCK_ACTIVE
            ),
            exit_codes.LOCK_ACTIVE,
        )
    if isinstance(exc, RecoveryPendingError):
        return (
            _error_envelope(
                command,
                codes.E_RECOVERY_PENDING,
                [str(exc)],
                exit_codes.RECOVERY_REQUIRED,
            ),
            exit_codes.RECOVERY_REQUIRED,
        )
    if isinstance(exc, StateFatal):
        return (
            _error_envelope(
                command, exc.code, [exc.message], exit_codes.SCHEMA_INCOMPATIBLE
            ),
            exit_codes.SCHEMA_INCOMPATIBLE,
        )
    if isinstance(exc, OfficeError):
        exit_code = _OFFICE_EXIT.get(exc.code, exit_codes.OPERATIONAL_PRECONDITION)
        return (
            _error_envelope(command, exc.code, [str(exc)], exit_code),
            exit_code,
        )
    if isinstance(exc, ImportError) and (
        "pywin32" in str(exc) or "win32" in str(exc)
    ):
        return (
            _error_envelope(
                command,
                "E_OFFICE_NOT_AVAILABLE",
                [f"pywin32 no disponible: {exc}"],
                exit_codes.OPERATIONAL_PRECONDITION,
            ),
            exit_codes.OPERATIONAL_PRECONDITION,
        )
    # Fallback: error inesperado interno (§23.2, código 1).
    return (
        _error_envelope(
            command,
            "E_INTERNAL",
            [f"error inesperado interno: {type(exc).__name__}: {exc}"],
            exit_codes.INTERNAL_ERROR,
        ),
        exit_codes.INTERNAL_ERROR,
    )


def _harden_streams() -> None:
    """Salida a prueba de consolas legacy (cp1252) sin romper Unicode (NFR-006).

    - TTY: se conserva la codificación de la consola y los caracteres fuera
      del juego se sustituyen (nunca ``UnicodeEncodeError``).
    - Canalizado/redirect: se emite UTF-8, igual que el envelope JSON, para
      que consumidores y agentes reciban UTF-8 estable.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            is_tty = stream.isatty()
        except (AttributeError, OSError):
            is_tty = False
        kwargs: dict = {"errors": "replace"}
        if not is_tty:
            kwargs["encoding"] = "utf-8"
        try:
            stream.reconfigure(**kwargs)  # type: ignore[union-attr]
        except (AttributeError, ValueError, OSError):
            pass
    # Consola interactiva: activar VT para que los colores se interpreten
    # (si no, el conhost clásico mostraría crudos ←[1m — §NFR-006).
    enable_windows_vt()


def _attach_hints(envelope: Envelope) -> None:
    """Nivel 3: sugiere documentación/acción en el primer error (§23.1).

    El hint es un campo opcional de ``errors[]`` (añadir campos es compatible
    con ``schema_version`` 1.0). En salida humana se muestra como
    ``→ <hint>`` bajo el error.
    """
    if not envelope.errors:
        return
    first = envelope.errors[0]
    if first.hint is None:
        first.hint = hint_for(first.code, envelope.exit_code)


def main(argv: list[str] | None = None) -> int:
    _harden_streams()
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # --help/--version → 0; uso inválido → 2
        code = exc.code
        if code is None:
            return exit_codes.SUCCESS
        if isinstance(code, int):
            return code
        print(str(code), file=sys.stderr)
        return exit_codes.INVALID_USAGE

    _apply_defaults(args)
    command = args.command
    handler = _HANDLERS[command]

    try:
        envelope = handler(args)
    except (BrokenPipeError, KeyboardInterrupt):
        print("operación interrumpida", file=sys.stderr)
        return exit_codes.INTERNAL_ERROR
    except SystemExit as exc:
        code = exc.code
        return code if isinstance(code, int) else exit_codes.INVALID_USAGE
    except Exception as exc:  # casos de uso y fallos inesperados
        envelope, _code = _build_failure_envelope(command, exc)

    _attach_hints(envelope)
    return emit(
        envelope,
        as_json=bool(args.json),
        no_color=bool(args.no_color),
    )


if __name__ == "__main__":
    sys.exit(main())
