# SMT Jig Manager — ghi chú cho Claude

- Luôn trả lời người dùng bằng **tiếng Việt**. Người dùng là kỹ sư thiết kế cơ khí (jig SMT), không phải lập trình viên.
- Người dùng muốn **tiết kiệm token**: làm trực tiếp, hạn chế subagent, đọc đúng đoạn cần sửa.
- Phần mềm Windows quản lý sản xuất xưởng jig SMT: Python 3.12 + PySide6 + SQLite (1 máy, dữ liệu ở %APPDATA%\SMTJigManager).
- Loại jig: pallet hàn sóng, carrier reflow, jig đỡ in kem, đồ gá router, jig lắp ráp. Máy CNC Fanuc. Vật liệu: Durostone, nhôm, FR4/Bakelite, POM; chốt/bạc SUS304.

## Cấu trúc
- `smtjig/workflow.py` — luồng tổng: nhận đơn → nạp Gerber → xác nhận kích thước linh kiện (tự học) → thiết kế sơ bộ → ước tính ngày giao → báo giá → duyệt → bóc tách/DXF/CNC/vật tư/PO/lịch máy → giao hàng.
- `gerber/` đọc Gerber/Excellon/PnP/BOM · `library/` thư viện linh kiện tự học · `design/` sinh jig + bản vẽ PDF/DXF (`titleblock.py` khung tên theo mẫu `resources/templates/khung_ban_ve_mau.dxf`, `dfm.py` kiểm tra quy tắc thiết kế, `step3d.py` xuất STEP qua OCP — **TẠM GÁC theo yêu cầu người dùng**: OCP nằm ở `requirements-3d.txt`, không đóng gói vào exe (tiết kiệm ~170 MB); không có OCP thì nút "Xuất 3D STEP" ẩn và duyệt bản vẽ bỏ qua STEP; CI Linux vẫn cài để test) · `cam/` G-code Fanuc (`fanuc.py` post cấu hình qua settings `post_*`, `verify.py` kiểm tra va chạm kẹp/chiều dài dao/quá chiều dày/hành trình, `offsets.py` đồng bộ bù dao G10, `trial.py` nhật ký chạy thử) · `planning/` lịch máy · `purchasing/` mua hàng/kho · `documents/` PDF (báo giá, PO, phiếu giao) · `reports/` thống kê · `ui/` giao diện.
- `models.py` dataclass dùng chung, `db.py` schema + cài đặt mặc định + `MIGRATIONS` (ALTER cột mới cho DB cũ) + nhật ký thao tác (bảng `audit_log`, ghi bằng TEMP trigger cho các bảng trong `AUDIT_TABLES`; người thao tác = cài đặt `operator_name` hoặc user Windows).
- `datasafety.py` sao lưu/khôi phục .zip (DB + files/), tự sao lưu mỗi ngày, `check_and_repair()` chạy trước khi mở DB lúc khởi động. UI: `ui/page_datasafety.py` (tab Cài đặt → Dữ liệu & sao lưu).
- `auth.py` người dùng + phân quyền (vai trò admin/sales/design/cnc, `ROLE_PERMS`; bảng `users`, `sessions`). Chưa có tài khoản = chế độ 1 người đủ quyền. `require(db, perm)` gọi trong workflow/orders/scheduler; UI ẩn nút/trang (`OrderDialog.PERM_BUTTONS`). `db.current_user` = người đăng nhập (luồng nền `run_task` mang theo). UI: `ui/page_users.py` (đăng nhập, tab Cài đặt → Người dùng & dữ liệu dùng chung, hộp Excel/dữ liệu mẫu).
- `localconfig.py` cấu hình riêng từng máy (`data_dir` thư mục dữ liệu, `last_user`); `shared_data.py` chuyển/trỏ dữ liệu sang thư mục mạng; `db.relink_paths/auto_relink` sửa đường dẫn file (`PATH_COLUMNS`) khi đổi thư mục. SQLite mở với timeout 30 s, journal DELETE.
- `excel_io.py` xuất/nhập Excel khách hàng/đơn hàng/vật tư (khớp tiêu đề không dấu). `demo.py` dữ liệu mẫu mỗi loại jig 1 đơn + file Excel mẫu. Hướng dẫn nhanh: `resources/huong_dan_nhanh.md` (hiện ở Trợ giúp).
- `costdata.py` số giả định/số thật (cột `verified`), xuất/nhập bảng giá Excel · `planning/actuals.py` giờ thực tế + hệ số (`est_minutes` luôn là số gốc, hệ số nhân ở báo giá & `_Planner`) · `planning/risk.py` cảnh báo trễ hạn.
- Loại `smt_carrier` (Carrier SMT): kích thước jig theo khách (`jig_w/jig_h`), tự xoay PCB, ray mặt sau (`rail_*`), hốc hạ PCB sâu = PCB−0.1, khoét thủng + gân, hốc móc tay chữ nhật, khắc chữ (`engrave_code`).
- Tham số theo khách hàng: `customers.design_params` (JSON) — gộp: mặc định loại jig < khách < đơn.
- Bản vẽ DXF: `design/dxf_drawing.py` — hình 1:1, khung A4 (mặc định, setting `drawing_paper`) phóng hệ số s, in Plot scale 1:s; carrier SMT lề PCB→mép jig ≥25 mm; layer F<sâu>/B<sâu>/THR/"cnc khac chu"/"phoi day T"/98/DIM; màu cố định: biên 1, hạ PCB 7, thủng 6, tâm 8, ray 32, tay cầm 5, kích thước 5, khắc 11, hốc khác 3,4,9…; KHÔNG dùng màu 2. Khung tên DXF lấy giá trị từ Cài đặt (`drawing_designer`, `surface_treatment_map`, `drawing_tech_notes`) qua `drawing.dxf_info()`; bản vẽ PDF dùng khung tên mẫu công ty (`titleblock.py`). Chữ khắc mọi loại jig: Feature engrave (x,y góc dưới-trái, width = cao chữ, polygon = khung bao), vẽ/G-code bằng font 1 nét.

