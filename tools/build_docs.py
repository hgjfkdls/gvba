#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build_docs.py — Genera `docs/index.html`, el portal de documentación autocontenido
de GVBA.

Lee toda la documentación Markdown del proyecto (README raíz y manual de usuario
en `docs/`), la convierte a HTML y ensambla un
único archivo autónomo con CSS, JavaScript, iconos SVG y diagramas embebidos:
sin CDN, sin recursos externos, funcional mediante `file://`.

Uso:
    python tools/build_docs.py            # regenera docs/index.html y lo valida
    python tools/build_docs.py --check    # solo valida docs/index.html existente

Requisitos: Python 3.12+ (solo librería estándar). Node.js opcional (para
verificar la sintaxis del JavaScript embebido).
"""

from __future__ import annotations

import argparse
import html as htmllib
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # pragma: no cover
    pass

ROOT = Path(__file__).resolve().parent.parent  # tools/ → raíz del proyecto
OUT = ROOT / "docs" / "index.html"

# --------------------------------------------------------------------------
# Modelo de la documentación
# --------------------------------------------------------------------------

GROUPS = {
    "proyecto": "Proyecto",
    "manual": "Manual de usuario",
}

DOCS: list[dict] = [
    dict(
        id="proyecto",
        path="README.md",
        group="proyecto",
        title="README del proyecto",
        desc="Instalación para desarrolladores, inicio rápido, códigos de salida, "
        "requisitos operacionales y estructura del repositorio.",
    ),
    dict(
        id="manual",
        path="docs/README.md",
        group="manual",
        title="Índice del manual",
        desc="Índice completo del manual, convención de ejemplos y la regla de oro "
        "para automatizar.",
    ),
    dict(
        id="instalacion",
        path="docs/01-instalacion.md",
        group="manual",
        title="01. Instalación",
        desc="Requisitos, instalación del ejecutable, build desde código, "
        "verificación y desinstalación.",
    ),
    dict(
        id="inicio-rapido",
        path="docs/02-inicio-rapido.md",
        group="manual",
        title="02. Inicio rápido",
        desc="Tutorial de 5 minutos: crear proyecto, asociar documento y primera "
        "sincronización.",
    ),
    dict(
        id="conceptos",
        path="docs/03-conceptos.md",
        group="manual",
        title="03. Conceptos",
        desc="Base común, comparación de tres vías, identidad de componentes, "
        "estados y bootstrap.",
    ),
    dict(
        id="comandos",
        path="docs/04-comandos.md",
        group="manual",
        title="04. Comandos",
        desc="Sintaxis, opciones y ejemplos de los 14 comandos.",
    ),
    dict(
        id="configuracion",
        path="docs/05-configuracion.md",
        group="manual",
        title="05. Configuración",
        desc="config.gvba.json, variables ${VAR}, .env y reglas de rutas.",
    ),
    dict(
        id="automatizacion",
        path="docs/06-automatizacion-json.md",
        group="manual",
        title="06. Automatización con JSON",
        desc="Envelope JSON, códigos de salida y códigos W_*/E_* para agentes.",
    ),
    dict(
        id="flujos",
        path="docs/07-flujos-de-trabajo.md",
        group="manual",
        title="07. Flujos de trabajo",
        desc="Ciclo diario, trabajo en equipo con Git, modo offline y varios "
        "proyectos.",
    ),
    dict(
        id="conflictos",
        path="docs/08-conflictos.md",
        group="manual",
        title="08. Conflictos",
        desc="Todos los estados, qué bloquea y cómo resolver cada conflicto.",
    ),
    dict(
        id="respaldos",
        path="docs/09-respaldos-y-recuperacion.md",
        group="manual",
        title="09. Respaldos y recuperación",
        desc="Respaldos operacionales y manuales, retención y gvba recover.",
    ),
    dict(
        id="seguridad",
        path="docs/10-seguridad.md",
        group="manual",
        title="10. Seguridad",
        desc="Confianza en el modelo VBA, firmas, proyectos protegidos y locks.",
    ),
    dict(
        id="problemas",
        path="docs/11-solucion-de-problemas.md",
        group="manual",
        title="11. Solución de problemas",
        desc="Síntomas, códigos de error y preguntas frecuentes.",
    ),
    dict(
        id="versionado",
        path="docs/12-versionado.md",
        group="manual",
        title="12. Versionado",
        desc="`commit`, `log`, `branch`, `tag` y `reset`: snapshots, ramas y tags "
        "de `src/` con semántica tipo git (v1.1).",
    ),
    dict(
        id="recuperacion",
        path="docs/recovery.md",
        group="manual",
        title="Recuperación manual",
        desc="Procedimiento detallado con hashes cuando `gvba recover` clasifica un "
        "resultado como ambiguo.",
    ),
]

FILE_TO_DOC = {m["path"]: m for m in DOCS}


# --------------------------------------------------------------------------
# Utilidades generales
# --------------------------------------------------------------------------

_MD_INLINE_STRIP = re.compile(
    r"`([^`]*)`"          # código inline
    r"|\*\*([^*]+)\*\*"   # negrita
    r"|(?<![*\w])\*([^*]+)\*(?![*\w])"  # cursiva
    r"|\[([^\]]+)\]\([^)]*\)"          # enlaces -> texto
    r"|!\[([^\]]*)\]\([^)]*\)"         # imágenes -> alt
)


def strip_inline_md(text: str) -> str:
    """Quita la sintaxis de formato inline, dejando el texto plano visible."""

    def repl(m: re.Match) -> str:
        for g in m.groups():
            if g is not None:
                return g
        return ""

    prev = None
    while prev != text:
        prev = text
        text = _MD_INLINE_STRIP.sub(repl, text)
    return text.strip()


def slugify(text: str, maxlen: int = 68) -> str:
    text = strip_inline_md(text)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text[:maxlen].rstrip("-") or "x"


def norm_rel(base_dir: str, rel: str) -> str:
    """Normaliza `rel` relativo a `base_dir` estilo POSIX (resuelve `..`)."""
    parts: list[str] = []
    for p in (base_dir.split("/") + rel.split("/")) if base_dir else rel.split("/"):
        if p in ("", "."):
            continue
        if p == "..":
            if parts:
                parts.pop()
            continue
        parts.append(p)
    return "/".join(parts)


def indent_of(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


# --------------------------------------------------------------------------
# Contexto de conversión de un documento
# --------------------------------------------------------------------------

class Ctx:
    """Estado durante la conversión de un documento Markdown."""

    def __init__(
        self,
        meta: dict,
        spec_map: dict[str, str],
        frag_maps: dict[str, dict[str, str]],
        num_maps: dict[str, dict[str, str]] | None = None,
    ):
        self.meta = meta
        self.doc_id = meta["id"]
        self.rel = meta["path"]
        self.base_dir = str(Path(meta["path"]).parent).replace("\\", "/")
        if self.base_dir == ".":
            self.base_dir = ""
        self.spec_map = spec_map          # "12.7" -> ancla en la especificación
        self.frag_maps = frag_maps        # ruta md -> {slug: ancla}
        self.num_maps = num_maps or {}    # doc_id -> {"12.7": ancla}
        self.used_anchors: set[str] = set()
        self.headings: list[dict] = []
        self.title: str | None = None
        self.warnings: list[str] = []
        self.extra_h1 = 0
        self.fig_count = 0
        self.unmapped_xrefs: set[str] = set()
        self.li_nums: dict[str, str] = {}  # "27.18" -> ancla (ítems de lista)
        self.cur_num: str | None = None    # sección numérica actual (§)

    # -- anclas ------------------------------------------------------------
    def add_heading(self, level: int, raw: str) -> str:
        slug = slugify(raw)
        anchor = f"sec-{self.doc_id}--{slug}"
        base = anchor
        n = 2
        while anchor in self.used_anchors:
            anchor = f"{base}-{n}"
            n += 1
        self.used_anchors.add(anchor)
        plain = strip_inline_md(raw)
        self.headings.append(
            dict(level=level, raw=raw, plain=plain, anchor=anchor, slug=slug)
        )
        if level >= 2:
            m = re.match(r"^(\d+(?:\.\d+)*)\.?\s", plain)
            self.cur_num = m.group(1) if m else None
        return anchor

    def new_li_anchor(self, index: int) -> str:
        """Ancla para un ítem de lista numerada dentro de la sección actual."""
        assert self.cur_num is not None
        key = f"{self.cur_num}.{index}"
        anchor = f"sec-{self.doc_id}--{self.cur_num.replace('.', '-')}-{index}"
        base = anchor
        n = 2
        while anchor in self.used_anchors:
            anchor = f"{base}-{n}"
            n += 1
        self.used_anchors.add(anchor)
        self.li_nums.setdefault(key, anchor)
        return anchor

    # -- enlaces -----------------------------------------------------------
    def resolve_link(self, target: str) -> str:
        target = target.strip()
        if target.startswith(("http://", "https://", "mailto:", "//")):
            self.warnings.append(f"enlace externo en {self.rel}: {target}")
            return target
        path_part, _, frag = target.partition("#")
        if not path_part:
            # enlace interno al propio documento
            if frag:
                amap = self.frag_maps.get(self.rel, {})
                key = frag.lower()
                if key in amap:
                    return "#" + amap[key]
                key2 = slugify(frag)
                if key2 in amap:
                    return "#" + amap[key2]
                self.warnings.append(f"ancla no encontrada en {self.rel}: #{frag}")
            return f"#sec-{self.doc_id}"
        norm = norm_rel(self.base_dir, path_part)
        doc = FILE_TO_DOC.get(norm)
        if doc is None:
            self.warnings.append(f"enlace a archivo no documentado en {self.rel}: {target}")
            return f"#sec-{self.doc_id}"
        if frag:
            amap = self.frag_maps.get(norm, {})
            key = frag.lower()
            if key in amap:
                return "#" + amap[key]
            key2 = slugify(frag)
            if key2 in amap:
                return "#" + amap[key2]
            self.warnings.append(f"ancla no encontrada en {norm}: #{frag}")
        return f"#sec-{doc['id']}"

    def xref(self, key: str) -> str | None:
        """Ancla de una referencia `§12.7`: primero el propio documento,
        después la especificación (encabezados y, tras ellos, criterios
        numerados como ítems de lista)."""
        own = self.num_maps.get(self.doc_id)
        if own:
            anchor = own.get(key)
            if anchor:
                return anchor
        anchor = self.spec_map.get(key)
        if anchor is None:
            self.unmapped_xrefs.add(key)
        return anchor

    def xref_in_doc(self, doc_id: str, key: str) -> str | None:
        """Referencia `§N` inmediatamente después de un enlace: se resuelve
        contra el documento enlazado."""
        return self.num_maps.get(doc_id, {}).get(key)


# --------------------------------------------------------------------------
# Conversión de contenido inline
# --------------------------------------------------------------------------

_TOKEN_RE = re.compile("\x00(\\d+)\x00")
_BR = "%%BR%%"  # salto de línea duro (se sustituye tras el procesado inline)


def inline(text: str, ctx: Ctx) -> str:
    toks: list[str] = []

    def stash(html_fragment: str) -> str:
        toks.append(html_fragment)
        return f"\x00{len(toks) - 1}\x00"

    # 1) código inline (se protege antes que nada)
    def code_repl(m: re.Match) -> str:
        inner = m.group(2)
        if len(inner) >= 2 and inner[0] == " " and inner[-1] == " " and inner.strip():
            inner = inner[1:-1]
        return stash("<code>" + htmllib.escape(inner) + "</code>")

    text = re.sub(r"(`+)(.+?)\1", code_repl, text, flags=re.S)

    # 2) escapado de HTML
    text = htmllib.escape(text, quote=False)

    # 3) imágenes (no hay en el corpus) y enlaces markdown -> texto protegido
    def image_repl(m: re.Match) -> str:
        ctx.warnings.append(f"imagen externa en {ctx.rel}: {m.group(2)}")
        return stash(f'<span class="img-fallback">[{htmllib.escape(m.group(1))}]</span>')

    text = re.sub(r"!\[([^\]]*)\]\(([^)\s]+)\)", image_repl, text)

    def link_repl(m: re.Match) -> str:
        label, target = m.group(1), m.group(2)
        href = ctx.resolve_link(target)
        # Si el texto del enlace indica §N y el documento enlazado tiene esa
        # subsección, apuntar directamente a ella.
        if href.startswith("#sec-") and "--" not in href:
            lm = re.search(r"§(\d+(?:\.\d+)*)", strip_inline_md(label))
            if lm:
                doc_id = href[len("#sec-"):]
                sub = ctx.xref_in_doc(doc_id, lm.group(1))
                if sub:
                    href = "#" + sub
        return stash(f'<a href="{htmllib.escape(href, quote=True)}">{label}</a>')

    text = re.sub(r"\[([^\]]+)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)", link_repl, text)

    # 4) referencias cruzadas §12.7
    # 4a) § inmediatamente después de un enlace -> sección del documento enlazado
    def xref_pair_repl(m: re.Match) -> str:
        tok, ws, key = m.group(1), m.group(2), m.group(3)
        frag = toks[int(tok.strip("\x00"))]
        hm = re.search(r'href="#sec-([^"]+)"', frag)
        if not hm:
            return m.group(0)
        target = hm.group(1)
        if "--" in target:
            return m.group(0)  # el enlace ya apunta a una subsección
        anchor = ctx.xref_in_doc(target, key)
        if anchor:
            return tok + ws + stash(f'<a class="xref" href="#{anchor}">§{key}</a>')
        return m.group(0)

    text = re.sub(r"(\x00\d+\x00)(\s*)§(\d+(?:\.\d+)*)", xref_pair_repl, text)

    # 4b) § sueltos -> propio documento y, después, especificación
    def xref_repl(m: re.Match) -> str:
        key = m.group(1)
        anchor = ctx.xref(key)
        if anchor:
            return stash(f'<a class="xref" href="#{anchor}">§{key}</a>')
        return m.group(0)

    text = re.sub(r"§(\d+(?:\.\d+)*)", xref_repl, text)

    # 5) énfasis
    text = re.sub(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", r"<strong>\1</strong>", text, flags=re.S)
    text = re.sub(r"(?<![*\w])\*([^*\s][^*]*?)\*(?![*\w])", r"<em>\1</em>", text)

    # 6) restauración de fragmentos protegidos
    prev = None
    while prev != text:
        prev = text
        text = _TOKEN_RE.sub(lambda m: toks[int(m.group(1))], text)

    return text.replace(_BR, "<br>")


def hardjoin(lines: list[str]) -> str:
    """Une líneas de un párrafo; conserva los saltos duros (2+ espacios finales)."""
    parts: list[str] = []
    br_before = False
    for idx, ln in enumerate(lines):
        hard = bool(re.search(r"\S[ \t]{2,}$", ln))
        core = ln.rstrip()
        if idx == 0:
            parts.append(core)
        else:
            parts.append((_BR if br_before else " ") + core)
        br_before = hard
    return "".join(parts)


# --------------------------------------------------------------------------
# Conversión de bloques
# --------------------------------------------------------------------------

FENCE_OPEN = re.compile(r"^(\s*)(`{3,}|~{3,})\s*([^\s`]*)\s*$")
FENCE_CLOSE = re.compile(r"^(\s*)(`{3,}|~{3,})\s*$")
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
HR = re.compile(r"^ {0,3}(-{3,}|\*{3,}|_{3,})\s*$")
QUOTE = re.compile(r"^ {0,3}>")
LIST_ITEM = re.compile(r"^(\s*)(?:([-*])|(\d+)[.)])\s+(\S.*)$")
TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{1,}:?\s*(\|\s*:?-{1,}:?\s*)*\|?\s*$")


def is_block_start(line: str) -> bool:
    """¿Esta línea inicia un bloque distinto de párrafo?"""
    if not line.strip():
        return True
    if FENCE_OPEN.match(line):
        return True
    if HEADING.match(line):
        return True
    if HR.match(line):
        return True
    if QUOTE.match(line):
        return True
    if LIST_ITEM.match(line):
        return True
    if line.lstrip().startswith("|") and TABLE_SEP.match(line):
        return True
    return False


def is_table_start(lines: list[str], i: int) -> bool:
    """¿Las líneas i/i+1 forman el inicio de una tabla (cabecera + separador)?"""
    return (
        i + 1 < len(lines)
        and lines[i].lstrip().startswith("|")
        and not TABLE_SEP.match(lines[i])
        and TABLE_SEP.match(lines[i + 1]) is not None
    )


def split_table_row(line: str) -> list[str]:
    r"""Divide una fila de tabla respetando `\|` escapado y `|` dentro de código."""
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    cells: list[str] = []
    cur: list[str] = []
    in_code = False
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == "\\" and i + 1 < len(s) and s[i + 1] == "|":
            cur.append("|")
            i += 2
            continue
        if ch == "`":
            in_code = not in_code
            cur.append(ch)
        elif ch == "|" and not in_code:
            cells.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
        i += 1
    cells.append("".join(cur).strip())
    return cells


def table_aligns(sep_cells: list[str]) -> list[str]:
    aligns = []
    for c in sep_cells:
        c = c.strip()
        left = c.startswith(":")
        right = c.endswith(":")
        if left and right:
            aligns.append("center")
        elif right:
            aligns.append("right")
        elif left:
            aligns.append("left")
        else:
            aligns.append("")
    return aligns


def render_table(lines: list[str], i: int, ctx: Ctx) -> tuple[str, int]:
    header = split_table_row(lines[i])
    aligns = table_aligns(split_table_row(lines[i + 1])) if i + 1 < len(lines) else []
    i += 2
    rows: list[list[str]] = []
    while i < len(lines) and lines[i].strip() and lines[i].lstrip().startswith("|"):
        rows.append(split_table_row(lines[i]))
        i += 1

    ncols = len(header)

    def cell_html(text: str, col: int, tag: str) -> str:
        cls = ""
        a = aligns[col] if col < len(aligns) else ""
        if a:
            cls = f' class="ta-{a[0]}"'
        return f"<{tag}{cls}>{inline(text, ctx)}</{tag}>"

    head = "".join(cell_html(c, k, "th") for k, c in enumerate(header))
    body_rows = []
    for r in rows:
        if len(r) != ncols:
            ctx.warnings.append(
                f"tabla con {len(r)} celdas (se esperaban {ncols}) en {ctx.rel}: {r[:2]}"
            )
            r = (r + [""] * ncols)[:ncols]
        body_rows.append("<tr>" + "".join(cell_html(c, k, "td") for k, c in enumerate(r)) + "</tr>")
    html_out = (
        '<div class="table-wrap"><table>'
        f"<thead><tr>{head}</tr></thead>"
        f"<tbody>{''.join(body_rows)}</tbody>"
        "</table></div>"
    )
    return html_out, i


def render_list(lines: list[str], i: int, ctx: Ctx) -> tuple[str, int]:
    first = LIST_ITEM.match(lines[i])
    assert first is not None
    base = len(first.group(1))
    ordered = first.group(3) is not None
    start_no = int(first.group(3)) if ordered else None
    items: list[list[str]] = []

    def strip_cols(line: str, cols: int) -> str:
        ws = len(line) - len(line.lstrip(" "))
        n = min(cols, ws)
        return line[n:]

    while i < len(lines):
        line = lines[i]
        if not line.strip():
            j = i
            while j < len(lines) and not lines[j].strip():
                j += 1
            if j >= len(lines):
                i = j
                break
            nxt = lines[j]
            m = LIST_ITEM.match(nxt)
            if m and len(m.group(1)) <= base:
                i = j  # la lista continúa tras la línea en blanco
                continue
            if indent_of(nxt) > base and not is_block_start(nxt):
                i = j
                continue
            break

        m = LIST_ITEM.match(line)
        if m is None:
            break
        ind = len(m.group(1))
        if ind != base:
            break
        this_ordered = m.group(3) is not None
        if this_ordered != ordered:
            break
        content_col = m.start(4)
        content = [line[content_col:]]
        i += 1

        # continuación del elemento actual
        while i < len(lines):
            l2 = lines[i]
            if not l2.strip():
                j = i
                while j < len(lines) and not lines[j].strip():
                    j += 1
                if j >= len(lines):
                    break
                nj = lines[j]
                mj = LIST_ITEM.match(nj)
                if mj and len(mj.group(1)) <= base:
                    break  # siguiente elemento (los blancos los gestiona el bucle externo)
                if is_block_start(nj) and indent_of(nj) <= base:
                    break  # nuevo bloque fuera de la lista
                content.append("")
                i += 1
                continue
            if is_block_start(l2) and indent_of(l2) <= base:
                break
            mi = LIST_ITEM.match(l2)
            if mi is not None:
                if len(mi.group(1)) <= base:
                    break  # siguiente elemento
                content.append(strip_cols(l2, content_col))
                i += 1
                continue
            if indent_of(l2) > base:
                content.append(strip_cols(l2, content_col))
                i += 1
                continue
            # continuación perezosa de párrafo (sin sangría)
            if content and not is_block_start(content[-1]):
                content.append(l2)
                i += 1
                continue
            break
        items.append(content)
        continue

    # ---- renderizado ----
    def render_item(content: list[str]) -> str:
        simple = (
            content
            and not any(not c.strip() for c in content)
            and all(not is_block_start(c) for c in content[1:])
            and not any(c.lstrip().startswith("|") for c in content[1:])
        )
        if simple:
            return "<li>" + inline(hardjoin(content), ctx) + "</li>"
        return "<li>" + convert_blocks(content, ctx) + "</li>"

    tag = "ol" if ordered else "ul"
    start_attr = f' start="{start_no}"' if ordered and start_no not in (None, 1) else ""
    start_no = start_no or 1
    parts = []
    for idx, it in enumerate(items):
        li = render_item(it)
        if ordered and ctx.cur_num:
            anchor = ctx.new_li_anchor(start_no + idx)
            li = li.replace("<li>", f'<li id="{anchor}">', 1)
        parts.append(li)
    return f"<{tag}{start_attr}>{''.join(parts)}</{tag}>", i


def render_paragraph(lines: list[str], ctx: Ctx) -> str:
    return "<p>" + inline(hardjoin(lines), ctx) + "</p>"


def convert_blocks(lines: list[str], ctx: Ctx, consume_h1: bool = False) -> str:
    out: list[str] = []
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        if not line.strip():
            i += 1
            continue

        # ---- bloque de código cercado ----
        m = FENCE_OPEN.match(line)
        if m:
            indent = len(m.group(1))
            marker = m.group(2)
            lang = m.group(3).lower()
            body: list[str] = []
            i += 1
            closed = False
            while i < n:
                l = lines[i]
                mc = FENCE_CLOSE.match(l)
                if mc and mc.group(2)[0] == marker[0] and len(mc.group(2)) >= len(marker):
                    i += 1
                    closed = True
                    break
                pre = l[:indent]
                body.append(l[indent:] if (not pre or pre.isspace()) else l)
                i += 1
            if not closed:
                ctx.warnings.append(f"bloque de código sin cerrar en {ctx.rel}")
            if lang == "mermaid":
                ctx.fig_count += 1
                fig_id = f"fig-{ctx.doc_id}-{ctx.fig_count}"
                fig, collisions = diagram_figure("\n".join(body), fig_id)
                out.append(fig)
                for c in collisions:
                    ctx.warnings.append(f"diagrama {fig_id}: etiqueta sin espacio óptimo -> {c}")
            else:
                out.append(code_block_html(body, lang))
            continue

        # ---- encabezado ----
        m = HEADING.match(line)
        if m:
            level = len(m.group(1))
            raw = m.group(2).rstrip()
            raw = re.sub(r"\s+#+\s*$", "", raw)
            if level == 1 and consume_h1 and ctx.title is None:
                ctx.title = raw
                i += 1
                continue
            if level == 1:
                ctx.extra_h1 += 1
            anchor = ctx.add_heading(level, raw)
            out.append(
                f'<h{level} id="{anchor}">{inline(raw, ctx)}'
                f'<a class="anchor" href="#{anchor}" aria-label="Enlace a esta sección">#</a>'
                f"</h{level}>"
            )
            i += 1
            continue

        # ---- separador ----
        if HR.match(line):
            out.append("<hr>")
            i += 1
            continue

        # ---- cita ----
        if QUOTE.match(line):
            quoted: list[str] = []
            while i < n and QUOTE.match(lines[i]):
                q = lines[i]
                q = re.sub(r"^ {0,3}> ?", "", q)
                quoted.append(q)
                i += 1
            out.append("<blockquote>" + convert_blocks(quoted, ctx) + "</blockquote>")
            continue

        # ---- tabla ----
        if is_table_start(lines, i):
            html_t, i = render_table(lines, i, ctx)
            out.append(html_t)
            continue

        # ---- lista ----
        if LIST_ITEM.match(line):
            html_l, i = render_list(lines, i, ctx)
            out.append(html_l)
            continue

        # ---- párrafo ----
        para: list[str] = []
        while i < n and not is_block_start(lines[i]) and not is_table_start(lines, i):
            para.append(lines[i])
            i += 1
        if not para:  # no avanzó (línea que "inicia bloque" no tratada arriba)
            para.append(lines[i])
            i += 1
        out.append(render_paragraph(para, ctx))

    return "\n".join(out)


# --------------------------------------------------------------------------
# Bloques de código: resaltado de sintaxis embebido
# --------------------------------------------------------------------------

_LANG_RULES: dict[str, list[tuple[str, str]]] = {
    "powershell": [
        ("c_comment", r"#.*"),
        ("s_string", r'"(?:[^"`]|`.`)*"'),
        ("s_string", r"'(?:[^']|'')*'"),
        ("v_var", r"\$\{[^}]*\}|\$[A-Za-z_][\w]*"),
        ("k_keyword", r"\b(?:function|return|if|else|elseif|foreach|for|while|do|switch|try|catch|finally|throw|break|continue|param|begin|process|end|exit|class|filter|in)\b"),
        ("f_flag", r"--[A-Za-z][\w-]*"),
        ("f_flag", r"-[A-Z][\w-]*"),
        ("f_cmd", r"(?<![\w-])[A-Za-z]+(?:-[A-Za-z]+)+"),
        ("n_num", r"\b\d+(?:\.\d+)?\b"),
    ],
    "json": [
        ("k_key", r'"(?:[^"\\]|\\.)*"(?=\s*:)'),
        ("s_string", r'"(?:[^"\\]|\\.)*"'),
        ("n_num", r"-?\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b"),
        ("k_keyword", r"\b(?:true|false|null)\b"),
        ("p_punct", r"[{}\[\],:]"),
    ],
    "text": [
        ("c_comment", r"#.*"),
    ],
    "gitignore": [
        ("c_comment", r"#.*"),
        ("k_keyword", r"^!.*"),
    ],
    "dotenv": [
        ("c_comment", r"#.*"),
        ("k_key", r"^[A-Za-z_][\w.]*=(?==)"),
        ("v_var", r"\$\{[^}]*\}"),
    ],
    "python": [
        ("c_comment", r"#.*"),
        ("s_string", r'"""(?:[^"]|"(?!""))*"""'),
        ("s_string", r"'''(?:[^']|'(?!''))*'''"),
        ("s_string", r'[rbfRBF]?"(?:[^"\\]|\\.)*"'),
        ("s_string", r"[rbfRBF]?'(?:[^'\\]|\\.)*'"),
        ("k_keyword", r"\b(?:def|class|return|if|elif|else|for|while|import|from|as|with|try|except|finally|raise|pass|break|continue|lambda|yield|global|nonlocal|assert|del|in|is|not|and|or|None|True|False)\b"),
        ("f_cmd", r"(?<![\w.])[A-Za-z_][\w]*(?=\()"),
        ("n_num", r"\b\d+(?:\.\d+)?\b"),
    ],
}

_ESC = {ord("&"): "&amp;", ord("<"): "&lt;", ord(">"): "&gt;"}


def _esc(s: str) -> str:
    return s.translate(_ESC)


def highlight(code: str, lang: str) -> str:
    rules = _LANG_RULES.get(lang)
    if not rules:
        return _esc(code)
    try:
        master = re.compile(
            "|".join(f"(?P<{name}_{i}>{pat})" for i, (name, pat) in enumerate(rules)),
            re.M,
        )
    except re.error:
        return _esc(code)
    out: list[str] = []
    pos = 0
    for m in master.finditer(code):
        if m.start() > pos:
            out.append(_esc(code[pos:m.start()]))
        cls = next(g for g in m.groupdict() if m.group(g) is not None)
        cls = cls.rsplit("_", 1)[0]
        out.append(f'<span class="t-{cls}">{_esc(m.group(0))}</span>')
        pos = m.end()
    out.append(_esc(code[pos:]))
    return "".join(out)


def code_block_html(body: list[str], lang: str) -> str:
    code = "\n".join(body)
    label = lang if lang else "texto"
    return (
        f'<div class="code" data-lang="{_esc(label)}">'
        f'<div class="code-bar"><span class="code-lang">{_esc(label)}</span></div>'
        f'<pre class="code-pre"><code>{highlight(code, lang)}</code></pre>'
        f"</div>"
    )


# --------------------------------------------------------------------------
# Diagramas Mermaid `stateDiagram-v2` -> SVG embebido (sin dependencias)
# --------------------------------------------------------------------------

_MERMAID_EDGE = re.compile(
    r"^(?P<a>\[\*\]|[A-Za-z_][\w]*)\s*-->\s*(?P<b>\[\*\]|[A-Za-z_][\w]*)"
    r"(?:\s*:\s*(?P<label>.*))?$"
)
_MERMAID_STATE = re.compile(r"^(?P<id>[A-Za-z_][\w]*)\s*:\s*(?P<desc>.+)$")

NODE_H = 42.0
NODE_GAP = 44.0
VGAP = 78.0
CHAR_W = 7.2
MIN_W = 96.0
RADIUS = 10.0


def parse_state_diagram(code: str):
    """Devuelve (nodos, aristas, descripciones) o None si hay sintaxis no soportada."""
    nodes: list[str] = []
    seen: set[str] = set()
    edges: list[tuple[str, str, str]] = []
    descs: dict[str, str] = {}
    unsupported: list[str] = []

    def add_node(n: str) -> None:
        if n != "[*]" and n not in seen:
            seen.add(n)
            nodes.append(n)

    for raw in code.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith(("stateDiagram", "direction", "%%", "---")):
            continue
        m = _MERMAID_EDGE.match(line)
        if m:
            a, b = m.group("a"), m.group("b")
            add_node(a)
            add_node(b)
            edges.append((a, b, (m.group("label") or "").strip()))
            continue
        m = _MERMAID_STATE.match(line)
        if m and "-->" not in line:
            descs[m.group("id")] = m.group("desc").strip()
            add_node(m.group("id"))
            continue
        unsupported.append(line)
    if unsupported or not edges:
        return None
    return nodes, edges, descs


def _classify_layers(nodes: list[str], edges: list[tuple[str, str, str]]):
    """Asigna capas (longest-path) y clasifica aristas traseras (ciclos)."""
    all_nodes: list[str] = []
    seen: set[str] = set()
    for a, b, _l in edges:
        for n in (a, b):
            if n != "[*]" and n not in seen:
                seen.add(n)
                all_nodes.append(n)
    roots = ["[*]"] if any("[*]" in (a, b) for a, b, _ in edges) else []
    all_nodes = roots + all_nodes
    for n in nodes:  # estados declarados sin aristas (no deberían existir)
        if n not in seen and n != "[*]":
            seen.add(n)
            all_nodes.append(n)

    adj: dict[str, list[int]] = {n: [] for n in all_nodes}
    for k, (a, b, _l) in enumerate(edges):
        adj.setdefault(a, []).append(k)
        adj.setdefault(b, [])

    state: dict[str, int] = {}
    back: set[int] = set()

    def dfs(u: str) -> None:
        state[u] = 1
        for k in adj.get(u, []):
            v = edges[k][1]
            sv = state.get(v, 0)
            if sv == 1:
                back.add(k)
            elif sv == 0:
                dfs(v)
        state[u] = 2

    for n in all_nodes:
        if state.get(n, 0) == 0:
            dfs(n)

    # orden topológico (post-orden DFS ignorando aristas traseras)
    topo: list[str] = []
    seen: set[str] = set()

    def post(u: str) -> None:
        seen.add(u)
        for k in adj.get(u, []):
            if k in back:
                continue
            v = edges[k][1]
            if v not in seen:
                post(v)
        topo.append(u)

    for n in all_nodes:
        if n not in seen:
            post(n)
    topo.reverse()  # orden topológico real: predecesores antes que sucesores

    layer: dict[str, int] = {n: 0 for n in all_nodes}
    for u in topo:
        for k in adj.get(u, []):
            if k in back:
                continue
            v = edges[k][1]
            if layer[u] + 1 > layer[v]:
                layer[v] = layer[u] + 1
    return layer, back, all_nodes


def _order_layers(layer: dict[str, int], nodes: list[str], edges, back) -> list[list[str]]:
    layers: dict[int, list[str]] = {}
    order_idx = {n: i for i, n in enumerate(nodes)}
    for n in sorted((x for x in nodes if x in layer), key=lambda x: order_idx[x]):
        layers.setdefault(layer[n], []).append(n)
    keys = sorted(layers)
    pos = {}
    for k in keys:
        for i, n in enumerate(layers[k]):
            pos[n] = i

    preds: dict[str, list[str]] = {n: [] for n in nodes}
    succs: dict[str, list[str]] = {n: [] for n in nodes}
    for idx, (a, b, _l) in enumerate(edges):
        if idx in back:
            continue
        if a in preds and b in succs:
            preds[b].append(a)
            succs[a].append(b)

    def bary(n: str, refs: list[str], fallback: int) -> float:
        vals = [pos[r] for r in refs if r in pos]
        return sum(vals) / len(vals) if vals else fallback

    for _pass in range(3):
        for k in keys[1:]:
            layers[k].sort(key=lambda n: (bary(n, preds[n], pos[n]), order_idx[n]))
            for i, n in enumerate(layers[k]):
                pos[n] = i
        for k in reversed(keys[:-1]):
            layers[k].sort(key=lambda n: (bary(n, succs[n], pos[n]), order_idx[n]))
            for i, n in enumerate(layers[k]):
                pos[n] = i
    return [layers[k] for k in keys]


def _node_width(name: str) -> float:
    if name == "[*]":
        return 18.0
    return max(MIN_W, len(name) * CHAR_W + 30.0)


def _bezier_point(p0, p1, p2, p3, t: float):
    mt = 1 - t
    x = (mt**3) * p0[0] + 3 * (mt**2) * t * p1[0] + 3 * mt * (t**2) * p2[0] + (t**3) * p3[0]
    y = (mt**3) * p0[1] + 3 * (mt**2) * t * p1[1] + 3 * mt * (t**2) * p2[1] + (t**3) * p3[1]
    return x, y


def _poly_path(pts: list[tuple[float, float]], r: float = 12.0) -> str:
    if len(pts) < 2:
        return ""
    d = [f"M {pts[0][0]:.1f},{pts[0][1]:.1f}"]
    for k in range(1, len(pts) - 1):
        x0, y0 = pts[k - 1]
        x1, y1 = pts[k]
        x2, y2 = pts[k + 1]
        vx, vy = x1 - x0, y1 - y0
        wx, wy = x2 - x1, y2 - y1
        l1 = (vx * vx + vy * vy) ** 0.5
        l2 = (wx * wx + wy * wy) ** 0.5
        if l1 == 0 or l2 == 0:
            continue
        rr = min(r, l1 / 2, l2 / 2)
        d.append(f"L {x1 - vx / l1 * rr:.1f},{y1 - vy / l1 * rr:.1f}")
        d.append(f"Q {x1:.1f},{y1:.1f} {x1 + wx / l2 * rr:.1f},{y1 + wy / l2 * rr:.1f}")
    d.append(f"L {pts[-1][0]:.1f},{pts[-1][1]:.1f}")
    return " ".join(d)


def _rects_overlap(a, b, pad: float = 0.0) -> bool:
    return not (
        a[2] + pad <= b[0]
        or b[2] + pad <= a[0]
        or a[3] + pad <= b[1]
        or b[3] + pad <= a[1]
    )


def render_state_diagram(code: str, dom_id: str) -> tuple[str | None, list[str]]:
    """Convierte un `stateDiagram-v2` en SVG inline. None si no es soportable."""
    parsed = parse_state_diagram(code)
    if parsed is None:
        return None, ["sintaxis no soportada"]
    nodes, edges, _descs = parsed
    layer, back, all_nodes = _classify_layers(nodes, edges)
    ordered = _order_layers(layer, all_nodes, edges, back)

    # ---- geometría de nodos ------------------------------------------------
    boxes: dict[str, tuple[float, float, float, float]] = {}  # x0, y0, x1, y1
    widths = {n: _node_width(n) for n in all_nodes}
    y = 0.0
    max_layer_w = 0.0
    for row in ordered:
        row_w = sum(widths[n] for n in row) + NODE_GAP * max(0, len(row) - 1)
        max_layer_w = max(max_layer_w, row_w)
        cursor = -row_w / 2
        for n in row:
            w = widths[n]
            hgt = 18.0 if n == "[*]" else NODE_H
            boxes[n] = (cursor, y, cursor + w, y + hgt)
            cursor += w + NODE_GAP
        row_h = 18.0 if (len(row) == 1 and row[0] == "[*]") else NODE_H
        y += row_h + VGAP
    height = y - VGAP

    b_x0 = min(b[0] for b in boxes.values())
    b_x1 = max(b[2] for b in boxes.values())
    b_y0 = min(b[1] for b in boxes.values())

    # ---- enrutado de aristas ----------------------------------------------
    side_edges: list[int] = []  # índices de aristas con enrutado lateral
    for k, (a, b, _l) in enumerate(edges):
        diff = layer[b] - layer[a]
        if diff >= 2 or diff < 0 or (diff == 0 and a != b):
            side_edges.append(k)
    side_count = {"right": 0, "left": 0}
    side_of: dict[int, str] = {}
    for k in side_edges:
        a, b, _l = edges[k]
        if layer[b] < layer[a]:  # arista trasera
            side = "left" if boxes[a][0] < boxes[b][0] else "right"
        elif side_count["right"] <= side_count["left"]:
            side = "right"
        else:
            side = "left"
        if side_count[side] and layer[b] < layer[a]:
            # aristas traseras hacia el mismo destino: alternar lados por cercanía
            pass
        side_of[k] = side
        side_count[side] += 1

    def channel_x(side: str, idx: int) -> float:
        base = b_x1 + 46 if side == "right" else b_x0 - 46
        off = (58.0 * idx) * (1 if side == "right" else -1)
        return base + off

    channel_idx = {"right": 0, "left": 0}
    edge_paths: dict[int, str] = {}
    edge_mid: dict[int, tuple[float, float]] = {}

    for k, (a, b, _label) in enumerate(edges):
        ax0, ay0, ax1, ay1 = boxes[a]
        bx0, by0, bx1, by1 = boxes[b]
        acx, acy = (ax0 + ax1) / 2, (ay0 + ay1) / 2
        bcx, bcy = (bx0 + bx1) / 2, (by0 + by1) / 2
        diff = layer[b] - layer[a]

        if k in side_of:
            side = side_of[k]
            ci = channel_idx[side]
            channel_idx[side] += 1
            cx = channel_x(side, ci)
            stag = (ci % 3 - 1) * 7.0  # separa entradas/ salidas en el mismo lado
            if diff < 0:  # arista trasera: sale por arriba, entra por el lado
                ox = 16.0 if acx >= bcx else -16.0
                ox = min(max(ox, ax0 + 14 - acx), ax1 - 14 - acx)
                gap_y = ay0 - 26 - abs(stag)
                enter_x = bx0 if side == "left" else bx1
                pts = [
                    (acx + ox, ay0),
                    (acx + ox, gap_y),
                    (cx, gap_y),
                    (cx, bcy + stag),
                    (enter_x, bcy + stag),
                ]
            else:  # avance largo: sale por abajo, canal lateral, entra por el lado
                gap_y = ay1 + 26 + abs(stag)
                enter_x = bx1 if side == "right" else bx0
                pts = [
                    (acx, ay1),
                    (acx, gap_y),
                    (cx, gap_y),
                    (cx, bcy + stag),
                    (enter_x, bcy + stag),
                ]
            edge_paths[k] = _poly_path(pts)
            # punto medio sobre el segmento vertical del canal
            v_ys = [p[1] for p in pts if p[0] == cx]
            if len(v_ys) >= 2:
                edge_mid[k] = (cx, (min(v_ys) + max(v_ys)) / 2)
            else:
                edge_mid[k] = (cx, bcy)
        elif diff == 1:
            p0 = (acx, ay1)
            p3 = (bcx, by0)
            p1 = (acx, ay1 + 42)
            p2 = (bcx, by0 - 42)
            edge_paths[k] = (
                f"M {p0[0]:.1f},{p0[1]:.1f} C {p1[0]:.1f},{p1[1]:.1f} "
                f"{p2[0]:.1f},{p2[1]:.1f} {p3[0]:.1f},{p3[1]:.1f}"
            )
            edge_mid[k] = _bezier_point(p0, p1, p2, p3, 0.5)
        elif diff == 0 and a != b:
            # misma capa: arco por debajo
            if acx < bcx:
                p0, p3 = (ax1, acy), (bx0, bcy)
            else:
                p0, p3 = (ax0, acy), (bx1, bcy)
            drop = 54.0
            edge_paths[k] = _poly_path(
                [p0, ((p0[0] + p3[0]) / 2, max(ay1, by1) + drop), p3]
            )
            edge_mid[k] = ((p0[0] + p3[0]) / 2, max(ay1, by1) + drop / 2)
        else:  # bucle propio (no usado por los diagramas actuales)
            edge_paths[k] = _poly_path(
                [(acx, ay0), (acx, ay0 - 40), (acx + 60, ay0 - 40), (acx + 60, acy), (ax1, acy)]
            )
            edge_mid[k] = (acx + 60, ay0 - 40)

    # ---- etiquetas con resolución de colisiones ---------------------------
    node_rects = [boxes[n] for n in boxes]
    label_rects: list[tuple[float, float, float, float]] = []
    labels_svg: list[str] = []
    label_collisions: list[str] = []

    def text_w(s: str) -> float:
        return len(s) * 6.3 + 6

    for k, (a, b, label) in enumerate(edges):
        if not label:
            continue
        w = text_w(label)
        hgt = 15.0
        mx, my = edge_mid[k]
        # rejilla de candidatos ordenada por distancia al punto medio
        offs: list[tuple[float, float]] = [(0.0, 0.0)]
        for d in (17.0, 35.0, 53.0, 71.0):
            offs.append((0.0, d))
            offs.append((0.0, -d))
        for dx in (46.0, 92.0):
            offs.append((dx, 0.0))
            offs.append((-dx, 0.0))
            for d in (17.0, 35.0, 53.0):
                offs.append((dx, d))
                offs.append((dx, -d))
                offs.append((-dx, d))
                offs.append((-dx, -d))
        side = side_of.get(k)
        candidates: list[tuple[float, float, str]] = []
        for dx, dy in offs:
            if dx == 0 and side:
                anchor = "start" if side == "right" else "end"
                lx = mx + (8.0 if side == "right" else -8.0)
            else:
                anchor = "middle"
                lx = mx + dx
            candidates.append((lx, my + dy, anchor))

        placed = None
        for (lx, ly, anchor) in candidates:
            if anchor == "middle":
                r = (lx - w / 2, ly - hgt / 2, lx + w / 2, ly + hgt / 2)
            elif anchor == "start":
                r = (lx, ly - hgt / 2, lx + w, ly + hgt / 2)
            else:
                r = (lx - w, ly - hgt / 2, lx, ly + hgt / 2)
            if any(_rects_overlap(r, nr, 3) for nr in node_rects):
                continue
            if any(_rects_overlap(r, lr, 4) for lr in label_rects):
                continue
            placed = (lx, ly, anchor, r)
            break
        if placed is None:
            lx, ly, anchor = candidates[0]
            r = (lx - w / 2, ly - hgt / 2, lx + w / 2, ly + hgt / 2)
            placed = (lx, ly, anchor, r)
            label_collisions.append(f"{label!r} (arista {a}->{b})")
        lx, ly, anchor, r = placed
        label_rects.append(r)
        labels_svg.append(
            f'<text class="dm-label" x="{lx:.1f}" y="{ly:.1f}" '
            f'text-anchor="{anchor}" dominant-baseline="middle">{_esc(label)}</text>'
        )

    # ---- dibujo y viewBox --------------------------------------------------
    # Extensión real del contenido (nodos + etiquetas)
    min_lx = min((r[0] for r in label_rects), default=0.0)
    max_lx = max((r[2] for r in label_rects), default=0.0)
    min_ly = min((r[1] for r in label_rects), default=0.0)
    max_ly = max((r[3] for r in label_rects), default=0.0)
    content_x0 = min(-max_layer_w / 2, min_lx)
    content_x1 = max(max_layer_w / 2, max_lx)
    content_y0 = min(b_y0, min_ly)
    content_y1 = max(b_y0 + height, max_ly)

    pad = 34.0
    vb_x0 = content_x0 - pad
    vb_y0 = content_y0 - pad
    vb_w = (content_x1 - content_x0) + 2 * pad
    vb_h = (content_y1 - content_y0) + 2 * pad

    marker_id = f"dm-arrow-{dom_id}"
    edges_svg = []
    for k, (_a, _b, _l) in enumerate(edges):
        edges_svg.append(
            f'<path class="dm-edge" d="{edge_paths[k]}" marker-end="url(#{marker_id})"/>'
        )

    nodes_svg = []
    for n in all_nodes:
        x0, y0, x1, y1 = boxes[n]
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        if n == "[*]":
            nodes_svg.append(
                f'<circle class="dm-start" cx="{cx:.1f}" cy="{cy:.1f}" r="8"/>'
            )
            continue
        cls = "dm-box"
        u = n.upper()
        if any(t in u for t in ("CONFLICT", "IDENTITY_ERROR", "INVALID_ARTIFACT", "BLOCKED", "UNSUPPORTED")):
            cls += " dm-warn"
        elif u in ("ABORTED", "RECOVERY_REQUIRED", "ROLLED_BACK"):
            cls += " dm-err"
        elif u in ("CLEAN", "COMPLETED"):
            cls += " dm-ok"
        nodes_svg.append(
            f'<rect class="{cls}" x="{x0:.1f}" y="{y0:.1f}" '
            f'width="{x1 - x0:.1f}" height="{y1 - y0:.1f}" rx="{RADIUS}"/>'
        )
        nodes_svg.append(
            f'<text class="dm-ntext" x="{cx:.1f}" y="{cy:.1f}" '
            f'dominant-baseline="middle" text-anchor="middle">{_esc(n)}</text>'
        )

    translate = f"translate({-vb_x0:.1f},{-vb_y0:.1f})"

    svg = (
        f'<svg class="dm-svg" width="{vb_w:.0f}" height="{vb_h:.0f}" '
        f'viewBox="0 0 {vb_w:.0f} {vb_h:.0f}" '
        f'style="width:100%;max-width:{vb_w:.0f}px" role="img" '
        f'aria-label="Diagrama de estados ({len(nodes)} estados)" '
        f'xmlns="http://www.w3.org/2000/svg">'
        f"<title>Diagrama de estados de sincronización</title>"
        f'<defs><marker id="{marker_id}" viewBox="0 0 10 10" refX="8.5" refY="5" '
        f'markerWidth="7" markerHeight="7" orient="auto">'
        f'<path class="dm-arrowhead" d="M0,0 L10,5 L0,10 z"/></marker></defs>'
        f'<g transform="{translate}">'
        f'<g class="dm-edges">{"".join(edges_svg)}</g>'
        f'<g class="dm-nodes">{"".join(nodes_svg)}</g>'
        f'<g class="dm-labels">{"".join(labels_svg)}</g>'
        f"</g></svg>"
    )
    return svg, label_collisions


def diagram_figure(code: str, fig_id: str) -> tuple[str, list[str]]:
    """Figura completa: SVG + controles + código fuente Mermaid plegable."""
    svg, collisions = render_state_diagram(code, fig_id)
    src = _esc(code.strip("\n"))
    if svg is None:
        return (
            f'<figure class="diagram diagram-fallback" id="{fig_id}">'
            f'<div class="code" data-lang="mermaid">'
            f'<div class="code-bar"><span class="code-lang">mermaid (sin renderizar)</span></div>'
            f'<pre class="code-pre"><code>{src}</code></pre></div>'
            f"</figure>",
            ["diagrama mermaid sin renderizar (sintaxis no soportada)"],
        )
    fig = (
        f'<figure class="diagram" id="{fig_id}">'
        f'<div class="diagram-bar"><span class="diagram-title">Diagrama de estados</span>'
        f'<span class="diagram-actions">'
        f'<button type="button" class="btn-mini" data-diagram-expand="{fig_id}">Ampliar</button>'
        f"</span></div>"
        f'<div class="diagram-canvas" tabindex="0">{svg}</div>'
        f'<details class="diagram-src"><summary>Ver código fuente Mermaid</summary>'
        f'<pre class="code-pre"><code>{src}</code></pre></details>'
        f"</figure>"
    )
    return fig, collisions


# --------------------------------------------------------------------------
# CSS embebido
# --------------------------------------------------------------------------

CSS = r"""
/* =========================================================
   1. Tokens de color (tema claro / oscuro)
   ========================================================= */
:root {
  color-scheme: light;
  --bg: #f5f7fb;
  --surface: #ffffff;
  --surface-2: #eef1f8;
  --surface-3: #f1f4fb;
  --text: #2e3446;
  --text-2: #565f76;
  --muted: #8a93aa;
  --border: #e4e8f2;
  --border-2: #d9dfec;
  --primary: #6b78c9;
  --primary-strong: #5a67b8;
  --primary-soft: #e9ecfa;
  --mint: #4fa98f;
  --mint-soft: #e3f4ee;
  --peach: #c98555;
  --peach-soft: #faece0;
  --rose: #c96b80;
  --rose-soft: #fbe9ed;
  --lav: #8577cf;
  --lav-soft: #eeeafa;
  --mark: #ffe9a8;
  --edge: #99a2bd;
  --shadow-sm: 0 1px 2px rgba(46, 52, 70, .05);
  --shadow: 0 1px 2px rgba(46, 52, 70, .05), 0 6px 18px rgba(46, 52, 70, .07);
  --shadow-lg: 0 10px 34px rgba(46, 52, 70, .16);
  --topbar-h: 58px;
  --side-w: 276px;
  --toc-w: 252px;
  --mono: ui-monospace, "Cascadia Mono", "Cascadia Code", Consolas, "SF Mono",
    Menlo, "DejaVu Sans Mono", monospace;
  --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue",
    Arial, sans-serif;
  --t-comment: #98a1b8;
  --t-string: #3f9b78;
  --t-keyword: #7a6bd0;
  --t-number: #c07f45;
  --t-fn: #4d84c9;
  --t-var: #b0648f;
  --t-key: #5273b8;
  --t-punct: #6d7690;
}
[data-theme="dark"] {
  color-scheme: dark;
  --bg: #14161f;
  --surface: #1b1e2a;
  --surface-2: #171a24;
  --surface-3: #212536;
  --text: #e3e6f0;
  --text-2: #aab1c6;
  --muted: #7e8699;
  --border: #2a2e3d;
  --border-2: #363b51;
  --primary: #98a4ea;
  --primary-strong: #b2bcf2;
  --primary-soft: #272c48;
  --mint: #7ecdb4;
  --mint-soft: #1e3530;
  --peach: #e5a97e;
  --peach-soft: #3a2c21;
  --rose: #e493a5;
  --rose-soft: #3b2530;
  --lav: #a99ce8;
  --lav-soft: #2c2848;
  --mark: #8a7326;
  --edge: #59607a;
  --shadow-sm: 0 1px 2px rgba(0, 0, 0, .35);
  --shadow: 0 1px 2px rgba(0, 0, 0, .35), 0 6px 18px rgba(0, 0, 0, .3);
  --shadow-lg: 0 12px 36px rgba(0, 0, 0, .5);
  --t-comment: #79819a;
  --t-string: #7ecdb4;
  --t-keyword: #a99ce8;
  --t-number: #e5a97e;
  --t-fn: #8ab4ef;
  --t-var: #e493a5;
  --t-key: #93a9e8;
  --t-punct: #9aa2b8;
}

/* =========================================================
   2. Base
   ========================================================= */
*, *::before, *::after { box-sizing: border-box; }
html {
  scroll-behavior: smooth;
  scroll-padding-top: calc(var(--topbar-h) + 18px);
  -webkit-text-size-adjust: 100%;
}
body {
  margin: 0;
  padding-top: var(--topbar-h);
  font-family: var(--sans);
  font-size: 16px;
  line-height: 1.68;
  color: var(--text);
  background: var(--bg);
}
:focus-visible {
  outline: 2px solid var(--primary);
  outline-offset: 2px;
  border-radius: 4px;
}
::selection { background: var(--primary-soft); }
a { color: var(--primary); }
img, svg { max-width: 100%; }
button { font-family: inherit; }

/* barras de desplazamiento discretas */
.sidebar, .toc, .code-pre, .diagram-canvas, .search-results, .dm-modal-body {
  scrollbar-width: thin;
  scrollbar-color: var(--border-2) transparent;
}
.sidebar::-webkit-scrollbar, .toc::-webkit-scrollbar, .code-pre::-webkit-scrollbar,
.diagram-canvas::-webkit-scrollbar, .search-results::-webkit-scrollbar,
.dm-modal-body::-webkit-scrollbar { width: 9px; height: 9px; }
.sidebar::-webkit-scrollbar-thumb, .toc::-webkit-scrollbar-thumb,
.code-pre::-webkit-scrollbar-thumb, .diagram-canvas::-webkit-scrollbar-thumb,
.search-results::-webkit-scrollbar-thumb, .dm-modal-body::-webkit-scrollbar-thumb {
  background: var(--border-2); border-radius: 8px; border: 2px solid transparent;
  background-clip: padding-box;
}

/* =========================================================
   3. Barra superior
   ========================================================= */
.topbar {
  position: fixed;
  top: 0; left: 0; right: 0;
  height: var(--topbar-h);
  z-index: 70;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 0 16px;
  background: color-mix(in srgb, var(--surface) 86%, transparent);
  backdrop-filter: blur(10px);
  -webkit-backdrop-filter: blur(10px);
  border-bottom: 1px solid var(--border);
}
.brand {
  display: flex; align-items: center; gap: 9px;
  font-weight: 750; font-size: 1.02rem; letter-spacing: -.01em;
  color: var(--text); text-decoration: none; white-space: nowrap;
}
.brand .logo {
  width: 26px; height: 26px; border-radius: 8px;
  background: linear-gradient(135deg, var(--primary), var(--lav));
  display: grid; place-items: center; color: #fff; font-size: .72rem; font-weight: 800;
}
.brand .sub { color: var(--muted); font-weight: 500; font-size: .88em; }
.icon-btn {
  display: inline-flex; align-items: center; justify-content: center;
  width: 38px; height: 38px; flex: none;
  border: 1px solid var(--border); border-radius: 11px;
  background: var(--surface); color: var(--text-2);
  cursor: pointer; transition: background .15s, color .15s, border-color .15s;
}
.icon-btn:hover { background: var(--surface-2); color: var(--text); border-color: var(--border-2); }
.icon-btn svg { width: 18px; height: 18px; }
#btn-menu { display: none; }
#btn-toc { display: none; }
#btn-theme .ic-sun { display: none; }
[data-theme="dark"] #btn-theme .ic-sun { display: block; }
[data-theme="dark"] #btn-theme .ic-moon { display: none; }

/* progreso de lectura */
#progress {
  position: fixed; top: var(--topbar-h); left: 0; right: 0; height: 2px;
  z-index: 71; pointer-events: none;
}
#progress-bar {
  height: 100%; width: 0;
  background: linear-gradient(90deg, var(--primary), var(--lav), var(--mint));
  transition: width .1s linear;
}

