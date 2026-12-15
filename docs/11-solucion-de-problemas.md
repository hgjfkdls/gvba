# 11. Solución de problemas

Guía por síntoma y por código de salida. Primero identifica el `exit_code`
(la última línea de la salida humana lo muestra siempre: `exit_code=N`) y
luego busca aquí.

## Tabla rápida por código

| Exit | Síntoma típico | Qué hacer |
|---:|---|---|
| `2` | "unrecognized argument", "the following arguments are required" | Revisa la sintaxis: `gvba <comando> --help` |
| `3` | Configuración inválida, falta estructura, ruta fuera del proyecto | `gvba validate` lista todos los problemas con su archivo |
| `4` | "sin documento asociado", "Office no disponible", variable sin resolver | §1 |
| `5` | `diff` encontró diferencias (no es un fallo) | Es el resultado esperado: hay cambios que sincronizar |
| `6` | Plan bloqueado / conflicto / firma / borrado sin `--yes` | §3 |
| `7` | Documento abierto o en solo lectura | Cierra Excel/Word sobre ese archivo y reintenta |
| `8` | Acceso al modelo VBA denegado / proyecto protegido | §4 |
| `9` | Fallo de respaldo, staging o verificación | Revisa disco, permisos y antivirus; reintenta (nada se perdió) |
| `10` | "recuperación pendiente" | `gvba recover` → [09. Respaldos y recuperación](09-respaldos-y-recuperacion.md) |
| `11` | Esquema/versión incompatible, `state.json` corrupto | §5 |
| `12` | Operación concurrente / lock activo | ¿Otro `gvba` o script corriendo? Espera o termina esa sesión |
| `1` | Error inesperado interno | Ejecuta con `--verbose` y revisa `logs/`; reporta con el log adjunto |

---

## 1. Exit 4 — precondición operacional

**Mensajes posibles:** `E_DOCUMENT_MISSING`, `E_ENV_UNDEFINED`,
`E_OFFICE_NOT_AVAILABLE`.

- **"no hay documento asociado"** → `gvba set-document <ruta>` primero.
- **"variable(s) sin resolver: FALTA"** → la config usa `${FALTA}` pero ni el
  entorno ni `.env` la definen. Corrige la variable o el valor
  ([05. Configuración §4](05-configuracion.md)).
- **"Office no disponible / pywin32"** → verifica instalación de Office y de
  `pywin32` (`python -m pip install pywin32`); en el `.exe` de release
  pywin32 va embebido, así que revisa que no sea un problema de arquitectura
  (x64 vs x86, [01. Instalación §4](01-instalacion.md)).
- **`status` completo en un proyecto recién creado:** es normal que pida
  documento; usa `--offline` si solo quieres mirar `src/`.

## 2. Exit 7 — documento abierto o bloqueado

GVBA no cierra instancias de Office ni se conecta a las tuyas.

1. Cierra el documento en Excel/Word (y cualquier otro programa que lo tenga
   abierto: Explorer preview, antivirus en escaneo, OneDrive en sync).
2. Comprueba atributo de solo lectura: `Get-Item <ruta>.Attributes`.
3. Reintenta. Si persiste, revisa si otro proyecto de GVBA lo tiene
   bloqueado (el mensaje indica la ruta del proyecto, exit `12` en ese caso).

## 3. Exit 6 — conflicto o plan bloqueado

Lee el motivo en la salida: cada bloqueante incluye su `component_id`,
estado y explicación. Casos frecuentes:

| Motivo en el mensaje | Solución |
|---|---|
| "cambio válido solo en Office" (en `push`) | Hay que hacer `pull` primero |
| "cambio válido solo en fuente" (en `pull`) | Hay que hacer `push` primero |
| "cambio divergente en ambos extremos" | [08. Conflictos §3.2](08-conflictos.md) |
| "borrado ... delete_missing_components=false" | Activa la política si quieres propagar, o restaura con la dirección opuesta ([08. Conflictos §4](08-conflictos.md)) |
| "eliminación requiere confirmación explícita" | Repite con `--yes` tras revisar `--dry-run` |
| "documento con firma digital" | [10. Seguridad §4](10-seguridad.md) |
| "identidad ambigua" / "artefacto inválido" | [08. Conflictos §5](08-conflictos.md) |
| "el documento cambió externamente" | Alguien lo modificó durante la operación; solo reintenta |

