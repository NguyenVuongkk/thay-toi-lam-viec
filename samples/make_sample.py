"""Sinh BỘ DỮ LIỆU MẪU cho test & demo: samples/demo_board/ + samples/demo_board.zip.

Bảng mạch 120 x 80 mm, bo góc R3, kiểu file xuất từ KiCad (Gerber X2):
  - demo-Edge_Cuts.gm1, demo-F_Paste.gtp, demo-B_Paste.gbp, demo-F_Cu.gtl, demo-B_Cu.gbl
  - demo-PTH.drl  (METRIC, số thập phân): 6 via D0.3, 2 lỗ tụ hóa cắm D0.8, 6 lỗ header D1.0
  - demo-NPTH.drl (INCH, LZ, định dạng ngầm 2.4): 4 lỗ bắt vít D3.2 ở 4 góc + 2 lỗ định vị D2.0
  - demo-all-pos.csv (PnP kiểu KiCad CSV): 25 linh kiện mặt trên (23 SMD + 2 THT), 10 mặt dưới
  - demo-BOM.csv

CHỦ ĐÍCH LỆCH GỐC:
  * Gerber: tọa độ = tọa độ bảng mạch + (50, 30) mm (góc dưới-trái viền ở X50 Y30).
  * PnP:    tọa độ = tọa độ bảng mạch + (30, -100) mm  -> khác gốc Gerber, dùng để kiểm tra
            chức năng tự dò offset (phép dời đúng: PnP + (20, 130) = Gerber).
  * Linh kiện cắm J1 (header 1x06) và C20 (tụ hóa cắm) dùng gốc tại CHÂN 1 như KiCad.

Chạy:  python samples/make_sample.py
"""
from __future__ import annotations

import csv
import math
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "demo_board"
BW, BH, RC = 120.0, 80.0, 3.0
GX, GY = 50.0, 30.0          # gốc Gerber
PX, PY = 30.0, -100.0        # gốc PnP (lệch có chủ đích)

# ---------------------------------------------------------------- footprint (pad kem hàn, cục bộ)
# (dx, dy, w, h, kiểu aperture: R / O / RR (macro RoundRect))
def chip(pitch_half, w, h, ap="RR"):
    return [(-pitch_half, 0, w, h, ap), (pitch_half, 0, w, h, ap)]


FP = {
    "R_0402_1005Metric": chip(0.485, 0.59, 0.64),
    "C_0402_1005Metric": chip(0.485, 0.59, 0.64),
    "R_0603_1608Metric": chip(0.7875, 0.875, 0.95),
    "C_0603_1608Metric": chip(0.7875, 0.875, 0.95),
    "R_0805_2012Metric": chip(0.9125, 1.025, 1.4),
    "C_0805_2012Metric": chip(0.9125, 1.025, 1.4),
    "LED_0805_2012Metric": chip(0.9125, 1.025, 1.4),
    "R_1206_3216Metric": chip(1.4625, 1.125, 1.75),
    "C_1206_3216Metric": chip(1.4625, 1.125, 1.75),
    "SOT-23": [(-1.1375, -0.95, 1.325, 0.6, "RR"), (-1.1375, 0.95, 1.325, 0.6, "RR"),
               (1.1375, 0.0, 1.325, 0.6, "RR")],
    "SOT-23-5": [(-1.1375, -0.95, 1.325, 0.6, "RR"), (-1.1375, 0.0, 1.325, 0.6, "RR"),
                 (-1.1375, 0.95, 1.325, 0.6, "RR"), (1.1375, -0.95, 1.325, 0.6, "RR"),
                 (1.1375, 0.95, 1.325, 0.6, "RR")],
    "SOIC-8_3.9x4.9mm_P1.27mm": [(sx * 2.475, y, 1.95, 0.6, "O") for sx in (-1, 1)
                                 for y in (-1.905, -0.635, 0.635, 1.905)],
    "D_SMA": chip(2.0, 2.5, 1.7, "R"),
    "CP_Elec_6.3x5.4": chip(2.7, 3.3, 1.6, "R"),
    "Crystal_SMD_3225-4Pin_3.2x2.5mm": [(sx * 1.1, sy * 0.85, 1.4, 1.15, "R")
                                        for sx in (-1, 1) for sy in (-1, 1)],
}
_qfn = []
for k in range(8):
    p = -1.75 + 0.5 * k
    _qfn += [(-2.45, p, 0.875, 0.25, "R"), (2.45, p, 0.875, 0.25, "R"),
             (p, -2.45, 0.25, 0.875, "R"), (p, 2.45, 0.25, 0.875, "R")]
