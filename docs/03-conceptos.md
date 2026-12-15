# 03. Conceptos

Conceptos clave para usar GVBA con criterio. Si solo quieres operar, salta
a [04. Comandos](04-comandos.md); si vas a resolver conflictos o automatizar,
lee esta página completa.

## 1. Los dos extremos

GVBA mantiene sincronizados exactamente **dos representaciones** del mismo
código:

| Extremo | Qué es | Quién lo edita |
|---|---|---|
| **Fuente** (`src/`) | Archivos de texto administrados: `src/modules/*.bas`, `src/classes/*.cls`, `src/forms/*.frm|.frx`, `src/documents/*.cls` | Tú, con cualquier editor |
| **Office** | El proyecto VBA real dentro del documento `.xlsm`/`.docm`/… | Tú (en el editor de VBA) o las macros del libro |

Cada proyecto es una carpeta autónoma con **un único** documento asociado.

## 2. La base común (el concepto más importante)

No basta con comparar `src/` contra Office: si ambos cambiaron desde la última
sincronización, no sabrías cuál es "tu" versión. Por eso GVBA persiste la
**última sincronización confirmada** como *base común* en `.gvba/state.json`.

Para cada componente se comparan tres hashes:

```text
B = base      (hash de la última sincronización confirmada)
S = fuente    (hash actual en src/)
O = Office    (hash actual en el documento)
```

Ejemplo: si `B = X`, `S = Y` y `O = X`, solo cambió la fuente → `push` es
seguro. Si `B = X`, `S = Y` y `O = Z`, ambos cambiaron distinto → **conflicto**
y nada se toca.

Las operaciones de solo lectura (`status`, `diff`) y `--dry-run` **nunca**
modifican la base; solo `push` y `pull` confirmados la actualizan, y solo
después de verificar el commit.

## 3. Identidad de componente

La ruta del archivo **no** es identidad. Cada componente se identifica por:

```text
component_id = aplicación + tipo + office_object_id + nombre interno
```

Ejemplos:

```text
excel|standard_module||modGeneral
excel|class_module||clsRuta
excel|user_form||frmDemo
excel|document_module|ThisWorkbook|ThisWorkbook
```

Consecuencias prácticas:

- **Renombrar** el archivo de un módulo en `src/` conserva la identidad (el
  nombre del archivo es solo ubicación). No es un borrado + alta.
- Un archivo cuyo nombre no coincide con `Attribute VB_Name` genera el aviso
  `W_NAME_MISMATCH`; el siguiente `pull` lo reescribe como `<VB_Name>.<ext>`.
- Dos archivos con el mismo `VB_Name` en la misma carpeta → `IDENTITY_ERROR`
  (bloquea: corrígelo antes de sincronizar).
- Los módulos de documento (`ThisWorkbook`, `ThisDocument`, hojas) se
  identifican por su `CodeName` y **nunca se eliminan ni recrean**: `push`
  reemplaza solo su código.

## 4. Estados por componente

`gvba status` clasifica cada identidad. Los esenciales:

| Estado | Significado | Acción típica |
|---|---|---|
| `CLEAN` | Los tres hashes coinciden | Nada que hacer |
| `SOURCE_MODIFIED` | Solo cambió `src/` | `push` |
| `OFFICE_MODIFIED` | Solo cambió Office | `pull` |
| `BOTH_MODIFIED_EQUAL` | Ambos cambiaron **igual** | Cualquiera de los dos confirma la base |
| `BOTH_MODIFIED_CONFLICT` | Ambos cambiaron distinto | Resolver a mano ([08. Conflictos](08-conflictos.md)) |
| `SOURCE_ADDED` / `OFFICE_ADDED` | Componente nuevo en un extremo | `push` / `pull` |
| `SOURCE_DELETED` / `OFFICE_DELETED` | Borrado en un extremo | Restaurar o propagar (con autorización) |
| `DELETED_BOTH` | Borrado en ambos | Se retira de la base |
| `UNMANAGED` | En Office pero fuera del alcance | Nunca se modifica (solo diagnóstico) |

La tabla completa (19 estados) está en
[08. Conflictos](08-conflictos.md).

## 5. Bootstrap: la primera sincronización

Un proyecto recién creado **no tiene base**. El primer `pull` (o `push`)
establece la base inicial:

- Si solo Office tiene código → `pull` lo adopta todo
  (`sync.adoption_policy: "all"`, predeterminado).
- Si solo `src/` tiene código → `push` lo publica.
- Si ambos tienen el mismo componente con igual hash → `BOTH_ADDED_EQUAL` y se
  confirma la base sin reescribir.
- Si difieren → `BOTH_ADDED_CONFLICT`: no se elige ganador automáticamente.

Con `adoption_policy: "existing_only"` solo se adoptan las identidades que ya
existen en `src/`; el resto queda `UNMANAGED`.

## 6. Componentes no administrados (`UNMANAGED`)

Un componente presente en Office que GVBA no administra (por política de
adopción o por no ser rastreado) se reporta como diagnóstico y **jamás se
modifica ni se elimina**. Es tu garantía de que `push`/`pull` no tocan código
ajeno al proyecto.

## 7. Transacciones: nada se hace a medias

Toda mutación sigue el mismo ciclo:

```text
lock → comprobar recuperación → inventariar → validar → planificar
     → respaldo → staging → aplicar → verificar → commit → estado → journal
```

Reglas que puedes contar:

1. Un solo conflicto bloquea la **operación completa** del proyecto: no hay
   cambios parciales.
2. Cualquier fallo **antes** del commit deja el original intacto (`ABORTED`).
3. Un fallo **durante** el commit queda marcado como `RECOVERY_REQUIRED`
   (exit `10`) y `gvba recover` lo diagnostica — nunca se reporta como fallo
   limpio.
4. `--dry-run` produce exactamente el mismo plan que la ejecución real.

## 8. Respaldos y versiones son cosas distintas

| Concepto | Propósito | Cuándo |
|---|---|---|
| **Backup operacional** | Revertir una operación | Automático antes de `push`/`pull` (si está activo) + `gvba backup` manual |
| **Snapshot/versionado** | Copia funcional del código | Disponible desde v1.1: `gvba commit` / `branch` / `tag` / `reset` |

Detalle en [09. Respaldos y recuperación](09-respaldos-y-recuperacion.md) y
[12. Versionado](12-versionado.md).

## 9. Resumen de garantías

1. **No perder código ni documentos** — respaldo, staging y verificación.
2. **Detectar y explicar conflictos** — comparación de tres vías, abortar.
3. **Mantener identidad y round-trip** — `.frm/.frx` indivisibles, módulos de
   documento intactos.
4. **Ser recuperable y auditable** — journals, logs JSONL y backups.
5. **Ser automatizable** — JSON estable y códigos de salida fijos.
