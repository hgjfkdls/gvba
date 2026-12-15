# 06. Automatización con JSON

Contrato para agentes, scripts y CI. Si automatizas GVBA, esta página es
toda tu especificación: **decide por `exit_code` y `safe_operations`, nunca
analizando texto humano.**

## 1. Envelope JSON

Con `--json`, `stdout` contiene **exclusivamente** un documento JSON válido
codificado en UTF-8. `stderr` se reserva para fallos que impidan construir el
envelope.

> **Windows PowerShell 5.1:** si pipeas o rediriges la salida, define
> `[Console]::OutputEncoding = [System.Text.Encoding]::UTF8` antes (o usa
> `chcp 65001`) para que los acentos se decodifiquen bien. PowerShell 7+ y
> consumidores directos (Python, agentes) no lo necesitan.

```json
{
  "schema_version": "1.0",
  "command": "status",
  "success": true,
  "exit_code": 6,
  "mode": "full",
  "complete": true,
  "operation_id": null,
  "bootstrap": false,
  "project": {
    "name": "Proyecto1",
    "root": "C:\\Macros\\Proyecto1",
    "document": "C:\\Documentos\\Reportes.xlsm"
  },
  "safe_operations": { "push": false, "pull": true },
  "summary": { "state_counts": { "CLEAN": 4, "BOTH_MODIFIED_CONFLICT": 1 } },
  "items": [],
  "warnings": [
    { "code": "W_BROKEN_REFERENCE", "message": "Referencia rota: Microsoft Office 16.0 Object Library" }
  ],
  "errors": [
    { "code": "E_CONFLICT", "message": "Cambio divergente en ambos extremos",
      "component_id": "excel|standard_module||modGeneral" }
  ]
}
```

### Campos

| Campo | Tipo | Significado |
|---|---|---|
| `schema_version` | string | Versión del contrato. Añadir campos es compatible; eliminarlos/renombrarlos incrementa la versión mayor. |
| `command` | string | Comando ejecutado. |
| `success` | bool | En comandos de análisis (`status`, `diff`, `validate`): el análisis se ejecutó (los hallazgos van en `warnings`/`errors` con `success: true` y su `exit_code`). En mutaciones (`push`, `pull`, `backup`, `set-document`, `create-project`, `recover --resolve`): el propósito se logró; un plan bloqueado produce `success: false`, `exit_code: 6` y el plan completo en `items`. |
| `exit_code` | int | Código de salida (idéntico al del proceso). |
| `mode` | enum | `full` \| `offline` \| `dry_run`. |
| `complete` | bool | `false` cuando la vista no cubre ambos extremos. **NO asumas operaciones seguras si `complete` es `false`.** |
| `operation_id` | string\|null | UUID de la operación durable; `null` en lecturas y `--dry-run`. |
| `bootstrap` | bool | `true` cuando corre sin base previa. |
| `project` | object | `name`, `root` y `document` (puede ser `null`). |
| `safe_operations` | object\|null | `{"push": bool, "pull": bool}` — solo en `status`/`diff`. |
| `summary` | object | Resumen por comando (ver §4). |
| `items` | array | Detalle por componente/entrada (ver §4). |
| `warnings[]` | array | `{code, message, component_id?}`. |
| `errors[]` | array | `{code, message, component_id?, path?}`. |

Idioma: claves JSON, enums, `code` y `exit_code` en **inglés**; la salida
humana y `--help` en español.

## 2. Códigos de salida

| Código | Significado |
|---:|---|
| `0` | Éxito; incluye no-op seguro |
| `1` | Error inesperado interno |
| `2` | Uso inválido de CLI |
| `3` | Configuración/estructura inválida |
| `4` | Precondición operacional no cumplida |
| `5` | Diferencias encontradas por `diff` sin conflicto |
| `6` | Conflicto o estado bloqueante |
| `7` | Documento bloqueado, abierto o de solo lectura |
| `8` | Acceso a VBA denegado o proyecto protegido |
| `9` | Fallo de backup/staging/verificación antes de commit |
| `10` | Recuperación requerida o resultado de commit incierto |
| `11` | Esquema/versión incompatible |
| `12` | Operación concurrente/lock activo |

