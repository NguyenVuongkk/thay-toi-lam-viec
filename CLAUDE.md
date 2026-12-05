# SMT Jig Manager — ghi chú cho Claude

- Luôn trả lời người dùng bằng **tiếng Việt**. Người dùng là kỹ sư thiết kế cơ khí (jig SMT), không phải lập trình viên.
- Người dùng muốn **tiết kiệm token**: làm trực tiếp, hạn chế subagent, đọc đúng đoạn cần sửa.
- Phần mềm Windows quản lý sản xuất xưởng jig SMT: Python 3.12 + PySide6 + SQLite (1 máy, dữ liệu ở %APPDATA%\SMTJigManager).
- Loại jig: pallet hàn sóng, carrier reflow, jig đỡ in kem, đồ gá router, jig lắp ráp. Máy CNC Fanuc. Vật liệu: Durostone, nhôm, FR4/Bakelite, POM; chốt/bạc SUS304.

## Cấu trúc
- `smtjig/workflow.py` — luồng tổng: nhận đơn → nạp Gerber → xác nhận kích thước linh kiện (tự học) → thiết kế sơ bộ → ước tính ngày giao → báo giá → duyệt → bóc tách/DXF/CNC/vật tư/PO/lịch máy → giao hàng.
- `gerber/` đọc Gerber/Excellon/PnP/BOM · `library/` thư viện linh kiện tự học · `design/` sinh jig + bản vẽ PDF/DXF (`titleblock.py` khung tên theo mẫu `resources/templates/khung_ban_ve_mau.dxf`, `dfm.py` kiểm tra quy tắc thiết kế, `step3d.py` xuất STEP qua OCP) · `cam/` G-code Fanuc · `planning/` lịch máy · `purchasing/` mua hàng/kho · `documents/` PDF (báo giá, PO, phiếu giao) · `reports/` thống kê · `ui/` giao diện.
- `models.py` dataclass dùng chung, `db.py` schema + cài đặt mặc định.

## Kiểm tra
- Test: `python -m pytest tests -q` (UI test cần `QT_QPA_PLATFORM=offscreen`). Dữ liệu mẫu: `samples/demo_board.zip`.
- Build EXE: GitHub Actions `Build Windows EXE` (chạy tay qua `gh workflow run build-windows.yml --ref main`), có bước `--selftest` mở thử exe.
- Comment trong G-code chỉ dùng ASCII in hoa không dấu.

## Git
- Sau khi làm xong và test đạt: commit, push rồi **tự tạo pull request vào `main`** (người dùng đã cho phép sẵn, không cần hỏi lại). Nếu nhánh đã có pull request đang mở thì chỉ push để cập nhật.

## Hạn chế đã biết
Gerber chưa hỗ trợ %SR% (panel) và %LPC%; STEP chưa dựng vát mép cửa sổ và chốt/bạc mua sẵn; ảnh bảng mạch chỉ lưu tham khảo; chưa mô phỏng va chạm đồ kẹp; thông số cắt/giá phôi là giả định, người dùng cần nhập giá trị thật trong Cài đặt.
