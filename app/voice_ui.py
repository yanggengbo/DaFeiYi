"""声线管理界面：导入声线包、新建 GPT-SoVITS 声线、试听与删除。

设置页「朗读 → 声线来源 → 管理声线…」打开 :class:`VoiceManagerDialog`。
声线包以 ``%APPDATA%\\DaFeiYi\\voices\\<id>\\voice.json`` 的形式保存，只记录
“怎么合成语音”的参数；GPT-SoVITS 的权重与参考音频仍留在引擎目录里。
"""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from . import voice as voice_service
from .config import Config
from .core.voice_packs import (
    DEFAULT_GPTSOVITS_ENDPOINT,
    VoicePack,
    VoicePackError,
    VoicePackStore,
)

log = logging.getLogger("dafeiyi.voice_ui")

_REF_LANGS = ("zh", "en", "ja", "ko", "yue")
_TEXT_LANGS = ("auto", "zh", "en", "ja", "ko", "yue")


class GptSoVitsVoiceDialog(QtWidgets.QDialog):
    """新建一个本地 GPT-SoVITS 声线（曼波音等社区模型）。"""

    def __init__(self, store: VoicePackStore, parent=None):
        super().__init__(parent)
        self.store = store
        self.created: VoicePack | None = None
        self.setWindowTitle("新建 GPT-SoVITS 声线")
        self.resize(680, 520)
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 12)
        layout.setSpacing(10)

        intro = QtWidgets.QLabel(
            "先用 GPT-SoVITS 的 api_v2.py 启动本地引擎（默认 127.0.0.1:9880），"
            "再把权重、参考音频填到下面。这些文件可以放在任意目录，程序只记录路径。"
        )
        intro.setObjectName("hint")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QtWidgets.QFormLayout()
        form.setLabelAlignment(
            QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
        )

        self.name_edit = QtWidgets.QLineEdit("曼波音")
        form.addRow("声线名称", self.name_edit)

        self.endpoint_edit = QtWidgets.QLineEdit(DEFAULT_GPTSOVITS_ENDPOINT)
        self.endpoint_edit.setToolTip(
            "GPT-SoVITS api_v2.py 的监听地址。启动命令示例：\n"
            "python api_v2.py -a 127.0.0.1 -p 9880"
        )
        form.addRow("引擎地址", self.endpoint_edit)

        self.gpt_edit, gpt_row = self._file_row("选择 GPT 权重（.ckpt）", "*.ckpt")
        form.addRow("GPT 权重", gpt_row)

        self.sovits_edit, sovits_row = self._file_row("选择 SoVITS 权重（.pth）", "*.pth")
        form.addRow("SoVITS 权重", sovits_row)

        self.ref_audio_edit, ref_row = self._file_row(
            "选择参考音频（5~10 秒清晰人声）", "*.wav *.mp3 *.flac *.ogg"
        )
        form.addRow("参考音频", ref_row)

        self.ref_text_edit = QtWidgets.QLineEdit()
        self.ref_text_edit.setPlaceholderText("参考音频里说的那句话（可留空，准确填写效果更稳）")
        form.addRow("参考文本", self.ref_text_edit)

        self.ref_lang_combo = QtWidgets.QComboBox()
        for lang in _REF_LANGS:
            self.ref_lang_combo.addItem(lang, lang)
        form.addRow("参考语言", self.ref_lang_combo)

        self.text_lang_combo = QtWidgets.QComboBox()
        for lang in _TEXT_LANGS:
            self.text_lang_combo.addItem(
                "自动（跟随译文语言）" if lang == "auto" else lang, lang
            )
        form.addRow("文本语言", self.text_lang_combo)

        self.langs_edit = QtWidgets.QLineEdit()
        self.langs_edit.setPlaceholderText("留空 = 所有语言；也可填 zh 或 zh,en")
        self.langs_edit.setToolTip(
            "声线包只对填写的语言生效；其它语言会自动回退系统语音。"
            "例如曼波音只适合中文，就填 zh。"
        )
        form.addRow("适用语言", self.langs_edit)
        layout.addLayout(form)

        hint = QtWidgets.QLabel(
            "提示：权重和参考音频必须与模型配套（社区声线包一般会一起提供）。"
            "填好后可先保存，再在声线列表里点「测试」试听。"
        )
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        buttons = QtWidgets.QHBoxLayout()
        buttons.addStretch(1)
        cancel = QtWidgets.QPushButton("取消")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        save = QtWidgets.QPushButton("保存声线")
        save.setObjectName("primary")
        save.clicked.connect(self._on_save)
        buttons.addWidget(save)
        layout.addLayout(buttons)

    def _file_row(
        self, caption: str, patterns: str
    ) -> tuple[QtWidgets.QLineEdit, QtWidgets.QWidget]:
        container = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(container)
        row.setContentsMargins(0, 0, 0, 0)
        edit = QtWidgets.QLineEdit()
        browse = QtWidgets.QPushButton("浏览…")
        browse.setFixedWidth(72)
        browse.clicked.connect(lambda: self._browse(edit, caption, patterns))
        row.addWidget(edit, 1)
        row.addWidget(browse)
        return edit, container

    def _browse(self, edit: QtWidgets.QLineEdit, caption: str, patterns: str) -> None:
        start = str(Path(edit.text()).parent) if edit.text().strip() else ""
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, caption, start, f"支持的文件 ({patterns});;所有文件 (*)"
        )
        if path:
            edit.setText(path)

    def _collect(self) -> dict:
        return {
            "name": self.name_edit.text().strip(),
            "type": "gptsovits",
            "endpoint": self.endpoint_edit.text().strip(),
            "gpt_weights": self.gpt_edit.text().strip(),
            "sovits_weights": self.sovits_edit.text().strip(),
            "ref_audio": self.ref_audio_edit.text().strip(),
            "ref_text": self.ref_text_edit.text().strip(),
            "ref_lang": str(self.ref_lang_combo.currentData() or "zh"),
            "text_lang": str(self.text_lang_combo.currentData() or "auto"),
            "langs": [
                part.strip()
                for part in self.langs_edit.text().replace("，", ",").split(",")
                if part.strip()
            ],
        }

    def _on_save(self) -> None:
        data = self._collect()
        if not data["name"]:
            QtWidgets.QMessageBox.warning(self, "缺少名称", "请给声线起一个名字。")
            return
        ref_audio = data["ref_audio"]
        if not ref_audio:
            QtWidgets.QMessageBox.warning(self, "缺少参考音频", "请选择参考音频文件。")
            return
        if not Path(ref_audio).is_file():
            QtWidgets.QMessageBox.warning(
                self, "参考音频不存在", f"找不到文件：\n{ref_audio}"
            )
            return
        if not data["endpoint"].lower().startswith(("http://", "https://")):
            QtWidgets.QMessageBox.warning(
                self, "引擎地址无效", "引擎地址需要以 http:// 或 https:// 开头。"
            )
            return
        try:
            self.created = self.store.install(data)
        except VoicePackError as exc:
            QtWidgets.QMessageBox.warning(self, "保存失败", str(exc))
            return
        self.accept()