/* =========================================================
   4. Buscador
   ========================================================= */
.search { position: relative; flex: 1; max-width: 540px; margin: 0 auto; }
.search-box {
  display: flex; align-items: center; gap: 8px;
  background: var(--surface-2); border: 1px solid var(--border);
  border-radius: 12px; padding: 0 12px; height: 40px;
  transition: border-color .15s, background .15s, box-shadow .15s;
}
.search-box:focus-within {
  border-color: var(--primary); background: var(--surface);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--primary) 18%, transparent);
}
.search-box svg { width: 16px; height: 16px; color: var(--muted); flex: none; }
.search-box input {
  flex: 1; border: 0; background: none; outline: none;
  font: inherit; font-size: .92rem; color: var(--text); min-width: 0;
}
.search-box input::placeholder { color: var(--muted); }
.search-box kbd {
  font-family: var(--mono); font-size: .68rem; color: var(--muted);
  background: var(--surface); border: 1px solid var(--border);
  border-bottom-width: 2px; border-radius: 6px; padding: 1px 6px; white-space: nowrap;
}
.search-results {
  position: absolute; top: calc(100% + 9px); left: 0; right: 0;
  background: var(--surface); border: 1px solid var(--border);
  border-radius: 15px; box-shadow: var(--shadow-lg);
  max-height: min(66vh, 560px); overflow-y: auto; z-index: 80; padding: 6px;
}
.search-results[hidden] { display: none; }
.sr-head {
  font-size: .72rem; text-transform: uppercase; letter-spacing: .08em;
  color: var(--muted); padding: 8px 10px 6px; font-weight: 700;
}
.sr-item {
  display: block; padding: 9px 11px; border-radius: 10px; cursor: pointer;
  text-decoration: none; color: inherit; border: 1px solid transparent;
}
.sr-item:hover, .sr-item.sel { background: var(--primary-soft); }
.sr-item.sel { border-color: color-mix(in srgb, var(--primary) 35%, transparent); }
.sr-crumb { font-size: .72rem; color: var(--muted); letter-spacing: .02em; }
.sr-title { font-size: .93rem; font-weight: 650; color: var(--text); margin-top: 1px; }
.sr-snip { font-size: .8rem; color: var(--text-2); margin-top: 2px;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.sr-empty { padding: 14px 12px; font-size: .88rem; color: var(--muted); text-align: center; }

/* =========================================================
   5. Layout
   ========================================================= */
.layout {
  display: grid;
  grid-template-columns: var(--side-w) minmax(0, 1fr) var(--toc-w);
  align-items: start;
}
.sidebar {
  position: sticky; top: var(--topbar-h);
  height: calc(100vh - var(--topbar-h));
  overflow-y: auto; overscroll-behavior: contain;
  background: var(--surface-2);
  border-right: 1px solid var(--border);
  padding: 14px 10px 46px;
  font-size: .9rem;
}
.content {
  min-width: 0;
  padding: 30px clamp(20px, 4vw, 46px) 10px;
}
.content > * { max-width: 920px; }
.toc {
  position: sticky; top: var(--topbar-h);
  height: calc(100vh - var(--topbar-h));
  overflow-y: auto; overscroll-behavior: contain;
  padding: 26px 18px 40px 6px;
  font-size: .86rem;
}
.toc-title {
  font-size: .7rem; text-transform: uppercase; letter-spacing: .1em;
  color: var(--muted); font-weight: 750; margin: 0 0 4px;
}
.toc-sub { font-size: .82rem; color: var(--text-2); font-weight: 650; margin: 0 0 10px;
  line-height: 1.35; }
.toc ul { list-style: none; margin: 0; padding: 0; }
.toc li { margin: 1px 0; }
.toc a {
  display: block; padding: 4.5px 9px; border-radius: 8px;
  color: var(--text-2); text-decoration: none; line-height: 1.45;
  border-left: 2px solid transparent; transition: background .14s, color .14s;
}
.toc a.lv3 { padding-left: 20px; font-size: .95em; }
.toc a:hover { background: var(--surface-2); color: var(--text); }
.toc a.active {
  color: var(--primary); background: var(--primary-soft);
  border-left-color: var(--primary); font-weight: 650;
}
.toc .toc-hint { color: var(--muted); font-size: .84rem; line-height: 1.5; }

/* =========================================================
   6. Menú lateral (árbol jerárquico)
   ========================================================= */
.nav-list { list-style: none; margin: 0; padding: 0; }
.nav-list .nav-list { padding-left: 4px; }
.sb-gbtn {
  display: flex; align-items: center; gap: 6px; width: 100%;
  background: none; border: 0; padding: 8px 8px 6px;
  color: var(--muted); font-size: .7rem; font-weight: 750;
  letter-spacing: .09em; text-transform: uppercase; cursor: pointer;
  border-radius: 8px; text-align: left;
}
.sb-gbtn:hover { color: var(--text-2); background: color-mix(in srgb, var(--border) 45%, transparent); }
.sb-gbtn .chev { transition: transform .2s ease; flex: none; }
.sb-gbtn[aria-expanded="false"] .chev { transform: rotate(-90deg); }
.sb-gbtn .chev { width: 12px; height: 12px; }
.sb-row { display: flex; align-items: stretch; }
.sb-link {
  flex: 1; min-width: 0;
  display: block; padding: 6.5px 8px 6.5px 11px;
  border-radius: 9px; color: var(--text-2);
  text-decoration: none; line-height: 1.4;
  transition: background .14s, color .14s;
  border: 1px solid transparent;
}
.sb-link:hover { background: var(--surface-3); color: var(--text); }
.sb-link.active {
  background: var(--primary-soft); color: var(--primary-strong);
  font-weight: 650; border-color: color-mix(in srgb, var(--primary) 25%, transparent);
}
[data-theme="dark"] .sb-link.active { color: var(--primary); }
.sb-pbtn {
  flex: none; width: 26px; margin: 3px 2px 3px 0;
  display: grid; place-items: center;
  background: none; border: 0; border-radius: 7px;
  color: var(--muted); cursor: pointer;
}
.sb-pbtn:hover { background: var(--surface-3); color: var(--text); }
.sb-pbtn .chev { width: 11px; height: 11px; transition: transform .2s ease; }
.sb-pbtn[aria-expanded="false"] .chev { transform: rotate(-90deg); }
.sb-sub { display: grid; grid-template-rows: 0fr; transition: grid-template-rows .24s ease; }
.sb-page.open > .sb-sub { grid-template-rows: 1fr; }
.sb-group-body { display: grid; grid-template-rows: 0fr; transition: grid-template-rows .24s ease; }
.sb-group.open > .sb-group-body { grid-template-rows: 1fr; }
.sb-group-body > ul { overflow: hidden; min-height: 0; }
.sb-sub > ul { overflow: hidden; min-height: 0; list-style: none; margin: 0; padding: 0; }
.sb-sub .sb-link {
  font-size: .86em; padding: 4.5px 8px 4.5px 26px; color: var(--muted);
  border-radius: 8px;
}
.sb-sub .sb-link:hover { color: var(--text); }
.sb-sub .sb-link.active { color: var(--primary-strong); background: var(--primary-soft); }
[data-theme="dark"] .sb-sub .sb-link.active { color: var(--primary); }
.nav-backdrop {
  display: none; position: fixed; inset: var(--topbar-h) 0 0 0;
  background: rgba(20, 22, 31, .45); z-index: 55; border: 0;
}
.nav-backdrop[hidden] { display: none !important; }

/* =========================================================
   7. Tipografía del contenido
   ========================================================= */
.content { font-size: 1rem; color: var(--text); }
.content p { margin: .88em 0; }
.content strong { font-weight: 680; color: var(--text); }
.content em { font-style: italic; }
.content a { text-decoration: underline; text-underline-offset: 2.5px;
  text-decoration-thickness: 1px;
  text-decoration-color: color-mix(in srgb, var(--primary) 40%, transparent); }
.content a:hover { text-decoration-color: var(--primary); }
.content a.xref {
  text-decoration-style: dotted; font-weight: 550; white-space: nowrap;
}
.content h1, .content h2, .content h3, .content h4 {
  font-weight: 720; line-height: 1.28; letter-spacing: -.015em;
  color: var(--text); scroll-margin-top: calc(var(--topbar-h) + 16px);
}
.content h2 { font-size: 1.46rem; margin: 2.1em 0 .55em; }
.content h3 { font-size: 1.15rem; margin: 1.7em 0 .45em; }
.content h4 { font-size: 1rem; margin: 1.4em 0 .4em; color: var(--text-2); }
.content h2:first-child, .content h3:first-child { margin-top: .4em; }
.anchor {
  opacity: 0; margin-left: .45em; text-decoration: none;
  color: var(--muted); font-weight: 500; font-size: .8em;
  transition: opacity .15s;
}
h2:hover .anchor, h3:hover .anchor, h4:hover .anchor,
.anchor:focus-visible { opacity: 1; }
.content ul, .content ol { margin: .8em 0; padding-left: 1.5em; }
.content li { margin: .32em 0; }
.content li > p { margin: .3em 0; }
.content li > ul, .content li > ol { margin: .25em 0; }
.content blockquote {
  margin: 1.1em 0; padding: .85em 1.15em;
  background: var(--primary-soft);
  border-left: 3px solid var(--primary);
  border-radius: 0 11px 11px 0; color: var(--text-2);
}
.content blockquote p { margin: .35em 0; }
.content blockquote strong { color: var(--text); }
.content hr {
  border: 0; border-top: 1px solid var(--border);
  margin: 2.6em 0;
}

/* =========================================================
   8. Tablas
   ========================================================= */
.table-wrap {
  margin: 1.2em 0; overflow-x: auto;
  border: 1px solid var(--border); border-radius: 13px;
  background: var(--surface); box-shadow: var(--shadow-sm);
}
.content table { border-collapse: collapse; width: 100%; font-size: .92em; }
.content th, .content td {
  padding: .6em .9em; text-align: left; vertical-align: top;
  border-bottom: 1px solid var(--border);
}
.content thead th {
  background: var(--surface-2); font-weight: 700; font-size: .84em;
  letter-spacing: .03em; color: var(--text-2); white-space: nowrap;
  border-bottom: 1px solid var(--border-2);
}
.content tbody tr:last-child td { border-bottom: 0; }
.content tbody tr:nth-child(even) td { background: color-mix(in srgb, var(--surface-2) 45%, transparent); }
.content td code, .content th code { white-space: nowrap; }
.ta-c { text-align: center !important; }
.ta-r { text-align: right !important; }

/* =========================================================
   9. Código
   ========================================================= */
.content code {
  font-family: var(--mono); font-size: .875em;
  background: var(--surface-3);
  border: 1px solid var(--border);
  border-radius: 6px; padding: .1em .4em;
}
.content pre code, .content .code pre code,
.content .diagram-src code {
  background: none; border: 0; padding: 0; font-size: 1em; color: inherit;
}
.code {
  margin: 1.15em 0; border: 1px solid var(--border);
  border-radius: 13px; overflow: hidden; background: var(--surface-3);
  box-shadow: var(--shadow-sm);
}
.code-bar {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  padding: 5px 8px 5px 13px; background: var(--surface-2);
  border-bottom: 1px solid var(--border);
}
.code-lang {
  font-family: var(--mono); font-size: .72rem; color: var(--muted);
  letter-spacing: .06em; text-transform: lowercase;
}
.copy-btn {
  display: inline-flex; align-items: center; gap: 6px;
  border: 1px solid var(--border); background: var(--surface);
  color: var(--text-2); font-size: .74rem; font-weight: 600;
  border-radius: 8px; padding: 3.5px 9px; cursor: pointer;
  opacity: 0; transition: opacity .16s, background .14s, color .14s;
}
.code:hover .copy-btn, .copy-btn:focus-visible, .copy-btn.done { opacity: 1; }
.copy-btn:hover { background: var(--primary-soft); color: var(--primary-strong); border-color: color-mix(in srgb, var(--primary) 30%, transparent); }
.copy-btn.done { color: var(--mint); border-color: color-mix(in srgb, var(--mint) 45%, transparent); }
.copy-btn svg { width: 12px; height: 12px; }
@media (hover: none) { .copy-btn { opacity: 1; } }
.code-pre { margin: 0; padding: .95em 1.15em; overflow-x: auto; }
.code-pre code {
  font-family: var(--mono); font-size: .86rem; line-height: 1.62;
  white-space: pre; display: block; color: var(--text);
}
.t-c_comment { color: var(--t-comment); font-style: italic; }
.t-s_string { color: var(--t-string); }
.t-k_keyword { color: var(--t-keyword); }
.t-k_key { color: var(--t-key); font-weight: 600; }
.t-n_num { color: var(--t-number); }
.t-f_fn, .t-f_cmd, .t-f_flag { color: var(--t-fn); }
.t-v_var { color: var(--t-var); }
.t-p_punct { color: var(--t-punct); }

/* =========================================================
   10. Diagramas
   ========================================================= */
.diagram {
  margin: 1.4em 0; border: 1px solid var(--border);
  border-radius: 14px; overflow: hidden; background: var(--surface);
  box-shadow: var(--shadow-sm);
}
.diagram-bar {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  padding: 6px 10px 6px 14px; background: var(--surface-2);
  border-bottom: 1px solid var(--border);
}
.diagram-title {
  font-size: .76rem; font-weight: 700; letter-spacing: .07em;
  text-transform: uppercase; color: var(--muted);
}
.btn-mini {
  border: 1px solid var(--border); background: var(--surface);
  color: var(--text-2); font-size: .76rem; font-weight: 650;
  border-radius: 8px; padding: 3.5px 11px; cursor: pointer;
  transition: background .14s, color .14s, border-color .14s;
}
.btn-mini:hover { background: var(--primary-soft); color: var(--primary-strong);
  border-color: color-mix(in srgb, var(--primary) 30%, transparent); }
.diagram-canvas {
  overflow: auto; max-height: 68vh; padding: 16px;
  background:
    radial-gradient(circle at 1px 1px, color-mix(in srgb, var(--border) 70%, transparent) 1px, transparent 0)
    0 0 / 22px 22px;
  display: grid;
  justify-items: center;
}
.diagram-canvas .dm-svg { margin: auto; }
.dm-svg { display: block; height: auto; }
.dm-edge { fill: none; stroke: var(--edge); stroke-width: 1.6; }
.dm-arrowhead { fill: var(--edge); }
.dm-box { fill: var(--surface); stroke: var(--border-2); stroke-width: 1.5; }
.dm-box.dm-ok { fill: var(--mint-soft); stroke: color-mix(in srgb, var(--mint) 65%, var(--border-2)); }
.dm-box.dm-warn { fill: var(--peach-soft); stroke: color-mix(in srgb, var(--peach) 60%, var(--border-2)); }
.dm-box.dm-err { fill: var(--rose-soft); stroke: color-mix(in srgb, var(--rose) 60%, var(--border-2)); }
.dm-start { fill: var(--primary); stroke: none; }
.dm-ntext {
  font-family: var(--mono); font-size: 12.5px; font-weight: 600;
  fill: var(--text); letter-spacing: .01em;
}
.dm-label {
  font-family: var(--sans); font-size: 11.5px; fill: var(--text-2);
  paint-order: stroke; stroke: var(--bg); stroke-width: 4px;
  stroke-linejoin: round; font-weight: 550;
}
.diagram-src { border-top: 1px solid var(--border); font-size: .88em; }
.diagram-src summary {
  cursor: pointer; padding: 8px 14px; color: var(--muted);
  font-size: .8rem; font-weight: 650; user-select: none;
}
.diagram-src summary:hover { color: var(--text-2); background: var(--surface-2); }
.diagram-src .code-pre { border-top: 1px solid var(--border); background: var(--surface-3); }

/* modal de ampliación */
.dm-modal {
  position: fixed; inset: 0; z-index: 90; display: none;
  background: color-mix(in srgb, var(--bg) 80%, transparent);
  backdrop-filter: blur(4px); -webkit-backdrop-filter: blur(4px);
}
.dm-modal.open { display: flex; flex-direction: column; }
.dm-modal-bar {
  display: flex; align-items: center; gap: 10px;
  padding: 12px 16px; background: var(--surface);
  border-bottom: 1px solid var(--border); box-shadow: var(--shadow);
}
.dm-modal-bar .dm-modal-title { font-weight: 700; font-size: .95rem; flex: 1;
  min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.dm-modal-body { flex: 1; overflow: auto; padding: 22px; }
.dm-modal-body .dm-svg { margin: 0 auto; max-width: none !important; }

/* =========================================================
   11. Portada e índice general
   ========================================================= */
.portada { padding-bottom: 8px; }
.hero {
  position: relative; overflow: hidden;
  border: 1px solid var(--border); border-radius: 22px;
  padding: clamp(26px, 4vw, 44px);
  background:
    radial-gradient(720px 300px at 8% -30%, color-mix(in srgb, var(--lav) 26%, transparent), transparent 70%),
    radial-gradient(640px 320px at 100% 0%, color-mix(in srgb, var(--mint) 24%, transparent), transparent 65%),
    radial-gradient(560px 300px at 55% 120%, color-mix(in srgb, var(--primary) 18%, transparent), transparent 70%),
    var(--surface);
  box-shadow: var(--shadow);
}
.hero-tag {
  display: inline-flex; align-items: center; gap: 7px;
  font-size: .72rem; font-weight: 750; letter-spacing: .1em; text-transform: uppercase;
  color: var(--primary-strong); background: color-mix(in srgb, var(--surface) 70%, transparent);
  border: 1px solid color-mix(in srgb, var(--primary) 30%, transparent);
  padding: .35em .9em; border-radius: 999px;
}
[data-theme="dark"] .hero-tag { color: var(--primary); }
.hero h1 {
  font-size: clamp(1.75rem, 4vw, 2.55rem); line-height: 1.15;
  letter-spacing: -.025em; margin: .55em 0 .3em; font-weight: 780;
}
.hero p.lead { color: var(--text-2); font-size: clamp(1rem, 1.6vw, 1.1rem);
  max-width: 62ch; margin: 0; }
.hero .hero-hint { margin-top: 1.1em; font-size: .87rem; color: var(--muted); }
.hero .hero-hint kbd {
  font-family: var(--mono); font-size: .78em; background: var(--surface);
  border: 1px solid var(--border); border-bottom-width: 2px;
  border-radius: 6px; padding: 1px 6px;
}
.cards {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(235px, 1fr));
  gap: 16px; margin-top: 26px;
}
.card {
  display: block; text-decoration: none; color: inherit;
  background: var(--surface); border: 1px solid var(--border);
  border-radius: 17px; padding: 18px 18px 16px;
  box-shadow: var(--shadow-sm);
  transition: transform .18s ease, box-shadow .18s ease, border-color .18s ease;
}
.card:hover {
  transform: translateY(-3px); box-shadow: var(--shadow);
  border-color: color-mix(in srgb, var(--primary) 35%, transparent);
}
.card .card-ic {
  width: 36px; height: 36px; border-radius: 11px; display: grid; place-items: center;
  margin-bottom: 11px;
}
.card .card-ic svg { width: 18px; height: 18px; }
.card .card-ic.i1 { background: var(--primary-soft); color: var(--primary); }
.card .card-ic.i2 { background: var(--mint-soft); color: var(--mint); }
.card .card-ic.i3 { background: var(--lav-soft); color: var(--lav); }
.card h3 { margin: 0 0 4px; font-size: 1.03rem; font-weight: 700; letter-spacing: -.01em; }
.card p { margin: 0; font-size: .86rem; color: var(--text-2); line-height: 1.55; }
.card .card-meta { margin-top: 10px; font-size: .74rem; color: var(--muted); font-weight: 650;
  letter-spacing: .04em; text-transform: uppercase; }

.index-gen { margin-top: 34px; }
.index-gen > h2 { font-size: 1.2rem; margin: 0 0 4px; letter-spacing: -.01em; }
.index-gen > p { color: var(--text-2); font-size: .93rem; margin: 0 0 16px; }
.idx-group {
  background: var(--surface); border: 1px solid var(--border);
  border-radius: 16px; padding: 6px 8px; margin-bottom: 14px; box-shadow: var(--shadow-sm);
}
.idx-group h3 {
  margin: 10px 12px 6px; font-size: .74rem; font-weight: 750;
  letter-spacing: .1em; text-transform: uppercase; color: var(--muted);
}
.idx-group ul { list-style: none; margin: 0; padding: 0; }
.idx-group li {
  display: flex; flex-wrap: wrap; align-items: baseline; gap: 2px 14px;
  border-top: 1px solid var(--border);
  padding: 9px 13px; border-radius: 10px;
  transition: background .14s;
}
.idx-group li:first-child { border-top: 0; }
.idx-group li:hover { background: var(--primary-soft); }
.idx-group .idx-t {
  font-weight: 650; font-size: .95rem; color: var(--text); text-decoration: none;
}
.idx-group .idx-t:hover { text-decoration: underline; text-underline-offset: 2.5px; }
.idx-group .idx-d { font-size: .84rem; color: var(--text-2); flex: 1 1 260px; line-height: 1.55; }

/* =========================================================
   12. Cabeceras de sección y navegación
   ========================================================= */
.doc-section { min-width: 0; }
.sec-head {
  position: relative; margin: 46px 0 20px; padding-top: 22px;
  border-top: 2.5px solid var(--primary);
}
.sec-head:first-of-type { margin-top: 6px; }
.sec-kicker {
  display: inline-block; font-size: .7rem; font-weight: 750;
  letter-spacing: .1em; text-transform: uppercase;
  color: var(--primary-strong); background: var(--primary-soft);
  padding: .32em .85em; border-radius: 999px; margin: 0 0 .75em;
}
[data-theme="dark"] .sec-kicker { color: var(--primary); }
.sec-title-row { display: flex; align-items: flex-start; justify-content: space-between; gap: 18px; }
.sec-title { font-size: clamp(1.5rem, 3vw, 2rem); margin: 0; line-height: 1.2;
  letter-spacing: -.02em; font-weight: 760; }
.sec-top {
  flex: none; display: inline-flex; align-items: center; gap: 6px;
  font-size: .76rem; font-weight: 680; text-decoration: none;
  color: var(--text-2); background: var(--surface);
  border: 1px solid var(--border); border-radius: 999px;
  padding: 6px 13px; transition: background .15s, color .15s, border-color .15s, transform .15s;
}
.sec-top:hover {
  background: var(--primary-soft); color: var(--primary-strong);
  border-color: color-mix(in srgb, var(--primary) 35%, transparent);
  transform: translateY(-1px);
}
.sec-desc { color: var(--text-2); margin: .55em 0 0; max-width: 68ch; }
.sec-nav {
  display: grid; grid-template-columns: 1fr 1fr; gap: 14px;
  margin: 44px 0 8px;
}
.sec-nav:empty { display: none; }
.sec-nav a {
  display: flex; flex-direction: column; gap: 3px;
  padding: 14px 17px; text-decoration: none; color: var(--text);
  background: var(--surface); border: 1px solid var(--border);
  border-radius: 15px; box-shadow: var(--shadow-sm);
  transition: transform .16s, border-color .16s, box-shadow .16s;
  min-width: 0;
}
.sec-nav a:hover {
  transform: translateY(-2px); box-shadow: var(--shadow);
  border-color: color-mix(in srgb, var(--primary) 35%, transparent);
}
.sec-nav .dir {
  font-size: .7rem; font-weight: 750; letter-spacing: .09em;
  text-transform: uppercase; color: var(--muted);
}
.sec-nav .ttl { font-weight: 680; font-size: .97rem; letter-spacing: -.01em; }
.sec-nav .next { text-align: right; align-items: flex-end; }
.sec-nav .spacer { visibility: hidden; }
.site-footer {
  margin-top: 54px; padding: 22px 0 46px;
  border-top: 1px solid var(--border);
  color: var(--muted); font-size: .85rem; line-height: 1.6;
}
.site-footer code { font-family: var(--mono); font-size: .92em; }

/* =========================================================
   13. Utilidades: to-top, toast, marcas
   ========================================================= */
#to-top {
  position: fixed; right: 22px; bottom: 22px; z-index: 60;
  display: inline-flex; align-items: center; gap: 8px;
  border: 1px solid var(--border); background: var(--surface);
  color: var(--text-2); font-size: .8rem; font-weight: 680;
  border-radius: 999px; padding: 9px 15px; cursor: pointer;
  box-shadow: var(--shadow); opacity: 0; transform: translateY(12px);
  pointer-events: none; transition: opacity .22s, transform .22s;
}
#to-top.show { opacity: 1; transform: none; pointer-events: auto; }
#to-top:hover { background: var(--primary-soft); color: var(--primary-strong);
  border-color: color-mix(in srgb, var(--primary) 35%, transparent); }
