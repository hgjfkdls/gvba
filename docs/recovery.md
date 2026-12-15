# Recuperación manual de operaciones interrumpidas

> Referencia: el comportamiento de journals y `gvba recover` se describe en
> [09. Respaldos y recuperación](09-respaldos-y-recuperacion.md) y, en detalle
> manual, en este documento.

Este documento describe el procedimiento manual para resolver una operación
interrumpida cuando `gvba recover` clasifica el resultado como **ambiguo**
(exit code `6`, código `E_AMBIGUOUS_RECOVERY`). Si la clasificación es
unívoca, use `gvba recover` y no hace falta ningún paso manual:

```powershell
gvba recover --project <ruta>                      # solo diagnóstico (exit 0)
gvba recover --resolve completed   --yes --project <ruta>
gvba recover --resolve rolled-back --yes --project <ruta>
```

## 1. Localizar el journal pendiente

```powershell
Get-ChildItem <proyecto>\.gvba\operations\*.json |
  ForEach-Object { Get-Content $_ -Raw | ConvertFrom-Json } |
  Where-Object { $_.phase -notin @('COMPLETED','ABORTED','ROLLED_BACK') } |
  Select-Object operation_id, command, phase, started_at_utc
```

Cada journal (`.gvba/operations/<operation_id>.json`) contiene la evidencia
necesaria:

- `fingerprints.document_before` — hash SHA-256 del documento **antes** de la operación.
- `fingerprints.staged_document` — hash del contenido **planificado** (push).
- `fingerprints.files_before` / `fingerprints.files_plan` — hashes por archivo (pull).
- `backup.path` — directorio del respaldo operacional.
- `plan` — acciones previstas por componente.
- `phase` — fase en la que se interrumpió.

## 2. Comparar hashes manualmente

Calcule el hash SHA-256 del contenido actual. En PowerShell:

```powershell
# Documento completo (push)
Get-FileHash "C:\Documentos\Reportes.xlsm" -Algorithm SHA256

# Copia staged (si aún existe)
Get-FileHash "<proyecto>\.gvba\staging\<operation_id>\Reportes.xlsm" -Algorithm SHA256

# Respaldado operacional
Get-FileHash "<proyecto>\backups\operations\<backup_id>\document\Reportes.xlsm" -Algorithm SHA256

# Archivos fuente (pull)
Get-FileHash "<proyecto>\src\modules\modA.bas" -Algorithm SHA256
```

> **Nota:** `Get-FileHash` devuelve el hash en mayúsculas y sin prefijo. En el
> journal y en `state.json` los hashes se almacenan como `sha256:<minúsculas>`.
> Para comparar: `(Get-FileHash f -Algorithm SHA256).Hash.ToLower()` y
> prepone `sha256:`. El hash de un componente VBA es sobre su representación
> **canónica** (sin BOM, finales LF), no necesariamente sobre los bytes del
> archivo; para comparaciones de componente use `gvba diff --json`, que expone
> `source_hash` y `office_hash` ya canónicos.

## 3. Interpretar la comparación

| Contenido actual coincide con… | Clasificación | Acción |
|---|---|---|
| `staged_document` / `files_plan` (el plan) | **completed** | El commit terminó: falta confirmar `state.json`. |
| `document_before` / `files_before` (el original) y la fase era `< COMMITTING` | **aborted** | El commit no empezó: limpiar staging. |
| `document_before` / `files_backup` del respaldo y la fase era `≥ COMMITTING` | **rolled_back** | El contenido es el respaldo: marcar ROLLED_BACK. |
| Ninguno de los anteriores | **ambiguo** | Procedimiento de la sección 4. |

## 4. Resolución ambigua: elegir entre respaldo y staging

Cuando el contenido actual no coincide ni con el plan ni con el respaldo hay
dos candidatos legítimos. La regla es: **nunca se reconstruye una base a
partir de suposiciones**.

1. **Aceptar el resultado actual** (el archivo quedó como está y es correcto):
   - Verifique que el documento abre y que los componentes VBA son los esperados:
     ```powershell
     gvba status --project <ruta>        # con Office disponible
     gvba diff  --project <ruta>
     ```
   - Edite `.gvba/operations/<operation_id>.json`:
     - `"phase": "COMPLETED"`
     - `"result": {"recovered": true, "classification": "manual-accepted"}`
   - Recalcule y escriba la base en `.gvba/state.json` ejecutando un `push`/`pull`
     en modo `--dry-run` primero para inspeccionar la clasificación; si ambos
     extremos coinciden (`BOTH_MODIFIED_EQUAL`), un `push` (o `pull`) real
     confirma la base sin reescrituras innecesarias (clasificación de estados en
[08. Conflictos](08-conflictos.md)).

2. **Restaurar el respaldo** (el archivo quedó incoherente):
   - Copie el respaldo sobre el original:
     ```powershell
     Copy-Item "<proyecto>\backups\operations\<backup_id>\document\Reportes.xlsm" `
               "C:\Documentos\Reportes.xlsm" -Force
     ```
     Para `pull`, restaure desde `<backup_id>\source\...` las rutas indicadas
     en `manifest.json`.
   - Verifique: `Get-FileHash` debe coincidir con `fingerprints.document_before`.
   - Edite el journal: `"phase": "ROLLED_BACK"` y
     `"result": {"recovered": true, "classification": "manual-restored"}`.
   - Borre `.gvba/staging/<operation_id>/`.

3. En **cualquier** caso, tras resolver verifique coherencia:
   - `gvba recover --project <ruta>` → `classification: none`.
   - `gvba status --project <ruta>` → sin `recovery` pendiente.
   - `gvba validate --operational --project <ruta>` → exit `0`.

## 5. Qué nunca hacer

- No eliminar `.gvba/state.json` para "reiniciar": perdería la base común de la
  comparación de tres vías (ver [03. Conceptos](03-conceptos.md)).
- No ejecutar `push`/`pull` con un journal sin resolver: la herramienta los
  bloqueará con exit `10` (ver [09. Respaldos y recuperación](09-respaldos-y-recuperacion.md)).
- No editar el documento con Excel/Word mientras resuelve: perdería la
  evidencia de fingerprints.
- No borrar `backups/operations/` de la operación pendiente: la retención lo
  protege precisamente para esta situación.
