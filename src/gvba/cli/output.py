"""Salida JSON estable (envelope §23.1) y render humano en español.

En ``--json``, ``stdout`` contiene exclusivamente un documento JSON válido.
``--verbose``, progreso y advertencias van al log de archivo; ``stderr`` se
reserva para fallo que impida construir el envelope (§23.1).

Idioma: claves JSON, enums, ``code`` y ``exit_code`` en inglés; salida humana
y ``--help`` en español (§23.1).
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from typing import Any, TextIO

from gvba.application.inventory import Diagnostic

SCHEMA_VERSION = "1.0"

#: ANSI habilitado en la consola actual. Se recalcula en el arranque con
#: ``enable_windows_vt()``: si la consola no puede interpretar secuencias
#: (conhost clásico sin VT, pipes...) se queda en False y **nunca** se
#: emiten bytes crudos (los usuarios verían ``←[1m``).
ANSI_SUPPORTED: bool = os.name != "nt"


@dataclass
class Envelope:
    command: str
    success: bool = True
    exit_code: int = 0
    mode: str = "full"  # full | offline | dry_run
    complete: bool = True
    operation_id: str | None = None
    bootstrap: bool = False
    project: dict[str, Any] | None = None
    safe_operations: dict[str, bool] | None = None
    summary: dict[str, Any] = field(default_factory=dict)
    items: list[Any] = field(default_factory=list)
    warnings: list[Diagnostic] = field(default_factory=list)
    errors: list[Diagnostic] = field(default_factory=list)

    # -- diagnósticos --------------------------------------------------------
    def warn(self, code: str, message: str, component_id: str | None = None) -> None:
        self.warnings.append(
            Diagnostic(code=code, message=message, component_id=component_id)
        )

    def error(self, code: str, message: str, component_id: str | None = None,
              path: str | None = None) -> None:
        diag = Diagnostic(
            code=code, message=message, component_id=component_id,
            path=path, severity="error",
        )
        if diag.hint is None:
            # Hint fino automático (nivel 3): disponible desde cualquier punto
            # de entrada, no solo desde main().
            from gvba.cli.help_texts import hint_for

            diag.hint = hint_for(code, self.exit_code)
        self.errors.append(diag)

    def extend_warnings(self, diagnostics: list[Diagnostic]) -> None:
        for diag in diagnostics:
            if diag.severity != "error":
                self.warnings.append(diag)
            else:
                self.errors.append(diag)

    # -- serialización -------------------------------------------------------
    def to_json(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "command": self.command,
            "success": self.success,
            "exit_code": self.exit_code,
            "mode": self.mode,
            "complete": self.complete,
            "operation_id": self.operation_id,
            "bootstrap": self.bootstrap,
            "project": self.project,
            "safe_operations": self.safe_operations,
            "summary": self.summary,
            "items": self.items,
            "warnings": [d.to_json() for d in self.warnings],
            "errors": [d.to_json() for d in self.errors],
        }

    def to_json_str(self) -> str:
        return json.dumps(self.to_json(), ensure_ascii=False, indent=2)


class _Style:
    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def _wrap(self, code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.enabled else text

    def bold(self, text: str) -> str:
        return self._wrap("1", text)

    def red(self, text: str) -> str:
        return self._wrap("31", text)

    def green(self, text: str) -> str:
        return self._wrap("32", text)

    def yellow(self, text: str) -> str:
        return self._wrap("33", text)

    def dim(self, text: str) -> str:
        return self._wrap("2", text)


def enable_windows_vt() -> bool:
    """Habilita ``ENABLE_VIRTUAL_TERMINAL_PROCESSING`` en stdout/stderr.

    En Windows, sin este modo el conhost clásico imprime las secuencias ANSI
    crudas (ESC se dibuja como ``←``). Si la consola no lo permite (pipe,
    archivo, host sin soporte) se devuelve ``False`` y no se emite ANSI.

    Returns:
        ``True`` si las secuencias ANSI serán interpretadas.
    """
    global ANSI_SUPPORTED
    if os.name != "nt":
        ANSI_SUPPORTED = True
        return True
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        STD_OUTPUT_HANDLE = -11
        STD_ERROR_HANDLE = -12
        ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
        supported = True
        for handle_id in (STD_OUTPUT_HANDLE, STD_ERROR_HANDLE):
            handle = kernel32.GetStdHandle(handle_id)
            if not handle:
                supported = False
                continue
            mode = ctypes.c_ulong(0)
            if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                supported = False  # no es consola (pipe/archivo)
                continue
            if not kernel32.SetConsoleMode(
                handle, mode.value | ENABLE_VIRTUAL_TERMINAL_PROCESSING
            ):
                supported = False
        ANSI_SUPPORTED = supported
        return supported
    except Exception:
        ANSI_SUPPORTED = False
        return False


def _use_color(no_color: bool) -> bool:
    """¿Se deben emitir secuencias ANSI?

    Nunca si: se pidió ``--no-color``, existe la variable ``NO_COLOR``
    (convención no-color.org), stdout no es TTY o la consola no demostró
    soporte de VT (garantía: nunca bytes crudos).
    """
    if no_color or os.environ.get("NO_COLOR"):
        return False
    if not sys.stdout.isatty():
        return False
    return ANSI_SUPPORTED


# ---------------------------------------------------------------------------
# Render humano
# ---------------------------------------------------------------------------

def render_human(envelope: Envelope, *, no_color: bool = False) -> str:
    style = _Style(_use_color(no_color))
    lines: list[str] = []
    cmd = envelope.command

    if cmd == "status":
        _render_status(envelope, style, lines)
    elif cmd == "diff":
        _render_diff(envelope, style, lines)
    elif cmd in ("push", "pull"):
        _render_plan(envelope, style, lines, cmd=cmd)
    elif cmd == "validate":
        _render_validate(envelope, style, lines)
    elif cmd == "backup":
        _render_backup(envelope, style, lines)
    elif cmd == "recover":
        _render_recover(envelope, style, lines)
    elif cmd in ("create-project", "set-document"):
        _render_project(envelope, style, lines, cmd=cmd)
    elif cmd in ("commit", "log", "branch", "tag", "reset"):
        _render_versioning(envelope, style, lines, cmd=cmd)
    else:
        _render_generic(envelope, style, lines)

    _render_diagnostics(envelope, style, lines)
    return "\n".join(lines).rstrip() + "\n"


def _project_header(envelope: Envelope, style: _Style, lines: list[str]) -> None:
    if envelope.project:
        name = envelope.project.get("name", "")
        root = envelope.project.get("root", "")
        lines.append(style.bold(f"Proyecto: {name}") + f"  ({root})")
        doc = envelope.project.get("document")
        if doc:
            lines.append(f"Documento: {doc}")
        elif envelope.command in ("status", "diff", "push", "pull"):
            lines.append(style.yellow("Documento: (sin asociar)"))
    lines.append("")


def _render_status(envelope: Envelope, style: _Style, lines: list[str]) -> None:
    _project_header(envelope, style, lines)
    s = envelope.summary
    lines.append(style.bold("Estado:"))
    # Solo se muestra lo que se pudo determinar: en un aborto temprano no se
    # inventan valores (antes mostraba "Válido: no" engañoso).
    if "valid" in s:
        lines.append(f"  Válido: {'sí' if s['valid'] else 'no'}")
    if s.get("aborted"):
        lines.append(
            style.yellow(
                f"  Análisis abortado: {s['aborted']} — el diagnóstico no se "
                "completó"
            )
        )
    if s.get("state_status"):
        lines.append(f"  state.json: {s['state_status']}")
    if envelope.bootstrap:
        lines.append(style.yellow("  Bootstrap: sin base previa (§14)"))
    if "last_sync" in s:
        last_sync = s["last_sync"]
        if last_sync:
            lines.append(
                f"  Última sincronización: {last_sync.get('kind')} "
                f"el {last_sync.get('completed_at_utc')}"
            )
        else:
            lines.append("  Última sincronización: (nunca)")
    lines.append(f"  Modo: {envelope.mode}  |  Completo: {'sí' if envelope.complete else 'no'}")
    lines.append("")

    counts = s.get("state_counts", {})
    if counts:
        lines.append(style.bold("Conteo por estado:"))
        for state_name, count in counts.items():
            lines.append(f"  {state_name:<34} {count}")
        lines.append("")

    blocking = [i for i in envelope.items if i.get("blocking_reason")]
    if blocking:
        lines.append(style.red(f"Bloqueantes ({len(blocking)}):"))
        for item in blocking:
            lines.append(
                f"  - {item['component_id']}: [{item.get('state')}] "
                f"{item.get('blocking_reason')}"
            )
        lines.append("")

    safe = envelope.safe_operations or {}
    if safe:
        lines.append(style.bold("Operaciones seguras:"))
        lines.append(
            f"  push: {'sí' if safe.get('push') else 'no'}   "
            f"pull: {'sí' if safe.get('pull') else 'no'}"
        )
        lines.append("")

    recovery = s.get("recovery")
    if recovery:
        lines.append(style.yellow(f"Recuperación pendiente: {recovery.get('phase')}"))
        lines.append(
            f"  operation_id: {recovery.get('operation_id')} — ejecute "
            "`gvba recover` para diagnosticar"
        )
        lines.append("")

    unmanaged = s.get("unmanaged_count", 0)
    if unmanaged:
        lines.append(style.dim(f"Componentes no administrados (diagnóstico): {unmanaged}"))
    broken = s.get("references_broken", 0)
    if broken:
        lines.append(style.yellow(f"Referencias rotas: {broken}"))


def _render_diff(envelope: Envelope, style: _Style, lines: list[str]) -> None:
    _project_header(envelope, style, lines)
    s = envelope.summary
    if s.get("aborted"):
        lines.append(
            style.yellow(
                f"Análisis abortado: {s['aborted']} — el diagnóstico no se "
                "completó"
            )
        )
        lines.append("")
    lines.append(
        style.bold("Resumen: ")
        + f"cambiados {s.get('changed', 0)}, añadidos {s.get('added', 0)}, "
        f"eliminados {s.get('deleted', 0)}, conflictivos {s.get('conflicted', 0)}, "
        f"binarios {s.get('binary', 0)}"
    )
    lines.append("")
    if not envelope.items:
        lines.append(style.green("Sin diferencias."))
        return
    for item in envelope.items:
        cid = item.get("component_id")
        change = item.get("change_type", "")
        state = item.get("state", "")
        header = f"{cid}  [{state}] ({change})"
        lines.append(style.bold(header))
        if item.get("binary"):
            binary = item["binary"]
            lines.append(
                f"  binario: tamaño {binary.get('size')} bytes, "
                f"sha256 {binary.get('sha256')}"
            )
        elif item.get("diff"):
            for diff_line in item["diff"].splitlines():
                lines.append(f"  {diff_line}")
        else:
            lines.append(style.dim("  (sin diff de texto disponible)"))
        lines.append("")


def _render_plan(
    envelope: Envelope, style: _Style, lines: list[str], *, cmd: str
) -> None:
    _project_header(envelope, style, lines)
    if envelope.mode == "dry_run":
        lines.append(style.yellow("--dry-run: plan sin ejecutar; no se modificó nada."))
        lines.append("")
    s = envelope.summary
    lines.append(style.bold(f"Plan {cmd}:"))
    lines.append(
        f"  acciones: {s.get('actions_total', 0)}  "
        f"confirmaciones requeridas: {s.get('requires_confirmation', 0)}  "
        f"bloqueos: {s.get('blocking', 0)}"
    )
    if s.get("by_action"):
        for action, count in s["by_action"].items():
            lines.append(f"    {action}: {count}")
    lines.append("")

    processable = [i for i in envelope.items if i.get("action")]
    if processable:
        lines.append(style.bold("Acciones:"))
        for item in processable:
            confirm = style.yellow(" [requiere confirmación]") if item.get("requires_confirmation") else ""
            risk = item.get("risk", "low")
            lines.append(
                f"  - {item.get('action'):<14} {item.get('component_id')} "
                f"({item.get('state')}, riesgo {risk}){confirm}"
            )
        lines.append("")

    blocking = [i for i in envelope.items if i.get("blocking_reason")]
    if blocking:
        lines.append(style.red(f"Plan bloqueado ({len(blocking)}):"))
        for item in blocking:
            lines.append(
                f"  - {item.get('component_id')}: [{item.get('state')}] "
                f"{item.get('blocking_reason')}"
            )
        lines.append(style.red(
            "No se aplicaron cambios: un conflicto bloquea la operación completa "
            "del proyecto (§12.5)."
        ))
        lines.append("")
    elif not envelope.success:
        lines.append(style.red("El plan no pudo completarse."))
        lines.append("")
    elif envelope.mode != "dry_run" and envelope.operation_id:
        lines.append(style.green(f"Operación completada ({envelope.operation_id})."))
        lines.append("")


def _render_validate(envelope: Envelope, style: _Style, lines: list[str]) -> None:
    _project_header(envelope, style, lines)
    s = envelope.summary
    lines.append(style.bold("Validación:"))
    lines.append(
        f"  errores: {s.get('errors_count', 0)}  "
        f"advertencias: {s.get('warnings_count', 0)}  "
        f"operacional: {'sí' if s.get('operational') else 'no'}"
    )
    lines.append("")
    if envelope.success and not envelope.errors:
        lines.append(style.green("Estructura y configuración válidas."))
    else:
        lines.append(style.red("Problemas detectados:"))
        for item in envelope.items:
            severity = item.get("severity", "error")
            loc = f" ({item['path']})" if item.get("path") else ""
            lines.append(f"  [{severity}] {item.get('code')}: {item.get('message')}{loc}")
    lines.append("")


def _render_backup(envelope: Envelope, style: _Style, lines: list[str]) -> None:
    _project_header(envelope, style, lines)
    s = envelope.summary
    lines.append(style.bold("Backup creado:"))
    lines.append(f"  id: {s.get('backup_id')}")
    lines.append(f"  ruta: {s.get('path')}")
    lines.append(f"  entradas: {s.get('entries')}  bytes: {s.get('bytes')}")
    lines.append("")


def _render_recover(envelope: Envelope, style: _Style, lines: list[str]) -> None:
    _project_header(envelope, style, lines)
    s = envelope.summary
    lines.append(style.bold("Recuperación:"))
    lines.append(f"  clasificación: {s.get('classification', 'ninguna')}")
    if s.get("phase"):
        lines.append(f"  fase del journal: {s['phase']}")
    if s.get("operation_id"):
        lines.append(f"  operation_id: {s['operation_id']}")
    lines.append("")
    for item in envelope.items:
        lines.append(f"  - {item.get('component_id', 'journal')}:")
        registered = item.get("registered", {})
        observed = item.get("observed", {})
        if registered:
            lines.append(f"      registrado: {registered}")
        if observed:
            lines.append(f"      observado: {observed}")
        if item.get("next_step"):
            lines.append(f"      siguiente paso: {item['next_step']}")
    lines.append("")
    if s.get("classification") == "none":
        lines.append(style.green("Sin journals pendientes."))


def _render_project(
    envelope: Envelope, style: _Style, lines: list[str], *, cmd: str
) -> None:
    s = envelope.summary
    if cmd == "create-project":
        lines.append(style.green(f"Proyecto creado: {s.get('project', {}).get('name')}"))
        lines.append(f"  raíz: {s.get('project', {}).get('root')}")
        created = s.get("created_elements", [])
        if created:
            lines.append("  elementos:")
            for element in created:
                lines.append(f"    - {element}")
        if envelope.bootstrap:
            lines.append(style.yellow("  siguiente: `gvba set-document <ruta>`"))
    else:  # set-document
        _project_header(envelope, style, lines)
        if s.get("noop"):
            lines.append(
                style.yellow(
                    "No-op: la ruta del documento ya estaba asociada "
                    "(NFR-011); no se archivó estado ni cambió nada."
                )
            )
        else:
            lines.append(style.green(f"Documento asociado: {s.get('document')}"))
            if s.get("archived_state"):
                lines.append(
                    style.yellow(
                        f"  estado anterior archivado: {s['archived_state']}"
                    )
                )
            lines.append("  se requiere un nuevo bootstrap (§22.4).")


def _render_generic(envelope: Envelope, style: _Style, lines: list[str]) -> None:
    _project_header(envelope, style, lines)
    if envelope.summary:
        lines.append(json.dumps(envelope.summary, ensure_ascii=False, indent=2))


def _render_sync_pending(summary: dict, style: _Style, lines: list[str]) -> None:
    """Estados de sincronización tras cambiar/restaurar (FR-V013)."""
    pending = {
        k: v for k, v in (summary.get("sync_pending") or {}).items()
        if k not in ("CLEAN", "ABSENT", "UNMANAGED") and v
    }
    if pending:
        lines.append("  Sincronización pendiente (gvba status / push / pull):")
        for state, count in sorted(pending.items()):
            lines.append(f"    {state}: {count}")
    else:
        lines.append(style.green("  Sincronización: sin cambios pendientes"))


def _render_versioning(envelope: Envelope, style: _Style, lines: list[str],
                       *, cmd: str) -> None:
    _project_header(envelope, style, lines)
    s = envelope.summary
    short = lambda value: str(value or "")[:12]

    if cmd == "commit":
        if s.get("noop"):
            lines.append(
                style.yellow(
                    f"Nada que committear: el árbol es idéntico a "
                    f"{short(s.get('commit_id'))} en '{s.get('branch')}' "
                    "(W_NOTHING_TO_COMMIT)."
                )
            )
        else:
            lines.append(
                style.green(
                    f"Commit creado: {short(s.get('commit_id'))} "
                    f"en '{s.get('branch')}'"
                )
            )
            lines.append(
                f"  archivos: {s.get('files')}  bytes: {s.get('bytes')}"
            )
            lines.append(f"  mensaje: {s.get('message')}")
        lines.append("")

    elif cmd == "log":
        if not envelope.items:
            lines.append(
                style.yellow(
                    "Sin commits todavía (use `gvba commit -m \"...\"`)."
                )
            )
        else:
            lines.append(
                style.bold(
                    f"Historial — rama '{s.get('branch')}' "
                    f"({s.get('total')} commit(s)):"
                )
            )
            for item in envelope.items:
                cid = short(item.get("commit_id"))
                fecha = str(item.get("created_at_utc", ""))[:16].replace("T", " ")
                tags = (
                    f"  [{', '.join(item['tags'])}]" if item.get("tags") else ""
                )
                lines.append(
                    f"  {cid}  {fecha}  {item.get('message', '')}{tags}"
                )
        lines.append("")

    elif cmd == "branch":
        action = s.get("action")
        if action == "list":
            lines.append(style.bold("Ramas:"))
            for item in envelope.items:
                mark = style.green("*") if item.get("current") else " "
                head = short(item.get("head")) or "sin-commits"
                lines.append(f"  {mark} {item['name']:<24} {head}")
            lines.append(style.dim(f"  HEAD = {s.get('head')}"))
        elif action == "create":
            lines.append(
                style.green(
                    f"Rama creada: {s.get('name')} → "
                    f"{short(s.get('head')) or 'sin commits'} "
                    "(no cambia de rama)"
                )
            )
        elif action == "delete":
            lines.append(style.green(f"Rama eliminada: {s.get('name')}"))
        elif action == "switch":
            if s.get("noop"):
                lines.append(
                    style.yellow(
                        f"Ya estás en la rama '{s.get('name')}' (no-op)."
                    )
                )
            else:
                lines.append(
                    style.green(
                        f"Cambiado a '{s.get('name')}' — "
                        f"{s.get('restored_files')} archivo(s) restaurados"
                    )
                )
                if s.get("backup_id"):
                    lines.append(f"  respaldo: {s.get('backup_id')}")
                _render_sync_pending(s, style, lines)
        lines.append("")

    elif cmd == "tag":
        action = s.get("action")
        if action == "list":
            if not envelope.items:
                lines.append(style.yellow("Sin tags (use `gvba tag v1.0.0`)."))
            else:
                lines.append(style.bold("Tags:"))
                for item in envelope.items:
                    lines.append(
                        f"  {item['name']:<12} → {short(item.get('commit'))}  "
                        f"{item.get('message', '')}"
                    )
        elif action == "create":
            lines.append(
                style.green(
                    f"Tag creado: {s.get('name')} → {short(s.get('commit'))}"
                )
            )
        elif action == "delete":
            lines.append(style.green(f"Tag eliminado: {s.get('name')}"))
        lines.append("")

    elif cmd == "reset":
        if s.get("mode") == "pointer":
            lines.append(
                style.green(
                    f"Puntero movido: '{s.get('branch')}' → "
                    f"{short(s.get('target')) or 'sin commits'} "
                    "(solo puntero; src sin cambios)"
                )
            )
        else:
            lines.append(
                style.green(
                    f"Árbol restaurado desde {short(s.get('target'))} — "
                    f"{s.get('restored_files')} archivo(s)"
                )
            )
            if s.get("backup_id"):
                lines.append(f"  respaldo: {s.get('backup_id')}")
            _render_sync_pending(s, style, lines)
        lines.append("")


def _render_diagnostics(envelope: Envelope, style: _Style, lines: list[str]) -> None:
    if envelope.warnings:
        lines.append(style.yellow(f"Advertencias ({len(envelope.warnings)}):"))
        for w in envelope.warnings:
            cid = f" [{w.component_id}]" if w.component_id else ""
            lines.append(f"  {w.code}{cid}: {w.message}")
        lines.append("")
    if envelope.errors:
        lines.append(style.red(f"Errores ({len(envelope.errors)}):"))
        for e in envelope.errors:
            cid = f" [{e.component_id}]" if e.component_id else ""
            lines.append(f"  {e.code}{cid}: {e.message}")
            if e.hint:
                lines.append(style.dim(f"      -> {e.hint}"))
        lines.append("")
    lines.append(
        style.dim(f"exit_code={envelope.exit_code} mode={envelope.mode} "
                  f"complete={'true' if envelope.complete else 'false'}")
    )


# ---------------------------------------------------------------------------
# Emisión
# ---------------------------------------------------------------------------

def emit(
    envelope: Envelope,
    *,
    as_json: bool,
    no_color: bool = False,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    """Emite el resultado y devuelve el ``exit_code``.

    En modo JSON, ``stdout`` lleva exclusivamente el envelope (§23.1),
    codificado en UTF-8 puro (bytes) para consumidores/agentes sin importar la
    codificación de la consola.
    """
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    try:
        if as_json:
            payload = (envelope.to_json_str() + "\n").encode("utf-8")
            buffer = getattr(out, "buffer", None)
            if buffer is not None:
                buffer.write(payload)
                buffer.flush()
            else:
                out.write(payload.decode("utf-8"))
                out.flush()
        else:
            out.write(render_human(envelope, no_color=no_color))
            out.flush()
    except (BrokenPipeError, OSError, UnicodeEncodeError) as exc:
        # Fallo que impide construir/envelopear la salida → stderr, exit 1.
        try:
            err.write(f"no se pudo emitir la salida: {exc}\n")
        except OSError:
            pass
        return 1
    return envelope.exit_code