Recuerda: el bloqueo **no** modificó nada. Es seguro reintentar tras corregir.

## 4. Exit 8 — acceso VBA denegado o proyecto protegido

### "Confianza en el acceso programático" deshabilitada

Sigue [10. Seguridad §2](10-seguridad.md) (Centro de confianza → casilla de
macros). Reinicia Office.

### Proyecto VBA protegido con contraseña

`push`/`pull` no pueden funcionar. GVBA no admite contraseñas por diseño:
desprotege el proyecto en el editor de VBA (si conoces la contraseña) o
excluye ese documento del alcance.

### "No se pudo crear una instancia de Excel.Application"

Office no está instalado en la máquina o la instalación está dañada. Verifica
abriendo Excel a mano.

## 5. Exit 11 — esquema o estado incompatible

Tres causas posibles (el mensaje las distingue):

1. **`schema_version` de `config.gvba.json` ≠ `1.0`** → el archivo es de otra
   versión de la herramienta: actualiza la config o la herramienta
   (`E_SCHEMA_VERSION_MISMATCH`).
2. **`state.json` corrupto / ilegible** (`E_STATE_CORRUPT`) → copia archivada
   en `.gvba/operations/state-corrupt-*.json`. Si versionas con Git:
   `git checkout -- .gvba/state.json`. Si no, sigue
   [`docs/recovery.md`](recovery.md) §5.
3. **`project_fingerprint` desajustado** (`E_STATE_CONFIG_MISMATCH`) →
   cambiaste un campo identitario (`office.application`, `paths.source` o
   `sync.adoption_policy`). Opciones: restaurar el campo, o archivar el estado
   y hacer bootstrap consciente (la herramienta ya archivó la copia y te dio
   el path).

En los tres casos el estado **no** se repara en silencio: eso es intencional.

## 6. Exit 10 — recuperación pendiente

```powershell
gvba recover --project <ruta>              # diagnosticar (exit 0)
gvba recover --resolve <destino> --yes ... # si la clasificación es unívoca
```

Clasificación ambigua → exit `6` y
[`docs/recovery.md`](recovery.md). **No** edites el documento ni borres
`.gvba/operations/` a mano mientras haya pendientes.

## 7. Exit 12 — lock activo

- **Otra terminal/script** ejecutando `gvba push/pull/backup` sobre el mismo
  proyecto: espera a que termine (el mensaje muestra PID y comando).
- **Otro proyecto** apuntando al mismo documento: el mensaje indica su ruta;
  coordínate o desvincula uno de los dos (`set-document` con otro archivo).
- **Lock stale** (`W_LOCK_STALE_RECLAIMED`): se reclamó solo porque el proceso
  dueño ya no existía y no había journals pendientes. Continúa normalmente.
- **Lock ilegible**: no se destruye (es evidencia); revisa
  `.gvba/locks/` y `.gvba/operations/` según indica el mensaje.

## 8. Exit 9 — respaldo/staging/verificación falló

Nada se perdió: el original está intacto (fallo pre-commit).

- **Disco lleno / permisos / antivirus bloqueando** en `backups/` o
  `.gvba/staging/`: libera espacio, revisa permisos y excepciones de
  antivirus (el escaneo en vivo puede bloquear reemplazos de archivo).
- **"verificación fallida"**: el contenido aplicado no coincide con el plan;
  la operación abortó. Reintenta; si persiste, guarda el log de `logs/` y
  `gvba status` para diagnóstico.

## 9. Problemas concretos

### Aparecen caracteres extraños `←[1m` en la consola

