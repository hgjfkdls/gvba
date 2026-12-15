# 04. Comandos

Referencia completa de los 14 comandos de GVBA y sus opciones.

```text
gvba create-project | set-document | validate | status | diff |
                    push | pull | backup | recover |
                    commit | log | branch | tag | reset
```

## Opciones transversales

Disponibles en todos los comandos:

| Opción | Comportamiento |
|---|---|
| `--project <ruta>` | Selecciona la raíz del proyecto. Si se omite, usa el directorio actual (que debe contener `config.gvba.json`; GVBA **no** busca hacia arriba). |
| `--json` | Salida JSON estable en `stdout`; sin prompts. Ver [06. Automatización con JSON](06-automatizacion-json.md). |
| `--verbose` | Diagnóstico adicional en el log de archivo; nunca incluye secretos ni valores de `.env`. |
| `--dry-run` | Solo mutaciones: plan completo sin cambios, sin respaldo, sin estado y sin `operation_id` durable. Adquiere locks como una mutación real. |
| `--yes` | Confirma decisiones ya descritas por el plan (borrados, firma). **No** fuerza conflictos ni omite validaciones. |
| `--offline` | Solo `status` y `diff`: compara base y fuente sin tocar Office; marca `mode: offline` y `complete: false`. |
| `--no-color` | Desactiva colores ANSI. |
| `--help` | Ayuda del comando (o global con `gvba --help`). |
| `--version` | Versión de la herramienta (`gvba --version`). |

> No existe `--force` para saltar conflictos. `--force` solo existe en
> `create-project` y significa "completar elementos ausentes".

---

## `gvba create-project <ruta>`

Crea un proyecto con la estructura estándar. **No requiere Office.**

```text
gvba create-project <ruta> [--type excel|word] [--document <ruta>]
                          [--version <semver>] [--description <texto>]
                          [--force] [--json]
```

| Opción | Detalle |
|---|---|
| `<ruta>` | Nombre simple (se crea bajo el directorio actual), ruta relativa o absoluta. El nombre del proyecto es el último segmento. |
| `--type` | `excel` (predeterminado) o `word`. |
| `--document` | Registra el vínculo del documento; **no** lo modifica ni lo importa. La extensión debe ser coherente con `--type`. |
| `--version` | Versión SemVer del proyecto (predeterminado `0.0.1`). No cambia por sincronización. |
| `--description` | Texto libre en la configuración. |
| `--force` | Si la carpeta existe y no está vacía, completa **solo** los elementos ausentes; nunca sobrescribe archivos existentes. |

Crea: `src/{modules,classes,forms,documents}`, `backups/{versions,operations}`,
`logs/`, `scripts/`, `.gvba/{operations,staging,locks}`, `README.md`, `.env`,
`.gitignore` (contenido normativo) y `config.gvba.json`.

**Códigos:** `0, 1, 2, 3`.

```powershell
gvba create-project "C:\Macros\Reportes" --type excel --version 1.2.0
```

---

## `gvba set-document <ruta-documento>`

Asocia o cambia el único documento del proyecto. **No sincroniza.**

```powershell
gvba set-document <ruta-documento> [--type excel|word] [--project <ruta>] [--dry-run]
```

- Valida existencia y coherencia de extensión con la aplicación.
- Si la ruta coincide con la actual (normalizada, insensible a mayúsculas):
  **no-op** con exit `0` y no archiva nada.
- Archiva el `state.json` anterior como
  `.gvba/operations/state-invalidated-<timestamp>_<uuid>.json` con razón
  `document_changed`: el estado viejo **no** se reutiliza contra el documento
  nuevo; se requiere un nuevo bootstrap.
- Adquiere el lock del proyecto: lock ocupado → `12`; recuperación pendiente
  → `10`.
- No ejecuta `pull` ni `push` automáticamente.

**Códigos:** `0, 1, 2, 3, 10, 11, 12`.

```powershell
gvba set-document "C:\Documentos\Reportes.xlsm" --type excel --project "C:\Macros\Reportes"
```

