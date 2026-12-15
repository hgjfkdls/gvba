# 02. Inicio rápido

Tutorial de 5 minutos: crear un proyecto, vincular un libro de Excel con macros
y hacer la primera sincronización.

## Paso 0 — Comprueba el acceso al modelo VBA

Antes de sincronizar necesitas que Office permita el acceso programático al
modelo VBA. La herramienta **nunca** lo activa por ti; instrucciones en
[10. Seguridad §2](10-seguridad.md).

## Paso 1 — Crea el proyecto

```powershell
gvba create-project "C:\Macros\Reportes" --type excel
```

Salida:

```text
Proyecto creado: Reportes
  raíz: C:\Macros\Reportes
  elementos:
    - src/modules/
    - src/classes/
    - src/forms/
    - src/documents/
    ...
  siguiente: `gvba set-document <ruta>`
exit_code=0
```

Se creó la estructura completa: código en `src/`,
respaldos en `backups/`, estado interno en `.gvba/` y el contrato
`config.gvba.json`.

## Paso 2 — Asocia tu documento

```powershell
gvba set-document "C:\Documentos\Reportes.xlsm" --project "C:\Macros\Reportes"
```

- Valida que el formato sea coherente con `--type excel`
  (`.xlsm`, `.xlsb`, `.xlam`).
- Guarda el vínculo en `config.gvba.json` de forma atómica.
- **No** importa ni exporta nada todavía; exige un nuevo bootstrap.

Si cambias de documento más adelante, repite este comando: el estado anterior
se archiva automáticamente en `.gvba/operations/state-invalidated-*.json` y la
base común no se reutiliza contra el documento nuevo.

## Paso 3 — Valida todo

```powershell
gvba validate --operational --project "C:\Macros\Reportes"
```

- `exit 0` → todo listo.
- `exit 4` → falta una precondición (documento, Office, VBProject): el detalle
  está en la salida.
- `exit 8` → falta habilitar el acceso al modelo VBA: ve a
  [10. Seguridad §2](10-seguridad.md).
- `exit 10` → hay una operación interrumpida pendiente:
  `gvba recover` (ver [09. Respaldos y recuperación](09-respaldos-y-recuperacion.md)).

## Paso 4 — Mira el estado antes de tocar nada

```powershell
gvba status --project "C:\Macros\Reportes"
```

En el primer arranque verás `Bootstrap: sin base previa` y, con la política
predeterminada `adoption_policy: "all"`, todos los componentes de Office
clasificados como `OFFICE_ADDED` (listos para adoptarse).

> `status` es de solo lectura: nunca modifica documento, `src/` ni estado.

## Paso 5 — Planifica la primera sincronización

```powershell
gvba pull --dry-run --project "C:\Macros\Reportes"
```

`--dry-run` imprime el plan completo **sin cambiar nada**: ni archivos, ni
respaldos, ni estado, ni journals. Revisa las acciones (`create`, `update`…)
y confirma que es lo que esperabas.

## Paso 6 — Primera sincronización (Office → src/)

```powershell
gvba pull --project "C:\Macros\Reportes"
```

Ahora `src/` contiene tus módulos (`.bas`), clases (`.cls`), formularios
(`.frm`/`.frx`) y módulos de documento (`documents/`). La base común queda
registrada en `.gvba/state.json` y hay un respaldo operacional en
`backups/operations/`.

## Paso 7 — Editar y publicar (src/ → Office)

1. Edita cualquier archivo de `src/` con tu editor favorito.
2. Compara:

   ```powershell
   gvba diff --project "C:\Macros\Reportes"
   ```

3. Publica:

   ```powershell
   gvba push --dry-run --project "C:\Macros\Reportes"
   gvba push --project "C:\Macros\Reportes"
   ```

Si en el paso 3 alguien modificó el mismo componente en Office,
`push` **aborta con exit 6** y no cambia nada: resuelve el conflicto a mano
siguiendo [08. Conflictos](08-conflictos.md).

## Flujo diario resumido

```powershell
cd C:\Macros\Reportes
gvba status                 # ¿hay cambios y conflictos?
gvba diff                   # ¿qué cambió exactamente?
gvba pull                   # traer cambios de Office (si los hay)
# ... editar src/ ...
gvba push                   # publicar cambios
gvba backup                 # respaldo manual puntual (opcional)
```

## Siguientes pasos

- [03. Conceptos](03-conceptos.md) — entender base común y estados.
- [04. Comandos](04-comandos.md) — referencia completa de opciones.
- [07. Flujos de trabajo](07-flujos-de-trabajo.md) — Git, equipos y offline.
