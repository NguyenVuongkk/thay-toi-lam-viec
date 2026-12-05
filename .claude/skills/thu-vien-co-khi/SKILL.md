---
name: thu-vien-co-khi
description: Thư viện chi tiết cơ khí tiêu chuẩn của người dùng (ốc lục giác chìm, đai ốc, chốt, bạc...) đã nhận diện từ bản vẽ DXF. Dùng khi thiết kế jig SMT cần chọn bulong/đai ốc/chốt, tính lỗ lắp, lỗ khoét đầu ốc, bảng vật tư; hoặc khi người dùng gửi thêm file DXF thư viện để học.
---

# Thư viện chi tiết cơ khí (tự học từ DXF)

## Dữ liệu
- `catalog.json`: danh mục chi tiết đã nhận diện. Trường `trang_thai`:
  - `da_duyet`: người dùng đã xác nhận → dùng ưu tiên, script không ghi đè.
  - `khop_tieu_chuan`: đo từ bản vẽ, khớp ISO → dùng được.
  - `can_xac_nhan`: lệch tiêu chuẩn → hỏi người dùng trước khi dùng (xem `lech`).
- Ký hiệu kích thước: ốc `d` cỡ ren, `dk` Ø đầu, `k` cao đầu, `L` chiều dài thân, `s` lục giác chìm, `t` sâu lục giác, `ren` chiều dài ren. Đai ốc `s` cạnh lục giác, `e` đối góc, `m` dày, `d1` Ø lỗ (đường kính chân ren).

## Học file mới
```
python -I .claude/skills/thu-vien-co-khi/scripts/nhan_dien.py <file.dxf> .claude/skills/thu-vien-co-khi/catalog.json
```
Script phá block → gom hình theo vùng → gán vào nhãn chữ gần nhất (M4, M5...) → phân loại hình chiếu → so tiêu chuẩn. Muốn nhận diện chính xác, mỗi hàng chi tiết cần một nhãn chữ `Mx`. Loại chi tiết mới (chốt, bạc, kẹp nhanh) thì thêm hàm phân loại và bảng tiêu chuẩn vào script. Sau mỗi lần học, báo cho người dùng các mục `can_xac_nhan`.

## Quy tắc áp dụng khi thiết kế jig
- Lỗ lắp ốc (ISO 273, lắp trung bình): M4 Ø4.5, M5 Ø5.5, M6 Ø6.6, M8 Ø9, M10 Ø11.
- Lỗ khoét đầu ốc chìm: Ø = dk + 1 (M4 Ø8, M5 Ø9.5, M6 Ø11, M8 Ø14, M10 Ø17.5), sâu = k + 0.5.
- Lỗ ren trên nhôm: mũi khoan M4 Ø3.3, M5 Ø4.2, M6 Ø5.0, M8 Ø6.8, M10 Ø8.5; ren sâu ≥ 1.5d. Trên Durostone/FR4 không ta-rô trực tiếp, dùng bạc ren/insert hoặc đai ốc.
- Chọn L của ốc: chiều dày kẹp + chiều dài ăn ren (≥1.5d với nhôm, hoặc m của đai ốc + 2 bước ren).
- Ghi mã vật tư theo `ma` trong catalog (ví dụ `SHCS_M5x30`, `NUT_M6`).
