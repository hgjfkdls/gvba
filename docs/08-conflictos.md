# 08. Conflictos

Qué es un conflicto en GVBA, cómo se detecta y cómo se resuelve **cada**
caso. La regla principal: **GVBA nunca resuelve conflictos automáticamente y
nunca sobrescribe un conflicto con valores por defecto.**

## 1. Cómo se detecta

Para cada componente se comparan tres hashes (ver
[03. Conceptos §2](03-conceptos.md)):

```text
B = base (última sincronización confirmada)   S = src/   O = Office
```

Un conflicto es una divergencia que **no puede sobrescribirse con seguridad**
respecto de la base. Si existe al menos un conflicto en la dirección solicitada,
el comando aborta el **proyecto completo**: no se aplican cambios parciales.

Los conflictos solo bloquean dentro del **alcance administrado** (identidades
en la base, en `src/` o adoptables con la política vigente). Todo lo demás es
`UNMANAGED`: diagnóstico no bloqueante que nunca se modifica.

## 2. Tabla completa de estados

| Estado | Condición | ¿Conflicto? | Cómo resolverlo |
|---|---|:---:|---|
| `ABSENT` | No existe B, S ni O | No | Nada |
| `CLEAN` | `S=B` y `O=B` | No | No-op |
| `SOURCE_ADDED` | Nuevo en `src/` | No | `push` |
| `OFFICE_ADDED` | Nuevo en Office | No | `pull` |
| `BOTH_ADDED_EQUAL` | Nuevo y equivalente en ambos | No | Confirmar base con `push` o `pull` |
| `BOTH_ADDED_CONFLICT` | Alta divergente en ambos | **Sí** | Resolución manual (§3.1) |
| `SOURCE_MODIFIED` | Solo cambió `src/` | No | `push` |
| `OFFICE_MODIFIED` | Solo cambió Office | No | `pull` |
| `BOTH_MODIFIED_EQUAL` | Cambio idéntico en ambos | No | Confirmar nueva base con cualquiera |
| `BOTH_MODIFIED_CONFLICT` | Cambio divergente en ambos | **Sí** | Resolución manual (§3.2) |
| `SOURCE_DELETED` | Borrado en `src/`, Office intacto | Condicional | `pull` restaura, o `push` propaga el borrado si está autorizado (§4) |
| `OFFICE_DELETED` | Borrado en Office, `src/` intacto | Condicional | `push` restaura, o `pull` propaga si está autorizado (§4) |
| `DELETED_BOTH` | Borrado en ambos | No | Se retira de la base (sin tocar contenido) |
| `SOURCE_DELETE_OFFICE_MODIFIED` | Borrado en `src/` vs cambio en Office | **Sí** | Resolución manual (§3.3) |
| `SOURCE_MODIFIED_OFFICE_DELETE` | Cambio en `src/` vs borrado en Office | **Sí** | Resolución manual (§3.3) |
| `IDENTITY_ERROR` | Duplicado/identidad inválida | **Sí** | Corregir identidad (§5.1) |
| `INVALID_ARTIFACT` | Parseo, par `.frm/.frx` o codificación inválida | **Sí** | Corregir artefacto (§5.2) |
| `UNSUPPORTED` | Tipo no soportado **y** rastreado | **Sí** | Retirar del alcance o actualizar herramienta |
| `UNMANAGED` | Fuera de alcance (política/identidad) | No | Ninguna; solo diagnóstico |

> `SOURCE_DELETED` y `OFFICE_DELETED` son bloqueantes **salvo autorización
> explícita**, porque GVBA prohíbe borrados silenciosos.

`gvba status` muestra la lista de bloqueantes y `safe_operations` te dice qué
dirección es segura:

```powershell
gvba status --json | ConvertFrom-Json |
  Select-Object -ExpandProperty safe_operations
```

## 3. Resolución manual de conflictos

### 3.1 `BOTH_ADDED_CONFLICT` — alta divergente

Alguien creó un componente en `src/` y otro distinto (o con contenido
distinto) en Office con el mismo nombre.

```powershell
gvba status                      # identifica component_id
gvba diff                        # ver ambos contenidos
```

Opciones:

1. **Quedarte con la versión de `src/`:** borra/renombra el archivo fuente si
   no lo quieres, o alinea el contenido de Office borrándolo en Office y
   haciendo `push` (o importando tu versión).
2. **Quedarte con la de Office:** borra el archivo de `src/` y haz `pull`.
3. **Fusionar:** edita `src/` hasta que contenga lo mejor de ambos y
   alínea Office con `push` (o parte de Office con `pull`).

### 3.2 `BOTH_MODIFIED_CONFLICT` — cambio divergente

El mismo componente cambió distinto en los dos extremos. Patrón seguro:

1. **Captura ambos cambios** para no perder nada:

   ```powershell
   gvba diff --json > diff.json        # incluye source_hash, office_hash y el diff
   ```

