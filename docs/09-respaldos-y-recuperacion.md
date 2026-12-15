# 09. Respaldos y recuperación

Dos mecanismos distintos que trabajan juntos para que **nunca pierdas código
ni documentos**: los respaldos (prevención) y la recuperación (curación).

## 1. Respaldos operacionales

Se crean automáticamente antes de cada `push` y `pull` cuando las políticas lo
permiten (`sync.backup_before_push` / `sync.backup_before_pull` y
`backup.enabled`).

### Estructura

```text
backups/operations/
└── 20261209T180000Z_<operation_id>/
    ├── manifest.json
    ├── document/
    │   └── Reportes.xlsm          ← en push: el documento completo
    └── source/                    ← en pull: los archivos fuente afectados
        └── src/modules/modGeneral.bas
```

- **`push`** respalda el documento completo.
- **`pull`** respalda los archivos/árbol fuente afectados.
- `manifest.json` registra cada entrada con ruta, rol (`document`/`source`),
  `sha256` y tamaño, más una verificación `{"method": "rehash", "ok": true}`.

Si la creación de un respaldo obligatorio falla, **la operación se aborta**
(exit `9`) antes de tocar nada.

## 2. Backup manual — `gvba backup`

```powershell
gvba backup [--project <ruta>] [--json]
```

Crea un respaldo **coherente del documento y de todo `src/`** con manifiesto.
Es una operación a nivel de archivo:

- **No abre Office** ni requiere acceso al VBProject.
- No cambia la base de sincronización ni crea versiones funcionales.
- Documento bloqueado por el sistema de archivos → exit `7`; fallo de E/S →
  exit `9`.

```powershell
gvba backup --project "C:\Macros\Reportes"
# Backup creado:
#   id: 20261209T180000Z_manual
#   ruta: ...\backups\operations\20261209T180000Z_manual
```

Úsalo antes de cambios arriesgados (muchos archivos, primera sincronización
de un documento heredado, etc.).

## 3. Retención

`backup.retain_operations` (predeterminado `20`) controla cuántos respaldos
operacionales se conservan. Reglas:

1. La limpieza **solo** ocurre después de una operación **exitosa**.
2. Nunca se elimina el último backup válido.
3. Nunca se eliminan backups vinculados a una recuperación pendiente.
4. Los backups sin manifiesto válido no se eliminan.

El respaldo manual entra en la misma cola de retención.

## 4. Journals: la bitácora de cada operación

Cada mutación real escribe un journal en:

```text
.gvba/operations/<operation_id>.json
```

Contiene la fase actual, fingerprints iniciales, plan, manifiesto de commit,
backup asociado, pasos completados, resultado de verificación y error (si
existe). Es lo que permite saber, tras un corte de energía o un `Ctrl+C`, **en
qué punto exacto** quedó la operación.

Un journal **no terminal** (`COMPLETED`, `ABORTED` y `ROLLED_BACK` son
terminales) bloquea nuevas mutaciones con exit `10` hasta resolverlo.

## 5. Recuperación — `gvba recover`

### Diagnóstico (siempre seguro)

```powershell
gvba recover --project "C:\Macros\Reportes"
```

Clasifica el journal pendiente comparando hashes registrados vs observados:

| Clasificación | Significado | Qué ofrece |
|---|---|---|
| `none` | No hay journals pendientes | Nada que hacer |
| `aborted` | El commit no empezó; original intacto | `--resolve rolled-back` |
| `completed` | El commit terminó y el contenido coincide con el plan | `--resolve completed` (reconcilia `state.json`) |
| `rolled_back` | El contenido coincide con el respaldo | `--resolve rolled-back` |
| `ambiguous` | No se puede determinar | Remite a [`docs/recovery.md`](recovery.md) |

Termina con `0` aunque haya pendientes: el diagnóstico **es** el resultado.

### Resolución

```powershell
gvba recover --resolve completed   --yes --project <ruta>
gvba recover --resolve rolled-back --yes --project <ruta>
```

- Solo marca el journal como terminal cuando la clasificación es **unívoca**
  y coincide con el destino indicado (si no → exit `6`).
- `--yes` es obligatorio en modo no interactivo.
- `--resolve completed` además reconcilia `state.json` con lo que quedó
  confirmado (vuelve a leer ambos extremos y registra la base).
- Con clasificación ambigua → exit `6` y el procedimiento manual completo en
  [`docs/recovery.md`](recovery.md) (comparación con `Get-FileHash`, elección
  entre restaurar el respaldo o aceptar el resultado staged).

`gvba recover` **no** resuelve conflictos de sincronización; solo journals de
operaciones interrumpidas. Nunca modifica el documento ni `src/` salvo la
finalización del journal.

### Flujo recomendado tras un fallo

```powershell
gvba recover --project <ruta>                # 1. diagnosticar
#   ¿aborted/rolled_back/completed?
gvba recover --resolve <destino> --yes ...   # 2. resolver (si es unívoco)
gvba status --project <ruta>                 # 3. verificar: sin recovery
gvba validate --operational --project <ruta> # 4. salir con 0
```

## 6. Qué hacer si...

### ... la operación se interrumpió a mitad de `push`

El journal queda en `COMMITTING` o `RECOVERY_REQUIRED` y el documento puede
estar en un estado intermedio. **No lo abras ni lo edites.** Ejecuta
`gvba recover`: si el contenido coincide con el plan → `--resolve completed`;
si coincide con el respaldo → `--resolve rolled-back`; si no coincide con
nada → sigue [`docs/recovery.md`](recovery.md).

### ... `state.json` quedó corrupto (exit 11)

La herramienta archiva una copia en `.gvba/operations/state-corrupt-*.json` y
termina con instrucciones. Nunca hace bootstrap automáticamente ante corruptos.
Opciones: restaurar la versión de Git si lo versionas, o reconstruir la base
haciendo un `pull`/`push` consciente tras archivar el archivo (ver
`docs/recovery.md` §5).

### ... perdí un archivo de `src/` por accidente

```powershell
gvba status          # verás SOURCE_DELETED (o DELETED_BOTH si también salió de Office)
gvba pull            # restaura el archivo desde Office
```

### ... quiero un "snapshot" puntual del código

Usa `gvba backup` para un respaldo puntual con manifiesto. Para snapshots
versionados con ramas, tags SemVer e historial usa `gvba commit` y `gvba tag`
(ver [12. Versionado](12-versionado.md)).

## 7. Inventario rápido

| Ruta | Contenido | ¿Se puede tocar a mano? |
|---|---|---|
| `backups/operations/` | Respaldos con manifiesto | No recomendable (la retención lo gestiona) |
| `backups/versions/` | Versionado local: `index.json` y `commits/` (ver [12. Versionado](12-versionado.md)) | No durante sincronización |
| `.gvba/operations/` | Journals + estados archivados | No (salvo procedimiento manual de recovery) |
| `.gvba/staging/` | Copias temporales de trabajo | No; se limpia solo |
| `logs/` | JSONL de diagnóstico | No |
