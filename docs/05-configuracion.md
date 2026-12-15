# 05. Configuración

Todo lo configurable de un proyecto vive en **`config.gvba.json`**, en la raíz
del proyecto. Es un contrato declarativo: la herramienta lo valida al cargar y
aborta ante cualquier incoherencia (nunca "adivina").

## 1. Ejemplo completo

```json
{
  "schema_version": "1.0",
  "project": {
    "name": "Proyecto1",
    "version": "0.0.1",
    "description": ""
  },
  "office": {
    "application": "excel",
    "document": "${VBA_DOCUMENT_PATH}"
  },
  "paths": {
    "source": "./src",
    "backups": "./backups",
    "logs": "./logs"
  },
  "sync": {
    "backup_before_push": true,
    "backup_before_pull": true,
    "conflict_policy": "abort",
    "delete_missing_components": false,
    "adoption_policy": "all",
    "source_line_endings": "preserve"
  },
  "backup": {
    "enabled": true,
    "retain_operations": 20
  }
}
```

## 2. Campos

| Ruta | Tipo | Obligatorio | Regla |
|---|---|---:|---|
| `schema_version` | string | Sí | Exactamente `"1.0"`. Otra versión → exit `11`. |
| `project.name` | string | Sí | No vacío; nombre visible. |
| `project.version` | string | Sí | SemVer `MAJOR.MINOR.PATCH`; no cambia por sincronización. |
| `project.description` | string | No | Predeterminado `""`. |
| `office.application` | enum | Sí | `excel` o `word`. |
| `office.document` | string | Condicional | Puede estar vacío al crear; obligatorio para operaciones Office (entonces exit `4`). Admite `${VAR}` (§4). |
| `paths.source` | string | Sí | Predeterminado `./src`. |
| `paths.backups` | string | Sí | Predeterminado `./backups`. |
| `paths.logs` | string | Sí | Predeterminado `./logs`. |
| `sync.backup_before_push` | boolean | Sí | Predeterminado `true`. |
| `sync.backup_before_pull` | boolean | Sí | Predeterminado `true`. |
| `sync.conflict_policy` | enum | Sí | Solo `abort` (única política soportada). |
| `sync.delete_missing_components` | boolean | Sí | Predeterminado `false`. Actívalo **solo** si quieres propagar borrados (y aun así cada borrado pide confirmación con `--yes`). |
| `sync.adoption_policy` | enum | Sí | `all` (predeterminado) o `existing_only`. Qué componentes de Office sin base puede adoptar `pull` — ver [03. Conceptos §5](03-conceptos.md). |
| `sync.source_line_endings` | enum | Sí | `preserve` (predeterminado), `lf` o `crlf`. Solo afecta a la escritura; el hash siempre normaliza a LF. |
| `backup.enabled` | boolean | Sí | `true` si una política exige respaldo. |
| `backup.retain_operations` | integer | Sí | `>= 1`; la limpieza solo ocurre después de una operación exitosa. |

### Qué NO debe contener `config.gvba.json`

Hashes, resultado de la última operación, conflictos actuales, rutas
temporales, identificadores COM, contraseñas ni historial de versiones. Todo
eso pertenece a `.gvba/state.json` y a los journals — datos que la herramienta
administra sola.

## 3. Rutas y documentos

Formas válidas de `office.document`:

```json
{ "document": "C:\\Documentos\\Reportes.xlsm" }     // absoluta
{ "document": "./documentos/Reportes.xlsm" }        // relativa a la raíz
{ "document": "${VBA_DOCUMENT_PATH}" }              // variable
```

Extensiones permitidas por aplicación:

| Aplicación | Extensiones |
|---|---|
| `excel` | `.xlsm`, `.xlsb`, `.xlam` |
| `word` | `.docm`, `.dotm` |

Una extensión incoherente con `office.application` es error de configuración
(exit `3`, `E_EXTENSION_MISMATCH`). Preferiblemente asocia documentos con
`gvba set-document` en lugar de editar el JSON a mano.

Reglas de rutas (todas aplicadas por la herramienta):

