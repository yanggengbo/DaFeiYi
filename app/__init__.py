"""大肥译（DaFeiYi）—— Windows 桌面截图 / 划词 / 阅读 / 直播字幕翻译工具。

截图、划词、阅读模式与直播字幕共享翻译引擎链；语言注册表驱动，可扩展。
直播字幕见 app.live：WASAPI 回环 → Silero VAD → 本地 faster-whisper →
翻译 → 点击穿透的字幕浮层。
"""

__version__ = "0.5.0"
APP_NAME = "DaFeiYi"
APP_DISPLAY_NAME = "大肥译"
ORG_NAME = "DaFeiYi"

# 旧版本名称，仅用于一次性迁移用户数据 / 开机自启项。
LEGACY_APP_NAME = "SnapTrans"
