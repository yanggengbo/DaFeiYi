# 开发、验证与 Windows 打包

## 准备环境

使用 64 位 Windows 和 Python 3.12。在包含 `run.py` 的项目根目录打开 PowerShell。如果已经按 [首页](../README.md) 创建了 `.venv`，可以跳过第一行。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pip check
.\scripts\download_models.bat
.\run.bat --selftest
.\.venv\Scripts\python.exe -m pytest
```

`requirements-dev.txt` 包含运行依赖、pytest 和 PyInstaller。自检检查配置、资源、语言、引擎链及功能模块。单元测试使用模拟翻译响应，音频测试会通过 Windows MCI 播放静音样本。它们不需要填写真实密钥，也不验证第三方服务当前是否可用。

## 按功能验证

以下命令均从仓库根目录运行。诊断用的模拟窗口可能短暂显示。

| 目的 | 命令 |
| --- | --- |
| 用演示图片实际运行离线 OCR，打印行与段落 | `.\.venv\Scripts\python.exe scripts\diag_ocr_layout.py docs\images\capture_frame.png 28 131 694 342` |
| 模拟翻页，检查去重和阅读面板 | `.\.venv\Scripts\python.exe scripts\test_reader_ui.py` |
| 检查字幕窗与设置，不采集音频 | `.\.venv\Scripts\python.exe scripts\test_live_ui.py` |
| 检查设置保存，模拟开机自启写入 | `.\.venv\Scripts\python.exe scripts\test_settings_save.py` |
| 检查桌宠对翻译结果的反应 | `.\.venv\Scripts\python.exe scripts\test_pet_translation.py` |
| 模拟朗读控制器 | `.\.venv\Scripts\python.exe scripts\test_tts.py` |
| 本地模拟语音服务，返回静音 WAV | `.\.venv\Scripts\python.exe scripts\test_voice_backends.py` |

`scripts/test_frame_clickthrough.py` 和 `scripts/test_live_clickthrough.py` 会移动鼠标并模拟点击，只适合在空闲的交互桌面手动运行。真实字幕测试还需要语音识别模型，详见 [直播字幕](LIVE.md)。生成示例音频、测试在线语音或调用翻译接口可能联网。

## 在本机打包

应用窗口、系统托盘和仓库首页使用 `app/resources/icon.png`。Windows 程序和安装器创建的快捷方式图标来自 `app/resources/icon.ico`。更换 PNG 后，在打包前执行 `.\.venv\Scripts\python.exe scripts\make_icon.py` 即可重新生成多尺寸 ICO。随仓库提供的图标可直接使用。

先退出从同一输出目录运行的程序。默认构建会重建输出目录，请勿在其中保存个人文件。自定义模型也会跟随 `app/resources/` 一起打包，请先清点该目录。

```powershell
.\scripts\build.bat
$exe = Resolve-Path .\dist\DaFeiYi\DaFeiYi.exe
$check = Start-Process -FilePath $exe.Path -ArgumentList '--selftest' -Wait -PassThru
$check.ExitCode
```

生成的是目录版。退出码 `0` 代表程序自检通过。正常启动可双击 `dist\DaFeiYi\DaFeiYi.exe`，移动时需要保留同目录下的 `_internal` 和其他文件。直播识别权重由用户另行下载。

脚本会检查 OCR 模型，使用项目虚拟环境，并在打包期间限制 PATH，以减少其他应用附带的同名 DLL 干扰。生成的 `.spec` 包含机器路径，每次构建都重新生成。公开分发前另见 [发布检查表](RELEASING.md) 和 [第三方组件说明](../THIRD_PARTY_NOTICES.md)。

## 制作 Windows 发布包与验证安装器

完成上面的打包和 EXE 自检后，在仓库根目录运行。脚本从 `app/__init__.py` 读取版本，生成 `release/` 下的 ZIP 与同名 SHA-256 文件。遇到同名文件会停止，请先移走上一轮产物。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\package.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tests\test_installer.ps1 -IncludeSource -Package .\release\DaFeiYi-v0.5.0-windows-x64.zip
```

测试使用临时安装目录与模拟桌面。检查源码安装、成品安装、更新、损坏包拒装、快捷方式及卸载，成功时显示 `INSTALLER_TEST_PASS`。加上 `-PrivatePython` 可以专门测试下载私有解释器的流程。只想验证本地成品时去掉 `-IncludeSource`。不带任何参数时仅模拟 GitHub 正式版选择与源码回退。发布前请按 [检查表](RELEASING.md) 验收真实下载和启动。

## 排错

| 现象 | 处理 |
| --- | --- |
| 启动后未看到主窗口 | 先查看系统托盘的隐藏图标。仍无图标时，在终端运行 `.\.venv\Scripts\python.exe run.py` 查看报错 |
| 自检提示缺少 OCR 模型 | 用 `.venv` 安装完整运行依赖后执行 `.\scripts\download_models.bat`。该脚本会覆盖同名默认模型，自定义模型请另取文件名 |
| 热键无响应 | 检查热键冲突，改用托盘菜单或在「设置 → 热键」重新绑定。无法模拟复制时先手动复制再翻译剪贴板 |
| QtCore 加载失败 | 核对 64 位 Python、系统运行库与当前虚拟环境，使用构建脚本重新打包，避免混合不同版本的 `_internal` 文件 |
| WAV 测试报「文件名无效」 | 将临时目录恢复为 Windows 默认位置，或给当前终端设置较短的可写临时目录，再运行测试 |
| 引擎报错或切换后仍无译文 | 查看 [兼容性说明](ENGINES.md)，逐个测试引擎。分享报错前请隐藏原文、密钥和路径 |

## 代码导航

| 目录或文件 | 职责 |
| --- | --- |
| [run.py](../run.py) / [app/main.py](../app/main.py) | 入口、系统托盘、热键和各功能调度 |
| [app/config.py](../app/config.py) / [app/respath.py](../app/respath.py) | 默认配置、资源目录与旧版数据迁移 |
| [app/core](../app/core/) | OCR、文本处理、翻译引擎、剪贴板、历史、音频与声线 |
| [app/reader](../app/reader/) / [app/live](../app/live/) | 阅读区域检测、字幕采集、切句、识别与显示 |
| [app/pet](../app/pet/) / [app/resources](../app/resources/) | 桌宠行为、形象包校验、内置图标和精灵 |
| [scripts](../scripts/) / [tests](../tests/) | 构建、独立验证脚本与自动化测试 |

**新增语言**　在 [语言注册表](../app/langs.py) 添加条目，设置 BCP 47、系统语音 LCID、各引擎语言映射和可选 OCR 模型名。默认中英模型无法覆盖所有语言。用 `tests/test_langs.py` 与 `tests/test_ocr_models.py` 检查映射及回退。

**新增引擎**　在 [翻译模块](../app/core/translate.py) 实现 `EngineBase.translate` 并登记到 `ENGINE_CLASSES`。同步更新配置默认值、`Config.enabled_engine_ids` 的允许列表、语言映射及 [设置界面](../app/settings_ui.py)。用模拟响应覆盖成功、超时、空结果和回退场景，并检查直播字幕的引擎选择。

**兼容旧数据**　代码中仍可见 `SnapTrans` 和 `snaptrans-pet`，分别用于旧版迁移和形象包格式兼容。修改这些名称前需验证原配置、历史和已有形象包的读取。
