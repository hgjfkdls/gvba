"""Contenido de ayuda de la CLI: una sola fuente para argparse, hints y JSON.

- Nivel 1: ``GLOBAL_EPILOG`` — ayuda global con comandos agrupados.
- Nivel 2: ``format_epilog(command)`` — secciones fijas por comando
  (qué hace, códigos, ejemplos, ver también).
- Nivel 3: ``hint_for(...)`` — sugerencia contextual cuando un comando falla.

Todo el contenido es estático y sin lógica: si cambia un comando, cambia aquí
y se propaga automáticamente a ``gvba <comando> --help``, a la salida humana y
al envelope JSON.
"""

from __future__ import annotations

from dataclasses import dataclass

#: Orden de evaluación normativo de códigos de salida.
#: Se usa `->` (ASCII): las flechas Unicode no existen en cp1252 y se
#: perderían en consolas Windows legacy.
EXIT_ORDER_TEXT = "2 -> 12 -> 10 -> 3 -> 11 -> 4 -> 7 -> 8 -> 9 -> 6 -> 5 -> 0"


@dataclass(frozen=True)
class CommandHelp:
    """Ayuda específica de un comando (nivel 2)."""

    summary: str                      # una línea: help= del subcomando
    description: str                  # "Qué hace" (multi-línea)
    exit_codes: tuple[int, ...]
    examples: tuple[str, ...]
    see_also: tuple[str, ...]
    exit_note: str | None = None      # nota adicional (p. ej. modo --offline)


def format_epilog(command: str) -> str:
    """Renderiza el epílogo estándar de ``gvba <comando> --help``.

    La descripción (``Qué hace``) se muestra argparse como ``description``
    antes de las opciones; el epílogo aporta códigos, ejemplos y referencias.
    """
    info = COMMAND_HELP[command]
    codes = "  ".join(str(c) for c in info.exit_codes)
    lines: list[str] = []
    lines.append("Códigos de salida:")
    lines.append(f"  {codes}")
    lines.append(
        f"  (orden de evaluación: {EXIT_ORDER_TEXT}; 1 = fallback)"
    )
    if info.exit_note:
        lines.append(f"  {info.exit_note}")
    lines.append("")
    lines.append("Ejemplos:")
    for example in info.examples:
        lines.append(f"  {example}")
    lines.append("")
    lines.append("Ver también:")
    lines.append("  " + " · ".join(info.see_also))
    lines.append("")
    lines.append("Ayuda general: gvba --help · Manual: docs/README.md")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Nivel 1 — ayuda global
# ---------------------------------------------------------------------------

GLOBAL_EPILOG = f"""\
comandos por categoría:
  Proyecto:
    create-project       Crear proyecto con la estructura estándar
    set-document         Asociar o cambiar el único documento Office
  Sincronización:
    push                 src/ -> Office
    pull                 Office -> src/
    diff                 Diferencias sin modificar nada
    status               Estados, conflictos y recuperación
  Diagnóstico y mantenimiento:
    validate             Validar estructura/configuración/operación
    backup               Backup manual con manifiesto (sin Office)
    recover              Diagnosticar y resolver journals interrumpidos
  Versionado:
    commit               Snapshot del src/ actual (commit tipo git)
    log                  Historial de commits
    branch               Ramas: listar / crear / cambiar / borrar
    tag                  Etiquetas SemVer sobre commits
    reset                Mover puntero o restaurar src/ (--hard)

opciones transversales:
  --project <ruta>   Raíz del proyecto (por defecto: directorio actual)
  --json             Salida JSON estable; stdout contiene solo el envelope
  --dry-run          Plan completo sin cambios (mutaciones)
  --yes              Confirma acciones ya descritas por el plan (borrados, firma)
  --offline          status/diff sin Office (solo base y fuente)
  --verbose          Diagnóstico adicional en el log de archivo
  --no-color         Desactiva colores ANSI

códigos de salida (orden de evaluación):
  {EXIT_ORDER_TEXT}   (1 = fallback)
  0 éxito · 5 diferencias (diff) · 6 conflicto · 10 recuperación · 12 lock
  Detalle completo: docs/06-automatizacion-json.md

ayuda por comando:
  gvba <comando> --help     Qué hace, códigos de salida y ejemplos reales
  Manual de usuario:       docs/README.md
"""


