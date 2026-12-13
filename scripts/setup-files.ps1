# 下载、校验和准备一个新版本。所有写入都在临时目录及新版本目录中。
function Save-SetupDownload([string]$Uri, [string]$Path) {
    for ($i = 1; $i -le 3; $i++) {
        try {
            Invoke-WebRequest -Uri $Uri -UseBasicParsing -TimeoutSec 180 -OutFile $Path -UserAgent 'DaFeiYi-Setup'
            return
        } catch {
            if ($i -eq 3) { throw "下载失败，请检查网络后重试。$Uri  $($_.Exception.Message)" }
            Start-Sleep -Seconds ($i * 2)
        }
    }
}

function Assert-FileDigest([string]$Path, [string]$Expected) {
    if ($Expected -notmatch '^[a-fA-F0-9]{64}$' -or (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash -ne $Expected) {
        throw 'SHA-256 校验未通过。已停止安装，请从原发布页重新获取完整文件。'
    }
}

function Get-SidecarDigest([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { throw "缺少校验文件 $Path" }
    $line = (Get-Content -LiteralPath $Path -Encoding UTF8 -Raw).Trim()
    if ($line -notmatch '^([a-fA-F0-9]{64})(?:\s+\*?[^\r\n]+)?$') { throw '校验文件格式错误。' }
    return $Matches[1]
}

function Expand-SetupArchive([string]$Archive, [string]$Target) {
    if (Test-Path -LiteralPath $Target) { throw '解压目标已经存在。' }
    $prefix = [IO.Path]::GetFullPath($Target) + '\'
    $zip = [IO.Compression.ZipFile]::OpenRead($Archive)
    try {
        foreach ($entry in $zip.Entries) {
            $name = $entry.FullName.Replace('/', '\')
            if ($name.Contains(':') -or [IO.Path]::IsPathRooted($name) -or $name.Split('\') -contains '..') {
                throw '安装包包含无效路径。'
            }
            $out = [IO.Path]::GetFullPath([IO.Path]::Combine($Target, $name))
            if (-not $out.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) { throw '安装包路径越界。' }
        }
    } finally { $zip.Dispose() }
    [IO.Compression.ZipFile]::ExtractToDirectory($Archive, $Target)
}

function Find-WindowsRelease([string]$Repo) {
    try {
        $release = Invoke-RestMethod -Uri "https://api.github.com/repos/$Repo/releases/latest" -UseBasicParsing -UserAgent 'DaFeiYi-Setup' -TimeoutSec 12
    } catch {
        Write-Host '暂时没有可用的发布信息，将尝试用源码安装。'
        return
    }
    $tag = [string]$release.tag_name
    if ($tag -cnotmatch '^v(\d+\.\d+\.\d+)$' -or $release.draft -or $release.prerelease) { return }
    $version = $tag.Substring(1)
    $name = "DaFeiYi-$tag-windows-x64.zip"
    $asset = $release.assets | Where-Object { $_.name -ceq $name } | Select-Object -First 1
    if (-not $asset) { return }
    $digest = ''
    if ($asset.digest -match '^sha256:([a-f0-9]{64})$') {
        $digest = $Matches[1]
    } elseif ($release.assets.name -cnotcontains "$name.sha256") {
        throw '发布包缺少 SHA-256 摘要，请检查发布资产，或明确选择 -FromSource。'
    }
    return @{Version=$version; Digest=$digest; Uri="https://github.com/$Repo/releases/download/$tag/$name"}
}

function Get-SourceVersion([string]$Source) {
    $init = Join-Path $Source 'app\__init__.py'
    if (Test-Path -LiteralPath $init -PathType Leaf) {
        $code = Get-Content -LiteralPath $init -Raw -Encoding UTF8
        if ($code -match '(?m)^__version__\s*=\s*"(\d+\.\d+\.\d+)"') { return $Matches[1] }
    }
    throw '请先完整解压仓库源码，并从包含 run.py 的目录运行安装器。'
}

function Get-SetupPlan {
    if ($Package) {
        $path = (Resolve-Path -LiteralPath $Package).ProviderPath
        if ([IO.Path]::GetFileName($path) -notmatch '^DaFeiYi-v(\d+\.\d+\.\d+)-windows-x64\.zip$') {
            throw '本地包名称应为 DaFeiYi-v版本号-windows-x64.zip。'
        }
        $ver = $Matches[1]
        return @{Kind='Binary';Version=$ver;Path=$path;Digest=(Get-SidecarDigest "$path.sha256")}
    }
    if (-not $FromSource) {
        Write-Host "正在查询 $Repository 的最新正式版…"
        $asset = Find-WindowsRelease $Repository
        if ($asset) {
            $asset.Kind = 'Binary'
            return $asset
        }
    }
    $src = $SourceRoot
    if ($Action -eq 'Update' -and -not $FromSource) {
        Write-Host '正在获取仓库默认分支的最新源码…'
        Save-SetupDownload "https://api.github.com/repos/$Repository/zipball" "$scratch\source.zip"
        Expand-SetupArchive "$scratch\source.zip" "$scratch\source"
        $folders = @(Get-ChildItem -LiteralPath "$scratch\source" -Directory)
        if ($folders.Count -ne 1) { throw '源码压缩包目录结构不正确。' }
        $src = $folders[0].FullName
    }
    return @{Kind='Source';Version=(Get-SourceVersion $src);Source=$src}
}

function Install-ReleaseFiles($Plan, [string]$Dir) {
    $path = $Plan.Path
    if (-not $path) {
        $path = Join-Path $scratch 'release.zip'
        if (-not $Plan.Digest) {
            Save-SetupDownload ($Plan.Uri + '.sha256') "$path.sha256"
            $Plan.Digest = Get-SidecarDigest "$path.sha256"
        }
        Write-Host '正在下载 Windows 成品包…'
        Save-SetupDownload $Plan.Uri $path
    }
    Assert-FileDigest $path $Plan.Digest
    Write-Host '成品包校验通过，正在解压…'
    Expand-SetupArchive $path "$Dir\package"
    foreach ($file in 'DaFeiYi.exe','_internal\app\resources\icon.ico','_internal\app\resources\icon.png','LICENSE','THIRD_PARTY_NOTICES.md') {
        if (-not (Test-Path -LiteralPath "$Dir\package\DaFeiYi\$file" -PathType Leaf)) { throw "成品包缺少 $file" }
    }
}

function Find-Python312 {
    # 避免无 Python 时触发 Microsoft Store 占位程序。
    $probe = 'import sys,struct,venv,ensurepip;sys.exit(0 if sys.version_info[:2]==(3,12) and struct.calcsize(chr(80))==8 else 1)'
    foreach ($name in 'py.exe','python.exe') {
        $cmd = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if (-not $cmd -or ($name -eq 'python.exe' -and $cmd.Source -like '*\WindowsApps\*')) { continue }
        $arguments = @()
        if ($name -eq 'py.exe') { $arguments += '-3.12' }
        try {
            & $cmd.Source @arguments -I -c $probe 2>$null
            if ($LASTEXITCODE -eq 0) { return @{Exe=$cmd.Source;Args=$arguments} }
        } catch { continue }
    }
}

function Install-SourceFiles($Plan, [string]$Dir) {
    $src = $Plan.Source
    Write-Host '正在准备源码与运行环境…'
    foreach ($name in 'run.py','requirements.txt','LICENSE','THIRD_PARTY_NOTICES.md') {
        Copy-Item -LiteralPath (Join-Path $src $name) -Destination $Dir
    }
    if (Test-Path -LiteralPath "$src\licenses") {
        $null = [IO.Directory]::CreateDirectory("$Dir\licenses")
        foreach ($name in 'Qt-LGPL','Qt-GPL','RapidOCR','PaddleOCR','Silero-VAD','CTranslate2','tokenizers') {
            Copy-Item -LiteralPath "$src\licenses\$name.txt" -Destination "$Dir\licenses"
        }
    }
    # 只安装运行文件。跳过下载目录已有的缓存、权重、私有配置和开发工具。
    $appRoot = Join-Path $src 'app'
    $files = Get-ChildItem -LiteralPath $appRoot -Recurse -File | Where-Object {
        $_.Extension -eq '.py' -or $_.FullName.Substring($appRoot.Length) -match '^\\resources\\(icon\.(png|ico)|pet\\default\\(manifest\.json|sprites\\[^\\]+\.png))$'
    }
    foreach ($item in $files) {
        $target = Join-Path $Dir $item.FullName.Substring($src.Length + 1)
        $null = [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($target))
        Copy-Item -LiteralPath $item.FullName -Destination $target
    }
    $null = [IO.Directory]::CreateDirectory("$Dir\scripts")
    Copy-Item -LiteralPath "$src\scripts\download_models.ps1" -Destination "$Dir\scripts"
    $runtime = $null
    if (-not $PrivatePython) { $runtime = Find-Python312 }
    if (-not $runtime) {
        Write-Host '正在获取独立的 Python 3.12.10 x64，仅供本版本使用…'
        $archive = Join-Path $scratch 'python.zip'
        Save-SetupDownload 'https://api.nuget.org/v3-flatcontainer/python/3.12.10/python.3.12.10.nupkg' $archive
        Assert-FileDigest $archive '0EB85C2DFCCCCF1B17352DE4C397F69194035B7D37149EACC16F1147D93DE3B8'
        Expand-SetupArchive $archive "$Dir\runtime"
        $runtime = @{Exe="$Dir\runtime\tools\python.exe";Args=@()}
    }
    $baseArgs = $runtime.Args
    & $runtime.Exe @baseArgs -I -m venv "$Dir\.venv"
    if ($LASTEXITCODE -ne 0) { throw '创建 Python 环境失败。可加 -FromSource -PrivatePython 重试。' }
    $py = "$Dir\.venv\Scripts\python.exe"
    Write-Host '正在安装依赖，初次下载需要几分钟…'
    & $py -I -m pip install --quiet --no-input --disable-pip-version-check --only-binary=:all: --timeout 45 --retries 3 --progress-bar off -r "$Dir\requirements.txt"
    if ($LASTEXITCODE -ne 0) { throw '依赖安装失败，请检查 PyPI 连接和可用空间，再重试。' }
    & $py -I -m pip check
    if ($LASTEXITCODE -ne 0) { throw '依赖检查失败。' }
    & "$Dir\scripts\download_models.ps1"
    & $py -I -c 'import av,ctranslate2,rapidocr_onnxruntime,faster_whisper,edge_tts,pyaudiowpatch'
    if ($LASTEXITCODE -ne 0) { throw '运行库加载失败，请检查 Windows x64 运行环境。' }
}
