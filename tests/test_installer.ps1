#Requires -Version 5.1
# 独立安装测试。所有安装入口都传入 SandboxRoot，不操作真实桌面和开机启动项。
param([string]$Package, [switch]$IncludeSource, [switch]$PrivatePython)
$ErrorActionPreference = 'Stop'
$SourceRoot = Split-Path -Parent $PSScriptRoot
$setup = Join-Path $SourceRoot 'scripts\setup.ps1'
$ps = "$env:WINDIR\System32\WindowsPowerShell\v1.0\powershell.exe"
$box = Join-Path ([IO.Path]::GetTempPath()) ('DFY test 测试-' + [Guid]::NewGuid().ToString('N').Substring(0,8))
$root = Join-Path $box 'Programs\DaFeiYi'
$desktop = Join-Path $box 'Desktop'
$state = Join-Path $root 'install.json'
$shell = New-Object -ComObject WScript.Shell

function Assert-SetupCondition($Ok, [string]$Message) {
    if (-not $Ok) { throw $Message }
}

function Test-ReleaseSelection {
    . "$SourceRoot\scripts\setup-files.ps1"
    $Action = 'Install'
    $Package = ''
    $Repository = 'example/DaFeiYi'
    $version = Get-SourceVersion $SourceRoot
    $FromSource = $false
    function Invoke-RestMethod {
        if ($none) { throw '模拟仓库还没有 Release' }
        return @{tag_name="v$version";assets=@(@{name="DaFeiYi-v$version-windows-x64.zip";digest=('sha256:' + 'a'*64)})}
    }
    $none = $false
    $plan = Get-SetupPlan
    Assert-SetupCondition ($plan.Kind -eq 'Binary' -and $plan.Digest -eq ('a'*64)) '应选择正式版'
    $none = $true
    $plan = Get-SetupPlan
    Assert-SetupCondition ($plan.Kind -eq 'Source' -and $plan.Source -eq $SourceRoot) '应回退到本地源码'
}

function Test-InstalledLayout {
    & $ps -NoProfile -ExecutionPolicy Bypass -File $setup -Action Check -SandboxRoot $box -Unattended
    Assert-SetupCondition ($LASTEXITCODE -eq 0) '自检失败'
    $link = $shell.CreateShortcut("$desktop\大肥译 (GitHub).lnk")
    $icon = ($link.IconLocation -replace ',\s*0$','')
    Assert-SetupCondition ($link.TargetPath.StartsWith($root) -and (Test-Path -LiteralPath $link.TargetPath)) '快捷方式目标错误'
    Assert-SetupCondition ((Get-FileHash -LiteralPath $icon).Hash -eq (Get-FileHash -LiteralPath "$SourceRoot\app\resources\icon.ico").Hash) '快捷方式图标与项目不符'
}

Test-ReleaseSelection
Write-Host 'Release 选择和无 Release 回退测试通过。'
if (-not $Package -and -not $IncludeSource) { return }
$null = [IO.Directory]::CreateDirectory($desktop)
$null = [IO.Directory]::CreateDirectory("$box\AppData\DaFeiYi")
[IO.File]::WriteAllText("$box\AppData\DaFeiYi\config.json",'{"example":true}')
$other = $shell.CreateShortcut("$desktop\大肥译.lnk")
$other.TargetPath = $ps
$other.Save()
$otherHash = (Get-FileHash -LiteralPath "$desktop\大肥译.lnk").Hash
if ($IncludeSource) {
    $options = @('-FromSource')
    if ($PrivatePython) { $options += '-PrivatePython' }
    & "$SourceRoot\install.bat" -SandboxRoot "$box" -Unattended @options
    Assert-SetupCondition ($LASTEXITCODE -eq 0) '源码安装失败'
    Test-InstalledLayout
}
if ($Package) {
    $Package = (Resolve-Path -LiteralPath $Package).ProviderPath
    & "$SourceRoot\install.bat" -SandboxRoot "$box" -Unattended -Package "$Package"
    Assert-SetupCondition ($LASTEXITCODE -eq 0) '成品安装失败'
    Test-InstalledLayout
    $before = (Get-Content -LiteralPath $state -Raw -Encoding UTF8 | ConvertFrom-Json).slot
    $bad = Join-Path $box ([IO.Path]::GetFileName($Package))
    [IO.File]::WriteAllText($bad,'corrupted')
    Copy-Item -LiteralPath "$Package.sha256" -Destination "$bad.sha256"
    Write-Host '验证损坏包被拒绝，下一次操作应报告校验失败。'
    & "$SourceRoot\update.bat" -SandboxRoot "$box" -Unattended -Package "$bad"
    Assert-SetupCondition ($LASTEXITCODE -ne 0) '损坏的包被接受'
    Assert-SetupCondition ((Get-Content -LiteralPath $state -Raw -Encoding UTF8 | ConvertFrom-Json).slot -eq $before) '旧版本丢失'
    Test-InstalledLayout
    & "$SourceRoot\update.bat" -SandboxRoot "$box" -Unattended -Package "$Package"
    Assert-SetupCondition ($LASTEXITCODE -eq 0 -and -not (Test-Path -LiteralPath "$root\$before")) '更新未能切换版本'
    Test-InstalledLayout
}
$active = (Get-Content -LiteralPath $state -Raw -Encoding UTF8 | ConvertFrom-Json).slot
& $ps -NoProfile -ExecutionPolicy Bypass -File "$root\$active\scripts\setup.ps1" -Action Uninstall -SandboxRoot $box -Unattended
Assert-SetupCondition ($LASTEXITCODE -eq 0 -and -not (Test-Path -LiteralPath $root)) '卸载失败'
Assert-SetupCondition (-not (Test-Path -LiteralPath "$desktop\大肥译 (GitHub).lnk")) '残留快捷方式'
Assert-SetupCondition ($otherHash -eq (Get-FileHash -LiteralPath "$desktop\大肥译.lnk").Hash) '其他应用的快捷方式被修改'
Assert-SetupCondition ([IO.File]::ReadAllText("$box\AppData\DaFeiYi\config.json") -ceq '{"example":true}') '用户资料被修改'
$checked = (Resolve-Path -LiteralPath $box).ProviderPath
if ($checked -eq $box -and [IO.Path]::GetDirectoryName($checked) -eq [IO.Path]::GetTempPath().TrimEnd('\') -and
    [IO.Path]::GetFileName($checked) -match '^DFY test 测试-[a-f0-9]{8}$' -and
    -not (Get-ChildItem -LiteralPath $checked -Force -Recurse -Attributes ReparsePoint)) {
    Remove-Item -LiteralPath $checked -Force -Recurse
}
Write-Host 'INSTALLER_TEST_PASS'