## Phần mềm riêng: Wave Pallet Designer (`wavejig/`)
- Tách riêng phần thiết kế pallet hàn sóng: `run_wave.py` → `wavejig/app.py` (giao diện 1 trang: nạp Gerber → xác nhận linh kiện → tham số → tạo thiết kế → xuất PDF/DXF/G-code; tab Thư viện linh kiện + Cài đặt dùng lại của smtjig). Lõi không UI: `wavejig/core.py` (`Project` lưu file `.wpd` JSON; `import_board`, `make_design`, `export_all`).
- Dùng chung lõi `smtjig` (gerber/library/design/cam); không có đơn hàng/báo giá/mua hàng/lịch máy. Dữ liệu riêng `%APPDATA%\WavePalletDesigner\wavejig.db` (env `WAVEJIG_DATA`). Tham số mặc định người dùng lưu ở setting `wave_default_params`.
- `workflow.apply_component_dims(db, board, ...)` = học kích thước không cần đơn; `ComponentDimsDialog(db, None, board)` dùng nó.
- Build: cùng job `build` → `WavePalletDesigner-windows.zip` (có `--selftest`) đăng kèm Releases; build tay `dong_goi_wave.bat`, chạy từ mã nguồn `chay_wave.bat`. Phiên bản riêng `wavejig.__version__`. Test: `tests/test_wavejig.py`.

## Phần mềm riêng: DXF to NC (`dxfnc/`)
- Xuất chương trình CNC Fanuc (.NC kiểu Mastercam của xưởng) từ bản vẽ DXF jig tấm; mặc định mika/ACRYLIC dày 3 mm. `run_dxfnc.py` (giao diện; `--cli <dxf> [nc]`; `--selftest`) → `dxfnc/app.py`; lõi không UI `dxfnc/core.py` (`read_dxf` → `plan` → `write_nc`, `convert`), hình học `dxfnc/geom.py` (nối chuỗi, bù dao giữ cung), DXF mẫu `dxfnc/sample.py`. Không phụ thuộc `smtjig`.
- Quy tắc rút từ 2 cặp file mẫu của người dùng (KTD001655-mika-S, KTD001589-06): layer gán thao tác (tự đoán theo tên/màu, nhớ theo tên layer): "91"/màu 1 = cắt biên, "6"/màu 6 = lỗ tròn, "刻字"/"0" = khắc theo nét, khung/kích thước/Defpoints = bỏ qua. Chỉ gia công hình bên trong biên ngoài (khung bản vẽ tự bị loại). Thứ tự: lỗ (khoan xoắn G3 0.3 mm/vòng, dao ≤0.6×Ø) → khắc (T9 dao vát, Z-0.1 F600/F1500, rút G1 Z1. F1200) → hốc trong → biên ngoài (bù dao, chạy CW, vào dao xoắn theo biên 0.3 mm/vòng từ Z0.2, sâu = dày − da chừa 0.3). Gốc G54 = góc dưới-trái biên + lệch (mặc định 10/10). Dao mặc định T1 Ø6, T3 Ø3, T9 vát.
- Cài đặt `%APPDATA%\DXFtoNC\settings.json` (env `DXFNC_DATA`). Build: cùng job `build` → `DXFtoNC-windows.zip` đăng kèm Releases; build tay `dong_goi_dxfnc.bat`, chạy từ mã nguồn `chay_dxfnc.bat`. Test: `tests/test_dxfnc.py`. File DXF/NC thật của khách không đưa vào kho (kho công khai).