class VoiceManagerDialog(QtWidgets.QDialog):
    """声线包列表与管理操作。"""

    changed = QtCore.Signal()

    def __init__(
        self,
        config: Config,
        store: VoicePackStore,
        tts=None,
        parent=None,
    ):
        super().__init__(parent)
        self.config = config
        self.store = store
        self.tts = tts
        self.setWindowTitle("管理声线")
        self.resize(760, 480)
        self._build_ui()
        self._refresh()

    def _build_ui(self) -> None:
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 12)
        layout.setSpacing(10)

        intro = QtWidgets.QLabel(
            "声线包用于接入微软在线语音之外的 AI 声线：本地 GPT-SoVITS（曼波音等）、"
            "通用 HTTP 接口或 OpenAI 兼容接口。导入的 JSON 只保存合成参数，模型文件仍放在原处。"
        )
        intro.setObjectName("hint")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.table = QtWidgets.QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["名称", "类型", "位置 / 说明", "适用语言"])
        self.table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
        )
        self.table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 150)
        self.table.setColumnWidth(1, 170)
        self.table.setColumnWidth(3, 96)
        self.table.doubleClicked.connect(lambda _index: self._test_selected())
        layout.addWidget(self.table, 1)

        self.status_label = QtWidgets.QLabel("")
        self.status_label.setObjectName("hint")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        buttons = QtWidgets.QHBoxLayout()
        self.import_button = QtWidgets.QPushButton("导入声线包…")
        self.import_button.clicked.connect(self._import_pack)
        buttons.addWidget(self.import_button)
        self.new_button = QtWidgets.QPushButton("新建 GPT-SoVITS 声线…")
        self.new_button.clicked.connect(self._new_gptsovits)
        buttons.addWidget(self.new_button)
        self.test_button = QtWidgets.QPushButton("测试")
        self.test_button.setToolTip("用当前声线朗读一小段，检查引擎是否正常")
        self.test_button.clicked.connect(self._test_selected)
        buttons.addWidget(self.test_button)
        self.delete_button = QtWidgets.QPushButton("删除")
        self.delete_button.clicked.connect(self._delete_selected)
        buttons.addWidget(self.delete_button)
        self.open_button = QtWidgets.QPushButton("打开声线文件夹")
        self.open_button.clicked.connect(self._open_folder)
        buttons.addWidget(self.open_button)
        self.refresh_button = QtWidgets.QPushButton("刷新")
        self.refresh_button.clicked.connect(self._refresh)
        buttons.addWidget(self.refresh_button)
        buttons.addStretch(1)
        close = QtWidgets.QPushButton("关闭")
        close.setObjectName("primary")
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        layout.addLayout(buttons)

        self.folder_label = QtWidgets.QLabel(f"声线包目录：{self.store.root}")
        self.folder_label.setObjectName("hint")
        self.folder_label.setTextInteractionFlags(
            QtCore.Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self.folder_label)

    # ------------------------------------------------------------------
    @property
    def packs(self) -> list[VoicePack]:
        return self.store.packs

    def _selected_pack(self) -> VoicePack | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        if item is None:
            return None
        pack_id = str(item.data(QtCore.Qt.ItemDataRole.UserRole) or "")
        return self.store.get(pack_id)

    def _refresh(self) -> None:
        self.store.reload()
        packs = self.store.packs
        self.table.setRowCount(len(packs))
        for row, pack in enumerate(packs):
            values = (
                pack.name,
                pack.type_label,
                pack.summary(),
                "/".join(pack.langs) if pack.langs else "全部语言",
            )
            for column, value in enumerate(values):
                item = QtWidgets.QTableWidgetItem(value)
                if column == 0:
                    item.setData(QtCore.Qt.ItemDataRole.UserRole, pack.id)
                self.table.setItem(row, column, item)
        if packs:
            self.table.selectRow(0)
        if self.store.errors:
            self.status_label.setText(
                "有 "
                f"{len(self.store.errors)} 个声线包无法加载："
                + "；".join(self.store.errors[:2])
            )
        elif not packs:
            self.status_label.setText(
                "还没有声线包。可以「新建 GPT-SoVITS 声线」，或导入别人分享的 voice.json。"
            )
        else:
            self.status_label.setText(f"共 {len(packs)} 个声线包。双击可测试。")

    # ------------------------------------------------------------------
    def _import_pack(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "导入声线包",
            str(self.store.root),
            "声线包 (*.json);;所有文件 (*)",
        )
        if not path:
            return
        try:
            pack = self.store.import_file(path)
        except VoicePackError as exc:
            QtWidgets.QMessageBox.warning(self, "导入失败", str(exc))
            return
        self._refresh()
        self.status_label.setText(f"已导入声线包：{pack.name}")
        self.changed.emit()

    def _new_gptsovits(self) -> None:
        dialog = GptSoVitsVoiceDialog(self.store, self)
        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return
        pack = dialog.created
        self._refresh()
        if pack is not None:
            self.status_label.setText(
                f"已创建声线包：{pack.name}。回到「朗读」页选择它并点「试听」即可。"
            )
        self.changed.emit()

    def _test_selected(self) -> None:
        pack = self._selected_pack()
        if pack is None:
            self.status_label.setText("请先选择一个声线包。")
            return
        if self.tts is None:
            self.status_label.setText("请从主程序打开设置后再测试声线。")
            return
        profile = voice_service.VoiceProfile(provider=pack.id)
        lang = self.config.dst_lang
        ok = self.tts.preview(profile=profile, lang=lang)
        self.status_label.setText(
            f"正在用「{pack.name}」朗读测试句…"
            if ok
            else "无法开始测试：请检查声线包配置或稍后重试。"
        )

    def _delete_selected(self) -> None:
        pack = self._selected_pack()
        if pack is None:
            self.status_label.setText("请先选择一个声线包。")
            return
        answer = QtWidgets.QMessageBox.question(
            self,
            "删除声线包",
            f"确定删除「{pack.name}」吗？\n只会删除声线参数文件，不会删除模型/音频。",
        )
        if answer != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        try:
            self.store.remove(pack.id)
        except VoicePackError as exc:
            QtWidgets.QMessageBox.warning(self, "删除失败", str(exc))
            return
        if str(self.config.get("tts.provider", "system")) == pack.id:
            self.config.set("tts.provider", voice_service.SYSTEM_PROVIDER)
            self.config.set("tts.voice", "")
            try:
                self.config.save()
            except OSError as exc:
                log.warning("删除声线后保存配置失败：%s", exc)
        self._refresh()
        self.status_label.setText(f"已删除声线包：{pack.name}")
        self.changed.emit()

    def _open_folder(self) -> None:
        try:
            self.store.root.mkdir(parents=True, exist_ok=True)
            QtGui.QDesktopServices.openUrl(
                QtCore.QUrl.fromLocalFile(str(self.store.root))
            )
        except OSError as exc:
            self.status_label.setText(f"无法打开目录：{exc}")
