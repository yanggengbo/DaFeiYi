#Requires -Version 5.1
# 从 scripts\build.bat 的输出制作本地 Release 资产。不会发布。
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$source = Join-Path $root 'dist\DaFeiYi'
$out = Join-Path $root 'release'
$code = Get-Content -LiteralPath (Join-Path $root 'app\__init__.py') -Raw -Encoding UTF8
if ($code -notmatch '(?m)^__version__\s*=\s*"(\d+\.\d+\.\d+)"') { throw '无法读取应用版本' }
$name = "DaFeiYi-v$($Matches[1])-windows-x64.zip"
foreach ($file in 'DaFeiYi.exe','LICENSE','THIRD_PARTY_NOTICES.md','_internal\app\resources\icon.ico','_internal\app\resources\icon.png') {
    if (-not (Test-Path -LiteralPath (Join-Path $source $file) -PathType Leaf)) {
        throw "缺少 $file，请先执行 scripts\build.bat"
    }
}
foreach ($icon in 'icon.png','icon.ico') {
    $actual = (Get-FileHash -LiteralPath "$source\_internal\app\resources\$icon").Hash
    if ($actual -ne (Get-FileHash -LiteralPath "$root\app\resources\$icon").Hash) {
        throw "图标 $icon 已变化，请重新构建。"
    }
}
$extra = Get-ChildItem -LiteralPath $source -Force | Where-Object {
    $_.Name -notin '_internal','licenses','DaFeiYi.exe','LICENSE','THIRD_PARTY_NOTICES.md'
}
if ($extra) { throw "成品目录含额外文件，请先检查再重新构建。" }
$null = [IO.Directory]::CreateDirectory($out)
$zip = Join-Path $out $name
if ((Test-Path -LiteralPath $zip) -or (Test-Path -LiteralPath "$zip.sha256")) {
    throw "同名资产已存在，请先检查或移出 release 目录。"
}
$upstream = Join-Path $source 'licenses\upstream'
$null = [IO.Directory]::CreateDirectory($upstream)
foreach ($notice in 'Qt-LGPL','Qt-GPL','PaddleOCR','RapidOCR','Silero-VAD','tokenizers','CTranslate2') {
    Copy-Item -LiteralPath "$root\licenses\$notice.txt" -Destination $upstream -Force
}
$python = Join-Path $root '.venv\Scripts\python.exe'
& $python -I "$PSScriptRoot\collect_notices.py"
if ($LASTEXITCODE) { throw '许可清单收集失败，请检查构建环境。' }
Add-Type -AssemblyName System.IO.Compression.FileSystem
[IO.Compression.ZipFile]::CreateFromDirectory($source, $zip, [IO.Compression.CompressionLevel]::Optimal, $true)
$sha = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLowerInvariant()
[IO.File]::WriteAllText("$zip.sha256", "$sha  $name`n", [Text.Encoding]::ASCII)
Write-Host "已生成 $zip 和校验文件。公开分发前请核对第三方组件随包材料。"
