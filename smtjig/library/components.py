"""Thư viện linh kiện tự học: kích thước thân (dài L theo X khi xoay 0°, rộng W, cao H).

Thứ tự tra cứu: mã linh kiện (MPN) đã học -> alias (tên gốc) -> package_key trong
component_lib -> ước lượng bằng luật tên package (estimate_dims).
Khi người dùng sửa kích thước -> `learn()` -> lần sau gặp lại tự áp dụng.
"""
from __future__ import annotations

import math
import re
from datetime import datetime
from typing import Optional

from smtjig.models import BoardData, Component

CONF_TENTATIVE = 0.4   # kích thước "tạm dùng, chưa chắc": nhớ giá trị nhưng vẫn hỏi lại
CONF_OK = 0.5          # dưới ngưỡng này coi là chưa tin cậy -> hỏi người dùng

# ---------------------------------------------------------------- bảng tra
CHIP_LW: dict[str, tuple[float, float]] = {
    "01005": (0.4, 0.2), "0201": (0.6, 0.3), "0402": (1.0, 0.5), "0603": (1.6, 0.8),
    "0805": (2.0, 1.25), "1008": (2.5, 2.0), "1206": (3.2, 1.6), "1210": (3.2, 2.5),
    "1806": (4.5, 1.6), "1812": (4.5, 3.2), "1825": (4.5, 6.4), "2010": (5.0, 2.5),
    "2220": (5.7, 5.0), "2225": (5.7, 6.4), "2512": (6.4, 3.2), "2920": (7.4, 5.1),
}
METRIC_TO_IMP: dict[str, str] = {
    "0402": "01005", "0603": "0201", "1005": "0402", "1608": "0603", "2012": "0805",
    "2520": "1008", "3216": "1206", "3225": "1210", "4516": "1806", "4532": "1812",
    "4564": "1825", "5025": "2010", "5750": "2220", "5764": "2225", "6332": "2512",
    "7451": "2920",
}
# chiều cao điển hình theo loại
CHIP_H: dict[str, dict[str, float]] = {
    "R": {"01005": 0.13, "0201": 0.26, "0402": 0.35, "0603": 0.45, "0805": 0.55,
          "1206": 0.6, "1210": 0.6, "2010": 0.6, "2512": 0.6},
    "C": {"01005": 0.2, "0201": 0.33, "0402": 0.55, "0603": 0.9, "0805": 1.35,
          "1206": 1.8, "1210": 2.7, "1812": 2.8, "2220": 2.8},
    "L": {"0201": 0.33, "0402": 0.55, "0603": 0.9, "0805": 1.2, "1008": 2.2, "1206": 1.4,
          "1210": 2.2, "1812": 3.0},
    "D": {"0402": 0.5, "0603": 0.8, "0805": 1.0, "1206": 1.1},
}

# (pattern, L, W, H, is_tht, conf, mô tả) — tên package đặc biệt
NAMED: list[tuple[str, float, float, float, bool, float, str]] = [
    (r"^SOT-?23-?[56]|^SOT-?2[56]\b|^SC-?74A?\b|^SOT-?457|^TSOT-?23-?[568]", 2.9, 2.9, 1.45, False, 0.8, "SOT-23-5/6"),
    (r"^TSOT-?23", 2.9, 2.9, 1.0, False, 0.8, "TSOT-23"),
    (r"^SOT-?23(-3)?\b|^SOT23\b|^TO-?236", 2.4, 2.9, 1.2, False, 0.85, "SOT-23"),
    (r"^SOT-?323|^SC-?70(-3)?\b", 2.1, 2.0, 1.0, False, 0.8, "SC-70/SOT-323"),
    (r"^SOT-?363|^SOT-?353|^SC-?70-[56]|^SC-?88", 2.1, 2.0, 1.0, False, 0.8, "SC-70-5/6"),
    (r"^SOT-?523|^SC-?89|^SOT-?416", 1.6, 1.6, 0.8, False, 0.8, "SOT-523"),
    (r"^SOT-?563|^SOT-?666", 1.6, 1.6, 0.6, False, 0.8, "SOT-563"),
    (r"^SOT-?223", 7.0, 6.5, 1.8, False, 0.85, "SOT-223"),
    (r"^SOT-?89", 4.3, 4.6, 1.6, False, 0.8, "SOT-89"),
    (r"^SOD-?123F", 3.7, 1.6, 1.1, False, 0.85, "SOD-123F"),
    (r"^SOD-?123", 3.7, 1.6, 1.35, False, 0.85, "SOD-123"),
    (r"^SOD-?323", 2.5, 1.3, 1.0, False, 0.85, "SOD-323"),
    (r"^SOD-?523", 1.6, 0.8, 0.7, False, 0.85, "SOD-523"),
    (r"^SOD-?923", 1.0, 0.6, 0.4, False, 0.8, "SOD-923"),
    (r"^SOD-?80|MINIMELF|^LL-?34", 3.6, 1.6, 1.6, False, 0.8, "MiniMELF"),
    (r"^MELF|^LL-?41|^DO-?213AB", 5.8, 2.5, 2.5, False, 0.8, "MELF"),
    (r"^D_SMA\b|^SMA\b|^DO-?214AC|^D_SMA_|^SMA_", 5.2, 2.6, 2.3, False, 0.85, "SMA"),
    (r"^D_SMB\b|^SMB\b|^DO-?214AA|^D_SMB_|^SMB_", 5.4, 3.6, 2.3, False, 0.85, "SMB"),
    (r"^D_SMC\b|^SMC\b|^DO-?214AB|^D_SMC_|^SMC_", 7.9, 5.9, 2.3, False, 0.85, "SMC"),
    (r"^D_SMAF|^SMAF", 4.6, 2.6, 1.1, False, 0.8, "SMAF"),
    (r"^POWERDI-?123", 3.7, 1.8, 1.0, False, 0.8, "PowerDI-123"),
    (r"^TO-?252|DPAK$|^DPAK", 10.0, 6.6, 2.4, False, 0.8, "TO-252 DPAK"),
    (r"^TO-?263|D2PAK", 15.3, 10.2, 4.6, False, 0.8, "TO-263 D2PAK"),
    (r"^TO-?220.*HORIZONTAL", 10.4, 16.0, 4.6, True, 0.65, "TO-220 nằm"),
    (r"^TO-?220", 10.4, 4.6, 20.0, True, 0.65, "TO-220 đứng"),
    (r"^TO-?247", 16.0, 5.0, 21.0, True, 0.6, "TO-247 đứng"),
    (r"^TO-?92", 5.2, 4.2, 7.0, True, 0.6, "TO-92"),
    (r"^TO-?277", 6.5, 4.6, 1.1, False, 0.75, "TO-277"),
    (r"^(POWERPAK|PQFN|DFN)[-_]?(SO-?8|5X6)|^LFPAK56|^SO-?8FL|^TDSON-?8", 5.0, 6.0, 1.1, False, 0.75, "PowerPAK SO-8"),
    (r"^HC-?49.*SMD|^HC-?49-?SD|HC49SMD", 11.4, 4.7, 4.3, False, 0.75, "HC-49 SMD"),
    (r"^HC-?49.*(US|4H|S\b|LOW)|^CRYSTAL_HC49-4H", 11.0, 4.65, 3.6, True, 0.7, "HC-49/S"),
    (r"HC-?49", 11.0, 4.65, 13.5, True, 0.7, "HC-49/U"),
    (r"^USB_C|USB-?C|TYPE-?C", 8.94, 7.3, 3.26, False, 0.6, "USB-C"),
    (r"^USB_MICRO|MICRO-?USB|USB_MICRO-B", 7.5, 5.0, 2.7, False, 0.6, "Micro USB"),
    (r"^USB_A|USB-?A", 14.0, 13.1, 7.0, True, 0.5, "USB-A"),
    (r"^RJ-?45", 16.0, 21.5, 13.5, True, 0.55, "RJ45"),
    (r"^BARREL|DC[-_]?JACK", 9.0, 14.4, 11.0, True, 0.5, "Jack DC"),
    (r"RELAY.*SRD|^SRD-|SONGLE", 19.0, 15.6, 15.5, True, 0.6, "Relay SRD"),
    (r"RELAY.*HF46|HF46F", 18.2, 5.0, 10.2, True, 0.55, "Relay HF46F"),
    (r"RELAY|^RLY", 20.0, 15.0, 15.0, True, 0.35, "Relay (ước lượng)"),
    (r"BUZZER_12X9\.5|BUZZER", 12.0, 12.0, 9.5, True, 0.45, "Buzzer"),
    (r"^MOUNTINGHOLE|^MOUNTING_HOLE|^HOLE_", 3.2, 3.2, 0.0, False, 0.9, "Lỗ bắt vít"),
    (r"^FIDUCIAL", 1.0, 1.0, 0.0, False, 0.9, "Fiducial"),
    (r"^TESTPOINT|^TP_|^TEST_POINT", 1.0, 1.0, 0.0, False, 0.8, "Test point"),
]

