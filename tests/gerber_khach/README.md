# Bộ Gerber thật của khách — test hồi quy

Cấu trúc: `<loại_jig>/<tên_bộ>/` gồm file của khách (zip hoặc Gerber/Excellon/PnP/BOM rời) + `expect.json`.

Thêm bộ (mỗi loại jig ít nhất 1 bộ: smt_carrier, wave_pallet, reflow_carrier, print_support, router_fixture, assembly_jig):

```
python scripts/them_bo_gerber_test.py D:\Khach\ABC_rev2.zip wave_pallet abc_rev2
```

Script chạy thử toàn bộ luồng và ghi số đọc được (kích thước PCB, số linh kiện trên/dưới, số lỗ, số pad,
package cần hỏi kích thước) vào `expect.json`. **Kiểm tra lại các số đó cho đúng với bản mạch thật.**
Có thể sửa tay trong `expect.json`: `thickness` (chiều dày PCB), `dims` (`{"package": [dài, rộng, cao]}`).

Chạy test: `python -m pytest tests/test_gerber_khach.py -v`

**Bảo mật:** kho GitHub đang công khai → file trong thư mục này bị `.gitignore` chặn, không bị đẩy lên.
Nên để bộ test ở ổ riêng/ổ mạng và đặt biến môi trường `SMTJIG_GERBER_KHACH=\\may-chu\gerber_test`.
`SMTJIG_REQUIRE_REAL_GERBER=1`: test báo LỖI (thay vì bỏ qua) khi loại jig nào còn thiếu bộ.