# ---------------------------------------------------------------------------
# Nivel 2 — ayuda por comando
# ---------------------------------------------------------------------------

COMMAND_HELP: dict[str, CommandHelp] = {
    "create-project": CommandHelp(
        summary="Crear proyecto con la estructura estándar",
        description=(
            "Crea la estructura completa de un proyecto GVBA: carpetas de\n"
            "src/, backups, logs, scripts, .gvba/, README.md, .gitignore\n"
            "normativo y config.gvba.json. No requiere Office y no\n"
            "modifica ningún documento. Con --force solo completa elementos\n"
            "ausentes: nunca sobrescribe archivos existentes."
        ),
        exit_codes=(0, 1, 2, 3),
        examples=(
            'gvba create-project "C:\\Macros\\Reportes" --type excel',
            'gvba create-project ProyectoDemo --document "C:\\Doc\\Libro.xlsm"',
            'gvba create-project "C:\\Macros\\Reportes" --version 1.2.0 --force',
            'gvba create-project Demo --type word --json',
        ),
        see_also=(
            "docs/01-instalacion.md",
            "docs/02-inicio-rapido.md",
            "docs/05-configuracion.md",
        ),
    ),
    "set-document": CommandHelp(
        summary="Asociar o cambiar el único documento Office",
        description=(
            "Asocia o cambia el documento del proyecto. Valida\n"
            "existencia y coherencia de extensión, archiva el state.json\n"
            "anterior (state-invalidated-*.json) y exige un nuevo bootstrap.\n"
            "No ejecuta pull ni push. Si la ruta coincide con la actual es un\n"
            "no-op con exit 0. Lock ocupado -> 12; recuperación\n"
            "pendiente -> 10."
        ),
        exit_codes=(0, 1, 2, 3, 10, 11, 12),
        examples=(
            'gvba set-document "C:\\Documentos\\Reportes.xlsm" --project "C:\\Macros\\Reportes"',
            'gvba set-document ".\\Libro.xlsm" --type excel --dry-run',
        ),
        see_also=(
            "docs/02-inicio-rapido.md",
            "docs/05-configuracion.md",
        ),
    ),
    "validate": CommandHelp(
        summary="Validar estructura/configuración y operación",
        description=(
            "Sin --operational valida estructura, configuración, rutas,\n"
            "artefactos de src/ y el estado real de state.json, sin Office.\n"
            "Con --operational añade documento, Office, seguridad y acceso\n"
            "VBProject. Reporta TODOS los problemas y termina con el\n"
            "código de mayor precedencia; no modifica nada."
        ),
        exit_codes=(0, 1, 3, 4, 10, 11, 12),
        exit_note="4 requiere --operational; 12 procede del lock.",
        examples=(
            "gvba validate --project .",
            "gvba validate --operational --project .",
            "gvba validate --operational --json --project .",
        ),
        see_also=(
            "docs/05-configuracion.md",
            "docs/11-solucion-de-problemas.md",
        ),
    ),
    "status": CommandHelp(
        summary="Mostrar estados, conflictos y recuperación",
        description=(
            "Clasifica cada componente con la comparación de tres vías:\n"
            "conteos por estado, lista de bloqueantes, si push/pull\n"
            "son seguros, recuperación pendiente, componentes no\n"
            "administrados y referencias. Solo lectura: nunca modifica\n"
            "documento, src/ ni estado. Estricto en modo completo: sin\n"
            "Office/documento termina con 4, 7 u 8."
        ),
        exit_codes=(0, 1, 4, 6, 7, 8, 10, 11, 12),
        exit_note="Con --offline: 0, 1, 3, 11 (sin Office, vista incompleta).",
        examples=(
            "gvba status --project .",
            "gvba status --json --project .",
            "gvba status --offline            # sin Office: solo base y fuente",
        ),
        see_also=(
            "docs/03-conceptos.md",
            "docs/08-conflictos.md",
            "docs/06-automatizacion-json.md",
        ),
    ),
    "diff": CommandHelp(
        summary="Mostrar diferencias sin modificar",
        description=(
            "Diferencias unificadas entre base, fuente y Office sin\n"
            "modificar nada. Para binarios (.frx) informa solo\n"
            "tamaño y hash. 5 = diferencias sin conflicto; 6 = conflicto.\n"
            "--offline compara únicamente fuente contra base (cambios\n"
            "locales sin publicar)."
        ),
        exit_codes=(0, 1, 4, 5, 6, 7, 8, 10, 11, 12),
        exit_note="Con --offline: 0, 1, 3, 5, 11.",
        examples=(
            "gvba diff --project .",
            "gvba diff --json --project .",
            "gvba diff --offline",
        ),
        see_also=(
            "docs/08-conflictos.md",
            "docs/06-automatizacion-json.md",
        ),
    ),
    "push": CommandHelp(
        summary="src/ -> Office",
        description=(
            "Importa el código de src/ hacia el documento.\n"
            "Preflight completo (lock, recuperación, documento, VBProject,\n"
            "firma). Un conflicto bloquea la OPERACIÓN COMPLETA del\n"
            "proyecto: no hay cambios parciales. --dry-run produce el mismo\n"
            "plan que la ejecución real. Los borrados exigen la política\n"
            "sync.delete_missing_components y --yes."
        ),
        exit_codes=(0, 1, 2, 3, 4, 6, 7, 8, 9, 10, 11, 12),
        examples=(
            'gvba push --dry-run --project "C:\\Macros\\Reportes"',
            'gvba push --project "C:\\Macros\\Reportes"',
            "gvba push --yes --project .        # autoriza borrados del plan",
            "gvba push --allow-signature-loss --yes --project .",
        ),
        see_also=(
            "docs/04-comandos.md",
            "docs/08-conflictos.md",
            "docs/10-seguridad.md",
        ),
    ),
    "pull": CommandHelp(
        summary="Office -> src/",
        description=(
            "Exporta el código del documento hacia src/. Preflight\n"
            "completo, respaldo de los archivos afectados y commit mediante\n"
            "manifiesto por archivo (recuperable). Un conflicto bloquea la\n"
            "OPERACIÓN COMPLETA. El primer pull establece la base inicial\n"
            "(bootstrap)."
        ),
        exit_codes=(0, 1, 2, 3, 4, 6, 7, 8, 9, 10, 11, 12),
        examples=(
            'gvba pull --dry-run --project "C:\\Macros\\Reportes"',
            'gvba pull --project "C:\\Macros\\Reportes"',
            "gvba pull --yes --project .",
        ),
        see_also=(
            "docs/04-comandos.md",
            "docs/07-flujos-de-trabajo.md",
        ),
    ),
    "backup": CommandHelp(
        summary="Crear backup manual",
        description=(
            "Crea un respaldo coherente del documento y de todo src/ con\n"
            "manifiesto verificado por rehash. Operación a nivel de\n"
            "archivo: NO abre Office ni requiere acceso a VBProject. No\n"
            "cambia la base de sincronización. Copia bloqueada -> 7; fallo de\n"
            "E/S -> 9."
        ),
        exit_codes=(0, 1, 3, 4, 7, 9, 10, 12),
        examples=(
            "gvba backup --project .",
            "gvba backup --json --project .",
        ),
        see_also=("docs/09-respaldos-y-recuperacion.md",),
    ),
    "recover": CommandHelp(
        summary="Diagnosticar y resolver journals interrumpidos",
        description=(
            "Diagnostica operaciones interrumpidas comparando hashes\n"
            "registrados vs observados. Sin --resolve es solo\n"
            "diagnóstico, siempre seguro, y termina con 0 aunque haya\n"
            "pendientes. Con --resolve marca el journal como terminal SOLO\n"
            "si la clasificación es unívoca y coincide con el destino. No\n"
            "resuelve conflictos de sincronización."
        ),
        exit_codes=(0, 1, 2, 3, 6, 11, 12),
        examples=(
            "gvba recover --project .                      # diagnosticar",
            "gvba recover --resolve completed --yes --project .",
            "gvba recover --resolve rolled-back --yes --project .",
            "gvba recover --json --project .",
        ),
        see_also=(
            "docs/09-respaldos-y-recuperacion.md",
            "docs/recovery.md",
        ),
    ),
    "commit": CommandHelp(
        summary="Snapshot del src/ actual (commit tipo git)",
        description=(
            "Crea un snapshot inmutable de src/ + state.json de referencia\n"
            "y avanza el puntero de la rama actual. Es\n"
            "content-addressed: el commit_id se deriva del contenido y se\n"
            "verifica al leer. No toca Office ni el documento. Árbol\n"
            "idéntico al tip → no-op con W_NOTHING_TO_COMMIT."
        ),
        exit_codes=(0, 1, 2, 3, 10, 11, 12),
        examples=(
            'gvba commit -m "validación del módulo General"',
            'gvba commit -m "wip" --project "C:\\Macros\\Reportes"',
            "gvba commit -m \"estado inicial\" --json",
        ),
        see_also=(
            "docs/12-versionado.md",
            "docs/07-flujos-de-trabajo.md",
        ),
    ),
    "log": CommandHelp(
        summary="Historial de commits",
        description=(
            "Lista el historial desde HEAD (o --branch) siguiendo la cadena\n"
            "de padres, con tags asociados y contexto de sincronización.\n"
            "Máximo O(limit): no escanea directorios."
        ),
        exit_codes=(0, 1, 2, 3),
        examples=(
            "gvba log",
            "gvba log --limit 10",
            "gvba log --branch fix-1 --json",
        ),
        see_also=("docs/12-versionado.md",),
    ),
    "branch": CommandHelp(
        summary="Ramas: listar/crear/cambiar/borrar",
        description=(
            "Sin argumentos lista las ramas (marca la actual). --create\n"
            "crea desde HEAD sin cambiar; <nombre> cambia de rama y\n"
            "reescribe src/ (con backup y journal); --delete borra solo\n"
            "ramas totalmente fusionadas. Un árbol con cambios sin commit\n"
            "bloquea el cambio (E_DIRTY_TREE → haga commit primero).\n"
            "Las ramas versionan solo src/: Office no cambia."
        ),
        exit_codes=(0, 1, 2, 3, 6, 9, 10, 11, 12),
        exit_note="6 incluye árbol sucio, rama inexistente/no fusionada o actual.",
        examples=(
            "gvba branch                              # listar",
            "gvba branch --create hotfix",
            "gvba branch hotfix                       # cambiar de rama",
            "gvba branch --delete hotfix",
        ),
        see_also=(
            "docs/12-versionado.md",
            "docs/07-flujos-de-trabajo.md",
        ),
    ),
    "tag": CommandHelp(
        summary="Etiquetas SemVer sobre commits",
        description=(
            "Crea etiquetas SemVer (prefijo 'v' opcional, misma regla\n"
            "que project.version) sobre HEAD o --commit. Los tags son\n"
            "inmutables: no se sobrescriben (sin --force). Listar sin\n"
            "argumentos; --delete retira solo la etiqueta (el commit\n"
            "permanece). project.version no se modifica."
        ),
        exit_codes=(0, 1, 2, 3, 6, 10, 11, 12),
        examples=(
            "gvba tag                                   # listar",
            "gvba tag v1.1.0 -m \"release versionado\"",
            "gvba tag v1.2.0 --commit abc1234",
            "gvba tag --delete v1.1.0",
        ),
        see_also=("docs/12-versionado.md",),
    ),
    "reset": CommandHelp(
        summary="Mover puntero / restaurar src/",
        description=(
            "Sin --hard solo mueve el puntero de la rama actual (una\n"
            "escritura atómica, src intacto). Con --hard restaura src/\n"
            "desde el commit/rama/tag destino con backup, journal y\n"
            "verificación. Exige árbol limpio (si no,\n"
            "E_DIRTY_TREE) y --yes en modo no interactivo."
        ),
        exit_codes=(0, 1, 2, 3, 6, 9, 10, 11, 12),
        exit_note="6 incluye árbol sucio, destino inexistente o falta de --yes.",
        examples=(
            "gvba reset main                           # solo puntero",
            "gvba reset v1.1.0 --hard --yes            # restaurar src/",
            "gvba reset abc1234 --hard --json",
        ),
        see_also=(
            "docs/12-versionado.md",
            "docs/09-respaldos-y-recuperacion.md",
        ),
    ),
}


