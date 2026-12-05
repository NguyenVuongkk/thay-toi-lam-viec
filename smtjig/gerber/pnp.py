"""Đọc file Pick & Place (centroid) và BOM.

Hỗ trợ: KiCad .pos (khoảng trắng) và CSV, Altium "Pick Place" (có phần mở đầu,
cột "Center-X(mm)"/"Mid X"), EasyEDA (UTF-16, tab, giá trị "12.3mm"), Eagle .mnt/.mnb
(không có tiêu đề), file xuất từ máy gắp chip (CSV/TXT/tab/;) và XLSX.
"""
from __future__ import annotations

import csv
import io
import re
from pathlib import Path
from typing import Optional

from smtjig.models import Component

UNIT_MM = {"mm": 1.0, "mil": 0.0254, "mils": 0.0254, "in": 25.4, "inch": 25.4,
           "inches": 25.4, "thou": 0.0254, "um": 0.001}

# tên cột đã chuẩn hóa (chữ thường, chỉ chữ+số) -> vai trò; thứ tự = ưu tiên
COLS: dict[str, list[str]] = {
    "ref": ["designator", "ref", "reference", "refdes", "references", "designators",
            "refdesignator", "partdesignator", "component", "name", "part", "comp", "id"],
    "x": ["midx", "centerx", "posx", "centroidx", "centx", "x", "locationx", "xpos",
          "xposition", "xmm", "xcoordinate", "refx", "padx", "coordx"],
    "y": ["midy", "centery", "posy", "centroidy", "centy", "y", "locationy", "ypos",
          "yposition", "ymm", "ycoordinate", "refy", "pady", "coordy"],
    "rot": ["rotation", "rot", "angle", "orientation", "rotate", "theta", "r"],
    "side": ["layer", "side", "tb", "mountside", "placement", "boardside", "pcbside", "mirror"],
    "package": ["footprint", "package", "pattern", "pcbfootprint", "case", "footprintname",
                "packagename", "casepackage", "foot"],
    "value": ["value", "val", "comment", "partvalue", "description", "partnumber"],
}

BOM_COLS: dict[str, list[str]] = {
    "refs": ["designator", "designators", "reference", "references", "refdes", "ref",
             "refs", "parts", "partreferences", "referencedesignators", "refdesignator",
             "location", "position", "components"],
    "qty": ["qty", "quantity", "count", "qnty", "qtyperboard", "number", "soluong"],
    "value": ["value", "val", "comment", "partvalue"],
    "footprint": ["footprint", "package", "pattern", "pcbfootprint", "case", "packagecase"],
    "part_number": ["mpn", "manufacturerpartnumber", "manufacturerpart", "mfrpartnumber",
                    "mfrpart", "mfrpn", "mfgpartnumber", "partnumber", "partno", "pn",
                    "manufacturerpn", "supplierpart", "lcsc", "lcscpart", "orderingcode"],
}


# ---------------------------------------------------------------- đọc bảng
# tiêu đề cột tiếng Trung / Nhật (so khớp nguyên ô, sau khi bỏ đơn vị và dấu câu)
_CJK_HDR = {
    "位号": "designator", "元件": "designator", "元件位号": "designator", "标号": "designator", "器件": "designator",
    "部品記号": "designator", "リファレンス": "designator", "回路記号": "designator", "シンボル": "designator",
    "中心x": "midx", "中心y": "midy", "x坐标": "x", "y坐标": "y", "坐标x": "x", "坐标y": "y",
    "旋转角度": "rotation", "旋转": "rotation", "角度": "rotation", "回転": "rotation", "回転角": "rotation",
    "层": "layer", "层面": "layer", "面": "side", "実装面": "side", "封装": "footprint", "パッケージ": "footprint",
    "数量": "qty", "用量": "qty", "型号": "value", "值": "value", "参数": "value", "规格": "value", "部品名": "value",
    "料号": "partnumber", "物料编码": "partnumber", "部品番号": "partnumber",
}