**Orden de evaluación normativo** (se emite el primero que aplique):

```text
2 → 12 → 10 → 3 → 11 → 4 → 7 → 8 → 9 → 6 → 5 → 0      (1 = fallback)
```

Desambiguaciones útiles:

- `5` vs `6`: en `diff`, `5` significa "hay diferencias" y `6` "hay
  conflicto"; ambos distinguen "hallazgo" de "fallo".
- `7` vs `8`: se evalúa primero la accesibilidad del archivo; si concurren,
  prevalece `7`.
- `12` y `10` bloquean cualquier mutación (incluido `--dry-run`) en fases
  tempranas y prevalecen sobre todo salvo `1` y `2`. Los comandos de lectura
  completan su diagnóstico antes de emitirlos (`status`/`validate` imprimen la
  sección `recovery` y luego terminan con `10`).
- `recover` sin `--resolve` es la excepción: termina con `0` aunque haya
  recuperación pendiente, porque el diagnóstico es el resultado.
- Un `--dry-run` espeja los códigos del run real pre-commit.

### Códigos posibles por comando

| Comando | Códigos |
|---|---|
| `create-project` | 0, 1, 2, 3 |
| `set-document` | 0, 1, 2, 3, 10, 11, 12 |
| `validate` | 0, 1, 3, 4 (con `--operational`), 10, 11 (+12 lock) |
| `status` / `diff` (full) | 0, 1, 4, 5 (solo `diff`), 6, 7, 8, 10, 11, 12 |
| `status` / `diff --offline` | 0, 1, 3, 5 (solo `diff`), 11 |
| `push` / `pull` | 0, 1, 2, 3, 4, 6, 7, 8, 9, 10, 11, 12 |
| `backup` | 0, 1, 3, 4, 7, 9 (+10, 12) |
| `recover` | 0, 1, 2, 3, 6, 11, 12 |
| `commit` (v1.1) | 0, 1, 2, 3, 10, 11, 12 |
| `log` (v1.1) | 0, 1, 2, 3 |
| `branch` (v1.1) | 0, 1, 2, 3, 6, 9, 10, 11, 12 |
| `tag` (v1.1) | 0, 1, 2, 3, 6, 10, 11, 12 |
| `reset` (v1.1) | 0, 1, 2, 3, 6, 9, 10, 11, 12 |

## 3. Contrato `summary` / `items` por comando

| Comando | `summary` | `items[]` |
|---|---|---|
| `status` | `state_counts`, `blocking_count`, `last_sync`, `recovery`, `references_broken`, `unmanaged_count`, `valid`, `state_status`, `structural_issues` | `{component_id, kind, state, managed, in_base, in_source, in_office, blocking_reason?}` |
| `diff` | `changed`, `added`, `deleted`, `conflicted`, `binary`, `recovery` | `{component_id, state, change_type, base_hash, source_hash, office_hash, diff?, binary?: {size, sha256}}` |
| `push` / `pull` | `actions_total`, `by_action`, `requires_confirmation`, `blocking`, `noop`, `unmanaged`, `phase`, `backup_id?` | `{component_id, state, action, risk, requires_confirmation?, blocking_reason?}` |
| `validate` | `errors_count`, `warnings_count`, `operational`, `recovery` | `{code, severity, message, path?}` |
| `backup` | `backup_id`, `path`, `entries`, `bytes` | `{path, role, sha256}` |
| `recover` | `classification`, `phase`, `operation_id`, `command`, `resolved`, `message` | `{component_id, registered, observed, next_step}` |
| `create-project` / `set-document` | `project`, `created_elements` / `document`, `archived_state`, `noop` | — |
| `commit` (v1.1) | `commit_id, branch, parent, message, files, bytes, tree_hash, sync_counts, noop` | `{path, sha256, size}` |
| `log` (v1.1) | `total, branch, head, limit` | `{commit_id, parent, created_at_utc, message, files, total_bytes, tags, sync_counts}` |
| `branch` (v1.1) | `action: list\|create\|switch\|delete, head, restored_files?, backup_id?, sync_pending?` | `{name, head, current, created_at_utc}` |
| `tag` (v1.1) | `action: list\|create\|delete, total, name?, commit?` | `{name, commit, message, created_at_utc}` |
| `reset` (v1.1) | `mode: pointer\|hard, target, target_kind, branch, restored_files?, backup_id?, sync_pending?` | `{path, sha256, size}` (solo `--hard`) |