_qfn += [(sx * 0.86, sy * 0.86, 1.39, 1.39, "R") for sx in (-1, 1) for sy in (-1, 1)]
FP["QFN-32-1EP_5x5mm_P0.5mm_EP3.45x3.45mm"] = _qfn

# ---------------------------------------------------------------- linh kiện (tọa độ bảng mạch)
# ref, value, footprint, x, y, rot, side, MPN
COMPONENTS = [
    ("R1", "10k", "R_0402_1005Metric", 20, 60, 0, "top", "RC0402FR-0710KL"),
    ("R2", "10k", "R_0402_1005Metric", 24, 60, 90, "top", "RC0402FR-0710KL"),
    ("R3", "4k7", "R_0603_1608Metric", 28, 60, 0, "top", "RC0603FR-074K7L"),
    ("R4", "4k7", "R_0603_1608Metric", 32, 60, 90, "top", "RC0603FR-074K7L"),
    ("R5", "1k", "R_0805_2012Metric", 36, 60, 0, "top", "RC0805FR-071KL"),
    ("R6", "0R", "R_1206_3216Metric", 42, 60, 0, "top", "RC1206JR-070RL"),
    ("C1", "100nF", "C_0402_1005Metric", 20, 55, 0, "top", "GRM155R71C104KA88D"),
    ("C2", "100nF", "C_0402_1005Metric", 24, 55, 90, "top", "GRM155R71C104KA88D"),
    ("C3", "1uF", "C_0603_1608Metric", 28, 55, 0, "top", "GRM188R61E105KA12D"),
    ("C4", "1uF", "C_0603_1608Metric", 32, 55, 0, "top", "GRM188R61E105KA12D"),
    ("C5", "10uF", "C_0805_2012Metric", 36, 55, 90, "top", "GRM21BR61E106KA73L"),
    ("C6", "10uF", "C_0805_2012Metric", 42, 55, 0, "top", "GRM21BR61E106KA73L"),
    ("C7", "22uF", "C_1206_3216Metric", 48, 55, 0, "top", "GRM31CR61E226KE15L"),
    ("U1", "LM358", "SOIC-8_3.9x4.9mm_P1.27mm", 60, 40, 0, "top", "LM358DR"),
    ("U2", "STM32G431KBU6", "QFN-32-1EP_5x5mm_P0.5mm_EP3.45x3.45mm", 80, 40, 0, "top", "STM32G431KBU6"),
    ("Q1", "AO3400", "SOT-23", 60, 60, 0, "top", "AO3400A"),
    ("Q2", "AO3401", "SOT-23", 66, 60, 90, "top", "AO3401A"),
    ("D1", "SS34", "D_SMA", 80, 60, 0, "top", "SS34"),
    ("LED1", "RED", "LED_0805_2012Metric", 90, 60, 180, "top", "LTST-C171KRKT"),
    ("Y1", "8MHz", "Crystal_SMD_3225-4Pin_3.2x2.5mm", 95, 40, 0, "top", "X322508MSB4SI"),
    ("C8", "100nF", "C_0603_1608Metric", 70, 30, 0, "top", "GRM188R71H104KA93D"),
    ("R7", "100k", "R_0603_1608Metric", 74, 30, 270, "top", "RC0603FR-07100KL"),
    ("U3", "AP2112K-3.3", "SOT-23-5", 88, 25, 0, "top", "AP2112K-3.3TRG1"),
    # THT, gốc tại chân 1 (kiểu KiCad)
    ("J1", "Conn_01x06", "PinHeader_1x06_P2.54mm_Vertical", 15, 30, 0, "top", "PH1-06-UA"),
    ("C20", "220uF", "CP_Radial_D8.0mm_P3.50mm", 100, 65, 0, "top", "EEU-FR1C221"),
    # mặt dưới
    ("C30", "100uF", "CP_Elec_6.3x5.4", 30, 25, 0, "bottom", "UWT1C101MCL1GS"),
    ("R30", "330R", "R_0603_1608Metric", 50, 20, 0, "bottom", "RC0603FR-07330RL"),
    ("R31", "330R", "R_0603_1608Metric", 54, 20, 0, "bottom", "RC0603FR-07330RL"),
    ("R32", "330R", "R_0603_1608Metric", 58, 20, 90, "bottom", "RC0603FR-07330RL"),
    ("R33", "330R", "R_0603_1608Metric", 62, 20, 0, "bottom", "RC0603FR-07330RL"),
    ("C31", "100nF", "C_0402_1005Metric", 50, 15, 0, "bottom", "GRM155R71C104KA88D"),
    ("C32", "100nF", "C_0402_1005Metric", 54, 15, 0, "bottom", "GRM155R71C104KA88D"),
    ("C33", "100nF", "C_0402_1005Metric", 58, 15, 0, "bottom", "GRM155R71C104KA88D"),
    ("U30", "74HC1G14", "SOIC-8_3.9x4.9mm_P1.27mm", 75, 15, 90, "bottom", "SN74AHC14DR"),
    ("Q30", "BSS138", "SOT-23", 90, 15, 0, "bottom", "BSS138"),
]