QFN_DEFAULT = {8: 2.0, 10: 3.0, 12: 3.0, 16: 3.0, 20: 4.0, 24: 4.0, 28: 5.0, 32: 5.0,
               36: 6.0, 40: 6.0, 44: 7.0, 48: 7.0, 56: 8.0, 64: 9.0, 68: 10.0, 72: 10.0}
QFP_DEFAULT = {32: 7.0, 44: 10.0, 48: 7.0, 52: 10.0, 64: 10.0, 80: 12.0, 100: 14.0,
               128: 14.0, 144: 20.0, 176: 24.0, 208: 28.0}

_SUFFIX_RE = re.compile(
    r"(_HANDSOLDER\w*|_HANDSOLDERING|_PAD[\d.]+X[\d.]+MM\w*|_THERMALVIAS\w*|_NOSILK\w*|"
    r"_LARGEPADS?|_WAVE|_REFLOW|_IPC\w*|_KICAD\w*|_CASTELLATED\w*|_TOPVIEW)")


# ---------------------------------------------------------------- chuẩn hóa tên
def _base(name: str) -> str:
    s = (name or "").strip().upper()
    if ":" in s:
        s = s.rsplit(":", 1)[1]
    s = re.sub(r"\s+", "_", s)
    return s


def _chip_code(s: str) -> Optional[tuple[str, str]]:
    """Nhận mã chip -> (loại R/C/L/D/'', mã imperial)."""
    m = re.match(r"^(R|RES|C|CAP|L|IND|D|LED|FB|F|FUSE|CP|DIODE)?[_-]?(\d{4,5})(?:[_-](\d{4})METRIC)?"
                 r"(?:[_-].*)?$", s)
    if m:
        code = m.group(2)
        if m.group(3) and m.group(3) in METRIC_TO_IMP:
            code = METRIC_TO_IMP[m.group(3)]
        if code in CHIP_LW:
            return _kind(m.group(1) or ""), code
    m = re.match(r"^(R|RES|C|CAP|L|IND|D|LED|FB)?[_-]?(\d{4})METRIC$", s)
    if m and m.group(2) in METRIC_TO_IMP:
        return _kind(m.group(1) or ""), METRIC_TO_IMP[m.group(2)]
    return None


def _kind(prefix: str) -> str:
    p = prefix.upper()
    if p in ("R", "RES"):
        return "R"
    if p in ("C", "CAP", "CP"):
        return "C"
    if p in ("L", "IND", "FB"):
        return "L"
    if p in ("D", "LED", "DIODE"):
        return "D"
    return ""


