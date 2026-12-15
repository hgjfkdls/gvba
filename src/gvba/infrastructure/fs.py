"""Primitivas de sistema de archivos (§7.3, §11.3, NFR-006).

- Escritura atómica: temporal + ``flush``/``fsync`` + ``os.replace`` (NTFS).
- Rutas largas (>260) con prefijo ``\\\\?\\`` cuando corresponde.
- Nombres y rutas Unicode soportados; comparación de rutas insensible a
  mayúsculas/minúsculas en Windows.
"""

from __future__ import annotations

import json
import os
import platform
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Re-export desde dominio: hashing canónico vive en dominio; la infraestructura
# lo reutiliza para fingerprints y manifiestos.
from gvba.domain.canonical import (  # noqa: F401 — re-export público
    hash_bytes,
    hash_file,
    sha256_hex,
)

#: Longitud a partir de la cual se aplica el prefijo de ruta larga de Windows.
_LONG_PATH_THRESHOLD = 240


class JsonCorrupt(Exception):
    """Archivo JSON ilegible o con estructura inválida."""


class PathEscape(Exception):
    """Una ruta configurada intenta escapar de la raíz del proyecto (§7.3.5)."""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    """Timestamp UTC en formato ISO-8601 con ``Z`` (``2026-12-09T18:00:00Z``)."""
    return utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_stamp() -> str:
    """Timestamp compacto para nombres de archivo/dir (``20261209T180000Z``)."""
    return utc_now().strftime("%Y%m%dT%H%M%SZ")


def win_long(path: Path) -> Path:
    """Aplica el prefijo ``\\\\?\\`` a rutas absolutas largas en Windows (NFR-006)."""
    if os.name != "nt":
        return path
    s = str(path)
    if len(s) < _LONG_PATH_THRESHOLD or s.startswith("\\\\?\\"):
        return path
    if s.startswith("\\\\"):  # UNC: \\?\server\share\...
        return Path("\\\\?\\" + s)
    return Path("\\\\?\\" + s)


def normalize(path: Path | str, *, base: Path | None = None) -> Path:
    """Normaliza a ruta absoluta resolviendo ``.``/``..`` (§7.3.4)."""
    p = Path(path)
    if not p.is_absolute():
        p = (base or Path.cwd()) / p
    return Path(os.path.normpath(str(p)))


def same_path(a: Path | str, b: Path | str) -> bool:
    """Comparación de rutas insensible a mayúsculas en Windows (§7.3.7)."""
    sa, sb = str(a), str(b)
    if os.name == "nt":
        return sa.replace("/", "\\").lower() == sb.replace("/", "\\").lower()
    return sa == sb


def ensure_within(root: Path, candidate: Path, *, label: str) -> Path:
    """Impide que una ruta de configuración escape de la raíz (§7.3.5)."""
    root_n = normalize(root)
    cand_n = normalize(candidate, base=root_n)
    try:
        cand_n.relative_to(root_n)
    except ValueError as exc:
        raise PathEscape(
            f"la ruta {label} {candidate} escapa de la raíz del proyecto {root_n}"
        ) from exc
    return cand_n


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Escritura atómica: temporal en el mismo volumen + ``os.replace`` (§11.3)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(win_long(tmp), win_long(path))
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def atomic_write_text(path: Path, text: str) -> None:
    """Escribe UTF-8 sin BOM de forma atómica (§10.2, regla 1)."""
    atomic_write_bytes(path, text.encode("utf-8"))


def atomic_write_json(path: Path, data: Any) -> None:
    atomic_write_text(
        path, json.dumps(data, ensure_ascii=False, indent=2, sort_keys=False) + "\n"
    )


def read_json(path: Path) -> Any:
    """Lee JSON; lanza ``JsonCorrupt`` si es ilegible o inválido."""
    try:
        raw = win_long(path).read_bytes()
    except OSError as exc:
        raise JsonCorrupt(f"no se pudo leer {path}: {exc}") from exc
    try:
        return json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise JsonCorrupt(f"JSON inválido en {path}: {exc}") from exc


def read_json_or_none(path: Path) -> Any | None:
    if not path.exists():
        return None
    return read_json(path)


def copy_file(src: Path, dst: Path) -> None:
    """Copia preservando bytes; crea directorios destino."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    data = win_long(src).read_bytes()
    atomic_write_bytes(dst, data)


def dir_size(path: Path) -> int:
    total = 0
    for p in path.rglob("*"):
        if p.is_file():
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return total


def pid_alive(pid: int) -> bool:
    """Comprueba si un PID existe, sin matarlo (§19: un lock no es stale solo
    porque el PID no exista; esto es solo una señal)."""
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid)
        )
        if not handle:
            return False
        try:
            code = ctypes.c_ulong(0)
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return code.value == STILL_ACTIVE
            return True
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def current_user() -> str:
    return os.environ.get("USERNAME") or os.environ.get("USER") or "unknown"


def current_machine() -> str:
    return platform.node() or "unknown"


def current_pid() -> int:
    return os.getpid()


def tool_argv() -> list[str]:
    return list(sys.argv)


def is_windows() -> bool:
    return os.name == "nt"
