"""全局暗色主题 QSS。"""
from __future__ import annotations

APP_QSS = """
QWidget {
    background-color: #141a26;
    color: #dbe4f5;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}
QMainWindow, QDialog { background-color: #141a26; }
QTabWidget::pane { border: 1px solid #26324a; border-radius: 8px; top: -1px; }
QTabBar::tab {
    background: #1a2232; color: #9fb0cd; padding: 8px 16px;
    border: 1px solid #26324a; border-bottom: none;
    border-top-left-radius: 7px; border-top-right-radius: 7px;
    margin-right: 2px;
}
QTabBar::tab:selected { background: #223049; color: #eef4ff; }
QTabBar::tab:hover { background: #1f2a3e; }
QGroupBox {
    border: 1px solid #26324a; border-radius: 8px; margin-top: 12px;
    padding: 10px 10px 6px 10px; color: #cfe0fa;
}
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 4px; color: #9fb0cd; }
QLabel { background: transparent; }
QLabel#hint { color: #7f91b0; font-size: 12px; }
QLabel#recommend {
    color: #ffd479; font-size: 12px;
    background: rgba(255, 207, 112, 0.08);
    border: 1px solid rgba(255, 207, 112, 0.35);
    border-radius: 6px; padding: 7px 10px;
}
QLabel#ok { color: #7fd1a3; }
QLabel#error { color: #ff9292; }
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox {
    background: #10151f; border: 1px solid #2a3752; border-radius: 6px;
    color: #dbe4f5; padding: 5px 8px; selection-background-color: #2f6feb;
}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus { border-color: #3f6fc4; }
QComboBox {
    background: #10151f; border: 1px solid #2a3752; border-radius: 6px;
    color: #dbe4f5; padding: 4px 8px; min-height: 22px;
}
QComboBox::drop-down { border: none; width: 18px; }
QComboBox QAbstractItemView {
    background: #1b2333; color: #dbe4f5; selection-background-color: #2f6feb;
    border: 1px solid #2a3752; outline: none;
}
QPushButton {
    background: #232e44; border: 1px solid #31405e; border-radius: 7px;
    color: #dbe4f5; padding: 6px 14px;
}
QPushButton:hover { background: #2b3a56; }
QPushButton:pressed { background: #1d2738; }
QPushButton:disabled { color: #5c6b85; background: #1b2434; }
QPushButton#primary { background: #2f6feb; border-color: #2f6feb; color: #ffffff; }
QPushButton#primary:hover { background: #3d7df5; }
QPushButton:checked { background: #2f6feb; border-color: #2f6feb; color: #ffffff; }
QPushButton#readerClose { padding: 0; }
QCheckBox { spacing: 8px; background: transparent; }
QCheckBox::indicator {
    width: 16px; height: 16px; border-radius: 4px;
    border: 1px solid #3a4a69; background: #10151f;
}
QCheckBox::indicator:checked { background: #2f6feb; border-color: #2f6feb; }
QListWidget, QTableWidget {
    background: #10151f; border: 1px solid #26324a; border-radius: 6px;
    alternate-background-color: #151d2b; gridline-color: #223049;
    selection-background-color: #2f6feb; selection-color: #ffffff;
}
QHeaderView::section {
    background: #1a2232; color: #9fb0cd; border: none;
    border-bottom: 1px solid #26324a; padding: 6px 8px;
}
QScrollBar:vertical { background: transparent; width: 9px; margin: 2px; }
QScrollBar::handle:vertical { background: #33415e; border-radius: 4px; min-height: 24px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar:horizontal { background: transparent; height: 9px; margin: 2px; }
QScrollBar::handle:horizontal { background: #33415e; border-radius: 4px; min-width: 24px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QMenu {
    background: #1a2232; border: 1px solid #2a3752; border-radius: 8px; padding: 6px;
}
QMenu::item { padding: 7px 22px 7px 14px; border-radius: 5px; }
QMenu::item:selected { background: #2f6feb; }
QMenu::separator { height: 1px; background: #2a3752; margin: 5px 8px; }
QToolTip {
    background: #1a2232; color: #dbe4f5; border: 1px solid #3a4a69; padding: 4px 8px;
}
QFrame#readerPanel {
    background-color: #161d2b; border: 1px solid #2a3752; border-radius: 12px;
}
QLabel#readerTitle { font-size: 14px; font-weight: 600; color: #eef4ff; }
QLabel#readerStatus { color: #7f91b0; font-size: 12px; }
QFrame#readerEntry {
    background: #1b2333; border: 1px solid #26324a; border-radius: 8px;
}
QLabel#readerMeta { color: #7f91b0; font-size: 11px; }
QLabel#readerTranslation { color: #e6edfb; font-size: 14px; }
QLabel#readerSource { color: #9fb0cd; font-size: 12px; }
QToolButton#readerLink {
    border: none; color: #6f9df0; background: transparent; padding: 2px 6px;
}
QToolButton#readerLink:hover { color: #9cc0ff; }
"""
