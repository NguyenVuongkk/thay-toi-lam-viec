# Hướng dẫn nhanh — SMT Jig Manager

## 1. Tập dùng với dữ liệu mẫu

**Trợ giúp → Nạp dữ liệu mẫu**: phần mềm tạo khách **«KHÁCH MẪU (tập dùng)»** và **mỗi loại jig 1 đơn**,
nạp sẵn bộ Gerber mẫu (bảng mạch 120 × 80 mm, 35 linh kiện, có linh kiện mặt dưới và chân cắm THT),
đã xác nhận kích thước linh kiện và tạo **thiết kế sơ bộ**. Mở trang **Đơn hàng**, gõ «MẪU» vào ô tìm.

Với mỗi đơn mẫu, tập tiếp các bước: **Ước tính → Xuất báo giá PDF → Khách đã đặt hàng → Duyệt bản vẽ**
(sinh DXF, chương trình CNC Fanuc, vật tư, lịch máy) → trang **Sản xuất** bấm Bắt đầu/Hoàn thành →
**Giao hàng**. Tập xong: **Trợ giúp → Xóa dữ liệu mẫu** (chỉ xóa đơn mẫu, không đụng dữ liệu thật).

Bộ file Gerber mẫu nằm ở `samples/demo_board.zip` — dùng để tự tạo đơn mới và thử nạp file.

## 2. Từng loại jig — nhập gì, phần mềm làm gì

| Loại jig | Vật liệu / dày mặc định | Tham số hay chỉnh (tab Thiết kế sơ bộ) | Đơn mẫu |
|---|---|---|---|
| **Carrier SMT** (khay chạy suốt dây chuyền) | Nhôm 6061, 5 mm | `jig_w`, `jig_h` = kích thước jig khách cho; `engrave_code` mã khắc; `rail_sides` ray mặt sau; `board_rotation` | 180 × 140, khắc MAU-CR01 |
| **Pallet hàn sóng** | Durostone, 8 mm | `thickness`; `window_margin` cửa sổ hàn quanh chân THT; `window_chamfer` vát mặt dưới; `rail_keepout` vùng kẹp ray | dày 8 |
| **Carrier reflow** | Durostone, 5 mm | `thickness`; `heat_holes` lỗ thoát nhiệt D5.5 | dày 5 |
| **Jig đỡ in kem** | Nhôm 6061 / POM, tự tính dày | `support_height` nếu máy in yêu cầu chiều cao cố định; `vacuum_holes` | tự tính |
| **Đồ gá phân bản / router** | POM 10 + tấm ép Bakelite 8 | `router_tool_d` dao router; `slot_depth` rãnh 3–5 mm | mặc định |
| **Jig lắp ráp** | POM 15 mm | `seat_depth` hốc ôm PCB; `top_plate` tấm ép | mặc định |

**Lưu ý chung (quy tắc xưởng):**
- Chữ khắc cao tối thiểu **4.5 mm**, font 1 nét, không khắc viền.
- Pallet hàn sóng, carrier reflow, jig đỡ in kem: **chỉ có tấm chính**, không tấm thép đè.
- Bản vẽ chỉ thể hiện linh kiện **mặt sau (bottom)**.
- Linh kiện ghi chiều cao «chưa chắc» → hốc tự sâu thêm (`comp_unsure_extra_z`) và lần sau hỏi lại.
- Tham số riêng của từng khách: chỉnh rồi bấm **«Lưu làm mặc định cho khách hàng này»**.

**File cần xin khách:** Gerber (viền + kem/đồng) + file khoan là bắt buộc; Pick&Place + BOM rất nên có
(biết vị trí, chiều cao linh kiện). ODB++ / IPC-2581 cũng nạp được.

## 3. Nhiều người dùng — phân quyền

Mặc định phần mềm chạy **chế độ 1 người** (không đăng nhập). Để bật đăng nhập:
**Cài đặt → Người dùng & dữ liệu dùng chung → Thêm người dùng** — tài khoản đầu tiên là **Quản trị**.

