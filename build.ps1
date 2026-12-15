<#
.SYNOPSIS
  Genera el ejecutable autocontenido de GVBA con PyInstaller onefile (§28, Fase 5).

.DESCRIPTION
  Produce dist\gvba-<arch>\gvba.exe (§3: artefactos separados x64/x86 según la
  arquitectura de Office). DEBE ejecutarse con un intérprete de Python de la
  MISMA arquitectura que Office: pywin32 es arquitectura-específico (§29).

.EXAMPLE
  .\build.ps1            # artefacto x64
  .\build.ps1 -Arch x86  # artefacto x86 (con un Python de 32 bits en PATH)
#>
param(
    [ValidateSet("x64", "x86")]
    [string]$Arch = "x64"
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "Artefacto objetivo: gvba-$Arch"
$bits = (python -c "import struct; print(struct.calcsize(chr(80)+chr(68))*8)") 2>$null
Write-Host "Intérprete de build: Python $([System.Diagnostics.FileVersionInfo]::GetVersionInfo((Get-Command python).Source).FileVersion) ($bits bits)"

# Versión fijada para builds reproducibles (M14); sin aviso de versión nueva
# en stderr (abortaría el script con ErrorActionPreference=Stop).
python -m pip install --disable-pip-version-check "pyinstaller==6.22.3"

# El spec (`gvba.spec`) es la única fuente de verdad del build (M11):
# contiene nombre, punto de entrada, hiddenimports y opciones del EXE.
python -m PyInstaller `
    gvba.spec `
    --noconfirm `
    --clean `
    --workpath "build/gvba-$Arch" `
    --distpath "dist/gvba-$Arch"

if ($LASTEXITCODE -ne 0) { throw "PyInstaller falló con exit $LASTEXITCODE" }

$artifact = "dist\gvba-$Arch\gvba.exe"
Write-Output "Artefacto generado: $artifact"
& $artifact --version