2. **Decide la versión final** editando `src/modules/<módulo>.bas` (o la
   clase/formulario). Consejo: guarda temporalmente el contenido de Office en
   un archivo aparte si quieres compararlo lado a lado.

3. **Sincroniza la decisión:**

   ```powershell
   gvba push --dry-run     # comprueba el plan
   gvba push               # si src/ es la verdad → actualiza Office
   ```

   Alternativamente, si Office es la verdad: edita `src/` para igualarlo (o
   bórralo y haz `pull`).

4. Verifica con `gvba status` → debe quedar `CLEAN`.

El respaldo previo (`backups/operations/`) conserva el estado anterior de
ambos extremos por si te arrepientes.

### 3.3 Borrado vs cambio (`SOURCE_DELETE_OFFICE_MODIFIED` / `SOURCE_MODIFIED_OFFICE_DELETE`)

Un extremo borró el componente y el otro lo modificó. Decisión explícita:

- **Conservar el componente** (recomendado si el cambio es valioso):
  - Borrado en `src/` → `gvba pull` restaura el archivo desde Office.
  - Borrado en Office → `gvba push` lo re-crea desde `src/`.
- **Propagar el borrado** (solo con la política activa):
  1. `sync.delete_missing_components: true` en `config.gvba.json`.
  2. Ejecutar la dirección que borra con `--yes` (y habiendo revisado el
     plan con `--dry-run`).

## 4. Borrados: política y autorización

Con `delete_missing_components: false` (predeterminado), una ausencia **nunca**
se propaga como eliminación: el comando bloquea con una explicación.

Con `true`, cada borrado sigue exigiendo **confirmación explícita**:

- Interactivamente: confirma el prompt tras ver el plan.
- No interactivamente: `--yes` es obligatorio; sin él → exit `6`.

Restricciones innegociables:

- Los **módulos de documento** (`ThisWorkbook`, hojas…) nunca se eliminan.
- Un formulario se elimina siempre completo (`.frm` + `.frx`).
- Un componente `UNMANAGED` **jamás** se elimina.
- `--dry-run` muestra los borrados marcados `requires_confirmation`.

```powershell
gvba push --dry-run --project .    # revisa qué borraría
gvba push --yes --project .        # autoriza
```

## 5. Errores de identidad y artefactos

### 5.1 `IDENTITY_ERROR`

- **Dos archivos con el mismo `VB_Name`** en la misma carpeta: renombra o
  elimina uno. Los duplicados se detectan por contenido, no por nombre.
- **Módulo de documento cuyo objeto ya no existe** (p. ej. borraste la hoja en
  Excel): el componente no es importable; corregir eliminando también la
  referencia o restaurando el objeto.

### 5.2 `INVALID_ARTIFACT`

| Causa | Solución |
|---|---|
| Falta `Attribute VB_Name` | Restaúrala como primera línea del archivo |
| Codificación no UTF-8 (bytes inválidos) | Revisa el archivo en tu editor y guárdalo como UTF-8 |
| `.frx` sin `.frm` (par roto) | Restaura el `.frm` o elimina el `.frx` huérfano |
| Carácter no representable en el código de página de Office | Sustitúyelo antes de `push` (la herramienta lo rechaza en vez de corromper) |

### 5.3 `W_NAME_MISMATCH` (aviso, no bloquea)

El nombre del archivo no coincide con `VB_Name`. No bloquea, pero el
siguiente `pull` reescribirá el archivo como `<VB_Name>.<ext>`. Renombra tú
primero si prefieres controlarlo.

## 6. Otras causas de bloqueo (exit 6)

| Código | Causa | Solución |
|---|---|---|
| `E_BLOCKED_PLAN` | Cualquiera de los estados anteriores | Tabla §2 |
| `E_SIGNATURE_DETECTED` | Documento firmado (solo `push`) | Usar la firma válida o `--allow-signature-loss` con respaldo y `--yes` ([10. Seguridad §4](10-seguridad.md)) |
| `E_DELETE_NOT_AUTHORIZED` | Borrado sin `--yes` en no interactivo | Revisar plan y repetir con `--yes` |
| `E_EXTERNAL_CHANGE` | El documento/cambió entre plan y commit | Vuelve a ejecutar: la operación abortó sin tocar nada |
| `E_AMBIGUOUS_RECOVERY` | `recover --resolve` con resultado ambiguo | [`docs/recovery.md`](recovery.md) |

## 7. Qué nunca hace la herramienta

- Sobrescribir un conflicto con valores por defecto.
- Elegir un "ganador" en `BOTH_ADDED_CONFLICT`/`BOTH_MODIFIED_CONFLICT`.
- Inferir renombres automáticamente como borrado+alta.
- Aplicar cambios parciales cuando algo bloquea.
- Modificar o eliminar componentes no administrados.
- Ejecutar borrados silenciosos.
