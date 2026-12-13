# 第三方组件与资源

大肥译自己的代码、文档和内置形象按项目 [LICENSE](LICENSE) 提供。第三方软件、模型和网络服务分别适用各自的许可或使用条款。仓库提供依赖清单和构建脚本，安装时由 pip 获取依赖包。

**关于 edge-tts 的勘误**　为保留原文，项目 LICENSE 第 6 节沿用了旧的组件摘要。其中 edge-tts 的许可标注有误。根据 [7.2.3 随包许可](https://github.com/rany2/edge-tts/blob/7.2.3/LICENSE)，`srt_composer.py` 采用 MIT，其余文件采用 LGPLv3。此处仅更正第三方说明，大肥译的授权范围不变。

## 直接依赖

安装版本见 [运行清单](requirements.txt) 和 [开发清单](requirements-dev.txt)。下表按软件包的许可文件与元数据整理，便于定位原文。

| 组件 | 用途 | 许可与核对位置 |
| --- | --- | --- |
| [PySide6 Essentials](https://pypi.org/project/PySide6-Essentials/) / Shiboken6 | Qt 窗口、托盘、控件 | 包元数据列出 LGPLv3、GPLv2 或 GPLv3 选项。另查实际使用的 Qt 模块和插件 |
| [pywin32](https://github.com/mhammond/pywin32) | Windows 集成、COM | 包元数据标注 PSF，另见各模块的 license.txt |
| [Requests](https://github.com/psf/requests) | HTTP 客户端 | Apache-2.0 |
| [RapidOCR](https://github.com/RapidAI/RapidOCR) / [ONNX Runtime](https://github.com/microsoft/onnxruntime) | OCR 和模型推理 | rapidocr-onnxruntime 标注 Apache-2.0，ONNX Runtime 为 MIT |
| [PyYAML](https://github.com/yaml/pyyaml) | OCR 参数文件 | MIT |
| [OpenCV Python](https://github.com/opencv/opencv-python) | 图像处理 | OpenCV 与 Python 打包脚本的许可详见 wheel 的 `LICENSE.txt` 和 `LICENSE-3RD-PARTY.txt` |
| [Pillow](https://github.com/python-pillow/Pillow) / [NumPy](https://github.com/numpy/numpy) | 图像、数组与信号处理 | MIT-CMU / BSD-3-Clause，另含库的声明见各自安装包 |
| [edge-tts](https://github.com/rany2/edge-tts) | 在线朗读 | LGPLv3，部分 MIT，见上方勘误 |
| [PyAudioWPatch](https://github.com/s0d3s/PyAudioWPatch) | WASAPI 回环、麦克风 | 软件包标注 Apache-2.0，另查 PortAudio 等原生组件 |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) / [CTranslate2](https://github.com/OpenNMT/CTranslate2) | 本地语音识别 | MIT / MIT |
| [PyAV](https://github.com/PyAV-Org/PyAV) | 音频解码 | BSD-3-Clause，所用 FFmpeg 库需按实际构建单独核对 |
| [PyInstaller](https://github.com/pyinstaller/pyinstaller) / [pytest](https://github.com/pytest-dev/pytest) | 本地打包 / 测试 | GPLv2 及以后版本附带打包例外 / MIT |

## 模型、音色和服务

- `scripts/download_models.bat` 从本机安装的 [rapidocr-onnxruntime 1.4.4](https://pypi.org/project/rapidocr-onnxruntime/1.4.4/) 提取三个 PP-OCR 模型。仓库不保存这些权重。模型的上游项目为 [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR)。
- 语音活动检测使用 faster-whisper 随附的 [Silero VAD](https://github.com/snakers4/silero-vad)。直播识别模型由用户按需获取，例如 [Systran/faster-whisper-small](https://huggingface.co/Systran/faster-whisper-small)。更换下载源或模型时请核对来源及模型卡。
- Windows 系统语音由操作系统提供。[GPT-SoVITS](https://github.com/RVC-Boss/GPT-SoVITS)、Ollama、用户导入的权重、参考音频和声线包均需另行准备。请只使用有权使用的素材。
- MyMemory、DeepL、OpenAI 兼容接口、微软在线语音及其他服务的费用、额度、可用性和数据处理方式由服务方决定。代码许可不包含任何服务账户或调用额度。

## 本地构建与再分发

本清单只说明源码依赖关系。PyInstaller 生成的目录还可能包含 Python、Qt 插件、原生动态库、模型和间接依赖。准备公开二进制包时，应按成品清点版本、附上适用的许可全文和声明，核对相关源码提供、库替换与模型再分发要求。运行 scripts/package.ps1 会把安装包自带的声明和组件索引放入 licenses/packages，并把仓库中的上游许可文件放入 licenses/upstream。此清单仍需按实际成品核对。


### 上游许可原文来源

仓库的 licenses 目录补充下列上游原文，更新依赖时请核对对应版本与来源。

- [Qt 6.12.1 LGPLv3](https://github.com/qt/qtbase/blob/v6.12.1/LICENSES/LGPL-3.0-only.txt) 与 [GPLv3](https://github.com/qt/qtbase/blob/v6.12.1/LICENSES/GPL-3.0-only.txt)
- [CTranslate2 4.9.3](https://github.com/OpenNMT/CTranslate2/blob/v4.9.3/LICENSE) 与 [tokenizers 0.23.3](https://github.com/huggingface/tokenizers/blob/v0.23.3/LICENSE)
- [RapidOCR](https://github.com/RapidAI/RapidOCR/blob/main/LICENSE)、[PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR/blob/main/LICENSE) 与 [Silero VAD](https://github.com/snakers4/silero-vad/blob/master/LICENSE)

源码安装需要 Python 3.12 x64。如果未找到适用的本机解释器，安装器可下载 [Python 软件基金会的 Python 3.12.10 NuGet 包](https://www.nuget.org/packages/python/3.12.10)，校验后保存在独立的应用目录。Python 的许可证随该包提供。
