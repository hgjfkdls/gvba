"""Primitivas COM con pywin32: STA, instancias aisladas y liberación (§20.5).

- Hilo STA: ``pythoncom.CoInitialize()`` / ``CoUninitialize()`` en ``finally``.
- Instancias propias con ``DispatchEx``; no se reutiliza el cache ``gencache``
  entre ejecuciones ni se conecta a instancias abiertas.
- Macros deshabilitadas por instancia (``AutomationSecurity``) sin cambiar la
  configuración global del usuario.
- Sin UI ni diálogos; si Office requiere interacción, se aborta.
- Liberación en orden inverso con ``del`` + ``gc.collect()``.
"""

from __future__ import annotations

import gc
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from gvba.infrastructure.office.base import (
    DocumentInaccessible,
    OfficeNotAvailable,
    VbaAccessDenied,
)

#: msoAutomationSecurityForceDisable — deshabilita macros de esta instancia.
MSO_AUTOMATION_SECURITY_FORCE_DISABLE = 3

#: vbext_ct_StdModule / ClassModule / MSForm / Document
VBEXT_CT_STANDARD_MODULE = 1
VBEXT_CT_CLASS_MODULE = 2
VBEXT_CT_MSFORM = 3
VBEXT_CT_DOCUMENT_MODULE = 100


@contextmanager
def com_sta() -> Iterator[None]:
    """Inicializa y libera el apartamento STA de COM (§20.5)."""
    try:
        import pythoncom
    except ImportError as exc:  # pywin32 ausente → precondición operacional
        raise OfficeNotAvailable(
            f"pywin32 no está instalado; se requiere para automatizar Office: {exc}"
        ) from exc

    pythoncom.CoInitialize()
    try:
        yield
    finally:
        try:
            # Libera wrappers COM pendientes antes de salir del apartamento:
            # evita RPC_E_DISCONNECTED (0x80010108) en CoUninitialize.
            gc.collect()
            pythoncom.CoUninitialize()
        except Exception:
            pass


def dispatch_ex(prog_id: str):
    """Crea una instancia aislada de Office (nunca reutiliza abiertas)."""
    try:
        import win32com.client
    except ImportError as exc:
        raise OfficeNotAvailable(
            f"pywin32 no está instalado; se requiere para automatizar Office: {exc}"
        ) from exc

    try:
        return win32com.client.DispatchEx(prog_id)
    except Exception as exc:
        raise OfficeNotAvailable(
            f"No se pudo crear una instancia de {prog_id}: {exc}. "
            "Compruebe que Office esté instalado y sea automatizable."
        ) from exc


def release(*objects: object) -> None:
    """Descarta las referencias recibidas y fuerza la recolección de ciclos.

    Los argumentos solo se aceptan para que el llamante los pase aquí después
    de desreferenciarlos: la tupla se vacía antes de recolectar (un ``del``
    sobre una variable local no libera nada). El llamante debe dejar sus
    propias variables en ``None`` para que la recolección sea efectiva.
    """
    while objects:
        objects = objects[1:]
    gc.collect()


def pid_of(app) -> int | None:
    """PID del proceso de la instancia de Office (ventana principal)."""
    try:
        import ctypes

        hwnd = int(app.Hwnd)
        pid = ctypes.c_ulong(0)
        ctypes.windll.user32.GetWindowThreadProcessId(  # type: ignore[attr-defined]
            hwnd, ctypes.byref(pid)
        )
        return pid.value
    except Exception:
        return None


_SESSION_PID: int | None = None


def set_session_pid(pid: int | None) -> None:
    """Registra el PID de la instancia de Office de la sesión actual.

    Permite operar solo sobre ventanas de procesos creados por la herramienta
    (nunca sobre los del usuario, §20.5).
    """
    global _SESSION_PID
    _SESSION_PID = pid


def dismiss_activation_dialog() -> bool:
    """Cierra el Asistente de activación si aparece en **nuestra** instancia.

    Office sin activar abre un ``NUIDialog`` modal que rechaza toda
    automatización COM (RPC_E_CALL_REJECTED). Se cierra únicamente si el
    diálogo pertenece al PID de la sesión actual; jamás se tocan ventanas de
    procesos ajenos. Diagnóstico en ``docs/11-solucion-de-problemas.md``.
    """
    if _SESSION_PID is None:
        return False
    try:
        import win32gui
        import win32process
    except ImportError:
        return False
    targets: list[int] = []

    def _enum(hwnd, _):
        try:
            if win32process.GetWindowThreadProcessId(hwnd)[1] != _SESSION_PID:
                return
            if win32gui.GetClassName(hwnd) != "NUIDialog":
                return
            title = (win32gui.GetWindowText(hwnd) or "").lower()
            if "activaci" in title or "activation" in title:
                targets.append(hwnd)
        except Exception:
            return

    try:
        win32gui.EnumWindows(_enum, None)
    except Exception:
        return False
    for hwnd in targets:
        try:
            win32gui.PostMessage(hwnd, 0x0010, 0, 0)  # WM_CLOSE
        except Exception:
            continue
    return bool(targets)