# ---------------------------------------------------------------------------
# Nivel 3 — hints contextuales de error
# ---------------------------------------------------------------------------

#: Mapa fino por código de error.
_ERROR_HINTS: dict[str, str] = {
    # Conflictos y bloqueos
    "E_BLOCKED_PLAN": "Resuelva los bloqueantes: docs/08-conflictos.md",
    "E_CONFLICT": "Resuelva los bloqueantes: docs/08-conflictos.md",
    "E_SIGNATURE_DETECTED": (
        "Documento firmado: docs/10-seguridad.md §4 "
        "(--allow-signature-loss con respaldo y --yes)"
    ),
    "E_DELETE_NOT_AUTHORIZED": (
        "Los borrados exigen --yes tras revisar --dry-run: docs/08-conflictos.md §4"
    ),
    "E_EXTERNAL_CHANGE": (
        "El documento/fuente cambió durante la operación; no se tocó nada: "
        "docs/11-solucion-de-problemas.md §3"
    ),
    # Recuperación y estado
    "E_RECOVERY_PENDING": (
        "Ejecute `gvba recover`: docs/09-respaldos-y-recuperacion.md"
    ),
    "E_JOURNAL_INCOMPLETE": (
        "Ejecute `gvba recover`: docs/09-respaldos-y-recuperacion.md"
    ),
    "E_AMBIGUOUS_RECOVERY": (
        "Resultado ambiguo: procedimiento manual en docs/recovery.md"
    ),
    "E_STATE_CORRUPT": (
        "Estado interno ilegible; copia archivada: docs/09-respaldos-y-recuperacion.md §5"
    ),
    "E_STATE_VERSION_MISMATCH": (
        "Versión de estado incompatible: docs/09-respaldos-y-recuperacion.md §5"
    ),
    "E_STATE_CONFIG_MISMATCH": (
        "Cambió un campo identitario de la configuración: docs/05-configuracion.md §7"
    ),
    # Configuración
    "E_CONFIG_MISSING": (
        "Falta config.gvba.json: docs/05-configuracion.md · gvba create-project lo crea"
    ),
    "E_CONFIG_INVALID": (
        "Detalle por campo: docs/05-configuracion.md §6 · `gvba validate` lista todos"
    ),
    "E_PATH_ESCAPE": "Rutas internas fuera de la raíz: docs/05-configuracion.md §3",
    "E_EXTENSION_MISMATCH": (
        "Extensión incoherente: docs/05-configuracion.md §3 (.xlsm/.xlsb/.xlam/.docm/.dotm)"
    ),
    "E_SEMVER_INVALID": "Versión SemVer inválida: docs/05-configuracion.md §2",
    "E_SCHEMA_VERSION_MISMATCH": (
        "schema_version incompatible: docs/05-configuracion.md §6"
    ),
    "E_ENV_UNDEFINED": (
        "Variable ${VAR} sin resolver: docs/05-configuracion.md §4"
    ),
    # Precondiciones operacionales
    "E_DOCUMENT_MISSING": (
        "Asocie el documento con `gvba set-document`: docs/02-inicio-rapido.md (Paso 2)"
    ),
    "E_OFFICE_NOT_AVAILABLE": (
        "Office o pywin32 no disponibles: docs/01-instalacion.md"
    ),
    "E_DOCUMENT_LOCKED": (
        "Cierre el documento en Office: docs/11-solucion-de-problemas.md §2"
    ),
    "E_DOCUMENT_READONLY": (
        "Atributo de solo lectura: docs/11-solucion-de-problemas.md §2"
    ),
    "E_VBA_ACCESS_DENIED": (
        "Habilite el acceso al modelo VBA: docs/10-seguridad.md §2"
    ),
    "E_PROJECT_PROTECTED": (
        "Proyecto VBA protegido (sin contraseñas): docs/10-seguridad.md §5"
    ),
    # Concurrencia y fallos
    "E_LOCKED": "Operación concurrente: docs/11-solucion-de-problemas.md §7",
    "E_BACKUP_FAILED": (
        "Fallo de respaldo antes del commit (nada se perdió): "
        "docs/11-solucion-de-problemas.md §8"
    ),
    "E_STAGING_FAILED": (
        "Fallo de staging antes del commit: docs/11-solucion-de-problemas.md §8"
    ),
    "E_VERIFICATION_FAILED": (
        "Verificación fallida (nada se perdió): docs/11-solucion-de-problemas.md §8"
    ),
    # Artefactos e identidad
    "E_IDENTITY_ERROR": "Identidad ambigua: docs/08-conflictos.md §5.1",
    "E_INVALID_ARTIFACT": "Artefacto inválido: docs/08-conflictos.md §5.2",
    "E_UNSUPPORTED": "Tipo no soportado y rastreado: docs/08-conflictos.md §2",
    "E_USAGE": "Uso y ejemplos: gvba <comando> --help",
    "E_INTERNAL": "Reintente con --verbose y adjunte el log de logs/: docs/11-solucion-de-problemas.md",
    # --- Versionado v1.1 (docs/12-versionado.md) ---
    "E_DIRTY_TREE": (
        "Cambios sin commit en src/: haga `gvba commit -m \"...\"` primero: "
        "docs/12-versionado.md §4"
    ),
    "E_INDEX_CORRUPT": (
        "Índice de refs archivado y retirado: docs/12-versionado.md §7"
    ),
    "E_COMMIT_CORRUPT": "Commit con integridad rota: docs/12-versionado.md §7",
    "E_BRANCH_NOT_MERGED": (
        "Rama no fusionada (sin --force): docs/12-versionado.md §5"
    ),
    "E_BRANCH_IS_HEAD": (
        "No se borra la rama actual; cambie primero: docs/12-versionado.md §5"
    ),
    "E_BRANCH_EXISTS": "La rama ya existe: docs/12-versionado.md §5",
    "E_TAG_EXISTS": "Los tags son inmutables: docs/12-versionado.md §6",
    "E_TAG_NOT_FOUND": "Tag inexistente: docs/12-versionado.md §6",
    "E_BRANCH_NOT_FOUND": "Rama inexistente: docs/12-versionado.md §5",
    "E_COMMIT_NOT_FOUND": (
        "Commit inexistente o prefijo inválido: docs/12-versionado.md §7"
    ),
    "E_INVALID_REF_NAME": "Nombre de rama/tag inválido: docs/12-versionado.md §2",
    "E_NO_COMMITS": (
        "Aún no hay commits: ejecute `gvba commit -m \"...\"`: "
        "docs/12-versionado.md §3"
    ),
}

