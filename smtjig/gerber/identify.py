"""Nhận diện vai trò từng file trong bộ Gerber/CAM (đồng, phủ xanh, in lụa, kem, viền, khoan…).

Thứ tự bằng chứng (điểm càng cao càng tin):
  X2 TF.FileFunction (100) > tên lớp KiCad (95) > từ khóa trong tên + mặt rõ (80)
  > tên lớp ghi trong nội dung (%IN, %LN, G04 Layer:) (75) > đuôi Altium/Eagle/Protel (70)
  > từ khóa không rõ mặt (50) > thống kê nội dung (45) > số lớp L1/L2 (40) > chỉ có chữ top/bottom (35).
Sau đó `identify_layers()` suy luận theo cả bộ: chọn 1 đường viền tốt nhất, số lớp -> top/inner/bottom,
cặp khoan PTH/NPTH, bỏ file trùng hoặc phiên bản cũ.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Optional

from .excellon import looks_like_excellon
from .gerber import looks_like_gerber
from .pnp import looks_like_bom, looks_like_pnp

# Vai trò phần phân tích bảng mạch dùng
GERBER_ROLES = {"outline", "top_copper", "bottom_copper", "top_paste", "bottom_paste",
                "top_silk", "bottom_silk", "top_mask", "bottom_mask"}
DRILL_ROLES = {"drill", "drill_pth", "drill_npth"}
# Vai trò chỉ để nhận biết (phần phân tích bỏ qua)
INFO_GERBER_ROLES = {"inner_copper", "top_assembly", "bottom_assembly", "top_glue", "bottom_glue",
                     "mechanical", "drill_map"}
NC_ROLES = DRILL_ROLES | {"rout"}
ROLES = ("outline", "top_copper", "bottom_copper", "top_paste", "bottom_paste", "top_silk",
         "bottom_silk", "top_mask", "bottom_mask", "drill_pth", "drill_npth", "drill", "pnp",
         "bom", "photo", "inner_copper", "top_assembly", "bottom_assembly", "top_glue", "bottom_glue",
         "mechanical", "drill_map", "rout", "netlist", "doc", "odb", "ipc2581", "duplicate", "unknown")

ROLE_LABELS: dict[str, str] = {
    "outline": "Đường viền", "top_copper": "Đồng mặt trên", "bottom_copper": "Đồng mặt dưới",
    "inner_copper": "Đồng lớp trong", "top_paste": "Kem hàn mặt trên", "bottom_paste": "Kem hàn mặt dưới",
    "top_silk": "In lụa mặt trên", "bottom_silk": "In lụa mặt dưới", "top_mask": "Phủ xanh mặt trên",
    "bottom_mask": "Phủ xanh mặt dưới", "drill_pth": "Khoan lỗ mạ (PTH)", "drill_npth": "Khoan lỗ không mạ (NPTH)",
    "drill": "File khoan", "rout": "Đường phay (rout)", "drill_map": "Bản vẽ khoan",
    "top_assembly": "Bản vẽ lắp ráp mặt trên", "bottom_assembly": "Bản vẽ lắp ráp mặt dưới",
    "top_glue": "Keo dán mặt trên", "bottom_glue": "Keo dán mặt dưới", "mechanical": "Lớp cơ khí / bản vẽ",
    "pnp": "Pick & Place", "bom": "BOM", "netlist": "Netlist", "doc": "Tài liệu", "photo": "Ảnh",
    "odb": "CAD ODB++", "ipc2581": "CAD IPC-2581",
    "duplicate": "Trùng / phiên bản cũ", "unknown": "Không rõ",
}

PHOTO_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".tif", ".tiff", ".webp", ".heic"}
TABLE_EXT = {".csv", ".txt", ".tsv", ".xlsx", ".xlsm", ".xls", ".pos", ".mnt", ".mnb", ".tab", ".lst",
             ".xy", ".cpl", ".pnp", ".dat", ""}
DOC_EXT = {".pdf", ".doc", ".docx", ".rtf", ".odt", ".md", ".html", ".htm", ".gbrjob", ".json", ".xml",
           ".rpt", ".rep", ".log", ".drr", ".ldp", ".apr", ".extrep", ".gpi", ".dri", ".dxf", ".dwg",
           ".step", ".stp", ".igs", ".iges", ".wrl", ".ps", ".eps", ".svg", ".xps", ".pcbdoc", ".schdoc",
           ".prjpcb", ".kicad_pcb", ".kicad_sch", ".kicad_pro", ".kicad_prl", ".sch", ".brd", ".dsn",
           ".pcb", ".lbr", ".cam", ".ini", ".cfg", ".ppt", ".pptx", ".odg", ".outjob", ".reps", ".zip_info"}
NETLIST_EXT = {".ipc", ".d356", ".356", ".net", ".netlist", ".ipc356", ".ipcd356", ".cad"}
ROUT_EXT = {".rou", ".rte", ".rout"}
SINGLE_ROLES = GERBER_ROLES - {"outline"}

_TOP_ROLES = {"top_copper", "top_paste", "top_silk", "top_mask", "top_assembly", "top_glue"}

# đuôi file Gerber -> (vai trò, hạng đường viền)
EXT_GERBER: dict[str, str] = {
    ".gtl": "top_copper", ".gbl": "bottom_copper", ".cmp": "top_copper", ".sol": "bottom_copper",
    ".top": "top_copper", ".bot": "bottom_copper",
    ".gtp": "top_paste", ".gbp": "bottom_paste", ".crc": "top_paste", ".crs": "bottom_paste",
    ".tsp": "top_paste", ".bsp": "bottom_paste", ".spt": "top_paste", ".spb": "bottom_paste",
    ".gto": "top_silk", ".gbo": "bottom_silk", ".plc": "top_silk", ".pls": "bottom_silk",
    ".sst": "top_silk", ".ssb": "bottom_silk",
    ".gts": "top_mask", ".gbs": "bottom_mask", ".stc": "top_mask", ".sts": "bottom_mask",
    ".smt": "top_mask", ".smb": "bottom_mask", ".tsm": "top_mask", ".bsm": "bottom_mask",
    ".gta": "top_glue", ".gba": "bottom_glue", ".ast": "top_assembly", ".asb": "bottom_assembly",
    ".gko": "outline", ".dim": "outline", ".oln": "outline", ".outline": "outline", ".boardoutline": "outline",
    ".bor": "outline", ".gml": "outline", ".gm1": "outline", ".gm": "outline", ".gmb": "outline", ".mil": "outline",
    ".gme": "mechanical", ".gdl": "mechanical", ".gpt": "mechanical", ".gpb": "mechanical", ".fab": "mechanical",
    ".gdd": "drill_map",
}
EXT_OUTLINE_RANK = {".gko": 2, ".dim": 2, ".oln": 2, ".outline": 2, ".boardoutline": 2, ".bor": 2,
                    ".gml": 3, ".gm1": 3, ".gm": 3, ".gmb": 3, ".mil": 4}

_KICAD = re.compile(
    r"(?:^|[-_. ])((?:f|b)[._](?:cu|mask|paste|silks|silkscreen|fab|crtyd|courtyard|adhes|adhesive)"
    r"|edge[._]cuts|in\d+[._]cu|dwgs[._]user|user[._]drawings|cmts[._]user|user[._]comments"
    r"|eco\d[._]user|user[._]eco\d|margin|user[._]\d+)$", re.I)
_KICAD_MAP = {"cu": "copper", "mask": "mask", "paste": "paste", "silks": "silk", "silkscreen": "silk",
              "fab": "assembly", "crtyd": "assembly", "courtyard": "assembly", "adhes": "glue", "adhesive": "glue"}

_VERSION = re.compile(r"(?:^|(?<=[\s_\-.(\[]))(?:v|ver|version|rev|revision)\s*[._-]?\s*(\d+(?:\.\d+)*|[a-z])"
                      r"(?=$|[\s_\-.)\]])", re.I)
_COPY = re.compile(r"(?:\s*\((\d+)\)|\s*-\s*copy(?:\s*\((\d+)\))?|\s+copy(?:\s+(\d+))?)$", re.I)


# ---------------------------------------------------------------- đọc file
def read_head(p: Path, n: int = 65536) -> str:
    try:
        with open(p, "rb") as f:
            data = f.read(n)
    except OSError:
        return ""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    return data.decode("utf-8", errors="replace")


def _is_binary(text: str) -> bool:
    return "\x00" in text[:2048]


# ---------------------------------------------------------------- phân tích tên
def _fold(s: str) -> str:
    s = s.replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def split_version(stem: str) -> tuple[str, tuple]:
    """'board_v2' -> ('board', (2,)); 'x (1)' -> ('x', (0, 1))."""
    ver: tuple = ()
    s = stem
    m = _COPY.search(s)
    if m:
        s = s[:m.start()]
    for m in _VERSION.finditer(s):
        g = m.group(1).lower()
        ver = tuple(int(x) for x in g.split(".")) if g[0].isdigit() else (ord(g) - 96,)
    s = _VERSION.sub(" ", s)
    return s, ver


def _tokens(text: str) -> list[str]:
    s = _fold(text)
    s = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", s)
    s = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", s)
    return re.findall(r"[a-z]+|\d+|[^\x00-\x7f]+", s.lower())


_TOP_W = {"top", "front", "oben", "tren", "upper", "primary", "topside", "tp"}
_BOT_W = {"bottom", "bot", "btm", "back", "unten", "duoi", "secondary", "bottomside", "bt"}
_LAYER_AFTER = {"cu", "mask", "paste", "silk", "silks", "silkscreen", "fab", "crt", "courtyard", "adhes",
                "adhesive", "cream", "stop", "place", "names", "values", "docu", "keepout", "restrict",
                "glue", "legend", "overlay", "solder", "copper", "tests", "finish", "gold"}
_CJK_TOP = ("顶", "正面", "表面", "部品面", "上层", "元件面")
_CJK_BOT = ("底", "背面", "裏面", "はんだ面", "半田面", "下层", "焊接面")


@dataclass
class NameInfo:
    role: Optional[str] = None
    score: int = 0
    rank: int = 9            # hạng ứng viên đường viền (nhỏ = tốt)
    layer_no: Optional[int] = None
    drillish: bool = False   # tên nói là khoan nhưng nội dung Gerber -> xét thống kê
    plated: Optional[bool] = None


def _side(toks: list[str], raw: str) -> Optional[str]:
    top = any(t in _TOP_W for t in toks) or any(k in raw for k in _CJK_TOP)
    bot = any(t in _BOT_W for t in toks) or any(k in raw for k in _CJK_BOT)
    if top != bot:
        return "top" if top else "bottom"
    if top and bot:
        return None
    for i, t in enumerate(toks[:-1]):          # Eagle tCream / KiCad F_Cu: chữ cái đơn trước tên lớp
        if t in ("t", "f", "b") and toks[i + 1] in _LAYER_AFTER:
            return "bottom" if t == "b" else "top"
    return None


def name_plated(text: str) -> Optional[bool]:
    """Lỗ mạ (True) / không mạ (False) theo tên; None nếu không rõ."""
    toks = _tokens(text)
    j = "".join(toks)
    if any(k in j for k in ("npth", "nonplated", "nonplate", "unplated", "notplated", "khongma", "nichtdk")) \
            or "np" in toks or "non" in toks and "plated" in toks or any(k in text for k in ("非金属化", "非镀", "无铜")):
        return False
    if "pth" in j or "plated" in toks or "via" in toks or "vias" in toks or "plated" in j \
            or any(k in text for k in ("金属化", "镀铜")):
        return True
    return None


# từ có nghĩa về lớp nhưng tự nó không đủ để đoán vai trò
_MEANING_EXTRA = {"layer", "layers", "side", "metal", "screen", "keep", "out", "solder", "component", "comp",
                  "pad", "pads", "plated", "non", "data", "map", "drawing", "guide", "top", "bottom",
                  # tiếng Việt / Đức không dấu: mặt, phủ, xanh, hàn, lỗ, lớp, đường, sơn, lưới, nạ...
                  "mat", "phu", "xanh", "han", "lop", "duong", "son", "luoi", "seite", "druck", "loet"}


@lru_cache(maxsize=4096)
def _meaningful(tok: str) -> bool:
    """Từ (đã tách) có mang nghĩa tên lớp không; từ lạ (tên dự án: tester, case, jig...) -> False."""
    if not tok.isascii() or not tok.isalpha() or len(tok) < 3:
        return True
    if tok in _TOP_W or tok in _BOT_W or tok in _LAYER_AFTER or tok in _MEANING_EXTRA:
        return True
    ni = _classify_core(tok)
    return bool(ni.role or ni.drillish)


def project_prefix_like(text: str) -> bool:
    """Chuỗi tiền tố có vẻ là tên dự án (có từ lạ / số / chữ phiên bản), không chỉ là từ chỉ lớp."""
    return any(not (t.isalpha() and len(t) >= 3 and _meaningful(t)) for t in _tokens(text))


def classify_name(text: str, gerber: bool = True) -> NameInfo:
    """Đoán vai trò lớp Gerber từ chuỗi tên (tên file hoặc tên lớp ghi trong nội dung).

    Tên dự án thường đứng trước phần mô tả lớp và có thể chứa từ khóa lớp ("MaskTester_top_copper",
    "TopCase_bottom_silk", "drill_jig_top_mask"): phần sau từ lạ cuối cùng được ưu tiên nếu đủ rõ.
    """
    ni = _classify_core(text)
    if ni.score >= 95:
        return ni
    base = split_version(text)[0]
    toks = _tokens(base)
    unk = [i for i, t in enumerate(toks) if not _meaningful(t)]
    if unk and 0 < unk[-1] + 1 < len(toks):
        ti = _classify_core(" ".join(toks[unk[-1] + 1:]))
        # từ lạ nằm trong từ ghép CamelCase ("EdgeLight", "TopCase") -> chắc chắn là tên dự án
        seg = next((sg for sg in re.split(r"[_\-\s.()\[\]]+", _fold(base)) if toks[unk[-1]] in _tokens(sg)), "")
        compound = len(_tokens(seg)) >= 2 and re.search(r"[a-z][A-Z]", seg)
        if ti.role and (ti.score >= 50 or ti.score > ni.score or compound) or ti.drillish and not ni.drillish \
                and ni.role != "drill_map":
            return ti
    return ni


def _classify_core(text: str) -> NameInfo:
    raw = text
    base, _ver = split_version(text)
    m = _KICAD.search(_fold(base).strip())
    if m:
        k = m.group(1).lower().replace(".", "_")
        if k == "edge_cuts":
            return NameInfo("outline", 95, rank=1)
        if re.match(r"in\d+_cu", k):
            return NameInfo("inner_copper", 95)
        if k[:2] in ("f_", "b_"):
            side = "top" if k[0] == "f" else "bottom"
            return NameInfo(f"{side}_{_KICAD_MAP[k[2:]]}", 95)
        return NameInfo("mechanical", 95)
    toks = _tokens(base)
    if not toks:
        return NameInfo()
    t = set(toks)
    j = "".join(toks)
    side = _side(toks, raw)
    if "solderside" in j or "loetseite" in j:
        side, t = "bottom", t - {"solder", "side", "loetseite"}
    elif "componentside" in j or "compside" in j or "bestueckungsseite" in j:
        side, t = "top", t - {"component", "comp", "side"}

    def typed(kind: str, implied: Optional[str] = None, score: int = 80) -> NameInfo:
        s = side or implied
        return NameInfo(f"{s or 'top'}_{kind}", score if s else 50)

    # 1) bản vẽ khoan (trước 'khoan' và 'in lụa')
    if re.search(r"(drill|drl|hole|ncdrill)s?(ing)?(map|drawing|dwg|guide|chart|legend|symbol|plot|draw|table)", j) \
            or "钻孔图" in raw:
        return NameInfo("drill_map", 80)
    # 2) bản vẽ lắp ráp / fab
    if t & {"assembly", "assy", "asm", "courtyard", "courtyards", "crtyd"} or "docu" in t and side \
            or "装配" in raw:
        return typed("assembly")
    if "ast" in t or "asb" in t:
        return typed("assembly", "top" if "ast" in t else "bottom")
    if t & {"fab", "fabrication", "fabdrawing"}:
        if "fab" in t and side and "drawing" not in t:
            return typed("assembly")
        return NameInfo("mechanical", 80)
    # 3) keo dán
    if t & {"adhes", "adhesive", "glue", "adh", "kleber"} or "红胶" in raw:
        return typed("glue")
    # 4) khoan (nội dung Gerber): quyết định sau theo thống kê
    if t & {"drill", "drl", "ncdrill", "holes", "hole", "pth", "npth", "through", "thru", "slot", "slots",
            "bohr", "bohrung", "khoan"} or "钻" in raw or "穴" in raw:
        return NameInfo(None, 0, drillish=True, plated=name_plated(raw))
    # 5) kem hàn
    if t & {"paste", "cream", "stencil", "pastemask", "solderpaste", "lotpaste", "loetpaste", "kem", "creme"} \
            or any(k in j for k in ("metalmask", "pastemask", "solderpaste", "luoiin")) \
            or any(k in raw for k in ("钢网", "锡膏", "钢板", "メタル")):
        return typed("paste")
    if t & {"spt", "spb", "tsp", "bsp"}:
        return typed("paste", "top" if t & {"spt", "tsp"} else "bottom")
    # 6) phủ xanh (solder mask)
    if t & {"mask", "resist", "soldermask", "solderresist", "solderstop", "stopmask", "lotstopp",
            "loetstopp", "solder", "lack"} or any(k in j for k in ("phuxanh", "matnahan", "sonxanh")) \
            or any(k in raw for k in ("阻焊", "绿油", "レジスト")):
        return typed("mask")
    if t & {"smt", "smb", "tsm", "bsm"}:
        return typed("mask", "top" if t & {"smt", "tsm"} else "bottom")
    if t & {"sm", "sr", "stop"} and side:
        return typed("mask")
    # 7) in lụa
    if t & {"silk", "silks", "silkscreen", "legend", "legends", "overlay", "marking", "nomenclature",
            "bestueckungsdruck", "bestuckungsdruck", "positionsdruck", "lua"} \
            or any(k in j for k in ("silkscreen", "inlua", "symbolmark")) \
            or any(k in raw for k in ("丝印", "字符", "シルク")):
        return typed("silk")
    if t & {"sst", "ssb"}:
        return typed("silk", "top" if "sst" in t else "bottom")
    if t & {"mk", "ss", "slk", "symbol", "mark", "place", "names", "values"} and side:
        return typed("silk")
    # 8) cơ khí / v-cut (trước đường viền)
    if "vcut" in j or "vscore" in j or "padmaster" in j or t & {"score", "scoring", "margin", "frame", "title", "dimensions"}:
        return NameInfo("mechanical", 80)
    mech = t & {"mechanical", "mech", "mechanic", "mec"}
    if mech:
        nums = [int(x) for x in toks if x.isdigit()]
        if nums and nums[0] == 1:
            return NameInfo("outline", 80, rank=3)
        return NameInfo("mechanical", 80)
    # 9) đường viền
    if t & {"outline", "outlines", "edge", "edges", "edgecuts", "profile", "contour", "kontur", "umriss",
            "boundary", "shape", "dimension", "boardoutline", "vien", "contours"} \
            or any(k in j for k in ("boardoutline", "boardedge", "edgecut", "boardshape", "duongvien")) \
            or any(k in raw for k in ("外形", "边框", "板框", "轮廓", "外框", "板边")):
        return NameInfo("outline", 80, rank=1)
    if t & {"border", "khung"}:
        return NameInfo("outline", 80, rank=2)
    if "keepout" in j or t & {"ko", "restrict"}:
        return NameInfo("outline", 80, rank=4)
    if t & {"mill", "milling", "rout", "route", "fraes", "frase", "cutout", "cutouts"}:
        return NameInfo("outline", 70, rank=4)
    # 10) bản vẽ / ghi chú khác
    if t & {"dwgs", "drawing", "drawings", "dwg", "comments", "comment", "cmts", "eco", "notes", "note",
            "document", "documentation", "doc", "user", "info", "carbon", "peelable", "peel", "gold"}:
        return NameInfo("mechanical", 80)
    # 11) đồng lớp trong
    nums_after = {}
    for i, x in enumerate(toks[:-1]):
        if toks[i + 1].isdigit():
            nums_after[x] = int(toks[i + 1])
    if t & {"inner", "inr", "internal", "int", "mid", "midlayer", "plane", "gnd", "ground", "pwr", "power",
            "vcc", "vdd", "vee", "innerlayer", "planes"} or "in" in nums_after \
            or any(k in raw for k in ("内层", "中间层", "内電", "内层")):
        if not side:
            return NameInfo("inner_copper", 80)
    # 12) số lớp L1 / layer2 / art001
    layer_no = None
    for k in ("l", "layer", "lyr", "art", "sig", "signal", "etch", "copper", "cu", "ly", "lay", "lage"):
        if k in nums_after:
            layer_no = nums_after[k]
            break
    copper_word = t & {"copper", "cu", "signal", "etch", "layer", "conductor", "trace", "traces", "kupfer",
                       "dong", "art", "artwork", "routing", "lop"} \
        or any(k in raw for k in ("线路", "铜", "层", "パターン", "配線"))
    if side and (copper_word or layer_no is not None):
        return NameInfo(f"{side}_copper", 80, layer_no=layer_no)
    if layer_no is not None:
        return NameInfo("top_copper" if layer_no == 1 else "inner_copper", 40, layer_no=layer_no)
    if t & {"copper", "cu", "signal", "etch", "kupfer"}:
        return NameInfo("top_copper", 50)
    # 13) chỉ có chữ mặt -> lớp đồng (yếu)
    if side:
        return NameInfo(f"{side}_copper", 35)
    return NameInfo()


def _ext_role(ext: str) -> tuple[Optional[str], int]:
    """Vai trò Gerber theo đuôi file + hạng đường viền."""
    r = EXT_GERBER.get(ext)
    if r:
        return r, EXT_OUTLINE_RANK.get(ext, 9)
    if re.fullmatch(r"\.gm\d+", ext):
        return "mechanical", 9
    if re.fullmatch(r"\.g[dg]\d+", ext):
        return "drill_map", 9
    if re.fullmatch(r"\.(g\d+|gp\d+|ly\d+|gl\d+|g\d+l)", ext):
        return "inner_copper", 9
    return None, 9


# ---------------------------------------------------------------- X2
def role_from_x2(text: str) -> Optional[str]:
    m = re.search(r"TF\.FileFunction,([^*\r\n%]*)", text)
    if not m:
        return None
    f = [x.strip().lower() for x in m.group(1).split(",")]
    kind = f[0] if f else ""
    side = ""
    for x in f[1:]:
        if x in ("top", "bot", "bottom"):
            side = "top" if x == "top" else "bottom"
    if kind == "profile":
        return "outline"
    if kind == "copper":
        if "inr" in f[1:]:
            return "inner_copper"
        return f"{side}_copper" if side else "inner_copper"
    if kind in ("paste", "legend", "soldermask", "glue", "assemblydrawing", "component") and side:
        return f"{side}_" + {"paste": "paste", "legend": "silk", "soldermask": "mask", "glue": "glue"}.get(kind, "assembly")
    if kind in ("plated", "nonplated"):
        if "rout" in f:
            return "rout"
        return "drill_pth" if kind == "plated" else "drill_npth"
    if kind == "mixedplating":
        return "drill"
    if kind in ("drillmap", "drillmaps"):
        return "drill_map"
    if kind in ("fabricationdrawing", "arraydrawing", "otherdrawing", "keep-out", "vcut", "vcutmap",
                "depthrout", "pads", "carbonmask", "goldmask", "heatsinkmask", "peelablemask",
                "silvermask", "tinmask", "viafill", "assemblydrawing"):
        return "mechanical"
    return None      # Other,... -> để tên quyết định


def _x2_other_text(text: str) -> str:
    m = re.search(r"TF\.FileFunction,Other,([^*\r\n%]*)", text)
    return m.group(1) if m else ""


def _content_layer_name(text: str) -> str:
    head = text[:4000]
    for pat in (r"%IN([^*%]{2,60})\*%", r"%LN([^*%]{2,60})\*%",
                r"G04\s*(?:Layer|LAYER|Layer name|Layer Name|LAYER NAME)\s*[:=]\s*([^*\r\n]{2,60})\*"):
        m = re.search(pat, head)
        if m:
            name = m.group(1).strip()
            if not re.fullmatch(r"(?i)(positive|negative|dark|clear|\d+|layer|image|pcb|board)", name):
                return name
    return ""


# ---------------------------------------------------------------- thống kê Gerber
_OP = re.compile(r"(?:X([+-]?\d+))?(?:Y([+-]?\d+))?(?:I[+-]?\d+)?(?:J[+-]?\d+)?D0*([1-9]\d*)\*")


@dataclass
class GStats:
    draws: int = 0
    moves: int = 0
    flashes: int = 0
    regions: int = 0
    apertures_used: int = 0
    round_only: bool = True
    bbox: Optional[tuple[float, float, float, float]] = None
    closed: bool = False

    @property
    def empty(self) -> bool:
        return self.draws + self.flashes + self.regions == 0

    @property
    def area(self) -> float:
        b = self.bbox
        return (b[2] - b[0]) * (b[3] - b[1]) if b else 0.0

    def outline_like(self) -> bool:
        b = self.bbox
        return (self.draws >= 3 and self.flashes == 0 and self.regions == 0 and self.apertures_used <= 2
                and self.moves <= 12 and self.closed and b is not None
                and b[2] - b[0] >= 3 and b[3] - b[1] >= 3)

    def clean(self) -> bool:
        return self.moves <= 40 and self.flashes <= 4


def gerber_stats(text: str) -> GStats:
    st = GStats()
    m = re.search(r"%FS([LTD]?)[AI]?X(\d)(\d)Y(\d)(\d)", text)
    lead_omit = not m or m.group(1) != "T"
    ix, dx = (int(m.group(2)), int(m.group(3))) if m else (2, 4)
    scale = 25.4 if "%MOIN" in text[:2000] else 1.0
    div = 10 ** dx
    width = ix + dx
    shapes: dict[int, str] = {}
    for a in re.finditer(r"%ADD(\d+)([A-Za-z_$][\w.$]*)", text):
        shapes[int(a.group(1))] = a.group(2).split(",")[0]
    used: set[int] = set()

    def num(s: str) -> float:
        neg = s.startswith("-")
        s = s.lstrip("+-")
        if not lead_omit:
            s = s.ljust(width, "0")
        v = int(s) / div * scale
        return -v if neg else v

    x = y = 0.0
    px = py = 0.0
    xs: list[float] = []
    ys: list[float] = []
    ends: dict[tuple[int, int], int] = {}
    start = None
    st.regions = text.count("G36")
    for op in _OP.finditer(text):
        d = int(op.group(3))
        if d >= 10:
            used.add(d)
            if not shapes.get(d, "C").upper().startswith("C"):
                st.round_only = False
            continue
        px, py = x, y
        if op.group(1) is not None:
            x = num(op.group(1))
        if op.group(2) is not None:
            y = num(op.group(2))
        if d == 1:
            st.draws += 1
            if start is None:
                start = (px, py)
        elif d == 2:
            st.moves += 1
            if start is not None:
                k0 = (round(start[0] * 50), round(start[1] * 50))
                ends[k0] = ends.get(k0, 0) + 1
                k1 = (round(xs[-1] * 50), round(ys[-1] * 50))
                ends[k1] = ends.get(k1, 0) + 1
            start = None
            xs.append(x)
            ys.append(y)
            continue
        elif d == 3:
            st.flashes += 1
        else:
            continue
        xs.append(x)
        ys.append(y)
    if start is not None and xs:
        k0 = (round(start[0] * 50), round(start[1] * 50))
        ends[k0] = ends.get(k0, 0) + 1
        k1 = (round(xs[-1] * 50), round(ys[-1] * 50))
        ends[k1] = ends.get(k1, 0) + 1
    st.apertures_used = len(used)
    st.closed = bool(ends) and all(v % 2 == 0 for v in ends.values())
    if xs and (st.draws or st.flashes):
        st.bbox = (min(xs), min(ys), max(xs), max(ys))
    return st


# ---------------------------------------------------------------- một file
@dataclass
class Guess:
    role: str
    score: int = 0
    family: str = "other"       # gerber | nc | table | doc | photo | other
    rank: int = 9
    layer_no: Optional[int] = None
    numbered: bool = False
    plated_known: bool = True
    version: tuple = ()
    base: str = ""


DRILL_EXT = {".drl", ".xln", ".txt", ".drd", ".tap", ".nc", ".exc", ".xnc", ".ncd", ".drill"}


def _gerber_guess(p: Path, text: str, stem: Optional[str] = None) -> Guess:
    """Vai trò file Gerber. `stem`: tên đã bỏ tiền tố tên dự án chung (nếu có)."""
    ext = p.suffix.lower()
    x2 = role_from_x2(text)
    if x2 == "mechanical" and re.search(r"TF\.FileFunction,Keep-?out", text, re.I) \
            and gerber_stats(text).outline_like():
        return Guess("outline", 60, "gerber", rank=4)      # Altium GKO ghi X2 Keep-out nhưng chứa viền bảng
    if x2:
        return Guess(x2, 100, "gerber", rank=0 if x2 == "outline" else 9)
    cands: list[tuple[int, str, int, Optional[int]]] = []   # (điểm, vai trò, hạng viền, số lớp)
    drillish = ext in DRILL_EXT
    plated = name_plated(p.stem) if drillish else None
    kicad = classify_name(p.stem)
    srcs = [(p.stem if stem is None or kicad.score >= 95 else stem, 0),
            (_x2_other_text(text), -5), (_content_layer_name(text), -5)]
    for src, bonus in srcs:
        if not src:
            continue
        ni = classify_name(src)
        if ni.drillish:
            drillish, plated = True, ni.plated if ni.plated is not None else plated
        if ni.role:
            sc = ni.score + bonus if ni.score >= 80 else ni.score
            cands.append((sc, ni.role, ni.rank, ni.layer_no))
    er, erank = _ext_role(ext)
    if er:
        # đuôi đặc thù (Altium/Eagle/Protel) tin hơn từ khóa trong tên (tên thường là tên dự án)
        same = [c for c in cands if c[1] == er]
        rank = min([erank] + [c[2] for c in same])
        cands = [c for c in cands if c[0] >= 95 or c[1] == er] + [(85, er, rank, None)]
    stats = None
    if drillish or not cands or max(c[0] for c in cands) < 45:
        stats = gerber_stats(text)
        if drillish:
            if stats.flashes >= 2 and stats.draws == 0 and stats.round_only:
                role = {True: "drill_pth", False: "drill_npth"}.get(plated, "drill")
                return Guess(role, 60, "gerber", plated_known=plated is not None)
            if not cands or max(c[0] for c in cands) < 60:
                cands.append((60, "drill_map", 9, None))
        elif stats.outline_like():
            cands.append((45, "outline", 5, None))
    if not cands:
        return Guess("unknown", 0, "gerber")
    sc, role, rank, ln = max(cands, key=lambda c: c[0])
    return Guess(role, sc, "gerber", rank=rank, layer_no=ln, numbered=(sc == 40))


def _nc_guess(p: Path, text: str) -> Guess:
    ext = p.suffix.lower()
    x2 = role_from_x2(text)
    if x2 in NC_ROLES:
        return Guess(x2, 100, "nc")
    toks = set(_tokens(p.stem))
    if ext in ROUT_EXT or toks & {"rout", "route", "routing", "mill", "milling", "fraes"} and \
            not toks & {"drill", "drl", "holes", "hole"}:
        return Guess("rout", 80, "nc")
    if re.search(r"^\s*M15\b", text[:200000], re.M) and classify_name(p.stem).role == "outline":
        return Guess("rout", 75, "nc")       # file phay viền (outline.drl) dạng Excellon
    pl = name_plated(p.stem)
    if pl is not None:
        return Guess("drill_pth" if pl else "drill_npth", 80, "nc")
    up = text[:20000].upper()
    m = re.search(r"TYPE\s*=\s*(NON[_ -]?PLATED|PLATED|MIXED)", up)
    if m:
        t = m.group(1)
        return Guess("drill" if t == "MIXED" else "drill_pth" if t == "PLATED" else "drill_npth", 75, "nc")
    n_np = len(re.findall(r"(?:NON[_ -]?PLATED|UNPLATED|NOT[_ -]PLATED|,NPTH)", up))
    n_p = len(re.findall(r"PLATED|,PTH", up)) - len(re.findall(r"(?:NON[_ -]?|UN|NOT[_ -])PLATED", up))
    if n_np and not n_p:
        return Guess("drill_npth", 70, "nc")
    if n_p and not n_np:
        return Guess("drill_pth", 70, "nc")
    return Guess("drill", 60, "nc", plated_known=False)


def _is_netlist(text: str) -> bool:
    return bool(re.search(r"^(?:P\s+JOB|P\s+UNITS|C\s+IPC-D-356)", text[:4000], re.M)) or \
        (bool(re.search(r"^3[1-7]7\S", text[:20000], re.M)) and bool(re.search(r"^999\s*$", text, re.M)))


_DOC_WORDS = {"readme", "read", "param", "params", "report", "rpt", "log", "note", "notes", "info", "order",
              "instruction", "instructions", "spec", "specs", "specification", "stackup", "how", "howto", "fab",
              "fabrication", "aperture", "apertures", "tools", "status", "description", "manual", "license",
              "changelog", "guide", "doc", "docs", "summary"}
_PNP_WORDS = {"pos", "pnp", "pick", "place", "pickplace", "centroid", "xy", "xydata", "coordinate", "coordinates",
              "insertion", "mount", "cpl", "placement", "smt", "toa", "do"}
_BOM_WORDS = {"bom", "bill", "materials", "partlist", "partslist", "parts", "material"}


_MNT_ROW = re.compile(r"^\s*[A-Za-z][\w+\-]*\d\S*\s+-?\d+(?:\.\d+)?\s+-?\d+(?:\.\d+)?\s+-?\d+(?:\.\d+)?(?:\s|$)")


def _mnt_like(text: str) -> bool:
    """PnP không tiêu đề kiểu Eagle mountsmd (PnP_board_front.txt): 'C1 10.00 20.00 90 100n C0603'."""
    lines = [l for l in text[:20000].splitlines() if l.strip() and not l.lstrip().startswith(("#", ";", "*"))]
    if len(lines) < 1:
        return False
    hit = sum(1 for l in lines[:200] if _MNT_ROW.match(l))
    return hit >= min(2, len(lines)) and hit >= 0.8 * min(len(lines), 200)


def _table_or_doc(p: Path, text: str) -> Optional[Guess]:
    ext = p.suffix.lower()
    toks = set(_tokens(p.stem))
    j = "".join(_tokens(p.stem))
    if re.search(r"(?i)pnp", p.stem):
        toks.add("pnp")
    if ext in TABLE_EXT:
        try:
            if ext in (".pos", ".mnt", ".mnb") or looks_like_pnp(p):
                return Guess("pnp", 80, "table")
            if looks_like_bom(p):
                return Guess("bom", 80, "table")
        except Exception:  # noqa: BLE001
            pass
        if ext in (".txt", ".csv", ".tsv", ".dat", "", ".xy", ".cpl", ".pnp", ".tab", ".lst") and _mnt_like(text):
            return Guess("pnp", 60 if toks & _PNP_WORDS else 45, "table")
    if "readme" in j or toks & _DOC_WORDS and ext in (".txt", ".md", "", ".csv", ".log", ".rtf"):
        return Guess("doc", 50, "doc")
    if ext in TABLE_EXT and ext not in (".txt", ".dat", ""):
        if toks & _BOM_WORDS or "物料" in p.stem or "清单" in p.stem:
            return Guess("bom", 40, "table")
        if toks & _PNP_WORDS or "坐标" in p.stem or "toado" in j:
            return Guess("pnp", 40, "table")
    if ext in (".txt", ".dat", "") and (toks & _PNP_WORDS or "坐标" in p.stem) and \
            re.search(r"\d+[.,]\d+", text):
        return Guess("pnp", 40, "table")
    return None


def guess_file(p: Path | str, text: Optional[str] = None) -> Guess:
    """Đoán vai trò 1 file (không xét ngữ cảnh)."""
    p = Path(p)
    ext = p.suffix.lower()
    base, ver = split_version(p.stem)
    key = re.sub(r"[^0-9a-z\u0080-￿]+", "", _fold(base).lower())

    def done(g: Guess) -> Guess:
        g.version, g.base = ver, key
        return g

    if ext in PHOTO_EXT:
        return done(Guess("photo", 90, "photo"))
    if p.name.lower().endswith((".tgz", ".tar.gz")):
        return done(Guess("odb", 90, "cad"))
    from .cad import is_ipc2581, is_odb_file
    if is_odb_file(p):
        return done(Guess("odb", 90, "cad"))
    if ext in (".xml", ".cvg", ".ipc") and is_ipc2581(p):
        return done(Guess("ipc2581", 90, "cad"))
    if ext in (".xlsx", ".xlsm", ".xls"):
        try:
            if looks_like_pnp(p) and not re.search(r"bom", p.name, re.I):
                return done(Guess("pnp", 80, "table"))
        except Exception:  # noqa: BLE001
            pass
        return done(Guess("bom", 60, "table"))
    if ext in (".zip", ".rar", ".7z", ".gz", ".tgz", ".tar"):
        return done(Guess("unknown", 0))
    if text is None:
        text = read_head(p)
    if not text.strip():
        return done(Guess("unknown", 0))
    if _is_binary(text):
        return done(Guess("doc", 50, "doc") if ext in DOC_EXT else Guess("unknown", 0))
    if ext in DOC_EXT - {".json", ".xml", ".ini", ".cfg"}:
        return done(Guess("doc", 60, "doc"))
    if looks_like_gerber(text):
        return done(_gerber_guess(p, text))
    if looks_like_excellon(text):
        return done(_nc_guess(p, text))
    if ext in NETLIST_EXT or _is_netlist(text):
        if _is_netlist(text) or ext in (".ipc", ".d356", ".356", ".net", ".netlist"):
            return done(Guess("netlist", 80, "doc"))
    g = _table_or_doc(p, text)
    if g:
        return done(g)
    if ext in DOC_EXT:
        return done(Guess("doc", 50, "doc"))
    return done(Guess("unknown", 0))


def identify_layer(p: Path | str) -> str:
    """Vai trò của một file (xem ROLES), không xét các file khác trong bộ."""
    try:
        return guess_file(Path(p)).role
    except Exception:  # noqa: BLE001
        return "unknown"


# ---------------------------------------------------------------- cả bộ
def _stats_of(p: Path, cache: dict) -> GStats:
    if p not in cache:
        cache[p] = gerber_stats(read_head(p, 1 << 20))
    return cache[p]


def _pick_outline(guesses: dict[Path, Guess]) -> None:
    cands = [p for p, g in guesses.items() if g.role == "outline"]
    if len(cands) < 2:
        return
    cache: dict = {}
    full = [p for p in cands if not _stats_of(p, cache).empty]
    pool = full or cands
    best_rank = min(guesses[p].rank for p in pool)
    if best_rank <= 1:
        pool = [p for p in pool if guesses[p].rank <= 1]
    clean = [p for p in pool if _stats_of(p, cache).clean()] if full else []
    if clean:
        best = max(clean, key=lambda p: (round(_stats_of(p, cache).area, 1), -guesses[p].rank))
    else:
        best = min(pool, key=lambda p: (guesses[p].rank, -guesses[p].score))
    for p in cands:
        if p != best:
            guesses[p].role = "mechanical"


def _numbered_copper(guesses: dict[Path, Guess]) -> None:
    num = [(g.layer_no, p) for p, g in guesses.items() if g.numbered and g.layer_no is not None]
    if not num:
        return
    num.sort()
    taken = {g.role for g in guesses.values() if not g.numbered}
    lo, hi = num[0], num[-1]
    for _n, p in num:
        guesses[p].role = "inner_copper"
    if "top_copper" not in taken and lo[0] <= 1:
        guesses[lo[1]].role = "top_copper"
    if len(num) >= 2 and hi[0] > lo[0] and "bottom_copper" not in taken:
        guesses[hi[1]].role = "bottom_copper"


def _dedupe(guesses: dict[Path, Guess]) -> None:
    # 1) nhiều phiên bản cùng tên gốc (_v2, _rev3) -> giữ bản mới nhất
    groups: dict[tuple[str, str], list[Path]] = {}
    for p, g in guesses.items():
        if g.role in GERBER_ROLES | NC_ROLES | {"pnp", "bom", "inner_copper"}:
            groups.setdefault((g.role, g.base), []).append(p)
    for (_role, _b), ps in groups.items():
        if len(ps) < 2 or len({guesses[p].version for p in ps}) < 2:
            continue
        keep = max(ps, key=lambda p: guesses[p].version)
        for p in ps:
            if p != keep:
                guesses[p].role = "duplicate"
    # 2) file giống hệt nhau cùng vai trò (vd. cùng file ở 2 thư mục con)
    seen: set[tuple] = set()
    for p, g in guesses.items():
        if g.role not in GERBER_ROLES | {"pnp", "bom"}:   # khoan đã lọc lỗ trùng; lớp trong có thể giống nhau
            continue
        try:
            sig = (g.role, p.stat().st_size, hash(read_head(p, 8192)))
        except OSError:
            continue
        if sig in seen:
            g.role = "duplicate"
        else:
            seen.add(sig)
    # 3) vai trò chỉ có 1 file (đồng/kem/phủ/in lụa mỗi mặt): giữ file có bằng chứng mạnh nhất
    by_role: dict[str, list[Path]] = {}
    for p, g in guesses.items():
        if g.role in SINGLE_ROLES:
            by_role.setdefault(g.role, []).append(p)
    for role, ps in by_role.items():
        if len(ps) < 2:
            continue
        top = max(guesses[p].score for p in ps)
        for p in ps:
            if guesses[p].score < top and guesses[p].score <= 45:   # chỉ loại đoán yếu (chữ top/bottom, số lớp)
                guesses[p].role = "duplicate"


def _pair_drills(guesses: dict[Path, Guess]) -> None:
    drills = [p for p, g in guesses.items() if g.role in DRILL_ROLES]
    unknown = [p for p in drills if guesses[p].role == "drill" and not guesses[p].plated_known]
    npth = [p for p in drills if guesses[p].role == "drill_npth"]
    if len(unknown) == 1 and npth and len(drills) == len(npth) + 1:
        guesses[unknown[0]].role = "drill_pth"


def _common_project_prefix(stems: list[str]) -> str:
    """Tiền tố tên dự án chung của phần lớn file Gerber trong bộ ("drill_jig_", "TopCase-")."""
    if len(stems) < 2:
        return ""
    count: dict[str, int] = {}
    for st in stems:
        seen = set()
        for m in re.finditer(r"[_\-\s.]+", st):
            if m.end() >= len(st):
                break
            pre = st[:m.end()].lower()
            if pre not in seen:
                seen.add(pre)
                count[pre] = count.get(pre, 0) + 1
    need = max(2, -(-len(stems) * 3 // 5))
    best = [pre for pre, n in count.items() if n >= need]
    for pre in sorted(best, key=len, reverse=True):
        if project_prefix_like(pre):
            return pre
    return ""


def _strip_project(guesses: dict[Path, Guess]) -> None:
    gp = [p for p, g in guesses.items() if g.family == "gerber"]
    pre = _common_project_prefix([p.stem for p in gp])
    if not pre:
        return
    for p in gp:
        if p.stem.lower().startswith(pre):
            g = guesses[p]
            ng = _gerber_guess(p, read_head(p), stem=p.stem[len(pre):])
            ng.version, ng.base = g.version, g.base
            guesses[p] = ng


def identify_layers(files: Iterable[Path | str]) -> dict[Path, str]:
    """Nhận diện vai trò từng file, có suy luận theo cả bộ file."""
    guesses: dict[Path, Guess] = {}
    for f in files:
        p = Path(f)
        try:
            guesses[p] = guess_file(p)
        except Exception:  # noqa: BLE001
            guesses[p] = Guess("unknown")
    try:
        _strip_project(guesses)
        _numbered_copper(guesses)
        _dedupe(guesses)
        _pick_outline(guesses)
        _pair_drills(guesses)
    except Exception:  # noqa: BLE001
        pass
    return {p: g.role for p, g in guesses.items()}