VIAS = [(45, 40), (50, 45), (70, 50), (100, 30), (30, 40), (65, 25)]
HEADER_PINS = [(15, 30 - 2.54 * i) for i in range(6)]
RADIAL_PINS = [(100, 65), (103.5, 65)]
MOUNT = [(4, 4), (116, 4), (4, 76), (116, 76)]
LOCATE = [(8, 70), (112, 10)]


# ---------------------------------------------------------------- Gerber writer
ROUNDRECT_MACRO = """%AMRoundRect*
0 Rectangle with rounded corners*
0 $1 Rounding radius*
0 $2 $3 $4 $5 $6 $7 $8 $9 X,Y pos of 4 corners*
0 Add a 4 corners polygon primitive as box body*
4,1,4,$2,$3,$4,$5,$6,$7,$8,$9,$2,$3,0*
0 Add four circle primitives for the rounded corners*
1,1,$1+$1,$2,$3*
1,1,$1+$1,$4,$5*
1,1,$1+$1,$6,$7*
1,1,$1+$1,$8,$9*
0 Add four rect primitives between the rounded corners*
20,1,$1+$1,$2,$3,$4,$5,0*
20,1,$1+$1,$4,$5,$6,$7,0*
20,1,$1+$1,$6,$7,$8,$9,0*
20,1,$1+$1,$8,$9,$2,$3,0*%"""


def c(v: float) -> str:
    return str(int(round(v * 1e6)))


class GerberWriter:
    def __init__(self, function: str):
        self.function = function
        self.aps: dict[tuple, int] = {}
        self.ap_lines: list[str] = []
        self.body: list[str] = []
        self.cur = None
        self.need_macro = False

    def ap(self, kind: str, w: float, h: float = 0.0, func: str = "") -> int:
        key = (kind, round(w, 4), round(h, 4), func)
        if key in self.aps:
            return self.aps[key]
        code = 10 + len(self.aps)
        self.aps[key] = code
        if func:
            self.ap_lines.append(f"%TA.AperFunction,{func}*%")
        if kind == "C":
            self.ap_lines.append(f"%ADD{code}C,{w:.6f}*%")
        elif kind in ("R", "O"):
            self.ap_lines.append(f"%ADD{code}{kind},{w:.6f}X{h:.6f}*%")
        elif kind == "RR":
            self.need_macro = True
            r = round(min(w, h) * 0.25, 6)
            x, y = w / 2 - r, h / 2 - r
            self.ap_lines.append(
                f"%ADD{code}RoundRect,{r:.6f}X{-x:.6f}X{-y:.6f}X{x:.6f}X{-y:.6f}"
                f"X{x:.6f}X{y:.6f}X{-x:.6f}X{y:.6f}X0*%")
        if func:
            self.ap_lines.append("%TD*%")
        return code

    def select(self, code: int) -> None:
        if self.cur != code:
            self.body.append(f"D{code}*")
            self.cur = code

    def flash(self, x: float, y: float, code: int) -> None:
        self.select(code)
        self.body.append(f"X{c(x + GX)}Y{c(y + GY)}D03*")

    def move(self, x, y):
        self.body.append(f"X{c(x + GX)}Y{c(y + GY)}D02*")

    def line(self, x, y):
        self.body.append(f"G01X{c(x + GX)}Y{c(y + GY)}D01*")

    def arc_ccw(self, x, y, i, j):
        self.body.append(f"G03X{c(x + GX)}Y{c(y + GY)}I{c(i)}J{c(j)}D01*")

    def text(self) -> str:
        head = [
            "G04 #@! TF.GenerationSoftware,SMTJig,make_sample,1.0*",
            "%TF.GenerationSoftware,SMTJig,make_sample,1.0*%",
            "%TF.SameCoordinates,Original*%",
            f"%TF.FileFunction,{self.function}*%",
            "%TF.FilePolarity,Positive*%",
            "%FSLAX46Y46*%",
            "G04 Gerber Fmt 4.6, Leading zero omitted, Abs format (unit mm)*",
            "%MOMM*%",
            "%LPD*%",
            "G01*",
            "G04 APERTURE LIST*",
        ]
        if self.need_macro:
            head.append(ROUNDRECT_MACRO)
        return "\n".join(head + self.ap_lines + ["G04 APERTURE END LIST*"] + self.body + ["M02*", ""])


