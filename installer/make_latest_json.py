"""Ghi latest.json cạnh bộ cài (dùng cho nguồn cập nhật trên ổ mạng / web nội bộ).

python installer/make_latest_json.py <phien_ban> <thu_muc_dist> [ghi_chu]
"""
import json
import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    ver, out_dir = argv[1], Path(argv[2])
    notes = argv[3] if len(argv) > 3 else ""
    data = {"version": ver, "url": f"SMTJigManager-Setup-{ver}.exe", "notes": notes}
    (out_dir / "latest.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(out_dir / "latest.json")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
