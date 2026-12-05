# SMT Jig Manager — Hướng dẫn sử dụng

Phần mềm quản lý sản xuất cho xưởng thiết kế, gia công jig SMT:
pallet hàn sóng, carrier reflow, jig đỡ in kem, đồ gá phân bản/router, jig lắp ráp.

## 1. Cài đặt trên Windows

**Yêu cầu máy tính:** Windows 10/11 64-bit, RAM từ 8 GB, ổ cứng trống khoảng 2 GB, máy in A4.

**Cách 0 — bộ cài (khuyên dùng):** tải `SMTJigManager-Setup-x.y.z.exe` ở trang Releases của kho GitHub
(hoặc ổ mạng xưởng), nhấp đúp → Next → Install. Không cần quyền quản trị. Gỡ cài đặt **không xóa dữ liệu**.

**Cập nhật:** phần mềm tự kiểm tra bản mới mỗi ngày một lần khi mở; có bản mới sẽ hỏi
"Tải & cài đặt / Bỏ qua bản này / Để sau". Bấm cài: phần mềm tự sao lưu dữ liệu, tải bộ cài, đóng lại, cài và mở lại.
Kiểm tra tay hoặc đổi nguồn: menu **Trợ giúp → Kiểm tra bản cập nhật...**. Xưởng không có Internet: chép
`SMTJigManager-Setup-x.y.z.exe` + `latest.json` lên ổ mạng chung, nhập đường dẫn thư mục đó làm "Nguồn cập nhật".

**Tải chậm?** (đường truyền quốc tế tới GitHub ở Việt Nam hay chậm)
- Cập nhật trong phần mềm đã tự tải **6 luồng song song** và **tải tiếp** khi mạng đứt / bấm Hủy (lần sau không tải lại từ đầu).
- Tải bằng trình duyệt: dùng trình quản lý tải nhiều luồng (IDM, Free Download Manager) — nhanh gấp nhiều lần.
- Chọn file **Setup .exe** (nhỏ hơn file .zip khoảng 30%).
- Nhiều máy trong xưởng: chỉ **1 máy tải**, chép `SMTJigManager-Setup-x.y.z.exe` + `latest.json` lên ổ mạng chung,
  các máy khác đặt "Nguồn cập nhật" là thư mục đó → cập nhật qua mạng LAN trong vài giây.
- Vẫn chậm: thử đổi DNS máy tính sang 1.1.1.1 hoặc 8.8.8.8.

**Cách 1 — chạy từ mã nguồn (dễ cập nhật, sửa đổi):**
1. Cài Python 3.12 từ https://www.python.org/downloads/. Khi cài, **tick "Add python.exe to PATH"**.
2. Giải nén thư mục `smtjig_app` vào ví dụ `D:\SMTJigManager`.
3. Nhấp đúp `chay_phan_mem.bat`. Lần đầu máy tự tải thư viện, mất khoảng 3–5 phút và cần Internet.

**Cách 2 — đóng gói thành file .exe (để cài cho máy khác không có Python):**
1. Làm bước 1–2 ở trên.
2. Nhấp đúp `dong_goi_exe.bat`.
3. Copy nguyên thư mục `dist\SMTJigManager` sang máy khác rồi chạy `SMTJigManager.exe`.
   Nếu máy đã cài Inno Setup 6, file bộ cài `dist\SMTJigManager-Setup-x.y.z.exe` cũng được tạo luôn.

