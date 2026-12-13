<p align="center">
  <img src="app/resources/icon.png" width="76" alt="大肥译图标">
</p>

<h1 align="center">大肥译 · DaFeiYi</h1>

<p align="center">Windows 10/11 x64 · v0.5.0</p>
<p align="center">
  <a href="docs/INSTALL.md">安装与更新</a> ·
  <a href="docs/ENGINES.md">配置翻译引擎</a> ·
  <a href="docs/READER.md">阅读模式</a> ·
  <a href="docs/LIVE.md">直播字幕</a> ·
  <a href="docs/VOICES.md">朗读</a> ·
  <a href="docs/PET_PACK.md">桌宠</a> ·
  <a href="docs/DEVELOPMENT.md">测试与打包</a>
</p>

选中文字，按 `Ctrl+Alt+D` 就能对照原文和译文。遇到图片里的字，可以直接截图翻译。读长文时只需框选一次，翻页后自动追加译文。看日语直播时，还能把系统声音转成中文字幕。

**免费公开源码，仅供个人学习和非商业自用。** 未经作者书面许可禁止商用、倒卖和二次打包收费，详见 [使用许可与版权声明](LICENSE)。第三方翻译和语音服务可能有额度限制或单独收费。

## 安装到 Windows

**让 AI 帮你装**　把下面这句话发给能在你电脑上运行命令的 AI 助手。

> 请把 https://github.com/yanggengbo/DaFeiYi 安装到我的 Windows 电脑上，保留原有配置，创建桌面快捷方式，自检通过后启动。

**自己双击安装**　选 **Code → Download ZIP**，将压缩包全部解压，打开其中的文件夹，双击 **`install.bat`**。安装完成后在系统托盘找到蓝白头像，双击打开设置。

安装器优先下载并校验正式版。没有可用的发布包时，会从源码自动准备 Python、依赖和 OCR 模型。首次安装需联网。默认使用 MyMemory 在线翻译，无需提供 API Key。请用不含隐私的例句试用。

安装助手可从仓库根目录运行 `.\install.bat -Unattended`。详见 [AI 安装流程](docs/AI_INSTALL.md) 和 [仓库操作说明](AGENTS.md)。更新、卸载和排错见 [Windows 安装指南](docs/INSTALL.md)。

![阅读模式演示，左侧蓝框标记英文原文范围，右侧面板依次追加中文译文](docs/images/capture_frame.png)

<details>
<summary>开发者手动运行源码</summary>

使用 Windows 10/11 x64 和 Python 3.12（64 位）。下载并解压源码，进入包含 `run.py` 的目录，在 PowerShell 中依次运行。安装依赖需要联网。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\scripts\download_models.bat
.\run.bat --selftest
.\run.bat
```

- 如果没有 `py` 启动器，可用 `python --version` 确认是 3.12，再执行 `python -m venv .venv`。
- `download_models.bat` 从已安装的 RapidOCR 包复制三个模型到本地，无需另外下载权重。OCR 在本机运行，默认模型主要识别中文和英文。
- 自检显示“全部通过”后启动。程序常驻系统托盘，双击蓝色「大肥鱼」头像图标打开设置，右键可退出。以后双击 `run.bat` 即可。
- 仅使用截图或划词时，无需下载直播语音模型。要用字幕，请先到「设置 → 直播字幕」下载识别模型，默认 `small` 约 462 MiB。

</details>

## 第一次翻译

默认把英语译为简体中文。选中 `The train leaves at six.`，按 `Ctrl+Alt+D`，在弹窗里查看译文、切换语言、复制或朗读。可在「设置 → 热键」更改快捷键。

| 快捷键 | 操作 |
| --- | --- |
| `Ctrl+Alt+D` | 先选中文字，再按热键翻译。取词时会模拟复制并尝试恢复剪贴板 |
| `Ctrl+Alt+S` | 拖动框选屏幕区域，按 `Enter` 确认或 `Esc` 取消 |
| `Ctrl+Alt+V` | 翻译剪贴板里的文本，适合无法自动取词的应用 |
| `Ctrl+Alt+R` | 框选阅读区域，翻页或滚动后自动翻译。再按一次关闭 |
| `Ctrl+Alt+L` | 开关直播字幕，默认日语语音转简体中文。通过托盘调整字幕位置 |

<details>
<summary>查看划词翻译和直播字幕演示</summary>

**划词翻译** · 可以拖动、缩放弹窗，双击标题栏放大或还原。

![划词翻译示例](docs/images/popup.png)

**直播字幕** · 字幕窗锁定时，点击会传给下方播放器。以下为模拟直播画面。

![日语直播中文字幕示例](docs/images/live_subtitle.png)

</details>

## 选择引擎与保护隐私

**默认翻译需要联网。** 首次运行启用 MyMemory，无需填写密钥。截图和直播声音在本机识别，识别出的文字会交给启用的翻译引擎。启用多个引擎时，失败后会按顺序尝试下一个。

- **只在本机处理内容**　先准备本地模型和服务，在「设置 → 翻译引擎」中只启用指向本机的 OpenAI 兼容接口，关闭其他在线引擎。朗读选择 Windows 系统语音。
- **在线接口兼容性**　v0.5.0 内置的 DeepL 鉴权方式已停用，建议暂时关闭。使用 DeepSeek 时请手动核对模型名。详见 [引擎配置与已知限制](docs/ENGINES.md)。
- **本机记录**　默认保存翻译历史，截图记录可能含缩略图。可在「设置 → 常规」关闭保存，在「历史记录」清空已有内容。API 密钥以明文保存在本地配置文件中。详见 [数据与隐私](docs/PRIVACY.md)。

## 更多用法

| 需求 | 指南 |
| --- | --- |
| 阅读 PDF、小说或漫画，调整捕获框和翻页检测 | [阅读模式](docs/READER.md) |
| 选择音频设备、下载识别模型、调整字幕延迟 | [直播字幕](docs/LIVE.md) |
| 使用系统语音、微软在线语音或自备声线 | [朗读与声线包](docs/VOICES.md) |
| 隐藏「大肥鱼」、更换桌宠形象或自制形象包 | [桌宠与形象包](docs/PET_PACK.md) |
| 排查启动问题、运行测试、扩展语言或构建 Windows 程序 | [开发与排错](docs/DEVELOPMENT.md) |

反馈问题时请附上程序版本、Windows 版本、复现步骤和脱敏后的错误提示。请勿公开配置文件、密钥、历史数据库、整屏截图或私人录音。

[更新记录](CHANGELOG.md) · [验证记录](docs/VERIFICATION.md) · [发布检查表](docs/RELEASING.md) · [项目许可](LICENSE) · [第三方组件与许可勘误](THIRD_PARTY_NOTICES.md)
