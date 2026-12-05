"""Test: Gerber %SR% / %LPC%, đọc IPC-2581 và ODB++."""
from pathlib import Path

from smtjig.gerber.board import analyze_board, collect_files, identify_layer
from smtjig.gerber.cad import _unlzw, find_cad_source, load_ipc2581, load_odb
from smtjig.gerber.gerber import parse_gerber_text

HDR = "%FSLAX36Y36*%%MOMM*%"


# ---------------------------------------------------------------- Gerber
def test_step_repeat_panel():
    t = HDR + "%ADD10R,1X2*%%SRX3Y2I10J20*%D10*X0Y0D03*X2000000Y0D03*%SR*%M02*"
    L = parse_gerber_text(t)
    assert L.panel().nx == 3 and L.panel().ny == 2
    assert len(L.to_pads()) == 12
    xs = sorted({round(p.x, 3) for p in L.to_pads()})
    assert xs == [0, 2, 10, 12, 20, 22]
    assert not L.warnings


def test_step_repeat_closed_at_eof():
    L = parse_gerber_text(HDR + "%ADD10C,1*%%SRX2Y1I5J0*%D10*X0Y0D03*M02*")
    assert len(L.to_pads()) == 2


def test_lpc_removes_and_clips_pads():
    t = (HDR + "%ADD10R,1X2*%%ADD11R,3X3*%%ADD12R,4X1*%%ADD13R,2X3*%"
         "D10*X0Y0D03*X5000000Y0D03*"
         "%LPC*%D11*X5000000Y0D03*%LPD*%"          # pad (5,0) bị xóa hẳn
         "D12*X20000000Y0D03*%LPC*%D13*X19000000Y0D03*%LPD*%"   # pad 4x1 bị cắt nửa trái
         "D10*X5000000Y0D03*M02*")                  # pad vẽ SAU vùng clear: vẫn còn
    pads = sorted(parse_gerber_text(t).to_pads(), key=lambda p: (p.x, p.y))
    assert [(round(p.x, 3), round(p.w, 3)) for p in pads] == [(0, 1), (5, 1), (21, 2)]


# ---------------------------------------------------------------- IPC-2581
IPC = """<?xml version="1.0" encoding="UTF-8"?>
<IPC-2581 revision="B" xmlns="http://webstds.ipc.org/2581">
 <Content roleRef="Owner">
  <StepRef name="pcb"/>
  <DictionaryStandard units="MILLIMETER">
   <EntryStandard id="R1"><RectCenter width="1.0" height="0.6"/></EntryStandard>
   <EntryStandard id="C1"><Circle diameter="1.6"/></EntryStandard>
  </DictionaryStandard>
 </Content>
 <Bom name="b"><BomItem OEMDesignNumberRef="RC0603-10K"><RefDes name="R1" packageRef="R0603" layerRef="TOP"/></BomItem></Bom>
 <Ecad name="e">
  <CadHeader units="MILLIMETER"/>
  <CadData>
   <Layer name="TOP" layerFunction="CONDUCTOR" side="TOP"/>
   <Layer name="BOTTOM" layerFunction="CONDUCTOR" side="BOTTOM"/>
   <Layer name="PASTE_TOP" layerFunction="SOLDERPASTE" side="TOP"/>
   <Layer name="DRILL" layerFunction="DRILL" side="ALL"/>
   <Stackup name="s" overallThickness="1.2"/>
   <Step name="pcb">
    <Profile><Polygon>
      <PolyBegin x="100" y="50"/><PolyStepSegment x="150" y="50"/><PolyStepSegment x="150" y="80"/>
      <PolyStepSegment x="100" y="80"/><PolyStepSegment x="100" y="50"/>
    </Polygon></Profile>
    <Package name="R0603" height="0.5"><Outline><Polygon>
      <PolyBegin x="-0.8" y="-0.4"/><PolyStepSegment x="0.8" y="-0.4"/><PolyStepSegment x="0.8" y="0.4"/>
      <PolyStepSegment x="-0.8" y="0.4"/></Polygon></Outline></Package>
    <Package name="CONN"/>
    <Component refDes="R1" packageRef="R0603" layerRef="TOP" mountType="SMT">
      <Xform rotation="90"/><Location x="110" y="60"/></Component>
    <Component refDes="J1" packageRef="CONN" layerRef="BOTTOM" mountType="THMT"><Location x="140" y="70"/></Component>
    <LayerFeature layerRef="PASTE_TOP"><Set>
      <Pad><Xform rotation="90"/><Location x="110" y="59.2"/><StandardPrimitiveRef id="R1"/></Pad>
      <Pad><Xform rotation="90"/><Location x="110" y="60.8"/><StandardPrimitiveRef id="R1"/></Pad>
    </Set></LayerFeature>
    <LayerFeature layerRef="DRILL"><Set>
      <Hole name="h1" diameter="3.2" platingStatus="NONPLATED" x="103" y="53"/>
      <Hole name="h2" diameter="1.0" platingStatus="PLATED" x="140" y="70"/>
    </Set></LayerFeature>
   </Step>
  </CadData>
 </Ecad>
</IPC-2581>
"""