def rot_pad(dx, dy, w, h, rot, mirror):
    if mirror:
        dx = -dx
    k = int(round(rot / 90.0)) % 4
    for _ in range(k):
        dx, dy = -dy, dx
        w, h = h, w
    return dx, dy, w, h


def pads_of(comp):
    ref, val, fp, x, y, rot, side, _mpn = comp
    out = []
    for dx, dy, w, h, ap in FP.get(fp, []):
        px, py, pw, ph = rot_pad(dx, dy, w, h, rot, side == "bottom")
        out.append((x + px, y + py, pw, ph, ap))
    return out


# ---------------------------------------------------------------- sinh file
def write_outline() -> str:
    g = GerberWriter("Profile,NP")
    g.select(g.ap("C", 0.1, func="Profile"))
    g.body.append("G75*")
    g.move(RC, 0)
    g.line(BW - RC, 0)
    g.arc_ccw(BW, RC, 0, RC)
    g.line(BW, BH - RC)
    g.arc_ccw(BW - RC, BH, -RC, 0)
    g.line(RC, BH)
    g.arc_ccw(0, BH - RC, 0, -RC)
    g.line(0, RC)
    g.arc_ccw(RC, 0, RC, 0)
    return g.text()


def write_paste(side: str) -> str:
    g = GerberWriter(f"Paste,{'Top' if side == 'top' else 'Bot'}")
    for comp in COMPONENTS:
        if comp[6] != side:
            continue
        for px, py, pw, ph, ap in pads_of(comp):
            g.flash(px, py, g.ap(ap, pw, ph, func="SMDPad,CuDef"))
    return g.text()


def write_copper(side: str) -> str:
    g = GerberWriter(f"Copper,L{1 if side == 'top' else 2},{'Top' if side == 'top' else 'Bot'}")
    # đường mạch
    tr = g.ap("C", 0.25, func="Conductor")
    g.select(tr)
    if side == "top":
        g.move(20, 60); g.line(20, 65); g.line(60, 65); g.line(60, 61)
        g.move(45, 40); g.line(57, 40)
    else:
        g.move(50, 20); g.line(50, 25); g.line(65, 25)
    for comp in COMPONENTS:
        if comp[6] != side:
            continue
        for px, py, pw, ph, ap in pads_of(comp):
            g.flash(px, py, g.ap(ap, pw, ph, func="SMDPad,CuDef"))
    for x, y in VIAS:
        g.flash(x, y, g.ap("C", 0.6, func="ViaPad"))
    for x, y in HEADER_PINS:
        g.flash(x, y, g.ap("C", 1.7, func="ComponentPad"))
    for x, y in RADIAL_PINS:
        g.flash(x, y, g.ap("C", 1.6, func="ComponentPad"))
    return g.text()


