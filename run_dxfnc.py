"""Điểm khởi động DXF to NC (xuất chương trình CNC Fanuc từ bản vẽ DXF).

- Không tham số / kèm file .dxf: mở giao diện.
- `--cli <file.dxf> [file.NC]`: xuất thẳng NC không mở giao diện (dùng cài đặt đã lưu).
- `--selftest <file_ket_qua>`: kiểm tra bản đóng gói, ghi "OK" hoặc lỗi.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def selftest(out: str) -> int:
    import os
    import tempfile
    import traceback
    try:
        tmp = Path(tempfile.mkdtemp(prefix="dxfnc_selftest_"))
        os.environ["DXFNC_DATA"] = str(tmp / "cfg")
        from PySide6.QtWidgets import QApplication
        from dxfnc import core
        from dxfnc.app import MainWindow
        from dxfnc.sample import make_sample_dxf
        app = QApplication.instance() or QApplication(sys.argv[:1])
        dxf = make_sample_dxf(tmp / "mau.dxf")
        w = MainWindow()
        w.show()
        w.load(str(dxf))
        w.wait_idle()
        w.wait_idle()
        assert w.prog and w.prog.ops, "khong tao duoc NC"
        w.write_to(tmp / "mau.NC")
        app.processEvents()
        w.close()
        nc, prog = core.convert(dxf, tmp / "cli.NC")
        Path(out).write_text(f"OK ops={len(prog.ops)} lines={nc.read_text().count(chr(10))}", encoding="utf-8")
        return 0
    except Exception:  # noqa: BLE001
        Path(out).write_text(traceback.format_exc(), encoding="utf-8")
        return 1


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--selftest":
        sys.exit(selftest(sys.argv[2]))
    if len(sys.argv) >= 3 and sys.argv[1] == "--cli":
        from dxfnc import core
        out, prog = core.convert(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None)
        print(f"Da xuat: {out}")
        for w in prog.warnings:
            print(" -", w)
        sys.exit(0)
    from dxfnc.app import main
    sys.exit(main(sys.argv))
