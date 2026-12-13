# Build DaFeiYi (大肥译) with PyInstaller (onedir).
# Usage: build.bat [DistPath]   (default: dist)
# Close DaFeiYi before rebuilding into the same output directory.
param([string]$DistPath = 'dist')
$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$py = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { throw "Virtual environment not found: $py" }

$distFull = Join-Path $root $DistPath
$targetDir = Join-Path $distFull 'DaFeiYi'
$running = @(
    Get-Process -Name 'DaFeiYi' -ErrorAction SilentlyContinue | Where-Object {
        $_.Path -and $_.Path.StartsWith($targetDir, [System.StringComparison]::OrdinalIgnoreCase)
    }
)
if ($running.Count -gt 0 -and (Test-Path -LiteralPath $targetDir)) {
    throw "DaFeiYi is running from $targetDir. Close it from the tray menu, then rebuild; or build into another folder: build.bat release"
}

$rapidDir = Join-Path $root '.venv\Lib\site-packages\rapidocr_onnxruntime'
if (-not (Test-Path -LiteralPath (Join-Path $rapidDir 'config.yaml'))) {
    throw 'Install requirements-dev.txt in .venv first.'
}
& $py -c "from app.core.ocr import model_status; import sys; sys.exit(0 if model_status()[0] else 1)"
if ($LASTEXITCODE -ne 0) { throw 'Missing OCR models. Run scripts\download_models.bat first.' }

$exclude = @(
    'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets', 'PySide6.QtWebEngineQuick',
    'PySide6.QtQml', 'PySide6.QtQuick', 'PySide6.QtQuickWidgets', 'PySide6.QtMultimedia',
    'PySide6.QtMultimediaWidgets', 'PySide6.QtCharts', 'PySide6.QtDataVisualization',
    'PySide6.Qt3DCore', 'PySide6.Qt3DRender', 'PySide6.QtBluetooth', 'PySide6.QtNfc',
    'PySide6.QtPositioning', 'PySide6.QtSensors', 'PySide6.QtSerialPort', 'PySide6.QtTest',
    'PySide6.QtSql', 'PySide6.QtDesigner', 'PySide6.QtHelp', 'PySide6.QtNetworkAuth',
    'PySide6.QtPdf', 'PySide6.QtPdfWidgets', 'PySide6.QtRemoteObjects', 'PySide6.QtScxml',
    'PySide6.QtStateMachine', 'PySide6.QtSpatialAudio', 'PySide6.QtTextToSpeech',
    'tkinter', 'matplotlib', 'pandas', 'scipy', 'pytest', 'IPython', 'torch', 'transformers'
)
$excludeArgs = @()
foreach ($module in $exclude) { $excludeArgs += @('--exclude-module', $module) }

Write-Output ("Starting PyInstaller build into " + $distFull + " ...")
# Avoid picking up conflicting Qt / ICU / OpenSSL binaries from unrelated
# applications on PATH. Limit the change to the build subprocess and restore it.
$savedPath = $env:Path
try {
    $env:Path = "$root\.venv\Scripts;$env:SystemRoot\System32;$env:SystemRoot;$env:SystemRoot\System32\Wbem"
    & $py -m PyInstaller `
        --noconfirm --clean --windowed --name DaFeiYi `
        --distpath $distFull `
        --icon 'app\resources\icon.ico' `
        --add-data 'app\resources;app\resources' `
        --add-data "$rapidDir\config.yaml;rapidocr_onnxruntime" `
        --collect-submodules rapidocr_onnxruntime `
        --collect-submodules edge_tts `
        --collect-submodules aiohttp `
        --collect-submodules faster_whisper `
        --collect-data faster_whisper `
        --collect-binaries ctranslate2 `
        --collect-binaries av `
        --hidden-import 'pyaudiowpatch' `
        --hidden-import '_portaudiowpatch' `
        --hidden-import 'PIL._tkinter_finder' `
        --hidden-import 'win32com.client' `
        --hidden-import 'pythoncom' `
        --hidden-import 'pywintypes' `
        @excludeArgs `
        'run.py'
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed (exit $LASTEXITCODE)" }
}
finally {
    $env:Path = $savedPath
}

$exe = Join-Path $targetDir 'DaFeiYi.exe'
if (-not (Test-Path $exe)) { throw "Build output not found: $exe" }
foreach ($notice in @('LICENSE', 'THIRD_PARTY_NOTICES.md')) {
    Copy-Item -LiteralPath (Join-Path $root $notice) -Destination $targetDir -Force
}
Write-Output ''
Write-Output ("Build complete: " + $exe)
$total = (Get-ChildItem $targetDir -Recurse -File | Measure-Object -Property Length -Sum).Sum
Write-Output ("Output size: " + [math]::Round($total / 1MB, 1) + " MB")