## Kiểm tra
- Test: `python -m pytest tests -q` (UI test cần `QT_QPA_PLATFORM=offscreen`). Dữ liệu mẫu: `samples/demo_board.zip`.
- Build EXE: GitHub Actions `Build Windows EXE` — tự chạy khi `main` thay đổi (bỏ qua file .md), hoặc chạy tay (REST: `POST actions/workflows/build-windows.yml/dispatches`). Job `test-linux` chạy đủ test kể cả giao diện (cài thư viện đồ họa bằng `scripts/cai_thu_vien_linux.sh`, `SMTJIG_REQUIRE_UI=1`); job `build`: exe + `--selftest` + nén `SMTJigManager-windows.zip` + bộ cài Inno Setup (`installer/SMTJigManager.iss`) + `latest.json`, **tự đăng lên Releases** (tag `build-YYYYMMDD-N`, giữ 10 bản; tag `v<phiên bản>` khớp `smtjig/__init__.py` = bản chính thức). Link tải cố định: `releases/latest/download/SMTJigManager-windows.zip`. Build trên nhánh khác chỉ lưu artifact 7 ngày.
- Cập nhật phần mềm: `smtjig/updater.py` + `ui/update_dialog.py` (Trợ giúp → Kiểm tra bản cập nhật; tự kiểm tra 1 lần/ngày lúc mở). Nguồn `update_source`: `github:chủ/kho` (phiên bản lấy từ tên file `SMTJigManager-Setup-<ver>.exe`, không lấy từ tag build-*), URL latest.json, hoặc thư mục ổ mạng. `download()` tải 6 luồng song song (HTTP Range) + tải tiếp khi đứt/hủy (thư mục tạm cố định theo phiên bản). `installer/thu_gon.py` bỏ thư viện Qt/PIL không dùng sau PyInstaller (~20 MB). Người dùng chỉ được báo khi `__version__` tăng → muốn phát hành bản mới: tăng `__version__`.
- Máy Linux thiếu thư viện đồ họa: `tests/conftest.py` tự bỏ qua test giao diện kèm hướng dẫn (không vỡ cả bộ test).
- Bộ Gerber thật của khách: `scripts/them_bo_gerber_test.py <zip> <loại_jig> <tên>` → `tests/gerber_khach/<loại>/<tên>/expect.json`; test `tests/test_gerber_khach.py`. File khách bị `.gitignore` chặn (kho công khai); để ổ riêng qua `SMTJIG_GERBER_KHACH`.
- Comment trong G-code chỉ dùng ASCII in hoa không dấu.

## Git
- Sau khi làm xong và test đạt: commit, push rồi **tự tạo pull request vào `main`** (người dùng đã cho phép sẵn, không cần hỏi lại). Nếu nhánh đã có pull request đang mở thì chỉ push để cập nhật.
- **Tự gộp vào `main`, không chờ người dùng bảo**: khi có nhiều PR/nhánh mở, kiểm tra trùng lặp/xung đột giữa chúng; chỗ trùng chức năng thì chọn bản tối ưu hơn (đầy đủ hơn, nhiều test hơn) và chuyển phần hay của bản kia sang; chỗ chỉ cộng dồn thì giữ cả hai. Gộp vào nhánh tích hợp, chạy toàn bộ test đạt rồi mới merge vào `main` (merge commit để các PR con tự đóng là merged).

## Quy tắc xưởng (người dùng yêu cầu — luôn giữ)
- Chữ khắc trên jig cao tối thiểu **4.5 mm**, dùng **font 1 nét** (single-stroke, `design/engrave.py`), không khắc viền.
- Jig SMT (pallet hàn sóng, carrier reflow, đỡ in kem) không yêu cầu tấm thép đè → **chỉ có tấm chính**, không chốt/kẹp/nam châm/vít/keo (`steel_cover`).
- Bản vẽ: chỉ thể hiện linh kiện mặt sau (bottom); hình to nhất có thể, ít khoảng trống; ghi chú để khung nhỏ.
- Chiều cao linh kiện "chưa chắc" → vẫn hỏi lại lần sau + khoét hốc sâu thêm (`comp_unsure_extra_z`).
- Báo giá: lãi % ↔ đơn giá liên kết 2 chiều; phí giao hàng theo km + gấp/không gấp.
- Màu/tên layer: người dùng có tiêu chuẩn riêng — CHƯA nhận được, hỏi lại trước khi sửa layer.

## Hạn chế đã biết
Gerber chưa hỗ trợ %SR% (panel); %LPC% xử lý theo khung bao (xóa/cắt pad); STEP chưa dựng vát mép cửa sổ và chốt/bạc mua sẵn; ODB++ bỏ qua đối tượng cực âm; đo chiều cao trên ảnh cần ảnh chụp nghiêng và người dùng tự chấm đỉnh (`gerber/photo_align.py`, `ui/photo_align.py`); ODB++/IPC-2581 ở `gerber/cad.py`; va chạm đồ kẹp chỉ kiểm tra hình hộp (kẹp do người dùng khai báo), chưa mô phỏng bóc vật liệu; post Fanuc chưa được xác nhận trên máy thật (ghi nhật ký chạy thử); thông số cắt/giá phôi mặc định là giả định (đánh dấu `verified=0`, có cảnh báo) cho tới khi người dùng nhập số thật.