**Síntoma:** la salida muestra secuencias crudas como `←[1mProyecto: ...←[0m`
(el `←` es el carácter ESC dibujado por la consola).

**Causa:** son códigos ANSI de formato (negrita/rojo) emitidos para una
consola que **no los interpreta** (conhost clásico de Windows con
"procesamiento de terminal virtual" deshabilitado).

**Lo que hace la herramienta:** al arrancar habilita VT en stdout/stderr
(`SetConsoleMode`); si la consola no lo permite, **no emite ANSI en absoluto**
— desde esta versión no deberían verse nunca `←[` crudos.

**Soluciones:**

1. `gvba <comando> --no-color` — desactiva el color (siempre disponible).
2. Variable de entorno `NO_COLOR=1` (convención no-color.org).
3. Si pipeas en Windows PowerShell 5.1: `[Console]::OutputEncoding = [System.Text.Encoding]::UTF8`.

### `gvba` no se reconoce como comando

- Abre una terminal **nueva** tras modificar `PATH`.
- Comprueba: `Get-Command gvba`.
- En desarrollo: `python -m pip install -e .` o usa
  `python -m gvba <comando>`.

### Office sin activar: "La llamada fue rechazada por el destinatario"

**Síntoma:** los comandos con Office fallan con
`(-2147418111, 'La llamada fue rechazada por el destinatario.')`
(`RPC_E_CALL_REJECTED`), a veces como exit `1`, `7` u `8`, y pueden quedar
instancias de Excel sin cerrar.

**Causa:** sin activar, Office abre el **Asistente de activación** como
diálogo modal dentro de la instancia; mientras está visible, Excel rechaza
toda llamada COM (incluso `Quit`).

**Lo que hace la herramienta:** detecta el rechazo, reintenta con backoff y
cierra el Asistente **solo si pertenece a la instancia que ella creó** (nunca
toca ventanas de tus otros procesos). Si el diálogo reaparece o el cierre no
basta, el fallo persiste.

**Solución:** activar Office (Archivo → Información → Activar producto) y
reintentar. Es un requisito de entorno, no un bug de GVBA.

### La ventana de Excel aparece brevemente durante `status`/`pull`

En algunos entornos el Editor de VBA (VBE) no se inicializa en instancias
ocultas y `VBComponent.Export` falla con `0x800A03EC`/`0x800AC372`. En ese
caso la herramienta muestra la ventana de Excel una vez por ejecución y
reintenta. No es un diálogo ni requiere
interacción: la ventana se cierra sola al terminar.

### Quedó una instancia de Excel sin cerrar

La herramienta **nunca mata procesos**: si `Quit` falló 5 veces,
registra el PID y el motivo en
`%LOCALAPPDATA%\GVBA\logs\office-orphan.log`. Esos procesos pueden
mantener el documento "abierto" (exit `7`) o el lock (exit `12`).

**Solución:** cierra la instancia desde el Administrador de tareas (solo si
su ventana indica un archivo de tu proyecto; no toques Excel propios) y
reintenta. Revisa el log para confirmar el PID.

### `E_DIRTY_TREE` al cambiar de rama o restaurar (exit 6)

**Síntoma:** `gvba branch <otra>` o `gvba reset --hard` terminan con
`E_DIRTY_TREE: hay cambios sin commit en src/...`.

**Causa:** hay archivos de `src/` distintos del último commit de la rama
actual. Es una protección deliberada: la restauración nunca descarta
trabajo.

**Solución:** haz `commit` primero (guarda lo que tienes) y repite la
operación:

```powershell
gvba commit -m "cambio en curso"
gvba branch otra-rama
```

Los cambios de finales de línea/BOM **no** cuentan como suciedad.

### `index.json` o un manifest con integridad rota (exit 11)

**Síntoma:** `E_INDEX_CORRUPT` o `E_COMMIT_CORRUPT` con "copia archivada y
original retirado".

**Causa:** conflicto de merge Git sobre `backups/versions/index.json`, o un
commit alterado/corrupto.

