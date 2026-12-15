"""Diferencias legibles entre base, fuente y Office (§15, §22.7).

Para texto se produce un diff unificado; para binarios (``.frx``) solo se
informa tamaño y hash, nunca un volcado binario en consola.
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass
from typing import Any


def unified_diff(
    old: str | None,
    new: str | None,
    *,
    old_label: str,
    new_label: str,
    context: int = 3,
) -> str:
    """Diff unificado de textos; etiquetas en el formato ``---/+++``."""
    old_lines = (old or "").splitlines(keepends=True)
    new_lines = (new or "").splitlines(keepends=True)
    return "".join(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=old_label,
            tofile=new_label,
            n=context,
        )
    )


@dataclass
class BinaryInfo:
    """Metadata de un artefacto binario (§22.7): tamaño y hash."""

    size: int
    sha256: str

    def to_json(self) -> dict[str, Any]:
        return {"size": self.size, "sha256": self.sha256}


def binary_info(data: bytes, sha256: str) -> BinaryInfo:
    return BinaryInfo(size=len(data), sha256=sha256)