def normalize_package(name: str) -> str:
    """Chuẩn hóa tên package/footprint làm khóa thư viện.

    'Resistor_SMD:R_0603_1608Metric' -> '0603'; 'SOT23-3' -> 'SOT-23';
    'Package_SO:SOIC-8_3.9x4.9mm_P1.27mm' -> 'SOIC-8';
    'QFN-32-1EP_5x5mm_P0.5mm_EP3.45x3.45mm' -> 'QFN-32_5X5MM'.
    """
    s = _base(name)
    if not s:
        return ""
    s = _SUFFIX_RE.sub("", s)
    cc = _chip_code(s)
    if cc:
        return cc[1]
    s = _DPFX.sub("", s)
    # SOT-23 các biến thể
    m = re.match(r"^SOT-?23(?:-?(\d))?$", s)
    if m:
        n = m.group(1)
        return "SOT-23" if n in (None, "3") else f"SOT-23-{n}"
    m = re.match(r"^SOT-?(223|89|323|363|353|523|563)(?:-?(\d))?(?:_.*)?$", s)
    if m:
        return f"SOT-{m.group(1)}" + (f"-{m.group(2)}" if m.group(2) and m.group(1) in ("223",) and m.group(2) != "3" else "")
    m = re.match(r"^SOD-?(\d{2,3}F?)(?:_.*)?$", s)
    if m:
        return f"SOD-{m.group(1)}"
    m = re.match(r"^D_(SMA|SMB|SMC)(?:_.*)?$", s)
    if m:
        return m.group(1)
    # họ IC 2 hàng chân
    m = re.match(r"^(SOIC|SO|SOP|TSSOP|SSOP|MSOP|VSSOP|QSOP|HTSSOP)-?(\d+)W?(?:-\d+EP)?"
                 r"(?:_([\d.]+)X([\d.]+)MM)?(?:_P[\d.]+MM)?(?:_.*)?$", s)
    if m:
        fam = {"SO": "SOIC", "SOP": "SOIC"}.get(m.group(1), m.group(1))
        n = m.group(2)
        w = m.group(3)
        std = {"SOIC": "3.9", "TSSOP": "4.4", "MSOP": "3", "VSSOP": "3", "SSOP": "5.3", "QSOP": "3.9",
               "HTSSOP": "4.4"}
        if w is None or w.rstrip("0").rstrip(".") == std.get(fam, "").rstrip("0").rstrip("."):
            return f"{fam}-{n}"
        return f"{fam}-{n}_{m.group(3)}X{m.group(4)}MM"
    # QFN/DFN/QFP/BGA có kích thước
    m = re.match(r"^(QFN|DFN|VQFN|WQFN|UQFN|TQFN|WSON|SON|VSON|USON|LQFP|TQFP|QFP|PQFP|VQFP|"
                 r"LFBGA|TFBGA|FBGA|BGA|UFBGA|WLCSP|LGA)-?(\d+)(?![\dPC])(?:-\d+EP)?"
                 r"(?:_([\d.]+)X([\d.]+)MM)?.*$", s)
    if m:
        out = f"{m.group(1)}-{m.group(2)}"
        if m.group(3):
            out += f"_{_fmt(float(m.group(3)))}X{_fmt(float(m.group(4)))}MM"
        return out
    return s


def _fmt(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".")


# ---------------------------------------------------------------- ước lượng
def _dual_row(fam: str, n: int, s: str) -> tuple[float, float, float, float]:
    """IC 2 hàng chân (chân ra theo trục X): trả L (bề ngang kể cả chân), W, H, conf."""
    pitch = {"SOIC": 1.27, "TSSOP": 0.65, "HTSSOP": 0.65, "SSOP": 0.65, "MSOP": 0.65,
             "VSSOP": 0.5, "QSOP": 0.635, "TSOP": 0.5}.get(fam, 1.27)
    body = {"SOIC": 3.9, "TSSOP": 4.4, "HTSSOP": 4.4, "SSOP": 5.3, "MSOP": 3.0, "VSSOP": 3.0,
            "QSOP": 3.9, "TSOP": 10.0}.get(fam, 3.9)
    span_add = {"SOIC": 2.1, "TSSOP": 2.0, "HTSSOP": 2.0, "SSOP": 2.5, "MSOP": 1.9, "VSSOP": 1.9,
                "QSOP": 2.1, "TSOP": 2.0}.get(fam, 2.1)
    h = {"SOIC": 1.75, "TSSOP": 1.2, "HTSSOP": 1.2, "SSOP": 2.0, "MSOP": 1.1, "VSSOP": 1.0,
         "QSOP": 1.75, "TSOP": 1.2}.get(fam, 1.75)
    mp = re.search(r"_P([\d.]+)MM", s)
    if mp:
        pitch = float(mp.group(1))
    conf = 0.75
    md = re.search(r"_([\d.]+)X([\d.]+)MM", s)
    if md:
        body = float(md.group(1))
        length = float(md.group(2))
        conf = 0.85
    else:
        length = (math.ceil(n / 2) - 1) * pitch + 1.0
    if fam == "MSOP" and not md:
        length = 3.0
    return round(body + span_add, 2), round(length, 2), h, conf


def estimate_dims(package: str, kind: str = "") -> Optional[tuple[float, float, float, bool, float]]:
    """Ước lượng (L, W, H, is_tht, confidence) từ tên package. None nếu không đoán được.

    `kind`: gợi ý loại linh kiện từ tiền tố designator (R/C/L/D) cho chip trần như '0603'.
    """
    s = _SUFFIX_RE.sub("", _base(package))
    if not s:
        return None
    try:
        return _estimate(s, kind.upper()[:1] if kind else "")
    except Exception:  # noqa: BLE001
        return None


_DPFX = re.compile(r"^D_(?=SOD|SMA|SMB|SMC|MELF|MINIMELF|SOT|TO-|POWERDI|DO-)")


