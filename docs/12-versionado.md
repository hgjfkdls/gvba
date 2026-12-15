# 12. Versionado — `commit`, `log`, `branch`, `tag`, `reset`

> Funcionalidad **v1.1**. Guarda y recupera versiones de tu código VBA con
> semántica tipo git, **sin tocar Office ni el documento**.

## 1. Modelo en una página

| Concepto git | Aquí | Detalle |
|---|---|---|
| *commit* | Snapshot inmutable de `src/` | Identificador **content-addressed**: `commit_id` = sha256 de su manifest → se verifica al leer; viaja estable con Git |
| *working tree* | `src/` actual | "Sucio" = el árbol canónico difiere del tip de la rama actual |
| *branch* | Puntero en `index.json` | Las ramas versionan **solo `src/`** |
| *tag* | Etiqueta **SemVer** → commit | Prefijo `v` opcional (`v1.2.0`); inmutable |
| *reset* | Mover puntero / restaurar `src/` | `--hard` = respaldo + journal + verificación |

**Regla de oro de las ramas:** cambiar de rama **no modifica Office** ni la
base común de sincronización (`.gvba/state.json`). Solo cambia `src/`; el
siguiente `gvba status` recalcula los estados normalmente
(`SOURCE_MODIFIED`, conflictos…). Si esperabas que Office cambie con las
ramas: no es así por diseño (exactamente un documento por proyecto).

**Dónde vive el versionado** (todo commiteable con Git):

```text
backups/versions/
├── index.json                 # head_branch + ramas + tags (atómico)
└── commits/<commit_id>/
    ├── manifest.json          # auto-id verificable + archivos con hash
    ├── src/...                # bytes exactos del árbol en ese punto
    └── state.json             # SOLO referencia; nunca se restaura
```

La retención de respaldos (`backup.retain_operations`) **nunca** toca
`backups/versions/`.

## 2. Referencia de comandos

### `gvba commit -m <mensaje>`

```powershell
gvba commit -m "validación del módulo General"
gvba commit -m "wip" --json
```

- Snapshot de **todo** `src/` + copia de `state.json` como referencia; avanza
  el puntero de la rama actual.
- El mensaje es obligatorio (`-m`).
- Sin cambios respecto del tip → no-op exit `0` con `W_NOTHING_TO_COMMIT`
  (idempotente: repetir no duplica commits).
- Requiere lock (si otro proceso sincroniza → `12`) y sin recuperación
  pendiente (`10`).
- **No necesita Office ni documento.**

### `gvba log`

```powershell
gvba log                       # desde HEAD (predeterminado: 50)
gvba log --limit 10
gvba log --branch hotfix
```

- Recorre la cadena de padres; muestra `commit_id` (12 hex), fecha, mensaje y
  tags que apuntan a cada commit.
- Sin commits → exit `0`, `items: []` y aviso `W_NO_COMMITS`.
- De solo lectura: no adquiere locks.

### `gvba branch`

```powershell
gvba branch                      # listar (marca la actual con *)
gvba branch --create hotfix      # crea desde HEAD; NO cambia de rama
gvba branch hotfix               # cambiar de rama (checkout)
gvba branch --delete hotfix      # borrar (solo si está fusionada)
```

- **`E_DIRTY_TREE` (exit 6):** si `src/` tiene cambios sin commit respecto
  del tip actual, el cambio de rama se bloquea con la instrucción de hacer
  `commit` primero. **Nunca se descarta trabajo.**
- `--delete` solo borra ramas **totalmente fusionadas** en la actual; la rama
  actual no se borra; no existe `--force` (los commits se conservan siempre:
  puedes volver a crear la rama apuntando a ellos con un nuevo `--create` +
  reset).
- Cambiar de rama crea **backup operacional** + journal y reescribe `src/`
  con verificación; en el resumen verás `restored_files`, `backup_id` y
  `sync_pending` (qué queda por sincronizar con Office).

### `gvba tag`

```powershell
gvba tag                          # listar
gvba tag v1.1.0 -m "release"      # crear en HEAD
gvba tag v1.2.0 --commit abc1234  # crear sobre un commit (prefijo)
gvba tag --delete v1.1.0          # borrar SOLO la etiqueta
```

- Nombre debe ser SemVer (`1.2.0` o `v1.2.0`); inválido → exit `2`.
- Los tags son **inmutables**: duplicado → exit `6` (no hay `--force`).
- `project.version` de `config.gvba.json` **no** cambia al etiquetar: es un
  campo declarativo manual; el tag es una marca sobre el historial.
- `--delete` no pide `--yes` porque no borra código, solo la etiqueta.

### `gvba reset <destino> [--hard] [--yes]`

```powershell
gvba reset main                   # solo mueve el puntero de la rama actual
gvba reset v1.1.0 --hard --yes    # restaura src/ desde el tag
gvba reset abc1234 --hard         # destino = prefijo de commit
```

- `<destino>`: rama, tag o prefijo de commit (prefijo ambiguo → exit `2`;
  inexistente → `6`).
