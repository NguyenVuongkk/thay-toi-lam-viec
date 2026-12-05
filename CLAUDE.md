# SMT Jig Manager — ghi chú cho Claude

- Luôn trả lời người dùng bằng **tiếng Việt**. Người dùng là kỹ sư thiết kế cơ khí (jig SMT), không phải lập trình viên.
- Người dùng muốn **tiết kiệm token**: làm trực tiếp, hạn chế subagent, đọc đúng đoạn cần sửa.
- **Làm xong việc thì tự tạo pull request luôn** (commit → push → mở PR vào `main`), không cần hỏi lại. Áp dụng cho mọi việc về sau.
- Phần mềm Windows quản lý sản xuất xưởng jig SMT: Python 3.12 + PySide6 + SQLite (1 máy, dữ liệu ở %APPDATA%\SMTJigManager).
- Loại jig: pallet hàn sóng, carrier reflow, jig đỡ in kem, đồ gá router, jig lắp ráp. Máy CNC Fanuc. Vật liệu: Durostone, nhôm, FR4/Bakelite, POM; chốt/bạc SUS304.

## Cấu trúc
- `smtjig/workflow.py` — luồng tổng: nhận đơn → nạp Gerber → xác nhận kích thước linh kiện (tự học) → thiết kế sơ bộ → ước tính ngày giao → báo giá → duyệt → bóc tách/DXF/CNC/vật tư/PO/lịch máy → giao hàng.
- `gerber/` đọc Gerber/Excellon/PnP/BOM · `library/` thư viện linh kiện tự học · `design/` sinh jig + bản vẽ PDF/DXF · `cam/` G-code Fanuc (`fanuc.py` post cấu hình qua settings `post_*`, `verify.py` kiểm tra va chạm kẹp/chiều dài dao/quá chiều dày/hành trình, `offsets.py` đồng bộ bù dao G10, `trial.py` nhật ký chạy thử) · `planning/` lịch máy · `purchasing/` mua hàng/kho · `documents/` PDF (báo giá, PO, phiếu giao) · `reports/` thống kê · `ui/` giao diện.
- `models.py` dataclass dùng chung, `db.py` schema + cài đặt mặc định + `MIGRATIONS` (ALTER cột mới cho DB cũ) + nhật ký thao tác (bảng `audit_log`, ghi bằng TEMP trigger cho các bảng trong `AUDIT_TABLES`; người thao tác = cài đặt `operator_name` hoặc user Windows).
- `datasafety.py` sao lưu/khôi phục .zip (DB + files/), tự sao lưu mỗi ngày, `check_and_repair()` chạy trước khi mở DB lúc khởi động. UI: `ui/page_datasafety.py` (tab Cài đặt → Dữ liệu & sao lưu).
- `costdata.py` số giả định/số thật (cột `verified`), xuất/nhập bảng giá Excel · `planning/actuals.py` giờ thực tế + hệ số (`est_minutes` luôn là số gốc, hệ số nhân ở báo giá & `_Planner`) · `planning/risk.py` cảnh báo trễ hạn.

## Kiểm tra
- Test: `python -m pytest tests -q` (UI test cần `QT_QPA_PLATFORM=offscreen`). Dữ liệu mẫu: `samples/demo_board.zip`.
- Build EXE: GitHub Actions `Build Windows EXE` (chạy tay qua `gh workflow run build-windows.yml --ref main`), có bước `--selftest` mở thử exe.
- Comment trong G-code chỉ dùng ASCII in hoa không dấu.

## Hạn chế đã biết
Gerber chưa hỗ trợ %SR% (panel); %LPC% xử lý theo khung bao (xóa/cắt pad); ODB++ bỏ qua đối tượng cực âm; đo chiều cao trên ảnh cần ảnh chụp nghiêng và người dùng tự chấm đỉnh (`gerber/photo_align.py`, `ui/photo_align.py`); ODB++/IPC-2581 ở `gerber/cad.py`; va chạm đồ kẹp chỉ kiểm tra hình hộp (kẹp do người dùng khai báo), chưa mô phỏng bóc vật liệu; post Fanuc chưa được xác nhận trên máy thật (ghi nhật ký chạy thử); thông số cắt/giá phôi mặc định là giả định (đánh dấu `verified=0`, có cảnh báo) cho tới khi người dùng nhập số thật.