def test_ipc2581(tmp_path):
    f = tmp_path / "board.xml"
    f.write_text(IPC, encoding="utf-8")
    assert identify_layer(f) == "ipc2581"
    r = load_ipc2581(f)
    assert r.thickness == 1.2 and len(r.outline) == 4
    pads = sorted(r.pads, key=lambda p: p.y)
    assert len(pads) == 2 and round(pads[0].w, 3) == 0.6 and round(pads[0].h, 3) == 1.0
    r1 = next(c for c in r.components if c.ref == "R1")
    assert (r1.length, r1.width, r1.height, r1.rotation) == (1.6, 0.8, 0.5, 90.0)
    assert r1.part_number == "RC0603-10K" and r1.dims_source == "cad"
    j1 = next(c for c in r.components if c.ref == "J1")
    assert j1.side == "bottom" and j1.is_tht

    b = analyze_board([f], db=None)
    assert round(b.width, 3) == 50 and round(b.height, 3) == 30 and b.thickness == 1.2
    r1 = next(c for c in b.components if c.ref == "R1")
    assert (round(r1.x, 3), round(r1.y, 3)) == (10, 10) and r1.height == 0.5
    assert any(not h.plated and h.d == 3.2 for h in b.holes)


def test_ipc2581_panel(tmp_path):
    panel = IPC.replace('<StepRef name="pcb"/>', '<StepRef name="panel"/>').replace(
        "</Step>\n  </CadData>",
        '</Step>\n   <Step name="panel"><StepRepeat stepRef="pcb" x="0" y="0" nx="2" ny="1" dx="55" dy="0"'
        ' angle="0" mirror="false"/></Step>\n  </CadData>')
    f = tmp_path / "panel.xml"
    f.write_text(panel, encoding="utf-8")
    r = load_ipc2581(f)
    assert r.panel.nx == 2
    assert sorted(c.ref for c in r.components) == ["J1", "J1_P2", "R1", "R1_P2"]
    assert len(r.pads) == 4


# ---------------------------------------------------------------- ODB++
def _lzw_compress(data: bytes, maxbits: int = 12) -> bytes:
    """Nén kiểu UNIX compress (không dùng mã CLEAR) — chỉ dùng cho test."""
    table = {bytes([i]): i for i in range(256)}
    nxt = 256
    codes: list[int] = []
    w = b""
    for ch in data:
        wc = w + bytes([ch])
        if wc in table:
            w = wc
            continue
        codes.append(table[w])
        if nxt < (1 << maxbits):
            table[wc] = nxt
            nxt += 1
        w = bytes([ch])
    if w:
        codes.append(table[w])
    out = bytearray([0x1F, 0x9D, maxbits])
    width, buf, cnt, group = 9, 0, 0, bytearray()
    for k, c in enumerate(codes):
        buf |= c << cnt
        cnt += width
        while cnt >= 8:
            group.append(buf & 0xFF)
            buf >>= 8
            cnt -= 8
        if width < maxbits and 256 + k > (1 << width) - 1:
            if cnt:                       # đổi độ rộng mã: đệm đủ nhóm 8 mã
                group.append(buf & 0xFF)
                buf = cnt = 0
            while len(group) % width:
                group.append(0)
            out += group
            group = bytearray()
            width += 1
    if cnt:
        group.append(buf & 0xFF)
    out += group
    return bytes(out)


def test_unlzw_matches_system_uncompress(tmp_path):
    import shutil
    import subprocess
    data = ("P 1.0 2.0 0 P 0 0;0=1\n" * 400 + "".join(f"L {i} {i * 2}\n" for i in range(600))).encode()
    z = _lzw_compress(data)
    if shutil.which("uncompress"):
        f = tmp_path / "x.Z"
        f.write_bytes(z)
        sysout = subprocess.run(["uncompress", "-c", str(f)], capture_output=True).stdout
        assert sysout == data            # file .Z tự tạo hợp lệ với công cụ chuẩn
    assert _unlzw(z) == data


