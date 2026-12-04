"""Tiện ích giao diện dùng chung (PySide6)."""
from __future__ import annotations

import traceback
from typing import Any, Callable, Iterable, Optional, Sequence

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt, QThread, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QHeaderView, QLabel, QMessageBox, QTableView, QWidget,
                               QApplication)

from ..documents.fmt import money as _money  # noqa: F401  (định dạng tiền dùng chung)

STATUS_COLORS = {
    "quoting": "#6b7280",
    "design_review": "#b45309",
    "machining": "#1d4ed8",
    "assembly": "#7c3aed",
    "waiting_delivery": "#0f766e",
    "delivered": "#15803d",
    "cancelled": "#9ca3af",
}


def money(v: Any) -> str:
    try:
        return _money(float(v or 0))
    except Exception:  # noqa: BLE001
        return str(v)


def fmt_dt(v: Any, with_time: bool = True) -> str:
    """'2026-12-04 08:30:00' / datetime / date -> '04/12/2026 08:30'."""
    if v in (None, ""):
        return ""
    from datetime import date, datetime
    if isinstance(v, datetime):
        return v.strftime("%d/%m/%Y %H:%M" if with_time else "%d/%m/%Y")
    if isinstance(v, date):
        return v.strftime("%d/%m/%Y")
    s = str(v)
    try:
        if len(s) >= 16:
            d = datetime.strptime(s[:16], "%Y-%m-%d %H:%M")
            return d.strftime("%d/%m/%Y %H:%M" if with_time else "%d/%m/%Y")
        d = datetime.strptime(s[:10], "%Y-%m-%d")
        return d.strftime("%d/%m/%Y")
    except ValueError:
        return s


def fmt_minutes(m: Any) -> str:
    m = float(m or 0)
    h, mm = divmod(int(round(m)), 60)
    return f"{h} giờ {mm:02d} phút" if h else f"{mm} phút"


class DictTableModel(QAbstractTableModel):
    """Model bảng từ list[dict]. columns = [(key, tiêu đề, formatter|None)]."""

    def __init__(self, columns: Sequence[tuple], rows: Optional[list[dict]] = None, parent=None):
        super().__init__(parent)
        self.columns = list(columns)
        self.rows: list[dict] = rows or []
        self.row_color: Optional[Callable[[dict], Optional[str]]] = None
        self.row_background: Optional[Callable[[dict], Optional[str]]] = None  # màu nền dòng (tùy chọn)

    def set_rows(self, rows: Iterable[dict]) -> None:
        self.beginResetModel()
        self.rows = [dict(r) for r in rows]
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.columns)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = self.rows[index.row()]
        col = self.columns[index.column()]
        key, fmt = col[0], (col[2] if len(col) > 2 else None)
        v = row.get(key)
        if role == Qt.DisplayRole:
            return fmt(v) if fmt else ("" if v is None else str(v))
        if role == Qt.UserRole:
            return v
        if role == Qt.ForegroundRole and self.row_color:
            c = self.row_color(row)
            return QColor(c) if c else None
        if role == Qt.BackgroundRole and self.row_background:
            c = self.row_background(row)
            return QColor(c) if c else None
        if role == Qt.TextAlignmentRole and isinstance(v, (int, float)) and not isinstance(v, bool):
            return int(Qt.AlignRight | Qt.AlignVCenter)
        return None

    def headerData(self, section, orientation, role=Qt.DisplayRole):  # noqa: N802
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return self.columns[section][1]
        return None

    def row_at(self, i: int) -> Optional[dict]:
        return self.rows[i] if 0 <= i < len(self.rows) else None


class DataTable(QTableView):
    """QTableView + DictTableModel + sắp xếp; `selected_row()` trả dict của dòng đang chọn."""

    def __init__(self, columns: Sequence[tuple], parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.model_ = DictTableModel(columns, parent=self)
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.model_)
        self.proxy.setSortRole(Qt.UserRole)
        self.setModel(self.proxy)
        self.setSortingEnabled(True)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setAlternatingRowColors(True)
        self.verticalHeader().setVisible(False)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.horizontalHeader().setStretchLastSection(True)

    def set_rows(self, rows: Iterable[dict]) -> None:
        self.model_.set_rows(rows)
        self.resizeColumnsToContents()

    def selected_row(self) -> Optional[dict]:
        idx = self.currentIndex()
        if not idx.isValid():
            return None
        return self.model_.row_at(self.proxy.mapToSource(idx).row())


def error_box(parent: Optional[QWidget], title: str, exc: BaseException | str) -> None:
    msg = str(exc)
    box = QMessageBox(QMessageBox.Critical, title, msg, parent=parent)
    if isinstance(exc, BaseException):
        box.setDetailedText("".join(traceback.format_exception(exc)))
    box.exec()


def info_box(parent: Optional[QWidget], title: str, text: str) -> None:
    QMessageBox.information(parent, title, text)


def confirm(parent: Optional[QWidget], title: str, text: str) -> bool:
    return QMessageBox.question(parent, title, text) == QMessageBox.Yes


def section_label(text: str) -> QLabel:
    lb = QLabel(text)
    lb.setStyleSheet("font-size: 15px; font-weight: 600; margin: 6px 0 2px 0;")
    return lb


class Worker(QThread):
    """Chạy hàm nặng (phân tích Gerber, CAM...) ở luồng nền. Lưu ý: SQLite connection không dùng chung
    giữa luồng — hàm chạy nền phải tự mở Database(db.path) riêng."""
    done = Signal(object)
    failed = Signal(object)

    def __init__(self, fn: Callable[[], Any], parent=None):
        super().__init__(parent)
        self.fn = fn

    def run(self) -> None:
        try:
            self.done.emit(self.fn())
        except Exception as e:  # noqa: BLE001
            self.failed.emit(e)


def busy(fn: Callable[[], Any]) -> Any:
    """Chạy đồng bộ với con trỏ chờ."""
    QApplication.setOverrideCursor(Qt.WaitCursor)
    try:
        return fn()
    finally:
        QApplication.restoreOverrideCursor()
