# SMT Jig Manager — ghi chú cho Claude

- Luôn trả lời người dùng bằng **tiếng Việt**. Người dùng là kỹ sư thiết kế cơ khí (jig SMT), không phải lập trình viên.
- Người dùng muốn **tiết kiệm token**: làm trực tiếp, hạn chế subagent, đọc đúng đoạn cần sửa.
- Phần mềm Windows quản lý sản xuất xưởng jig SMT: Python 3.12 + PySide6 + SQLite (1 máy, dữ liệu ở %APPDATA%\SMTJigManager).
- Loại jig: pallet hàn sóng, carrier reflow, jig đỡ in kem, đồ gá router, jig lắp ráp. Máy CNC Fanuc. Vật liệu: Durostone, nhôm, FR4/Bakelite, POM; chốt/bạc SUS304.

## Cấu trúc
- `smtjig/workflow.py` — luồng tổng: nhận đơn → nạp Gerber → xác nhận kích thước linh kiện (tự học) → thiết kế sơ bộ → ước tính ngày giao → báo giá → duyệt → bóc tách/DXF/CNC/vật tư/PO/lịch máy → giao hàng.
- `gerber/` đọc Gerber/Excellon/PnP/BOM · `library/` thư viện linh kiện tự học · `design/` sinh jig + bản vẽ PDF/DXF · `cam/` G-code Fanuc · `planning/` lịch máy · `purchasing/` mua hàng/kho · `documents/` PDF (báo giá, PO, phiếu giao) · `reports/` thống kê · `ui/` giao diện.
- `models.py` dataclass dùng chung, `db.py` schema + cài đặt mặc định.

## Kiểm tra
- Test: `python -m pytest tests -q` (UI test cần `QT_QPA_PLATFORM=offscreen`). Dữ liệu mẫu: `samples/demo_board.zip`.
- Build EXE: GitHub Actions `Build Windows EXE` (chạy tay qua `gh workflow run build-windows.yml --ref main`), có bước `--selftest` mở thử exe.
- Comment trong G-code chỉ dùng ASCII in hoa không dấu.

## Quy tắc xưởng (người dùng yêu cầu — luôn giữ)
- Chữ khắc trên jig cao tối thiểu **4.5 mm**, dùng **font 1 nét** (single-stroke, `design/engrave.py`), không khắc viền.
- Jig SMT (pallet hàn sóng, carrier reflow, đỡ in kem) không yêu cầu tấm thép đè → **chỉ có tấm chính**, không chốt/kẹp/nam châm/vít/keo (`steel_cover`).
- Bản vẽ: chỉ thể hiện linh kiện mặt sau (bottom); hình to nhất có thể, ít khoảng trống; ghi chú để khung nhỏ.
- Chiều cao linh kiện "chưa chắc" → vẫn hỏi lại lần sau + khoét hốc sâu thêm (`comp_unsure_extra_z`).
- Báo giá: lãi % ↔ đơn giá liên kết 2 chiều; phí giao hàng theo km + gấp/không gấp.
- Màu/tên layer: người dùng có tiêu chuẩn riêng — CHƯA nhận được, hỏi lại trước khi sửa layer.

## Hạn chế đã biết
Gerber chưa hỗ trợ %SR% (panel) và %LPC%; ảnh bảng mạch chỉ lưu tham khảo; chưa mô phỏng va chạm đồ kẹp; thông số cắt/giá phôi là giả định, người dùng cần nhập giá trị thật trong Cài đặt.