---

## `gvba validate`

Valida estructura, configuración y (opcionalmente) precondiciones operacionales.

```powershell
gvba validate [--operational] [--project <ruta>] [--json]
```

- **Sin `--operational`** (estructural, sin Office): JSON válido y esquema
  `1.0`, campos y tipos, SemVer, enums, rutas internas coherentes, estructura
  obligatoria presente, estado real de `state.json` (`ok|missing|corrupt|stale`)
  y artefactos de `src/` inválidos/duplicados.
- **Con `--operational`**: añade documento resuelto y accesible, coherencia
  aplicación/extensión, Office instalado y automatizable, acceso a VBProject,
  documento no abierto/bloqueado/solo lectura, proyecto no protegido, sin otra
  operación activa (lock) y sin recuperación pendiente.

Reporta **todos** los problemas y termina con el código de mayor precedencia.

**Códigos:** `0, 1, 3, 4 (con --operational), 10, 11` (+ `12` por lock).

```powershell
gvba validate --operational --project "C:\Macros\Reportes"
```

---

## `gvba status`

Muestra la clasificación completa del proyecto. **Solo lectura.**

```powershell
gvba status [--project <ruta>] [--json] [--verbose] [--offline]
```

Salida: proyecto y documento, validez, estado de `state.json`, última
sincronización, conteo por estado, lista de bloqueantes, si `push`/`pull` son
seguros, recuperación pendiente, componentes no administrados y referencias
rotas.

- **Completo (predeterminado):** incluye Office. Estricto: si Office o el
  documento no están disponibles termina con `4`, `7` u `8` sin degradar en
  silencio.
- **`--offline`:** omite Office (solo B y S), `mode: offline`,
  `complete: false`, `safe_operations: {"push": false, "pull": false}` y aviso
  `W_OFFLINE_INCOMPLETE`. Termina con `0` porque el análisis solicitado se
  completó (o `3`/`11` si hay problemas de configuración/estado).

**Códigos (completo):** `0, 1, 4, 6, 7, 8, 10, 11, 12`.
**Códigos (`--offline`):** `0, 1, 3, 11`.

```powershell
gvba status --project "C:\Macros\Reportes"
gvba status --offline --json     # sin Office, para diagnóstico rápido
```

---

## `gvba diff`

Muestra las diferencias sin modificar nada. **Solo lectura.**

```powershell
gvba diff [--project <ruta>] [--json] [--offline]
```

- Diff unificado de texto para componentes textuales.
- Para binarios (`.frx`) solo informa tamaño y hash — nunca vuelca binario a
  consola.
- Identifica base, fuente y Office (`base_hash`, `source_hash`,
  `office_hash`) para que el consumidor entienda la divergencia.
- `--offline` compara únicamente fuente contra base (cambios locales sin
  publicar) y marca `mode: offline` / `complete: false`.

**Códigos (completo):** `0, 1, 4, 5 (si hay diferencias sin conflicto), 6, 7, 8, 10, 11, 12`.
**Códigos (`--offline`):** `0, 1, 3, 5, 11`.

```powershell
gvba diff --project "C:\Macros\Reportes"
```

---

## `gvba push` y `gvba pull`

Las transacciones de sincronización.

```powershell
gvba push [--project <ruta>] [--dry-run] [--yes] [--allow-signature-loss]
gvba pull [--project <ruta>] [--dry-run] [--yes]
```

| Comando | Dirección |
|---|---|
| `push` | `src/` → Office |
| `pull` | Office → `src/` |

Comportamiento:

- Ejecutan preflight completo (locks, recuperación, documento, VBProject,
  firma en `push`).
- Un bloqueo **aborta el proyecto completo**: no hay cambios parciales.
- `--dry-run` produce el mismo plan que la ejecución inmediata y espeja los
  códigos de salida del run real pre-commit (plan bloqueado → `6`;
  recuperación pendiente → `10`).
- `--yes` solo responde afirmativamente a acciones autorizables (borrados,
  firma); no fuerza conflictos.