- **Sin `--hard`:** escritura atómica única; `src/` intacto, sin journal.
- **Con `--hard`:** exige árbol limpio (`E_DIRTY_TREE`) **y** confirmación:
  `--yes` en modo no interactivo (exit `6` si falta). Restaura con respaldo,
  journal y verificación, igual que cambiar de rama.

## 3. Flujo típico

```powershell
gvba status                       # ¿qué hay pendiente de sincronizar?
gvba commit -m "corte antes de refactor"
# ... editar src/ ...
gvba commit -m "refactor módulo General"

gvba branch --create release-candidate
gvba branch release-candidate     # trabajar en la rama
gvba commit -m "ajustes finales"
gvba tag v1.1.0 -m "candidate"

gvba branch main                  # volver (árbol limpio: ya está commiteado)
gvba reset release-candidate --hard --yes   # o conservar la rama
gvba push                         # publicar cuando estés listo con Office
```

## 4. Árbol sucio: por qué se bloquea

Si `src/` difiere del tip actual, `branch <otra>` y `reset --hard` terminan
con exit `6` y `E_DIRTY_TREE`:

```text
E_DIRTY_TREE: hay cambios sin commit en src/ respecto de 'main';
haga `gvba commit -m "..."` primero (nunca se descarta trabajo)
    -> Cambios sin commit en src/: haga `gvba commit -m "..."` primero: docs/12-versionado.md §4
```

**Solución:** haz `commit` de lo que tienes (los snapshots son baratos e
inmutables) y luego cambia de rama. El árbol canónico ignora diferencias de
finales de línea/BOM, así que reindentar o cambiar CRLF/LF **no** cuenta
como suciedad.

## 5. Ramas: reglas de borrado

| Situación | Resultado |
|---|---|
| `--delete` de la rama actual | exit `6` `E_BRANCH_IS_HEAD` — cambia primero |
| Rama con commits no alcanzables desde HEAD | exit `6` `E_BRANCH_NOT_MERGED` |
| Rama fusionada o sin commits | Se borra (el puntero; los commits permanecen) |
| Rama ya inexistente | exit `6` `E_BRANCH_NOT_FOUND` |

Los commits **nunca** se borran al eliminar una rama (eso será `prune`,
fuera de v1.1).

## 6. Integridad y recuperación

| Situación | Comportamiento |
|---|---|
| `index.json` ilegible o incompatible (p. ej. conflicto de merge Git) | Copia archivada en `.gvba/operations/index-*` + original retirado + exit `11`. Los commits siguen intactos: reconstruye las refs manualmente (son solo punteros) |
| `manifest.json` alterado (`commit_id` no coincide) | `E_COMMIT_CORRUPT` → archivado + exit `11`; nunca se usa un commit corrupto |
| Interrupción a mitad de cambiar/restaurar | Journal en `.gvba/operations/`; `gvba recover` clasifica: `completed` (árbol en destino → completa las refs), `aborted` (nada escrito), `rolled_back` (íntegro) o ambiguo (→ `docs/recovery.md`) |
| Fallo de respaldo/staging durante la restauración | exit `9`, `src/` intacto |

## 7. Interacción con la sincronización

- `commit`, `log`, `tag` y `reset` (sin `--hard`) **no** cambian la
  sincronización.
- Después de cambiar de rama o restaurar, el resumen incluye `sync_pending`
  con los estados que el siguiente `gvba status` verá (calculado en modo
  offline, sin Office).
- El `state.json` **no** se versiona dentro de las ramas: la base común sigue
  siendo "la última sincronización confirmada". Si al cambiar de rama ves
  `SOURCE_MODIFIED`, es normal: sincroniza con `push`/`pull` cuando estés
  listo.

## 8. Almacenamiento y Git

- Todo lo anterior vive en `backups/versions/` y **se commitea con Git**:
  tus ramas y tags viajan con el repositorio.
- Los ids son content-addressed: dos máquinas con el mismo contenido producen
  los mismos ids (útil para fusionar historiales manualmente).
- Cada commit copia los bytes de `src/` (incluidos `.frx`): para repos muy
  grandes vigila el tamaño y usa `git gc`; un `prune` de commits huérfanos
  quedará para versiones futuras.
- No edites `index.json` a mano: sus esquemas están versionados y una edición
  inválida se detecta (archivado + `11`).

## 9. Preguntas frecuentes

**¿Puedo commitear con conflictos de sincronización pendientes?** Sí: el
commit es un snapshot local de `src/`, independiente de Office.

**¿Y si quiero volver al código de hace 3 meses?** `gvba log --limit 200`,
localiza el `commit_id` y `gvba reset <id> --hard --yes` (con árbol limpio).

**¿Los tags reemplazan a `project.version`?** No. `project.version` es el
SemVer declarativo del proyecto; los tags son marcas históricas sobre
commits. Un `release` que los reconcile queda para futuro.

**¿Puedo hacer merge de ramas?** No en v1.1 (`merge` está fuera de alcance);
trabaja en una rama, haz commit y `reset --hard`/cambio de rama para
integrar, o fusiona el contenido a mano en `src/` y commitea.

**¿Funciona sin Office?** Sí: los cinco comandos no abren Office ni requieren
el documento — funcionan en CI y en máquinas sin Office.
