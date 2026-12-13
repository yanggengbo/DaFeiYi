# 只维护本安装器拥有的程序目录、快捷方式与开机启动项。
function Assert-RealDirectory([string]$Path) {
    if (-not [IO.Directory]::Exists($Path) -or
        ([IO.File]::GetAttributes($Path) -band [IO.FileAttributes]::ReparsePoint)) {
        throw "目录不存在或为重定向链接，已停止操作。$Path"
    }
}

function Get-ManagedLayout($Record) {
    if ($Record.product -cne 'DaFeiYi-Setup-1' -or $Record.slot -cnotmatch '^v-[a-f0-9]{12}$' -or
        $Record.kind -notin 'Binary','Source' -or $Record.version -notmatch '^\d+\.\d+\.\d+$') {
        throw '安装记录异常，未改动原目录。'
    }
    $dir = Join-Path $homeDir $Record.slot
    Assert-RealDirectory $dir
    if ([IO.File]::ReadAllText("$dir\.dafeiyi-owned") -cne $Record.slot) { throw '目录标识与安装记录不符。' }
    if ($Record.kind -eq 'Binary') {
        $base = "$dir\package\DaFeiYi"
        $exe = "$base\DaFeiYi.exe"
        $icon = "$base\_internal\app\resources\icon.ico"
        $arguments = ''
        $console = $exe
    } else {
        $base = $dir
        $exe = "$dir\.venv\Scripts\pythonw.exe"
        $console = "$dir\.venv\Scripts\python.exe"
        $arguments = '"' + "$dir\run.py" + '"'
        $icon = "$dir\app\resources\icon.ico"
    }
    $login = ('"' + $exe + '" ' + $arguments).TrimEnd()
    return @{Dir=$dir;Base=$base;Exe=$exe;Console=$console;Args=$arguments;Icon=$icon;Login=$login;Record=$Record}
}

function Remove-ManagedVersion($Layout) {
    Assert-RealDirectory $homeDir
    $checked = Get-ManagedLayout $Layout.Record
    $dir = [IO.Path]::GetFullPath($checked.Dir)
    if ($dir -ne $Layout.Dir -or [IO.Path]::GetDirectoryName($dir) -ne $homeDir) {
        throw '不能清理安装目录之外的文件。'
    }
    $links = Get-ChildItem -LiteralPath $dir -Force -Recurse -Attributes ReparsePoint | Select-Object -First 1
    if ($links) { throw "版本目录中存在链接，暂不清理。$dir" }
    Remove-Item -LiteralPath $dir -Recurse -Force
}

function Test-ManagedApp($Layout) {
    Write-Host '正在检查应用、OCR 模型和桌宠资源…'
    foreach ($path in $Layout.Console,$Layout.Exe,$Layout.Icon) {
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "安装文件不完整。$path" }
    }
    $savedData = $env:APPDATA
    $savedTemp = $env:TEMP
    $savedTmp = $env:TMP
    try {
        # 自检不读取或迁移真实用户资料。
        $env:APPDATA = "$scratch\profile"
        $env:TEMP = $scratch
        $env:TMP = $scratch
        $argsText = ($Layout.Args + ' --selftest').Trim()
        $p = Start-Process -FilePath $Layout.Console -ArgumentList $argsText -WorkingDirectory $Layout.Base -WindowStyle Hidden -PassThru
        if (-not $p.WaitForExit(90000)) {
            $p.Kill()
            throw '本次自检超时。'
        }
        if ($p.ExitCode -ne 0) { throw "程序自检失败，退出码 $($p.ExitCode)。请确认运行库和安装文件完整。" }
    } finally {
        $env:APPDATA = $savedData
        $env:TEMP = $savedTemp
        $env:TMP = $savedTmp
    }
    Write-Host '程序自检通过。' -ForegroundColor Green
}