def _estimate(s: str, kind: str):
    s = _DPFX.sub("", s)
    # --- ước lượng từ bbox pad (linh kiện giả) ---
    m = re.match(r"^AUTO_THT_([\d.]+)X([\d.]+)", s)
    if m:
        L, W = float(m.group(1)), float(m.group(2))
        return L, W, _h_from_area(L * W) * 3, True, 0.2
    m = re.match(r"^AUTO_([\d.]+)X([\d.]+)", s)
    if m:
        L, W = float(m.group(1)), float(m.group(2))
        return L, W, _h_from_area(L * W), False, 0.2

    # --- IPC-7351 ---
    m = re.match(r"^(RES|CAP|IND|LED|DIO|FUS|OSC|XTAL)C(\d{2})(\d{2})X(\d{2,3})", s)
    if m:
        return int(m.group(2)) / 10, int(m.group(3)) / 10, int(m.group(4)) / 100, False, 0.9
    m = re.match(r"^(CAP|RES|IND|DIO|LED)(?:MP|M|MS|SN|MPA)?(\d{2})(\d{2})X(\d{2,3})", s)
    if m:
        return int(m.group(2)) / 10, int(m.group(3)) / 10, int(m.group(4)) / 100, False, 0.85
    m = re.match(r"^CAPAE(\d{3,4})X(\d{3,4})", s)            # tụ hóa SMD IPC
    if m:
        d = int(m.group(1)) / 100
        return d, d, int(m.group(2)) / 100, False, 0.85
    m = re.match(r"^(SOIC|SOP|SSOP|TSSOP|SOT|SON|TSOP|MSOP)(\d+)P(\d{3,4})X(\d{2,3})-(\d+)", s)
    if m:
        fam, pitch, span, h, n = m.group(1), int(m.group(2)) / 100, int(m.group(3)) / 100, \
            int(m.group(4)) / 100, int(m.group(5))
        rows = 2
        length = (math.ceil(n / rows) - 1) * pitch + 1.0
        if fam == "SOT":
            length = max(length, 2.9 if span >= 2.3 else 2.0)
        return span, round(length, 2), h, False, 0.85
    m = re.match(r"^(QFN|SON|DFN|QFP|LQFP|TQFP|PQFP|SOJ|PLCC)(\d+)P(\d{3,4})X(\d{3,4})X(\d{2,3})", s)
    if m:
        return int(m.group(3)) / 100, int(m.group(4)) / 100, int(m.group(5)) / 100, False, 0.85
    m = re.match(r"^BGA\d+C?\d*P\d+X\d+_(\d{3,4})X(\d{3,4})X(\d{2,3})", s)
    if m:
        return int(m.group(1)) / 100, int(m.group(2)) / 100, int(m.group(3)) / 100, False, 0.85
    m = re.match(r"^(SOD|SODFL|DIOM|DIOMELF|DIOSMA)(\d{2})(\d{2})X(\d{2,3})", s)
    if m:
        return int(m.group(2)) / 10, int(m.group(3)) / 10, int(m.group(4)) / 100, False, 0.85

    # --- chip R/C/L ---
    cc = _chip_code(s)
    if cc:
        k, code = cc
        k = k or kind
        L, W = CHIP_LW[code]
        if k in CHIP_H and code in CHIP_H[k]:
            return L, W, CHIP_H[k][code], False, 0.85
        # không rõ loại: lấy chiều cao lớn nhất (an toàn khi khoét hốc jig)
        hs = [CHIP_H[t][code] for t in CHIP_H if code in CHIP_H[t]]
        H = max(hs) if hs else round(W * 1.0, 2)
        return L, W, H, False, 0.7 if hs else 0.6

    # --- tụ tantalum ---
    m = re.search(r"EIA-(\d{2})(\d{2})-(\d{2})", s)
    if m:
        return int(m.group(1)) / 10, int(m.group(2)) / 10, int(m.group(3)) / 10, False, 0.85
    m = re.search(r"TANTALUM.*CASE[-_]?([A-EVXRT])\b|^CASE[-_]?([A-EV])\b", s)
    if m:
        c = m.group(1) or m.group(2)
        t = {"A": (3.2, 1.6, 1.8), "B": (3.5, 2.8, 2.1), "C": (6.0, 3.2, 2.8), "D": (7.3, 4.3, 3.1),
             "E": (7.3, 4.3, 4.3), "V": (7.3, 6.1, 3.8), "R": (2.0, 1.25, 1.2), "T": (3.5, 2.8, 1.2),
             "X": (7.3, 4.3, 4.3)}.get(c)
        if t:
            return t[0], t[1], t[2], False, 0.8

    # --- tụ hóa ---
    m = re.search(r"(?:CP|C)_?ELEC_([\d.]+)X([\d.]+)", s) or re.search(r"^ELEC_([\d.]+)X([\d.]+)", s)
    if m:
        d, h = float(m.group(1)), float(m.group(2))
        return round(d + 0.3, 2), round(d + 0.3, 2), h, False, 0.85
    m = re.search(r"(?:CP|C)_RADIAL(?:_TANTAL)?_D([\d.]+)MM(?:.*?_H([\d.]+)MM)?", s)
    if m:
        d = float(m.group(1))
        if m.group(2):
            return d, d, float(m.group(2)), True, 0.85
        return d, d, _radial_h(d), True, 0.6
    m = re.search(r"C_DISC_D([\d.]+)MM_W([\d.]+)MM", s)
    if m:
        d, w = float(m.group(1)), float(m.group(2))
        return d, w, round(d + 1.5, 1), True, 0.65
    m = re.search(r"C_RECT_L([\d.]+)MM_W([\d.]+)MM", s)
    if m:
        L, W = float(m.group(1)), float(m.group(2))
        return L, W, round(max(W * 2.5, 6.0), 1), True, 0.5
    m = re.search(r"(?:C|CP|R|L|D)_AXIAL.*?_L([\d.]+)MM_D([\d.]+)MM", s)
    if m:
        L, d = float(m.group(1)), float(m.group(2))
        vert = "VERTICAL" in s
        if vert:
            return d, d, L + 1.0, True, 0.6
        return L, d, d, True, 0.7
    m = re.search(r"R_AXIAL_DIN0(\d)(\d)(\d)", s)
    if m:
        L = {"204": 3.6, "207": 6.3, "309": 9.0, "411": 9.9, "414": 11.9, "516": 15.5,
             "614": 14.3, "617": 17.0, "922": 20.0}.get(m.group(1) + m.group(2) + m.group(3), 6.3)
        d = {"204": 1.6, "207": 2.5, "309": 3.2, "411": 3.6, "414": 4.0, "516": 5.0,
             "614": 5.7, "617": 6.0, "922": 9.0}.get(m.group(1) + m.group(2) + m.group(3), 2.5)
        return L, d, d, True, 0.7

    # --- header / socket / connector có bước chân ---
    m = re.search(r"(PINHEADER|PIN_HEADER|PINSOCKET|PIN_SOCKET|HEADER|HDR|IDC-HEADER|BOX_HEADER|"
                  r"CONN|JST_[A-Z]+|TERMINALBLOCK|MOLEX_[A-Z]+)[\w-]*?_?(\d+)X(\d+)(?:_P([\d.]+)MM)?", s)
    if m:
        rows, cols = int(m.group(2)), int(m.group(3))
        p = float(m.group(4)) if m.group(4) else 2.54
        fam = m.group(1)
        horiz = "HORIZONTAL" in s
        smd = "SMD" in s
        H = {2.54: 8.5, 2.5: 7.0, 2.0: 6.1, 1.27: 4.4, 1.25: 4.0, 1.0: 3.5}.get(p, round(p * 3.3, 1))
        conf = 0.7
        if "SOCKET" in fam:
            H = {2.54: 8.5, 2.0: 6.4, 1.27: 4.4}.get(p, H)
        if fam.startswith("JST_XH"):
            H, conf = 7.0, 0.65
        elif fam.startswith("JST_PH"):
            H, conf = 6.0, 0.65
        elif fam.startswith("TERMINALBLOCK"):
            H, conf = 10.0, 0.5
        elif fam.startswith(("CONN", "MOLEX", "JST")):
            conf = 0.45
        L = rows * p
        W = cols * p
        if fam.startswith(("JST_XH",)):
            L, W = 5.75, (cols - 1) * p + 4.9
        if fam.startswith("BOX_HEADER") or fam.startswith("IDC"):
            L, W, H = rows * p + 6.3, (cols / 1) * p + 10.0, 9.0
        if fam.startswith("TERMINALBLOCK"):
            L, W = 8.0, cols * p + 1.0
        if horiz:
            L, H = L + 6.0, 2.5 + (rows - 1) * p
        return round(L, 2), round(W, 2), H, not smd, conf
    m = re.search(r"PINHEADER|PIN_HEADER|HEADER|HDR", s)
    if m:
        mn = re.search(r"(\d+)", s)
        if mn:
            n = int(mn.group(1))
            if 1 <= n <= 80:
                return 2.54, round(n * 2.54, 2), 8.5, True, 0.45

    # --- DIP ---
    m = re.match(r"^(?:DIP|PDIP|DIL)-?(\d+)(?:_W([\d.]+)MM)?", s)
    if m:
        n = int(m.group(1))
        w = float(m.group(2)) if m.group(2) else (7.62 if n <= 24 else 15.24)
        return round(w + 0.3, 2), round((n / 2 - 1) * 2.54 + 1.7, 2), 5.0, True, 0.75

    # --- IC 2 hàng chân ---
    m = re.match(r"^(SOIC|SO|SOP|TSSOP|HTSSOP|SSOP|MSOP|VSSOP|QSOP|TSOP)-?(\d+)", s)
    if m:
        fam = {"SO": "SOIC", "SOP": "SOIC"}.get(m.group(1), m.group(1))
        L, W, H, conf = _dual_row(fam, int(m.group(2)), s)
        return L, W, H, False, conf

    # --- QFN/DFN ---
    m = re.match(r"^(QFN|VQFN|WQFN|UQFN|TQFN|DFN|WSON|SON|VSON|USON|UDFN|TDFN)-?(\d+)", s)
    if m:
        fam, n = m.group(1), int(m.group(2))
        md = re.search(r"_([\d.]+)X([\d.]+)MM", s)
        H = {"WQFN": 0.8, "UQFN": 0.6, "UDFN": 0.6, "USON": 0.6, "WSON": 0.8, "TDFN": 0.8,
             "DFN": 0.9, "SON": 0.9, "VSON": 1.0}.get(fam, 1.0)
        mh = re.search(r"_H([\d.]+)MM|X([\d.]+)MM_H|_([\d.]+)MMH", s)
        if md:
            return float(md.group(1)), float(md.group(2)), H, False, 0.85
        if fam in ("DFN", "SON", "WSON", "VSON", "USON", "UDFN", "TDFN"):
            return 3.0, 3.0, H, False, 0.45
        size = QFN_DEFAULT.get(n)
        if size:
            return size, size, H, False, 0.5
        return None

    # --- QFP ---
    m = re.match(r"^(LQFP|TQFP|QFP|PQFP|VQFP|MQFP|HTQFP)-?(\d+)", s)
    if m:
        fam, n = m.group(1), int(m.group(2))
        H = {"LQFP": 1.6, "TQFP": 1.2, "VQFP": 1.0, "HTQFP": 1.2}.get(fam, 3.0)
        md = re.search(r"_([\d.]+)X([\d.]+)MM", s)
        if md:
            return float(md.group(1)) + 2.0, float(md.group(2)) + 2.0, H, False, 0.85
        size = QFP_DEFAULT.get(n)
        if size:
            return size + 2.0, size + 2.0, H, False, 0.5
        return None

    # --- BGA / LGA / CSP ---
    m = re.match(r"^(BGA|LFBGA|TFBGA|FBGA|UFBGA|VFBGA|WLCSP|LGA|CSP)-?(\d+)", s)
    if m:
        md = re.search(r"_([\d.]+)X([\d.]+)MM", s)
        H = {"LFBGA": 1.7, "TFBGA": 1.2, "UFBGA": 0.6, "VFBGA": 1.0, "WLCSP": 0.6, "LGA": 1.0,
             "CSP": 0.8}.get(m.group(1), 1.8)
        mh = re.search(r"_([\d.]+)X([\d.]+)X([\d.]+)MM", s)
        if mh:
            return float(mh.group(1)), float(mh.group(2)), float(mh.group(3)), False, 0.85
        if md:
            return float(md.group(1)), float(md.group(2)), H, False, 0.7
        return None

    # --- thạch anh SMD ---
    m = re.search(r"(?:CRYSTAL|XTAL|OSC|OSCILLATOR|RESONATOR)_SMD_(?:[A-Z]+[-_])?(\d{2})(\d{2})", s)
    if m:
        L, W = int(m.group(1)) / 10, int(m.group(2)) / 10
        H = 0.8 if L <= 3.2 else 1.3
        if "OSC" in s:
            H += 0.3
        return L, W, H, False, 0.8

    # --- LED ---
    m = re.match(r"^LED_D([\d.]+)MM", s)
    if m:
        d = float(m.group(1))
        H = {3.0: 5.3, 5.0: 8.6, 8.0: 12.0, 10.0: 14.0}.get(d, round(d * 1.7, 1))
        return round(d + 0.8, 2), round(d + 0.8, 2), H, True, 0.75
    m = re.match(r"^LED_(5050|3528|2835|5730|3030|3535|2020|1206|0805|0603)", s)
    if m:
        t = {"5050": (5.0, 5.0, 1.6), "3528": (3.5, 2.8, 1.9), "2835": (2.8, 3.5, 0.8),
             "5730": (5.7, 3.0, 0.8), "3030": (3.0, 3.0, 0.65), "3535": (3.5, 3.5, 2.0),
             "2020": (2.0, 2.0, 0.7)}.get(m.group(1))
        if t:
            return t[0], t[1], t[2], False, 0.75

    # --- công tắc ---
    m = re.search(r"SW_PUSH_([\d.]+)MM(?:_H([\d.]+)MM)?", s)
    if m:
        a = float(m.group(1))
        return a, a, float(m.group(2)) if m.group(2) else 5.0, "SMD" not in s, 0.65 if m.group(2) else 0.5
    m = re.search(r"(TL3342|PTS526)", s)
    if m:
        return 5.2, 5.2, 1.5, False, 0.7
    m = re.search(r"(PTS645|TS-?1187|TACT)", s)
    if m:
        return 6.0, 6.0, 5.0, "SMD" not in s, 0.5
    m = re.search(r"SW_DIP_SPSTX(\d+)", s)
    if m:
        n = int(m.group(1))
        smd = "SMD" in s
        return (9.9 if not smd else 7.6), round(n * 2.54 + 0.6, 2), (4.0 if not smd else 2.5), not smd, 0.65
    m = re.search(r"SW_SPDT|SLIDE", s)
    if m:
        return 8.6, 3.6, 3.5, "SMD" not in s, 0.4

    # --- cuộn cảm / linh kiện có ghi AxBxC ---
    m = re.search(r"([\d.]+)X([\d.]+)(?:MM)?(?:_H|X)([\d.]+)(?:MM)?", s)
    if m:
        try:
            L, W, H = float(m.group(1)), float(m.group(2)), float(m.group(3))
            if 0.2 <= L <= 120 and 0.2 <= W <= 120 and 0 < H <= 80:
                tht = any(k in s for k in ("THT", "RADIAL", "VERTICAL", "_P"))
                return L, W, H, tht and "SMD" not in s, 0.6
        except ValueError:
            pass
    m = re.search(r"BOURNS_SRR(\d{2})(\d{2})", s)
    if m:
        a = int(m.group(1)) / 10 if int(m.group(1)) < 30 else int(m.group(1)) / 10
        return a, a, int(m.group(2)) / 10, False, 0.7
    m = re.search(r"CD(\d{2})|CDRH(\d)D(\d{2})", s)
    if m and s.startswith(("L_", "IND", "CD")):
        if m.group(2):
            a = float(m.group(2)) + 0.3
            return a, a, int(m.group(3)) / 10, False, 0.6

    for pat, L, W, H, tht, conf, _desc in NAMED:
        if re.search(pat, s):
            return L, W, H, tht, conf

    # tên chỉ có 2 kích thước AxB
    m = re.search(r"(?<![\d.])([\d.]+)X([\d.]+)MM", s)
    if m:
        try:
            L, W = float(m.group(1)), float(m.group(2))
            if 0.2 <= L <= 120 and 0.2 <= W <= 120:
                return L, W, _h_from_area(L * W), False, 0.35
        except ValueError:
            pass
    return None


