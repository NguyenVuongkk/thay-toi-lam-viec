"""Xóa thư viện không dùng khỏi bản đóng gói PyInstaller để file tải về nhỏ hơn (~20 MB nén).

python installer/thu_gon.py dist/SMTJigManager
Phần mềm chỉ dùng QtCore/QtGui/QtWidgets (giao diện vẽ bằng CPU), không dùng QML/Quick, Qt PDF,
OpenGL phần mềm, bàn phím ảo, ảnh AVIF. Sau khi thu gọn luôn chạy `--selftest` để chắc exe còn mở được.
"""
import shutil
import sys
from pathlib import Path

PATTERNS = [
    "PySide6/opengl32sw.dll",                 # OpenGL giả lập bằng CPU (~19 MB)
    "PySide6/Qt6Quick*.dll", "PySide6/Qt6Qml*.dll", "PySide6/Qt6VirtualKeyboard*.dll",
    "PySide6/Qt6Pdf*.dll", "PySide6/plugins/imageformats/qpdf.dll",
    "PySide6/plugins/platforminputcontexts/qtvirtualkeyboardplugin.dll",
    "PySide6/translations",                   # Qt không có bản dịch tiếng Việt
    "PIL/_avif*.pyd",                          # ảnh AVIF (Pillow tự bỏ qua nếu thiếu)
]


def main(argv: list[str]) -> int:
    root = Path(argv[1])
    base = root / "_internal" if (root / "_internal").is_dir() else root
    freed = 0
    for pat in PATTERNS:
        for p in base.glob(pat):
            if p.is_dir():
                size = sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
                shutil.rmtree(p)
            else:
                size = p.stat().st_size
                p.unlink()
            freed += size
            print(f"  xoa {p.relative_to(root)} ({size / 1048576:.1f} MB)")
    print(f"Da giam {freed / 1048576:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
