# Copy the three original models from the installed wheel. No network required.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $py)) {
    throw 'Missing .venv. Install requirements.txt first (see README.md).'
}

# Keep Windows paths inside Python, including non-ASCII user and project names.
Push-Location -LiteralPath $root
try {
    @"
from importlib.util import find_spec
from pathlib import Path
from shutil import copyfile
from app.core.ocr import DEFAULT_DET, DEFAULT_CLS, DEFAULT_REC, models_dir

spec = find_spec('rapidocr_onnxruntime')
if not spec or not spec.origin:
    raise SystemExit('rapidocr-onnxruntime is missing. Install requirements.txt first.')
src = Path(spec.origin).parent / 'models'
dst = models_dir()
dst.mkdir(parents=True, exist_ok=True)
for name in (DEFAULT_DET, DEFAULT_CLS, DEFAULT_REC):
    model = src / name
    if not model.is_file():
        raise SystemExit('Missing RapidOCR model in wheel: ' + name)
    copyfile(model, dst / name)
    print('OCR model ready: ' + name)
"@ | & $py -
    if ($LASTEXITCODE -ne 0) { throw 'Failed to prepare OCR models.' }
}
finally {
    Pop-Location
}