`push`/`pull` con `--dry-run` usan el mismo contrato, con `mode: "dry_run"` y
sin `operation_id` durable.

## 4. Códigos finos `W_*` / `E_*`

Son el contrato fino: enums estables en inglés dentro de `schema_version` 1.0.
Añadir códigos es compatible; eliminarlos o renombrarlos no.

### Advertencias

| Código | Significado |
|---|---|
| `W_BOM_STRIPPED` | Se detectó BOM UTF-8; se eliminará en la siguiente escritura |
| `W_NAME_MISMATCH` | El nombre del archivo no coincide con `VB_Name`; el siguiente `pull` lo reescribirá |
| `W_OFFLINE_INCOMPLETE` | Vista offline incompleta (solo B y S) |
| `W_BROKEN_REFERENCE` | Referencia VBA rota (solo diagnóstico, nunca se modifica) |
| `W_UNMANAGED_COMPONENT` | Componente fuera de alcance en Office; nunca se modifica |
| `W_STATE_MISSING` | `state.json` ausente: flujo de bootstrap |
| `W_STATE_ARCHIVED` | El estado anterior fue archivado (p. ej. `set-document`) |
| `W_LOCK_STALE_RECLAIMED` | Lock stale reclamado (PID inexistente y journal terminal) |
| `W_DELETE_POLICY_DISABLED` | Borrado no propagado: la política está desactivada |
| `W_NON_IDENTITY_CHANGE` | `set-document` detectó la misma ruta (no-op) |
| `W_DOCUMENT_CHANGED` / `W_NO_DOCUMENT` | Advertencias de documento |
| `W_ADOPTION_SKIPPED` | Componente no adoptado por `adoption_policy` |
| `W_BACKUP_RETAINED` | Backup retenido por política de retención |

### Errores

| Código | Significado típico |
|---|---|
| `E_USAGE` | Uso inválido de CLI (exit 2) |
| `E_CONFIG_MISSING` / `E_CONFIG_INVALID` / `E_PATH_ESCAPE` / `E_EXTENSION_MISMATCH` / `E_SEMVER_INVALID` | Problemas de `config.gvba.json` (exit 3) |
| `E_SCHEMA_VERSION_MISMATCH` | `schema_version` incompatible (exit 11) |
| `E_ENV_UNDEFINED` | Variable `${VAR}` sin resolver (exit 4) |
| `E_DOCUMENT_MISSING` | Sin documento asociado o inexistente (exit 4) |
| `E_OFFICE_NOT_AVAILABLE` | Office no instalado/no automatizable o pywin32 ausente (exit 4) |
| `E_DOCUMENT_LOCKED` / `E_DOCUMENT_READONLY` | Documento abierto, bloqueado o solo lectura (exit 7) |
| `E_VBA_ACCESS_DENIED` / `E_PROJECT_PROTECTED` | Acceso al modelo VBA denegado / proyecto protegido (exit 8) |
| `E_STATE_CORRUPT` / `E_STATE_VERSION_MISMATCH` / `E_STATE_CONFIG_MISMATCH` | Estado interno ilegible, versión incompatible o fingerprint desajustado (exit 11; se archiva copia) |
| `E_RECOVERY_PENDING` / `E_JOURNAL_INCOMPLETE` | Journal sin resolver (exit 10) |
| `E_LOCKED` | Lock de proyecto/documento activo (exit 12) |
| `E_BLOCKED_PLAN` / `E_CONFLICT` | Plan bloqueado por conflicto (exit 6) |
| `E_SIGNATURE_DETECTED` | Documento firmado bloquea `push` (exit 6) |
| `E_DELETE_NOT_AUTHORIZED` | Borrado sin confirmación explícita (exit 6) |
| `E_IDENTITY_ERROR` / `E_INVALID_ARTIFACT` / `E_UNSUPPORTED` | Problemas de identidad/artefacto (bloquean) |
| `E_BACKUP_FAILED` / `E_STAGING_FAILED` / `E_VERIFICATION_FAILED` | Fallo pre-commit (exit 9) |
| `E_EXTERNAL_CHANGE` | El documento/fuente cambió entre plan y commit (exit 6) |
| `E_AMBIGUOUS_RECOVERY` | Recuperación ambigua: requiere intervención manual (exit 6) |
| `E_INTERNAL` | Error inesperado interno (exit 1) |
| `W_NOTHING_TO_COMMIT` | Commit sin cambios respecto del tip (no-op, exit 0) |
| `W_NO_COMMITS` | Sin commits aún en la rama (exit 0) |
| `E_INDEX_CORRUPT` / `E_COMMIT_CORRUPT` | Índice o manifest de versionado archivado y retirado (exit 11) |
| `E_DIRTY_TREE` | Restauración bloqueada: cambios sin commit en `src/` (exit 6) |
| `E_BRANCH_NOT_FOUND` / `E_BRANCH_EXISTS` / `E_BRANCH_IS_HEAD` / `E_BRANCH_NOT_MERGED` | Reglas de ramas (exit 6) |
| `E_TAG_EXISTS` / `E_TAG_NOT_FOUND` | Tags inmutables (exit 6) |
| `E_COMMIT_NOT_FOUND` | Commit o prefijo inexistente (exit 6) |
| `E_INVALID_REF_NAME` | Nombre de rama/tag inválido o no SemVer (exit 2) |
| `E_NO_COMMITS` | Operación que requiere un commit previo (exit 6) |

