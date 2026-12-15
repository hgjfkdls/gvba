"""Resolución de raíz de proyecto y reglas de rutas (§7.3).

1. La raíz se determina por ``--project <ruta>`` o buscando ``config.gvba.json``
   en el directorio actual.
2. v1.0 NO asciende recursivamente por directorios para adivinar un proyecto.
3. Las rutas relativas de configuración se resuelven contra la raíz del
   proyecto, nunca contra el directorio del proceso.
"""

from __future__ import annotations

from pathlib import Path

from gvba.domain import codes
from gvba.infrastructure import fs

CONFIG_NAME = "config.gvba.json"


class ProjectRootError(Exception):
    """No se pudo determinar la raíz del proyecto (→ exit 3)."""

    def __init__(self, message: str, code: str = codes.E_CONFIG_MISSING) -> None:
        super().__init__(message)
        self.code = code


def find_project_root(explicit: Path | str | None) -> Path:
    """Determina la raíz del proyecto (§7.3, reglas 1-2).

    Raises:
        ProjectRootError: sin ``--project`` y sin ``config.gvba.json`` en el
        directorio actual (v1.0 no busca hacia arriba).
    """
    if explicit is not None:
        root = fs.normalize(explicit)
        if not root.is_dir():
            raise ProjectRootError(
                f"la ruta de proyecto {root} no existe o no es un directorio",
                codes.E_CONFIG_INVALID,
            )
        return root
    cwd = Path.cwd()
    if (cwd / CONFIG_NAME).exists():
        return cwd
    raise ProjectRootError(
        f"no se encontró {CONFIG_NAME} en {cwd}; use --project <ruta> "
        "(v1.0 no busca hacia arriba, §7.3.2)"
    )


def resolve_config_path(root: Path) -> Path:
    return Path(root) / CONFIG_NAME


def resolve_relative(root: Path, value: str) -> Path:
    """Resuelve una ruta relativa de configuración contra la raíz (§7.3.3)."""
    p = Path(value)
    if p.is_absolute():
        return fs.normalize(p)
    return fs.normalize(root / p)


def assert_internal_paths_within_root(root: Path, paths: dict[str, Path]) -> None:
    """Impide que ``source``/``backups``/``logs`` escapen de la raíz (§7.3.5)."""
    for label, path in paths.items():
        fs.ensure_within(root, path, label=label)
