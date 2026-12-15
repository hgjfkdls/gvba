# GVBA

**Desarrollo moderno para VBA**

> **Moderniza. Sincroniza. Versiona.**

Desarrollo moderno en VBA, de forma sencilla. Sincroniza, versiona y
gestiona proyectos VBA de Microsoft Office desde la línea de comandos.

GVBA es una herramienta de línea de comandos que aplica prácticas de
desarrollo moderno a los proyectos VBA de Microsoft Office. Permite a los
desarrolladores gestionar el código fuente VBA como archivos
estructurados, sincronizar cambios entre su espacio de trabajo y los
documentos de Office, e integrar los proyectos VBA con Git y los flujos
de trabajo modernos.

- **Repositorio:** [`hgjfkdls/gvba`](https://github.com/hgjfkdls/gvba)
- **Manual de usuario:** [`docs/`](docs/README.md) — instalación, inicio rápido,
  conceptos, referencia de los 14 comandos, configuración, automatización JSON,
  flujos de trabajo, conflictos, respaldos, seguridad, solución de problemas y
  versionado
- **Plataforma:** Windows · **Stack:** Python 3.12+ y pywin32
- **Ejecutable:** `gvba.exe` (PyInstaller onefile) · **Versión:** 1.1.0

```text
gvba pull   Office → src/          gvba push   src/ → Office
gvba diff   comparar sin tocar     gvba status  clasificar estados y conflictos
```

La detección de cambios usa una **base común persistida** en `.gvba/state.json`
(comparación de tres vías). Las mutaciones son transaccionales: staging,
respaldo, verificación, journal y recuperación. Un conflicto bloquea la
operación completa del proyecto: **GVBA nunca resuelve conflictos
automáticamente ni pierde código.**

## Índice

- [Instalación](#instalación)
- [Inicio rápido](#inicio-rápido)
- [Comandos](#comandos)
- [Automatización y agentes](#automatización-y-agentes)
- [Requisitos operacionales](#requisitos-operacionales)
- [Estructura del repositorio](#estructura-del-repositorio)
- [Pruebas](#pruebas)
- [Seguridad](#seguridad)
- [Licencia](#licencia)

## Instalación

### Descarga (release)

Descarga `gvba-x64\gvba.exe` desde la página de
[Releases](https://github.com/hgjfkdls/gvba/releases) y cópialo a una carpeta
incluida en tu `PATH`:

```powershell
Copy-Item .\gvba-x64\gvba.exe "$env:USERPROFILE\bin\gvba.exe"
gvba --version                 # GVBA 1.1.0
```

### Compilar desde código (PyInstaller onefile)

```powershell
git clone https://github.com/hgjfkdls/gvba.git
cd gvba
.\build.ps1                    # genera dist\gvba-x64\gvba.exe (o gvba-x86)
```

El build DEBE realizarse con un Python de la misma arquitectura que Office
(pywin32 es arquitectura-específico). Publica ambos artefactos cuando se
declare soporte x86.

### Desarrollo

```powershell
git clone https://github.com/hgjfkdls/gvba.git
cd gvba
python -m pip install -e ".[dev]"
python -m pytest               # sin Office
```

## Inicio rápido

```powershell
gvba create-project "C:\Macros\Reportes" --type excel
gvba set-document "C:\Documentos\Reportes.xlsm" --project "C:\Macros\Reportes"
gvba validate --operational --project "C:\Macros\Reportes"
gvba status --project "C:\Macros\Reportes"
gvba pull --dry-run --project "C:\Macros\Reportes"   # plan sin cambios
gvba pull --project "C:\Macros\Reportes"             # bootstrap desde Office
# ... editar en src/ ...
gvba push --dry-run --project "C:\Macros\Reportes"
gvba push --project "C:\Macros\Reportes"
```

### Comandos

| Comando | Función |
|---|---|
| `gvba create-project <ruta>` | Crear proyecto (`--type excel\|word`, `--document`, `--force`) |
| `gvba set-document <ruta>` | Asociar/cambiar el único documento |
| `gvba validate [--operational]` | Validar estructura/configuración/operación |
| `gvba status [--offline] [--json]` | Estados, conflictos y recuperación |
| `gvba diff [--offline] [--json]` | Diferencias sin modificar nada |
| `gvba push [--dry-run] [--yes] [--allow-signature-loss]` | `src/` → Office |
| `gvba pull [--dry-run] [--yes]` | Office → `src/` |
| `gvba backup` | Backup manual con manifiesto (sin Office) |
| `gvba recover [--resolve completed\|rolled-back]` | Journals interrumpidos |
| `gvba commit -m <msg>` | Snapshot de `src/` (commit tipo git, v1.1) |
| `gvba log [--limit N] [--branch <n>]` | Historial de commits |
| `gvba branch [nombre] [--create\|--delete]` | Ramas: listar/crear/cambiar/borrar |
| `gvba tag [nombre] [-m <msg>] [--delete]` | Etiquetas SemVer sobre commits |
| `gvba reset <destino> [--hard] [--yes]` | Mover puntero o restaurar `src/` |

Opciones transversales: `--project`, `--json`, `--verbose`, `--dry-run`,
`--yes`, `--offline`, `--no-color`.

### Automatización y agentes

En `--json`, `stdout` contiene exclusivamente un envelope JSON estable
(`schema_version: "1.0"`) codificado en UTF-8. Decida por `exit_code` y
`safe_operations`, nunca analizando texto humano:

| Código | Significado |
|---:|---|
| 0 | Éxito (incluye no-op) |
| 2 | Uso inválido de CLI |
| 3 | Configuración/estructura inválida |
| 4 | Precondición operacional no cumplida |
| 5 | Diferencias sin conflicto (`diff`) |
| 6 | Conflicto o estado bloqueante |
| 7 | Documento bloqueado/abierto/solo lectura |
| 8 | Acceso VBA denegado o proyecto protegido |
| 9 | Fallo de backup/staging/verificación |
| 10 | Recuperación requerida |
| 11 | Esquema/versión incompatible |
| 12 | Operación concurrente/lock activo |

Orden de evaluación: `2 → 12 → 10 → 3 → 11 → 4 → 7 → 8 → 9 → 6 → 5 → 0`
(`1` es el fallback). Contrato fino: códigos `W_*`/`E_*` del envelope.

## Requisitos operacionales

- Windows con Excel y/o Word de escritorio.
- **Acceso programático al modelo VBA** habilitado en Centro de confianza de
  Office. La herramienta **NUNCA** lo activa automáticamente; ver
  [`docs/10-seguridad.md`](docs/10-seguridad.md) y la documentación de Office.
- `pywin32` (dependencia dura; los modos `--offline` y las pruebas unitarias
  no lo requieren en ejecución).

## Estructura del repositorio

```text
gvba/
├── LICENSE                   # licencia MIT
├── README.md                 # este archivo
├── pyproject.toml            # paquete, script gvba, dependencias
├── build.ps1                 # build PyInstaller → dist\gvba-x64\gvba.exe
├── gvba.spec                 # spec de PyInstaller
├── src/gvba/
│   ├── cli/                  # argparse, comandos/, salida JSON/humana, exit codes
│   ├── application/          # config, inventario, planificación, transacciones, recovery
│   ├── domain/               # identidad, canonicalización, máquina de estados, journal
│   └── infrastructure/       # fs atómico, locks, backups, logging, office/ (pywin32 + fake)
├── tests/                    # unit, contract, integration, e2e (pytest)
├── templates/project/        # plantilla de README de proyecto
├── docs/                     # manual de usuario y portal index.html
│   ├── 01…12-*.md            # 12 páginas del manual + índice (README.md)
│   ├── recovery.md           # procedimiento manual de recuperación
│   └── index.html            # portal autocontenido (funciona sin conexión)
└── tools/build_docs.py       # genera docs/index.html (portal offline)
```

## Pruebas

```powershell
python -m pytest -q
```

- **Sin Office:** dominio, configuración, máquina de estados, transacciones
  con adaptador fake, locks, recuperación y contrato CLI por proceso externo.
- **Con Office:** los adaptadores `excel`/`word` se validan contra la matriz de
  compatibilidad antes de declarar cada formato soportado; una combinación no
  probada no se anuncia como soportada.

## Seguridad

`push` nunca ejecuta macros, no cierra instancias de Office ajenas, respalda
antes de sobrescribir, verifica antes de confirmar el estado y bloquea por
defecto sobre documentos firmados (`--allow-signature-loss` exige respaldo y
confirmación). Detalle completo en [`docs/10-seguridad.md`](docs/10-seguridad.md).

## Licencia

Distribuido bajo la licencia MIT — ver [`LICENSE`](LICENSE).