def _decode(data: bytes) -> str:
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    if len(data) > 4 and data[1:2] == b"\x00" and data[3:4] == b"\x00":
        return data.decode("utf-16-le", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    for enc in ("gbk", "shift_jis"):     # chỉ nhận khi đọc ra tiêu đề cột tiếng Trung/Nhật quen thuộc
        try:
            t = data.decode(enc)
        except UnicodeDecodeError:
            continue
        if any(k in t[:3000] for k in _CJK_HDR if len(k) >= 2):
            return t
    for enc in ("cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _split_line(line: str, delim: Optional[str]) -> list[str]:
    if delim is None:
        return line.split()
    return [c.strip().strip('"').strip("'").strip() for c in next(csv.reader([line], delimiter=delim))]


def _guess_delim(lines: list[str]) -> Optional[str]:
    sample = [l for l in lines[:80] if l.strip() and not l.lstrip().startswith("#")]
    best, best_score = None, 0
    for d in (",", "\t", ";", "|"):
        counts = [l.count(d) for l in sample]
        if not counts:
            continue
        good = [c for c in counts if c >= 2]
        score = len(good)
        if score > best_score and score >= max(1, len(sample) // 3):
            best, best_score = d, score
    return best


def read_table(path: Path | str) -> list[list[str]]:
    """Đọc CSV/TXT/TSV/XLSX thành bảng chuỗi (đã bỏ dòng trống)."""
    path = Path(path)
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        try:
            import openpyxl
            wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
            ws = wb.worksheets[0]
            rows = []
            for r in ws.iter_rows(values_only=True):
                cells = ["" if v is None else str(v).strip() for v in r]
                if any(cells):
                    rows.append(cells)
            wb.close()
            return rows
        except Exception:  # noqa: BLE001
            return []
    try:
        text = _decode(path.read_bytes())
    except OSError:
        return []
    lines = [l.rstrip("\r\n") for l in text.splitlines()]
    delim = _guess_delim(lines)
    rows = []
    for l in lines:
        if not l.strip():
            continue
        try:
            rows.append(_split_line(l, delim))
        except Exception:  # noqa: BLE001
            rows.append(l.split())
    return rows


def _norm(h: str) -> tuple[str, Optional[float]]:
    """Chuẩn hóa tên cột, trả (tên, hệ số đơn vị nếu có trong tên cột)."""
    unit = None
    hl = h.lower().strip().lstrip("#").strip()
    m = re.search(r"[\(\[]\s*(mm|mils?|in|inch|inches|thou)\s*[\)\]]", hl)
    if m:
        unit = UNIT_MM[m.group(1)]
        hl = hl[:m.start()] + hl[m.end():]
    cj = re.sub(r"[\s_\-:：()（）\[\]【】/]", "", hl)
    if cj in _CJK_HDR:
        hl = _CJK_HDR[cj]
    n = re.sub(r"[^a-z0-9]", "", hl)
    if n.endswith("mm") and n[:-2] in ("x", "y", "posx", "posy", "midx", "midy", "centerx", "centery"):
        unit, n = 1.0, n[:-2]
    elif n.endswith("mil") and n[:-3] in ("x", "y", "posx", "posy", "midx", "midy", "centerx", "centery"):
        unit, n = 0.0254, n[:-3]
    return n, unit


def _map_columns(header: list[str], spec: dict[str, list[str]]) -> tuple[dict[str, int], dict[str, float]]:
    normed = [_norm(h) for h in header]
    mapping: dict[str, int] = {}
    units: dict[str, float] = {}
    used: set[int] = set()
    for role, names in spec.items():
        for nm in names:
            for i, (n, u) in enumerate(normed):
                if i not in used and n == nm:
                    mapping[role] = i
                    used.add(i)
                    if u is not None:
                        units[role] = u
                    break
            if role in mapping:
                break
    return mapping, units


def _parse_len(s: str, factor: float) -> Optional[float]:
    """Đổi '12.5', '12.5mm', '500mil' sang mm."""
    s = s.strip().replace(",", ".") if s.count(",") == 1 and "." not in s else s.strip()
    m = re.match(r"^([+-]?\d+(?:\.\d*)?|[+-]?\.\d+)\s*([a-zA-Z]*)$", s)
    if not m:
        return None
    v = float(m.group(1))
    suf = m.group(2).lower()
    if suf:
        if suf not in UNIT_MM:
            return None
        return v * UNIT_MM[suf]
    return v * factor


def parse_side(v: str) -> Optional[str]:
    """Chuẩn hóa giá trị mặt: top/bottom."""
    raw = v.strip()
    if raw and not raw.isascii():           # tiếng Trung/Nhật/Việt: 顶层/底层, 表/裏, mặt trên/dưới
        if any(k in raw for k in ("底", "背面", "裏", "下层", "dưới", "duoi")):
            return "bottom"
        if any(k in raw for k in ("顶", "正面", "表", "上层", "trên", "tren")):
            return "top"
    s = re.sub(r"[^a-z0-9]", "", v.lower())
    if s in ("top", "t", "toplayer", "front", "f", "fcu", "component", "componentside",
             "comp", "1", "no", "n", "toplayers", "topside"):
        return "top"
    if s in ("bottom", "b", "bot", "bottomlayer", "back", "bcu", "solder", "solderside",
             "2", "yes", "y", "mirror", "mirrored", "bottomside"):
        return "bottom"
    if s.startswith("top"):
        return "top"
    if s.startswith("bot") or s.startswith("back"):
        return "bottom"
    return None


def _file_unit(lines_text: str) -> Optional[float]:
    m = re.search(r"unit[s]?\s*(?:used)?\s*[=:]\s*(mm|mils?|inch(?:es)?|in)\b", lines_text, re.I)
    if m:
        return UNIT_MM[m.group(1).lower()]
    return None


def _find_header(rows: list[list[str]], spec: dict[str, list[str]], need: tuple[str, ...],
                 limit: int = 80) -> Optional[int]:
    for i, r in enumerate(rows[:limit]):
        cells = list(r)
        if cells and cells[0].startswith("#"):
            cells[0] = cells[0].lstrip("#").strip()
            if not cells[0]:
                cells = cells[1:]
        mp, _ = _map_columns(cells, spec)
        if all(k in mp for k in need):
            rows[i] = cells
            return i
    return None


# ---------------------------------------------------------------- Pick & Place
def parse_pnp(path: Path | str, warnings: Optional[list[str]] = None) -> list[Component]:
    """Đọc file Pick & Place -> list[Component] (mm, tọa độ gốc của file)."""
    path = Path(path)
    warns = warnings if warnings is not None else []
    rows = read_table(path)
    if not rows:
        warns.append(f"{path.name}: file PnP rỗng hoặc không đọc được")
        return []
    try:
        raw_text = "\n".join(" ".join(r) for r in rows[:40])
    except Exception:  # noqa: BLE001
        raw_text = ""
    factor = _file_unit(raw_text) or 1.0
    ext_side = "bottom" if path.suffix.lower() == ".mnb" else None
    if ext_side is None and re.search(r"(^|[-_ .])(bot|bottom|back)([-_ .]|$)", path.stem.lower()):
        name_side = "bottom"
    elif re.search(r"(^|[-_ .])(top|front)([-_ .]|$)", path.stem.lower()):
        name_side = "top"
    else:
        name_side = None

    hi = _find_header(rows, COLS, ("ref", "x", "y"))
    comps: list[Component] = []
    if hi is None:
        # Eagle .mnt/.mnb: name x y rot value package
        for r in rows:
            if not r or r[0].startswith(("#", ";", "*")):
                continue
            if len(r) >= 4:
                x = _parse_len(r[1], factor)
                y = _parse_len(r[2], factor)
                rot = _parse_len(r[3], 1.0)
                if x is None or y is None:
                    continue
                comps.append(Component(
                    ref=r[0], x=x, y=y, rotation=rot or 0.0,
                    value=r[4] if len(r) > 4 else "",
                    package=" ".join(r[5:]) if len(r) > 5 else "",
                    side=ext_side or name_side or "top"))
        if not comps:
            warns.append(f"{path.name}: không nhận diện được cột tọa độ trong file PnP")
        return comps

    header = rows[hi]
    mp, units = _map_columns(header, COLS)
    # đơn vị trong dòng tiêu đề kiểu "X (mil)" hoặc dòng chú thích phía trên
    head_text = " ".join(" ".join(r) for r in rows[:hi + 1]).lower()
    if "mil" in head_text and "mm" not in head_text and not units:
        factor = 0.0254
    bad = 0
    for r in rows[hi + 1:]:
        if not r or r[0].startswith(("#", ";")):
            continue
        if len(r) <= max(mp["ref"], mp["x"], mp["y"]):
            continue
        ref = r[mp["ref"]].strip()
        if not ref or ref.lower() in ("designator", "ref"):
            continue
        x = _parse_len(r[mp["x"]], units.get("x", factor))
        y = _parse_len(r[mp["y"]], units.get("y", factor))
        if x is None or y is None:
            bad += 1
            continue
        rot = 0.0
        if "rot" in mp and mp["rot"] < len(r):
            try:
                rot = float(re.sub(r"[^\d.+-]", "", r[mp["rot"]]) or 0) % 360.0
            except ValueError:
                rot = 0.0
        side = None
        if "side" in mp and mp["side"] < len(r):
            side = parse_side(r[mp["side"]])
        side = side or ext_side or name_side or "top"
        pkg = r[mp["package"]].strip() if "package" in mp and mp["package"] < len(r) else ""
        val = r[mp["value"]].strip() if "value" in mp and mp["value"] < len(r) else ""
        comps.append(Component(ref=ref, package=pkg, value=val, x=x, y=y, rotation=rot, side=side))
    if bad:
        warns.append(f"{path.name}: bỏ qua {bad} dòng không đọc được tọa độ")
    return comps


def looks_like_pnp(path: Path | str) -> bool:
    """File bảng có cột Designator + X + Y (hoặc dạng Eagle .mnt)."""
    path = Path(path)
    if path.suffix.lower() in (".mnt", ".mnb", ".pos"):
        return True
    try:
        rows = read_table(path)[:80]
    except Exception:  # noqa: BLE001
        return False
    return _find_header(rows, COLS, ("ref", "x", "y")) is not None


def looks_like_bom(path: Path | str) -> bool:
    path = Path(path)
    try:
        rows = read_table(path)[:80]
    except Exception:  # noqa: BLE001
        return False
    return _find_header(rows, BOM_COLS, ("refs",)) is not None


# ---------------------------------------------------------------- BOM
def expand_refs(s: str) -> list[str]:
    """'C1, C2 C5-C8' -> [C1, C2, C5, C6, C7, C8]."""
    out: list[str] = []
    for tok in re.split(r"[,;\s]+", s.strip()):
        if not tok:
            continue
        m = re.match(r"^([A-Za-z_]+)(\d+)\s*[-~]\s*([A-Za-z_]*)(\d+)$", tok)
        if m and (not m.group(3) or m.group(3) == m.group(1)):
            a, b = int(m.group(2)), int(m.group(4))
            if 0 <= b - a <= 500:
                out += [f"{m.group(1)}{i}" for i in range(a, b + 1)]
                continue
        out.append(tok)
    return out


def parse_bom(path: Path | str, warnings: Optional[list[str]] = None) -> list[dict]:
    """Đọc BOM CSV/XLSX -> [{refs, value, footprint, part_number, qty}]."""
    path = Path(path)
    warns = warnings if warnings is not None else []
    rows = read_table(path)
    hi = _find_header(rows, BOM_COLS, ("refs",))
    if hi is None:
        warns.append(f"{path.name}: không tìm thấy cột Designator/Reference trong BOM")
        return []
    mp, _ = _map_columns(rows[hi], BOM_COLS)
    out: list[dict] = []
    for r in rows[hi + 1:]:
        def cell(k: str) -> str:
            i = mp.get(k)
            return r[i].strip() if i is not None and i < len(r) else ""
        refs = expand_refs(cell("refs"))
        if not refs:
            continue
        try:
            qty = int(float(cell("qty"))) if cell("qty") else len(refs)
        except ValueError:
            qty = len(refs)
        out.append({"refs": refs, "value": cell("value"), "footprint": cell("footprint"),
                    "part_number": cell("part_number"), "qty": qty})
    return out