def _odb_tree(root: Path, compress_features: bool = False) -> Path:
    def w(rel: str, text: str) -> None:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if compress_features and rel.endswith("features"):
            p.with_name(p.name + ".Z").write_bytes(_lzw_compress(text.encode()))
        else:
            p.write_text(text)
    w("matrix/matrix", """STEP {\n COL=1\n NAME=PCB\n}\n
LAYER {\n ROW=1\n CONTEXT=BOARD\n TYPE=COMPONENT\n NAME=COMP_+_TOP\n}
LAYER {\n ROW=2\n CONTEXT=BOARD\n TYPE=SOLDER_PASTE\n NAME=SPT\n}
LAYER {\n ROW=3\n CONTEXT=BOARD\n TYPE=SIGNAL\n NAME=TOP\n}
LAYER {\n ROW=4\n CONTEXT=BOARD\n TYPE=SIGNAL\n NAME=BOTTOM\n}
LAYER {\n ROW=5\n CONTEXT=BOARD\n TYPE=DRILL\n NAME=DRILL\n}
LAYER {\n ROW=6\n CONTEXT=BOARD\n TYPE=COMPONENT\n NAME=COMP_+_BOT\n}
""")
    w("steps/pcb/profile", "UNITS=MM\nS P 0\nOB 0 0 I\nOS 40 0\nOS 40 25\nOS 0 25\nOE\nSE\n")
    w("steps/pcb/eda/data", "UNITS=MM\nPKG C0805 1.0 -1.2 -0.8 1.2 0.8\nRC -1 -0.625 2 1.25\n"
                            "PIN 1 S -0.9 0 0 E U\n")
    w("steps/pcb/layers/spt/features", "UNITS=MM\n$0 rect1000x1300\n$1 r500\n#\n"
                                       "P 9.1 5 0 P 0 0\nP 10.9 5 0 P 0 0\nP 30 20 1 N 0 0\n"
                                       "S P 0\nOB 20 10 I\nOS 22 10\nOS 22 11\nOS 20 11\nOE\nSE\n")
    w("steps/pcb/layers/drill/features", "UNITS=MM\n@0 .drill\n$0 r3200\n$1 r800\n"
                                         "P 3 3 0 P 0 0;0=1\nP 30 20 1 P 0 0;0=0\n")
    w("steps/pcb/layers/comp_+_top/components",
      "UNITS=MM\n@0 .comp_height\nCMP 0 10 5 90 N C1 CAP_10U ;0=1.1\n")
    w("steps/pcb/layers/comp_+_bot/components", "UNITS=MM\nCMP 0 20 15 0 N C2 CAP\n")
    return root


def test_odb_folder(tmp_path):
    root = _odb_tree(tmp_path / "odbjob", compress_features=True)
    assert find_cad_source(collect_files([root], tmp_path / "w")) == root
    r = load_odb(root)
    assert len(r.outline) == 4
    c1 = next(c for c in r.components if c.ref == "C1")
    assert (c1.length, c1.width, c1.height) == (2.0, 1.25, 1.1)
    assert c1.rotation == 270.0 and c1.side == "top" and c1.dims_source == "cad"
    assert next(c for c in r.components if c.ref == "C2").side == "bottom"
    assert len(r.pads) == 3                         # 2 pad P + 1 surface, bỏ pad cực âm
    assert any(not h.plated and abs(h.d - 3.2) < 1e-9 for h in r.holes)
    assert any(h.plated and abs(h.d - 0.8) < 1e-9 for h in r.holes)
    assert any("cực âm" in w for w in r.warnings)


def test_odb_tgz_analyze(tmp_path):
    import tarfile
    root = _odb_tree(tmp_path / "src" / "job")
    tgz = tmp_path / "job.tgz"
    with tarfile.open(tgz, "w:gz") as t:
        t.add(root, arcname="job")
    assert identify_layer(tgz) == "odb"
    b = analyze_board([tgz], db=None)
    assert round(b.width, 3) == 40 and round(b.height, 3) == 25
    assert {c.ref for c in b.components} == {"C1", "C2"}


def test_gerber_panel_replicates_pnp(tmp_path):
    (tmp_path / "b-Edge_Cuts.gbr").write_text(
        HDR + "%ADD10C,0.1*%%SRX2Y1I30J0*%D10*X0Y0D02*X25000000Y0D01*X25000000Y20000000D01*"
              "X0Y20000000D01*X0Y0D01*%SR*%M02*")
    (tmp_path / "b-F_Paste.gbr").write_text(
        HDR + "%ADD10R,1X1.3*%%SRX2Y1I30J0*%D10*X9100000Y5000000D03*X10900000Y5000000D03*%SR*%M02*")
    (tmp_path / "b-top-pos.csv").write_text(
        "Ref,Val,Package,PosX,PosY,Rot,Side\nC1,10u,C_0805,10,5,0,top\n")
    b = analyze_board(sorted(tmp_path.iterdir()), db=None)
    assert round(b.width, 3) == 55
    refs = sorted(c.ref for c in b.components)
    assert refs == ["C1", "C1_P2"]
    c2 = next(c for c in b.components if c.ref == "C1_P2")
    assert round(c2.x, 3) == 40
    assert any("panel" in w for w in b.warnings)
