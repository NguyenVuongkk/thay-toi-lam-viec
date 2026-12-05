"""Thêm 1 bộ Gerber THẬT của khách vào bộ test hồi quy (mỗi loại jig nên có ít nhất 1 bộ).

    python scripts/them_bo_gerber_test.py <file.zip|thư_mục> <loại_jig> <tên_bộ> [--day 1.6] [--cap-nhat]

  loại_jig: smt_carrier | wave_pallet | reflow_carrier | print_support | router_fixture | assembly_jig
  Ví dụ:    python scripts/them_bo_gerber_test.py D:\\Khach\\ABC_rev2.zip wave_pallet abc_rev2

Bộ file được chép vào <thư mục bộ test>/<loại_jig>/<tên_bộ>/ và chạy thử toàn bộ luồng (nạp Gerber →
thiết kế → báo giá → DXF/CNC). Kết quả phân tích (kích thước bảng mạch, số linh kiện, số lỗ...) được ghi
vào expect.json: lần sau chạy test mà phần mềm đọc ra khác đi -> test báo lỗi (bắt lỗi hồi quy).
--cap-nhat: ghi đè expect.json (sau khi đã kiểm tra số mới là ĐÚNG).

Thư mục bộ test: biến môi trường SMTJIG_GERBER_KHACH, mặc định tests/gerber_khach/.
LƯU Ý BẢO MẬT: kho GitHub đang để công khai -> file của khách mặc định KHÔNG được commit
(tests/gerber_khach/.gitignore). Nên để bộ test ở ổ riêng/ổ mạng xưởng và đặt SMTJIG_GERBER_KHACH.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

EXPECT = "expect.json"
TOL_MM = 0.05


def sets_root() -> Path:
    return Path(os.environ.get("SMTJIG_GERBER_KHACH") or ROOT / "tests" / "gerber_khach")


def list_sets(root: Path | None = None) -> list[tuple[str, Path]]:
    """[(loại_jig, thư_mục_bộ)] — mỗi thư mục con cấp 2 có expect.json."""
    from smtjig.models import JIG_TYPES
    root = root or sets_root()
    out = []
    for jt in JIG_TYPES:
        d = root / jt
        if d.is_dir():
            out += [(jt, s) for s in sorted(d.iterdir()) if (s / EXPECT).is_file()]
    return out


def input_paths(set_dir: Path) -> list[Path]:
    return sorted(p for p in set_dir.iterdir() if p.name != EXPECT and not p.name.startswith("."))


def run_flow(set_dir: Path, jig_type: str, thickness: float = 1.6, work: Path | None = None) -> dict:
    """Chạy toàn bộ luồng trên DB tạm, trả về số liệu tóm tắt để so với expect.json."""
    from smtjig import orders as O, workflow as W
    from smtjig.db import Database
    from smtjig.design.dfm import check_design

    exp = _load_expect(set_dir)
    tmp = Path(work or tempfile.mkdtemp(prefix="smtjig_gk_"))
    db = Database(tmp / "t.db")
    try:
        oid = O.create_order(db, "Khach test", jig_type, 1, requested_date="2099-01-01")
        board, missing = W.import_board_files(db, oid, input_paths(set_dir),
                                              thickness=float(exp.get("thickness", thickness)))
        dims = exp.get("dims", {})
        for c in {c.package: c for c in missing}.values():
            L, Wd, H = dims.get(c.package) or (c.length or 2, c.width or 2, c.height or 1)
            W.set_component_dims(db, oid, c.package, L, Wd, H)
        _, design, pdf, png = W.make_preliminary_design(db, oid)
        est = W.estimate_order(db, oid, design)
        W.confirm_order(db, oid, unit_price=est["suggested_unit_price"])
        res = W.approve_and_release(db, oid)
        dfm = check_design(design, db)
        top = sum(1 for c in board.components if c.side == "top")
        return {
            "board_w": round(board.width, 3), "board_h": round(board.height, 3),
            "components_top": top, "components_bottom": len(board.components) - top,
            "holes": len(board.holes), "pads": len(board.pads),
            "packages_missing": sorted({c.package for c in missing}),
            # phần thiết kế: chỉ kiểm tra chạy được, không so số (thuật toán còn cải tiến)
            "_parts": len(design.parts), "_programs": res["programs"],
            "_nc_files": len(list(Path(res["nc_dir"]).glob("*.NC"))),
            "_pdf": pdf.exists() and png.exists(), "_price": est["suggested_unit_price"],
            "_dfm_errors": sum(1 for i in dfm if i.severity == "LỖI"),
            "_warnings": list(board.warnings),
        }
    finally:
        db.close()
        if work is None:
            shutil.rmtree(tmp, ignore_errors=True)


def _load_expect(set_dir: Path) -> dict:
    p = set_dir / EXPECT
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}


def compare(expect: dict, got: dict) -> list[str]:
    """Danh sách khác biệt (rỗng = khớp). Khóa bắt đầu '_' không so."""
    diffs = []
    for k, v in expect.get("result", {}).items():
        if k.startswith("_"):
            continue
        g = got.get(k)
        if isinstance(v, float) or isinstance(g, float):
            if g is None or abs(float(g) - float(v)) > TOL_MM:
                diffs.append(f"{k}: mong đợi {v}, đọc được {g}")
        elif g != v:
            diffs.append(f"{k}: mong đợi {v}, đọc được {g}")
    return diffs


def add_set(src: Path, jig_type: str, name: str, thickness: float = 1.6, update: bool = False,
            root: Path | None = None) -> Path:
    from smtjig.models import JIG_TYPES
    if jig_type not in JIG_TYPES:
        raise SystemExit(f"Loại jig không hợp lệ: {jig_type}. Chọn: {', '.join(JIG_TYPES)}")
    dest = (root or sets_root()) / jig_type / name
    if dest.exists() and not update:
        raise SystemExit(f"Đã có bộ {dest}. Dùng --cap-nhat để ghi đè expect.json.")
    if not dest.exists():
        dest.mkdir(parents=True)
        if src.is_dir():
            for p in src.iterdir():
                if p.is_file():
                    shutil.copy2(p, dest / p.name)
        else:
            shutil.copy2(src, dest / src.name)
    old = _load_expect(dest)
    exp = {"jig_type": jig_type, "thickness": old.get("thickness", thickness),
           "dims": old.get("dims", {}), "note": old.get("note", "")}
    (dest / EXPECT).write_text(json.dumps(exp, ensure_ascii=False, indent=1), encoding="utf-8")
    got = run_flow(dest, jig_type)
    exp["result"] = {k: v for k, v in got.items() if not k.startswith("_")}
    (dest / EXPECT).write_text(json.dumps(exp, ensure_ascii=False, indent=1), encoding="utf-8")
    return dest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("nguon", type=Path)
    ap.add_argument("loai_jig")
    ap.add_argument("ten_bo")
    ap.add_argument("--day", type=float, default=1.6, help="chiều dày PCB (mm)")
    ap.add_argument("--cap-nhat", action="store_true")
    a = ap.parse_args(argv)
    dest = add_set(a.nguon, a.loai_jig, a.ten_bo, a.day, a.cap_nhat)
    exp = _load_expect(dest)
    print(f"Da them bo test: {dest}")
    for k, v in exp["result"].items():
        print(f"  {k}: {v}")
    print("Kiem tra lai cac so tren (kich thuoc PCB, so linh kien) co DUNG voi ban mach that khong.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
