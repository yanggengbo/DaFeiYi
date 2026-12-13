#Requires -Version 5.1
# 大肥译按当前用户安装。每次构建独立版本，自检成功后切换快捷方式。
[CmdletBinding()]
param(
    [ValidateSet('Install','Update','Check','Uninstall')][string]$Action = 'Install',
    [string]$Repository,
    [switch]$FromSource,
    [switch]$PrivatePython,
    [string]$Package,
    [switch]$NoLaunch,
    [switch]$Unattended,
    [string]$SandboxRoot
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$SourceRoot = Split-Path -Parent $PSScriptRoot
. "$PSScriptRoot\setup-files.ps1"
. "$PSScriptRoot\setup-shell.ps1"

function Invoke-Setup {
    if ($env:OS -ne 'Windows_NT' -or -not [Environment]::Is64BitOperatingSystem -or
        [Environment]::OSVersion.Version.Major -lt 10 -or
        ($env:PROCESSOR_ARCHITECTURE -ne 'AMD64' -and $env:PROCESSOR_ARCHITEW6432 -ne 'AMD64')) {
        throw '需要 Windows 10/11 x64。'
    }
    if ($Package -and ($FromSource -or $PrivatePython)) { throw '-Package 与源码安装选项不能同时使用。' }
    if ($PrivatePython) { $FromSource = $true }
    $env:PYTHONUTF8 = '1'
    $env:PYTHONNOUSERSITE = '1'
    $env:PYTHONPATH = $null
    $env:PYTHONHOME = $null
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $shell = New-Object -ComObject WScript.Shell
    if ($SandboxRoot) {
        $SandboxRoot = [IO.Path]::GetFullPath($SandboxRoot)
        $env:APPDATA = Join-Path $SandboxRoot 'AppData'
        $homeDir = Join-Path $SandboxRoot 'Programs\DaFeiYi'
        $desktop = Join-Path $SandboxRoot 'Desktop'
        $menu = Join-Path $SandboxRoot 'Menu\DaFeiYi'
        $null = [IO.Directory]::CreateDirectory($desktop)
        Write-Host "隔离验证目录 $SandboxRoot"
    } else {
        $homeDir = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'Programs\DaFeiYi'
        $desktop = [Environment]::GetFolderPath('DesktopDirectory')
        $menu = Join-Path ([Environment]::GetFolderPath('Programs')) '大肥译 DaFeiYi'
    }
    $stateFile = Join-Path $homeDir 'install.json'
    $old = $null
    if (Test-Path -LiteralPath $homeDir) {
        Assert-RealDirectory $homeDir
        if (Test-Path -LiteralPath $stateFile -PathType Leaf) {
            $old = Get-ManagedLayout (Get-Content -LiteralPath $stateFile -Raw -Encoding UTF8 | ConvertFrom-Json)
        } elseif (Get-ChildItem -LiteralPath $homeDir -Force) {
            throw "安装目录已有其他文件，未改动。请检查 $homeDir"
        }
    }
    if ($Action -ne 'Install' -and -not $old) {
        if ($Action -eq 'Uninstall') { Write-Host '没有本安装器管理的版本。'; return }
        throw '尚未安装，请先运行 install.bat。'
    }
    if ($Action -eq 'Uninstall') {
        if (-not $Unattended -and (Read-Host '将移除大肥译程序和快捷方式，保留个人数据。确认卸载请输入 Y') -ne 'Y') {
            Write-Host '已取消卸载。'
            return
        }
        Assert-AppClosed $old
        Remove-ManagedVersion $old
        Remove-ManagedLinks $old
        Sync-OwnedStartup $old $null
        Remove-Item -LiteralPath $stateFile
        if (-not (Get-ChildItem -LiteralPath $homeDir -Force)) { [IO.Directory]::Delete($homeDir) }
        Write-Host '卸载完成。配置、历史、已下载的字幕模型与用户素材均保留在 %APPDATA%\DaFeiYi。'
        return
    }
    if ($Action -eq 'Check') {
        Test-ManagedApp $old
        foreach ($entry in (Get-ManagedLinks $old)) {
            if (-not (Test-OurLink $entry) -or ($shell.CreateShortcut($entry.Path).IconLocation -replace ',\s*0$', '') -ne $old.Icon) { throw "快捷方式缺失或已更改。$($entry.Path)" }
        }
        Write-Host "安装验证通过 v$($old.Record.version) [$($old.Record.kind)] $($old.Base)"
        return
    }
    if (-not $Repository) {
        if ($old) { $Repository = $old.Record.repository } else { $Repository = 'yanggengbo/DaFeiYi' }
    }
    if ($Repository -notmatch '^[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*$') {
        throw '仓库名应为 GitHub 用户名/仓库名。'
    }
    Assert-AppClosed $old
    $plan = Get-SetupPlan
    if ($old -and ([version]$plan.Version -lt [version]$old.Record.version)) {
        throw '目标版本低于已安装版本。为避免降级，操作已取消。'
    }
    if ($old -and $Action -eq 'Update' -and $plan.Kind -eq 'Binary' -and -not $Package -and
        $old.Record.kind -eq 'Binary' -and $old.Record.version -eq $plan.Version -and $old.Record.repository -eq $Repository) {
        Test-ManagedApp $old
        Write-Host '已经是最新正式版。'
        Start-ManagedApp $old
        return
    }
    $null = [IO.Directory]::CreateDirectory($homeDir)
    $slot = 'v-' + [Guid]::NewGuid().ToString('N').Substring(0,12)
    $record = [ordered]@{
        product='DaFeiYi-Setup-1';slot=$slot;kind=$plan.Kind;version=$plan.Version
        desktop=(Get-DesktopName $old);repository=$Repository
    }
    $dir = Join-Path $homeDir $slot
    $null = New-Item -Path $dir -ItemType Directory
    [IO.File]::WriteAllText("$dir\.dafeiyi-owned", $slot)
    $next = Get-ManagedLayout $record
    $pending = Join-Path $homeDir "$slot.json"
    $switching = $false
    $committed = $false
    $savedLinks = @{}
    try {
        Write-Host "准备安装大肥译 v$($plan.Version)"
        if ($plan.Kind -eq 'Binary') { Install-ReleaseFiles $plan $dir }
        else { Install-SourceFiles $plan $dir }
        $null = [IO.Directory]::CreateDirectory("$dir\scripts")
        foreach ($file in 'setup.ps1','setup-files.ps1','setup-shell.ps1') {
            Copy-Item -LiteralPath (Join-Path $PSScriptRoot $file) -Destination "$dir\scripts"
        }
        Test-ManagedApp $next
        Assert-AppClosed $old
        [IO.File]::WriteAllText($pending, ($record | ConvertTo-Json), [Text.Encoding]::UTF8)
        foreach ($entry in (Get-ManagedLinks $old)) {
            if (Test-OurLink $entry) { $savedLinks[$entry.Path] = [IO.File]::ReadAllBytes($entry.Path) }
        }
        $switching = $true
        Set-ManagedLinks $next $old
        Sync-OwnedStartup $old $next
        if ($old) { [IO.File]::Replace($pending, $stateFile, [NullString]::Value) }
        else { [IO.File]::Move($pending, $stateFile) }
        $committed = $true
    } finally {
        if (-not $committed) {
            if ($switching) {
                Remove-ManagedLinks $next
                foreach ($linkPath in $savedLinks.Keys) {
                    $null = [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($linkPath))
                    [IO.File]::WriteAllBytes($linkPath, $savedLinks[$linkPath])
                }
                if ($old) { Sync-OwnedStartup $next $old }
            }
            if (Test-Path -LiteralPath $pending) { Remove-Item -LiteralPath $pending }
            Remove-ManagedVersion $next
        }
    }
    if ($old) {
        try { Remove-ManagedVersion $old }
        catch { Write-Warning "新版安装成功，旧版目录未能清理。$($old.Dir)" }
    }
    Start-ManagedApp $next
}

$exitCode = 0
$lock = $null
$locked = $false
$scratch = $null
try {
    $lock = [Threading.Mutex]::new($false, 'Local\DaFeiYi.Setup')
    try { $locked = $lock.WaitOne(0) } catch [Threading.AbandonedMutexException] { $locked = $true }
    if (-not $locked) { throw '已有安装或更新任务正在运行，请稍后重试。' }
    $tempBase = [IO.Path]::GetTempPath()
    $scratch = Join-Path $tempBase ('DFY-' + [Guid]::NewGuid().ToString('N'))
    $null = New-Item -ItemType Directory -Path $scratch
    Invoke-Setup
} catch {
    $exitCode = 1
    Write-Host "操作未完成。$($_.Exception.Message)" -ForegroundColor Red
    Write-Host "位置 $($_.InvocationInfo.ScriptName) 第 $($_.InvocationInfo.ScriptLineNumber) 行"
    Write-Host '可在仓库的 docs/INSTALL.md 查看排错方法。'
} finally {
    if ($scratch -and (Test-Path -LiteralPath $scratch)) {
        try {
            $full = (Resolve-Path -LiteralPath $scratch).ProviderPath
            if ($full -eq $scratch -and [IO.Path]::GetDirectoryName($full) -eq $tempBase.TrimEnd('\') -and
                [IO.Path]::GetFileName($full) -match '^DFY-[a-f0-9]{32}$') {
                Assert-RealDirectory $full
                Remove-Item -LiteralPath $full -Recurse -Force
            }
        } catch { Write-Warning "安装临时文件未能清理。$scratch" }
    }
    if ($locked) { $lock.ReleaseMutex() }
    if ($lock) { $lock.Dispose() }
}
if (-not $Unattended) { $null = Read-Host '按回车键关闭窗口' }
exit $exitCode