def _radial_h(d: float) -> float:
    for lim, h in ((4.0, 7.0), (5.0, 11.0), (6.3, 11.0), (8.0, 12.0), (10.0, 16.0),
                   (12.5, 20.0), (16.0, 25.0), (18.0, 35.0)):
        if d <= lim + 0.05:
            return h
    return 40.0


def _h_from_area(area: float) -> float:
    """Chiều cao mặc định theo diện tích khung bao (khi chỉ biết pad)."""
    if area < 1.0:
        return 0.5
    if area < 4.0:
        return 1.0
    if area < 25.0:
        return 1.8
    if area < 100.0:
        return 3.0
    return 5.0


def estimate_from_pads(length: float, width: float) -> tuple[float, float, float, bool, float]:
    """Ước lượng thô từ khung bao cụm pad: confidence thấp (0.2)."""
    return round(length, 2), round(width, 2), _h_from_area(length * width), False, 0.2


def ref_kind(ref: str) -> str:
    """Gợi ý loại linh kiện từ designator: R12 -> 'R', C3 -> 'C', L1/FB1 -> 'L', D/LED -> 'D'."""
    m = re.match(r"^([A-Za-z]+)", ref or "")
    if not m:
        return ""
    p = m.group(1).upper()
    if p in ("R", "RN", "RA"):
        return "R"
    if p in ("C", "CE", "EC", "TC"):
        return "C"
    if p in ("L", "FB"):
        return "L"
    if p in ("D", "LED", "ZD"):
        return "D"
    return ""


