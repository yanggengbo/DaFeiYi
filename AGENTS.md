# 大肥译（DaFeiYi）安装入口

适用于用户明确要求安装、更新或卸载此软件的场景。用户若只想了解项目，不执行安装。详细步骤见 [AI 安装说明](docs/AI_INSTALL.md)。

- 先确认目标是用户的 Windows 10/11 x64 电脑，有本地终端操作权限。远程工作区、Linux 容器中的运行结果不能代表用户已经安装。
- 从用户给定的 GitHub 仓库获取完整源码，确认仓库来源并查看安装脚本。进入包含 `install.bat` 的目录。
- 执行 `.\install.bat -Unattended -Repository yanggengbo/DaFeiYi`，仓库参数须与用户提供的地址相符。不要直接执行远程脚本文本。用户要求只安装时加 `-NoLaunch`。
- 安装器优先选择带 SHA-256 摘要的 Windows 正式包，未发布成品时自动从源码安装。不要另行全局安装 Python，也不要手动替换用户配置。
- 查看退出码，再用 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup.ps1 -Action Check -Unattended` 核对。失败时报告具体步骤，保留用户现有数据和其他安装。
- 不索取 API 密钥，不为验证安装而上传文档、录音或截图，不主动下载可选的直播语音模型。完成时说明版本、快捷方式、是否已启动和默认在线翻译的数据去向。
