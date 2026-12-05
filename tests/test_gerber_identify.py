"""Bộ kiểm thử lớn cho nhận diện vai trò file Gerber/CAM (tên + nội dung + ngữ cảnh).

Mỗi ca mô phỏng quy ước đặt tên và nội dung thật của các phần mềm EDA / nhà sản xuất.
Chạy trực tiếp `python tests/test_gerber_identify.py` để in tỉ lệ nhận diện đúng.
"""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from smtjig.gerber.board import identify_layer, identify_layers


# ---------------------------------------------------------------- sinh nội dung
def _c(v: float) -> str:
    return str(int(round(v * 1e6)))


def _gbr(body: str, head: str = "", mm: bool = True) -> str:
    return "G04 test*\n" + head + "%FSLAX46Y46*%\n" + ("%MOMM*%\n" if mm else "%MOIN*%\n") \
        + "%LPD*%\n" + body + "M02*\n"


def _poly(pts, close=False) -> str:
    pts = list(pts) + ([pts[0]] if close else [])
    s = f"X{_c(pts[0][0])}Y{_c(pts[0][1])}D02*\n"
    for x, y in pts[1:]:
        s += f"X{_c(x)}Y{_c(y)}D01*\n"
    return s


def _rect(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def body_outline(w=100.0, h=80.0, inset=0.0) -> str:
    return "%ADD10C,0.100000*%\nD10*\nG01*\n" + _poly(_rect(inset, inset, w - inset, h - inset), close=True)


def body_text(x0=5.0, y0=5.0, n=40) -> str:
    """Nét chữ: nhiều đoạn ngắn rời nhau."""
    s = ""
    for i in range(n):
        x = x0 + (i % 20) * 1.2
        y = y0 + (i // 20) * 2.0
        s += _poly([(x, y), (x + 0.6, y + 1.2), (x + 1.0, y)])
    return s


def body_silk() -> str:
    return "%ADD10C,0.150000*%\nD10*\nG01*\n" + body_text(10, 10, 60) + \
        _poly(_rect(20, 20, 26, 23), close=True) + _poly(_rect(40, 30, 50, 40), close=True)


def body_copper() -> str:
    s = "%ADD10R,1.000000X0.600000*%\n%ADD11C,0.600000*%\n%ADD12C,0.250000*%\n%ADD13O,1.200000X0.800000*%\nG01*\n"
    s += "D10*\n" + "".join(f"X{_c(10 + i * 2)}Y{_c(10)}D03*\n" for i in range(10))
    s += "D11*\n" + "".join(f"X{_c(30 + i * 3)}Y{_c(40)}D03*\n" for i in range(6))
    s += "D13*\n" + "".join(f"X{_c(60)}Y{_c(10 + i * 2)}D03*\n" for i in range(6))
    s += "D12*\n"
    for i in range(10):
        s += _poly([(10 + i * 2, 10), (10 + i * 2, 20), (30 + (i % 6) * 3, 40)])
    return s


def body_pads() -> str:
    s = "%ADD10R,1.000000X0.600000*%\n%ADD11O,1.200000X0.800000*%\n%ADD12R,2.000000X2.000000*%\n"
    s += "D10*\n" + "".join(f"X{_c(10 + i * 2)}Y{_c(10)}D03*\n" for i in range(12))
    s += "D11*\n" + "".join(f"X{_c(60)}Y{_c(10 + i * 2)}D03*\n" for i in range(6))
    s += "D12*\nX40000000Y40000000D03*\n"
    return s


def body_drillmap() -> str:
    """Bản đồ khoan: ký hiệu chữ thập tại lỗ + bảng chú thích chữ."""
    s = "%ADD10C,0.150000*%\nD10*\nG01*\n" + body_outline().split("G01*\n", 1)[1]
    for i in range(15):
        x, y = 10 + i * 5, 30
        s += _poly([(x - 0.5, y), (x + 0.5, y)]) + _poly([(x, y - 0.5), (x, y + 0.5)])
    return s + body_text(10, 90, 60)


def body_drill_flash() -> str:
    return "%ADD10C,0.800000*%\n%ADD11C,3.200000*%\nD10*\n" + \
        "".join(f"X{_c(10 + i * 2.54)}Y{_c(30)}D03*\n" for i in range(8)) + \
        "D11*\nX4000000Y4000000D03*\nX96000000Y4000000D03*\n"


def body_frame() -> str:
    """Lớp cơ khí bẩn: khung tên lớn hơn bảng + đường kích thước + chữ."""
    return "%ADD10C,0.200000*%\nD10*\nG01*\n" + _poly(_rect(-20, -20, 180, 120), close=True) + \
        _poly(_rect(0, 0, 100, 80), close=True) + body_text(110, -15, 80) + \
        _poly([(0, -10), (100, -10)]) + _poly([(-10, 0), (-10, 80)])


def exc(head: str = "", tools: str = "T1C0.800\nT2C3.200\n", metric=True, pre: str = "") -> str:
    return (pre + "M48\n" + head + ("METRIC\n" if metric else "INCH\n") + tools + "%\nG90\nG05\n"
            "T1\nX10.0Y10.0\nX12.54Y10.0\nT2\nX4.0Y4.0\nX96.0Y4.0\nT0\nM30\n")


EXC_KICAD = "; DRILL file {KiCad 7.0.1} date 2023-03-01T10:00:00\n; FORMAT={-:-/ absolute / metric / decimal}\n" \
            "; #@! TF.CreationDate,2023-03-01T10:00:00+07:00\n; #@! TF.GenerationSoftware,Kicad,Pcbnew,7.0.1\n"
ALLEGRO_HEAD = ";LEADER: 12\n;HEADER:\n;CODE  : ASCII\n;FILE  : design-1-4.drl for ... layers TOP and BOTTOM\n" \
               ";DESIGN: design.brd\n"


def pnp_kicad_csv() -> str:
    return "Ref,Val,Package,PosX,PosY,Rot,Side\nC1,100n,C_0603,10.0,-20.0,90.0,top\nR1,10k,R_0603,12.0,-20.0,0.0,top\n"


def pnp_kicad_pos() -> str:
    return ("### Footprint positions - created on 2023-03-01\n### Printed by KiCad version 7.0.1\n"
            "## Unit = mm, Angle = deg.\n## Side : top\n"
            "# Ref     Val       Package                PosX       PosY       Rot  Side\n"
            "C1        100n      C_0603                 10.0000   -20.0000   90.0000  top\n"
            "R1        10k       R_0603                 12.0000   -20.0000    0.0000  top\n## End\n")


def pnp_altium() -> str:
    return ("Altium Designer Pick and Place Locations\nC:\\proj\\PCB1.PcbDoc\n\n"
            "========================================================================\n"
            "File Design Information:\n\nDate:       01/03/23\nTime:       10:00\nRevision:   Not in VersionControl\n"
            "Variant:    No variations\nUnits used: mm\n\n"
            '"Designator","Comment","Layer","Footprint","Center-X(mm)","Center-Y(mm)","Rotation","Description"\n'
            '"C1","100n","TopLayer","0603","10.000","20.000","90",""\n'
            '"R1","10k","TopLayer","0603","12.000","20.000","0",""\n')


def pnp_jlc() -> str:
    return "Designator,Mid X,Mid Y,Layer,Rotation\nC1,10.0mm,20.0mm,Top,90\nR1,12.0mm,20.0mm,Top,0\n"


def pnp_easyeda() -> bytes:
    t = ("Designator\tFootprint\tMid X\tMid Y\tRef X\tRef Y\tPad X\tPad Y\tLayer\tRotation\tComment\n"
         "C1\t0603\t10mm\t20mm\t10mm\t20mm\t10mm\t20mm\tT\t90\t100n\n")
    return t.encode("utf-16")


def bom_jlc() -> str:
    return 'Comment,Designator,Footprint,LCSC\n100n,"C1,C2",0603,C14663\n10k,R1,0603,C25804\n'


def bom_altium() -> str:
    return ('"Comment","Description","Designator","Footprint","LibRef","Quantity"\n'
            '"100n","Capacitor","C1, C2","0603","Cap","2"\n')


IPC356 = ("C  IPC-D-356 Netlist generated by KiCad\nP  JOB   proj.kicad_pcb\nP  UNITS CUST 0\nP  DIM   N\n"
          "317GND        VIA   MD0300PA00X+012000Y+034000X0600Y0000R000S3\n999\n")
GBRJOB = '{\n  "Header": {\n    "GenerationSoftware": {"Vendor": "KiCad", "Application": "Pcbnew"}\n  },\n' \
         '  "FilesAttributes": [{"Path": "proj-F_Cu.gbr", "FileFunction": "Copper,L1,Top"}]\n}\n'
README = "Board: demo\nLayers: 2\nThickness: 1.6 mm\nFinish: HASL\nPlease contact us for questions.\n"
PARAM = "FORMAT 2.5\nOFFSETX 0.000000\nOFFSETY 0.000000\nSUPPRESS_LEAD\nOUTPUT-UNITS METRIC\n"


def make(kind: str) -> bytes | str:
    k, _, arg = kind.partition(":")
    simple = {
        "cu": lambda: _gbr(body_copper()), "pads": lambda: _gbr(body_pads()), "silk": lambda: _gbr(body_silk()),
        "outline": lambda: _gbr(body_outline()), "drillmap": lambda: _gbr(body_drillmap()),
        "gdrill": lambda: _gbr(body_drill_flash()), "frame": lambda: _gbr(body_frame()),
        "empty": lambda: _gbr(""), "tiny": lambda: "%FSLAX46Y46*%%MOMM*%%ADD10C,0.1*%D10*X0Y0D03*M02*",
        "exc": lambda: exc(), "exc_inch": lambda: exc(tools="T01C0.0315\nT02C0.1260\n", metric=False),
        "exc_kicad": lambda: exc(EXC_KICAD + "FMAT,2\n"),
        "exc_via": lambda: exc(tools="T1C0.300\nT2C0.400\n"),
        "exc_alt_pth": lambda: exc(pre=";FILE_FORMAT=2:5\n;TYPE=PLATED\n;Layer_Color=9474304\n"),
        "exc_alt_npth": lambda: exc(pre=";FILE_FORMAT=2:5\n;TYPE=NON_PLATED\n;Layer_Color=9474304\n"),
        "exc_alt_mixed": lambda: exc(pre=";FILE_FORMAT=2:5\n;TYPE=MIXED\n"),
        "exc_eagle": lambda: exc(";GenerationSoftware,Autodesk,EAGLE,9.6.2*%\nFMAT,2\nICI,OFF\n"),
        "exc_allegro": lambda: ALLEGRO_HEAD + ";Holesize 1. = 31.496063 Tolerance = +2.0/-2.0 PLATED MILS Quantity = 2\n"
                                              "%\nT01C0.0315\nX010000Y010000\nX012540Y010000\nM30\n",
        "exc_allegro_np": lambda: ALLEGRO_HEAD + ";Holesize 1. = 125.98 Tolerance = +2.0/-2.0 NON_PLATED MILS Quantity = 2\n"
                                                 "%\nT01C0.1260\nX004000Y004000\nX096000Y004000\nM30\n",
        "exc_kicad_tools": lambda: exc(EXC_KICAD, tools="; #@! TA.AperFunction,NonPlated,NPTH,ComponentDrill\nT1C3.200\n"),
        "exc_rout": lambda: "M48\nMETRIC\nT1C2.000\n%\nG90\nT1\nG00X0Y0\nM15\nG01X100.0Y0\nX100.0Y80.0\nX0Y80.0\nX0Y0\nM16\nM30\n",
        "pnp_kicad_csv": pnp_kicad_csv, "pnp_kicad_pos": pnp_kicad_pos, "pnp_altium": pnp_altium,
        "pnp_jlc": pnp_jlc, "pnp_easyeda": pnp_easyeda, "bom_jlc": bom_jlc, "bom_altium": bom_altium,
        "pnp_odd": lambda: "Item;PosX;PosY;Angle\n1;10.0;20.0;90\n2;12.0;20.0;0\n",
        "mnt": lambda: "C1 10.00 20.00 90 100n 0603\nR1 12.00 20.00 0 10k 0603\n",
        "ipc356": lambda: IPC356, "gbrjob": lambda: GBRJOB, "text": lambda: README, "param": lambda: PARAM,
        "pdf": lambda: b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n",
        "png": lambda: b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR", "jpg": lambda: b"\xff\xd8\xff\xe0\x00\x10JFIF",
        "bin": lambda: bytes(range(256)) * 4, "dxf": lambda: "0\nSECTION\n2\nHEADER\n0\nENDSEC\n0\nEOF\n",
        # vòng 3: PnP/BOM dễ nhầm, file hỏng/rỗng, rác của macOS
        "pnp_top": lambda: "Ref,Val,Package,PosX,PosY,Rot,Side\nC1,100n,C_0603,10.0,-20.0,90.0,top\n",
        "pnp_bot": lambda: "Ref,Val,Package,PosX,PosY,Rot,Side\nC9,100n,C_0603,10.0,-20.0,90.0,bottom\n",
        "pnp_utf8bom": lambda: "\ufeffDesignator,Mid X,Mid Y,Layer,Rotation\nC1,10.0mm,20.0mm,Top,90\n",
        "pnp_gbk": lambda: "位号,X,Y,层,角度\nC1,10.0,20.0,T,90\n".encode("gbk"),
        "bom_kicad": lambda: '"Reference","Value","Footprint","Qty"\n"C1,C2","100n","C_0603","2"\n',
        "bom_utf8bom": lambda: '\ufeffComment,Designator,Footprint,LCSC\n100n,"C1,C2",0603,C14663\n',
        "bom_layer": lambda: 'Designator,Comment,Footprint,Layer,Quantity\n"C1,C2",100n,0603,Top,2\nR1,10k,0603,Bottom,1\n',
        "applefork": lambda: b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X        " + b"\x00" * 64,
        "zero": lambda: b"", "trunc": lambda: _gbr(body_copper())[:300],
        "exc_empty": lambda: "M48\nMETRIC\n%\nM30\n",
        "pos_empty": lambda: "### Footprint positions\n## Unit = mm, Angle = deg.\n## Side : bottom\n"
                             "# Ref Val Package PosX PosY Rot Side\n## End\n",
        "pnp_tab": lambda: "Designator\tMid X\tMid Y\tLayer\tRotation\nC1\t10.0\t20.0\tT\t90\n",
        "pnp_junk_head": lambda: "Generated by XYZ\nUnits: mm\n\nRefDes,X,Y,Rotation,Side\nC1,10,20,90,Top\n",
        "pnp_cn": lambda: "元件,中心X,中心Y,层,旋转\nC1,10,20,顶层,90\n",
        "bom_semicolon": lambda: "Pos;Qty;Designator;Value;Package\n1;2;C1,C2;100n;0603\n",
        "bom_plain": lambda: "Designator,Value,Footprint,Qty,Manufacturer\nC1,100n,0603,1,Murata\n",
        "cu_crlf": lambda: _gbr(body_copper()).replace("\n", "\r\n"), "cu_bom": lambda: "\ufeff" + _gbr(body_copper()),
        "silk_utf16": lambda: _gbr(body_silk()).encode("utf-16"),
        "pnp_cn_mm": lambda: "位号,中心X(mm),中心Y(mm),层,旋转角度\nC1,10,20,顶层,90\nR1,12,20,底层,0\n",
        "pnp_cn_gbk": lambda: "位号,中心X,中心Y,层,角度\nC1,10.0,20.0,T,90\n".encode("gbk"),
        "pnp_jp_sjis": lambda: "部品記号,X,Y,角度,実装面\nC1,10.0,20.0,90,表\n".encode("shift_jis"),
        "bom_cn": lambda: '序号,位号,型号,封装,数量\n1,"C1,C2",100n,0603,2\n',
        "bom_cp1252": lambda: "Designator,Comment,Footprint,Quantity\nC1,10µF,0805,1\n".encode("cp1252"),
        "pnp_eu": lambda: "Designator;X;Y;Rotation;Layer\nC1;10,5;20,25;90;Top\nR1;12,0;20,0;0;Top\n",
        "exc_nom48": lambda: "T1C0.800\nT2C3.200\nT1\nX10.0Y10.0\nX12.54Y10.0\nT2\nX4.0Y4.0\nM30\n",
    }
    if k in simple:
        return simple[k]()
    if k == "x2":            # Gerber X2 với nội dung đồng
        body = body_outline() if arg.startswith("Profile") else body_pads() if arg.startswith(("Soldermask", "Paste")) \
            else body_silk() if arg.startswith(("Legend", "Drillmap", "Assembly", "Fabrication")) else body_copper()
        return _gbr(body, f"%TF.GenerationSoftware,Test,CAD,1.0*%\n%TF.FileFunction,{arg}*%\n%TF.FilePolarity,Positive*%\n")
    if k in ("x2out", "x2silk", "x2frame", "x2pads"):   # X2 với thân chỉ định
        body = {"x2out": body_outline, "x2silk": body_silk, "x2frame": body_frame, "x2pads": body_pads}[k]()
        return _gbr(body, f"%TF.FileFunction,{arg}*%\n")
    if k == "g04other":      # KiCad 5: lớp người dùng ghi X2 Other trong G04
        return _gbr(body_silk(), f"G04 #@! TF.FileFunction,Other,{arg}*\n")
    if k == "g04x2":         # X2 kiểu cũ trong chú thích G04
        return _gbr(body_copper(), f"G04 #@! TF.GenerationSoftware,KiCad,Pcbnew,5.1.9*\nG04 #@! TF.FileFunction,{arg}*\n")
    if k == "x2drill":
        return _gbr(body_drill_flash(), f"%TF.FileFunction,{arg}*%\n")
    if k == "exc_x2":
        return exc(EXC_KICAD + f"; #@! TF.FileFunction,{arg}\nFMAT,2\n")
    if k == "lname":         # EasyEDA / chú thích tên lớp
        return _gbr(body_copper(), f"G04 EasyEDA Pro v2.1.20, 2023-03-01 10:00:00*\nG04 Layer: {arg}*\n")
    if k == "in":            # Eagle 9: %IN<tên lớp>*%
        return "G04 EAGLE Gerber RS-274X export*\nG75*\n%MOMM*%\n%FSLAX34Y34*%\n%LPD*%\n" \
               f"%IN{arg}*%\n%IPPOS*%\n%ADD10C,0.150000*%\nD10*\nX0Y0D02*\nX10000Y0D01*\nX10000Y10000D01*\nM02*\n"
    if k == "outline_inset":
        return _gbr(body_outline(inset=float(arg)))
    raise KeyError(kind)


# ---------------------------------------------------------------- ca đơn lẻ (tên, loại nội dung, vai trò mong đợi)
SINGLE: list[tuple[str, str, str]] = [
    # --- KiCad 6/7/8 (tên lớp mới, đuôi .gbr)
    ("proj-F_Cu.gbr", "cu", "top_copper"), ("proj-B_Cu.gbr", "cu", "bottom_copper"),
    ("proj-In1_Cu.gbr", "cu", "inner_copper"), ("proj-In2_Cu.gbr", "cu", "inner_copper"),
    ("proj-F_Mask.gbr", "pads", "top_mask"), ("proj-B_Mask.gbr", "pads", "bottom_mask"),
    ("proj-F_Paste.gbr", "pads", "top_paste"), ("proj-B_Paste.gbr", "pads", "bottom_paste"),
    ("proj-F_Silkscreen.gbr", "silk", "top_silk"), ("proj-B_Silkscreen.gbr", "silk", "bottom_silk"),
    ("proj-F_SilkS.gbr", "silk", "top_silk"), ("proj-B_SilkS.gbr", "silk", "bottom_silk"),
    ("proj-Edge_Cuts.gbr", "outline", "outline"),
    ("proj-F_Fab.gbr", "silk", "top_assembly"), ("proj-B_Fab.gbr", "silk", "bottom_assembly"),
    ("proj-F_Courtyard.gbr", "silk", "top_assembly"), ("proj-B_CrtYd.gbr", "silk", "bottom_assembly"),
    ("proj-User_Drawings.gbr", "silk", "mechanical"), ("proj-Dwgs_User.gbr", "silk", "mechanical"),
    ("proj-Cmts_User.gbr", "silk", "mechanical"), ("proj-User_Comments.gbr", "silk", "mechanical"),
    ("proj-Eco1_User.gbr", "silk", "mechanical"), ("proj-Margin.gbr", "outline", "mechanical"),
    ("proj-User_1.gbr", "silk", "mechanical"),
    ("proj-F_Adhesive.gbr", "pads", "top_glue"), ("proj-B_Adhes.gba", "pads", "bottom_glue"),
    ("proj-PTH.drl", "exc_kicad", "drill_pth"), ("proj-NPTH.drl", "exc_kicad", "drill_npth"),
    ("proj.drl", "exc_kicad", "drill"),
    ("proj-PTH-drl_map.gbr", "drillmap", "drill_map"), ("proj-NPTH-drl_map.gbr", "drillmap", "drill_map"),
    ("proj-NPTH-drl_map.pdf", "pdf", "doc"), ("proj-PTH-drl_map.svg", "text", "doc"),
    ("proj-job.gbrjob", "gbrjob", "doc"),
    ("proj-all-pos.csv", "pnp_kicad_csv", "pnp"), ("proj-top.pos", "pnp_kicad_pos", "pnp"),
    ("proj-bottom-pos.csv", "pnp_kicad_csv", "pnp"),
    ("proj.d356", "ipc356", "netlist"), ("proj-drl.rpt", "text", "doc"),
    ("proj-PTH-drl.gbr", "x2drill:Plated,1,2,PTH", "drill_pth"),
    ("proj-NPTH-drl.gbr", "x2drill:NonPlated,1,2,NPTH", "drill_npth"),
    ("proj-NPTH.drl", "exc_x2:NonPlated,1,2,NPTH", "drill_npth"),
    # --- KiCad với đuôi Protel và tên kiểu cũ (dấu chấm)
    ("proj-F_Cu.gtl", "cu", "top_copper"), ("proj-Edge_Cuts.gm1", "outline", "outline"),
    ("proj-F_SilkS.gto", "silk", "top_silk"), ("proj-In1_Cu.g2", "cu", "inner_copper"),
    ("proj-B_Mask.gbs", "pads", "bottom_mask"), ("proj-F.Cu.gbr", "cu", "top_copper"),
    ("proj-Edge.Cuts.gbr", "outline", "outline"), ("proj-F.SilkS.gbr", "silk", "top_silk"),
    ("proj-B.Mask.gbr", "pads", "bottom_mask"), ("proj-B.Paste.gbr", "pads", "bottom_paste"),
    # --- Gerber X2 (tên vô nghĩa, nội dung quyết định)
    ("l1.gbr", "x2:Copper,L1,Top,Signal", "top_copper"), ("l4.gbr", "x2:Copper,L4,Bot,Signal", "bottom_copper"),
    ("l2.gbr", "x2:Copper,L2,Inr,Plane", "inner_copper"), ("a.gbr", "x2:Soldermask,Top", "top_mask"),
    ("b.gbr", "x2:Soldermask,Bot", "bottom_mask"), ("c.gbr", "x2:Legend,Top", "top_silk"),
    ("d.gbr", "x2:Paste,Bot", "bottom_paste"), ("e.gbr", "x2:Profile,NP", "outline"),
    ("f.gbr", "x2:Drillmap", "drill_map"), ("g.gbr", "x2:AssemblyDrawing,Top", "top_assembly"),
    ("h.gbr", "x2:FabricationDrawing", "mechanical"), ("k.gbr", "x2:Keep-out,Top", "mechanical"),
    ("m.gbr", "x2:Glue,Bot", "bottom_glue"), ("n.gbr", "g04x2:Copper,L2,Bot,Signal", "bottom_copper"),
    ("comp.gbr", "x2:Component,L1,Top", "top_assembly"),
    ("p.drl", "exc_x2:Plated,1,2,PTH", "drill_pth"), ("q.drl", "exc_x2:NonPlated,1,2,NPTH", "drill_npth"),
    ("r.drl", "exc_x2:MixedPlating,1,2", "drill"),
    # --- Altium Designer
    ("PCB1.GTL", "cu", "top_copper"), ("PCB1.GBL", "cu", "bottom_copper"), ("PCB1.GTO", "silk", "top_silk"),
    ("PCB1.GBO", "silk", "bottom_silk"), ("PCB1.GTS", "pads", "top_mask"), ("PCB1.GBS", "pads", "bottom_mask"),
    ("PCB1.GTP", "pads", "top_paste"), ("PCB1.GBP", "pads", "bottom_paste"), ("PCB1.GKO", "outline", "outline"),
    ("PCB1.GM1", "outline", "outline"), ("PCB1.GM2", "frame", "mechanical"), ("PCB1.GM13", "frame", "mechanical"),
    ("PCB1.GM32", "silk", "mechanical"), ("PCB1.G1", "cu", "inner_copper"), ("PCB1.G2", "cu", "inner_copper"),
    ("PCB1.GP1", "cu", "inner_copper"), ("PCB1.GP2", "cu", "inner_copper"), ("PCB1.GD1", "drillmap", "drill_map"),
    ("PCB1.GG1", "drillmap", "drill_map"), ("PCB1.GPT", "pads", "mechanical"), ("PCB1.GPB", "pads", "mechanical"),
    ("PCB1.TXT", "exc_inch", "drill"), ("PCB1-RoundHoles.TXT", "exc_inch", "drill"),
    ("PCB1-SlotHoles.TXT", "exc_inch", "drill"), ("PCB1-Plated.TXT", "exc_alt_pth", "drill_pth"),
    ("PCB1-NonPlated.TXT", "exc_alt_npth", "drill_npth"), ("PCB1.TXT", "exc_alt_pth", "drill_pth"),
    ("PCB1 .TXT", "exc_alt_npth", "drill_npth"), ("PCB1-mixed.TXT", "exc_alt_mixed", "drill"),
    ("PCB1.DRL", "bin", "unknown"), ("Pick Place for PCB1.txt", "pnp_altium", "pnp"),
    ("PCB1.REP", "text", "doc"), ("PCB1.EXTREP", "text", "doc"), ("PCB1.apr", "text", "doc"),
    ("PCB1.DRR", "text", "doc"), ("PCB1.LDP", "text", "doc"), ("Status Report.Txt", "text", "doc"),
    ("Bill of Materials-PCB1.csv", "bom_altium", "bom"), ("PCB1.IPC", "ipc356", "netlist"),
    ("PCB1.GBR", "x2:Copper,L1,Top,Signal", "top_copper"),
    # --- Eagle / Fusion
    ("board.cmp", "cu", "top_copper"), ("board.sol", "cu", "bottom_copper"), ("board.stc", "pads", "top_mask"),
    ("board.sts", "pads", "bottom_mask"), ("board.plc", "silk", "top_silk"), ("board.pls", "silk", "bottom_silk"),
    ("board.crc", "pads", "top_paste"), ("board.crs", "pads", "bottom_paste"), ("board.dim", "outline", "outline"),
    ("board.gml", "outline", "outline"), ("board.drd", "exc_eagle", "drill"), ("board.xln", "exc_eagle", "drill"),
    ("board.dri", "text", "doc"), ("board.gpi", "text", "doc"), ("board.ly2", "cu", "inner_copper"),
    ("board.ly15", "cu", "inner_copper"), ("board.mil", "outline", "outline"),
    ("copper_top.gbr", "cu", "top_copper"), ("copper_bottom.gbr", "cu", "bottom_copper"),
    ("copper_l2.gbr", "cu", "inner_copper"), ("soldermask_top.gbr", "pads", "top_mask"),
    ("soldermask_bottom.gbr", "pads", "bottom_mask"), ("silkscreen_top.gbr", "silk", "top_silk"),
    ("silkscreen_bottom.gbr", "silk", "bottom_silk"), ("solderpaste_top.gbr", "pads", "top_paste"),
    ("solderpaste_bottom.gbr", "pads", "bottom_paste"), ("profile.gbr", "outline", "outline"),
    ("drill_1_16.xln", "exc_eagle", "drill"), ("gerber_job.gbrjob", "gbrjob", "doc"),
    ("board.GTL", "in:Copper Top", "top_copper"), ("1.gbr", "in:Soldermask Bottom", "bottom_mask"),
    ("2.gbr", "in:Profile", "outline"), ("3.gbr", "in:Silkscreen Top", "top_silk"),
    ("board.mnt", "mnt", "pnp"), ("board.mnb", "mnt", "pnp"),
    # --- OrCAD / Allegro
    ("TOP.art", "cu", "top_copper"), ("BOTTOM.art", "cu", "bottom_copper"), ("L2_GND.art", "cu", "inner_copper"),
    ("L3_PWR.art", "cu", "inner_copper"), ("GND.art", "cu", "inner_copper"), ("VCC.art", "cu", "inner_copper"),
    ("SMT.art", "pads", "top_mask"), ("SMB.art", "pads", "bottom_mask"), ("SST.art", "silk", "top_silk"),
    ("SSB.art", "silk", "bottom_silk"), ("SPT.art", "pads", "top_paste"), ("SPB.art", "pads", "bottom_paste"),
    ("PASTE_TOP.art", "pads", "top_paste"), ("PASTEMASK_BOTTOM.art", "pads", "bottom_paste"),
    ("SOLDERMASK_TOP.art", "pads", "top_mask"), ("SILKSCREEN_BOTTOM.art", "silk", "bottom_silk"),
    ("ASSEMBLY_TOP.art", "silk", "top_assembly"), ("ASSY_BOT.art", "silk", "bottom_assembly"),
    ("FAB.art", "drillmap", "mechanical"), ("FABRICATION.art", "drillmap", "mechanical"),
    ("DRILL.art", "drillmap", "drill_map"), ("OUTLINE.art", "outline", "outline"),
    ("BOARD_OUTLINE.art", "outline", "outline"),
    ("design-1-4.drl", "exc_allegro", "drill_pth"), ("design-1-4-np.drl", "exc_allegro_np", "drill_npth"),
    ("design.tap", "exc_allegro", "drill_pth"), ("nc_param.txt", "param", "doc"), ("art_param.txt", "param", "doc"),
    ("design.rou", "exc_rout", "rout"), ("ncdrill.log", "text", "doc"),
    # --- PADS / Xpedition
    ("art001.pho", "cu", "top_copper"), ("drl001.drl", "exc", "drill"), ("Top.pho", "cu", "top_copper"),
    ("SolderMaskTop.pho", "pads", "top_mask"), ("SilkscreenTop.pho", "silk", "top_silk"),
    ("PasteMaskBottom.pho", "pads", "bottom_paste"), ("DrillDrawing.pho", "drillmap", "drill_map"),
    ("BoardOutline.pho", "outline", "outline"), ("art_top.gbr", "cu", "top_copper"),
    ("soldermask_top.gdo", "pads", "top_mask"), ("drill_drawing.gbr", "drillmap", "drill_map"),
    ("EtchLayer1Top.gdo", "cu", "top_copper"), ("EtchLayer4Bottom.gdo", "cu", "bottom_copper"),
    ("EtchLayer2.gdo", "cu", "inner_copper"),
    # --- Proteus
    ("CADCAM Top Copper.GBR", "cu", "top_copper"), ("CADCAM Bottom Copper.GBR", "cu", "bottom_copper"),
    ("CADCAM Top Silk Screen.GBR", "silk", "top_silk"), ("CADCAM Top Solder Resist.GBR", "pads", "top_mask"),
    ("CADCAM Bottom Solder Resist.GBR", "pads", "bottom_mask"), ("CADCAM Top SMT Paste.GBR", "pads", "top_paste"),
    ("CADCAM Mechanical 1.GBR", "outline", "outline"), ("CADCAM Inner 1.GBR", "cu", "inner_copper"),
    ("CADCAM Drill.TXT", "exc", "drill"), ("CADCAM READ-ME.TXT", "text", "doc"),
    # --- EasyEDA / JLCPCB
    ("Gerber_TopLayer.GTL", "cu", "top_copper"), ("Gerber_BottomLayer.GBL", "cu", "bottom_copper"),
    ("Gerber_TopSilkscreenLayer.GTO", "silk", "top_silk"), ("Gerber_BottomSilkscreenLayer.GBO", "silk", "bottom_silk"),
    ("Gerber_TopSolderMaskLayer.GTS", "pads", "top_mask"), ("Gerber_BottomSolderMaskLayer.GBS", "pads", "bottom_mask"),
    ("Gerber_TopPasteMaskLayer.GTP", "pads", "top_paste"), ("Gerber_BottomPasteMaskLayer.GBP", "pads", "bottom_paste"),
    ("Gerber_BoardOutlineLayer.GKO", "outline", "outline"), ("Gerber_InnerLayer1.G1", "cu", "inner_copper"),
    ("Gerber_Inner2.G2", "cu", "inner_copper"), ("Gerber_DrillDrawingLayer.GDD", "drillmap", "drill_map"),
    ("Gerber_DocumentLayer.GDL", "silk", "mechanical"), ("Gerber_MechanicalLayer.GME", "frame", "mechanical"),
    ("Drill_PTH_Through.DRL", "exc", "drill_pth"), ("Drill_NPTH_Through.DRL", "exc", "drill_npth"),
    ("Drill_PTH_Through_Via.DRL", "exc_via", "drill_pth"), ("How-to-order-PCB.txt", "text", "doc"),
    ("PickAndPlace_PCB1_2023-03-01.csv", "pnp_easyeda", "pnp"), ("BOM_PCB1_2023-03-01.csv", "bom_jlc", "bom"),
    ("1.gbr", "lname:TopLayer", "top_copper"), ("3.ger", "lname:BottomSilkscreenLayer", "bottom_silk"),
    ("4.gbr", "lname:TopPasteMaskLayer", "top_paste"), ("5.gbr", "lname:BoardOutlineLayer", "outline"),
    ("CPL.csv", "pnp_jlc", "pnp"), ("BOM.csv", "bom_jlc", "bom"),
    # --- DipTrace / Pulsonix / Zuken / khác
    ("Top.gbr", "cu", "top_copper"), ("Bottom.gbr", "cu", "bottom_copper"), ("TopMask.gbr", "pads", "top_mask"),
    ("BottomMask.gbr", "pads", "bottom_mask"), ("TopSilk.gbr", "silk", "top_silk"), ("BottomPaste.gbr", "pads", "bottom_paste"),
    ("BoardOutline.gbr", "outline", "outline"), ("TopAssy.gbr", "silk", "top_assembly"), ("Through.drl", "exc", "drill"),
    ("proj - Top Copper.gbr", "cu", "top_copper"), ("proj - Top Silkscreen.gbr", "silk", "top_silk"),
    ("proj - Top Solder Resist.gbr", "pads", "top_mask"), ("proj - Top Paste Mask.gbr", "pads", "top_paste"),
    ("proj - Board Outline.gbr", "outline", "outline"), ("proj - Drill Data - [Through Hole].drl", "exc", "drill"),
    ("proj - Drill Data - [Through Hole] (Unplated).drl", "exc", "drill_npth"),
    ("L01_TOP.gbr", "cu", "top_copper"), ("L04_BOTTOM.gbr", "cu", "bottom_copper"), ("L02_GND.gbr", "cu", "inner_copper"),
    ("SR_TOP.gbr", "pads", "top_mask"), ("SR_BOT.gbr", "pads", "bottom_mask"), ("MK_TOP.gbr", "silk", "top_silk"),
    ("SYMBOL_MARK_BOTTOM.gbr", "silk", "bottom_silk"), ("METAL_MASK_TOP.gbr", "pads", "top_paste"),
    ("board.top", "cu", "top_copper"), ("board.bot", "cu", "bottom_copper"), ("board.smt", "pads", "top_mask"),
    ("board.smb", "pads", "bottom_mask"), ("board.sst", "silk", "top_silk"), ("board.ssb", "silk", "bottom_silk"),
    ("board.spt", "pads", "top_paste"), ("board.spb", "pads", "bottom_paste"), ("board.oln", "outline", "outline"),
    ("board.xnc", "exc", "drill"), ("board.ncd", "exc", "drill"), ("tCream.gbr", "pads", "top_paste"),
    ("bStop.gbr", "pads", "bottom_mask"), ("tPlace.gbr", "silk", "top_silk"), ("Dimension.gbr", "outline", "outline"),
    ("tDocu.gbr", "silk", "top_assembly"),
    # --- tiếng Trung / tiếng Việt / tiếng Đức
    ("顶层.gbr", "cu", "top_copper"), ("底层.gbr", "cu", "bottom_copper"), ("顶层阻焊.gbr", "pads", "top_mask"),
    ("底层阻焊.gbr", "pads", "bottom_mask"), ("顶层丝印.gbr", "silk", "top_silk"), ("钢网顶层.gbr", "pads", "top_paste"),
    ("外形.gbr", "outline", "outline"), ("钻孔.drl", "exc", "drill"), ("坐标文件.csv", "pnp_jlc", "pnp"),
    ("物料清单.csv", "bom_jlc", "bom"), ("非金属化孔.drl", "exc", "drill_npth"), ("金属化孔.drl", "exc", "drill_pth"),
    ("内层1.gbr", "cu", "inner_copper"), ("底层丝印.gbr", "silk", "bottom_silk"),
    ("Mặt trên - đồng.gbr", "cu", "top_copper"), ("Lop dong mat duoi.gbr", "cu", "bottom_copper"),
    ("Phủ xanh mặt trên.gbr", "pads", "top_mask"), ("In lụa mặt trên.gbr", "silk", "top_silk"),
    ("Kem hàn mặt trên.gbr", "pads", "top_paste"), ("Đường viền.gbr", "outline", "outline"),
    ("Lỗ khoan.drl", "exc", "drill"), ("Khoan không mạ.drl", "exc", "drill_npth"),
    ("Toạ độ linh kiện.csv", "pnp_jlc", "pnp"),
    ("Kupfer_oben.gbr", "cu", "top_copper"), ("Loetstopp_unten.gbr", "pads", "bottom_mask"),
    ("Bestueckungsdruck_oben.gbr", "silk", "top_silk"), ("Kontur.gbr", "outline", "outline"),
    # --- chữ hoa/thường, khoảng trắng, phiên bản, thư mục con
    ("PCB_REV3.GTL", "cu", "top_copper"), ("board_v2.gbl", "cu", "bottom_copper"), ("BOARD.gtl", "cu", "top_copper"),
    ("my board - top copper (rev 2).gbr", "cu", "top_copper"), ("Top Layer.gbr", "cu", "top_copper"),
    ("TOP LAYER_v1.2.GBR", "cu", "top_copper"), ("Bottom Layer.gbr", "cu", "bottom_copper"),
    ("Top Overlay.gbr", "silk", "top_silk"), ("Bottom Overlay.gbr", "silk", "bottom_silk"),
    ("Top Solder.gbr", "pads", "top_mask"), ("Bottom Solder.gbr", "pads", "bottom_mask"),
    ("Top Paste.gbr", "pads", "top_paste"), ("Keep-Out Layer.gbr", "outline", "outline"),
    ("Mechanical 1.gbr", "outline", "outline"), ("Mechanical 13.gbr", "frame", "mechanical"),
    ("Top Assembly.gbr", "silk", "top_assembly"), ("Bottom Assembly.gbr", "silk", "bottom_assembly"),
    ("Drill Drawing.gbr", "drillmap", "drill_map"), ("Drill Guide.gbr", "drillmap", "drill_map"),
    ("Fab Drawing.gbr", "drillmap", "mechanical"), ("Component Side.gbr", "cu", "top_copper"),
    ("Solder Side.gbr", "cu", "bottom_copper"), ("board-top-legend.gbr", "silk", "top_silk"),
    ("board_front_soldermask.gbr", "pads", "top_mask"), ("board_back_copper.gbr", "cu", "bottom_copper"),
    ("TopLayer_v3.ger", "cu", "top_copper"), ("panel_top_paste.gbr", "pads", "top_paste"),
    ("silkscreen.gbr", "silk", "top_silk"), ("soldermask.gbr", "pads", "top_mask"),
    ("Silk Screen Top.gbr", "silk", "top_silk"), ("stencil_top.gbr", "pads", "top_paste"),
    ("TOP_STENCIL.gbr", "pads", "top_paste"), ("V-CUT.gbr", "outline", "mechanical"),
    # --- nội dung quyết định khi tên/đuôi mơ hồ
    ("x.gbr", "tiny", "unknown"), ("board.pho", "outline", "outline"), ("layer.ger", "outline", "outline"),
    ("drill.gbr", "gdrill", "drill"), ("holes.gbr", "gdrill", "drill"), ("drill.art", "drillmap", "drill_map"),
    ("data.txt", "exc", "drill"), ("data.dat", "exc", "drill"), ("noname", "exc", "drill"),
    ("pos.txt", "pnp_kicad_csv", "pnp"), ("centroid.txt", "pnp_jlc", "pnp"), ("xy.txt", "pnp_jlc", "pnp"),
    ("pick_place.csv", "pnp_odd", "pnp"), ("parts.txt", "bom_altium", "bom"), ("netlist.txt", "ipc356", "netlist"),
    ("board.ipc", "ipc356", "netlist"),
    # --- không phải Gerber
    ("readme.txt", "text", "doc"), ("README", "text", "doc"), ("README.md", "text", "doc"), ("notes.txt", "text", "doc"),
    ("order.pdf", "pdf", "doc"), ("board.png", "png", "photo"), ("IMG_2034.JPG", "jpg", "photo"),
    ("board.dxf", "dxf", "doc"), ("board.step", "text", "doc"), ("proj.kicad_pcb", "text", "doc"),
    ("random.bin", "bin", "unknown"), ("proj.rar", "bin", "unknown"), ("empty.gbr", "empty", "unknown"),
    ("PCB1.PcbDoc", "bin", "doc"),
    # --- vòng 3: X2 ưu tiên hơn tên/đuôi
    ("TopCase-F_Silks.gbr", "x2:Copper,L2,Bot", "bottom_copper"), ("whatever.GTL", "x2:Legend,Top", "top_silk"),
    ("k1.gbr", "x2out:Keep-out,Top", "outline"), ("prof.gbr", "x2out:Profile,P", "outline"),
    ("prof2.GTL", "x2out:Profile,NP", "outline"), ("proj-Dwgs_User.gbr", "g04other:User", "mechanical"),
    ("proj-Cmts_User.gbr", "g04other:Comment", "mechanical"), ("o.gbr", "x2frame:Other,Mechanical 13", "mechanical"),
    ("TopCase.GTO", "x2silk:AssemblyDrawing,Bot", "bottom_assembly"), ("fab.gbr", "x2silk:FabricationDrawing", "mechanical"),
    ("comp2.gbr", "x2pads:Component,L2,Bot", "bottom_assembly"), ("Outline_v2-F_Cu.gbr", "x2:Copper,L1,Top", "top_copper"),
    # --- khoan: Gerber đuôi .drl/.txt và Excellon đuôi .gbr
    ("board.drl", "gdrill", "drill"), ("board-NPTH.drl", "gdrill", "drill_npth"), ("board-PTH.drl", "gdrill", "drill_pth"),
    ("holes.txt", "gdrill", "drill"), ("PCB1.TXT", "gdrill", "drill"), ("drill.nc", "gdrill", "drill"),
    ("board-drill.gbr", "exc", "drill"), ("NPTH.gbr", "exc", "drill_npth"), ("drill.ger", "exc", "drill"),
    ("PCB1.GTL", "exc", "drill"), ("board.gbr", "exc_nom48", "drill"),
    # --- tên dự án chứa từ khóa lớp
    ("TopCase-F_Cu.gbr", "cu", "top_copper"), ("TopCase-B_Cu.gbr", "cu", "bottom_copper"),
    ("TopCase.GBL", "cu", "bottom_copper"), ("TopCase.GBO", "silk", "bottom_silk"), ("MaskTester.GTL", "cu", "top_copper"),
    ("MaskTester-B_Mask.gbr", "pads", "bottom_mask"), ("Outline_v2.GTL", "cu", "top_copper"),
    ("Outline_v2.GKO", "outline", "outline"), ("drill_jig.GTL", "cu", "top_copper"), ("drill_jig.drl", "exc", "drill"),
    ("drill_jig-NPTH.drl", "exc", "drill_npth"), ("paste_board.GBS", "pads", "bottom_mask"),
    ("paste_board-F_Cu.gbr", "cu", "top_copper"), ("MaskTester_top_copper.gbr", "cu", "top_copper"),
    ("TopCase_bottom_silk.gbr", "silk", "bottom_silk"), ("Outline_v2_top_paste.gbr", "pads", "top_paste"),
    ("drill_jig_top_mask.gbr", "pads", "top_mask"), ("paste_board_bottom_copper.gbr", "cu", "bottom_copper"),
    ("drill_jig - Top Layer.gbr", "cu", "top_copper"), ("TopCase - Bottom Solder.gbr", "pads", "bottom_mask"),
    ("paste_board - Board Outline.gbr", "outline", "outline"), ("SilkTest.GTS", "pads", "top_mask"),
    ("CopperTop.GBP", "pads", "bottom_paste"), ("TopCase_drill.gbr", "gdrill", "drill"),
    # --- PnP / BOM
    ("CPL_PCB1.csv", "pnp_jlc", "pnp"), ("BOM_PCB1.csv", "bom_jlc", "bom"), ("proj-bom.csv", "bom_kicad", "bom"),
    ("pos.csv", "pnp_utf8bom", "pnp"), ("bom.csv", "bom_utf8bom", "bom"), ("BOM.csv", "bom_layer", "bom"),
    ("assembly.csv", "bom_layer", "bom"), ("Pick Place for PCB1.txt", "pnp_altium", "pnp"), ("坐标.csv", "pnp_gbk", "pnp"),
    # --- file rác / rỗng / hỏng / báo cáo
    ("__MACOSX/._board.GTL", "applefork", "unknown"), (".DS_Store", "applefork", "unknown"),
    ("board.GTL", "zero", "unknown"), ("board.GBL", "trunc", "bottom_copper"), ("PCB1.EXTREP", "text", "doc"),
    ("PCB1.DRR", "text", "doc"), ("board.dri", "text", "doc"), ("board.gpi", "text", "doc"),
    ("proj-drl.rpt", "text", "doc"), ("CADCAM READ-ME.TXT", "text", "doc"), ("Status Report.Txt", "text", "doc"),
    # --- vòng 4: Eagle CAM, PnP không tiêu đề, khoan rỗng, mã hoá, đuôi khác
    ("copper_top.gbr", "cu", "top_copper"), ("copper_bottom.gbr", "cu", "bottom_copper"),
    ("soldermask_top.gbr", "pads", "top_mask"), ("CAMOutputs/DrillFiles/drill_1_16.xln", "exc", "drill"),
    ("CAMOutputs/Assembly/PnP_board_front.txt", "mnt", "pnp"), ("CAMOutputs/Assembly/PnP_board_back.txt", "mnt", "pnp"),
    ("mountsmd.txt", "mnt", "pnp"), ("proj-NPTH.drl", "exc_empty", "drill_npth"), ("proj-PTH.drl", "exc_empty", "drill_pth"),
    ("Gerber_Drill_PTH.DRL", "exc", "drill_pth"), ("Gerber_Drill_NPTH.DRL", "exc", "drill_npth"),
    ("PickAndPlace.txt", "pnp_tab", "pnp"), ("parts.csv", "bom_semicolon", "bom"), ("BOM.txt", "bom_plain", "bom"),
    ("placement.csv", "pnp_junk_head", "pnp"), ("坐标文件.csv", "pnp_cn", "pnp"), ("proj-bottom.pos", "pos_empty", "pnp"),
    ("board.GTL", "cu_crlf", "top_copper"), ("board.GBL", "cu_bom", "bottom_copper"), ("board.GTO", "silk_utf16", "top_silk"),
    ("art_param.txt", "param", "doc"), ("nc_param.txt", "param", "doc"), ("ncdrill.log", "text", "doc"),
    ("board.GP1", "cu", "inner_copper"), ("board.G1", "cu", "inner_copper"), ("board.GM2", "frame", "mechanical"),
    ("PCB1.GPT", "pads", "mechanical"), ("board.GML", "outline", "outline"), ("Altium BOM.csv", "bom_altium", "bom"),
    ("proj-F_Courtyard.gbr", "silk", "top_assembly"), ("proj-In1_Cu.gbr", "cu", "inner_copper"),
    ("proj-User_1.gbr", "frame", "mechanical"), ("proj-Margin.gbr", "frame", "mechanical"),
    ("board.GTL.bak", "cu", "unknown"), ("Top Copper (Paste).gbr", "pads", "top_paste"),
    ("board_TOP.gbr", "cu", "top_copper"), ("board_BOT.gbr", "cu", "bottom_copper"),
    ("BOARD-TOP-SOLDERMASK.GBR", "pads", "top_mask"), ("routing.gbr", "outline", "outline"),
    ("outline.drl", "exc_rout", "rout"), ("board.rou", "exc_rout", "rout"),
    # --- vòng 5: tên dự án dạng từ ghép CamelCase, ngày tháng, tiếng Việt không dấu
    ("EdgeLight_Top.gbr", "cu", "top_copper"), ("EdgeLight_Bottom.gbr", "cu", "bottom_copper"),
    ("EdgeLight.GKO", "outline", "outline"), ("BottomPanel_top_silk.gbr", "silk", "top_silk"),
    ("SilkPrinter-Top.gbr", "cu", "top_copper"), ("ProfileMeter_Top.gbr", "cu", "top_copper"),
    ("PasteDispenser-B_Cu.gbr", "cu", "bottom_copper"), ("HoleSensor_TopMask.gbr", "pads", "top_mask"),
    ("DrillPress_Top.gbr", "cu", "top_copper"), ("Top_Case_Bottom.gbr", "cu", "bottom_copper"),
    ("board_2023-03-01_TOP.gbr", "cu", "top_copper"), ("PCB_20230301.GTL", "cu", "top_copper"),
    ("Phu xanh mat tren.gbr", "pads", "top_mask"), ("Lop dong mat tren.gbr", "cu", "top_copper"),
    ("Luoi in kem mat duoi.gbr", "pads", "bottom_paste"), ("Mat na han tren.gbr", "pads", "top_mask"),
    ("Top Pad Master.gbr", "pads", "mechanical"), ("Internal Plane 1.gbr", "cu", "inner_copper"),
    ("Mid-Layer 1.gbr", "cu", "inner_copper"), ("Signal Layer 2.gbr", "cu", "inner_copper"),
    # --- vòng 6: bảng tiêu đề tiếng Trung/Nhật (UTF-8, GBK, Shift-JIS), CSV kiểu châu Âu, khoan X2 đuôi lạ
    ("data1.csv", "pnp_cn_mm", "pnp"), ("data2.csv", "pnp_cn_gbk", "pnp"), ("部品配置.csv", "pnp_jp_sjis", "pnp"),
    ("data3.csv", "bom_cn", "bom"), ("bom.csv", "bom_cp1252", "bom"), ("pnp.csv", "pnp_eu", "pnp"),
    ("board-PTH.txt", "x2drill:Plated,1,2,PTH,Drill", "drill_pth"),
    ("board-NPTH.gbr", "exc_x2:NonPlated,1,2,NPTH", "drill_npth"), ("board.GTP", "empty", "top_paste"),
    ("TOP.pho", "cu", "top_copper"), ("SMT.pho", "pads", "top_mask"), ("Drill Symbols.gbr", "drillmap", "drill_map"),
    ("ncdrill-1-4.drl", "exc", "drill"),
]

# ---------------------------------------------------------------- bộ file (ngữ cảnh)
BUNDLES: dict[str, list[tuple[str, str, str]]] = {
    "altium_gko_inset_gm1_edge": [
        ("PCB1.GTL", "cu", "top_copper"), ("PCB1.GBL", "cu", "bottom_copper"),
        ("PCB1.GKO", "outline_inset:1.0", "mechanical"), ("PCB1.GM1", "outline", "outline"),
        ("PCB1.GM13", "frame", "mechanical"), ("PCB1.TXT", "exc_alt_pth", "drill_pth")],
    "altium_gko_edge_gm1_frame": [
        ("PCB1.GTL", "cu", "top_copper"), ("PCB1.GKO", "outline", "outline"), ("PCB1.GM1", "frame", "mechanical"),
        ("PCB1.GD1", "drillmap", "drill_map"), ("PCB1.GG1", "drillmap", "drill_map")],
    "altium_empty_gko": [
        ("PCB1.GTL", "cu", "top_copper"), ("PCB1.GKO", "empty", "mechanical"), ("PCB1.GM1", "outline", "outline")],
    "altium_two_txt": [
        ("PCB1-RoundHoles.TXT", "exc_alt_pth", "drill_pth"), ("PCB1-SlotHoles.TXT", "exc_alt_pth", "drill_pth"),
        ("PCB1.GTL", "cu", "top_copper"), ("PCB1.GKO", "outline", "outline")],
    "kicad_old_drill_pair": [
        ("proj.drl", "exc", "drill_pth"), ("proj-NPTH.drl", "exc", "drill_npth"),
        ("proj-F_Cu.gtl", "cu", "top_copper"), ("proj-Edge_Cuts.gm1", "outline", "outline")],
    "kicad_full": [
        ("proj-F_Cu.gbr", "g04x2:Copper,L1,Top", "top_copper"), ("proj-B_Cu.gbr", "g04x2:Copper,L2,Bot", "bottom_copper"),
        ("proj-Edge_Cuts.gbr", "x2:Profile,NP", "outline"), ("proj-User_Drawings.gbr", "frame", "mechanical"),
        ("proj-F_Fab.gbr", "silk", "top_assembly"), ("proj-PTH.drl", "exc_x2:Plated,1,2,PTH", "drill_pth"),
        ("proj-NPTH.drl", "exc_x2:NonPlated,1,2,NPTH", "drill_npth"),
        ("proj-NPTH-drl_map.gbr", "x2:Drillmap", "drill_map"), ("proj-job.gbrjob", "gbrjob", "doc")],
    "pads_numbered": [
        ("art001.pho", "cu", "top_copper"), ("art002.pho", "cu", "inner_copper"), ("art003.pho", "cu", "inner_copper"),
        ("art004.pho", "cu", "bottom_copper"), ("drl001.drl", "exc", "drill")],
    "numbered_two": [("L1.gbr", "cu", "top_copper"), ("L2.gbr", "cu", "bottom_copper"), ("L3.gbr", "outline", "outline")],
    "allegro_4l": [
        ("TOP.art", "cu", "top_copper"), ("L2.art", "cu", "inner_copper"), ("L3.art", "cu", "inner_copper"),
        ("BOTTOM.art", "cu", "bottom_copper"), ("OUTLINE.art", "outline", "outline"), ("DRILL.art", "drillmap", "drill_map"),
        ("design-1-4.drl", "exc_allegro", "drill_pth"), ("design-1-4-np.drl", "exc_allegro_np", "drill_npth")],
    "revisions": [
        ("board.GTL", "cu", "duplicate"), ("board_v2.GTL", "cu", "top_copper"),
        ("board_rev2.GBL", "cu", "duplicate"), ("board_rev3.GBL", "cu", "bottom_copper"),
        ("board_v2.GKO", "outline", "outline")],
    "copies_in_subfolders": [
        ("a/board.GTL", "cu", "top_copper"), ("b/board.GTL", "cu", "duplicate"), ("a/board.GKO", "outline", "outline"),
        ("a/pos.csv", "pnp_jlc", "pnp"), ("b/pos.csv", "pnp_jlc", "duplicate")],
    "unnamed_outline_by_content": [
        ("top.pho", "cu", "top_copper"), ("bottom.pho", "cu", "bottom_copper"), ("board.pho", "outline", "outline")],
    "easyeda_full": [
        ("Gerber_TopLayer.GTL", "cu", "top_copper"), ("Gerber_BottomLayer.GBL", "cu", "bottom_copper"),
        ("Gerber_BoardOutlineLayer.GKO", "outline", "outline"), ("Gerber_TopPasteMaskLayer.GTP", "pads", "top_paste"),
        ("Drill_PTH_Through.DRL", "exc", "drill_pth"), ("Drill_PTH_Through_Via.DRL", "exc_via", "drill_pth"),
        ("Drill_NPTH_Through.DRL", "exc", "drill_npth"), ("Gerber_DrillDrawingLayer.GDD", "drillmap", "drill_map"),
        ("How-to-order-PCB.txt", "text", "doc"), ("Gerber_MechanicalLayer.GME", "frame", "mechanical")],
    "kicad_gm1_and_user": [
        ("proj-Edge_Cuts.gm1", "outline", "outline"), ("proj-Dwgs_User.gbr", "frame", "mechanical"),
        ("proj-F_Cu.gtl", "cu", "top_copper")],
    "pnp_top_bottom": [("proj-top-pos.csv", "pnp_top", "pnp"), ("proj-bottom-pos.csv", "pnp_bot", "pnp"),
                       ("proj-F_Cu.gbr", "cu", "top_copper")],
    "pnp_same_twice": [("proj-all-pos.csv", "pnp_kicad_csv", "pnp"), ("proj-all-pos.txt", "pnp_kicad_csv", "duplicate")],
    "bom_and_pnp": [("PCB1-BOM.csv", "bom_layer", "bom"), ("PCB1-PnP.csv", "pnp_jlc", "pnp")],
    "case_dupe": [("a/board.GTL", "cu", "top_copper"), ("b/board.gtl", "cu", "duplicate")],
    "prefix_drill_jig": [
        ("drill_jig_Top.gbr", "cu", "top_copper"), ("drill_jig_Bottom.gbr", "cu", "bottom_copper"),
        ("drill_jig_Outline.gbr", "outline", "outline"), ("drill_jig_Drill.drl", "exc", "drill"),
        ("drill_jig_TopMask.gbr", "pads", "top_mask")],
    "prefix_paste_board": [
        ("paste_board_Top.gbr", "cu", "top_copper"), ("paste_board_Bottom.gbr", "cu", "bottom_copper"),
        ("paste_board_TopPaste.gbr", "pads", "top_paste"), ("paste_board_Outline.gbr", "outline", "outline")],
    "prefix_topcase": [
        ("TopCase_Bottom.gbr", "cu", "bottom_copper"), ("TopCase_Top.gbr", "cu", "top_copper"),
        ("TopCase_BottomSilk.gbr", "silk", "bottom_silk"), ("TopCase_Outline.gbr", "outline", "outline")],
    "prefix_masktester": [
        ("MaskTester_Top.gbr", "cu", "top_copper"), ("MaskTester_Bottom.gbr", "cu", "bottom_copper"),
        ("MaskTester_Outline.gbr", "outline", "outline"), ("MaskTester.drl", "exc", "drill")],
    "prefix_outline_v2": [
        ("Outline_v2_Top.gbr", "cu", "top_copper"), ("Outline_v2_Bottom.gbr", "cu", "bottom_copper"),
        ("Outline_v2_Edge.gbr", "outline", "outline"), ("Outline_v2_SilkTop.gbr", "silk", "top_silk")],
    "side_prefix_not_project": [
        ("Top Layer.gbr", "cu", "top_copper"), ("Top Overlay.gbr", "silk", "top_silk"),
        ("Top Solder.gbr", "pads", "top_mask"), ("Top Paste.gbr", "pads", "top_paste")],
    "subfolders": [
        ("Gerber/board.GTL", "cu", "top_copper"), ("Gerber/board.GKO", "outline", "outline"),
        ("NC Drill/board.TXT", "exc_alt_pth", "drill_pth"), ("Assembly/Pick Place for board.txt", "pnp_altium", "pnp"),
        ("Assembly/board-BOM.csv", "bom_altium", "bom"), ("__MACOSX/Gerber/._board.GTL", "applefork", "unknown")],
    "eagle_cam": [
        ("CAMOutputs/GerberFiles/copper_top.gbr", "cu", "top_copper"),
        ("CAMOutputs/GerberFiles/copper_bottom.gbr", "cu", "bottom_copper"),
        ("CAMOutputs/GerberFiles/profile.gbr", "outline", "outline"),
        ("CAMOutputs/GerberFiles/silkscreen_top.gbr", "silk", "top_silk"),
        ("CAMOutputs/DrillFiles/drill_1_16.xln", "exc", "drill"), ("CAMOutputs/Assembly/PnP_board_front.txt", "mnt", "pnp"),
        ("CAMOutputs/GerberFiles/gerber_job.gbrjob", "gbrjob", "doc")],
    "same_name_diff_case": [("board.GTL", "cu", "top_copper"), ("board.gtl", "cu", "duplicate"),
                            ("board.GKO", "outline", "outline")],
    "copy_suffix": [("board.GTL", "cu", "top_copper"), ("board (1).GTL", "cu", "duplicate")],
    "kicad_empty_bottom_pos": [("proj-top.pos", "pnp_kicad_pos", "pnp"), ("proj-bottom.pos", "pos_empty", "pnp")],
    "prefix_edgelight": [
        ("EdgeLight_Top.gbr", "cu", "top_copper"), ("EdgeLight_Bottom.gbr", "cu", "bottom_copper"),
        ("EdgeLight_Outline.gbr", "outline", "outline"), ("EdgeLight_TopSilk.gbr", "silk", "top_silk")],
    "prefix_top_case": [
        ("Top_Case_Top.gbr", "cu", "top_copper"), ("Top_Case_Bottom.gbr", "cu", "bottom_copper"),
        ("Top_Case_Outline.gbr", "outline", "outline"), ("Top_Case_BottomMask.gbr", "pads", "bottom_mask")],
    "prefix_dated": [
        ("board_2023-03-01_TOP.gbr", "cu", "top_copper"), ("board_2023-03-01_BOT.gbr", "cu", "bottom_copper"),
        ("board_2023-03-01_OUTLINE.gbr", "outline", "outline")],
    "top_bottom_all_pos": [("p-top-pos.csv", "pnp_kicad_csv", "pnp"), ("p-bottom-pos.csv", "pnp_jlc", "pnp"),
                           ("p-all-pos.csv", "pnp_altium", "pnp")],
    "named_outline_beats_gko": [
        ("board-Outline.gbr", "outline", "outline"), ("board.GKO", "outline_inset:0.5", "mechanical"),
        ("board.GTL", "cu", "top_copper")],
}


def _write(root: Path, name: str, kind: str) -> Path:
    p = root / name
    p.parent.mkdir(parents=True, exist_ok=True)
    data = make(kind)
    if isinstance(data, str):
        p.write_text(data, encoding="utf-8")
    else:
        p.write_bytes(data)
    return p


def _write_bundle(root: Path, files) -> dict[str, Path]:
    """Ghi bộ file; tên chỉ khác hoa/thường (board.GTL / board.gtl) để ở thư mục con riêng —
    Windows không phân biệt hoa/thường nên ghi chung 1 thư mục thì file sau đè file trước."""
    out, seen = {}, set()
    for name, kind, _ in files:
        key = name.lower()
        d = root / "_dup" if key in seen else root
        seen.add(key)
        out[name] = _write(d, name, kind)
    return out


def evaluate(root: Path) -> tuple[int, int, list[str]]:
    ok = total = 0
    fails: list[str] = []
    for i, (name, kind, want) in enumerate(SINGLE):
        d = root / f"s{i}"
        p = _write(d, name, kind)
        got = identify_layers([p]).get(p, "?")
        total += 1
        if got == want:
            ok += 1
        else:
            fails.append(f"{name} [{kind}] -> {got} (cần {want})")
    for bname, files in BUNDLES.items():
        d = root / f"b_{bname}"
        paths = _write_bundle(d, files)
        roles = identify_layers(list(paths.values()))
        for name, kind, want in files:
            got = roles.get(paths[name], "?")
            total += 1
            if got == want:
                ok += 1
            else:
                fails.append(f"[{bname}] {name} [{kind}] -> {got} (cần {want})")
    return ok, total, fails


# ---------------------------------------------------------------- test
@pytest.mark.parametrize("name,kind,want", SINGLE, ids=[f"{i}-{n}" for i, (n, _, _) in enumerate(SINGLE)])
def test_identify_single(tmp_path, name, kind, want):
    p = _write(tmp_path, name, kind)
    assert identify_layers([p])[p] == want
    if want != "duplicate":
        assert identify_layer(p) == want


@pytest.mark.parametrize("bundle", list(BUNDLES))
def test_identify_bundle(tmp_path, bundle):
    files = BUNDLES[bundle]
    paths = _write_bundle(tmp_path, files)
    roles = identify_layers(list(paths.values()))
    got = {name: roles[p] for name, p in paths.items()}
    assert got == {name: want for name, _, want in files}


def test_identify_accuracy_report(tmp_path, capsys):
    ok, total, fails = evaluate(tmp_path)
    with capsys.disabled():
        print(f"\n[nhan dien Gerber] dung {ok}/{total} ({100.0 * ok / total:.1f}%)")   # ASCII: console Windows cp1252
    assert ok == total, "\n".join(fails)


def test_identify_speed(tmp_path):
    names = [n for n, _, _ in SINGLE[:200]]
    kinds = [k for _, k, _ in SINGLE[:200]]
    files = []
    for i in range(30):
        files.append(_write(tmp_path / f"d{i}", names[i * 6], kinds[i * 6]))
    # một lớp đồng lớn (~2 MB)
    big = tmp_path / "big-F_Cu.gbr"
    big.write_text(_gbr(body_copper() * 400))
    files.append(big)
    t = time.perf_counter()
    identify_layers(files)
    assert time.perf_counter() - t < 0.5


if __name__ == "__main__":
    import sys
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        ok, total, fails = evaluate(Path(td))
    print("\n".join(fails))
    print(f"đúng {ok}/{total} ({100.0 * ok / total:.1f}%)")
    sys.exit(0 if ok == total else 1)