def write_pth() -> str:
    L = ["M48", "; DRILL file {SMTJig make_sample} ", "; FORMAT={-:-/ absolute / metric / decimal}",
         "; #@! TF.GenerationSoftware,SMTJig,make_sample,1.0",
         "; #@! TF.FileFunction,Plated,1,2,PTH", "FMAT,2", "METRIC",
         "; #@! TA.AperFunction,Plated,PTH,ViaDrill", "T1C0.300",
         "; #@! TA.AperFunction,Plated,PTH,ComponentDrill", "T2C0.800",
         "; #@! TA.AperFunction,Plated,PTH,ComponentDrill", "T3C1.000", "%", "G90", "G05", "T1"]
    L += [f"X{x + GX:.4f}Y{y + GY:.4f}" for x, y in VIAS]
    L += ["T2"] + [f"X{x + GX:.4f}Y{y + GY:.4f}" for x, y in RADIAL_PINS]
    L += ["T3"] + [f"X{x + GX:.4f}Y{y + GY:.4f}" for x, y in HEADER_PINS]
    L += ["M30", ""]
    return "\n".join(L)


def inch_lz(mm: float) -> str:
    """Định dạng INCH 2.4, giữ số 0 đầu (LZ), bỏ số 0 cuối."""
    n = int(round(mm / 25.4 * 1e4))
    s = f"{abs(n):06d}".rstrip("0") or "0"
    return ("-" if n < 0 else "") + s


def write_npth() -> str:
    L = ["M48", "; DRILL file {SMTJig make_sample} - NPTH, INCH LZ 2.4 implicit",
         "; #@! TF.FileFunction,NonPlated,1,2,NPTH", "INCH,LZ",
         "; #@! TA.AperFunction,NonPlated,NPTH,ComponentDrill", "T1C0.0787",
         "; #@! TA.AperFunction,NonPlated,NPTH,ComponentDrill", "T2C0.1260", "%", "G90", "G05", "T1"]
    L += [f"X{inch_lz(x + GX)}Y{inch_lz(y + GY)}" for x, y in LOCATE]
    L += ["T2"] + [f"X{inch_lz(x + GX)}Y{inch_lz(y + GY)}" for x, y in MOUNT]
    L += ["T0", "M30", ""]
    return "\n".join(L)


def write_pnp(path: Path) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, quoting=csv.QUOTE_NONNUMERIC)
        w.writerow(["Ref", "Val", "Package", "PosX", "PosY", "Rot", "Side"])
        for ref, val, fp, x, y, rot, side, _ in COMPONENTS:
            w.writerow([ref, val, fp, round(x + PX, 4), round(y + PY, 4), float(rot), side])


def write_bom(path: Path) -> None:
    groups: dict[tuple, list[str]] = {}
    for ref, val, fp, *_rest in COMPONENTS:
        mpn = _rest[-1]
        groups.setdefault((val, fp, mpn), []).append(ref)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Reference", "Value", "Footprint", "Qty", "MPN"])
        for (val, fp, mpn), refs in groups.items():
            w.writerow([", ".join(refs), val, fp, len(refs), mpn])


def main(out_dir: Path | None = None, zip_path: Path | None = None) -> Path:
    """Ghi bộ file mẫu vào out_dir (mặc định samples/demo_board) và nén zip; trả đường dẫn zip."""
    out = Path(out_dir) if out_dir else OUT
    out.mkdir(parents=True, exist_ok=True)
    files = {
        "demo-Edge_Cuts.gm1": write_outline(),
        "demo-F_Paste.gtp": write_paste("top"),
        "demo-B_Paste.gbp": write_paste("bottom"),
        "demo-F_Cu.gtl": write_copper("top"),
        "demo-B_Cu.gbl": write_copper("bottom"),
        "demo-PTH.drl": write_pth(),
        "demo-NPTH.drl": write_npth(),
    }
    for name, text in files.items():
        (out / name).write_text(text, encoding="utf-8")
    write_pnp(out / "demo-all-pos.csv")
    write_bom(out / "demo-BOM.csv")
    zpath = Path(zip_path) if zip_path else HERE / "demo_board.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(out.iterdir()):
            z.write(p, p.name)
    print(f"Đã tạo {len(list(out.iterdir()))} file trong {out} và {zpath}")
    return zpath


if __name__ == "__main__":
    main()