# ---------------------------------------------------------------- dữ liệu nạp sẵn
BUILTIN: list[tuple[str, float, float, float, bool, str]] = [
    ("01005", 0.4, 0.2, 0.2, False, "Chip 01005"),
    ("0201", 0.6, 0.3, 0.33, False, "Chip 0201"),
    ("0402", 1.0, 0.5, 0.55, False, "Chip 0402 (cao theo tụ)"),
    ("0603", 1.6, 0.8, 0.9, False, "Chip 0603 (cao theo tụ)"),
    ("0805", 2.0, 1.25, 1.35, False, "Chip 0805 (cao theo tụ)"),
    ("1008", 2.5, 2.0, 2.2, False, "Chip 1008"),
    ("1206", 3.2, 1.6, 1.8, False, "Chip 1206 (cao theo tụ)"),
    ("1210", 3.2, 2.5, 2.7, False, "Chip 1210"),
    ("1812", 4.5, 3.2, 2.8, False, "Chip 1812"),
    ("2010", 5.0, 2.5, 0.6, False, "Điện trở 2010"),
    ("2512", 6.4, 3.2, 0.6, False, "Điện trở 2512"),
    ("SOT-23", 2.4, 2.9, 1.2, False, "SOT-23"),
    ("SOT-23-5", 2.9, 2.9, 1.45, False, "SOT-23-5"),
    ("SOT-23-6", 2.9, 2.9, 1.45, False, "SOT-23-6"),
    ("SOT-323", 2.1, 2.0, 1.0, False, "SC-70"),
    ("SOT-363", 2.1, 2.0, 1.0, False, "SC-70-6"),
    ("SOT-523", 1.6, 1.6, 0.8, False, "SOT-523"),
    ("SOT-223", 7.0, 6.5, 1.8, False, "SOT-223"),
    ("SOT-89", 4.3, 4.6, 1.6, False, "SOT-89"),
    ("SOD-123", 3.7, 1.6, 1.35, False, "SOD-123"),
    ("SOD-123F", 3.7, 1.6, 1.1, False, "SOD-123F"),
    ("SOD-323", 2.5, 1.3, 1.0, False, "SOD-323"),
    ("SOD-523", 1.6, 0.8, 0.7, False, "SOD-523"),
    ("SMA", 5.2, 2.6, 2.3, False, "DO-214AC"),
    ("SMB", 5.4, 3.6, 2.3, False, "DO-214AA"),
    ("SMC", 7.9, 5.9, 2.3, False, "DO-214AB"),
    ("SOIC-8", 6.0, 4.9, 1.75, False, "SOIC-8 3.9mm"),
    ("SOIC-14", 6.0, 8.65, 1.75, False, "SOIC-14 3.9mm"),
    ("SOIC-16", 6.0, 9.9, 1.75, False, "SOIC-16 3.9mm"),
    ("SOIC-16_7.5X10.3MM", 10.3, 10.3, 2.65, False, "SOIC-16W"),
    ("TSSOP-8", 6.4, 3.0, 1.2, False, "TSSOP-8"),
    ("TSSOP-14", 6.4, 5.0, 1.2, False, "TSSOP-14"),
    ("TSSOP-16", 6.4, 5.0, 1.2, False, "TSSOP-16"),
    ("TSSOP-20", 6.4, 6.5, 1.2, False, "TSSOP-20"),
    ("MSOP-8", 4.9, 3.0, 1.1, False, "MSOP-8"),
    ("MSOP-10", 4.9, 3.0, 1.1, False, "MSOP-10"),
    ("SSOP-20", 7.8, 7.2, 2.0, False, "SSOP-20"),
    ("QFN-16_3X3MM", 3.0, 3.0, 1.0, False, "QFN-16 3x3"),
    ("QFN-20_4X4MM", 4.0, 4.0, 1.0, False, "QFN-20 4x4"),
    ("QFN-24_4X4MM", 4.0, 4.0, 1.0, False, "QFN-24 4x4"),
    ("QFN-32_5X5MM", 5.0, 5.0, 1.0, False, "QFN-32 5x5"),
    ("QFN-48_7X7MM", 7.0, 7.0, 1.0, False, "QFN-48 7x7"),
    ("LQFP-32_7X7MM", 9.0, 9.0, 1.6, False, "LQFP-32"),
    ("LQFP-48_7X7MM", 9.0, 9.0, 1.6, False, "LQFP-48"),
    ("LQFP-64_10X10MM", 12.0, 12.0, 1.6, False, "LQFP-64"),
    ("LQFP-100_14X14MM", 16.0, 16.0, 1.6, False, "LQFP-100"),
    ("TQFP-44_10X10MM", 12.0, 12.0, 1.2, False, "TQFP-44"),
    ("TO-252-2", 10.0, 6.6, 2.4, False, "DPAK"),
    ("TO-263-2", 15.3, 10.2, 4.6, False, "D2PAK"),
    ("TO-220-3_VERTICAL", 10.4, 4.6, 20.0, True, "TO-220 đứng"),
    ("TO-92", 5.2, 4.2, 7.0, True, "TO-92"),
    ("CP_ELEC_4X5.4", 4.3, 4.3, 5.4, False, "Tụ hóa SMD 4x5.4"),
    ("CP_ELEC_5X5.4", 5.3, 5.3, 5.4, False, "Tụ hóa SMD 5x5.4"),
    ("CP_ELEC_6.3X5.4", 6.6, 6.6, 5.4, False, "Tụ hóa SMD 6.3x5.4"),
    ("CP_ELEC_6.3X7.7", 6.6, 6.6, 7.7, False, "Tụ hóa SMD 6.3x7.7"),
    ("CP_ELEC_8X10", 8.3, 8.3, 10.0, False, "Tụ hóa SMD 8x10"),
    ("CP_ELEC_10X10", 10.3, 10.3, 10.0, False, "Tụ hóa SMD 10x10"),
    ("CRYSTAL_SMD_3225-4PIN_3.2X2.5MM", 3.2, 2.5, 0.8, False, "Thạch anh 3225"),
    ("CRYSTAL_SMD_5032-2PIN_5.0X3.2MM", 5.0, 3.2, 1.3, False, "Thạch anh 5032"),
    ("CRYSTAL_HC49-4H_VERTICAL", 11.0, 4.65, 3.6, True, "HC-49/S"),
    ("CRYSTAL_HC49-U_VERTICAL", 11.0, 4.65, 13.5, True, "HC-49/U"),
    ("PINHEADER_1X02_P2.54MM_VERTICAL", 2.54, 5.08, 8.5, True, "Header 1x02"),
    ("PINHEADER_1X03_P2.54MM_VERTICAL", 2.54, 7.62, 8.5, True, "Header 1x03"),
    ("PINHEADER_1X04_P2.54MM_VERTICAL", 2.54, 10.16, 8.5, True, "Header 1x04"),
    ("PINHEADER_1X06_P2.54MM_VERTICAL", 2.54, 15.24, 8.5, True, "Header 1x06"),
    ("PINHEADER_2X05_P2.54MM_VERTICAL", 5.08, 12.7, 8.5, True, "Header 2x05"),
    ("LED_D3.0MM", 3.8, 3.8, 5.3, True, "LED 3mm"),
    ("LED_D5.0MM", 5.8, 5.8, 8.6, True, "LED 5mm"),
    ("USB_C_RECEPTACLE", 8.94, 7.3, 3.26, False, "USB-C"),
]


