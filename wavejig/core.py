"""Luồng thiết kế pallet hàn sóng không cần đơn hàng (không giao diện → test được).

Nạp Gerber → xác nhận kích thước linh kiện (thư viện tự học) → sinh pallet + bản vẽ sơ bộ →
xuất bản vẽ PDF, DXF từng chi tiết, chương trình CNC Fanuc (+ ảnh mô phỏng đường dao).
Dự án lưu thành 1 file .wpd (JSON: bảng mạch + tham số + thiết kế).
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from smtjig.db import Database
from smtjig.models import BoardData, Component, JigDesign

from . import JIG_TYPE, __version__

PROJECT_EXT = ".wpd"


def data_dir() -> Path:
    """Thư mục dữ liệu riêng (thư viện linh kiện, cài đặt, dao, vật liệu) — không đụng SMT Jig Manager."""
    env = os.environ.get("WAVEJIG_DATA")
    if env:
        return Path(env)
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", Path.home())) / "WavePalletDesigner"
    return Path.home() / ".wavejig"


def open_db(path: Path | str | None = None) -> Database:
    p = Path(path) if path else data_dir() / "wavejig.db"
    p.parent.mkdir(parents=True, exist_ok=True)
    db = Database(p)
    if not db.q1("SELECT 1 FROM component_lib LIMIT 1"):
        from smtjig.library.components import ComponentLibrary
        ComponentLibrary(db).seed_builtin()
    return db


def safe_code(s: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_.-]+", "_", (s or "").strip()).strip("_.")
    return s[:40] or "PALLET"


@dataclass
class Project:
    code: str = "PALLET"                 # mã bản vẽ / mã chi tiết (part_no = <code>-01...)
    name: str = ""                       # tên bảng mạch
    quantity: int = 1
    thickness_pcb: float = 1.6
    params: dict = field(default_factory=dict)     # tham số khác mặc định (rules.py wave_pallet)
    board: Optional[BoardData] = None
    design: Optional[JigDesign] = None
    path: Optional[Path] = None          # file .wpd đang mở

    # ---------------------------------------------------------------- lưu / mở
    def to_dict(self) -> dict:
        return {"app": "WavePalletDesigner", "version": __version__, "code": self.code, "name": self.name,
                "quantity": self.quantity, "thickness_pcb": self.thickness_pcb, "params": self.params,
                "board": self.board.to_dict() if self.board else None,
                "design": json.loads(self.design.to_json()) if self.design else None}

    def save(self, path: Path | str) -> Path:
        path = Path(path)
        if path.suffix.lower() != PROJECT_EXT:
            path = path.with_suffix(PROJECT_EXT)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.to_dict(), ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
        self.path = path
        return path

    @staticmethod
    def load(path: Path | str) -> "Project":
        path = Path(path)
        d = json.loads(path.read_text(encoding="utf-8"))
        if d.get("app") != "WavePalletDesigner":
            raise ValueError(f"{path.name} không phải file dự án Wave Pallet Designer")
        p = Project(code=d.get("code") or "PALLET", name=d.get("name") or "",
                    quantity=int(d.get("quantity") or 1), thickness_pcb=float(d.get("thickness_pcb") or 1.6),
                    params=dict(d.get("params") or {}))
        if d.get("board"):
            p.board = BoardData.from_dict(d["board"])
        if d.get("design"):
            p.design = JigDesign.from_json(json.dumps(d["design"]))
        p.path = path
        return p


# -------------------------------------------------------------------- các bước
def import_board(db: Database, project: Project, paths: list[Any], thickness: float = 1.6) -> list[Component]:
    """Phân tích Gerber/Excellon/PnP/BOM (file, thư mục hoặc .zip). Trả linh kiện cần xác nhận kích thước."""
    from smtjig.gerber.board import analyze_board, collect_files
    from smtjig.workflow import components_to_confirm
    work = Path(tempfile.mkdtemp(prefix="wavejig_"))
    files = collect_files([Path(p) for p in paths], work)
    files = [f for f in files if f.suffix.lower() not in (".jpg", ".jpeg", ".png", ".bmp")]
    if not files:
        raise ValueError("Không tìm thấy file Gerber/Excellon nào trong mục đã chọn")
    board = analyze_board(files, db=db, thickness=thickness, name=project.name)
    project.board = board
    project.thickness_pcb = thickness
    project.design = None
    if not project.name and board.name:
        project.name = board.name
    if project.code in ("", "PALLET") and project.name:
        project.code = safe_code(project.name)
    return components_to_confirm(board)


def rules(params: Optional[dict] = None) -> dict:
    from smtjig.design.rules import get_rules
    return get_rules(JIG_TYPE, params)


def make_design(db: Database, project: Project) -> JigDesign:
    from smtjig.design.generator import generate_design
    if project.board is None:
        raise ValueError("Chưa nạp file bảng mạch (Gerber)")
    design = generate_design(project.board, JIG_TYPE, safe_code(project.code), quantity=project.quantity,
                             db=db, params=dict(project.params) or None)
    if project.name:
        design.board_name = project.name
    project.design = design
    return design


def render_preview(db: Database, project: Project, out_dir: Path | str) -> tuple[Path, Path]:
    from smtjig.design.drawing import render_preview as _rp
    if project.design is None:
        make_design(db, project)
    out_dir = Path(out_dir)
    code = safe_code(project.code)
    pdf, png = out_dir / f"{code}_BanVe.pdf", out_dir / f"{code}_BanVe.png"
    _rp(project.design, project.board, pdf, png, db=db)
    return pdf, png


def drawing_info(db: Database, project: Project) -> dict:
    from smtjig.design.drawing import dxf_info
    o = {"code": safe_code(project.code), "quantity": project.quantity, "customer_name": ""}
    return dxf_info(db, project.design, o)


def export_all(db: Database, project: Project, out_dir: Path | str, gcode: bool = True) -> dict:
    """Xuất trọn bộ vào out_dir: bản vẽ PDF (+PNG), DXF/, CNC/ (G-code Fanuc + ảnh đường dao), dự án .wpd."""
    from smtjig.cam.fanuc import generate_programs, render_backplot, write_programs
    from smtjig.design.drawing import export_part_dxf
    if project.design is None:
        make_design(db, project)
    design = project.design
    design.params["quantity"] = project.quantity
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    pdf, png = render_preview(db, project, out)
    dxf_dir, nc_dir = out / "DXF", out / "CNC"
    dxfs: list[Path] = []
    ncs: list[Path] = []
    warns: list[str] = []
    info = drawing_info(db, project)
    minutes = 0.0
    for p in design.parts:
        if p.make != "cnc":
            continue
        dxf_dir.mkdir(parents=True, exist_ok=True)
        try:
            dxfs.append(export_part_dxf(p, dxf_dir / f"{p.part_no}.dxf", design, info, db))
        except Exception as e:  # noqa: BLE001
            warns.append(f"Lỗi xuất DXF {p.part_no}: {e}")
        if not gcode:
            continue
        progs = generate_programs(p, db)
        paths = write_programs(progs, nc_dir)
        for pg, path in zip(progs, paths):
            ncs.append(path)
            minutes += pg.total_minutes
            warns += [f"{p.part_no} O{pg.program_no}: {w}" for w in pg.warnings]
            try:
                render_backplot(pg.gcode, path.with_suffix(".png"), p.stock_x, p.stock_y,
                                title=f"O{pg.program_no} {p.part_no} {pg.side.upper()}")
            except Exception:  # noqa: BLE001
                pass
    wpd = project.save(out / f"{safe_code(project.code)}{PROJECT_EXT}")
    return {"pdf": pdf, "png": png, "dxf": dxfs, "nc": ncs, "project": wpd, "warnings": warns,
            "cnc_minutes": round(minutes, 1), "out_dir": out}


def summary(project: Project) -> str:
    """Tóm tắt 1 dòng cho thanh trạng thái."""
    b = project.board
    if b is None:
        return "Chưa nạp bảng mạch"
    bot = [c for c in b.components if (c.side or "").lower().startswith("b")]
    tht = [c for c in b.components if c.is_tht]
    s = (f"Bảng mạch {b.width:.1f} × {b.height:.1f} mm · {len(b.components)} linh kiện "
         f"({len(bot)} mặt dưới, {len(tht)} chân cắm) · {len(b.holes)} lỗ")
    d = project.design
    if d and d.parts:
        p = d.parts[0]
        s += f" · Pallet {p.stock_x:.0f} × {p.stock_y:.0f} × {p.thickness:g} mm {p.material}"
    return s
