# SMT Jig Manager — ghi chú cho Claude

- Luôn trả lời người dùng bằng **tiếng Việt**. Người dùng là kỹ sư thiết kế cơ khí (jig SMT), không phải lập trình viên.
- Người dùng muốn **tiết kiệm token**: làm trực tiếp, hạn chế subagent, đọc đúng đoạn cần sửa.
- Phần mềm Windows quản lý sản xuất xưởng jig SMT: Python 3.12 + PySide6 + SQLite (1 máy, dữ liệu ở %APPDATA%\SMTJigManager).
- Loại jig: pallet hàn sóng, carrier reflow, jig đỡ in kem, đồ gá router, jig lắp ráp. Máy CNC Fanuc. Vật liệu: Durostone, nhôm, FR4/Bakelite, POM; chốt/bạc SUS304.

## Cấu trúc
- `smtjig/workflow.py` — luồng tổng: nhận đơn → nạp Gerber → xác nhận kích thước linh kiện (tự học) → thiết kế sơ bộ → ước tính ngày giao → báo giá → duyệt → bóc tách/DXF/CNC/vật tư/PO/lịch máy → giao hàng.
- `gerber/` đọc Gerber/Excellon/PnP/BOM · `library/` thư viện linh kiện tự học · `design/` sinh jig + bản vẽ PDF/DXF · `cam/` G-code Fanuc · `planning/` lịch máy · `purchasing/` mua hàng/kho · `documents/` PDF (báo giá, PO, phiếu giao) · `reports/` thống kê · `ui/` giao diện.
- `models.py` dataclass dùng chung, `db.py` schema + cài đặt mặc định.
- Loại `smt_carrier` (Carrier SMT): kích thước jig theo khách (`jig_w/jig_h`), tự xoay PCB, ray mặt sau (`rail_*`), hốc hạ PCB sâu = PCB−0.1, khoét thủng + gân, hốc móc tay chữ nhật, khắc chữ (`engrave_code`).
- Tham số theo khách hàng: `customers.design_params` (JSON) — gộp: mặc định loại jig < khách < đơn.
- Bản vẽ DXF: `design/dxf_drawing.py` — hình 1:1, khung A4 (mặc định, setting `drawing_paper`) phóng hệ số s, in Plot scale 1:s; carrier SMT lề PCB→mép jig ≥25 mm; layer F<sâu>/B<sâu>/THR/"cnc khac chu"/"phoi day T"/98/DIM; màu cố định: biên 1, hạ PCB 7, thủng 6, tâm 8, ray 32, tay cầm 5, kích thước 5, khắc 11, hốc khác 3,4,9…; KHÔNG dùng màu 2.

## Kiểm tra
- Test: `python -m pytest tests -q` (UI test cần `QT_QPA_PLATFORM=offscreen`). Dữ liệu mẫu: `samples/demo_board.zip`.
- Build EXE: GitHub Actions `Build Windows EXE` (chạy tay qua `gh workflow run build-windows.yml --ref main`), có bước `--selftest` mở thử exe.
- Comment trong G-code chỉ dùng ASCII in hoa không dấu.

## Hạn chế đã biết
Gerber chưa hỗ trợ %SR% (panel) và %LPC%; ảnh bảng mạch chỉ lưu tham khảo; chưa mô phỏng va chạm đồ kẹp; thông số cắt/giá phôi là giả định, người dùng cần nhập giá trị thật trong Cài đặt.