#to-top .tt-label { max-width: 170px; overflow: hidden; text-overflow: ellipsis;
  white-space: nowrap; }
#toast {
  position: fixed; left: 50%; bottom: 26px; transform: translate(-50%, 16px);
  z-index: 95; background: var(--text); color: var(--bg);
  font-size: .86rem; font-weight: 620; padding: 10px 18px;
  border-radius: 999px; box-shadow: var(--shadow-lg);
  opacity: 0; pointer-events: none; transition: opacity .2s, transform .2s;
}
#toast.show { opacity: 1; transform: translate(-50%, 0); }
mark.flash {
  background: var(--mark); color: inherit; border-radius: 4px;
  padding: 0 1.5px; box-shadow: 0 0 0 2px var(--mark);
  animation: flashpulse 1.1s ease 2;
}
@keyframes flashpulse {
  0%, 100% { box-shadow: 0 0 0 2px var(--mark); }
  50% { box-shadow: 0 0 0 6px transparent; }
}
.search-results mark { background: var(--mark); color: inherit; border-radius: 3px; padding: 0 1px; }

/* =========================================================
   14. Responsive
   ========================================================= */
@media (max-width: 1240px) {
  .layout { grid-template-columns: var(--side-w) minmax(0, 1fr); }
  #btn-toc { display: inline-flex; }
  .toc {
    position: fixed; top: var(--topbar-h); right: 0; bottom: 0;
    width: min(330px, 86vw); height: auto; z-index: 66;
    background: var(--surface); border-left: 1px solid var(--border);
    box-shadow: var(--shadow-lg); padding: 22px 18px 40px;
    transform: translateX(105%); transition: transform .25s ease;
    visibility: hidden;
  }
  body.toc-open .toc { transform: none; visibility: visible; }
}
@media (max-width: 1024px) {
  .layout { grid-template-columns: minmax(0, 1fr); }
  #btn-menu { display: inline-flex; }
  .sidebar {
    position: fixed; top: var(--topbar-h); left: 0; bottom: 0;
    width: min(320px, 84vw); height: auto; z-index: 65;
    transform: translateX(-102%); transition: transform .25s ease;
    box-shadow: var(--shadow-lg); visibility: hidden;
  }
  body.nav-open .sidebar { transform: none; visibility: visible; }
  body.nav-open .nav-backdrop { display: block; }
  .content > * { max-width: none; }
}
@media (max-width: 760px) {
  :root { --topbar-h: 106px; }
  .topbar { flex-wrap: wrap; align-content: center; row-gap: 8px; padding: 8px 12px; height: var(--topbar-h); }
  .search { order: 9; flex-basis: 100%; max-width: none; margin: 0; }
  .brand .sub { display: none; }
  .search-box kbd { display: none; }
  .content { padding: 22px 16px 10px; }
  .sec-nav { grid-template-columns: 1fr; }
  .sec-nav .next { text-align: left; align-items: flex-start; }
  .sec-nav .spacer { display: none; }
  .sec-title-row { flex-direction: column; gap: 10px; }
  #to-top .tt-label { display: none; }
  #to-top { padding: 11px; right: 14px; bottom: 14px; }
  .hero { border-radius: 16px; }
}
@media (max-width: 430px) {
  .brand { font-size: .95rem; }
}