- Con `sync.delete_missing_components: true` los borrados exigen confirmación
  explícita (`--yes` en no interactivo); sin la política, una ausencia nunca
  se propaga.
- `--allow-signature-loss` (solo `push`) autoriza empujar sobre un documento
  firmado; exige respaldo y confirmación (`--yes` en no interactivo).

**Códigos:** `0, 1, 2, 3, 4, 6, 7, 8, 9, 10, 11, 12`.

```powershell
gvba push --dry-run --project "C:\Macros\Reportes"
gvba push --project "C:\Macros\Reportes"
```

---

## `gvba backup`

Crea un backup manual coherente del documento y de todo `src/`, con manifiesto
verificado. **No requiere Office** (operación a nivel de archivo).

```powershell
gvba backup [--project <ruta>] [--json]
```

- Estructura: `backups/operations/<timestamp>_<id>/` con `manifest.json`,
  `document/` y `source/`.
- No cambia la base de sincronización ni versiones funcionales.
- Copia bloqueada por el sistema de archivos → `7`; fallo de E/S → `9`.
- Lock del proyecto fail-fast → `12`; recuperación pendiente → `10`.

**Códigos:** `0, 1, 3, 4, 7, 9` (y `10`, `12` por ser mutación).

```powershell
gvba backup --project "C:\Macros\Reportes"
```

---

## `gvba recover`

Diagnostica y resuelve journals de operaciones interrumpidas. **No resuelve
conflictos de sincronización** ni modifica el documento o `src/` salvo la
finalización del journal.

```powershell
gvba recover [--project <ruta>] [--json]
gvba recover --resolve completed|rolled-back [--project <ruta>] [--yes] [--json]
```

- **Sin `--resolve`:** solo diagnóstico, siempre seguro; reproduce la
  clasificación (`none`, `aborted`, `completed`, `rolled_back`, `ambiguous`),
  los hashes registrados vs observados y el paso siguiente. Termina con `0`
  aunque haya recuperación pendiente (el diagnóstico es el resultado).
- **Con `--resolve`:** marca el journal como terminal **solo** si la
  clasificación es unívoca y coincide con el destino indicado. Exige `--yes`
  en modo no interactivo. Si es ambigua → `6` con remisión a
  [`docs/recovery.md`](recovery.md).
- Adquiere el lock del proyecto: ocupado → `12`.

**Códigos:** `0, 1, 2, 3, 6, 11, 12`.

```powershell
gvba recover --project "C:\Macros\Reportes"                       # diagnosticar
gvba recover --resolve rolled-back --yes --project "C:\Macros\Reportes"
```

---

## `gvba commit -m <mensaje>` (v1.1)

Snapshot inmutable de `src/` (commit tipo git). **No requiere Office.**

```powershell
gvba commit -m <mensaje> [--project <ruta>] [--json]
```

- Copia **todo** `src/` + `state.json` como referencia (nunca se restaura).
- `commit_id` content-addressed: se deriva del contenido y se verifica al
  leer; avanza el puntero de la rama actual.
- Árbol idéntico al tip → no-op exit `0` con `W_NOTHING_TO_COMMIT`.
- Lock ocupado → `12`; recuperación pendiente → `10`; esquema/índice
  incompatible → `11`.

**Códigos:** `0, 1, 2, 3, 10, 11, 12`.

```powershell
gvba commit -m "validación del módulo General"
gvba commit -m "wip" --json
```

---

## `gvba log` (v1.1)

Historial de commits desde HEAD (o `--branch`). **Solo lectura.**

```powershell
gvba log [--limit <1-1000>] [--branch <nombre>] [--project <ruta>] [--json]
```

- Recorre la cadena de padres (predeterminado `--limit 50`); muestra tags
  asociados y contexto de sincronización de cada commit.
- Sin commits → exit `0` con `items: []` y aviso `W_NO_COMMITS`.

**Códigos:** `0, 1, 2, 3`.

---

## `gvba branch` (v1.1)

