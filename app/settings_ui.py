"""设置窗口：常规、热键、翻译引擎、电子宠物、朗读、阅读模式、直播字幕、历史、关于。"""
from __future__ import annotations

import threading
import time

from PySide6 import QtCore, QtGui, QtWidgets

from . import APP_DISPLAY_NAME, __version__, langs
from . import autostart
from . import reader as reader_service
from . import voice as voice_service
from . import voice_ui
from .config import DEFAULT_CONFIG, HOTKEY_LABELS, HOTKEY_NAMES, Config
from .core import tts as tts_core
from .core import voice_packs, voice_synth
from .core.history import HistoryStore
from .core.hotkey import format_hotkey, parse_hotkey
from .core.translate import (
    ENGINE_LABELS,
    ChainManager,
    EngineError,
    build_engine_chain,
    create_engine,
)
from .live import FileSink, LiveTranslatePipeline, NullTextSource
from .live.audio import AudioTestResult, CaptureDevice, list_capture_devices, test_capture
from .live.controller import LiveSettings
from .live.models import (
    DEFAULT_MODEL_ID,
    MODEL_IDS,
    MODEL_SPECS,
    DownloadCancelled,
    ModelSpec,
    download_model,
    model_dir,
    model_status,
)
from .pet import pack as pet_pack
from .respath import user_data_dir

_MODE_LABELS = {"screenshot": "截图", "selection": "划词", "clipboard": "剪贴板"}

# 设置页 Tab 顺序：主程序使用这些常量跳转，避免魔法数字
TAB_GENERAL = 0
TAB_HOTKEY = 1
TAB_ENGINE = 2
TAB_PET = 3
TAB_SPEECH = 4
TAB_READER = 5
TAB_LIVE = 6
TAB_HISTORY = 7
TAB_ABOUT = 8


class _EngineTestWorker(QtCore.QThread):
    result = QtCore.Signal(str, str)
    error = QtCore.Signal(str)

    def __init__(self, chain: ChainManager, text: str, src: str, dst: str, parent=None):
        super().__init__(parent)
        self.chain = chain
        self.text = text
        self.src = src
        self.dst = dst

    def run(self) -> None:  # noqa: D401
        try:
            translated, engine = self.chain.translate(self.text, self.src, self.dst)
            self.result.emit(translated, engine)
        except EngineError as exc:
            self.error.emit(str(exc))
        except Exception as exc:  # pragma: no cover
            self.error.emit(f"未知错误：{exc}")


class _LiveDemoWorker(QtCore.QThread):
    result = QtCore.Signal(str)
    error = QtCore.Signal(str)

    def __init__(self, chain: ChainManager, src: str, dst: str, parent=None):
        super().__init__(parent)
        self.chain = chain
        self.src = src
        self.dst = dst

    def run(self) -> None:  # noqa: D401
        try:
            sink_path = user_data_dir() / "live_demo.jsonl"
            try:
                sink_path.unlink(missing_ok=True)
            except OSError:
                pass
            pipeline = LiveTranslatePipeline(
                NullTextSource(),
                self.chain,
                [FileSink(sink_path)],
                src=self.src,
                dst=self.dst,
            )
            stats = pipeline.run()
            lines = [
                f"[{segment.src_text}] -> [{segment.translated}]  ({segment.engine})"
                for segment in pipeline.segments
            ]
            summary = (
                f"完成：{stats['segments']} 句，{stats['errors']} 个错误。\n"
                + "\n".join(lines)
            )
            if pipeline.errors:
                summary += "\n\n错误：\n" + "\n".join(pipeline.errors)
            self.result.emit(summary)
        except Exception as exc:  # pragma: no cover
            self.error.emit(f"管道运行失败：{exc}")


class _LiveDeviceScanWorker(QtCore.QThread):
    result = QtCore.Signal(list)
    error = QtCore.Signal(str)

    def __init__(self, source: str, parent=None):
        super().__init__(parent)
        self.source = source

    def run(self) -> None:  # noqa: D401
        try:
            self.result.emit(list(list_capture_devices(self.source)))
        except Exception as exc:  # noqa: BLE001 - 设备扫描失败显示在设置页
            self.error.emit(str(exc))


class _LiveDeviceTestWorker(QtCore.QThread):
    result = QtCore.Signal(object)
    error = QtCore.Signal(str)

    def __init__(self, source: str, device: str, parent=None):
        super().__init__(parent)
        self.source = source
        self.device = device
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:  # noqa: D401
        try:
            result = test_capture(
                source=self.source,
                device_name=self.device,
                seconds=3.0,
                stop_event=self._cancel,
            )
            self.result.emit(result)
        except Exception as exc:  # noqa: BLE001
            self.error.emit(str(exc))


class _LiveModelDownloadWorker(QtCore.QThread):
    progress = QtCore.Signal(dict)
    ready = QtCore.Signal(str)
    error = QtCore.Signal(str)
    cancelled = QtCore.Signal()

    def __init__(
        self,
        spec: ModelSpec,
        target: str,
        endpoint: str,
        parent=None,
    ):
        super().__init__(parent)
        self.spec = spec
        self.target = target
        self.endpoint = endpoint
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:  # noqa: D401
        try:
            path = download_model(
                self.spec,
                self.target,
                endpoint=self.endpoint,
                progress=self.progress.emit,
                cancel=self._cancel,
            )
            self.ready.emit(str(path))
        except DownloadCancelled:
            self.cancelled.emit()
        except Exception as exc:  # noqa: BLE001
            self.error.emit(str(exc))