| Vai trò | Thấy trang | Được làm |
|---|---|---|
| **Quản trị** | tất cả | mọi việc + tạo tài khoản, chọn thư mục dữ liệu, khôi phục sao lưu |
| **Kinh doanh** | Bảng điều khiển, Đơn hàng, Mua hàng & kho, Thư viện, Thống kê | tạo đơn, khách; ước tính, báo giá, chốt đơn; giao hàng, thu tiền; mua hàng; nhập Excel |
| **Thiết kế** | Bảng điều khiển, Đơn hàng, Sản xuất (xem), Thư viện, Cài đặt kỹ thuật | nạp Gerber, xác nhận linh kiện, thiết kế, duyệt bản vẽ & phát lệnh |
| **CNC / sản xuất** | Bảng điều khiển, Đơn hàng (xem), Sản xuất, Thư viện, Cài đặt kỹ thuật | bắt đầu / hoàn thành việc, giờ thực tế, lập lịch, dao cụ, post Fanuc |

- Nút không có quyền sẽ **ẩn**; dù cố gọi, phần mềm vẫn từ chối.
- Nhật ký thao tác ghi **tên người đăng nhập**.
- Đổi người: **Tệp → Đổi người dùng / Đăng xuất** (Ctrl+L). Đổi mật khẩu: **Tệp → Đổi mật khẩu của tôi**.
- Nhân viên nghỉ: **Sửa → bỏ tick «Đang làm việc»** (giữ tên trong nhật ký) thay vì xóa.

## 4. Dữ liệu dùng chung qua mạng (thư mục chia sẻ / máy chủ)

1. Trên máy chủ (hoặc 1 máy luôn bật): tạo thư mục, ví dụ `D:\SMTJig`, **chia sẻ** (Share) cho các máy
   khác với quyền **Đọc + Ghi**. Đường dẫn mạng dạng `\\MAYCHU\SMTJig`.
2. **Máy đang có dữ liệu** (đăng nhập Quản trị): Cài đặt → Người dùng & dữ liệu dùng chung →
   **Chuyển dữ liệu sang thư mục mạng...** → chọn thư mục chia sẻ (trống). Phần mềm copy CSDL + toàn bộ file
   bản vẽ/NC/Gerber, tự sửa đường dẫn. Dữ liệu cũ trên máy vẫn giữ làm bản dự phòng.
3. **Các máy còn lại**: cài phần mềm → **Dùng dữ liệu có sẵn ở thư mục mạng...** → chọn cùng thư mục.
4. Đóng và mở lại phần mềm. Thanh trạng thái hiện «🌐 Dữ liệu dùng chung»; bảng **Máy đang mở phần mềm**
   cho biết ai đang dùng.

**Nên biết:**
- Chọn đường dẫn `\\MAYCHU\...` (phần mềm tự đổi ổ mạng Z:\ sang dạng này) để mọi máy thấy cùng đường dẫn file.
- Phù hợp xưởng nhỏ, **khoảng 2–10 máy**, mạng LAN dây. Không dùng qua Wi-Fi yếu hoặc qua Internet
  (Google Drive/OneDrive đồng bộ) — dễ hỏng CSDL khi 2 máy ghi cùng lúc.
- Khi 2 người lưu cùng lúc, máy sau tự chờ (tối đa 30 giây) chứ không báo lỗi.
- Tự sao lưu mỗi ngày vẫn chạy (chỉ 1 máy làm). Nên đặt **thư mục sao lưu ở ổ khác** với thư mục chung.
- Quay về dữ liệu riêng: **Quay về dữ liệu trên máy này**.

## 5. Xuất / nhập Excel (khách hàng, đơn hàng, vật tư)

- **Tệp → Xuất Excel**: 1 file gồm sheet «Khach hang», «Don hang», «Vat tu» và «Huong dan».
- **Tệp → Tạo file Excel mẫu**: file có sẵn ví dụ (mỗi loại jig 1 đơn, 2 khách, 2 vật tư) để điền theo.
- **Tệp → Nhập từ Excel**: thêm mới hoặc cập nhật.
  - Khách hàng khớp theo **tên**; đơn hàng khớp theo **Mã đơn** (để trống = tạo đơn mới, trạng thái
    Đang báo giá); vật tư khớp theo **Mã vật tư**.
  - **Ô trống = giữ nguyên** giá trị cũ. Cột tiêu đề xám (Trạng thái, Thành tiền...) chỉ để xem.
  - Nhập Excel **không đổi trạng thái đơn** — trạng thái đi theo quy trình trong phần mềm.
  - Ngày ghi `dd/mm/yyyy`; tiền ghi `1500000` hoặc `1.500.000`; loại jig ghi tên tiếng Việt
    (Pallet hàn sóng, Carrier reflow...) hoặc mã (`wave_pallet`...).
  - Dòng lỗi được bỏ qua và báo lại số dòng + lý do, các dòng khác vẫn nhập.