**Solución:** los commits son inmutables e independientes del índice. La
copia archivada está en `.gvba/operations/`; para el índice, reconstruye las
refs manualmente en `backups/versions/index.json` (es JSON pequeño: ramas,
tags y `head_branch`) siguiendo `docs/12-versionado.md §6`. Si el commit está
roto, usa otro commit de `gvba log`.

### `E_BRANCH_NOT_MERGED` / `E_BRANCH_IS_HEAD` al borrar ramas

La eliminación es intencionadamente conservadora: no existe `--force` en
v1.1. Cambia a otra rama (`gvba branch <otra>`) para poder borrar la actual,
y para ramas no fusionadas usa `gvba log --branch <nombre>` para revisar sus
commits antes de decidir (los commits no se pierden aunque borres el puntero
si la rama ya fue fusionada).

### `status` dice `state_status: corrupt` pero no encuentro el error

`gvba validate` lista el detalle con la ruta del archivo. El estado archivado
está en `.gvba/operations/`.

### El siguiente `pull` renombró mi archivo

Era `W_NAME_MISMATCH`: el nombre no coincidía con `Attribute VB_Name`. Es
comportamiento previsto. El `component_id` no cambió: no perdiste
identidad ni historial en el estado.

### Los hashes no coinciden con `Get-FileHash`

Esperado: los hashes de componentes son SHA-256 sobre la representación
**canónica** (sin BOM, finales LF), no sobre los bytes crudos. Usa
`gvba diff --json` para ver `source_hash`/`office_hash` ya canónicos
([`docs/recovery.md` §2](recovery.md)).

### Cambios "fantasma" (falsos positivos en `status`)

Casi siempre es canonicalización: reinicios de línea o BOM distintos entre
extremos **no** generan cambios (se normalizan). Si ves diferencias que no
existen, ejecuta `gvba diff` y revisa el diff real; si es un header de exportación
que no conocemos, es un caso para el corpus de fixtures de pruebas.

### `push` dice que Office tiene cambios que yo no hice

`OFFICE_MODIFIED`/`OFFICE_ADDED`: alguien (o una macro) tocó el libro.
`gvba diff` para verlo, `gvba pull` para traerlo o `gvba push` para sobrescribir
solo si no bloquea.

### La primera sincronización adoptó componentes que no quería

La política predeterminada es `adoption_policy: "all"`. Pon
`"existing_only"` en `config.gvba.json` para que solo se adopten identidades
ya presentes en `src/`; el resto quedará `UNMANAGED` (nunca se modifica).

---

## Preguntas frecuentes

**¿Puedo tener dos documentos por proyecto?** No. Exactamente uno por
proyecto (un documento por proyecto); usa un proyecto por documento.

**¿Se sincroniza en segundo plano?** No. Solo comandos explícitos.

**¿Puedo usar `--force` para pasar conflictos?** No existe en GVBA. Los
conflictos se resuelven a mano ([08. Conflictos](08-conflictos.md)).

**¿Y si borro `.gvba/state.json`?** Pierdes la base común: la siguiente
operación hará bootstrap. Puede reconciliar como `BOTH_ADDED_EQUAL` si no
hubo divergencia, pero es pérdida de información de tres vías. Evítalo si
versionas con Git.

**¿Funciona con `.xlsx`/`.docx`?** No: esos formatos no contienen macros VBA.
Usa `.xlsm`, `.xlsb`, `.xlam`, `.docm` o `.dotm`.

**¿Y con LibreOffice/OpenOffice?** No: la automatización es COM/Office de
escritorio de Microsoft.

**¿Puedo sincronizar dos carpetas a la vez sobre un libro?** No: el lock de
documento lo impide (exit `12`).

**¿La herramienta ejecuta mi código VBA?** Nunca. Las macros están
deshabilitadas durante toda la automatización ([10. Seguridad](10-seguridad.md)).

**¿Dónde está la documentación técnica?**
En el [manual de usuario](README.md) y en el
[README del proyecto](../README.md).
