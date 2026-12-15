# 01. Instalación

## 1. Requisitos

| Requisito | Detalle |
|---|---|
| Sistema operativo | Windows 10/11 o Windows Server (x64; x86 solo si declaras soporte) |
| Office | Microsoft Excel y/o Word **de escritorio** con macros VBA (formatos `.xlsm`, `.xlsb`, `.xlam`, `.docm`, `.dotm`) |
| Office activado | **Imprescindible:** sin activar, el *Asistente de activación* abre un diálogo modal que rechaza toda automatización COM (ver [11. Solución de problemas §9](11-solucion-de-problemas.md)) |
| Acceso al modelo VBA | Habilitado manualmente en Centro de confianza de Office — ver [10. Seguridad](10-seguridad.md) §2 |
| Python (solo desarrollo) | 3.12 o superior |
| pywin32 | Se instala automáticamente con el paquete; solo lo necesitas para operaciones con Office |

> Los modos `gvba status --offline` y `gvba diff --offline` **no requieren
> Office**. Las pruebas unitarias tampoco (`python -m pytest`).

## 2. Instalar desde el ejecutable (recomendado para usuarios)

1. Obtén el artefacto de la release: `gvba-x64\gvba.exe` (o `gvba-x86` si tu
   Office es de 32 bits — la arquitectura DEBE coincidir).
2. Copia `gvba.exe` a una carpeta de tu `PATH`, por ejemplo:

   ```powershell
   New-Item -ItemType Directory -Force "$env:USERPROFILE\bin" | Out-Null
   Copy-Item .\gvba-x64\gvba.exe "$env:USERPROFILE\bin\gvba.exe"
   # Añade a PATH (usuario) si aún no está:
   [Environment]::SetEnvironmentVariable(
       "Path",
       [Environment]::GetEnvironmentVariable("Path", "User") + ";$env:USERPROFILE\bin",
       "User")
   ```

3. Abre una **nueva** terminal y verifica:

   ```powershell
   gvba --version
   # GVBA 1.1.0
   ```

El ejecutable es **autocontenido**: no necesita Python instalado en la máquina
de destino ni ningún SDK.

## 3. Instalar desde código (desarrollo)

```powershell
git clone https://github.com/hgjfkdls/gvba.git
cd gvba
python -m pip install -e ".[dev]"
python -m pytest          # sin Office
gvba --version
```

Esto registra el comando `gvba` en modo editable: los cambios en `src/` se
reflejan inmediatamente.

Dependencias:

- **Runtime:** `pywin32` (única dependencia dura; el CLI la importa de forma
  perezosa solo al tocar Office).
- **Desarrollo:** `pytest`, `pytest-mock`, `ruff` (linter).

## 4. Compilar tu propio ejecutable

```powershell
.\build.ps1              # genera dist\gvba-x64\gvba.exe
.\build.ps1 -Arch x86    # requiere un Python de 32 bits en PATH
```

Reglas importantes:

- Usa **PyInstaller onefile**: el resultado es un único `gvba.exe` con el
  intérprete embebido.
- El build DEBE hacerse con un Python de la misma arquitectura que tu Office:
  `pywin32` es arquitectura-específico. Un `gvba-x64` no puede automatizar un
  Office x86.
- Al final, el script ejecuta `gvba.exe --version` como verificación.

## 5. Verificación post-instalación

```powershell
gvba --help                 # catálogo de comandos
gvba create-project C:\Temp\Demo --type excel --json
gvba validate --project C:\Temp\Demo      # debe terminar con exit 0
Remove-Item -Recurse C:\Temp\Demo         # limpiar la demo
```

Si `validate` termina con `0`, la instalación está operativa a nivel de
estructura. La validación con Office es `gvba validate --operational` (ver
[11. Solución de problemas](11-solucion-de-problemas.md) si da `4` u `8`).

## 6. Desinstalar

- **Ejecutable:** borra `gvba.exe` y quítalo del `PATH`.
- **Desarrollo:** `python -m pip uninstall gvba`.

Las carpetas de tus proyectos (`config.gvba.json`, `src/`, `.gvba/`) no se
afectan: GVBA nunca modifica nada fuera de la raíz del proyecto (y de su
lock global de documentos en `%LOCALAPPDATA%\GVBA\locks\`).

## 7. Notas de entorno

- **Rutas largas** (>260 caracteres): habilita las rutas largas de Windows
  (`longPathsEnabled`) o usa rutas cortas; la herramienta aplica el prefijo
  `\\?\` cuando corresponde.
- **Caracteres no ASCII:** rutas con tildes, ñ y kanji soportadas; la salida
  JSON se emite siempre en UTF-8.
- **Terminal:** en consolas legacy (cp1252) los caracteres fuera del juego se
  sustituyen por `?` en texto humano; el JSON no se afecta.
- **Sin conexión:** `--offline` y `backup` no requieren red ni Office.