class SettingsDialog(QtWidgets.QDialog):
    saved = QtCore.Signal()

    def __init__(
        self,
        config: Config,
        history: HistoryStore,
        pet=None,
        tts=None,
        reader=None,
        live=None,
        parent=None,
    ):
        super().__init__(parent)
        self.config = config
        self.history = history
        self.pet = pet
        self.tts = tts
        self.reader = reader
        self.live = live
        self._workers: list[QtCore.QThread] = []
        self._live_devices: list[CaptureDevice] = []
        self._device_worker: QtCore.QThread | None = None
        self._device_test_worker: QtCore.QThread | None = None
        self._download_worker: QtCore.QThread | None = None
        self._live_connected = False
        self._pet_pack_previews: dict[str, QtGui.QPixmap] = {}
        self.setWindowTitle(f"{APP_DISPLAY_NAME} · 设置")
        self.resize(820, 760)
        self._build_ui()
        self._load_values()
        self._connect_live_signals()

    # ================= UI 构建 =================
    def _build_ui(self) -> None:
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(10)

        self.tabs = QtWidgets.QTabWidget(self)
        self.tabs.addTab(self._build_general_tab(), "常规")
        self.tabs.addTab(self._build_hotkey_tab(), "热键")
        self.tabs.addTab(self._build_engine_tab(), "翻译引擎")
        self.tabs.addTab(self._build_pet_tab(), "电子宠物")
        self.tabs.addTab(self._build_speech_tab(), "朗读")
        self.tabs.addTab(self._build_reader_tab(), "阅读模式")
        self.tabs.addTab(self._build_live_tab(), "直播字幕")
        self.tabs.addTab(self._build_history_tab(), "历史记录")
        self.tabs.addTab(self._build_about_tab(), "关于")
        self.tabs.currentChanged.connect(self._on_settings_tab_changed)
        layout.addWidget(self.tabs, 1)

        buttons = QtWidgets.QHBoxLayout()
        buttons.addStretch(1)
        cancel = QtWidgets.QPushButton("取消")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        save = QtWidgets.QPushButton("保存")
        save.setObjectName("primary")
        save.clicked.connect(self._on_save)
        buttons.addWidget(save)
        layout.addLayout(buttons)

    def _build_general_tab(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        lang_group = QtWidgets.QGroupBox("默认语言方向")
        form = QtWidgets.QFormLayout(lang_group)
        self.src_combo = QtWidgets.QComboBox()
        for code in langs.source_languages():
            self.src_combo.addItem(langs.language_name(code), code)
        self.dst_combo = QtWidgets.QComboBox()
        for code in langs.target_languages():
            self.dst_combo.addItem(langs.language_name(code), code)
        form.addRow("源语言", self.src_combo)
        form.addRow("目标语言", self.dst_combo)
        hint = QtWidgets.QLabel(
            "截图/划词时默认使用该方向；结果弹窗中也可以随时切换。"
        )
        hint.setObjectName("hint")
        form.addRow("", hint)
        layout.addWidget(lang_group)

        behavior = QtWidgets.QGroupBox("行为")
        bform = QtWidgets.QFormLayout(behavior)
        self.save_history_check = QtWidgets.QCheckBox("保存翻译历史（本地 SQLite，不上传）")
        bform.addRow(self.save_history_check)
        self.autostart_check = QtWidgets.QCheckBox("开机自动启动")
        bform.addRow(self.autostart_check)
        layout.addWidget(behavior)
        layout.addStretch(1)
        return page

    def _build_hotkey_tab(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        group = QtWidgets.QGroupBox("全局热键")
        form = QtWidgets.QFormLayout(group)
        self.hotkey_edits: dict[str, QtWidgets.QKeySequenceEdit] = {}
        for name in HOTKEY_NAMES:
            edit = QtWidgets.QKeySequenceEdit()
            try:
                edit.setMaximumSequenceLength(1)
            except AttributeError:  # 兼容旧版 Qt
                pass
            self.hotkey_edits[name] = edit
            reset = QtWidgets.QPushButton("默认")
            reset.setFixedWidth(64)
            reset.clicked.connect(
                lambda _checked=False, key=name: self.hotkey_edits[key].setKeySequence(
                    QtGui.QKeySequence(DEFAULT_CONFIG["hotkeys"][key])
                )
            )
            row = QtWidgets.QHBoxLayout()
            row.addWidget(edit, 1)
            row.addWidget(reset)
            form.addRow(HOTKEY_LABELS[name], row)
        layout.addWidget(group)
        hint = QtWidgets.QLabel(
            "点击输入框后直接按下想要的组合键（必须包含 Ctrl / Alt / Shift / Win 至少一个）。\n"
            "保存后立即生效；如果提示被占用，请换一个组合键。\n"
            "默认：截图翻译 Ctrl+Alt+S，划词翻译 Ctrl+Alt+D，剪贴板翻译 Ctrl+Alt+V，"
            "阅读模式 Ctrl+Alt+R，直播字幕 Ctrl+Alt+L。"
        )
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addStretch(1)
        return page

    def _build_engine_tab(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        outer = QtWidgets.QVBoxLayout(page)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(10)

        order_group = QtWidgets.QGroupBox("引擎顺序（失败时自动按顺序尝试下一个）")
        order_layout = QtWidgets.QHBoxLayout(order_group)
        self.engine_list = QtWidgets.QListWidget()
        self.engine_list.setFixedHeight(96)
        order_layout.addWidget(self.engine_list, 1)
        buttons = QtWidgets.QVBoxLayout()
        up = QtWidgets.QPushButton("上移")
        down = QtWidgets.QPushButton("下移")
        up.clicked.connect(lambda: self._move_engine(-1))
        down.clicked.connect(lambda: self._move_engine(1))
        buttons.addWidget(up)
        buttons.addWidget(down)
        buttons.addStretch(1)
        order_layout.addLayout(buttons)
        outer.addWidget(order_group)

        quality_hint = QtWidgets.QLabel(
            "质量建议：免费 MyMemory 无上下文、按短段落翻译，适合日常短句；"
            "翻译 PDF/长文时建议启用 DeepSeek / Ollama 等 OpenAI 兼容引擎，"
            "并用「上移」把它调整为首选，译文会明显更连贯。"
        )
        quality_hint.setObjectName("hint")
        quality_hint.setWordWrap(True)
        outer.addWidget(quality_hint)

        reading_hint = QtWidgets.QLabel(
            "阅读模式与直播字幕建议使用 OpenAI 兼容引擎：免费引擎 MyMemory 有每日额度、"
            "按短片段翻译，连续翻页/长文或连续语音时更容易限流或译文出错、不连贯。"
            "开启前建议在这里启用「OpenAI 兼容（DeepSeek / Ollama 等）」并用「上移」把它调整为首选。"
        )
        reading_hint.setObjectName("recommend")
        reading_hint.setWordWrap(True)
        outer.addWidget(reading_hint)

        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        content = QtWidgets.QWidget()
        content_layout = QtWidgets.QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 6, 0)
        content_layout.setSpacing(10)

        self.engine_checks: dict[str, QtWidgets.QCheckBox] = {}
        self.engine_widgets: dict[str, dict[str, QtWidgets.QWidget]] = {}
        for engine_id, label in ENGINE_LABELS.items():
            group = QtWidgets.QGroupBox(label)
            form = QtWidgets.QFormLayout(group)
            check = QtWidgets.QCheckBox("启用该引擎")
            check.toggled.connect(self._on_engine_selection_changed)
            self.engine_checks[engine_id] = check
            form.addRow(check)
            widgets: dict[str, QtWidgets.QWidget] = {}
            if engine_id == "mymemory":
                email = QtWidgets.QLineEdit()
                email.setPlaceholderText("可选：填写邮箱可提升免费额度")
                widgets["email"] = email
                form.addRow("邮箱（可选）", email)
                note = QtWidgets.QLabel(
                    "免费、无需 Key。匿名访问有每日字符配额；今日额度用完时可临时启用其他引擎。"
                )
                note.setObjectName("hint")
                note.setWordWrap(True)
                form.addRow("", note)
            elif engine_id == "openai":
                base_url = QtWidgets.QLineEdit()
                base_url.setPlaceholderText("https://api.deepseek.com/v1")
                api_key = QtWidgets.QLineEdit()
                api_key.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password)
                api_key.setPlaceholderText("sk-...（本地 Ollama 可留空）")
                model = QtWidgets.QLineEdit()
                model.setPlaceholderText("deepseek-chat / gpt-4o-mini / qwen2.5 ...")
                prompt = QtWidgets.QPlainTextEdit()
                prompt.setPlaceholderText("留空使用默认提示词；{src} 与 {dst} 会替换为语言名")
                prompt.setFixedHeight(72)
                for key, widget, text in (
                    ("base_url", base_url, "Base URL"),
                    ("api_key", api_key, "API Key"),
                    ("model", model, "模型"),
                    ("prompt", prompt, "提示词"),
                ):
                    widgets[key] = widget
                    form.addRow(text, widget)
                note = QtWidgets.QLabel(
                    "兼容 DeepSeek / OpenAI / SiliconFlow / 本地 Ollama 等所有 OpenAI 兼容接口。"
                )
                note.setObjectName("hint")
                note.setWordWrap(True)
                form.addRow("", note)
            elif engine_id == "deepl":
                auth_key = QtWidgets.QLineEdit()
                auth_key.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password)
                endpoint = QtWidgets.QComboBox()
                endpoint.addItem("Free（api-free.deepl.com）", "api-free")
                endpoint.addItem("Pro（api.deepl.com）", "api-pro")
                for key, widget, text in (
                    ("auth_key", auth_key, "Auth Key"),
                    ("endpoint", endpoint, "接口"),
                ):
                    widgets[key] = widget
                    form.addRow(text, widget)
            self.engine_widgets[engine_id] = widgets
            content_layout.addWidget(group)

        test_row = QtWidgets.QHBoxLayout()
        self.test_button = QtWidgets.QPushButton("测试翻译")
        self.test_button.clicked.connect(self._on_test_translate)
        test_row.addWidget(self.test_button)
        self.test_label = QtWidgets.QLabel("使用当前（未保存）设置测试 Hello world.")
        self.test_label.setObjectName("hint")
        self.test_label.setWordWrap(True)
        test_row.addWidget(self.test_label, 1)
        content_layout.addLayout(test_row)
        content_layout.addStretch(1)
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)
        return page

    def _build_pet_tab(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        outer = QtWidgets.QVBoxLayout(page)
        outer.setContentsMargins(16, 12, 16, 12)
        outer.setSpacing(8)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        content = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 6, 0)
        layout.setSpacing(10)

        # ---------- 显示与互动 ----------
        behavior_group = QtWidgets.QGroupBox("显示与互动")
        bform = QtWidgets.QFormLayout(behavior_group)
        self.pet_enable_check = QtWidgets.QCheckBox("显示电子宠物（桌面 2D 形象）")
        bform.addRow(self.pet_enable_check)
        self.pet_topmost_check = QtWidgets.QCheckBox("始终显示在其他窗口上方")
        bform.addRow(self.pet_topmost_check)
        self.pet_bubble_check = QtWidgets.QCheckBox("显示对话气泡")
        bform.addRow(self.pet_bubble_check)
        self.pet_reaction_check = QtWidgets.QCheckBox("翻译完成后宠物做出反应（开心 + 气泡）")
        bform.addRow(self.pet_reaction_check)
        self.pet_voice_lines_check = QtWidgets.QCheckBox(
            "互动时用声线说话（摸摸头 / 打招呼）"
        )
        if not self._tts_available():
            self.pet_voice_lines_check.setEnabled(False)
            self.pet_voice_lines_check.setToolTip("没有可用的语音组件（pywin32 / 系统语音）")
        else:
            self.pet_voice_lines_check.setToolTip("使用「朗读」页设置的声线")
        bform.addRow(self.pet_voice_lines_check)
        pet_voice_hint = QtWidgets.QLabel(
            "朗读与声线在「朗读」页设置，宠物会复用同一套声线做动作/气泡。"
        )
        pet_voice_hint.setObjectName("hint")
        pet_voice_hint.setWordWrap(True)
        bform.addRow("", pet_voice_hint)

        scale_row = QtWidgets.QHBoxLayout()
        self.pet_scale_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.pet_scale_slider.setRange(60, 200)
        self.pet_scale_slider.setSingleStep(5)
        self.pet_scale_slider.setPageStep(10)
        self.pet_scale_label = QtWidgets.QLabel("100%")
        self.pet_scale_label.setFixedWidth(48)
        self.pet_scale_label.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
        )
        self.pet_scale_slider.valueChanged.connect(
            lambda value: self.pet_scale_label.setText(f"{value}%")
        )
        scale_row.addWidget(self.pet_scale_slider, 1)
        scale_row.addWidget(self.pet_scale_label)
        bform.addRow("宠物大小", scale_row)

        self.pet_sleep_spin = QtWidgets.QSpinBox()
        self.pet_sleep_spin.setRange(0, 3600)
        self.pet_sleep_spin.setSingleStep(60)
        self.pet_sleep_spin.setSuffix(" 秒")
        self.pet_sleep_spin.setSpecialValueText("不睡觉")
        bform.addRow("闲置入睡", self.pet_sleep_spin)

        test_row = QtWidgets.QHBoxLayout()
        pet_pat_button = QtWidgets.QPushButton("摸摸头")
        pet_pat_button.clicked.connect(self._pet_pat_preview)
        pet_greet_button = QtWidgets.QPushButton("打个招呼")
        pet_greet_button.clicked.connect(self._pet_greet_preview)
        self.pet_interaction_label = QtWidgets.QLabel("保存后即时生效，可先测试当前形象")
        self.pet_interaction_label.setObjectName("hint")
        self.pet_interaction_label.setWordWrap(True)
        test_row.addWidget(pet_pat_button)
        test_row.addWidget(pet_greet_button)
        test_row.addWidget(self.pet_interaction_label, 1)
        bform.addRow("互动测试", test_row)
        layout.addWidget(behavior_group)

        # ---------- 形象包 ----------
        pack_group = QtWidgets.QGroupBox("形象包（支持导入自定义电子宠物）")
        pform = QtWidgets.QFormLayout(pack_group)
        pack_row = QtWidgets.QHBoxLayout()
        self.pet_pack_combo = QtWidgets.QComboBox()
        self.pet_pack_combo.setMinimumWidth(240)
        self.pet_pack_combo.currentIndexChanged.connect(self._on_pet_pack_changed)
        pack_row.addWidget(self.pet_pack_combo, 1)
        pet_refresh_button = QtWidgets.QPushButton("刷新")
        pet_refresh_button.clicked.connect(lambda: self._refresh_pet_packs())
        pack_row.addWidget(pet_refresh_button)
        pform.addRow("当前形象", pack_row)

        self.pet_pack_preview = QtWidgets.QLabel()
        self.pet_pack_preview.setFixedSize(120, 120)
        self.pet_pack_preview.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.pet_pack_preview.setStyleSheet(
            "background:#10151f; border:1px solid #26324a; border-radius:8px;"
        )
        pform.addRow("形象预览", self.pet_pack_preview)

        pack_buttons = QtWidgets.QHBoxLayout()
        import_folder = QtWidgets.QPushButton("导入文件夹…")
        import_folder.clicked.connect(lambda: self._pet_pack_import(zip_file=False))
        import_zip = QtWidgets.QPushButton("导入 ZIP…")
        import_zip.clicked.connect(lambda: self._pet_pack_import(zip_file=True))
        export_template = QtWidgets.QPushButton("导出模板…")
        export_template.clicked.connect(self._pet_pack_export_template)
        open_dir = QtWidgets.QPushButton("打开目录")
        open_dir.clicked.connect(self._pet_pack_open_dir)
        remove_button = QtWidgets.QPushButton("删除")
        remove_button.clicked.connect(self._pet_pack_remove)
        for button in (import_folder, import_zip, export_template, open_dir, remove_button):
            pack_buttons.addWidget(button)
        pform.addRow("管理", pack_buttons)

        self.pet_pack_status = QtWidgets.QLabel("")
        self.pet_pack_status.setObjectName("hint")
        self.pet_pack_status.setWordWrap(True)
        pform.addRow("", self.pet_pack_status)
        pack_hint = QtWidgets.QLabel(
            "形象包 = manifest.json + sprites/*.png（透明底）。默认形象基于「大肥鱼」三视图制作；"
            "详细格式、动画片段与台词写法见 docs/PET_PACK.md。可先「导出模板」再替换图片。"
        )
        pack_hint.setObjectName("hint")
        pack_hint.setWordWrap(True)
        pform.addRow("", pack_hint)
        layout.addWidget(pack_group)

        layout.addStretch(1)
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)
        return page

    # ---------- 电子宠物：加载与动作 ----------
    def _refresh_pet_packs(self, select_id: str | None = None) -> None:
        if not hasattr(self, "pet_pack_combo"):
            return
        current = select_id or self.pet_pack_combo.currentData()
        if not current:
            current = str(self.config.get("pet.pack", pet_pack.BUILTIN_PACK_ID))
        self._pet_pack_errors: dict[str, str] = {}
        self.pet_pack_combo.blockSignals(True)
        self.pet_pack_combo.clear()
        for entry in pet_pack.list_packs():
            label = entry.name + ("（内置）" if entry.builtin else "")
            if entry.error:
                label += "（损坏）"
                self._pet_pack_errors[entry.id] = entry.error
            self.pet_pack_combo.addItem(label, entry.id)
            index = self.pet_pack_combo.count() - 1
            if entry.error:
                self.pet_pack_combo.setItemData(index, entry.error, QtCore.Qt.ItemDataRole.ToolTipRole)
        index = self.pet_pack_combo.findData(current)
        if index < 0:
            index = 0
        self.pet_pack_combo.setCurrentIndex(index)
        self.pet_pack_combo.blockSignals(False)
        self._on_pet_pack_changed()

    def _on_pet_pack_changed(self) -> None:
        pack_id = self.pet_pack_combo.currentData()
        if not pack_id:
            return
        try:
            loaded = pet_pack.find_pack(str(pack_id))
        except pet_pack.PetPackError as exc:
            self.pet_pack_preview.clear()
            self.pet_pack_status.setText(f"无法加载该形象包：{exc}")
            return
        pixmap = self._pet_pack_previews.get(loaded.id)
        if pixmap is None:
            pixmap = QtGui.QPixmap(str(pet_pack.preview_image(loaded)))
            if not pixmap.isNull():
                pixmap = pixmap.scaledToHeight(
                    110, QtCore.Qt.TransformationMode.SmoothTransformation
                )
            self._pet_pack_previews[loaded.id] = pixmap
        self.pet_pack_preview.setPixmap(pixmap)
        details = [f"id：{loaded.id}"]
        if loaded.author:
            details.append(f"作者：{loaded.author}")
        details.append(f"动画片段：{len(loaded.clips)} 个")
        self.pet_pack_status.setText(" · ".join(details))
        self.pet_pack_status.setToolTip(loaded.description)

    def _pet_pack_import(self, *, zip_file: bool) -> None:
        if zip_file:
            path, _filter = QtWidgets.QFileDialog.getOpenFileName(
                self, "导入电子宠物形象包", "", "形象包 ZIP (*.zip)"
            )
        else:
            path = QtWidgets.QFileDialog.getExistingDirectory(self, "选择形象包文件夹")
        if not path:
            return
        try:
            installed = pet_pack.install_pack(path)
        except pet_pack.PetPackError as exc:
            QtWidgets.QMessageBox.warning(self, "导入失败", str(exc))
            self.pet_pack_status.setText(f"导入失败：{exc}")
            return
        self._pet_pack_previews.pop(installed.id, None)
        self._refresh_pet_packs(installed.id)
        self.pet_pack_status.setText(
            f"已导入「{installed.name}」，点击底部「保存」后生效。"
        )
        if self.pet is not None:
            try:
                self.pet.refresh_pack()
            except Exception:  # noqa: BLE001
                pass

    def _pet_pack_export_template(self) -> None:
        target = QtWidgets.QFileDialog.getExistingDirectory(self, "选择导出位置")
        if not target:
            return
        try:
            path = pet_pack.export_template(target)
        except OSError as exc:
            QtWidgets.QMessageBox.warning(self, "导出失败", f"无法写入文件：{exc}")
            return
        self.pet_pack_status.setText(f"模板已导出到：{path}")
        QtWidgets.QMessageBox.information(
            self,
            "导出完成",
            "已导出可直接编辑的形象包模板：\n"
            f"{path}\n\n"
            "替换 sprites 下的 PNG（透明背景）、修改 manifest.json 的 id/name 后，"
            "用「导入文件夹…」安装即可。",
        )

    def _pet_pack_open_dir(self) -> None:
        path = pet_pack.pets_dir()
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(path)))

    def _pet_pack_remove(self) -> None:
        pack_id = self.pet_pack_combo.currentData()
        if not pack_id:
            return
        if pack_id == pet_pack.BUILTIN_PACK_ID:
            QtWidgets.QMessageBox.information(self, "无法删除", "内置形象包不能删除。")
            return
        answer = QtWidgets.QMessageBox.question(
            self,
            "删除形象包",
            f"确定要删除形象包「{self.pet_pack_combo.currentText()}」吗？\n"
            "删除后可以用之前导出的模板重新导入。",
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
            QtWidgets.QMessageBox.StandardButton.No,
        )
        if answer != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        try:
            pet_pack.remove_pack(str(pack_id))
        except pet_pack.PetPackError as exc:
            QtWidgets.QMessageBox.warning(self, "删除失败", str(exc))
            return
        self._pet_pack_previews.pop(str(pack_id), None)
        self._refresh_pet_packs(pet_pack.BUILTIN_PACK_ID)
        self.pet_pack_status.setText("形象包已删除，当前选择内置形象（保存后生效）。")

    def _pet_pat_preview(self) -> None:
        if self.pet is None or not self.pet.visible:
            self.pet_interaction_label.setText("电子宠物未显示：请勾选「显示电子宠物」并保存")
            return
        self.pet.pat()
        self.pet_interaction_label.setText("已让宠物开心一下～")

    def _pet_greet_preview(self) -> None:
        if self.pet is None or not self.pet.visible:
            self.pet_interaction_label.setText("电子宠物未显示：请勾选「显示电子宠物」并保存")
            return
        self.pet.greet()
        self.pet_interaction_label.setText("宠物向你打了个招呼～")

    def _load_pet_values(self) -> None:
        self.pet_enable_check.setChecked(bool(self.config.get("pet.enabled", True)))
        self.pet_topmost_check.setChecked(bool(self.config.get("pet.always_on_top", True)))
        self.pet_bubble_check.setChecked(bool(self.config.get("pet.bubble", True)))
        self.pet_reaction_check.setChecked(
            bool(self.config.get("pet.translate_reaction", True))
        )
        self.pet_voice_lines_check.setChecked(
            bool(self.config.get("pet.interaction_voice", False))
        )
        try:
            scale = int(round(float(self.config.get("pet.scale", 1.0) or 1.0) * 100))
        except (TypeError, ValueError):
            scale = 100
        self.pet_scale_slider.setValue(max(60, min(200, scale)))
        self.pet_scale_label.setText(f"{self.pet_scale_slider.value()}%")
        try:
            sleep_seconds = int(self.config.get("pet.idle_sleep_seconds", 300) or 0)
        except (TypeError, ValueError):
            sleep_seconds = 300
        self.pet_sleep_spin.setValue(max(0, min(3600, sleep_seconds)))

        self._refresh_pet_packs()

    def _collect_pet_settings(self) -> dict:
        return {
            "enabled": self.pet_enable_check.isChecked(),
            "always_on_top": self.pet_topmost_check.isChecked(),
            "bubble": self.pet_bubble_check.isChecked(),
            "translate_reaction": self.pet_reaction_check.isChecked(),
            "interaction_voice": self.pet_voice_lines_check.isChecked(),
            "scale": round(self.pet_scale_slider.value() / 100.0, 2),
            "idle_sleep_seconds": int(self.pet_sleep_spin.value()),
            "pack": str(self.pet_pack_combo.currentData() or pet_pack.BUILTIN_PACK_ID),
        }

    def _voice_choices(self):
        if self.tts is not None:
            return self.tts.voice_choices()
        return tts_core.list_voice_infos()

    def _edge_choices(self):
        if self.tts is not None:
            return self.tts.edge_choices()
        return voice_synth.EDGE_VOICES

    def _voice_store(self):
        store = getattr(self, "_voice_pack_store", None)
        if store is not None:
            return store
        packs = getattr(self.tts, "packs", None) if self.tts is not None else None
        store = packs if packs is not None else voice_packs.VoicePackStore()
        self._voice_pack_store = store
        return store

    def _provider_entries(self):
        if self.tts is not None:
            return self.tts.provider_entries()
        return voice_service.provider_entries(self._voice_store())

    def _provider_kind(self, provider_id: str) -> str:
        for pid, _label, kind in self._provider_entries():
            if pid == provider_id:
                return kind
        return "unknown"

    def _refresh_tts_providers(self, selected: str | None = None) -> None:
        current = (
            selected
            if selected is not None
            else str(self.tts_provider_combo.currentData() or "")
        )
        entries = self._provider_entries()
        self.tts_provider_combo.blockSignals(True)
        self.tts_provider_combo.clear()
        for provider_id, label, _kind in entries:
            self.tts_provider_combo.addItem(label, provider_id)
        index = self.tts_provider_combo.findData(current)
        if index < 0 and current:
            self.tts_provider_combo.addItem(f"{current}（当前不可用）", current)
            index = self.tts_provider_combo.count() - 1
        self.tts_provider_combo.setCurrentIndex(max(0, index))
        self.tts_provider_combo.blockSignals(False)
        self._on_tts_provider_changed()

    def _on_tts_provider_changed(self) -> None:
        provider = str(
            self.tts_provider_combo.currentData() or voice_service.SYSTEM_PROVIDER
        )
        kind = self._provider_kind(provider)
        if kind == "system":
            saved = str(self.config.get("tts.voice", "") or "")
            self.tts_voice_label.setText("系统语音")
            self.tts_voice_combo.setToolTip("")
        elif kind == "edge":
            saved = str(self.config.get("tts.edge_voice", "") or "")
            self.tts_voice_label.setText("在线音色")
            self.tts_voice_combo.setToolTip(
                "微软在线音色：可下拉选择，也可以直接输入任意音色名"
                "（例如 zh-CN-YunyangNeural）。"
            )
        else:
            saved = ""
            self.tts_voice_label.setText("声线包")
            self.tts_voice_combo.setToolTip("")
        self._fill_tts_voice_combo(kind, provider, saved)

        pack = self._voice_store().get(provider) if kind == "pack" else None
        rate_enabled = self._tts_available() and (
            (kind == "system" and bool(self._voice_choices()))
            or (kind == "edge" and voice_synth.edge_available())
            or (kind == "pack" and pack is not None and pack.type == "gptsovits")
        )
        self.tts_rate_slider.setEnabled(bool(rate_enabled))
        self.tts_volume_slider.setEnabled(
            self._tts_available() and kind in ("system", "edge", "pack")
        )
        self._update_tts_default_label()

    def _fill_tts_voice_combo(self, kind: str, provider: str, saved: str) -> None:
        combo = self.tts_voice_combo
        combo.blockSignals(True)
        combo.clear()
        combo.setEditable(kind == "edge")
        if kind == "system":
            combo.addItem("自动（按译文语言选择）", "")
            for info in self._voice_choices():
                combo.addItem(info.name, info.name)
            index = combo.findData(saved)
            if index < 0 and saved:
                # 已保存的语音在当前系统不存在：保留条目，避免静默丢失
                combo.addItem(f"{saved}（当前系统未安装）", saved)
                index = combo.count() - 1
            combo.setCurrentIndex(max(0, index))
        elif kind == "edge":
            if not voice_synth.edge_available():
                combo.addItem("在线语音组件不可用（请重新安装程序）", "")
            else:
                combo.addItem("自动（按译文语言选择，中文默认新闻播报腔）", "")
                for voice in self._edge_choices():
                    combo.addItem(f"{voice.label}（{voice.lang}）", voice.name)
                index = combo.findData(saved)
                if index < 0 and saved:
                    combo.insertItem(1, f"自定义：{saved}", saved)
                    index = 1
                combo.setCurrentIndex(max(0, index))
        else:
            pack = self._voice_store().get(provider)
            if kind == "pack" and pack is not None:
                combo.addItem(f"由声线包决定 · {pack.name}", "")
            elif kind == "custom":
                combo.addItem("由自定义 provider 决定", "")
            else:
                combo.addItem("声线不可用，请在「管理声线」中重新选择", "")
            combo.setCurrentIndex(0)
        combo.blockSignals(False)

    def _voice_combo_value(self, kind: str) -> str:
        if kind == "edge":
            index = self.tts_voice_combo.currentIndex()
            text = self.tts_voice_combo.currentText().strip()
            if index == 0:
                return ""
            if index > 0 and text == self.tts_voice_combo.itemText(index):
                return str(self.tts_voice_combo.itemData(index) or "")
            # 可编辑下拉框：用户直接输入的音色名
            return text
        return str(self.tts_voice_combo.currentData() or "")

    def _ui_voice_profile(self) -> voice_service.VoiceProfile:
        provider = str(
            self.tts_provider_combo.currentData() or voice_service.SYSTEM_PROVIDER
        )
        kind = self._provider_kind(provider)
        voice = self._voice_combo_value(kind) if kind in ("system", "edge") else ""
        return voice_service.VoiceProfile(
            provider=provider,
            voice=voice,
            rate=int(self.tts_rate_slider.value()),
            volume=int(self.tts_volume_slider.value()),
        )

    def _update_tts_default_label(self) -> None:
        profile = self._ui_voice_profile()
        lang = str(self.dst_combo.currentData() or self.config.dst_lang)
        if self.tts is not None:
            self.tts_default_label.setText(self.tts.summary_for(profile, lang))
            return
        self.tts_default_label.setText(f"保存后可在主程序中试听（{lang}）。")

    def _manage_voices(self) -> None:
        dialog = voice_ui.VoiceManagerDialog(
            self.config, self._voice_store(), tts=self.tts, parent=self
        )
        dialog.changed.connect(self._on_voices_changed)
        dialog.exec()
        self._on_voices_changed()

    def _on_voices_changed(self) -> None:
        self._voice_store().reload()
        if self.tts is not None:
            self.tts.refresh_voices()
        available = {entry[0] for entry in self._provider_entries()}
        current = str(self.tts_provider_combo.currentData() or "")
        if current not in available:
            current = str(
                self.config.get("tts.provider", voice_service.SYSTEM_PROVIDER) or ""
            )
        self._refresh_tts_providers(current)

    def _tts_preview(self) -> None:
        if self.tts is None:
            self.tts_preview_label.setText("请从主程序打开设置后再试听。")
            return
        ok = self.tts.preview(
            profile=self._ui_voice_profile(),
            lang=str(self.dst_combo.currentData() or self.config.dst_lang),
        )
        self.tts_preview_label.setText(
            "已发送试听，请留意声音。" if ok else "当前声线无法朗读（检查系统语音/声线来源）"
        )

    def _load_speech_values(self) -> None:
        profile = voice_service.VoiceProfile.from_config(self.config.get("tts", {}))
        self._refresh_tts_providers(profile.provider)
        self.tts_rate_slider.setValue(profile.rate)
        self.tts_rate_label.setText(f"{profile.rate:+d}" if profile.rate else "0")
        self.tts_volume_slider.setValue(profile.volume)
        self.tts_volume_label.setText(str(profile.volume))
        self.tts_auto_read_check.setChecked(bool(self.config.get("tts.auto_read", False)))
        self._on_tts_provider_changed()

    def _collect_speech_settings(self) -> dict:
        provider = str(
            self.tts_provider_combo.currentData() or voice_service.SYSTEM_PROVIDER
        )
        kind = self._provider_kind(provider)
        # 系统语音与在线音色分开保存，切换来源时不会互相覆盖
        system_voice = (
            self._voice_combo_value("system")
            if kind == "system"
            else str(self.config.get("tts.voice", "") or "")
        )
        edge_voice = (
            self._voice_combo_value("edge")
            if kind == "edge"
            else str(self.config.get("tts.edge_voice", "") or "")
        )
        return {
            "provider": provider,
            "voice": system_voice,
            "edge_voice": edge_voice,
            "rate": int(self.tts_rate_slider.value()),
            "volume": int(self.tts_volume_slider.value()),
            "auto_read": bool(self.tts_auto_read_check.isChecked()),
        }

    def _tts_available(self) -> bool:
        if self.tts is not None:
            return bool(self.tts.available)
        return bool(
            tts_core.list_voice_infos()
            or voice_synth.edge_available()
            or self._voice_store().packs
        )

    def _build_speech_tab(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        behavior = QtWidgets.QGroupBox("朗读行为")
        bform = QtWidgets.QFormLayout(behavior)
        self.tts_auto_read_check = QtWidgets.QCheckBox("翻译完成后自动朗读译文")
        if self._tts_available():
            self.tts_auto_read_check.setToolTip(
                "超过约 600 字的译文会自动跳过，避免一次读好几分钟；"
                "仍可在结果窗口点「朗读」听全文。"
            )
        else:
            self.tts_auto_read_check.setEnabled(False)
            self.tts_auto_read_check.setToolTip("没有可用的语音组件（pywin32 / 系统语音）")
        bform.addRow(self.tts_auto_read_check)
        behavior_hint = QtWidgets.QLabel(
            "关闭电子宠物后朗读仍然可用；结果弹窗的「朗读 / 停止」和托盘的"
            "「朗读上次译文」都会使用这里的声线。"
        )
        behavior_hint.setObjectName("hint")
        behavior_hint.setWordWrap(True)
        bform.addRow("", behavior_hint)
        layout.addWidget(behavior)

        voice_group = QtWidgets.QGroupBox("声线")
        vform = QtWidgets.QFormLayout(voice_group)
        provider_row = QtWidgets.QHBoxLayout()
        self.tts_provider_combo = QtWidgets.QComboBox()
        provider_row.addWidget(self.tts_provider_combo, 1)
        self.tts_manage_button = QtWidgets.QPushButton("管理声线…")
        self.tts_manage_button.setToolTip(
            "导入声线包、新建 GPT-SoVITS 声线（曼波音等）、试听与删除"
        )
        self.tts_manage_button.clicked.connect(self._manage_voices)
        provider_row.addWidget(self.tts_manage_button)
        vform.addRow("声线来源", provider_row)

        self.tts_voice_label = QtWidgets.QLabel("系统语音")
        self.tts_voice_combo = QtWidgets.QComboBox()
        vform.addRow(self.tts_voice_label, self.tts_voice_combo)

        self.tts_default_label = QtWidgets.QLabel("")
        self.tts_default_label.setObjectName("hint")
        self.tts_default_label.setWordWrap(True)
        vform.addRow("默认声线", self.tts_default_label)

        rate_row = QtWidgets.QHBoxLayout()
        self.tts_rate_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.tts_rate_slider.setRange(-10, 10)
        self.tts_rate_slider.setPageStep(2)
        self.tts_rate_label = QtWidgets.QLabel("0")
        self.tts_rate_label.setFixedWidth(40)
        self.tts_rate_label.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
        )
        self.tts_rate_slider.valueChanged.connect(
            lambda value: self.tts_rate_label.setText(f"{value:+d}" if value else "0")
        )
        rate_row.addWidget(self.tts_rate_slider, 1)
        rate_row.addWidget(self.tts_rate_label)
        vform.addRow("语速", rate_row)

        volume_row = QtWidgets.QHBoxLayout()
        self.tts_volume_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.tts_volume_slider.setRange(0, 100)
        self.tts_volume_slider.setPageStep(10)
        self.tts_volume_label = QtWidgets.QLabel("100")
        self.tts_volume_label.setFixedWidth(40)
        self.tts_volume_label.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
        )
        self.tts_volume_slider.valueChanged.connect(
            lambda value: self.tts_volume_label.setText(str(value))
        )
        volume_row.addWidget(self.tts_volume_slider, 1)
        volume_row.addWidget(self.tts_volume_label)
        vform.addRow("音量", volume_row)

        test_row = QtWidgets.QHBoxLayout()
        self.tts_preview_button = QtWidgets.QPushButton("试听默认声线")
        self.tts_preview_button.clicked.connect(self._tts_preview)
        self.tts_preview_label = QtWidgets.QLabel("")
        self.tts_preview_label.setObjectName("hint")
        self.tts_preview_label.setWordWrap(True)
        test_row.addWidget(self.tts_preview_button)
        test_row.addWidget(self.tts_preview_label, 1)
        vform.addRow("试听", test_row)

        voice_hint = QtWidgets.QLabel(
            "系统语音在本机离线朗读；微软在线语音需要联网，简体中文默认使用新闻播报腔"
            "（云扬），也可以选解说、方言和英文音色。\n"
            "曼波音等 AI 声线：先安装并启动 GPT-SoVITS 的 api_v2.py，再点"
            "「管理声线…」新建或导入声线包（详见 docs/VOICES.md）。"
            "声线包不支持的语言会自动回退系统语音，朗读失败会弹出提示。"
        )
        voice_hint.setObjectName("hint")
        voice_hint.setWordWrap(True)
        vform.addRow("", voice_hint)
        layout.addWidget(voice_group)
        layout.addStretch(1)

        self.tts_provider_combo.currentIndexChanged.connect(self._on_tts_provider_changed)
        self.tts_voice_combo.currentIndexChanged.connect(
            lambda _index=0: self._update_tts_default_label()
        )
        self.tts_voice_combo.editTextChanged.connect(
            lambda _text="": self._update_tts_default_label()
        )
        self.dst_combo.currentIndexChanged.connect(
            lambda _index=0: self._update_tts_default_label()
        )
        if not self._tts_available():
            for widget in (
                self.tts_provider_combo,
                self.tts_voice_combo,
                self.tts_rate_slider,
                self.tts_volume_slider,
                self.tts_preview_button,
            ):
                widget.setEnabled(False)
            self.tts_default_label.setText("未检测到可用的声线组件，朗读不可用。")
        return page

    # ---------- 阅读模式 ----------
    def _build_reader_tab(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        intro = QtWidgets.QLabel(
            "看漫画或小说时不用再每次截图：按阅读模式热键（默认 Ctrl+Alt+R，可在「热键」页修改），"
            "框选一块文字区域，之后翻页/滚动会自动识别并翻译，结果显示在置顶的阅读面板里。\n"
            "开启后屏幕上会显示蓝色「捕获框」，标出正在翻译的画面：框内可以直接点击/滚动，"
            "拖动蓝框边框可移动，拖四边/四角可缩放，捕获框不会打断正常操作。\n"
            "面板可拖动标题栏移动、拖右下角缩放；面板比监测区域大时，截图瞬间会自动隐藏面板。"
        )
        intro.setObjectName("hint")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.reader_engine_hint = QtWidgets.QLabel("")
        self.reader_engine_hint.setObjectName("recommend")
        self.reader_engine_hint.setWordWrap(True)
        layout.addWidget(self.reader_engine_hint)

        options = QtWidgets.QGroupBox("检测与显示")
        form = QtWidgets.QFormLayout(options)
        self.reader_interval_spin = QtWidgets.QSpinBox()
        self.reader_interval_spin.setRange(300, 3000)
        self.reader_interval_spin.setSingleStep(100)
        self.reader_interval_spin.setSuffix(" 毫秒")
        self.reader_interval_spin.setToolTip("多久检查一次画面变化；越小越灵敏，但更占 CPU。")
        form.addRow("检测间隔", self.reader_interval_spin)

        self.reader_settle_spin = QtWidgets.QSpinBox()
        self.reader_settle_spin.setRange(200, 2000)
        self.reader_settle_spin.setSingleStep(100)
        self.reader_settle_spin.setSuffix(" 毫秒")
        self.reader_settle_spin.setToolTip(
            "画面停止变化多久后才开始识别，避免翻页动画/滚动中途被截取。"
        )
        form.addRow("稳定判定", self.reader_settle_spin)

        self.reader_sensitivity_combo = QtWidgets.QComboBox()
        for key, label in reader_service.SENSITIVITY_LABELS.items():
            self.reader_sensitivity_combo.addItem(label, key)
        form.addRow("变化灵敏度", self.reader_sensitivity_combo)

        self.reader_auto_read_check = QtWidgets.QCheckBox("新增译文自动朗读（使用「朗读」页声线）")
        form.addRow(self.reader_auto_read_check)

        self.reader_auto_scroll_check = QtWidgets.QCheckBox("新译文出现时自动跳到最新")
        self.reader_auto_scroll_check.setToolTip(
            "默认开启：每次翻译后自动显示最新内容；最新一段比面板还长时显示它的开头。\n"
            "关闭后只有当你停留在底部时才自动跟随。"
        )
        form.addRow(self.reader_auto_scroll_check)

        self.reader_newest_top_check = QtWidgets.QCheckBox("最新译文显示在最上面（倒序）")
        self.reader_newest_top_check.setToolTip(
            "默认关闭：最新译文追加在底部。\n"
            "开启后新译文显示在最上面，也可以随时点阅读面板顶部的「最新在上/下」切换。"
        )
        form.addRow(self.reader_newest_top_check)

        self.reader_show_frame_check = QtWidgets.QCheckBox(
            "显示可视化捕获框（蓝框标出正在翻译的画面）"
        )
        self.reader_show_frame_check.setToolTip(
            "默认开启：屏幕上用蓝框标出正在翻译的区域，方便确认抓取范围。\n"
            "框内点击会穿透给下面的阅读软件，不影响正常操作；拖动蓝框边框可移动、拖四边/四角可缩放。\n"
            "也可以随时点阅读面板右上角的「捕获框」按钮隐藏/显示。"
        )
        form.addRow(self.reader_show_frame_check)

        self.reader_keep_spin = QtWidgets.QSpinBox()
        self.reader_keep_spin.setRange(5, 100)
        self.reader_keep_spin.setSuffix(" 段")
        self.reader_keep_spin.setToolTip("面板最多保留多少段译文，超出后自动移除最旧的。")
        form.addRow("面板保留", self.reader_keep_spin)
        layout.addWidget(options)

        actions = QtWidgets.QGroupBox("操作")
        action_layout = QtWidgets.QVBoxLayout(actions)
        row = QtWidgets.QHBoxLayout()
        self.reader_start_button = QtWidgets.QPushButton("开始阅读模式（框选区域）")
        self.reader_start_button.setObjectName("primary")
        self.reader_start_button.clicked.connect(self._reader_start_clicked)
        row.addWidget(self.reader_start_button)
        self.reader_reselect_button = QtWidgets.QPushButton("重新框选")
        self.reader_reselect_button.clicked.connect(self._reader_reselect_clicked)
        row.addWidget(self.reader_reselect_button)
        self.reader_stop_button = QtWidgets.QPushButton("关闭阅读模式")
        self.reader_stop_button.clicked.connect(self._reader_stop_clicked)
        row.addWidget(self.reader_stop_button)
        row.addStretch(1)
        action_layout.addLayout(row)
        self.reader_status_label = QtWidgets.QLabel("")
        self.reader_status_label.setObjectName("hint")
        self.reader_status_label.setWordWrap(True)
        action_layout.addWidget(self.reader_status_label)
        layout.addWidget(actions)

        tips = QtWidgets.QLabel(
            "使用建议：\n"
            "• 漫画：框选对话框/气泡集中的区域；页面留白多时可只框文字部分，识别更快。\n"
            "• 小说：框选正文区域（避开工具栏/页码），翻页后会自动追加一段译文。\n"
            "• 蓝框（捕获框）就是实际抓取的范围：翻页后如果蓝框位置不对，直接拖蓝框边框移到文字上即可，\n"
            "  不需要重新框选；拖动时显示「调整捕获区」，松手后会自动翻译新画面。\n"
            "• 翻译面板不要遮住文字；若遮住了，可拖动面板或缩小监测区域。\n"
            "• 相同内容会被自动跳过；点面板「清空」可重新开始。阅读翻译同样写入历史记录。\n"
            "• 阅读模式使用当前「翻译引擎」顺序和「朗读」页声线（自动朗读需在上面勾选）；"
            "连续翻页/长文建议用 OpenAI 兼容引擎，免费 MyMemory 更容易限流或译文出错。"
        )
        tips.setObjectName("hint")
        tips.setWordWrap(True)
        layout.addWidget(tips)
        layout.addStretch(1)

        if self.reader is None:
            for widget in (
                self.reader_start_button,
                self.reader_reselect_button,
                self.reader_stop_button,
            ):
                widget.setEnabled(False)
            self.reader_status_label.setText("请从主程序打开设置后再使用阅读模式。")
        return page

    def _reader_start_clicked(self) -> None:
        if self.reader is None:
            self.reader_status_label.setText("请从主程序打开设置后再使用阅读模式。")
            return
        self.reader.start(reselect=True)
        self.reader_status_label.setText("请在弹出的遮罩上框选阅读区域（Esc 取消）。")

    def _reader_reselect_clicked(self) -> None:
        if self.reader is None:
            self.reader_status_label.setText("请从主程序打开设置后再使用阅读模式。")
            return
        self.reader.select_region()
        self.reader_status_label.setText("请重新框选监测区域（Esc 取消）。")

    def _reader_stop_clicked(self) -> None:
        if self.reader is None:
            self.reader_status_label.setText("请从主程序打开设置后再使用阅读模式。")
            return
        self.reader.stop()
        self.reader_status_label.setText("阅读模式已关闭。")

    def _load_reader_values(self) -> None:
        settings = reader_service.ReaderSettings.from_config(self.config)
        self.reader_interval_spin.setValue(settings.interval_ms)
        self.reader_settle_spin.setValue(settings.settle_ms)
        index = self.reader_sensitivity_combo.findData(settings.sensitivity)
        if index >= 0:
            self.reader_sensitivity_combo.setCurrentIndex(index)
        self.reader_auto_read_check.setChecked(bool(settings.auto_read))
        self.reader_auto_scroll_check.setChecked(bool(settings.auto_scroll))
        self.reader_newest_top_check.setChecked(bool(settings.newest_on_top))
        self.reader_show_frame_check.setChecked(bool(settings.show_frame))
        self.reader_keep_spin.setValue(settings.keep_entries)
        if self.reader is None:
            self.reader_status_label.setText("请从主程序打开设置后再使用阅读模式。")
        elif self.reader.running:
            self.reader_status_label.setText("阅读模式运行中（按热键或托盘菜单可关闭）。")
        elif settings.region:
            self.reader_status_label.setText(
                "已保存监测区域：点「开始阅读模式」直接使用；要换区域点「重新框选」。"
            )
        else:
            self.reader_status_label.setText(
                "还没有监测区域：点「开始阅读模式」先框选一块漫画/小说文字区域。"
            )
        self._refresh_reader_engine_hint()

    def _collect_reader_settings(self) -> dict:
        return {
            "interval_ms": int(self.reader_interval_spin.value()),
            "settle_ms": int(self.reader_settle_spin.value()),
            "sensitivity": str(
                self.reader_sensitivity_combo.currentData() or "medium"
            ),
            "auto_read": bool(self.reader_auto_read_check.isChecked()),
            "auto_scroll": bool(self.reader_auto_scroll_check.isChecked()),
            "newest_on_top": bool(self.reader_newest_top_check.isChecked()),
            "show_frame": bool(self.reader_show_frame_check.isChecked()),
            "keep_entries": int(self.reader_keep_spin.value()),
        }

    # ---------- 直播字幕 ----------
    def _connect_live_signals(self) -> None:
        if self.live is None or self._live_connected:
            return
        self.live.status_changed.connect(self._on_live_status_changed)
        self.live.running_changed.connect(self._on_live_running_changed)
        self.live.paused_changed.connect(self._on_live_paused_changed)
        self.live.level_changed.connect(self._on_live_level)
        self.live.model_required.connect(self._on_live_model_required)
        self.live.locked_changed.connect(lambda _locked: self._refresh_live_controls())
        self._live_connected = True
        self._refresh_live_controls()
        try:
            self.live_status_label.setText(self.live.status_text)
        except Exception:  # noqa: BLE001
            pass

    def _load_live_values(self) -> None:
        settings = LiveSettings.from_config(self.config)
        self.live_enabled_check.blockSignals(True)
        self.live_enabled_check.setChecked(settings.enabled)
        self.live_enabled_check.blockSignals(False)

        for combo, value in (
            (self.live_source_combo, settings.audio_source),
            (self.live_src_combo, settings.src),
            (self.live_dst_combo, settings.dst),
        ):
            index = combo.findData(value)
            if index >= 0:
                combo.setCurrentIndex(index)

        self.live_model_combo.blockSignals(True)
        self.live_model_combo.clear()
        for model_id in MODEL_IDS:
            spec = MODEL_SPECS[model_id]
            self.live_model_combo.addItem(
                f"{spec.id} · {spec.size_text} · {spec.label}", model_id
            )
        index = self.live_model_combo.findData(settings.asr_model)
        self.live_model_combo.setCurrentIndex(index if index >= 0 else 0)
        self.live_model_combo.blockSignals(False)

        index = self.live_silence_combo.findData(settings.vad_silence_ms)
        if index >= 0:
            self.live_silence_combo.setCurrentIndex(index)
        self.live_max_segment_spin.setValue(int(round(settings.max_segment_sec)))
        self.live_prompt_edit.setPlainText(settings.prompt)
        self.live_show_source_check.setChecked(settings.show_source)
        self.live_show_previous_check.setChecked(settings.show_previous)
        self.live_font_spin.setValue(settings.subtitle_font_size)
        self.live_opacity_slider.setValue(int(round(settings.subtitle_opacity * 100)))
        self.live_opacity_label.setText(f"{int(round(settings.subtitle_opacity * 100))}%")
        self.live_locked_check.blockSignals(True)
        self.live_locked_check.setChecked(settings.subtitle_locked)
        self.live_locked_check.blockSignals(False)

        self.live_device_combo.clear()
        self.live_device_combo.addItem("系统默认设备", "")
        self._select_live_device(settings.input_device)
        self._refresh_live_model_status()
        self.live_progress.setVisible(False)
        self.live_progress_label.setText("")
        self.live_test_label.setText("")
        self._refresh_live_controls()
        self._refresh_live_engine_hint()

    def _collect_live_settings(self) -> dict:
        model_id = str(self.live_model_combo.currentData() or DEFAULT_MODEL_ID)
        if model_id not in MODEL_IDS:
            model_id = DEFAULT_MODEL_ID
        return {
            "enabled": bool(self.live_enabled_check.isChecked()),
            "src": str(self.live_src_combo.currentData() or "ja"),
            "dst": str(self.live_dst_combo.currentData() or "zh-CN"),
            "audio_source": str(self.live_source_combo.currentData() or "loopback"),
            "input_device": str(self.live_device_combo.currentData() or ""),
            "asr_model": model_id,
            "vad_silence_ms": int(self.live_silence_combo.currentData() or 550),
            "max_segment_sec": float(self.live_max_segment_spin.value()),
            "prompt": self.live_prompt_edit.toPlainText().strip(),
            "show_source": bool(self.live_show_source_check.isChecked()),
            "show_previous": bool(self.live_show_previous_check.isChecked()),
            "subtitle_font_size": int(self.live_font_spin.value()),
            "subtitle_opacity": round(float(self.live_opacity_slider.value()) / 100.0, 2),
            "subtitle_locked": bool(self.live_locked_check.isChecked()),
        }

    # ---------- 直播：模型 ----------
    def _live_model_spec(self) -> ModelSpec:
        model_id = str(self.live_model_combo.currentData() or DEFAULT_MODEL_ID)
        return MODEL_SPECS.get(model_id, MODEL_SPECS[DEFAULT_MODEL_ID])

    def _live_model_path(self):
        configured = str(self.config.get("live.asr_model_dir", "") or "")
        return model_dir(self._live_model_spec(), configured)

    def _refresh_live_model_status(self) -> None:
        if not hasattr(self, "live_model_combo"):
            return
        spec = self._live_model_spec()
        status = model_status(spec, str(self.config.get("live.asr_model_dir", "") or ""))
        self.live_model_note.setText(f"{spec.note}\n模型来源：{spec.repo}")
        if status["installed"]:
            self.live_model_status_label.setObjectName("ok")
            self.live_model_status_label.setText(
                f"✅ 已下载 · {status['size_text']} · {status['dir']}"
            )
            self.live_download_button.setText("校验 / 修复模型")
        else:
            self.live_model_status_label.setObjectName("hint")
            missing = "、".join(status["missing"][:3])
            self.live_model_status_label.setText(
                f"未下载（约 {spec.size_text}）· {status['dir']}"
                + (f"\n缺少：{missing}" if missing else "")
            )
            self.live_download_button.setText("下载模型")
        self._restyle(self.live_model_status_label)
        self.live_open_folder_button.setEnabled(True)

    def _on_live_model_changed(self, _index: int = 0) -> None:
        self._refresh_live_model_status()
        self.live_progress_label.setText("")

    def _on_live_open_folder(self) -> None:
        path = self._live_model_path()
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(path)))

    def _on_live_download(self) -> None:
        if self._download_worker is not None and self._download_worker.isRunning():
            return
        if self.live is not None and (self.live.running or self.live.paused):
            QtWidgets.QMessageBox.information(
                self,
                "请先停止直播字幕",
                "直播字幕正在运行。请先从托盘关闭直播字幕，再下载/更新识别模型。",
            )
            return
        spec = self._live_model_spec()
        status = model_status(spec, str(self.config.get("live.asr_model_dir", "") or ""))
        if status["installed"]:
            answer = QtWidgets.QMessageBox.question(
                self,
                "重新下载模型",
                f"{spec.id} 模型已存在。重新下载会覆盖/修复模型文件，继续吗？",
                QtWidgets.QMessageBox.StandardButton.Yes
                | QtWidgets.QMessageBox.StandardButton.No,
                QtWidgets.QMessageBox.StandardButton.No,
            )
            if answer != QtWidgets.QMessageBox.StandardButton.Yes:
                return
        target = str(model_dir(spec, str(self.config.get("live.asr_model_dir", "") or "")))
        endpoint = str(
            self.config.get("live.asr_endpoint", "https://hf-mirror.com")
            or "https://hf-mirror.com"
        )
        worker = _LiveModelDownloadWorker(spec, target, endpoint, self)
        self._download_worker = worker
        worker.progress.connect(self._on_live_download_progress)
        worker.ready.connect(self._on_live_download_ready)
        worker.error.connect(self._on_live_download_error)
        worker.cancelled.connect(self._on_live_download_cancelled)
        worker.finished.connect(self._on_live_download_finished)
        self._track(worker)
        self.live_download_button.setEnabled(False)
        self.live_cancel_button.setVisible(True)
        self.live_cancel_button.setEnabled(True)
        self.live_progress.setVisible(True)
        self.live_progress.setValue(0)
        self.live_progress_label.setObjectName("hint")
        self.live_progress_label.setText(f"准备下载 {spec.id}（约 {spec.size_text}）…")
        self._restyle(self.live_progress_label)
        self.live_model_combo.setEnabled(False)
        worker.start()

    def _on_live_cancel_download(self) -> None:
        if self._download_worker is not None:
            self.live_cancel_button.setEnabled(False)
            self.live_progress_label.setText("正在取消…")
            self._download_worker.cancel()

    def _on_live_download_progress(self, payload: dict) -> None:
        percent = float(payload.get("percent") or 0.0)
        self.live_progress.setValue(int(max(0, min(100, percent))))
        speed = float(payload.get("speed") or 0.0) / (1024 * 1024)
        downloaded = float(payload.get("downloaded") or 0.0) / (1024 * 1024)
        total = float(payload.get("total") or 0.0) / (1024 * 1024)
        filename = str(payload.get("filename") or "")
        self.live_progress_label.setText(
            f"{percent:.1f}% · {downloaded:.1f}/{total:.1f} MB · {speed:.1f} MB/s"
            + (f" · {filename}" if filename else "")
        )

    def _on_live_download_ready(self, path: str) -> None:
        self.live_progress.setValue(100)
        self.live_progress_label.setObjectName("ok")
        self.live_progress_label.setText(f"✅ 模型下载完成：{path}")
        self._restyle(self.live_progress_label)
        self.live_model_combo.setEnabled(True)
        self.live_download_button.setEnabled(True)
        self.live_cancel_button.setVisible(False)
        self._refresh_live_model_status()

    def _on_live_download_error(self, message: str) -> None:
        self.live_progress_label.setObjectName("error")
        self.live_progress_label.setText(f"下载失败：{message}")
        self._restyle(self.live_progress_label)
        self.live_model_combo.setEnabled(True)
        self.live_download_button.setEnabled(True)
        self.live_cancel_button.setVisible(False)

    def _on_live_download_cancelled(self) -> None:
        self.live_progress_label.setObjectName("hint")
        self.live_progress_label.setText("已取消下载；再次点击会从断点继续。")
        self._restyle(self.live_progress_label)
        self.live_model_combo.setEnabled(True)
        self.live_download_button.setEnabled(True)
        self.live_cancel_button.setVisible(False)

    def _on_live_download_finished(self) -> None:
        self._download_worker = None

    # ---------- 直播：设备 ----------
    def _select_live_device(self, device_name: str) -> None:
        index = self.live_device_combo.findData(device_name)
        self.live_device_combo.setCurrentIndex(index if index >= 0 else 0)

    def _on_live_source_changed(self, _index: int = 0) -> None:
        self._refresh_live_devices()

    def _refresh_live_devices(self) -> None:
        if self._device_worker is not None and self._device_worker.isRunning():
            return
        source = str(self.live_source_combo.currentData() or "loopback")
        current = str(self.live_device_combo.currentData() or "")
        if not current:
            current = str(self.config.get("live.input_device", "") or "")
        self.live_refresh_button.setEnabled(False)
        self.live_device_combo.setEnabled(False)
        self.live_device_combo.clear()
        self.live_device_combo.addItem("正在扫描设备…", "")
        worker = _LiveDeviceScanWorker(source, self)
        self._device_worker = worker
        worker.result.connect(lambda devices: self._on_live_devices_ready(devices, current))
        worker.error.connect(self._on_live_devices_error)
        worker.finished.connect(self._on_live_device_scan_finished)
        self._track(worker)
        worker.start()

    def _on_live_devices_ready(self, devices, wanted: str = "") -> None:
        self._live_devices = list(devices or [])
        self.live_device_combo.clear()
        self.live_device_combo.addItem("系统默认设备（推荐）", "")
        for device in self._live_devices:
            label = device.name
            if device.is_default:
                label += "（默认）"
            self.live_device_combo.addItem(label, device.name)
            self.live_device_combo.setItemData(
                self.live_device_combo.count() - 1,
                f"{device.source} · {device.sample_rate} Hz · {device.channels} 声道",
                QtCore.Qt.ItemDataRole.ToolTipRole,
            )
        if wanted:
            index = self.live_device_combo.findData(wanted)
            if index >= 0:
                self.live_device_combo.setCurrentIndex(index)
        if not self._live_devices:
            self.live_device_combo.addItem("没有找到可采集设备", "")
        self.live_device_combo.setEnabled(True)
        self.live_refresh_button.setEnabled(True)

    def _on_live_devices_error(self, message: str) -> None:
        self.live_device_combo.clear()
        self.live_device_combo.addItem("系统默认设备", "")
        self.live_device_combo.setEnabled(True)
        self.live_refresh_button.setEnabled(True)
        self.live_test_label.setObjectName("error")
        self.live_test_label.setText(f"扫描设备失败：{message}")
        self._restyle(self.live_test_label)

    def _on_live_device_scan_finished(self) -> None:
        self._device_worker = None

    def _on_live_test_audio(self) -> None:
        if self._device_test_worker is not None and self._device_test_worker.isRunning():
            return
        if self.live is not None and self.live.running:
            self.live_test_label.setText("直播字幕运行中，请先停止后再测试设备。")
            return
        source = str(self.live_source_combo.currentData() or "loopback")
        device = str(self.live_device_combo.currentData() or "")
        self.live_test_button.setEnabled(False)
        self.live_test_label.setObjectName("hint")
        self.live_test_label.setText("正在采集 3 秒…请让直播/视频发出声音")
        worker = _LiveDeviceTestWorker(source, device, self)
        self._device_test_worker = worker
        worker.result.connect(self._on_live_test_result)
        worker.error.connect(self._on_live_test_error)
        worker.finished.connect(self._on_live_test_finished)
        self._track(worker)
        worker.start()

    def _on_live_test_result(self, result) -> None:
        self.live_test_button.setEnabled(True)
        if isinstance(result, AudioTestResult):
            self.live_level_bar.setValue(result.percent)
            self.live_level_label.setText(f"{result.percent}%")
            self.live_test_label.setObjectName("ok" if result.ok else "error")
            self.live_test_label.setText(result.summary())
        else:
            self.live_test_label.setObjectName("error")
            self.live_test_label.setText(str(result))
        self._restyle(self.live_test_label)

    def _on_live_test_error(self, message: str) -> None:
        self.live_test_button.setEnabled(True)
        self.live_test_label.setObjectName("error")
        self.live_test_label.setText(f"测试失败：{message}")
        self._restyle(self.live_test_label)

    def _on_live_test_finished(self) -> None:
        self._device_test_worker = None

    # ---------- 直播：状态/字幕窗 ----------
    def _on_live_level(self, level: int) -> None:
        self.live_level_bar.setValue(max(0, min(100, int(level))))
        self.live_level_label.setText(f"{int(level)}%")

    def _on_live_status_changed(self, text: str, level: str) -> None:
        self.live_status_label.setText(text)
        self.live_status_label.setObjectName(
            "error" if level == "error" else ("ok" if level == "listening" else "hint")
        )
        self._restyle(self.live_status_label)

    def _on_live_running_changed(self, running: bool) -> None:
        self._refresh_live_controls()
        if not running:
            self.live_level_bar.setValue(0)
            self.live_level_label.setText("0%")

    def _on_live_paused_changed(self, paused: bool) -> None:
        self._refresh_live_controls()

    def _on_live_model_required(self, model_id: str, size_text: str) -> None:
        index = self.live_model_combo.findData(model_id)
        if index >= 0:
            self.live_model_combo.setCurrentIndex(index)
        self.live_status_label.setObjectName("error")
        self.live_status_label.setText(
            f"需要先下载识别模型 {model_id}（约 {size_text}）：请点下方「下载模型」。"
        )
        self._restyle(self.live_status_label)
        self._refresh_live_model_status()

    def _refresh_live_controls(self) -> None:
        if not hasattr(self, "live_edit_button"):
            return
        has_live = self.live is not None
        running = bool(getattr(self.live, "running", False)) if has_live else False
        paused = bool(getattr(self.live, "paused", False)) if has_live else False
        self.live_edit_button.setEnabled(has_live)
        self.live_reset_button.setEnabled(has_live)
        self.live_test_button.setEnabled(has_live and not running)
        if not has_live:
            self.live_status_label.setObjectName("hint")
            self.live_status_label.setText("请从主程序打开设置后再开启直播字幕。")
        elif not self.live_status_label.text().strip():
            self.live_status_label.setText(
                "已暂停" if paused else ("运行中" if running else "已停止")
            )
        window = getattr(self.live, "window", None) if has_live else None
        locked = bool(window.locked) if window is not None else bool(
            self.config.get("live.subtitle_locked", True)
        )
        self.live_locked_check.blockSignals(True)
        self.live_locked_check.setChecked(locked)
        self.live_locked_check.blockSignals(False)

    def _on_live_locked_toggled(self, checked: bool) -> None:
        if self.live is None:
            return
        if checked:
            self.live.lock_subtitles()
        else:
            self.live.edit_subtitles()

    def _on_live_edit(self) -> None:
        if self.live is None:
            return
        window = self.live.window
        if window is not None and not window.locked:
            self.live.lock_subtitles()
        else:
            self.live.edit_subtitles()
        self._refresh_live_controls()

    def _on_live_reset(self) -> None:
        if self.live is None:
            return
        self.live.reset_subtitle_position()
        self._refresh_live_controls()

    def _refresh_live_engine_hint(self) -> None:
        label = getattr(self, "live_engine_hint", None)
        if label is None:
            return
        base = (
            "直播字幕建议使用 OpenAI 兼容引擎（DeepSeek / Ollama 等）。\n"
            "免费引擎 MyMemory 有每日额度、按短片段翻译，连续语音时更容易限流、漏句或译文不连贯。"
        )
        preferred = self._preferred_engine_id()
        if preferred == "openai":
            status = "✅ 当前首选：OpenAI 兼容引擎，适合直播字幕。"
        elif preferred == "mymemory":
            status = (
                "⚠ 当前首选：MyMemory（免费）。建议到「翻译引擎」页启用 OpenAI 兼容引擎，"
                "并「上移」调整为首选。"
            )
        elif preferred == "deepl":
            status = (
                "当前首选：DeepL。直播字幕更推荐 OpenAI 兼容引擎"
                "（DeepSeek / Ollama 等），口语翻译会更自然。"
            )
        elif preferred:
            status = f"当前首选：{ENGINE_LABELS.get(preferred, preferred)}。"
        else:
            status = "⚠ 当前未启用任何翻译引擎：直播字幕无法工作，请启用 OpenAI 兼容引擎。"
        label.setText(f"{base}\n{status}（设置保存后生效）")

    def _build_live_tab(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        outer = QtWidgets.QVBoxLayout(page)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(10)

        intro = QtWidgets.QLabel(
            "直播字幕：把正在播放的日语直播/视频声音实时转成中文字幕。\n"
            "按 Ctrl+Alt+L（可在「热键」页修改）或托盘菜单「直播字幕」开关；"
            "字幕窗默认锁定并整块点击穿透，不会挡住播放器。需要移动/缩放时，"
            "从托盘或本页进入「调整字幕位置」，完成后重新锁定即可。"
        )
        intro.setObjectName("hint")
        intro.setWordWrap(True)
        outer.addWidget(intro)

        self.live_engine_hint = QtWidgets.QLabel("")
        self.live_engine_hint.setObjectName("recommend")
        self.live_engine_hint.setWordWrap(True)
        outer.addWidget(self.live_engine_hint)

        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        content = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 6, 0)
        layout.setSpacing(10)

        # ---------- 开关/状态 ----------
        start_group = QtWidgets.QGroupBox("直播字幕开关")
        start_form = QtWidgets.QFormLayout(start_group)
        self.live_enabled_check = QtWidgets.QCheckBox(
            "随程序启动自动开启直播字幕（也可以随时用热键开关）"
        )
        self.live_enabled_check.setToolTip(
            "只是自动启动开关；关闭它不会禁用热键/托盘里的手动开关。"
        )
        start_form.addRow(self.live_enabled_check)
        self.live_status_label = QtWidgets.QLabel("已停止")
        self.live_status_label.setObjectName("hint")
        self.live_status_label.setWordWrap(True)
        start_form.addRow("状态", self.live_status_label)
        start_hint = QtWidgets.QLabel(
            "第一次使用需要先选择识别模型并下载（small 约 461MB）。模型只在本机运行，"
            "音频不会上传；识别出的文字会发送到你配置的翻译引擎。"
        )
        start_hint.setObjectName("hint")
        start_hint.setWordWrap(True)
        start_form.addRow("", start_hint)
        layout.addWidget(start_group)

        # ---------- 音频 ----------
        audio_group = QtWidgets.QGroupBox("音频来源")
        audio_form = QtWidgets.QFormLayout(audio_group)
        self.live_source_combo = QtWidgets.QComboBox()
        self.live_source_combo.addItem("系统声音（扬声器回环，推荐）", "loopback")
        self.live_source_combo.addItem("麦克风", "mic")
        self.live_source_combo.setToolTip(
            "系统声音：抓取扬声器/耳机正在播放的声音，适合直播、视频、会议。\n"
            "麦克风：抓取本机麦克风，适合现场说话或外部播放器的声音。"
        )
        audio_form.addRow("来源", self.live_source_combo)

        device_row = QtWidgets.QHBoxLayout()
        self.live_device_combo = QtWidgets.QComboBox()
        self.live_device_combo.addItem("系统默认设备", "")
        self.live_device_combo.setSizeAdjustPolicy(
            QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.live_device_combo.setMinimumContentsLength(28)
        device_row.addWidget(self.live_device_combo, 1)
        self.live_refresh_button = QtWidgets.QPushButton("刷新")
        self.live_refresh_button.setFixedWidth(64)
        self.live_refresh_button.clicked.connect(self._refresh_live_devices)
        device_row.addWidget(self.live_refresh_button)
        audio_form.addRow("设备", device_row)

        level_row = QtWidgets.QHBoxLayout()
        self.live_level_bar = QtWidgets.QProgressBar()
        self.live_level_bar.setRange(0, 100)
        self.live_level_bar.setValue(0)
        self.live_level_bar.setTextVisible(False)
        self.live_level_bar.setFixedHeight(12)
        level_row.addWidget(self.live_level_bar, 1)
        self.live_level_label = QtWidgets.QLabel("0%")
        self.live_level_label.setFixedWidth(42)
        self.live_level_label.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
        )
        level_row.addWidget(self.live_level_label)
        audio_form.addRow("实时电平", level_row)

        test_row = QtWidgets.QHBoxLayout()
        self.live_test_button = QtWidgets.QPushButton("测试 3 秒音量")
        self.live_test_button.setToolTip(
            "打开所选设备采集 3 秒，检查能不能收到声音。测试期间请让直播/视频发出声音。"
        )
        self.live_test_button.clicked.connect(self._on_live_test_audio)
        test_row.addWidget(self.live_test_button)
        self.live_test_label = QtWidgets.QLabel("")
        self.live_test_label.setObjectName("hint")
        self.live_test_label.setWordWrap(True)
        test_row.addWidget(self.live_test_label, 1)
        audio_form.addRow("测试", test_row)
        audio_hint = QtWidgets.QLabel(
            "提示：受 DRM 保护的视频、独占模式播放器、静音/被禁用的输出设备可能采集不到声音；"
            "如果电平一直是 0%，请先确认系统音量，并在上方「测试」里换一个设备试试。"
        )
        audio_hint.setObjectName("hint")
        audio_hint.setWordWrap(True)
        audio_form.addRow("", audio_hint)
        layout.addWidget(audio_group)

        # ---------- 识别/翻译 ----------
        rec_group = QtWidgets.QGroupBox("识别与翻译")
        rec_form = QtWidgets.QFormLayout(rec_group)
        self.live_src_combo = QtWidgets.QComboBox()
        for code in langs.LANGUAGES:
            self.live_src_combo.addItem(langs.display_label(code), code)
        self.live_src_combo.setToolTip("主播说话的语言；默认日语。")
        rec_form.addRow("识别语言", self.live_src_combo)

        self.live_dst_combo = QtWidgets.QComboBox()
        for code in langs.target_languages():
            self.live_dst_combo.addItem(langs.display_label(code), code)
        rec_form.addRow("译为", self.live_dst_combo)

        model_row = QtWidgets.QHBoxLayout()
        self.live_model_combo = QtWidgets.QComboBox()
        model_row.addWidget(self.live_model_combo, 1)
        self.live_open_folder_button = QtWidgets.QPushButton("打开目录")
        self.live_open_folder_button.setFixedWidth(88)
        self.live_open_folder_button.clicked.connect(self._on_live_open_folder)
        model_row.addWidget(self.live_open_folder_button)
        rec_form.addRow("识别模型", model_row)

        self.live_model_status_label = QtWidgets.QLabel("")
        self.live_model_status_label.setObjectName("hint")
        self.live_model_status_label.setWordWrap(True)
        rec_form.addRow("", self.live_model_status_label)

        download_row = QtWidgets.QHBoxLayout()
        self.live_download_button = QtWidgets.QPushButton("下载模型")
        self.live_download_button.clicked.connect(self._on_live_download)
        download_row.addWidget(self.live_download_button)
        self.live_cancel_button = QtWidgets.QPushButton("取消下载")
        self.live_cancel_button.setVisible(False)
        self.live_cancel_button.clicked.connect(self._on_live_cancel_download)
        download_row.addWidget(self.live_cancel_button)
        self.live_progress = QtWidgets.QProgressBar()
        self.live_progress.setRange(0, 100)
        self.live_progress.setValue(0)
        self.live_progress.setTextVisible(False)
        self.live_progress.setFixedHeight(10)
        self.live_progress.setVisible(False)
        download_row.addWidget(self.live_progress, 1)
        rec_form.addRow("模型文件", download_row)

        self.live_progress_label = QtWidgets.QLabel("")
        self.live_progress_label.setObjectName("hint")
        self.live_progress_label.setWordWrap(True)
        rec_form.addRow("", self.live_progress_label)

        self.live_model_note = QtWidgets.QLabel("")
        self.live_model_note.setObjectName("hint")
        self.live_model_note.setWordWrap(True)
        rec_form.addRow("", self.live_model_note)

        self.live_silence_combo = QtWidgets.QComboBox()
        for value, label in (
            (400, "0.4 秒（更灵敏，字幕更碎）"),
            (550, "0.55 秒（推荐）"),
            (800, "0.8 秒（更完整，延迟略高）"),
            (1200, "1.2 秒（长句/慢语速）"),
        ):
            self.live_silence_combo.addItem(label, value)
        self.live_silence_combo.setToolTip("主播停顿多久算一句话结束。")
        rec_form.addRow("切句停顿", self.live_silence_combo)

        self.live_max_segment_spin = QtWidgets.QSpinBox()
        self.live_max_segment_spin.setRange(2, 15)
        self.live_max_segment_spin.setSuffix(" 秒")
        self.live_max_segment_spin.setToolTip(
            "持续说话、没有明显停顿时，最多攒多长音频就强制切一句。"
        )
        rec_form.addRow("最长一句", self.live_max_segment_spin)

        self.live_prompt_edit = QtWidgets.QPlainTextEdit()
        self.live_prompt_edit.setPlaceholderText(
            "留空使用默认直播提示词；{src} 与 {dst} 会替换成语言名"
        )
        self.live_prompt_edit.setFixedHeight(58)
        rec_form.addRow("直播提示词", self.live_prompt_edit)

        rec_hint = QtWidgets.QLabel(
            "识别用本地 faster-whisper，不需要显卡；CPU 上 small 模型通常比实时快 2 倍左右。"
            "翻译走「翻译引擎」页的引擎顺序，建议把 OpenAI 兼容引擎放在首位。"
        )
        rec_hint.setObjectName("hint")
        rec_hint.setWordWrap(True)
        rec_form.addRow("", rec_hint)
        layout.addWidget(rec_group)

        # ---------- 字幕窗 ----------
        sub_group = QtWidgets.QGroupBox("字幕窗")
        sub_form = QtWidgets.QFormLayout(sub_group)
        self.live_show_source_check = QtWidgets.QCheckBox("显示日文原文（小字）")
        sub_form.addRow(self.live_show_source_check)
        self.live_show_previous_check = QtWidgets.QCheckBox("显示上一句译文（灰色）")
        sub_form.addRow(self.live_show_previous_check)

        self.live_font_spin = QtWidgets.QSpinBox()
        self.live_font_spin.setRange(16, 40)
        self.live_font_spin.setSuffix(" px")
        sub_form.addRow("中文字号", self.live_font_spin)

        opacity_row = QtWidgets.QHBoxLayout()
        self.live_opacity_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.live_opacity_slider.setRange(30, 100)
        self.live_opacity_slider.setPageStep(5)
        self.live_opacity_label = QtWidgets.QLabel("72%")
        self.live_opacity_label.setFixedWidth(42)
        self.live_opacity_label.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
        )
        self.live_opacity_slider.valueChanged.connect(
            lambda value: self.live_opacity_label.setText(f"{int(value)}%")
        )
        opacity_row.addWidget(self.live_opacity_slider, 1)
        opacity_row.addWidget(self.live_opacity_label)
        sub_form.addRow("背景不透明度", opacity_row)

        self.live_locked_check = QtWidgets.QCheckBox(
            "锁定字幕（整窗点击穿透，不影响播放器操作）"
        )
        self.live_locked_check.setToolTip(
            "默认锁定：字幕区域（包括文字）的鼠标点击会穿透给下面的网页/播放器。\n"
            "需要移动/缩放时取消勾选，或点下方「调整字幕位置」；完成后重新锁定。"
        )
        self.live_locked_check.toggled.connect(self._on_live_locked_toggled)
        sub_form.addRow(self.live_locked_check)

        edit_row = QtWidgets.QHBoxLayout()
        self.live_edit_button = QtWidgets.QPushButton("调整字幕位置")
        self.live_edit_button.clicked.connect(self._on_live_edit)
        edit_row.addWidget(self.live_edit_button)
        self.live_reset_button = QtWidgets.QPushButton("恢复默认位置")
        self.live_reset_button.clicked.connect(self._on_live_reset)
        edit_row.addWidget(self.live_reset_button)
        edit_row.addStretch(1)
        sub_form.addRow("位置", edit_row)
        sub_hint = QtWidgets.QLabel(
            "调整时会显示示例字幕和蓝色虚线边框：拖动移动，拖四边/四角缩放；"
            "完成后按托盘「锁定字幕」或取消上面的勾选，恢复点击穿透。"
        )
        sub_hint.setObjectName("hint")
        sub_hint.setWordWrap(True)
        sub_form.addRow("", sub_hint)
        layout.addWidget(sub_group)

        # ---------- 诊断 ----------
        diag_group = QtWidgets.QGroupBox("诊断")
        diag_layout = QtWidgets.QVBoxLayout(diag_group)
        demo_row = QtWidgets.QHBoxLayout()
        self.live_demo_button = QtWidgets.QPushButton("运行管道离线自检")
        self.live_demo_button.setToolTip("用预设文本跑通「切句 → 翻译 → 输出」，不采集音频")
        self.live_demo_button.clicked.connect(self._on_live_demo)
        demo_row.addWidget(self.live_demo_button)
        self.live_demo_label = QtWidgets.QLabel("")
        self.live_demo_label.setObjectName("hint")
        self.live_demo_label.setWordWrap(True)
        demo_row.addWidget(self.live_demo_label, 1)
        diag_layout.addLayout(demo_row)
        self.live_output = QtWidgets.QPlainTextEdit()
        self.live_output.setReadOnly(True)
        self.live_output.setPlaceholderText("管道自检输出将显示在这里…")
        self.live_output.setFixedHeight(92)
        diag_layout.addWidget(self.live_output)
        layout.addWidget(diag_group)

        layout.addStretch(1)
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)

        self.live_source_combo.currentIndexChanged.connect(self._on_live_source_changed)
        self.live_model_combo.currentIndexChanged.connect(self._on_live_model_changed)
        return page

    def _build_history_tab(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        toolbar = QtWidgets.QHBoxLayout()
        self.history_search = QtWidgets.QLineEdit()
        self.history_search.setPlaceholderText("搜索原文或译文…")
        self.history_search.setClearButtonEnabled(True)
        self.history_search.textChanged.connect(self._load_history)
        toolbar.addWidget(self.history_search, 1)
        refresh = QtWidgets.QPushButton("刷新")
        refresh.clicked.connect(self._load_history)
        toolbar.addWidget(refresh)
        export = QtWidgets.QPushButton("导出 CSV")
        export.clicked.connect(self._export_history)
        toolbar.addWidget(export)
        clear = QtWidgets.QPushButton("清空")
        clear.clicked.connect(self._clear_history)
        toolbar.addWidget(clear)
        layout.addLayout(toolbar)

        self.history_table = QtWidgets.QTableWidget(0, 6)
        self.history_table.setHorizontalHeaderLabels(
            ["时间", "模式", "方向", "原文", "译文", "引擎"]
        )
        self.history_table.verticalHeader().setVisible(False)
        self.history_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.history_table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.history_table.setAlternatingRowColors(True)
        header = self.history_table.horizontalHeader()
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(5, QtWidgets.QHeaderView.ResizeMode.Fixed)
        self.history_table.setColumnWidth(0, 96)
        self.history_table.setColumnWidth(1, 64)
        self.history_table.setColumnWidth(2, 112)
        self.history_table.setColumnWidth(5, 150)
        layout.addWidget(self.history_table, 1)
        self.history_count = QtWidgets.QLabel("")
        self.history_count.setObjectName("hint")
        layout.addWidget(self.history_count)
        self._load_history()
        return page

    def _build_about_tab(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.setContentsMargins(16, 16, 16, 16)
        label = QtWidgets.QLabel(
            f"<h3>{APP_DISPLAY_NAME} v{__version__}（DaFeiYi）</h3>"
            "<p>自用 Windows 桌面翻译工具：截图翻译、划词翻译、剪贴板翻译、漫画/小说阅读模式，"
            "以及日语直播/视频的实时中文字幕。语言与引擎均可扩展。</p>"
            "<p><b>版权与使用声明（重要）</b><br>"
            "<span style='color:#ff9292;'><b>本项目「大肥译 / DaFeiYi」完全免费、公开源代码，"
            "仅供个人学习与自用，严禁任何形式的商业用途。</b></span><br>"
            "禁止：付费分发、倒卖、二次打包收费、捆绑销售、以本项目为基础提供收费服务，"
            "以及删除或伪造版权信息、冒充原作者。<br>"
            "转载请注明出处并保留本声明。对盗版、倒卖、商业使用等侵权行为，作者保留依法追责的权利。"
            "本软件按「现状」提供，不提供任何明示或暗示的担保，翻译/识别结果请自行核对。"
            "第三方组件（PySide6、RapidOCR、edge-tts、GPT-SoVITS 等）遵循各自开源许可。"
            "完整条款见项目根目录 LICENSE 文件。</p>"
            "<p><b>免责与隐私</b><br>"
            "请勿使用本工具处理违法或侵权内容。OCR 与直播语音识别都在本机完成，"
            "音频不会上传；翻译文本会发送到你配置的翻译引擎；"
            "在线语音/声线包会把待朗读文本发送给对应服务。历史记录保存在本机，可在设置中清空或关闭。</p>"
            "<p><b>快捷键</b><br>"
            "截图翻译：Ctrl+Alt+S（可在设置中修改）<br>"
            "划词翻译：Ctrl+Alt+D<br>"
            "剪贴板翻译：Ctrl+Alt+V<br>"
            "阅读模式：Ctrl+Alt+R<br>"
            "直播字幕：Ctrl+Alt+L</p>"
            "<p><b>阅读模式（漫画/小说）</b><br>"
            "框选漫画/小说的文字区域后，翻页或滚动会自动识别并翻译，结果追加在置顶的阅读面板里，"
            "不用每次截图。屏幕上会用蓝色「捕获框」标出正在翻译的范围：框内点击会穿透给下面的软件，"
            "不影响正常阅读；拖动蓝框边框可移动、拖四边/四角可缩放，松手后自动翻译新画面。"
            "相同内容自动跳过；面板可拖动/缩放；检测间隔、稳定判定、灵敏度、捕获框显示与"
            "自动朗读在「设置 → 阅读模式」中调整。</p>"
            "<p><b>直播字幕（日语 → 中文）</b><br>"
            "按 Ctrl+Alt+L 或托盘菜单开启，自动采集系统正在播放的声音，"
            "经本地 Silero VAD + faster-whisper 识别后翻译成中文，显示在置顶字幕窗。"
            "字幕窗默认锁定并整块点击穿透，不影响播放器；需要移动/缩放时从托盘「调整字幕位置」"
            "进入编辑模式，完成后重新锁定。首次使用需在「设置 → 直播字幕」下载识别模型"
            "（small 约 461MB）；音频只在本机处理，识别文本发送到翻译引擎。"
            "受 DRM 保护的视频或独占全屏模式可能采集不到/看不到字幕。</p>"
            "<p><b>朗读</b><br>"
            "结果窗口可直接「朗读 / 停止」译文，托盘可朗读上次译文，也可选翻译完成后自动朗读。"
            "声线支持：Windows 系统语音（离线）、微软在线语音（免费，简体中文默认新闻广播腔）、"
            "以及导入的 AI 声线（本地 GPT-SoVITS / HTTP 接口）。"
            "在「设置 → 朗读 → 管理声线」导入或新建；声线包不支持的语言会自动回退系统语音。"
            "朗读不依赖电子宠物，关闭宠物后仍然可用。</p>"
            "<p><b>电子宠物</b><br>"
            "内置 2D 桌面宠物「大肥鱼」：可拖动、点击互动、双击打招呼、滚轮调大小；"
            "翻译完成后会做出反应，朗读时会同步做说话动作/气泡。"
            "支持导入自定义形象包（docs/PET_PACK.md）。</p>"
            "<p><b>说明</b><br>"
            "OCR 完全离线运行（RapidOCR / PP-OCR 模型），截图与识别内容不会离开本机；"
            "直播识别使用本地 faster-whisper，音频同样不会上传；"
            "翻译文本会发送到所配置的翻译引擎（默认 MyMemory 免费接口）。"
            "MyMemory 匿名访问有每日配额，重度使用或直播字幕建议在「翻译引擎」中配置 DeepSeek 等"
            "OpenAI 兼容接口或 DeepL。</p>"
            "<p><b>扩展</b><br>"
            "新增语言：编辑 app/langs.py 的 LANGUAGES 注册表；<br>"
            "新增翻译引擎：在 app/core/translate.py 实现 EngineBase 子类并注册；<br>"
            "新增电子宠物形象：按 docs/PET_PACK.md 制作形象包后导入；<br>"
            "新增 AI 声线：设置 → 朗读 → 管理声线（GPT-SoVITS / HTTP / OpenAI 兼容，"
            "见 docs/VOICES.md）；<br>"
            "直播字幕：见 README「直播字幕」与 docs/LIVE.md。</p>"
        )
        label.setWordWrap(True)
        label.setTextFormat(QtCore.Qt.TextFormat.RichText)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        container = QtWidgets.QWidget()
        container_layout = QtWidgets.QVBoxLayout(container)
        container_layout.setContentsMargins(0, 0, 6, 0)
        container_layout.addWidget(label)
        container_layout.addStretch(1)
        scroll.setWidget(container)
        layout.addWidget(scroll, 1)
        return page

    # ================= 数据加载/收集 =================
    def _load_values(self) -> None:
        src_index = self.src_combo.findData(self.config.src_lang)
        if src_index >= 0:
            self.src_combo.setCurrentIndex(src_index)
        dst_index = self.dst_combo.findData(self.config.dst_lang)
        if dst_index >= 0:
            self.dst_combo.setCurrentIndex(dst_index)
        self.save_history_check.setChecked(bool(self.config.get("ui.save_history", True)))
        self.autostart_check.setChecked(
            bool(self.config.get("ui.start_on_login", False)) or autostart.is_enabled()
        )
        for name, edit in self.hotkey_edits.items():
            spec = self.config.hotkey(name)
            if spec:
                edit.setKeySequence(QtGui.QKeySequence(spec))

        order = list(self.config.get("engines.order", []) or [])
        for engine_id in ENGINE_LABELS:
            if engine_id not in order:
                order.append(engine_id)
        self.engine_list.clear()
        for engine_id in order:
            if engine_id not in ENGINE_LABELS:
                continue
            item = QtWidgets.QListWidgetItem(ENGINE_LABELS[engine_id])
            item.setData(QtCore.Qt.ItemDataRole.UserRole, engine_id)
            self.engine_list.addItem(item)

        for engine_id, check in self.engine_checks.items():
            check.setChecked(bool(self.config.get(f"engines.{engine_id}.enabled", False)))
        settings = {
            engine_id: self.config.engine_settings(engine_id) for engine_id in ENGINE_LABELS
        }
        widgets = self.engine_widgets
        widgets["mymemory"]["email"].setText(str(settings["mymemory"].get("email", "")))
        openai_widgets = widgets["openai"]
        openai_widgets["base_url"].setText(str(settings["openai"].get("base_url", "")))
        openai_widgets["api_key"].setText(str(settings["openai"].get("api_key", "")))
        openai_widgets["model"].setText(str(settings["openai"].get("model", "")))
        openai_widgets["prompt"].setPlainText(str(settings["openai"].get("prompt", "")))
        deepl_widgets = widgets["deepl"]
        deepl_widgets["auth_key"].setText(str(settings["deepl"].get("auth_key", "")))
        endpoint = str(settings["deepl"].get("endpoint", "api-free"))
        index = deepl_widgets["endpoint"].findData(endpoint)
        if index >= 0:
            deepl_widgets["endpoint"].setCurrentIndex(index)
        self._load_pet_values()
        self._load_speech_values()
        self._load_reader_values()
        self._load_live_values()

    def _move_engine(self, delta: int) -> None:
        row = self.engine_list.currentRow()
        target = row + delta
        if row < 0 or not (0 <= target < self.engine_list.count()):
            return
        item = self.engine_list.takeItem(row)
        self.engine_list.insertItem(target, item)
        self.engine_list.setCurrentRow(target)
        self._refresh_reader_engine_hint()
        self._refresh_live_engine_hint()

    # ---------- 阅读模式引擎建议 ----------
    def _preferred_engine_id(self) -> str | None:
        """当前界面顺序里第一个启用的引擎。"""
        for row in range(self.engine_list.count()):
            item = self.engine_list.item(row)
            engine_id = item.data(QtCore.Qt.ItemDataRole.UserRole)
            check = self.engine_checks.get(engine_id)
            if check is not None and check.isChecked():
                return str(engine_id)
        return None

    def _refresh_reader_engine_hint(self) -> None:
        label = getattr(self, "reader_engine_hint", None)
        if label is None:
            return
        base = (
            "推荐引擎：阅读模式建议使用 OpenAI 兼容引擎（DeepSeek / Ollama 等）。\n"
            "免费引擎 MyMemory 有每日额度、按短片段翻译，连续翻页长文时更容易限流或译文出错、不连贯。"
        )
        preferred = self._preferred_engine_id()
        if preferred == "openai":
            status = "✅ 当前首选：OpenAI 兼容引擎，适合阅读模式。"
        elif preferred == "mymemory":
            status = (
                "⚠ 当前首选：MyMemory（免费）。建议到「翻译引擎」页启用 OpenAI 兼容引擎，"
                "并「上移」调整为首选。"
            )
        elif preferred == "deepl":
            status = (
                "当前首选：DeepL。阅读模式更推荐 OpenAI 兼容引擎"
                "（DeepSeek / Ollama 等），长文译文会更连贯。"
            )
        elif preferred:
            status = f"当前首选：{ENGINE_LABELS.get(preferred, preferred)}。"
        else:
            status = "⚠ 当前未启用任何翻译引擎：阅读模式无法工作，请启用 OpenAI 兼容引擎。"
        label.setText(f"{base}\n{status}（设置保存后生效）")

    def _on_settings_tab_changed(self, index: int) -> None:
        if index == TAB_READER:
            self._refresh_reader_engine_hint()
        elif index == TAB_LIVE:
            self._refresh_live_engine_hint()
            self._refresh_live_model_status()
            self._refresh_live_controls()
            if self.live_device_combo.count() <= 1:
                self._refresh_live_devices()

    def _on_engine_selection_changed(self, _checked: bool) -> None:
        self._refresh_reader_engine_hint()
        self._refresh_live_engine_hint()

    def _collect_engine_params(self, engine_id: str) -> dict:
        widgets = self.engine_widgets[engine_id]
        if engine_id == "mymemory":
            return {"email": widgets["email"].text().strip()}
        if engine_id == "openai":
            return {
                "base_url": widgets["base_url"].text().strip(),
                "api_key": widgets["api_key"].text().strip(),
                "model": widgets["model"].text().strip(),
                "prompt": widgets["prompt"].toPlainText().strip(),
            }
        if engine_id == "deepl":
            return {
                "auth_key": widgets["auth_key"].text().strip(),
                "endpoint": widgets["endpoint"].currentData(),
            }
        return {}

    def _current_chain(self) -> ChainManager:
        engines = []
        for row in range(self.engine_list.count()):
            engine_id = self.engine_list.item(row).data(QtCore.Qt.ItemDataRole.UserRole)
            if not self.engine_checks[engine_id].isChecked():
                continue
            engines.append(create_engine(engine_id, self._collect_engine_params(engine_id)))
        return ChainManager(engines)

    # ================= 动作 =================
    def _on_test_translate(self) -> None:
        chain = self._current_chain()
        if not chain.engines:
            self.test_label.setObjectName("error")
            self.test_label.setText("请至少启用一个引擎")
            self._restyle(self.test_label)
            return
        src, dst = self._ui_direction()
        self.test_button.setEnabled(False)
        self.test_label.setObjectName("hint")
        self.test_label.setText("正在测试…")
        self._restyle(self.test_label)
        worker = _EngineTestWorker(
            chain, "Hello world. This is a translation test.", src, dst, self
        )
        self._track(worker)
        worker.result.connect(
            lambda text, engine: self._show_test_result(f"成功（{engine}）：{text}", True)
        )
        worker.error.connect(lambda message: self._show_test_result(message, False))
        worker.start()

    def _show_test_result(self, message: str, ok: bool) -> None:
        self.test_button.setEnabled(True)
        self.test_label.setObjectName("ok" if ok else "error")
        self.test_label.setText(message)
        self._restyle(self.test_label)

    def _on_live_demo(self) -> None:
        chain = self._current_chain()
        if not chain.engines:
            self.live_demo_label.setText("请先在「翻译引擎」中启用至少一个引擎")
            return
        src = str(self.live_src_combo.currentData() or "ja")
        dst = str(self.live_dst_combo.currentData() or "zh-CN")
        self.live_demo_button.setEnabled(False)
        self.live_demo_label.setText("管道运行中…")
        worker = _LiveDemoWorker(chain, src, dst, self)
        self._track(worker)
        worker.result.connect(self._on_live_demo_result)
        worker.error.connect(self._on_live_demo_error)
        worker.start()

    def _on_live_demo_result(self, summary: str) -> None:
        self.live_demo_button.setEnabled(True)
        self.live_demo_label.setText("离线自检完成，结果见下方")
        self.live_output.setPlainText(summary)

    def _on_live_demo_error(self, message: str) -> None:
        self.live_demo_button.setEnabled(True)
        self.live_demo_label.setText("管道自检失败")
        self.live_output.setPlainText(message)

    def _track(self, worker: QtCore.QThread) -> None:
        self._workers.append(worker)

        def cleanup() -> None:
            if worker in self._workers:
                self._workers.remove(worker)
            worker.deleteLater()

        worker.finished.connect(cleanup)

    def _ui_direction(self) -> tuple[str, str]:
        src = self.src_combo.currentData() or "en"
        dst = self.dst_combo.currentData() or "zh-CN"
        return str(src), str(dst)

    def _load_history(self) -> None:
        query = self.history_search.text().strip() if hasattr(self, "history_search") else ""
        rows = self.history.list(limit=300, query=query)
        self.history_table.setRowCount(0)
        for row in rows:
            index = self.history_table.rowCount()
            self.history_table.insertRow(index)
            values = [
                time.strftime("%m-%d %H:%M", time.localtime(row["ts"])),
                _MODE_LABELS.get(row["mode"], row["mode"]),
                f"{langs.language_name(row['src'])}→{langs.language_name(row['dst'])}",
                row["source_text"].replace("\n", " ")[:160],
                row["translated_text"].replace("\n", " ")[:160],
                row["engine"],
            ]
            for column, value in enumerate(values):
                item = QtWidgets.QTableWidgetItem(value)
                item.setToolTip(row["source_text"] if column == 3 else row["translated_text"] if column == 4 else value)
                self.history_table.setItem(index, column, item)
        total = self.history.count(query)
        self.history_count.setText(f"显示 {len(rows)} 条 / 共 {total} 条（最多显示最近 300 条）")

    def _export_history(self) -> None:
        default_dir = QtCore.QStandardPaths.writableLocation(
            QtCore.QStandardPaths.StandardLocation.DocumentsLocation
        )
        default_path = f"{default_dir}/dafeiyi_history.csv"
        path, _filter = QtWidgets.QFileDialog.getSaveFileName(
            self, "导出翻译历史", default_path, "CSV 文件 (*.csv)"
        )
        if not path:
            return
        try:
            count = self.history.export_csv(path)
        except OSError as exc:
            QtWidgets.QMessageBox.warning(self, "导出失败", f"无法写入文件：{exc}")
            return
        QtWidgets.QMessageBox.information(self, "导出完成", f"已导出 {count} 条记录到：\n{path}")

    def _clear_history(self) -> None:
        answer = QtWidgets.QMessageBox.question(
            self,
            "清空历史",
            "确定要删除全部翻译历史吗？此操作不可恢复。",
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
            QtWidgets.QMessageBox.StandardButton.No,
        )
        if answer != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        self.history.clear()
        self._load_history()

    def _on_save(self) -> None:
        hotkeys: dict[str, str] = {}
        for name, edit in self.hotkey_edits.items():
            sequence = edit.keySequence()
            spec = sequence.toString(QtGui.QKeySequence.SequenceFormat.PortableText)
            if not spec:
                QtWidgets.QMessageBox.warning(self, "热键无效", f"请为「{HOTKEY_LABELS[name]}」设置热键。")
                return
            if parse_hotkey(spec) is None:
                QtWidgets.QMessageBox.warning(
                    self,
                    "热键无效",
                    f"「{HOTKEY_LABELS[name]}」的热键无法识别：{spec}\n"
                    "请使用包含 Ctrl/Alt/Shift/Win 的组合键。",
                )
                return
            hotkeys[name] = format_hotkey(spec)
        if len(set(hotkeys.values())) < len(hotkeys):
            QtWidgets.QMessageBox.warning(self, "热键冲突", "各功能的热键不能重复。")
            return

        if self._download_worker is not None and self._download_worker.isRunning():
            QtWidgets.QMessageBox.information(
                self, "模型下载中", "请等待模型下载完成，或点「取消下载」后再保存设置。"
            )
            return

        order = [
            self.engine_list.item(row).data(QtCore.Qt.ItemDataRole.UserRole)
            for row in range(self.engine_list.count())
        ]
        enabled = [engine_id for engine_id in order if self.engine_checks[engine_id].isChecked()]
        if not enabled:
            QtWidgets.QMessageBox.warning(self, "未启用引擎", "请至少启用一个翻译引擎。")
            return

        src, dst = self._ui_direction()
        try:
            pet_settings = self._collect_pet_settings()
            if pet_settings["pack"] in getattr(self, "_pet_pack_errors", {}):
                QtWidgets.QMessageBox.warning(
                    self,
                    "形象包损坏",
                    "当前选择的电子宠物形象包无法加载，请改选其它形象或重新导入。",
                )
                return
            self.config.src_lang = src
            self.config.dst_lang = dst
            for name, spec in hotkeys.items():
                self.config.set_hotkey(name, spec)
            self.config.set("engines.order", order)
            for engine_id in order:
                params = self._collect_engine_params(engine_id)
                self.config.set(f"engines.{engine_id}.enabled", self.engine_checks[engine_id].isChecked())
                for key, value in params.items():
                    self.config.set(f"engines.{engine_id}.{key}", value)
            self.config.set("ui.save_history", self.save_history_check.isChecked())
            self.config.set("ui.start_on_login", self.autostart_check.isChecked())
            for tts_key, tts_value in self._collect_speech_settings().items():
                self.config.set(f"tts.{tts_key}", tts_value)
            for reader_key, reader_value in self._collect_reader_settings().items():
                self.config.set(f"reader.{reader_key}", reader_value)
            for live_key, live_value in self._collect_live_settings().items():
                self.config.set(f"live.{live_key}", live_value)
            for pet_key, pet_value in pet_settings.items():
                self.config.set(f"pet.{pet_key}", pet_value)
            try:
                self.config.save()
            except OSError as exc:
                QtWidgets.QMessageBox.critical(self, "保存失败", f"无法写入配置文件：{exc}")
                return
            autostart.set_enabled(self.autostart_check.isChecked())
        except Exception as exc:  # pragma: no cover
            QtWidgets.QMessageBox.critical(self, "保存失败", str(exc))
            return
        self.saved.emit()
        self.accept()

    @staticmethod
    def _restyle(widget: QtWidgets.QWidget) -> None:
        style = widget.style()
        style.unpolish(widget)
        style.polish(widget)

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        for worker in (self._download_worker, self._device_test_worker):
            if worker is None:
                continue
            try:
                if hasattr(worker, "cancel"):
                    worker.cancel()
                if worker.isRunning():
                    worker.wait(1500)
            except Exception:  # noqa: BLE001 - 关闭时尽力取消后台任务
                pass
        super().closeEvent(event)