Gestión de ramas sobre `src/`. **No modifica Office.**

```powershell
gvba branch                                   # listar (marca la actual)
gvba branch --create <nombre>                 # crear desde HEAD (no cambia)
gvba branch <nombre>                          # cambiar de rama
gvba branch --delete <nombre>                 # borrar si está fusionada
```

- **Árbol sucio bloquea el cambio** (`E_DIRTY_TREE`, exit `6`): haz `commit`
  primero; nunca se descarta trabajo.
- Cambiar reescribe `src/` con backup + journal + manifiesto + verificación;
  el resumen incluye `restored_files`, `backup_id` y `sync_pending`.
- `--delete`: no la actual (`6`), debe existir (`6`) y estar **totalmente
  fusionada** (`6`); sin `--force` y los commits se conservan.
- Las ramas versionan solo `src/`; el documento y la base común no cambian.

**Códigos:** `0, 1, 2, 3, 6, 9, 10, 11, 12`.

---

## `gvba tag` (v1.1)

Etiquetas SemVer inmutables sobre commits. **No requiere Office.**

```powershell
gvba tag                                        # listar
gvba tag <semver> [-m <msg>] [--commit <ref>]    # crear (HEAD por defecto)
gvba tag --delete <semver>                       # borrar etiqueta
```

- SemVer con `v` opcional (`v1.2.0`); inválido → `2`.
- Duplicado → `6` (inmutable, sin `--force`); HEAD sin commits → `6`.
- `--delete` borra **solo la etiqueta** (sin `--yes`: no se pierde código).
- `project.version` **no** se modifica al etiquetar.

**Códigos:** `0, 1, 2, 3, 6, 10, 11, 12`.

---

## `gvba reset <destino>` (v1.1)

Mueve el puntero de la rama actual o restaura `src/`.

```powershell
gvba reset <destino> [--hard] [--yes] [--project <ruta>] [--json]
```

- `<destino>`: rama, tag o prefijo de commit (ambiguo → `2`; inexistente → `6`).
- **Sin `--hard`:** solo puntero (escritura atómica; `src/` intacto).
- **Con `--hard`:** exige árbol limpio (`E_DIRTY_TREE`) y `--yes` en modo no
  interactivo (`E_DELETE_NOT_AUTHORIZED`); restaura con backup + journal +
  verificación igual que cambiar de rama.

**Códigos:** `0, 1, 2, 3, 6, 9, 10, 11, 12`.

---

## Tabla resumen de códigos por comando

| Comando | Códigos posibles |
|---|---|
| `create-project` | 0, 1, 2, 3 |
| `set-document` | 0, 1, 2, 3, 10, 11, 12 |
| `validate` | 0, 1, 3, 4 (operacional), 10, 11 (+12 lock) |
| `status` / `diff` (completo) | 0, 1, 4, 5 (solo `diff`), 6, 7, 8, 10, 11, 12 |
| `status` / `diff --offline` | 0, 1, 3, 5 (solo `diff`), 11 |
| `push` / `pull` | 0, 1, 2, 3, 4, 6, 7, 8, 9, 10, 11, 12 |
| `backup` | 0, 1, 3, 4, 7, 9 (+10, 12) |
| `recover` | 0, 1, 2, 3, 6, 11, 12 |
| `commit` (v1.1) | 0, 1, 2, 3, 10, 11, 12 |
| `log` (v1.1) | 0, 1, 2, 3 |
| `branch` (v1.1) | 0, 1, 2, 3, 6, 9, 10, 11, 12 |
| `tag` (v1.1) | 0, 1, 2, 3, 6, 10, 11, 12 |
| `reset` (v1.1) | 0, 1, 2, 3, 6, 9, 10, 11, 12 |

Orden de evaluación normativo: `2 → 12 → 10 → 3 → 11 → 4 → 7 → 8 → 9 → 6 → 5 → 0`
(con `1` como fallback). Detalle y desambiguaciones en
[06. Automatización con JSON](06-automatizacion-json.md).