function Assert-AppClosed($Layout) {
    if (-not $Layout) { return }
    $busy = Get-Process -Name DaFeiYi,python,pythonw -ErrorAction SilentlyContinue | Where-Object {
        $_.Path -and $_.Path.StartsWith($Layout.Dir + '\', [StringComparison]::OrdinalIgnoreCase)
    }
    if ($busy) { throw '大肥译仍在运行，请先右键托盘里的头像并选择「退出」，然后重试。' }
}

function Get-ManagedLinks($Layout) {
    if (-not $Layout) { return }
    $app = @{Target=$Layout.Exe;Args=$Layout.Args;Working=$Layout.Base}
    if ($Layout.Record.desktop -in '大肥译.lnk','大肥译 (GitHub).lnk') {
        $app + @{Path=(Join-Path $desktop $Layout.Record.desktop)}
    }
    $app + @{Path=(Join-Path $menu '大肥译.lnk')}
    foreach ($item in @(@('Update','更新大肥译'),@('Uninstall','卸载大肥译'))) {
        $params = '-NoLogo -NoProfile -ExecutionPolicy Bypass -File "' + $Layout.Dir + '\scripts\setup.ps1" -Action ' + $item[0]
        if ($SandboxRoot) { $params += ' -SandboxRoot "' + $SandboxRoot + '"' }
        @{
            Path=(Join-Path $menu ($item[1] + '.lnk'))
            Target="$env:WINDIR\System32\WindowsPowerShell\v1.0\powershell.exe"
            Args=$params
            Working=[IO.Path]::GetDirectoryName($homeDir)
        }
    }
}

function Test-OurLink($Entry) {
    if (-not $Entry -or -not (Test-Path -LiteralPath $Entry.Path -PathType Leaf)) { return $false }
    $link = $shell.CreateShortcut($Entry.Path)
    return ($link.TargetPath -eq $Entry.Target -and $link.Arguments -eq $Entry.Args)
}

function Get-DesktopName($Previous) {
    $previousLinks = @(Get-ManagedLinks $Previous)
    foreach ($name in '大肥译.lnk','大肥译 (GitHub).lnk') {
        $path = Join-Path $desktop $name
        $prior = $previousLinks | Where-Object { $_.Path -eq $path }
        if (-not (Test-Path -LiteralPath $path) -or (Test-OurLink $prior)) { return $name }
    }
    Write-Warning '两个桌面快捷方式名称都被占用，已保留原文件，请从开始菜单启动。'
    return ''
}

function Set-ManagedLinks($Layout, $Previous) {
    $oldLinks = @(Get-ManagedLinks $Previous)
    $newLinks = @(Get-ManagedLinks $Layout)
    $null = [IO.Directory]::CreateDirectory($menu)
    foreach ($entry in $newLinks) {
        $prior = $oldLinks | Where-Object { $_.Path -eq $entry.Path }
        if ((Test-Path -LiteralPath $entry.Path) -and -not (Test-OurLink $prior)) {
            throw "已存在其他快捷方式，未覆盖。$($entry.Path)"
        }
    }
    foreach ($entry in $newLinks) {
        $link = $shell.CreateShortcut($entry.Path)
        $link.TargetPath = $entry.Target
        $link.Arguments = $entry.Args
        $link.WorkingDirectory = $entry.Working
        $link.Description = '大肥译 DaFeiYi'
        $link.IconLocation = $Layout.Icon + ',0'
        $link.Save()
        if (-not (Test-OurLink $entry)) { throw "快捷方式验证失败。$($entry.Path)" }
    }
    foreach ($entry in $oldLinks) {
        if ($entry.Path -notin $newLinks.Path -and (Test-OurLink $entry)) {
            Remove-Item -LiteralPath $entry.Path
        }
    }
}

function Remove-ManagedLinks($Layout) {
    foreach ($entry in (Get-ManagedLinks $Layout)) {
        if (Test-OurLink $entry) { Remove-Item -LiteralPath $entry.Path }
    }
    if ((Test-Path -LiteralPath $menu) -and -not (Get-ChildItem -LiteralPath $menu -Force)) {
        [IO.Directory]::Delete($menu)
    }
}

function Sync-OwnedStartup($Previous, $Next) {
    if ($SandboxRoot -or -not $Previous) { return }
    $key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
    $value = Get-ItemPropertyValue -LiteralPath $key -Name DaFeiYi -ErrorAction SilentlyContinue
    if ($value -ne $Previous.Login) { return }
    if ($Next) {
        Set-ItemProperty -LiteralPath $key -Name DaFeiYi -Value $Next.Login
    } else {
        Remove-ItemProperty -LiteralPath $key -Name DaFeiYi
    }
}

function Start-ManagedApp($Layout) {
    Write-Host "已安装 v$($Layout.Record.version) [$($Layout.Record.kind)]"
    Write-Host "程序目录 $($Layout.Base)"
    Write-Host "开始菜单 $menu"
    if ($Layout.Record.desktop) { Write-Host "桌面快捷方式 $(Join-Path $desktop $Layout.Record.desktop)" }
    if ($NoLaunch -or $SandboxRoot) { return }
    $start = @{FilePath=$Layout.Exe;WorkingDirectory=$Layout.Base;PassThru=$true}
    if ($Layout.Args) { $start.ArgumentList = $Layout.Args }
    $proc = Start-Process @start
    if ($proc.WaitForExit(2500)) { throw "应用启动后提前退出，请从开始菜单重试。退出码 $($proc.ExitCode)" }
    Write-Host '大肥译已启动。双击托盘里的蓝白头像打开设置，选中文本后按 Ctrl+Alt+D 翻译。'
    Write-Host '默认在线翻译会把原文发往 MyMemory。无需填写 API Key。'
}