**Dữ liệu** lưu tại `%APPDATA%\SMTJigManager`:
- `smtjig.db` là cơ sở dữ liệu.
- `files\orders\<mã đơn>\` chứa file Gerber, bản vẽ, DXF, chương trình CNC, phiếu giao hàng.

**Sao lưu:** copy cả thư mục này định kỳ, ví dụ hằng tuần sang USB hoặc Google Drive.

## 2. Việc cần làm ngay lần đầu (menu Cài đặt)
- **Công ty:** tên, địa chỉ, MST để in lên báo giá, phiếu giao hàng, đơn đặt hàng.
- **Máy CNC:** nhập đúng số máy, hành trình X/Y/Z, tốc độ trục chính tối đa, chi phí/giờ.
  Mặc định đang có CNC-01 và CNC-02 làm ví dụ.
- **Dao cụ:** số T phải **khớp với ổ dao trên máy** vì chương trình CNC gọi dao theo số T.
- **Vật liệu:** giá phôi (VND/dm³), tốc độ cắt. Các số mặc định chỉ là giả định.
- **Lịch làm việc:** giờ làm/ngày, số ca, ngày nghỉ, chi phí nhân công, % lợi nhuận mục tiêu.

### Nhập số thật thay số giả định
- Cột **Số liệu** ở tab *Máy CNC* và *Vật liệu* ghi «⚠ GIẢ ĐỊNH» cho các số mẫu lúc cài đặt. Khi anh sửa
  một dòng rồi bấm Lưu, dòng đó chuyển thành «Số thật». Bấm Lưu ở tab *Lịch làm việc & chi phí* thì chi phí
  nhân công cũng được tính là số thật.
- Nhập nhanh nhiều dòng: tab *Vật liệu* → **Xuất bảng giá Excel...**, sửa giá phôi, vc, fz, ap (sheet «Vat lieu»)
  và đơn giá giờ máy (sheet «May») → **Nhập bảng giá từ Excel/CSV...**. Ô để trống thì giữ số cũ. Số cũ đã đúng
  thì ghi `DA NHAP` ở cột «Trang thai». Số có thể viết kiểu `350.000` hoặc `0,03`.
- Khi còn số giả định, phần ước tính báo giá và trang Tổng quan sẽ hiện cảnh báo.

### Giờ máy thực tế và hệ số báo giá
- Khi bấm **Hoàn thành**, phần mềm hỏi giờ máy thực tế của cả việc. Nếu công nhân đã bấm *Bắt đầu*, ô này
  điền sẵn thời gian đo được (theo giờ làm việc). Nhập 0 nếu không muốn ghi. Việc đã xong thì sửa bằng nút
  **Sửa giờ thực tế** (tick «Hiện cả việc đã xong»).
- **Hệ số = tổng giờ thực tế / tổng giờ dự kiến** của 30 việc gần nhất, tính riêng cho gia công CNC và lắp ráp.
  Phần mềm chỉ chỉnh sau khi có từ 3 việc trở lên và giới hạn trong khoảng 0,5–3. Hệ số được nhân vào giờ
  máy khi **báo giá** và khi **lập lịch máy**. Xem hoặc chỉnh tay ở *Cài đặt → Giờ thực tế & hệ số*.

### Cảnh báo trễ hạn giao
Trang Tổng quan mô phỏng lại lịch máy (có nhân hệ số) và cảnh báo từng đơn:
- ⛔ **ĐÃ TRỄ HẠN:** quá hạn giao mà chưa giao.
- ⚠ **SẼ TRỄ:** ngày giao dự kiến muộn hơn hạn.
- ⏳ **SÁT HẠN:** còn ít ngày dự phòng (mặc định ≤ 2 ngày làm việc), vật tư về sát hạn, việc đang chạy vượt
  120% giờ dự kiến, hoặc đơn chưa chốt/chưa duyệt bản vẽ mà sắp tới hạn.

## Nhiều người dùng, dữ liệu dùng chung, Excel, dữ liệu mẫu
Xem **Trợ giúp → Hướng dẫn theo loại jig & vai trò** trong phần mềm (file `smtjig/resources/huong_dan_nhanh.md`):
- Tập dùng: **Trợ giúp → Nạp dữ liệu mẫu** tạo mỗi loại jig 1 đơn có sẵn Gerber + thiết kế sơ bộ.
- Phân quyền Quản trị / Kinh doanh / Thiết kế / CNC: **Cài đặt → Người dùng & dữ liệu dùng chung**.
- Đặt dữ liệu ở thư mục mạng `\\MAYCHU\SMTJig` cho nhiều máy cùng dùng.
- **Tệp → Xuất / Nhập Excel** cho khách hàng, đơn hàng, vật tư.

## 3. Quy trình một đơn hàng

| Bước | Anh làm | Phần mềm làm |
|---|---|---|
| 1 | **Đơn hàng → Đơn hàng mới**: khách, loại jig, số lượng, ngày khách cần | Tạo mã đơn `DH-YYMM-xxx`, trạng thái *Đang báo giá* |
| 2 | Nạp file: Gerber (.zip hoặc từng file), file khoan, Pick&Place, BOM, ảnh bảng mạch — hoặc ODB++ (.tgz / thư mục) / IPC-2581 (.xml, .cvg) | Đọc đường viền, lỗ, pad, vị trí linh kiện; tự dò lệch gốc tọa độ giữa PnP và Gerber; panel `%SR%` tự trải ra và nhân linh kiện theo panel; ODB++/IPC-2581 lấy luôn kích thước, chiều cao gói linh kiện |
| 3 | Xác nhận kích thước các linh kiện tô vàng (chưa rõ chiều cao) | **Tự học**: lưu vào Thư viện linh kiện, lần sau gặp lại tự điền |
| 4 | Bấm **Tạo thiết kế sơ bộ** | Sinh jig theo loại: hốc bảng mạch, hốc tránh linh kiện, cửa sổ hàn, chốt H7, rãnh router...; bản vẽ PDF A3 |
| 5 | Bấm **Ước tính thời gian & ngày giao** | Lập trình CNC thử để tính giờ máy, xếp vào hàng đợi hiện tại, cộng thời gian chờ vật tư, lắp ráp, QC → **ngày có thể giao** và giá đề xuất |
| 6 | Chốt đơn giá → **Xuất báo giá PDF** gửi khách | |
| 7 | Khách đặt hàng → **Khách đã đặt hàng** | Trạng thái *Chờ duyệt bản vẽ* |
| 8 | Xem bản vẽ sơ bộ → **Duyệt** (hoặc chỉnh tham số, tạo phiên bản mới) | Bóc tách chi tiết, DXF từng chi tiết, **chương trình CNC Fanuc** (.NC) kèm hình đường chạy dao, kế hoạch vật tư, **đơn mua hàng tự động**, **lập lịch máy** → *Đang gia công* |
| 9 | Công nhân xem **Sản xuất**: lấy việc theo thứ tự từng máy, bấm Bắt đầu/Hoàn thành; thủ kho **Nhập hàng về** khi vật tư đến | Xong gia công → *Đang lắp ráp*; xong lắp ráp + QC → *Chờ giao hàng* |
| 10 | **Giao hàng & in phiếu** | In phiếu giao hàng PDF → *Đã giao hàng*; ghi doanh thu |

**Thống kê:** doanh thu, chi phí theo tháng, lợi nhuận, khách hàng lớn, mức sử dụng máy. Có xuất Excel.
Chi phí cố định hằng tháng (điện, lương, thuê xưởng...) nhập ở tab *Chi phí*.

## 4. Quy ước kỹ thuật quan trọng
- **Gốc phôi G54:** góc dưới-trái phôi; **Z0:** mặt trên phôi.
- **Gá mặt dưới:** lật phôi quanh trục X, chương trình riêng `..._BOTTOM.NC`.
- **Phôi lớn hơn biên chi tiết:** mặc định 5 mm mỗi cạnh. Cắt biên ngoài nằm ở lần gá cuối, có tab giữ.
- **Cắt thủng:** cần **tấm lót hy sinh** dưới phôi.
- **Comment trong G-code:** chỉ dùng chữ in hoa không dấu để máy Fanuc đọc được.
- **Thời gian và chế độ cắt:** chỉ là ước tính theo bảng vật liệu và dao. Hãy chỉnh lại sau vài đơn thực tế cho sát.
- **Bản vẽ sơ bộ:** chỉ là đề xuất tự động. **Kỹ sư phải kiểm tra trước khi duyệt**, đặc biệt các mục cảnh báo màu đỏ.

## 5. Giới hạn hiện tại (sẽ cải tiến sau)
- Gerber: lớp âm `%LPC%` được xử lý theo khung bao (pad bị xóa hẳn hoặc bị cắt một phía); hình khoét phức tạp hơn chỉ xấp xỉ. Rãnh phay trong file khoan được đổi thành chuỗi lỗ.
- ODB++: bỏ qua đối tượng cực âm (có cảnh báo); symbol tự định nghĩa lấy theo khung bao.
- Không có file Pick&Place: phần mềm đoán linh kiện từ cụm pad kem, độ tin cậy thấp, cần xác nhận nhiều.
- Ảnh bảng mạch: nút **Căn ảnh với Gerber / đo chiều cao...** ở tab Bảng mạch. Chấm ≥ 4 điểm (4 góc bảng, lỗ định vị) để chồng ảnh lên Gerber; ảnh **chụp nghiêng 30–60°** thì phần mềm vẽ khối linh kiện theo chiều cao và cho chấm đỉnh linh kiện để đo chiều cao (sai số khoảng 0,1–0,3 mm mỗi pixel chấm lệch). Ảnh chụp thẳng góc chỉ đối chiếu 2D. Phần mềm **chưa tự nhận diện linh kiện từ ảnh** — người dùng tự chấm.
- Chưa mô phỏng va chạm đồ kẹp. Kẹp phôi ngoài vùng chạy dao, Z an toàn 10 mm.
- Dùng chung nhiều máy: đặt dữ liệu ở thư mục chia sẻ trong mạng LAN (phù hợp khoảng 2–10 máy). Chưa có máy chủ CSDL riêng.

## 6. Cho người phát triển
- Mã nguồn: `smtjig/`
  - `gerber`, `library`: đọc dữ liệu bảng mạch, thư viện linh kiện
  - `design`: thiết kế jig
  - `cam`: lập trình CNC
  - `planning`: lập lịch
  - `purchasing`: mua hàng
  - `documents`: phiếu in
  - `reports`: thống kê
  - `ui`: giao diện
  - `workflow.py`: quy trình tổng
- Kiểm thử: `python -m pytest tests -q`
- Dữ liệu mẫu: `samples/demo_board.zip` (tạo lại bằng `python samples/make_sample.py`)

## An toàn dữ liệu (Cài đặt → Dữ liệu & sao lưu)
- **Sao lưu ngay** (Ctrl+B) / **Sao lưu ra file...**: tạo file .zip gồm cơ sở dữ liệu và toàn bộ file đính kèm (Gerber, PDF, DXF, chương trình CNC).
- **Tự sao lưu mỗi ngày**: bật sẵn. Phần mềm sao lưu khi mở và kiểm tra lại mỗi giờ; giữ 30 bản tự động gần nhất (bản thủ công không bị xóa). Nên chọn thư mục sao lưu ở ổ khác, USB hoặc thư mục đồng bộ Google Drive/OneDrive.
- **Khôi phục**: chọn file .zip (hoặc bấm đúp vào bản trong danh sách). Phần mềm tự sao lưu dữ liệu hiện tại trước khi ghi đè.
- **Nhật ký thao tác**: ghi tự động mọi lần tạo/sửa/xóa đơn hàng, báo giá (đơn giá, giá vốn, ngày hứa giao...), khách hàng, PO, thanh toán, giao hàng, chi phí — kèm người sửa và thời điểm. Nhập tên **Người đang dùng máy** để nhật ký ghi đúng người (khi đã bật đăng nhập, nhật ký ghi tên tài khoản). Trong cửa sổ đơn hàng có nút **Nhật ký sửa đổi**.
- **Kiểm tra khi khởi động**: phần mềm tự kiểm tra cơ sở dữ liệu; nếu hỏng sẽ giữ bản lỗi (corrupt_*.db), tự sửa hoặc lấy bản sao lưu gần nhất và báo cho bạn biết.