## 5. Recetas

### Comprobar si es seguro sincronizar

```powershell
$s = gvba status --json --project $p | ConvertFrom-Json
if (-not $s.complete)            { "vista incompleta" }
elseif ($s.exit_code -eq 10)     { "primero: gvba recover" }
elseif ($s.exit_code -eq 6)      { "hay conflictos: resolver a mano" }
elseif ($s.safe_operations.pull) { gvba pull --project $p }
```

### Ejecutar push en CI sin interacción

```powershell
gvba push --json --yes --project $p
switch ($LASTEXITCODE) {
  0  { "publicado" }
  6  { "conflicto: requiere intervención"; exit 1 }
  10 { "recuperación pendiente";           exit 1 }
  12 { "otra operación en curso";          exit 1 }
  default { "fallo $LASTEXITCODE";         exit $LASTEXITCODE }
}
```

### Detectar el primer arranque (bootstrap)

```powershell
$v = gvba status --json --project $p | ConvertFrom-Json
if ($v.bootstrap) { "primera sincronización pendiente" }
```

### Aplicar cambios de Office sin preguntar (cuando no hay conflictos)

```powershell
$d = gvba diff --json --project $p | ConvertFrom-Json
if ($d.exit_code -eq 0)  { "sin cambios" }
if ($d.exit_code -eq 5)  { gvba pull --yes --project $p }   # diferencias limpias
if ($d.exit_code -eq 6)  { "conflicto" }                   # no tocar
```

## 6. Logging para diagnóstico

Cada ejecución crea un log JSONL en:

```text
logs/YYYY-MM-DD/<timestamp>_<command>_<operation_id|noid>.jsonl
```

Campos: timestamp UTC, nivel, evento, mensaje, versión, proyecto,
`operation_id`, fase, `component_id`, duración, código de error.

- Eventos normativos: `operation.started`, `validation.failed`,
  `plan.created`, `backup.created`, `staging.completed`,
  `verification.completed`, `commit.started`, `commit.completed`,
  `state.updated`, `operation.completed`, `operation.recovery_required`.
- Los logs **no** son contrato estable: solo diagnóstico; su formato puede
  evolucionar sin cambiar `schema_version`.
- Nunca contienen contraseñas, valores de `.env`, código completo de módulos
  por defecto ni binarios `.frx`.
