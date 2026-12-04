"""Giao diện sáng, gọn cho SMT Jig Manager (QSS + font)."""
from __future__ import annotations

import sys

from PySide6.QtGui import QFont, QFontDatabase, QPalette, QColor
from PySide6.QtWidgets import QApplication

PRIMARY = "#1e40af"        # xanh đậm - nút chính
PRIMARY_HOVER = "#1d4ed8"
DANGER = "#b91c1c"
SUCCESS = "#15803d"
WARNING_BG = "#fef3c7"
BORDER = "#d6dbe3"
BG = "#f4f6f9"
NAV_BG = "#1f2937"

QSS = f"""
QWidget {{ color: #1f2937; }}
QMainWindow, QDialog {{ background: {BG}; }}
QToolTip {{ background: #111827; color: white; border: none; padding: 4px 6px; }}

/* ---- thanh điều hướng ---- */
QListWidget#nav {{
    background: {NAV_BG}; color: #e5e7eb; border: none; outline: 0;
    padding-top: 6px; font-size: 14px;
}}
QListWidget#nav::item {{ padding: 11px 14px; border-left: 4px solid transparent; }}
QListWidget#nav::item:hover {{ background: #374151; }}
QListWidget#nav::item:selected {{ background: #111827; color: white; border-left: 4px solid #60a5fa; }}
QLabel#navTitle {{ background: {NAV_BG}; color: white; font-size: 17px; font-weight: 700; padding: 16px 14px 4px 14px; }}
QLabel#navSub {{ background: {NAV_BG}; color: #9ca3af; font-size: 11px; padding: 0 14px 10px 14px; }}

QLabel#pageTitle {{ font-size: 20px; font-weight: 700; color: #111827; }}
QLabel#hint {{
    background: #eff6ff; border: 1px solid #bfdbfe; border-radius: 6px; padding: 7px 10px; color: #1e3a8a;
}}
QLabel#warnBox {{
    background: {WARNING_BG}; border: 1px solid #fcd34d; border-radius: 6px; padding: 7px 10px; color: #78350f;
}}
QLabel#bigDate {{ font-size: 26px; font-weight: 700; color: {PRIMARY}; }}
QLabel#kpiValue {{ font-size: 17px; font-weight: 700; color: #111827; }}
QLabel#kpiLabel {{ color: #6b7280; }}
QFrame#card {{ background: white; border: 1px solid {BORDER}; border-radius: 8px; }}
QFrame#nextStep {{ background: #ecfdf5; border: 1px solid #a7f3d0; border-radius: 6px; }}

/* ---- nút ---- */
QPushButton {{
    background: white; border: 1px solid #c3cad5; border-radius: 5px; padding: 6px 14px; min-height: 20px;
}}
QPushButton:hover {{ background: #f1f5f9; border-color: #94a3b8; }}
QPushButton:pressed {{ background: #e2e8f0; }}
QPushButton:disabled {{ color: #9ca3af; background: #f3f4f6; border-color: #e5e7eb; }}
QPushButton[kind="primary"] {{ background: {PRIMARY}; color: white; border: 1px solid {PRIMARY}; font-weight: 600; }}
QPushButton[kind="primary"]:hover {{ background: {PRIMARY_HOVER}; }}
QPushButton[kind="primary"]:disabled {{ background: #93a5d6; border-color: #93a5d6; color: #eef2ff; }}
QPushButton[kind="danger"] {{ background: white; color: {DANGER}; border: 1px solid #fca5a5; }}
QPushButton[kind="danger"]:hover {{ background: #fef2f2; }}
QPushButton[kind="success"] {{ background: {SUCCESS}; color: white; border: 1px solid {SUCCESS}; font-weight: 600; }}
QPushButton[kind="success"]:hover {{ background: #16a34a; }}
QPushButton[kind="success"]:disabled {{ background: #9fd3b0; border-color: #9fd3b0; color: #f0fdf4; }}

/* ---- ô nhập ---- */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit, QPlainTextEdit, QTextEdit {{
    background: white; border: 1px solid #c3cad5; border-radius: 4px; padding: 4px 6px;
    selection-background-color: #bfdbfe; selection-color: #111827;
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QDateEdit:focus,
QPlainTextEdit:focus, QTextEdit:focus {{ border: 1px solid {PRIMARY_HOVER}; }}
QSpinBox::up-button, QDoubleSpinBox::up-button, QDateEdit::up-button {{
    subcontrol-origin: border; subcontrol-position: top right; width: 18px;
    border-left: 1px solid #d6dbe3; border-top-right-radius: 4px; background: #f8fafc;
}}
QSpinBox::down-button, QDoubleSpinBox::down-button, QDateEdit::down-button {{
    subcontrol-origin: border; subcontrol-position: bottom right; width: 18px;
    border-left: 1px solid #d6dbe3; border-bottom-right-radius: 4px; background: #f8fafc;
}}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover, QSpinBox::down-button:hover,
QDoubleSpinBox::down-button:hover {{ background: #e2e8f0; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow, QDateEdit::up-arrow {{
    image: none; width: 0; height: 0; border-left: 4px solid transparent; border-right: 4px solid transparent;
    border-bottom: 5px solid #4b5563;
}}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow, QDateEdit::down-arrow, QComboBox::down-arrow {{
    image: none; width: 0; height: 0; border-left: 4px solid transparent; border-right: 4px solid transparent;
    border-top: 5px solid #4b5563;
}}
QComboBox::drop-down, QDateEdit::drop-down {{
    subcontrol-origin: padding; subcontrol-position: top right; width: 20px; border-left: 1px solid #d6dbe3;
}}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QDateEdit:disabled {{
    background: #f3f4f6; color: #6b7280;
}}

/* ---- bảng ---- */
QTableView, QTableWidget, QListWidget, QTreeWidget {{
    background: white; alternate-background-color: #f8fafc; border: 1px solid {BORDER}; border-radius: 4px;
    gridline-color: #e5e7eb; selection-background-color: #dbeafe; selection-color: #111827;
}}
QHeaderView::section {{
    background: #eef1f5; color: #374151; border: none; border-right: 1px solid {BORDER};
    border-bottom: 1px solid {BORDER}; padding: 5px 6px; font-weight: 600;
}}

/* ---- tab, nhóm ---- */
QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 4px; background: {BG}; top: -1px; }}
QTabBar::tab {{
    background: #e5e9ef; border: 1px solid {BORDER}; border-bottom: none; padding: 7px 14px; margin-right: 2px;
    border-top-left-radius: 5px; border-top-right-radius: 5px; color: #374151;
}}
QTabBar::tab:selected {{ background: {BG}; color: {PRIMARY}; font-weight: 600; }}
QTabBar::tab:disabled {{ color: #9ca3af; }}
QGroupBox {{
    background: white; border: 1px solid {BORDER}; border-radius: 6px; margin-top: 14px; padding: 10px 8px 8px 8px;
    font-weight: 600;
}}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: #1e3a8a; }}
QScrollArea {{ border: 1px solid {BORDER}; background: white; }}
QStatusBar {{ background: #e5e9ef; color: #374151; }}
QProgressBar {{ border: 1px solid {BORDER}; border-radius: 4px; background: #f1f5f9; text-align: center; height: 16px; }}
QProgressBar::chunk {{ background: #3b82f6; border-radius: 3px; }}
QMenuBar {{ background: white; border-bottom: 1px solid {BORDER}; }}
QMenuBar::item:selected {{ background: #e0e7ff; }}
QMenu {{ background: white; border: 1px solid {BORDER}; }}
QMenu::item:selected {{ background: #dbeafe; color: #111827; }}
"""


def pick_font_family() -> str:
    fams = set(QFontDatabase.families())
    order = ["Segoe UI", "DejaVu Sans", "Noto Sans", "Arial"] if sys.platform == "win32" else \
        ["DejaVu Sans", "Noto Sans", "Segoe UI", "Arial"]
    for f in order:
        if f in fams:
            return f
    return QApplication.font().family()


def apply_style(app: QApplication) -> None:
    """Đặt font (Segoe UI 10 trên Windows, DejaVu Sans nơi khác) + style Fusion + QSS sáng."""
    app.setStyle("Fusion")
    pal = app.palette()
    pal.setColor(QPalette.Window, QColor(BG))
    pal.setColor(QPalette.Base, QColor("white"))
    pal.setColor(QPalette.Highlight, QColor("#dbeafe"))
    pal.setColor(QPalette.HighlightedText, QColor("#111827"))
    app.setPalette(pal)
    f = QFont(pick_font_family(), 10)
    app.setFont(f)
    app.setStyleSheet(QSS)


def set_kind(btn, kind: str):
    """Đánh dấu nút: primary / danger / success."""
    btn.setProperty("kind", kind)
    btn.style().unpolish(btn)
    btn.style().polish(btn)
    return btn
