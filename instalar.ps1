# Instala o actualiza el transcriptor. Volver a lanzarlo no toca las grabaciones ni la configuracion.
param([string]$Nombre, [switch]$SinAuto, [switch]$SinModelos, [switch]$SinClaude, [switch]$Quitar, [switch]$Actualizar)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$dir = if ($env:REUNIONES_DIR) { $env:REUNIONES_DIR } else { Join-Path $HOME 'TranscriptorReuniones' }
$py = Join-Path $dir 'venv\Scripts\python.exe'
function Comprobar($que) { if ($LASTEXITCODE -ne 0) { throw "Ha fallado: $que" } }

if ($Quitar) { & $py (Join-Path $dir 'app\configurar.py') --quitar; exit $LASTEXITCODE }

if ($Actualizar) { $SinModelos = $true; $SinClaude = $true; if (Test-Path (Join-Path $dir 'auto-apagada')) { $SinAuto = $true } }
# si falla a medias, que la grabacion automatica no se quede cerrada
trap {
    $w = Join-Path $dir 'venv\Scripts\pythonw.exe'; $g = Join-Path $dir 'app\autoreunion.pyw'
    if ((Test-Path $w) -and (Test-Path $g)) { Start-Process $w "`"$g`" --vigilante" }
    Write-Host "ERROR: $_"; exit 1
}

Write-Host '1/4 Preparando...'
New-Item -ItemType Directory -Force $dir | Out-Null
$env:UV_PYTHON_INSTALL_DIR = Join-Path $dir 'python'  # todo dentro de la misma carpeta
$uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
if (-not $uv -and (Test-Path (Join-Path $dir 'uv\uv.exe'))) { $uv = Join-Path $dir 'uv\uv.exe' }
if (-not $uv) {
    if ($Actualizar) { throw 'falta uv: vuelve a pasar INSTALAR.bat' }  # nada de internet sin firmar
    $env:UV_UNMANAGED_INSTALL = Join-Path $dir 'uv'
    Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
    $uv = Join-Path $dir 'uv\uv.exe'
}
$antes = Join-Path $dir 'app\requirements.txt'
$iguales = (Test-Path $antes) -and ((Get-FileHash $antes).Hash -eq (Get-FileHash (Join-Path $PSScriptRoot 'requirements.txt')).Hash)
# si ya esta instalado y en marcha, cerrarlo para poder cambiar los ficheros
Get-CimInstance Win32_Process -Filter "Name like 'python%'" |
    # al actualizar solo, no cortar la conexion que Claude tenga abierta si las librerias no cambian
    Where-Object { -not ($Actualizar -and $iguales -and "$($_.CommandLine)".Contains('servidor_mcp.py')) } |
    Where-Object { $_.CommandLine -and $_.CommandLine.Contains((Join-Path $dir 'app')) } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

Write-Host '2/4 Instalando Python y las librerias (unos minutos)...'
if (-not (Test-Path $py)) { & $uv venv --python 3.12 --managed-python (Join-Path $dir 'venv'); Comprobar 'crear el entorno' }
& $uv pip install --python $py -r (Join-Path $PSScriptRoot 'requirements.txt'); Comprobar 'instalar librerias'
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
    Write-Host '    Tarjeta NVIDIA encontrada: transcribira mucho mas rapido.'
    & $uv pip install --python $py -r (Join-Path $PSScriptRoot 'requirements-nvidia.txt'); Comprobar 'librerias NVIDIA'
}

Write-Host '3/4 Copiando la aplicacion...'
$app = Join-Path $dir 'app'
if (Test-Path $app) { Remove-Item -Recurse -Force $app }
Copy-Item -Recurse (Join-Path $PSScriptRoot 'app') $app
Copy-Item (Join-Path $PSScriptRoot 'requirements.txt') $app

Write-Host '4/4 Configurando...'
$op = @()
if ($Nombre) { $op += '--nombre', $Nombre }
if ($SinAuto) { $op += '--sin-auto' }
if ($SinModelos) { $op += '--sin-modelos' }
if ($SinClaude) { $op += '--sin-claude' }
& $py (Join-Path $app 'configurar.py') @op; Comprobar 'configurar'