def _orphan_evidence(app, reason: str) -> None:
    """Registra PID y evidencia de una instancia que no cerró (§20.5).

    Nunca mata procesos: solo deja constancia diagnóstica en
    ``%LOCALAPPDATA%\\GVBA\\logs\\office-orphan.log``.
    """
    try:
        import json as _json
        from datetime import datetime, timezone

        pid = pid_of(app)
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        log_dir = Path(base) / "GVBA" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        entry = {
            "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "pid": pid,
            "reason": reason,
            "action": "evidencia registrada; no se mata el proceso (§20.5)",
        }
        with open(log_dir / "office-orphan.log", "a", encoding="utf-8") as fh:
            fh.write(_json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def quit_with_retry(app, **quit_kwargs) -> None:
    """Cierra la instancia con reintento para no dejar huérfanos (§20.5).

    Un ``Quit`` rechazado (Excel procesando o VBE inicializando) se reintenta
    con la ventana visible y backoff; si aún así falla, se registra la
    evidencia del PID en lugar de matar procesos.
    """
    import time

    last_exc: Exception | None = None
    for attempt in range(5):
        try:
            app.Quit(**quit_kwargs)
            return
        except TypeError:
            # Firma sin kwargs (p. ej. Quit() de Excel sin SaveChanges).
            try:
                app.Quit()
                return
            except Exception as exc:  # noqa: PERF203
                last_exc = exc
        except Exception as exc:
            last_exc = exc
        try:
            app.Visible = True  # el VBE/Quit puede requerir ventana (§30)
        except Exception:
            pass
        dismiss_activation_dialog()  # el Asistente modal impide hasta Quit
        gc.collect()
        time.sleep(0.5 * (attempt + 1))
    _orphan_evidence(app, f"Quit falló 5 veces: {last_exc}")


def configure_app(app, *, application: str) -> None:
    """Configura la aplicación para automatización silenciosa y segura (§20.5)."""
    try:
        app.Visible = False
    except Exception:
        pass
    try:
        app.DisplayAlerts = 0 if application == "word" else False
    except Exception:
        pass
    # Macros deshabilitadas solo en esta instancia (no cambia al usuario).
    try:
        app.AutomationSecurity = MSO_AUTOMATION_SECURITY_FORCE_DISABLE
    except Exception:
        pass
    if application == "excel":
        # Sin diálogos: vínculos y enlaces externos no preguntan.
        try:
            app.AskToUpdateLinks = False
        except Exception:
            pass
        try:
            app.DisplayAlerts = False
        except Exception:
            pass


def file_is_locked(path: Path) -> bool:
    """Detecta documento abierto/bloqueado por otra instancia (§8.5, §20.2).

    Intenta abrir en escritura; Office retiene el archivo sin compartir
    escritura cuando lo tiene abierto.
    """
    try:
        with open(path, "r+b"):
            return False
    except OSError:
        return True


def file_is_readonly(path: Path) -> bool:
    """Detecta atributo de solo lectura en Windows."""
    try:
        mode = os.stat(path).st_mode
        return not (mode & 0o200)
    except OSError:
        return False


def translate_com_error(exc: BaseException, *, document: Path | None = None):
    """Mapea ``pywintypes.com_error`` a excepciones de dominio (§8.5, §20.3)."""
    text = str(exc)
    lowered = text.lower()
    if "programmatic access" in lowered or "trust access" in lowered:
        return VbaAccessDenied(
            "acceso programático al modelo VBA denegado: habilite 'Confiar en "
            "el acceso programático al modelo de objetos VBA' en Centro de "
            "confianza de Office (la herramienta NO lo activa automáticamente, "
            "§27.18)",
            protected=False,
        )
    if "password" in lowered or "protected" in lowered:
        return VbaAccessDenied(
            "proyecto VBA protegido: no se admiten contraseñas (§20.3)",
            protected=True,
        )
    if "cannot open" in lowered or "in use" in lowered or "locked" in lowered:
        return DocumentInaccessible(
            f"el documento {document} está abierto, en uso o bloqueado (§20.2)"
        )
    return None
