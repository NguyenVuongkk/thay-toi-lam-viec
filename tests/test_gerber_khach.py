"""Test hồi quy trên bộ Gerber THẬT của khách (xem tests/gerber_khach/README.md).

Mỗi bộ: chạy toàn luồng nạp Gerber → thiết kế → báo giá → duyệt → DXF/CNC, so số phân tích với expect.json.
Chưa có bộ cho loại jig nào -> bỏ qua kèm nhắc (hoặc báo lỗi nếu SMTJIG_REQUIRE_REAL_GERBER=1).
"""
import importlib.util
import os
import shutil
from pathlib import Path

import pytest

from smtjig.models import JIG_TYPES

_spec = importlib.util.spec_from_file_location(
    "them_bo_gerber_test", Path(__file__).resolve().parents[1] / "scripts" / "them_bo_gerber_test.py")
GK = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(GK)

SETS = GK.list_sets()
SAMPLE = Path(__file__).resolve().parents[1] / "samples" / "demo_board.zip"


@pytest.mark.parametrize("jig_type,set_dir", SETS, ids=[f"{j}/{d.name}" for j, d in SETS] or None)
def test_real_gerber_set(jig_type, set_dir, tmp_path):
    exp = GK._load_expect(set_dir)
    got = GK.run_flow(set_dir, jig_type, work=tmp_path)
    assert got["_parts"] > 0 and got["_pdf"], "không sinh được thiết kế/bản vẽ"
    assert got["_programs"] > 0 and got["_nc_files"] > 0, "không sinh được chương trình CNC"
    assert got["_price"] > 0
    diffs = GK.compare(exp, got)
    assert not diffs, f"{set_dir}: phần mềm đọc khác lần trước:\n  " + "\n  ".join(diffs)


@pytest.mark.parametrize("jig_type", list(JIG_TYPES))
def test_each_jig_type_has_real_set(jig_type):
    if any(j == jig_type for j, _ in SETS):
        return
    msg = (f"Chưa có bộ Gerber thật cho loại '{jig_type}' ({JIG_TYPES[jig_type]}) — thêm bằng: "
           f"python scripts/them_bo_gerber_test.py <file.zip> {jig_type} <ten_bo>")
    if os.environ.get("SMTJIG_REQUIRE_REAL_GERBER") == "1":
        pytest.fail(msg)
    pytest.skip(msg)


def test_add_set_tool_roundtrip(tmp_path):
    """Kiểm tra chính công cụ thêm bộ (dùng dữ liệu mẫu, không phải dữ liệu khách)."""
    d = GK.add_set(SAMPLE, "wave_pallet", "demo", root=tmp_path)
    assert GK.list_sets(tmp_path) == [("wave_pallet", d)]
    exp = GK._load_expect(d)
    r = exp["result"]
    assert abs(r["board_w"] - 120) < 0.5 and abs(r["board_h"] - 80) < 0.5
    assert r["components_top"] + r["components_bottom"] >= 30
    got = GK.run_flow(d, "wave_pallet", work=tmp_path / "w")
    assert GK.compare(exp, got) == []
    # sai số đọc -> phải bị phát hiện
    exp["result"]["board_w"] += 1
    exp["result"]["holes"] += 1
    assert len(GK.compare(exp, got)) == 2
    with pytest.raises(SystemExit):
        GK.add_set(SAMPLE, "wave_pallet", "demo", root=tmp_path)       # đã có, không --cap-nhat
    with pytest.raises(SystemExit):
        GK.add_set(SAMPLE, "khong_co", "x", root=tmp_path)
    shutil.rmtree(d)