/* =========================================================
   15. Movimiento reducido e impresión
   ========================================================= */
@media (prefers-reduced-motion: reduce) {
  html { scroll-behavior: auto; }
  *, *::before, *::after {
    transition-duration: .01ms !important;
    animation-duration: .01ms !important;
  }
}
@media print {
  .topbar, .sidebar, .toc, #to-top, #progress, .sec-top, .sec-nav,
  .copy-btn, .diagram-bar, #toast, .nav-backdrop { display: none !important; }
  body { padding-top: 0; background: #fff; }
  .layout { display: block; }
  .content { padding: 0; }
  .code, .table-wrap, .diagram { break-inside: avoid; box-shadow: none; }
  a { text-decoration: none; }
}
"""


# --------------------------------------------------------------------------
# JavaScript embebido
# --------------------------------------------------------------------------

JS = r"""
(function () {
  'use strict';
  var doc = document;
  var root = doc.documentElement;
  var reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  /* ================= utilidades ================= */
  function qs(sel, ctx) { return (ctx || doc).querySelector(sel); }
  function qsa(sel, ctx) {
    return Array.prototype.slice.call((ctx || doc).querySelectorAll(sel));
  }
  function on(el, ev, fn, opt) { if (el) el.addEventListener(ev, fn, opt); }
  function lsGet(k) { try { return window.localStorage.getItem(k); } catch (e) { return null; } }
  function lsSet(k, v) { try { window.localStorage.setItem(k, v); } catch (e) {} }
  function esc(s) {
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }
  function topbarH() {
    var t = qs('.topbar');
    return t ? t.offsetHeight : 58;
  }

  /* ================= toast ================= */
  var toastEl = null, toastTimer = null;
  function toast(msg) {
    toastEl = toastEl || qs('#toast');
    if (!toastEl) return;
    toastEl.textContent = msg;
    toastEl.classList.add('show');
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(function () {
      toastEl.classList.remove('show');
    }, 1900);
  }

  /* ================= desplazamiento suave ================= */
  function scrollToEl(el) {
    var y = el.getBoundingClientRect().top +
      (window.scrollY || window.pageYOffset) - (topbarH() + 16);
    window.scrollTo({
      top: Math.max(0, y),
      behavior: reducedMotion ? 'auto' : 'smooth'
    });
    if (el.id) {
      try { history.replaceState(null, '', '#' + el.id); } catch (e) {}
    }
  }

  /* ================= tema claro/oscuro ================= */
  var Theme = {
    init: function () {
      var btn = qs('#btn-theme');
      on(btn, 'click', function () {
        var next = root.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
        root.setAttribute('data-theme', next);
        lsSet('gvba-docs-theme', next);
        if (btn) {
          btn.setAttribute('aria-label',
            next === 'dark' ? 'Cambiar a modo claro' : 'Cambiar a modo oscuro');
        }
      });
    }
  };

  /* ================= menú lateral ================= */
  var body = doc.body;

  function bodyClass(name, force) {
    var has = body.classList.contains(name);
    var next = force === undefined ? !has : force;
    body.classList.toggle(name, next);
    if (name === 'nav-open') {
      var bd = qs('#nav-backdrop');
      if (bd) bd.hidden = !next;
    }
  }

  var Nav = {
    state: { groups: {}, pages: {} },
    init: function () {
      var saved = null;
      try { saved = JSON.parse(lsGet('gvba-docs-nav') || 'null'); } catch (e) {}
      if (saved && saved.groups) this.state = saved;

      var self = this;
      qsa('.sb-group').forEach(function (li) {
        var key = li.getAttribute('data-group');
        var open = self.state.groups[key];
        if (open === undefined) open = true;
        self.setGroup(li, open);
        on(qs('.sb-gbtn', li), 'click', function () {
          self.setGroup(li, !li.classList.contains('open'));
          self.save();
        });
      });
      qsa('.sb-page').forEach(function (li) {
        var key = li.getAttribute('data-page');
        self.setPage(li, !!self.state.pages[key]);
        on(qs('.sb-pbtn', li), 'click', function (ev) {
          ev.preventDefault();
          ev.stopPropagation();
          self.setPage(li, !li.classList.contains('open'));
          self.save();
        });
      });

      on(qs('#btn-menu'), 'click', function () { self.toggleMobile(); });
      on(qs('#nav-backdrop'), 'click', function () { self.closeMobile(); });
      on(qs('#btn-toc'), 'click', function () { bodyClass('toc-open'); });
      on(doc, 'keydown', function (e) {
        if (e.key === 'Escape') {
          self.closeMobile();
          bodyClass('toc-open', false);
        }
      });
      qsa('#sidebar a').forEach(function (a) {
        on(a, 'click', function () {
          self.closeMobile();
          bodyClass('toc-open', false);
        });
      });
      qsa('#toc a').forEach(function (a) {
        on(a, 'click', function () { bodyClass('toc-open', false); });
      });
    },
    setGroup: function (li, open) {
      li.classList.toggle('open', open);
      var btn = qs('.sb-gbtn', li);
      if (btn) btn.setAttribute('aria-expanded', open ? 'true' : 'false');
      this.state.groups[li.getAttribute('data-group')] = open;
    },
    setPage: function (li, open) {
      li.classList.toggle('open', open);
      var btn = qs('.sb-pbtn', li);
      if (btn) btn.setAttribute('aria-expanded', open ? 'true' : 'false');
      this.state.pages[li.getAttribute('data-page')] = open;
    },
    save: function () { lsSet('gvba-docs-nav', JSON.stringify(this.state)); },
    toggleMobile: function () { bodyClass('nav-open'); },
    closeMobile: function () { bodyClass('nav-open', false); },
    /* activa el enlace de la sección/encabezado visible */
    activate: function (linkId) {
      qsa('#sidebar .sb-link.active').forEach(function (a) {
        a.classList.remove('active');
      });
      var link = qs('#sidebar .sb-link[href="#' + linkId + '"]');
      if (!link) return;
      link.classList.add('active');
      var page = link.closest('.sb-page');
      if (page) {
        this.setPage(page, true);
        var group = page.closest('.sb-group');
        if (group) this.setGroup(group, true);
        var side = qs('#sidebar');
        if (side) {
          var lr = link.getBoundingClientRect();
          var sr = side.getBoundingClientRect();
          if (lr.top < sr.top + 8 || lr.bottom > sr.bottom - 8) {
            side.scrollTop += (lr.top - sr.top) - sr.height / 3;
          }
        }
      }
    }
  };

  /* ================= índice TOC por sección ================= */
  var Toc = {
    cache: {},
    render: function (sec) {
      var list = qs('#toc-list');
      var sub = qs('#toc-sub');
      if (!list || !sec) return;
      if (sub) sub.textContent = sec.getAttribute('data-title') || '';
      var key = sec.id;
      var items = this.cache[key];
      if (!items) {
        items = qsa('h2[id], h3[id]', sec).map(function (h) {
          return {
            id: h.id,
            level: h.tagName.toLowerCase(),
            text: h.textContent.replace(/#\s*$/, '').trim()
          };
        });
        this.cache[key] = items;
      }
      if (!items.length) {
        list.innerHTML = '<li class="toc-hint">Esta sección no tiene subsecciones. ' +
          'Usa el menú lateral o el buscador (Ctrl+K) para explorar el resto del portal.</li>';
        return;
      }
      var html = '';
      items.forEach(function (it) {
        html += '<li><a href="#' + it.id + '" class="' +
          (it.level === 'h3' ? 'lv3' : 'lv2') + '" data-head="' + it.id + '">' +
          esc(it.text) + '</a></li>';
      });
      list.innerHTML = html;
    },
    setActive: function (head) {
      var list = qs('#toc-list');
      if (!list) return;
      qsa('a.active', list).forEach(function (a) { a.classList.remove('active'); });
      if (!head) return;
      var a = qs('a[data-head="' + head.id + '"]', list);
      if (a) {
        a.classList.add('active');
        var lr = a.getBoundingClientRect();
        var pr = list.getBoundingClientRect();
        if (lr.top < pr.top || lr.bottom > pr.bottom) {
          list.scrollTop += (lr.top - pr.top) - pr.height / 3;
        }
      }
    }
  };

  /* ================= scrollspy ================= */
  var Spy = {
    sections: [],
    heads: {},
    curSec: null,
    curHead: null,
    raf: 0,
    init: function () {
      var self = this;
      this.sections = qsa('.doc-section');
      this.sections.forEach(function (s) {
        self.heads[s.id] = qsa('h2[id], h3[id], h4[id]', s);
      });
      on(window, 'scroll', function () { self.schedule(); }, { passive: true });
      on(window, 'resize', function () { self.schedule(); });
      on(doc, 'toggle', function () { self.schedule(); }, true);
      this.schedule();
    },
    schedule: function () {
      if (this.raf) return;
      var self = this;
      this.raf = window.requestAnimationFrame(function () {
        self.raf = 0;
        self.update();
      });
      /* respaldo: si rAF no se emite (entornos sin frames), actualizar igual */
      window.setTimeout(function () {
        if (self.raf) {
          self.raf = 0;
          self.update();
        }
      }, 140);
    },
    update: function () {
      var y = window.scrollY || window.pageYOffset;
      var probe = topbarH() + 46;
      var sec = null, i;
      for (i = 0; i < this.sections.length; i++) {
        if (this.sections[i].getBoundingClientRect().top <= probe) sec = this.sections[i];
      }
      if (!sec) sec = this.sections[0];
      var head = null;
      if (sec) {
        var hs = this.heads[sec.id] || [];
        for (i = 0; i < hs.length; i++) {
          if (hs[i].getBoundingClientRect().top <= probe + 24) head = hs[i];
        }
      }
      if (sec !== this.curSec) {
        this.curSec = sec;
        Toc.render(sec);
        this.applyActive(sec, head);
      }
      if (head !== this.curHead) {
        this.curHead = head;
        Toc.setActive(head);
        this.applyActive(sec, head);
      }
      var bar = qs('#progress-bar');
      if (bar) {
        var max = doc.documentElement.scrollHeight - window.innerHeight;
        bar.style.width = (max > 0 ? Math.min(100, (y / max) * 100) : 0) + '%';
      }
      var tt = qs('#to-top');
      if (tt) {
        tt.classList.toggle('show', y > 480);
        var lbl = qs('#tt-label', tt);
        if (lbl && sec) lbl.textContent = sec.getAttribute('data-title') || 'Inicio';
      }
    },
    applyActive: function (sec, head) {
      if (!sec) return;
      var linkId = sec.id;
      if (head) {
        var hl = qs('#sidebar .sb-link[href="#' + head.id + '"]');
        if (hl) linkId = head.id;
      }
      Nav.activate(linkId);
    }
  };

  /* ================= buscador ================= */
  var Search = {
    entries: [],
    items: [],
    sel: 0,
    timer: null,
    init: function () {
      var self = this;
      var input = qs('#search-input');
      var box = qs('#search-results');
      if (!input || !box) return;

      this.entries = qsa('.doc-section').map(function (sec) {
        var clone = sec.cloneNode(true);
        qsa('.sec-nav, .sec-top, .anchor, .sec-kicker', clone).forEach(function (n) {
          if (n.parentNode) n.parentNode.removeChild(n);
        });
        var heads = qsa('h2[id], h3[id], h4[id]', sec).map(function (h) {
          return {
            id: h.id,
            text: h.textContent.replace(/#\s*$/, '').trim(),
            level: h.tagName
          };
        });
        return {
          id: sec.id,
          title: sec.getAttribute('data-title') || '',
          group: sec.getAttribute('data-group-label') || '',
          heads: heads,
          body: (clone.textContent || '').replace(/\s+/g, ' ').trim()
        };
      });

      on(input, 'input', function () {
        window.clearTimeout(self.timer);
        self.timer = window.setTimeout(function () { self.query(); }, 90);
      });
      on(input, 'focus', function () {
        if (input.value.trim()) self.query();
      });
      on(input, 'keydown', function (e) {
        if (e.key === 'ArrowDown') { e.preventDefault(); self.move(1); }
        else if (e.key === 'ArrowUp') { e.preventDefault(); self.move(-1); }
        else if (e.key === 'Enter') {
          e.preventDefault();
          var box2 = qs('#search-results');
          var cur = (box2 && (qs('.sr-item.sel', box2) || qs('.sr-item', box2)));
          if (cur) cur.click();
        } else if (e.key === 'Escape') {
          self.close();
          input.blur();
        }
      });
      on(box, 'click', function (e) {
        var item = e.target.closest ? e.target.closest('.sr-item') : null;
        if (!item) return;
        e.preventDefault();
        self.go(item);
      });
      on(doc, 'click', function (e) {
        if (!e.target.closest || !e.target.closest('.search')) self.close();
      });
      on(doc, 'keydown', function (e) {
        var tag = (e.target.tagName || '').toUpperCase();
        var typing = tag === 'INPUT' || tag === 'TEXTAREA';
        if ((e.ctrlKey || e.metaKey) && (e.key === 'k' || e.key === 'K')) {
          e.preventDefault();
          input.focus();
          input.select();
        } else if (e.key === '/' && !typing) {
          e.preventDefault();
          input.focus();
        }
      });
    },
    terms: function () {
      var input = qs('#search-input');
      var q = input ? input.value : '';
      return q.toLowerCase().split(/\s+/).filter(function (t) { return t.length >= 2; });
    },
    query: function () {
      var terms = this.terms();
      var box = qs('#search-results');
      if (!box) return;
      if (!terms.length) { this.close(); return; }
      var results = [];
      this.entries.forEach(function (en) {
        var score = 0, ok = true, hitHead = null, headHits = 0, bodyTerm = null;
        terms.forEach(function (t) {
          var s = 0;
          if (en.title.toLowerCase().indexOf(t) !== -1) s += 14;
          en.heads.forEach(function (h) {
            if (h.text.toLowerCase().indexOf(t) !== -1) {
              s += 7;
              var hits = 0;
              terms.forEach(function (t2) {
                if (h.text.toLowerCase().indexOf(t2) !== -1) hits++;
              });
              if (hits > headHits) {
                headHits = hits;
                hitHead = h;
              }
            }
          });
          if (en.body.toLowerCase().indexOf(t) !== -1) {
            s += 3;
            if (!bodyTerm) bodyTerm = t;
          }
          if (s === 0) ok = false;
          score += s;
        });
        if (ok && score > 0) {
          results.push({ en: en, score: score, head: hitHead, term: bodyTerm || terms[0] });
        }
      });
      results.sort(function (a, b) { return b.score - a.score; });
      this.items = results.slice(0, 15);
      this.render(terms);
    },
    render: function (terms) {
      var box = qs('#search-results');
      if (!box) return;
      if (!this.items.length) {
        box.innerHTML = '<div class="sr-empty">Sin resultados para «' +
          esc(terms.join(' ')) + '»</div>';
        box.hidden = false;
        return;
      }
      var n = this.items.length;
      var html = '<div class="sr-head">' + n + (n === 1 ? ' resultado' : ' resultados') + '</div>';
      this.items.forEach(function (it, idx) {
        var target = (it.head && it.head.id) || it.en.id;
        var crumb = it.en.group + ' › ' + it.en.title +
          (it.head ? ' › ' + it.head.text : '');
        html += '<a class="sr-item' + (idx === 0 ? ' sel' : '') +
          '" href="#' + target + '" data-sec="' + it.en.id + '">' +
          '<div class="sr-crumb">' + esc(crumb) + '</div>' +
          '<div class="sr-title">' + esc(it.head ? it.head.text : it.en.title) + '</div>' +
          '<div class="sr-snip">' + snippet(it.en.body, it.term, terms) + '</div></a>';
      });
      box.innerHTML = html;
      box.hidden = false;
      this.sel = 0;
    },
    move: function (delta) {
      var box = qs('#search-results');
      if (!box || box.hidden) return;
      var items = qsa('.sr-item', box);
      if (!items.length) return;
      this.sel = (this.sel + delta + items.length) % items.length;
      items.forEach(function (a, i) { a.classList.toggle('sel', i === Search.sel); });
      items[this.sel].scrollIntoView({ block: 'nearest' });
    },
    go: function (itemEl) {
      var secId = itemEl.getAttribute('data-sec');
      var href = itemEl.getAttribute('href') || '';
      var targetId = href.replace('#', '');
      this.close();
      var target = doc.getElementById(targetId) || doc.getElementById(secId);
      var secEl = doc.getElementById(secId);
      var terms = this.terms();
      if (target) scrollToEl(target);
      if (secEl && terms.length) flash(secEl, terms);
    },
    close: function () {
      var box = qs('#search-results');
      if (box) box.hidden = true;
    }
  };

  function markTerms(text, terms) {
    var lower = text.toLowerCase();
    var ranges = [];
    terms.forEach(function (t) {
      var i = 0;
      while ((i = lower.indexOf(t, i)) !== -1) {
        ranges.push([i, i + t.length]);
        i += t.length;
      }
    });
    if (!ranges.length) return esc(text);
    ranges.sort(function (a, b) { return a[0] - b[0]; });
    var merged = [];
    ranges.forEach(function (r) {
      var last = merged[merged.length - 1];
      if (last && r[0] <= last[1]) last[1] = Math.max(last[1], r[1]);
      else merged.push([r[0], r[1]]);
    });
    var out = '', pos = 0;
    merged.forEach(function (r) {
      out += esc(text.slice(pos, r[0])) +
        '<mark>' + esc(text.slice(r[0], r[1])) + '</mark>';
      pos = r[1];
    });
    return out + esc(text.slice(pos));
  }

  function snippet(body, term, terms) {
    var i = body.toLowerCase().indexOf(term);
    if (i < 0) i = 0;
    var s = Math.max(0, i - 62);
    var e = Math.min(body.length, i + term.length + 96);
    var raw = (s > 0 ? '…' : '') + body.slice(s, e) + (e < body.length ? '…' : '');
    return markTerms(raw, terms);
  }

  /* ---- resaltado de coincidencias en el destino ---- */
  var flashTimer = null;
  function clearFlash() {
    qsa('mark.flash').forEach(function (m) {
      var parent = m.parentNode;
      if (!parent) return;
      parent.replaceChild(doc.createTextNode(m.textContent), m);
      if (parent.normalize) parent.normalize();
    });
  }
  function flash(rootEl, terms) {
    clearFlash();
    var walker = doc.createTreeWalker(rootEl, NodeFilter.SHOW_TEXT, {
      acceptNode: function (node) {
        var p = node.parentElement;
        if (!p) return NodeFilter.FILTER_REJECT;
        if (p.closest('script, style, svg, .sec-nav, .sec-top, .anchor, .toc'))
          return NodeFilter.FILTER_REJECT;
        return NodeFilter.FILTER_ACCEPT;
      }
    });
    var nodes = [], n;
    while ((n = walker.nextNode())) nodes.push(n);
    var count = 0;
    nodes.forEach(function (node) {
      if (count > 90) return;
      var text = node.nodeValue;
      var lower = text.toLowerCase();
      var ranges = [];
      terms.forEach(function (t) {
        var i = 0;
        while ((i = lower.indexOf(t, i)) !== -1 && ranges.length < 40) {
          ranges.push([i, i + t.length]);
          i += t.length;
        }
      });
      if (!ranges.length) return;
      ranges.sort(function (a, b) { return a[0] - b[0]; });
      var frag = doc.createDocumentFragment();
      var pos = 0;
      ranges.forEach(function (r) {
        if (r[0] < pos) return;
        if (r[0] > pos) frag.appendChild(doc.createTextNode(text.slice(pos, r[0])));
        var mk = doc.createElement('mark');
        mk.className = 'flash';
        mk.textContent = text.slice(r[0], r[1]);
        frag.appendChild(mk);
        pos = r[1];
        count++;
      });
      if (pos < text.length) frag.appendChild(doc.createTextNode(text.slice(pos)));
      if (node.parentNode) node.parentNode.replaceChild(frag, node);
    });
    window.clearTimeout(flashTimer);
    flashTimer = window.setTimeout(clearFlash, 9000);
  }

  /* ================= botones copiar ================= */
  var Copy = {
    init: function () {
      var self = this;
      qsa('.code').forEach(function (block) {
        var bar = qs('.code-bar', block);
        var codeEl = qs('pre code', block);
        if (!bar || !codeEl) return;
        var btn = doc.createElement('button');
        btn.type = 'button';
        btn.className = 'copy-btn';
        btn.setAttribute('aria-label', 'Copiar código');
        btn.innerHTML =
          '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" ' +
          'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
          '<rect x="9" y="9" width="13" height="13" rx="2"/>' +
          '<path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>' +
          '<span>Copiar</span>';
        on(btn, 'click', function () {
          self.copy(codeEl.textContent, btn);
        });
        bar.appendChild(btn);
      });
    },
    copy: function (text, btn) {
      var label = qs('span', btn);
      var ok = function () {
        btn.classList.add('done');
        if (label) label.textContent = '¡Copiado!';
        toast('Copiado al portapapeles');
        window.setTimeout(function () {
          btn.classList.remove('done');
          if (label) label.textContent = 'Copiar';
        }, 1700);
      };
      var fail = function () {
        var ta = doc.createElement('textarea');
        ta.value = text;
        ta.setAttribute('readonly', '');
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        doc.body.appendChild(ta);
        ta.select();
        var done = false;
        try { done = doc.execCommand('copy'); } catch (e) {}
        doc.body.removeChild(ta);
        if (done) ok(); else toast('No se pudo copiar automáticamente');
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(ok, fail);
      } else {
        fail();
      }
    }
  };

  /* ================= ampliación de diagramas ================= */
  var Dm = {
    modal: null,
    svg: null,
    natural: 800,
    zoom: 800,
    init: function () {
      var self = this;
      this.modal = qs('#dm-modal');
      if (!this.modal) return;
      qsa('[data-diagram-expand]').forEach(function (btn) {
        on(btn, 'click', function () {
          self.open(btn.getAttribute('data-diagram-expand'));
        });
      });
      on(qs('#dm-close'), 'click', function () { self.close(); });
      on(qs('#dm-zoom-in'), 'click', function () { self.setZoom(self.zoom * 1.3); });
      on(qs('#dm-zoom-out'), 'click', function () { self.setZoom(self.zoom / 1.3); });
      on(qs('#dm-zoom-fit'), 'click', function () { self.fit(); });
      on(this.modal, 'click', function (e) {
        if (e.target === self.modal) self.close();
      });
      on(doc, 'keydown', function (e) {
        if (e.key === 'Escape' && self.modal.classList.contains('open')) self.close();
      });
    },
    open: function (id) {
      var fig = doc.getElementById(id);
      if (!fig) return;
      var src = qs('.dm-svg', fig);
      if (!src || !this.modal) return;
      this.svg = src.cloneNode(true);
      var bodyEl = qs('#dm-modal-body');
      bodyEl.innerHTML = '';
      bodyEl.appendChild(this.svg);
      this.natural = parseFloat(src.getAttribute('width')) || 800;
      var title = qs('#dm-modal-title');
      var figTitle = qs('.diagram-title', fig);
      if (title) title.textContent = figTitle ? figTitle.textContent : 'Diagrama';
      bodyEl.scrollTop = 0;
      this.modal.classList.add('open');
      this.fit();
      var closeBtn = qs('#dm-close');
      if (closeBtn) closeBtn.focus();
    },
    fit: function () {
      var bodyEl = qs('#dm-modal-body');
      if (!bodyEl) return;
      var avail = bodyEl.clientWidth - 12;
      this.setZoom(Math.min(this.natural, Math.max(320, avail)));
    },
    setZoom: function (px) {
      this.zoom = Math.max(180, Math.min(7000, px));
      if (this.svg) {
        this.svg.style.width = this.zoom + 'px';
        this.svg.style.maxWidth = 'none';
      }
      var lbl = qs('#dm-zoom-label');
      if (lbl) lbl.textContent = Math.round((this.zoom / this.natural) * 100) + '%';
    },
    close: function () {
      if (this.modal) this.modal.classList.remove('open');
      this.svg = null;
    }
  };

  /* ================= volver al inicio de la sección ================= */
  var ToTop = {
    init: function () {
      on(qs('#to-top'), 'click', function () {
        var sec = Spy.curSec;
        if (sec) scrollToEl(sec);
        else window.scrollTo({ top: 0, behavior: reducedMotion ? 'auto' : 'smooth' });
      });
    }
  };

  /* ================= arranque ================= */
  function init() {
    Theme.init();
    Nav.init();
    Copy.init();
    Dm.init();
    Search.init();
    Spy.init();
    ToTop.init();
    if (window.location.hash) {
      window.setTimeout(function () { Spy.schedule(); }, 60);
    }
  }

  if (doc.readyState === 'loading') {
    doc.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
"""


# --------------------------------------------------------------------------
# Plantilla del documento
# --------------------------------------------------------------------------

ICON_MENU = (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
    'stroke-linecap="round" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16"/></svg>'
)
ICON_SEARCH = (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
    'stroke-linecap="round" aria-hidden="true">'
    '<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/></svg>'
)
ICON_SUN = (
    '<svg class="ic-sun" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
    'stroke-width="2" stroke-linecap="round" aria-hidden="true">'
    '<circle cx="12" cy="12" r="4"/>'
    '<path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2'
    'M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>'
)
ICON_MOON = (
    '<svg class="ic-moon" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>'
)
ICON_TOC = (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
    'stroke-linecap="round" aria-hidden="true"><path d="M8 6h13M8 12h13M8 18h13"/>'
    '<circle cx="3.5" cy="6" r="1.2" fill="currentColor" stroke="none"/>'
    '<circle cx="3.5" cy="12" r="1.2" fill="currentColor" stroke="none"/>'
    '<circle cx="3.5" cy="18" r="1.2" fill="currentColor" stroke="none"/></svg>'
)
ICON_CLOSE = (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
    'stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>'
)
ICON_UP = (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" '
    'stroke-linecap="round" stroke-linejoin="round" width="14" height="14" '
    'aria-hidden="true"><path d="M12 19V5M5 12l7-7 7 7"/></svg>'
)
ICON_CHEV = (
    '<svg class="chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
    'stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" '
    'aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>'
)

TEMPLATE = """<!DOCTYPE html>
<html lang="es" data-theme="light">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>GVBA — Documentación</title>
<meta name="description" content="Portal de documentación de GVBA: Modern Development for VBA. Manual de usuario consolidado en un único archivo autocontenido y navegable sin conexión.">
<script>
(function () {
  try {
    var t = window.localStorage.getItem('gvba-docs-theme');
    if (!t) {
      t = (window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches)
        ? 'dark' : 'light';
    }
    document.documentElement.setAttribute('data-theme', t);
  } catch (e) {}
})();
</script>
<style>
__CSS__
</style>
</head>
<body>
<div id="progress"><div id="progress-bar"></div></div>

<header class="topbar">
  <button id="btn-menu" class="icon-btn" type="button" aria-label="Abrir menú de navegación" aria-controls="sidebar">__ICON_MENU__</button>
  <a class="brand" href="#portada"><span class="logo" aria-hidden="true">G</span>GVBA <span class="sub">docs</span></a>
  <div class="search" role="search">
    <div class="search-box">
      __ICON_SEARCH__
      <input id="search-input" type="search" placeholder="Buscar en la documentación…" autocomplete="off" spellcheck="false" aria-label="Buscar en la documentación">
      <kbd>Ctrl K</kbd>
    </div>
    <div id="search-results" class="search-results" hidden></div>
  </div>
  <button id="btn-toc" class="icon-btn" type="button" aria-label="Índice de la sección actual">__ICON_TOC__</button>
  <button id="btn-theme" class="icon-btn" type="button" aria-label="Cambiar a modo oscuro">__ICON_SUN____ICON_MOON__</button>
</header>

<div class="layout">
  <nav id="sidebar" class="sidebar" aria-label="Navegación del portal">
__SIDEBAR__
  </nav>
  <button id="nav-backdrop" class="nav-backdrop" type="button" hidden aria-label="Cerrar menú"></button>
  <main id="content" class="content">
__CONTENT__
    <footer class="site-footer">
      <p>Portal de documentación generado desde los archivos Markdown del proyecto con <code>build_docs.py</code> · archivado en <code>docs/index.html</code> · un único archivo autocontenido: funciona sin conexión mediante <code>file://</code>.</p>
      <p><strong>GVBA</strong> · Modern Development for VBA · Windows · Python 3.12+ y pywin32.</p>
    </footer>
  </main>
  <aside id="toc" class="toc" aria-label="Índice de la sección actual">
    <p class="toc-title">En esta sección</p>
    <p class="toc-sub" id="toc-sub"></p>
    <ul id="toc-list"></ul>
  </aside>
</div>

<button id="to-top" type="button" aria-label="Volver al inicio de la sección">__ICON_UP__<span class="tt-label" id="tt-label"></span></button>
<div id="toast" role="status" aria-live="polite"></div>

<div id="dm-modal" class="dm-modal" role="dialog" aria-modal="true" aria-label="Diagrama ampliado">
  <div class="dm-modal-bar">
    <span class="dm-modal-title" id="dm-modal-title">Diagrama</span>
    <button id="dm-zoom-out" class="btn-mini" type="button" aria-label="Reducir zoom">−</button>
    <span class="btn-mini" id="dm-zoom-label" aria-live="polite">100%</span>
    <button id="dm-zoom-in" class="btn-mini" type="button" aria-label="Aumentar zoom">+</button>
    <button id="dm-zoom-fit" class="btn-mini" type="button">Ajustar</button>
    <button id="dm-close" class="icon-btn" type="button" aria-label="Cerrar">__ICON_CLOSE__</button>
  </div>
  <div class="dm-modal-body" id="dm-modal-body"></div>
</div>

<script>
__JS__
</script>
</body>
</html>
"""


# --------------------------------------------------------------------------
# Ensamblado
# --------------------------------------------------------------------------

def _e(s: str) -> str:
    return htmllib.escape(str(s), quote=True)


def portada_html(converted: list[dict], spec_map: dict[str, str]) -> str:
    dummy = Ctx(dict(id="portada", path="", group=""), spec_map, {})
    by_group: dict[str, list[dict]] = {}
    for c in converted:
        by_group.setdefault(c["meta"]["group"], []).append(c)

    def d(text: str) -> str:
        return inline(text, dummy)

    manual_n = len(by_group.get("manual", []))

    cards = [
        ("i1", "Proyecto",
         "Instalación para desarrolladores, inicio rápido, códigos de salida, "
         "requisitos operacionales y estructura del repositorio.",
         "#sec-proyecto", "1 página",
         '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/>'),
        ("i2", "Manual de usuario",
         f"{manual_n} páginas: instalación, inicio rápido, conceptos, comandos, "
         "configuración, automatización JSON, conflictos, respaldos, seguridad "
         "y solución de problemas.",
         "#sec-manual", f"{manual_n} páginas",
         '<path d="M12 6.5C10.5 5 8.5 4.5 4 4.5v13C8.5 17.5 10.5 18 12 19.5"/>'
         '<path d="M12 6.5C13.5 5 15.5 4.5 20 4.5v13C15.5 17.5 13.5 18 12 19.5"/>'
         '<path d="M12 6.5v13"/>'),
    ]
    cards_html = []
    for cls, title, text, href, meta, icon in cards:
        cards_html.append(
            f'<a class="card" href="{href}">'
            f'<span class="card-ic {cls}" aria-hidden="true">'
            f'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
            f'stroke-linecap="round" stroke-linejoin="round">{icon}</svg></span>'
            f"<h3>{_e(title)}</h3><p>{_e(text)}</p>"
            f'<span class="card-meta">{_e(meta)}</span></a>'
        )

    idx_groups = []
    for gid, gname in GROUPS.items():
        items = by_group.get(gid, [])
        if not items:
            continue
        lis = []
        for c in items:
            lis.append(
                f'<li><a class="idx-t" href="#sec-{c["meta"]["id"]}">'
                f'{_e(c["meta"]["title"])}</a>'
                f'<span class="idx-d">{d(c["meta"]["desc"])}</span></li>'
            )
        idx_groups.append(
            f'<div class="idx-group"><h3>{_e(gname)}</h3><ul>{"".join(lis)}</ul></div>'
        )

    return f"""    <section class="portada doc-section" id="portada" data-title="Portada" data-group-label="Inicio">
      <div class="hero">
        <span class="hero-tag">Documentación · v1.1</span>
        <h1>GVBA — Documentación completa</h1>
        <p class="lead"><strong>GVBA</strong> — Modern Development for VBA:
        sincroniza, versiona y gestiona proyectos VBA de Microsoft Office desde
        la línea de comandos. Este portal consolida el manual de usuario en un
        único archivo, navegable sin conexión a Internet.</p>
        <p class="hero-hint">Busca cualquier tema con <kbd>Ctrl</kbd>+<kbd>K</kbd>, navega con el
        menú lateral jerárquico o recorre el índice general de la documentación.</p>
        <div class="cards">
          {"".join(cards_html)}
        </div>
      </div>
      <div class="index-gen">
        <h2>Índice general</h2>
        <p>Toda la documentación del proyecto, organizada según la estructura real del repositorio.</p>
        {"".join(idx_groups)}
      </div>
    </section>"""


def sidebar_html(converted: list[dict]) -> str:
    by_group: dict[str, list[dict]] = {}
    for c in converted:
        by_group.setdefault(c["meta"]["group"], []).append(c)

    out = ['    <ul class="nav-list">']
    out.append(
        '      <li class="nav-home">'
        '<a class="sb-link" href="#portada">Portada</a></li>'
    )
    for gid, gname in GROUPS.items():
        items = by_group.get(gid, [])
        if not items:
            continue
        out.append(f'      <li class="sb-group open" data-group="{gid}">')
        out.append(
            f'        <button type="button" class="sb-gbtn" aria-expanded="true">'
            f"{ICON_CHEV}<span>{_e(gname)}</span></button>"
        )
        out.append('        <div class="sb-group-body"><ul class="nav-list">')
        for c in items:
            meta = c["meta"]
            h2s = [h for h in c["ctx"].headings if h["level"] == 2]
            out.append(f'          <li class="sb-page" data-page="{meta["id"]}">')
            out.append('            <div class="sb-row">')
            out.append(
                f'              <a class="sb-link" href="#sec-{meta["id"]}">'
                f"{_e(meta['title'])}</a>"
            )
            if h2s:
                out.append(
                    f'              <button type="button" class="sb-pbtn" '
                    f'aria-expanded="false" aria-label="Subsecciones de '
                    f'{_e(meta["title"])}">{ICON_CHEV}</button>'
                )
            out.append("            </div>")
            if h2s:
                out.append('            <div class="sb-sub"><ul>')
                for h in h2s:
                    out.append(
                        f'              <li><a class="sb-link" href="#{h["anchor"]}">'
                        f"{_e(h['plain'])}</a></li>"
                    )
                out.append("            </ul></div>")
            out.append("          </li>")
        out.append("        </ul></div>")
        out.append("      </li>")
    out.append("    </ul>")
    return "\n".join(out)


def section_html(converted: list[dict], idx: int, spec_map: dict[str, str]) -> str:
    c = converted[idx]
    meta = c["meta"]
    ctx = c["ctx"]
    group = GROUPS[meta["group"]]
    title = ctx.title or meta["title"]
    desc = meta["desc"]
    # descripción y título con su propio contexto (referencias § -> especificación)
    desc_html = inline(desc, Ctx(dict(id=f"__{meta['id']}", path="", group=""), spec_map, {}))

    prev_c = converted[idx - 1] if idx > 0 else None
    next_c = converted[idx + 1] if idx + 1 < len(converted) else None

    nav_parts = ['    <nav class="sec-nav" aria-label="Navegación entre secciones">']
    if prev_c:
        nav_parts.append(
            f'      <a class="prev" href="#sec-{prev_c["meta"]["id"]}">'
            f'<span class="dir">← Sección anterior</span>'
            f'<span class="ttl">{_e(prev_c["meta"]["title"])}</span></a>'
        )
    else:
        nav_parts.append('      <span class="spacer"></span>')
    if next_c:
        nav_parts.append(
            f'      <a class="next" href="#sec-{next_c["meta"]["id"]}">'
            f'<span class="dir">Sección siguiente →</span>'
            f'<span class="ttl">{_e(next_c["meta"]["title"])}</span></a>'
        )
    else:
        nav_parts.append('      <span class="spacer"></span>')
    nav_parts.append("    </nav>")

    return f"""    <section class="doc-section" id="sec-{meta["id"]}" data-title="{_e(meta["title"])}" data-group-label="{_e(group)}">
      <header class="sec-head">
        <p class="sec-kicker">{_e(group)}</p>
        <div class="sec-title-row">
          <h1 class="sec-title">{inline(title, Ctx(dict(id=f"__{meta['id']}t", path="", group=""), spec_map, {}))}</h1>
          <a class="sec-top" href="#sec-{meta["id"]}">{ICON_UP}Inicio de sección</a>
        </div>
        <p class="sec-desc">{desc_html}</p>
      </header>
{c["body"]}
{chr(10).join(nav_parts)}
    </section>"""


def convert_all() -> tuple[list[dict], dict[str, str], list[str]]:
    """Pase 1 (títulos) + mapa § + pase 2 (contenido final)."""
    warns: list[str] = []
    stage1: list[dict] = []
    for meta in DOCS:
        path = ROOT / meta["path"]
        if not path.exists():
            warns.append(f"FUENTE AUSENTE: {meta['path']}")
            continue
        lines = path.read_text(encoding="utf-8").splitlines()
        ctx = Ctx(meta, {}, {})
        convert_blocks(lines, ctx, consume_h1=True)
        if not ctx.title:
            warns.append(f"{meta['path']}: sin H1; se usa el título del índice")
            ctx.title = meta["title"]
        for w in ctx.warnings:
            # Pase 1: aún no existen frag_maps, así que los fallos de ancla son
            # falsos positivos; el pase 2 los reevalúa con el mapa completo.
            if "ancla no encontrada" in w:
                continue
            warns.append(f"{meta['path']}: {w}")
        if ctx.extra_h1:
            warns.append(f"{meta['path']}: {ctx.extra_h1} H1 adicionales convertidos")
        stage1.append(dict(meta=meta, lines=lines, ctx=ctx))

    # mapa §N -> anclas: la especificación se retiró del repositorio, así que
    # el mapa queda vacío y las referencias §NN se emiten como texto plano.
    spec_map: dict[str, str] = {}

    frag_maps = {
        s["meta"]["path"]: {h["slug"]: h["anchor"] for h in s["ctx"].headings}
        for s in stage1
    }

    # mapas numéricos por documento: §N -> ancla (encabezados + ítems de lista)
    num_maps: dict[str, dict[str, str]] = {}
    for s in stage1:
        m: dict[str, str] = {}
        for h in s["ctx"].headings:
            mm = re.match(r"^(\d+(?:\.\d+)*)\.?\s", h["plain"])
            if mm:
                m.setdefault(mm.group(1), h["anchor"])
        for k, a in s["ctx"].li_nums.items():
            m.setdefault(k, a)
        num_maps[s["meta"]["id"]] = m

    out: list[dict] = []
    for s in stage1:
        ctx2 = Ctx(s["meta"], spec_map, frag_maps, num_maps)
        body = convert_blocks(s["lines"], ctx2, consume_h1=True)
        for w in ctx2.warnings:
            warns.append(f"{s['meta']['path']}: {w}")
        if ctx2.unmapped_xrefs:
            keys = ", ".join("§" + k for k in sorted(ctx2.unmapped_xrefs))
            warns.append(f"{s['meta']['path']}: referencias § sin ancla: {keys}")
        out.append(dict(meta=s["meta"], ctx=ctx2, body=body))
    return out, spec_map, warns


def build_html() -> tuple[str, list[dict], list[str]]:
    converted, spec_map, warns = convert_all()
    portada = portada_html(converted, spec_map)
    sections = [portada] + [section_html(converted, i, spec_map) for i in range(len(converted))]
    content = "\n".join(sections)
    sidebar = sidebar_html(converted)
    html_text = (
        TEMPLATE
        .replace("__CSS__", CSS)
        .replace("__JS__", JS)
        .replace("__ICON_MENU__", ICON_MENU)
        .replace("__ICON_SEARCH__", ICON_SEARCH)
        .replace("__ICON_SUN__", ICON_SUN)
        .replace("__ICON_MOON__", ICON_MOON)
        .replace("__ICON_TOC__", ICON_TOC)
        .replace("__ICON_CLOSE__", ICON_CLOSE)
        .replace("__ICON_UP__", ICON_UP)
        .replace("__SIDEBAR__", sidebar)
        .replace("__CONTENT__", content)
    )
    return html_text, converted, warns


# --------------------------------------------------------------------------
# Validación
# --------------------------------------------------------------------------

_WORD_RE = re.compile(r"[a-záéíóúüñ0-9]+(?:[._/\-][a-záéíóúüñ0-9]+)*")
_FENCE_RE = re.compile(r"^(\s*)(`{3,}|~{3,})\s*([^\s`]*)\s*$", re.M)
_MD_HEAD_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*$", re.M)

_EXT_CHECKS = [
    # Solo recursos que la página cargaría; los enlaces <a href> y el texto
    # plano (p. ej. la URL del repositorio en el README) no lo son.
    (re.compile(r"\b(?:src|poster)\s*=\s*[\"']?(?:https?:)?//", re.I), "recurso externo (src)"),
    (re.compile(r"<script[^>]+\bsrc\s*=", re.I), "script con src externo"),
    (re.compile(r"<link[^>]+\brel\s*=\s*[\"']stylesheet", re.I), "hoja de estilo externa"),
    (re.compile(r"@import\b"), "@import en CSS"),
    (re.compile(r"url\(\s*[\"']?(?:https?:)?//", re.I), "recurso url() externo"),
    (re.compile(r"\bcdn\b", re.I), "referencia a CDN"),
]


def _md_words(md: str) -> list[str]:
    # los destinos de enlace no son texto visible
    md = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", md)
    return _WORD_RE.findall(md.lower())


def validate(html_text: str, converted: list[dict]) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warns: list[str] = []

    # variantes útiles: sin <script> (el JS construye href dinámicos) y solo texto
    no_script = re.sub(r"<script\b.*?</script>", "", html_text, flags=re.S | re.I)
    # "tight": etiquetas eliminadas sin separador (coincidencias literales)
    text_tight = htmllib.unescape(re.sub(r"<[^>]+>", "", no_script))
    # "words": el resaltado (<span>) se quita sin separador para no partir tokens
    # (`$s.complete`), mientras que código, saltos y énfasis actúan como
    # separadores (como en el Markdown original donde van entre ` ` o ** )
    _span_tags = re.compile(r"</?span\b[^>]*>", re.I)
    _sep_tags = re.compile(
        r"</?(?:code|br|strong|em|a|mark|kbd|button)\b[^>]*>", re.I
    )
    text_words = htmllib.unescape(
        re.sub(r"<[^>]+>", " ", _sep_tags.sub(" ", _span_tags.sub("", no_script)))
    )

    # 1) IDs únicos
    ids = re.findall(r'\sid="([^"]+)"', no_script)
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        errors.append("IDs duplicados: " + ", ".join(sorted(dup)[:10]))
    id_set = set(ids)

    # 2) enlaces internos resueltos
    hrefs = re.findall(r'href="#([^"]+)"', no_script)
    missing = sorted({h for h in hrefs if h not in id_set})
    if missing:
        errors.append("enlaces internos sin destino: " + ", ".join(missing[:15]))

    # 3) autocontención
    for pat, label in _EXT_CHECKS:
        m = pat.search(html_text)
        if m:
            errors.append(f"{label}: …{html_text[max(0, m.start()-40):m.end()+40]}…")

    # 4) sin tokens residuales del conversor
    if "\x00" in html_text:
        errors.append("quedan tokens \\x00 sin restaurar")
    if "%%BR%%" in html_text:
        errors.append("quedan marcadores %%BR%% sin sustituir")

    # 5) diagramas (solo se exige SVG si el corpus contiene diagramas)
    n_svg = html_text.count('class="dm-svg"')
    n_fallback = html_text.count("diagram-fallback")
    if n_fallback:
        warns.append(f"{n_fallback} diagrama(s) mermaid sin renderizar")
    n_mermaid_src = sum(
        len(re.findall(r"^```mermaid\s*$", (ROOT / c["meta"]["path"]).read_text(encoding="utf-8"), re.M))
        for c in converted
    )
    if n_svg == 0 and n_mermaid_src:
        errors.append("no se renderizó ningún diagrama SVG")

    # 6) cobertura: encabezados, bloques de código y palabras
    unescaped = text_tight
    html_word_bag = set(_WORD_RE.findall(text_words.lower()))
    for c in converted:
        meta = c["meta"]
        md = (ROOT / meta["path"]).read_text(encoding="utf-8")
        # encabezados visibles
        in_fence = False
        for line in md.splitlines():
            if _FENCE_RE.match(line):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            m = _MD_HEAD_RE.match(line)
            if m:
                plain = strip_inline_md(re.sub(r"\s+#+\s*$", "", m.group(2))).strip()
                if plain and plain not in unescaped:
                    errors.append(f"{meta['path']}: encabezado ausente en el HTML: {plain[:60]}")
        # contenido de bloques de código (línea a línea, sin sangría)
        in_fence = False
        buf: list[str] = []
        for line in md.splitlines() + ["```"]:
            if _FENCE_RE.match(line):
                if in_fence:
                    for cl in buf:
                        cl2 = cl.strip()
                        if cl2 and cl2 not in unescaped:
                            errors.append(
                                f"{meta['path']}: línea de código ausente: {cl2[:70]}"
                            )
                    buf = []
                in_fence = not in_fence
                continue
            if in_fence:
                buf.append(line)
        # palabras
        missing_w = [
            w for w in set(_md_words(md))
            if len(w) >= 2 and not w.isdigit() and w not in html_word_bag
        ]
        if missing_w:
            warns.append(
                f"{meta['path']}: {len(missing_w)} palabra(s) no localizadas: "
                + ", ".join(sorted(missing_w)[:8])
            )

    # 7) balance de etiquetas
    from html.parser import HTMLParser

    class _Bal(HTMLParser):
        VOID = {
            "area", "base", "br", "col", "embed", "hr", "img", "input",
            "link", "meta", "param", "source", "track", "wbr",
        }

        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.stack: list[str] = []
            self.errors: list[str] = []
            self.in_a = 0

        def handle_starttag(self, tag, attrs):
            if tag == "a":
                if self.in_a:
                    self.errors.append("anidamiento inválido: <a> dentro de <a>")
                self.in_a += 1
            if tag not in self.VOID:
                self.stack.append(tag)

        def handle_endtag(self, tag):
            if tag == "a":
                self.in_a = max(0, self.in_a - 1)
            if tag in self.VOID:
                return
            if not self.stack:
                self.errors.append(f"cierre sin apertura: {tag}")
                return
            if self.stack[-1] == tag:
                self.stack.pop()
                return
            if tag in self.stack:
                while self.stack and self.stack[-1] != tag:
                    self.errors.append(f"sin cerrar: {self.stack[-1]}")
                    self.stack.pop()
                if self.stack:
                    self.stack.pop()
            else:
                self.errors.append(f"cierre inesperado: {tag}")

    bal = _Bal()
    bal.feed(html_text)
    bal.close()
    for e in bal.errors[:10]:
        errors.append(f"HTML: {e}")
    if bal.stack:
        errors.append("HTML: sin cerrar -> " + ", ".join(bal.stack[:10]))

    # 8) JS con Node (si está disponible)
    node = shutil.which("node")
    if node:
        scripts = re.findall(r"<script>(.*?)</script>", html_text, re.S)
        with tempfile.NamedTemporaryFile(
            "w", suffix=".js", delete=False, encoding="utf-8", dir=tempfile.gettempdir()
        ) as fh:
            fh.write("\n;\n".join(scripts))
            tmp = fh.name
        try:
            try:
                r = subprocess.run(
                    [node, "--check", tmp],
                    capture_output=True, text=True, encoding="utf-8", timeout=30,
                )
            except subprocess.TimeoutExpired:
                warns.append("node --check superó 30 s: verificación omitida")
                r = None
            if r is not None and r.returncode != 0:
                errors.append("JavaScript con errores de sintaxis:\n" + (r.stderr or ""))
        finally:
            try:
                Path(tmp).unlink()
            except OSError:
                pass
    else:
        warns.append("node no disponible: se omite la verificación de sintaxis JS")

    return errors, warns


# --------------------------------------------------------------------------
# Punto de entrada
# --------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description="Genera docs/index.html (portal autocontenido)")
    ap.add_argument("--check", action="store_true", help="solo validar el archivo existente")
    args = ap.parse_args()

    if args.check:
        if not OUT.exists():
            print(f"ERROR: no existe {OUT}")
            return 1
        html_text = OUT.read_text(encoding="utf-8")
        converted, _spec, warns = convert_all()
        errors, vwarns = validate(html_text, converted)
        warns = warns + vwarns
    else:
        html_text, converted, warns = build_html()
        errors, vwarns = validate(html_text, converted)
        warns = warns + vwarns
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(html_text, encoding="utf-8", newline="\n")
        size = OUT.stat().st_size
        print(f"Generado {OUT.relative_to(ROOT)} ({size:,} bytes)".replace(",", "."))

    n_sec = html_text.count('class="doc-section"')
    n_h2 = len(re.findall(r"<h2\b", html_text))
    n_tab = html_text.count('class="table-wrap"')
    n_code = html_text.count('class="code"')
    n_svg = html_text.count('class="dm-svg"')
    print(
        f"Secciones: {n_sec} · encabezados h2: {n_h2} · tablas: {n_tab} · "
        f"bloques de código: {n_code} · diagramas SVG: {n_svg}"
    )

    if warns:
        print(f"\nAvisos ({len(warns)}):")
        for w in warns:
            print(f"  - {w}")
    if errors:
        print(f"\nERRORES ({len(errors)}):")
        for e in errors:
            print(f"  ! {e}")
        return 1
    print("\nValidación: sin errores.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