1. Las rutas relativas se resuelven contra la **raíz del proyecto**, nunca
   contra el directorio del proceso.
2. `source`, `backups` y `logs` no pueden escapar de la raíz (un `../` fuera
   es error `E_PATH_ESCAPE`, exit `3`).
3. Se normalizan a absoluto antes de operar; la comparación es insensible a
   mayúsculas en Windows.
4. Nombres y rutas Unicode soportados.

## 4. Variables y `.env`

`office.document` admite variables `${NOMBRE}` con resolución **en este
orden**:

1. Variables de entorno del proceso.
2. El archivo `.env` opcional en la raíz del proyecto.

La variable de entorno real **prevalece** sobre `.env` (convención
12-factor).

Formato de `.env`:

```dotenv
# Comentarios con #
VBA_DOCUMENT_PATH=C:\Documentos\Reportes.xlsm
OTRO_VALOR='con comillas opcionales'
```

- Codificación UTF-8, `CLAVE=VALOR`, comillas simples o dobles opcionales.
- **Sin interpolación** dentro de los valores.
- Una variable no resuelta es error `E_ENV_UNDEFINED` (exit `4` en modo
  operacional) con el nombre de la variable: **nunca** se sustituye por cadena
  vacía.
- Los valores de `.env` **jamás** se registran en logs ni en `--verbose`.

Ejemplo de uso:

```powershell
$env:VBA_DOCUMENT_PATH = "C:\Documentos\Reportes.xlsm"
gvba status --project "C:\Macros\Reportes"
```

## 5. Estado interno: `.gvba/state.json`

La herramienta administra este archivo en exclusiva. Puntos que te afectan:

- **Versionarlo con Git:** sí. La base común debe viajar con el repositorio
  para que la comparación de tres vías funcione entre clonaciones. El
  `.gitignore` generado por `create-project` ya lo contempla:

  ```gitignore
  .gvba/staging/
  .gvba/locks/
  .gvba/operations/
  logs/
  backups/operations/
  .env
  ```
  (se **commitean** `.gvba/state.json` y `backups/versions/`).

- **Si prefieres no versionarlo:** agrégalo a tu `.gitignore` local. Cada
  clonación hará bootstrap y los componentes equivalentes se reconciliarán
  como `BOTH_ADDED_EQUAL` si no hubo divergencia. Ambos flujos soportados.

- **Nunca edítelo a mano.** Si queda corrupto o incompatible, las mutaciones
  terminan con exit `11`, se archiva copia en `.gvba/operations/` y la
  herramienta te da instrucciones. `gvba status` y `gvba validate` reportan el
  estado real (`ok|missing|corrupt|stale`) sin abortar el diagnóstico.

- **Al cambiar de documento** (`set-document`) el estado se archiva y se
  requiere un nuevo bootstrap: el viejo no se reutiliza.

## 6. Validez y errores de configuración

| Situación | Código | Exit |
|---|---|---|
| Archivo ausente | `E_CONFIG_MISSING` | 3 |
| JSON ilegible, campos ausentes, tipos, SemVer, enums | `E_CONFIG_INVALID` | 3 |
| Ruta que escapa de la raíz | `E_PATH_ESCAPE` | 3 |
| Extensión incoherente con la aplicación | `E_EXTENSION_MISMATCH` | 3 |
| `schema_version` distinta de `1.0` | `E_SCHEMA_VERSION_MISMATCH` | 11 |

Valida cuando quieras sin tocar nada:

```powershell
gvba validate --project "C:\Macros\Reportes"
```

## 7. Editar configuración con seguridad

1. Cambia lo que necesites en `config.gvba.json` (o usa `set-document` /
   `create-project`).
2. Ejecuta `gvba validate` → debe terminar `0`.
3. Ejecuta `gvba status` → revisa `state_status` y `safe_operations`.

Cambia en `status`:

| Campo identitario (puede invalidar el estado → exit `11`) | Campo no identitario (solo aviso) |
|---|---|
| `office.application`, `paths.source`, `sync.adoption_policy` | `project.*`, `backup.*`, `sync.backup_before_*` |
