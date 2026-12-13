# 让 AI 安装大肥译

把 GitHub 项目链接和下面这句话发给有权操作你电脑的 AI 即可。

> 请把这个项目安装到我的 Windows 电脑上，创建桌面快捷方式，检查通过后启动。保留我原来的配置。

仅有聊天或网页浏览能力的助手无法直接操作本机。此时可以用 [双击安装](INSTALL.md)。

## 给安装助手的流程

### 1. 获取完整项目

在目标 Windows 10/11 x64 桌面的本地终端工作。核对用户指定的仓库和分支。如果已经有可信的本地源码，可直接进入根目录。以下示例适用于公开仓库的默认分支，无需 Git。其他仓库要把 `$repository` 替换为用户所给的 `owner/repo`，不能从不相关的仓库安装。

```powershell
$ErrorActionPreference = 'Stop'
$repository = 'yanggengbo/DaFeiYi'
$temp = Join-Path $env:TEMP ('DFY-src-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $temp | Out-Null
Invoke-WebRequest -UseBasicParsing -Uri "https://api.github.com/repos/$repository/zipball" -UserAgent 'DaFeiYi-Setup' -OutFile "$temp\source.zip"
Expand-Archive -LiteralPath "$temp\source.zip" -DestinationPath "$temp\source"
$folders = @(Get-ChildItem -LiteralPath "$temp\source" -Directory)
if ($folders.Count -ne 1) { throw '请检查下载的仓库内容' }
Set-Location -LiteralPath $folders[0].FullName
```

检查 [入口](../install.bat)、[安装流程](../scripts/setup.ps1)、[下载与校验](../scripts/setup-files.ps1) 和 [快捷方式管理](../scripts/setup-shell.ps1)。如果目标系统不支持、用户设备不可访问或终端需要批准，请如实说明进度。不要代替用户修改系统安全策略。

### 2. 安装并验证

```powershell
.\install.bat -Unattended -Repository $repository
if ($LASTEXITCODE -ne 0) { throw '大肥译安装未完成，请查看上方输出' }
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup.ps1 -Action Check -Unattended
if ($LASTEXITCODE -ne 0) { throw '安装验证未通过' }
```

直接在已有的本地源码目录运行时，先设置 `$repository`。安装后默认启动并留在系统托盘。仅安装或不在交互桌面会话时，加 `-NoLaunch`，不要把自检通过描述为窗口已打开。用户指定仅用当前源码、特定分支或标签时，先取得该版本并加 `-FromSource`，避免安装其他正式版本。

安装器将程序放在当前用户的应用目录，会建立桌面和开始菜单入口。只在用户明确要求更新或卸载时运行相应操作。`-Unattended` 用于跳过交互提示，卸载时也会跳过确认。

### 3. 异常处理和交付

- 下载不通时先核对网络及仓库路径。没有发布资产时，安装器会尝试使用源码。不要绕过校验错误，或改用陌生网盘的 EXE。
- 本机 Python 不完整时可运行 `.\install.bat -FromSource -PrivatePython -Unattended -Repository $repository`。不要卸载已有 Python 或改全局 PATH。
- 看到“仍在运行”时请用户保存工作并从托盘退出。不要强制结束其他 Python 进程。
- 报告实际版本、安装方式、快捷方式位置、自检结果与启动状态。指出快捷键 `Ctrl+Alt+D`，提醒默认使用 MyMemory 在线翻译。用户无需提供 API 密钥。下载直播识别模型、启用在线朗读和配置自有服务由用户另行选择。
- 无法访问本机时，提供 [手动安装说明](INSTALL.md)。不要在云端或沙箱完成一次安装就声称已装到用户电脑。

[返回首页](../README.md)
