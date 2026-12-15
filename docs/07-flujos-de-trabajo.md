# 07. Flujos de trabajo

Patrones de uso reales: día a día, equipos con Git, trabajo sin Office y varios
proyectos sobre el mismo documento.

## 1. Ciclo diario de edición

```powershell
cd C:\Macros\Reportes

# 1) ¿qué pasa?
gvba status
gvba diff

# 2) traer cambios de compañeros/hechos en Office
gvba pull --dry-run
gvba pull

# 3) editar en src/ con tu editor

# 4) revisar y publicar
gvba push --dry-run
gvba push
```

Puntos de control:

- Si `status` termina con `6` → hay conflictos: ve a
  [08. Conflictos](08-conflictos.md) **antes** de continuar.
- Si termina con `10` → ejecuta `gvba recover`
  ([09. Respaldos y recuperación](09-respaldos-y-recuperacion.md)).
- `--dry-run` es gratis: úsalo siempre antes de una mutación real.

## 2. Publicar sin sorpresas: dry-run primero

`--dry-run` ejecuta el plan completo hasta `READY`: mismo preflight, mismos
locks, misma clasificación, **cero cambios** (ni archivos, ni respaldos, ni
estado, ni journals). Es la forma de responder "¿qué haría push ahora?" sin
riesgo:

```powershell
gvba push --dry-run --json | ConvertFrom-Json |
  Select-Object -ExpandProperty summary
```

## 3. Cambios simultáneos en ambos extremos

Si editas en `src/` y también cambia el libro en Office:

1. `gvba status` mostrará `BOTH_MODIFIED_EQUAL` (mismo cambio: cualquiera de
   los dos comandos confirma la base) o `BOTH_MODIFIED_CONFLICT` (cambios
   distintos: **bloquea**).
2. En conflicto no hay ganador automático. Patrón recomendado de resolución:

   ```powershell
   # a) conservar el cambio de Office en un archivo aparte para no perderlo
   gvba diff --json > diff.json
   # b) decidir la versión final editando src/
   notepad src\modules\modGeneral.bas
   # c) hacer que ambos extremos coincidan: primero traer Office...
   gvba pull            # (opcional, si prefieres partir de Office)
   # d) ...o publicar tu versión ya unificada
   gvba push
   ```

   La operación que sincronice ambos extremos con contenido idéntico deja el
   estado en `BOTH_MODIFIED_EQUAL`/`CLEAN` y confirma la base.

3. El respaldo previo de cada operación
   (`backups/operations/`) es tu red de seguridad: nunca pierdes la versión
   anterior.

## 4. Equipo con Git

### Recomendado: versionar el estado

`.gvba/state.json` debe viajar con el repositorio para que la comparación de
tres vías funcione entre clonaciones. El `.gitignore` generado por
`create-project` ya excluye solo lo que no debe commitearse:

```gitignore
.gvba/staging/
.gvba/locks/
.gvba/operations/
logs/
backups/operations/
.env
```

Flujo de merge típico:

1. `git pull` → actualiza `src/` **y** `.gvba/state.json`.
2. `gvba status` → clasifica con la base recibida.
3. Si hay conflictos de merge en `src/`, resuélvelos como cualquier conflicto
   de texto; después `gvba status` te dirá si falta sincronizar con Office.
4. Un conflicto de merge que produzca `state.json` inválido se trata como
   estado corrupto: exit `11`, copia archivada e instrucciones (nunca se
   hace bootstrap en silencio).

### Alternativa: no versionar el estado

Añade `.gvba/state.json` a tu `.gitignore` local. Cada clonación hará
bootstrap y los identificadores equivalentes se reconciliarán como
`BOTH_ADDED_EQUAL` si no hubo divergencia. Ambos flujos son soportados sin
cambios en la herramienta.

### Convención de ramas

- La sincronización (`push`/`pull`) es una operación de **un solo actor a la
  vez**: usa el lock (falla con `12` si otro proceso está sincronizando).
  En equipos, coordina quién sincroniza o automatiza con un lock de CI.

## 5. Trabajo sin Office (offline)

```powershell
gvba status --offline
gvba diff --offline
```

- Compara **solo** base vs fuente: te dice qué cambios locales tienes sin
  publicar y si el estado es sano.
- Nunca toca Office: sirve en máquinas sin instalado, en sesiones remotas o
  para diagnóstico rápido.
- La vista está marcada `complete: false` y `safe_operations` sale en `false`
  porque **no evaluó** el extremo Office: no la uses para decidir un `push`.

También sin Office:

```powershell
gvba create-project ...     # crear
gvba set-document ...       # asociar (valida archivo, no Office)
gvba validate               # validación estructural
gvba backup                 # respaldo a nivel de archivo
gvba recover                # diagnóstico de journals (clasificación por hashes)
```

## 6. Varios proyectos, un mismo documento

El lock de documento (`%LOCALAPPDATA%\GVBA\locks\document-<hash>.lock`)
detecta que dos proyectos apunten al mismo archivo: la segunda operación
termina con `12` indicando **qué proyecto** lo tiene en uso. No existe forma
de sincronizar el mismo documento desde dos carpetas a la vez — es una
garantía contra escrituras cruzadas.

Si cambias el documento de un proyecto (`gvba set-document nueva-ruta`), el
estado anterior se archiva y toca hacer bootstrap de nuevo.

## 7. Programación y agentes

Reglas de oro (detalle en [06. Automatización con JSON](06-automatizacion-json.md)):

1. Siempre `--json`; decide por `exit_code`.
2. `--yes` para no bloquearte en prompts (solo confirma lo autorizable; nunca
   fuerza conflictos).
3. Trata `6`, `10` y `12` como "no avances": conflicto, recuperación y
   concurrencia requieren intervención o reintento.
4. Revisa `complete` antes de confiar en `safe_operations`.
5. Un `--dry-run` es el "plan" para aprobación humana previa.

## 8. Respaldos programados

`gvba backup` es idempotente en contenido y no toca la base: pégalo en una
tarea programada si quieres un snapshot periódico:

```powershell
schtasks /create /tn "VBA-Backup" /sc daily /tr "gvba backup --project C:\Macros\Reportes --json"
```

La retención (`backup.retain_operations`) limpia los más antiguos solo
después de operaciones exitosas y nunca elimina el último válido ni los
vinculados a una recuperación pendiente.

## 9. Versionado local: commits, ramas y tags (v1.1)

Guarda puntos de recuperación de `src/` sin tocar Office:

```powershell
gvba status
gvba commit -m "antes del refactor"      # snapshot inmutable
# ... editar src/ ...
gvba commit -m "refactor"                # otro punto

gvba branch --create hotfix              # crear rama (no cambia)
gvba branch hotfix                       # trabajar en ella
gvba commit -m "arreglo"
gvba tag v1.2.0 -m "hotfix liberado"     # etiqueta SemVer

gvba branch main                         # volver (árbol limpio: ya commiteado)
gvba reset hotfix --hard --yes           # o restaurar src/ desde un commit
```

Reglas que conviene recordar:

- **Árbol sucio = bloqueo** (`exit 6`): si cambiaste archivos sin commitear,
  `branch <otra>` y `reset --hard` te piden hacer `commit` primero — nunca
  descartan trabajo.
- Las ramas versionan **solo `src/`**: Office y la base común no cambian; lo
  que quede por sincronizar aparece en `sync_pending` y en `gvba status`.
- Todo vive en `backups/versions/` y **se commitea con Git**.

Detalle completo en [12. Versionado](12-versionado.md).
