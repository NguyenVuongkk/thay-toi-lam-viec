"""Chạy thử chương trình trên máy Fanuc thật và ghi nhận để chỉnh post-processor.

Phần mềm không thay được bước chạy thử trên máy: module này cung cấp quy trình chạy thử,
gợi ý xử lý alarm thường gặp (tham khảo - đối chiếu sổ tay máy) và nhật ký `cam_trials`
gắn với phiên bản post (`post_version`) để biết bản post nào đã chạy ổn trên máy nào.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Optional

RESULTS = [("ok", "Chạy tốt, đúng kích thước"), ("adjust", "Chạy được nhưng phải chỉnh"),
           ("fail", "Không chạy được / dừng máy")]
RESULT_NAME = dict(RESULTS)

CHECKLIST = [
    "In phiếu dao, đối chiếu số T / H / D trên máy. Nhập bù dao từ máy vào phần mềm (Cài đặt > Dao cụ) "
    "rồi bấm «Kiểm tra» lại chương trình.",
    "Ra gốc G54 (X0 Y0 góc dưới-trái phôi, Z0 mặt trên). Ghi tọa độ máy G54 vào Cài đặt > Máy CNC "
    "để phần mềm kiểm tra vượt hành trình.",
    "Gá kẹp đúng vị trí đã khai báo trong cửa sổ Mô phỏng & kiểm tra (không có lỗi va chạm kẹp).",
    "Chạy khô: dời Z lên +50 bằng WORK SHIFT (EXT), bật SINGLE BLOCK, RAPID 25%, FEED thấp. "
    "Quan sát đường chạy trên màn hình đồ họa của máy.",
    "Trả WORK SHIFT về 0. Lần đầu dao vào phôi: SINGLE BLOCK, theo dõi DISTANCE TO GO trước mỗi khối xuống Z.",
    "Sau gia công: đo hốc, lỗ, khoảng cách tâm lỗ, chiều sâu. Ghi độ lệch vào nhật ký.",
    "Ghi nhật ký chạy thử (kết quả, alarm, phải sửa gì). Nếu sửa post trong Cài đặt thì tăng «Phiên bản post».",
]

# Gợi ý cho alarm Fanuc 0i/0i-F hay gặp với chương trình CAM (tham khảo, đối chiếu sổ tay của máy).
ALARM_HINTS: dict[int, tuple[str, str]] = {
    3: ("TOO MANY DIGITS", "Số quá nhiều chữ số. Kiểm tra số chương trình O (tối đa 4 chữ số) và định dạng số."),
    6: ("ILLEGAL USE OF NEGATIVE SIGN", "Dấu âm ở địa chỉ không cho phép (P, Q, L...)."),
    7: ("ILLEGAL USE OF DECIMAL POINT", "Địa chỉ không nhận dấu chấm. Thử đổi «Kiểu số thập phân» hoặc báo lại để "
                                        "sửa post cho địa chỉ đó."),
    9: ("IMPROPER NC-ADDRESS", "Địa chỉ lạ trong chương trình. Kiểm tra comment có ký tự lạ / dòng N."),
    10: ("IMPROPER G-CODE", "Máy không có G-code này. Nếu dừng ở G53 -> chọn «Về gốc» = G28 trong Cài đặt post."),
    11: ("FEED ZERO (COMMAND)", "Thiếu F cho G01/G02/G03 hoặc chu trình khoan."),
    20: ("OVER TOLERANCE OF RADIUS", "Bán kính đầu/cuối cung tròn lệch. Kiểm tra tham số sai số cung (No.3410)."),
    70: ("NO PROGRAM SPACE IN MEMORY", "Bộ nhớ máy không đủ. Chạy DNC / từ thẻ nhớ, hoặc xóa chương trình cũ."),
    73: ("PROGRAM NUMBER ALREADY IN USE", "Trùng số O. Đổi «Số chương trình bắt đầu» hoặc xóa chương trình cũ."),
    85: ("OVERRUN ERROR", "Lỗi truyền RS232. Kiểm tra tốc độ baud / stop bit giữa máy tính và máy."),
    86: ("DR SIGNAL OFF", "Lỗi truyền RS232 (thiết bị chưa sẵn sàng / cáp)."),
    87: ("BUFFER OVERFLOW", "Lỗi truyền RS232 (bắt tay XON/XOFF)."),
    500: ("OVER TRAVEL +", "Vượt hành trình mềm phía +. Kiểm tra G54, nhập tọa độ G54 vào Cài đặt máy rồi kiểm tra."),
    501: ("OVER TRAVEL -", "Vượt hành trình mềm phía -. Kiểm tra G54 / chiều dài dao / kê phôi."),
}


def alarm_number(text: str) -> Optional[int]:
    m = re.search(r"(\d{1,4})", text or "")
    return int(m.group(1)) if m else None


def alarm_hint(text: str) -> str:
    n = alarm_number(text)
    if n is None:
        return ""
    if n in ALARM_HINTS:
        name, hint = ALARM_HINTS[n]
        return f"{n:04d} {name}: {hint}"
    return f"Alarm {n}: chưa có gợi ý - tra sổ tay máy và ghi cách xử lý vào nhật ký."


def record_trial(db, *, cam_program_id: Optional[int], program_no: Optional[int], machine_id: Optional[int],
                 result: str, alarm: str = "", issues: str = "", actions: str = "", operator: str = "") -> int:
    if result not in RESULT_NAME:
        raise ValueError(f"Kết quả không hợp lệ: {result}")
    return db.insert("cam_trials", cam_program_id=cam_program_id, program_no=program_no, machine_id=machine_id,
                     tried_at=datetime.now().isoformat(timespec="seconds"), operator=operator, result=result,
                     alarm=alarm.strip(), issues=issues.strip(), actions=actions.strip(),
                     post_version=db.get_setting("post_version", "1"))


def list_trials(db, limit: int = 200) -> list[dict]:
    rows = db.q("""SELECT t.*, m.name AS machine FROM cam_trials t
                   LEFT JOIN machines m ON m.id=t.machine_id ORDER BY t.tried_at DESC, t.id DESC LIMIT ?""",
                (limit,))
    out = []
    for r in rows:
        d = dict(r)
        d["result_name"] = RESULT_NAME.get(d["result"], d["result"])
        out.append(d)
    return out


def post_status(db) -> str:
    """Tóm tắt: phiên bản post hiện tại đã chạy thử bao nhiêu lần, kết quả ra sao."""
    v = db.get_setting("post_version", "1")
    rows = db.q("SELECT result, COUNT(*) n FROM cam_trials WHERE post_version=? GROUP BY result", (v,))
    cnt = {r["result"]: r["n"] for r in rows}
    total = sum(cnt.values())
    if not total:
        return f"Post V{v}: chưa chạy thử trên máy thật."
    return (f"Post V{v}: {total} lần chạy thử - tốt {cnt.get('ok', 0)}, phải chỉnh {cnt.get('adjust', 0)}, "
            f"lỗi {cnt.get('fail', 0)}.")