# ---------------------------------------------------------------- thư viện
class ComponentLibrary:
    """Thư viện linh kiện gắn với bảng component_lib/alias/partno. `db=None` => chỉ ước lượng."""

    def __init__(self, db=None):
        self.db = db

    # ------------------------------------------------ tra cứu
    @staticmethod
    def _now() -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    @staticmethod
    def _alias_key(package: str) -> str:
        return re.sub(r"\s+", " ", (package or "").strip().upper())

    def _row_dict(self, r, source: Optional[str] = None, conf: float = 1.0) -> dict:
        src = source or r["source"] or "manual"
        if src == "estimated":
            conf = min(conf, 0.6)
        elif src == "tentative":   # người dùng nhập nhưng chưa chắc -> vẫn hỏi lại lần sau
            conf = min(conf, CONF_TENTATIVE)
        elif src == "builtin":
            conf = min(conf, 0.9)
        return {"package_key": r["package_key"], "length": r["length"], "width": r["width"],
                "height": r["height"], "is_tht": bool(r["is_tht"]), "source": src,
                "confidence": conf, "description": r["description"] or "",
                "times_seen": r["times_seen"] or 0}

    def _lib_row(self, key: str):
        if self.db is None or not key:
            return None
        return self.db.q1("SELECT * FROM component_lib WHERE package_key=?", (key,))

    def lookup(self, package: str, part_number: Optional[str] = None, kind: str = "") -> Optional[dict]:
        """Tra kích thước: MPN -> alias -> package_key -> ước lượng. None nếu không biết."""
        key = normalize_package(package)
        if self.db is not None:
            try:
                if part_number:
                    pr = self.db.q1("SELECT * FROM component_partno WHERE part_number=?",
                                    (part_number.strip().upper(),))
                    if pr:
                        lr = self._lib_row(pr["package_key"])
                        if lr:
                            d = self._row_dict(lr, conf=1.0)
                            if pr["height"] is not None:
                                d["height"] = pr["height"]
                            d["matched_by"] = "part_number"
                            return d
                ak = self._alias_key(package)
                if ak:
                    ar = self.db.q1("SELECT package_key FROM component_alias WHERE alias=?", (ak,))
                    if ar:
                        lr = self._lib_row(ar["package_key"])
                        if lr:
                            d = self._row_dict(lr)
                            d["matched_by"] = "alias"
                            return d
                lr = self._lib_row(key)
                if lr:
                    d = self._row_dict(lr)
                    d["matched_by"] = "package"
                    return d
            except Exception:  # noqa: BLE001
                pass
        est = estimate_dims(package, kind)
        if est is None:
            return None
        L, W, H, tht, conf = est
        return {"package_key": key, "length": L, "width": W, "height": H, "is_tht": tht,
                "source": "estimated", "confidence": conf, "description": "",
                "times_seen": 0, "matched_by": "estimate"}

    # ------------------------------------------------ học
    def learn(self, package: str, length: float, width: float, height: float, is_tht: bool = False,
              part_number: Optional[str] = None, source: str = "manual", description: str = "") -> str:
        """Lưu/ghi đè kích thước cho package (+ alias tên gốc, + MPN nếu có). Trả package_key."""
        key = normalize_package(package) or self._alias_key(package)
        if self.db is None or not key:
            return key
        now = self._now()
        self.db.x(
            "INSERT INTO component_lib(package_key,description,length,width,height,is_tht,source,"
            "times_seen,updated_at) VALUES(?,?,?,?,?,?,?,0,?) "
            "ON CONFLICT(package_key) DO UPDATE SET length=excluded.length, width=excluded.width, "
            "height=excluded.height, is_tht=excluded.is_tht, source=excluded.source, "
            "description=CASE WHEN excluded.description<>'' THEN excluded.description ELSE description END, "
            "updated_at=excluded.updated_at",
            (key, description, float(length), float(width), float(height), int(bool(is_tht)),
             source, now))
        ak = self._alias_key(package)
        if ak and ak != key:
            self.db.x("INSERT INTO component_alias(alias,package_key) VALUES(?,?) "
                      "ON CONFLICT(alias) DO UPDATE SET package_key=excluded.package_key", (ak, key))
        if part_number and part_number.strip():
            self.db.x("INSERT INTO component_partno(part_number,package_key,height) VALUES(?,?,?) "
                      "ON CONFLICT(part_number) DO UPDATE SET package_key=excluded.package_key, "
                      "height=excluded.height", (part_number.strip().upper(), key, float(height)))
        return key

    def learn_component(self, comp: Component, part_number: Optional[str] = None) -> str:
        """Học từ một Component người dùng đã sửa kích thước."""
        if not comp.has_dims():
            return ""
        pn = part_number or getattr(comp, "part_number", None)
        return self.learn(comp.package or comp.value or comp.ref, comp.length, comp.width,
                          comp.height, comp.is_tht, pn, source="manual")

    def add_alias(self, alias: str, package_key: str) -> None:
        if self.db is None:
            return
        self.db.x("INSERT INTO component_alias(alias,package_key) VALUES(?,?) "
                  "ON CONFLICT(alias) DO UPDATE SET package_key=excluded.package_key",
                  (self._alias_key(alias), package_key))

    # ------------------------------------------------ áp dụng cho bảng mạch
    def apply(self, board: BoardData) -> list[Component]:
        """Điền L/W/H/is_tht cho mọi linh kiện; trả danh sách linh kiện chưa có kích thước tin cậy."""
        unknown: list[Component] = []
        seen: dict[str, int] = {}
        for c in board.components:
            pn = getattr(c, "part_number", None) or None
            name = c.package or ""
            info = self.lookup(name, pn, ref_kind(c.ref)) if name or pn else None
            if info is None and not name and c.value:
                info = self.lookup(c.value, pn, ref_kind(c.ref))
            if info is None:
                if not c.has_dims():
                    c.dims_source = "unknown"
                    unknown.append(c)
                continue
            c.length, c.width, c.height = info["length"], info["width"], info["height"]
            c.is_tht = bool(info["is_tht"]) or c.is_tht
            src = info["source"]
            c.dims_source = src if src in ("estimated", "manual", "tentative") else "library"
            try:
                setattr(c, "dims_confidence", info["confidence"])
            except Exception:  # noqa: BLE001
                pass
            if src != "estimated":
                seen[info["package_key"]] = seen.get(info["package_key"], 0) + 1
            if info["confidence"] < CONF_OK or None in (c.length, c.width, c.height):
                unknown.append(c)
        if self.db is not None and seen:
            try:
                for k, n in seen.items():
                    self.db.conn.execute(
                        "UPDATE component_lib SET times_seen=COALESCE(times_seen,0)+? WHERE package_key=?",
                        (n, k))
                self.db.conn.commit()
            except Exception:  # noqa: BLE001
                pass
        return unknown

    # ------------------------------------------------ quản lý
    def list_all(self) -> list[dict]:
        if self.db is None:
            return []
        rows = self.db.q("SELECT * FROM component_lib ORDER BY package_key")
        out = []
        for r in rows:
            d = self._row_dict(r)
            d["aliases"] = [a["alias"] for a in self.db.q(
                "SELECT alias FROM component_alias WHERE package_key=? ORDER BY alias", (r["package_key"],))]
            d["part_numbers"] = [a["part_number"] for a in self.db.q(
                "SELECT part_number FROM component_partno WHERE package_key=? ORDER BY part_number",
                (r["package_key"],))]
            d["updated_at"] = r["updated_at"]
            out.append(d)
        return out

    def delete(self, package_key: str) -> None:
        if self.db is None:
            return
        self.db.x("DELETE FROM component_alias WHERE package_key=?", (package_key,))
        self.db.x("DELETE FROM component_partno WHERE package_key=?", (package_key,))
        self.db.x("DELETE FROM component_lib WHERE package_key=?", (package_key,))

    def seed_builtin(self) -> int:
        """Nạp sẵn package phổ biến (source='builtin'); không ghi đè dữ liệu người dùng đã học."""
        if self.db is None:
            return 0
        now = self._now()
        n = 0
        for key, L, W, H, tht, desc in BUILTIN:
            cur = self.db.conn.execute(
                "INSERT INTO component_lib(package_key,description,length,width,height,is_tht,source,"
                "times_seen,updated_at) VALUES(?,?,?,?,?,?,'builtin',0,?) "
                "ON CONFLICT(package_key) DO UPDATE SET length=excluded.length, width=excluded.width, "
                "height=excluded.height, is_tht=excluded.is_tht, description=excluded.description "
                "WHERE component_lib.source='builtin'",
                (key, desc, L, W, H, int(tht), now))
            n += cur.rowcount
        self.db.conn.commit()
        return n