#: Fallback por código de salida cuando el error no está en el mapa fino.
_EXIT_HINTS: dict[int, str] = {
    2: "Uso y ejemplos: gvba <comando> --help",
    3: "Configuración: docs/05-configuracion.md §6 · `gvba validate` lista los problemas",
    4: "Precondición operacional: docs/11-solucion-de-problemas.md §1",
    6: "Conflicto o plan bloqueado: docs/08-conflictos.md",
    7: "Documento abierto/bloqueado: docs/11-solucion-de-problemas.md §2",
    8: "Acceso al modelo VBA: docs/10-seguridad.md §2",
    9: "Fallo pre-commit (nada se perdió): docs/11-solucion-de-problemas.md §8",
    10: "Recuperación pendiente: docs/09-respaldos-y-recuperacion.md",
    11: "Estado/esquema incompatible: docs/09-respaldos-y-recuperacion.md §5",
    12: "Lock activo: docs/11-solucion-de-problemas.md §7",
    1: "Error interno: ejecute con --verbose y revise logs/",
}


def hint_for(error_code: str | None, exit_code: int) -> str | None:
    """Sugerencia contextual para un fallo (nivel 3); ``None`` si no aplica."""
    if error_code:
        hint = _ERROR_HINTS.get(error_code)
        if hint:
            return hint
    return _EXIT_HINTS.get(exit_code)
