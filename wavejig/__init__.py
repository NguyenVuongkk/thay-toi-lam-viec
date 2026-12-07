"""Wave Pallet Designer — phần mềm riêng chỉ để THIẾT KẾ PALLET HÀN SÓNG.

Tách từ SMT Jig Manager: dùng chung lõi đọc Gerber (`smtjig.gerber`), thư viện linh kiện tự học
(`smtjig.library`), sinh jig + bản vẽ (`smtjig.design`) và G-code Fanuc (`smtjig.cam`), nhưng KHÔNG có
đơn hàng/báo giá/mua hàng/lịch máy. Dữ liệu riêng ở %APPDATA%\\WavePalletDesigner.
"""
APP_NAME = "Wave Pallet Designer"
__version__ = "1.0.0"
JIG_TYPE = "wave_pallet"
