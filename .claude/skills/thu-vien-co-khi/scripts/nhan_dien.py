"""Nhan dien chi tiet co khi (oc luc giac chim, dai oc luc giac) tu 1 file DXF thu vien.

Cach dung:  python nhan_dien.py <file.dxf> [catalog.json]
- Pha (explode) moi block -> gom hinh theo vung -> gan vao nhan chu gan nhat (M4, M5...)
- Phan loai tung hinh chieu, do kich thuoc, so voi tieu chuan ISO 4762 / ISO 4032
- Ghi/cap nhat catalog.json; muc lech tieu chuan danh dau "can_xac_nhan".
"""
import collections, json, re, sys
from pathlib import Path
import ezdxf
from ezdxf import bbox

# Tieu chuan tham chieu (mm)
ISO4762 = {  # oc luc giac chim dau tru: dk, k, s, t
    "M3": (5.5, 3, 2.5, 1.3), "M4": (7, 4, 3, 2), "M5": (8.5, 5, 4, 2.5), "M6": (10, 6, 5, 3),
    "M8": (13, 8, 6, 4), "M10": (16, 10, 8, 5), "M12": (18, 12, 10, 6)}
ISO4032 = {  # dai oc luc giac: s, m
    "M3": (5.5, 2.4), "M4": (7, 3.2), "M5": (8, 4.7), "M6": (10, 5.2),
    "M8": (13, 6.8), "M10": (16, 8.4), "M12": (18, 10.8)}
TOL = 0.1


def flatten(msp):
    out, stack = [], list(msp)
    while stack:
        e = stack.pop()
        if e.dxftype() == "INSERT":
            stack.extend(e.virtual_entities())
        elif e.dxftype() not in ("DIMENSION", "ATTRIB", "ATTDEF"):
            out.append(e)
    return out


def cluster(ents, tol=0.3):
    bs = [bbox.extents([e]) for e in ents]
    p = list(range(len(ents)))
    def f(i):
        while p[i] != i:
            p[i] = p[p[i]]; i = p[i]
        return i
    for i, a in enumerate(bs):
        for j in range(i + 1, len(bs)):
            b = bs[j]
            if (a.extmin.x - tol <= b.extmax.x and b.extmin.x - tol <= a.extmax.x and
                    a.extmin.y - tol <= b.extmax.y and b.extmin.y - tol <= a.extmax.y):
                p[f(i)] = f(j)
    g = collections.defaultdict(list)
    for i in range(len(ents)):
        g[f(i)].append(ents[i])
    return list(g.values())


def r(v):
    return round(float(v), 2)


def classify(grp):
    b = bbox.extents(grp)
    cnt = collections.Counter(e.dxftype() for e in grp)
    polys = [e for e in grp if e.dxftype() == "LWPOLYLINE"]
    circles = sorted((2 * e.dxf.radius for e in grp if e.dxftype() == "CIRCLE"), reverse=True)
    # Hinh chieu dung oc luc giac chim: polyline kin 16 dinh (dau + than + vat mep)
    p16 = [p for p in polys if len(p) == 16]
    if p16:
        pts = list(p16[0].get_points()); x0 = b.extmin.x; y0 = b.extmin.y
        xs = sorted({r(p[0] - x0) for p in pts}); ys = sorted({r(p[1] - y0) for p in pts})
        k = xs[2]; d = r(ys[-3] - ys[2])
        sock = [e for e in grp if e.dxftype() == "LINE" and abs(e.dxf.start.y - e.dxf.end.y) < 1e-6
                and min(e.dxf.start.x, e.dxf.end.x) - x0 < 0.01 and max(e.dxf.start.x, e.dxf.end.x) - x0 < k]
        t = r(max(max(e.dxf.start.x, e.dxf.end.x) for e in sock) - x0) if sock else None
        ren = [e for e in grp if e.dxftype() == "LINE" and e.dxf.layer.upper() == "REN"]
        b_ren = r(b.extmax.x - min(min(e.dxf.start.x, e.dxf.end.x) for e in ren)) if ren else None
        return "oc_dung", dict(d=d, dk=r(b.size.y), k=k, L=r(b.size.x - k), t=t, ren=b_ren)
    # Hinh chieu bang oc: 2 vong tron + luc giac (6 dinh)
    p6 = [p for p in polys if len(p) == 6]
    if p6 and circles:
        hb = bbox.extents(p6)
        return "oc_bang", dict(dk=r(circles[0]), s=r(min(hb.size.x, hb.size.y)))
    # Dai oc: nhin canh (cung tron vat mep) hoac nhin bang (2 vong tron + luc giac)
    if cnt["ARC"] >= 6 and not circles:
        return "dai_oc_goc", dict(m=r(b.size.x), e=r(b.size.y))
    if cnt["ARC"] >= 4 and not circles:
        return "dai_oc_canh", dict(m=r(b.size.x), s=r(b.size.y))
    if len(circles) >= 2:
        return "dai_oc_bang", dict(s=r(circles[0]), d1=r(circles[-1]), e=r(max(b.size.x, b.size.y)))
    return "khong_ro", dict(w=r(b.size.x), h=r(b.size.y), n=len(grp))


def check(vals, ref, names):
    lech = []
    for n, rv in zip(names, ref):
        v = vals.get(n)
        if v is not None and abs(v - rv) > TOL:
            lech.append(f"{n}={v} (chuan {rv})")
    return lech


def main(path, cat_path=None):
    doc = ezdxf.readfile(path)
    msp = doc.modelspace()
    labels = []
    for t in msp.query("TEXT MTEXT"):
        s = (t.dxf.text if t.dxftype() == "TEXT" else t.text).strip().upper()
        if re.fullmatch(r"M\d+(\.\d+)?", s):
            labels.append((s, t.dxf.insert.y))
    ents = [e for e in flatten(msp) if e.dxftype() not in ("TEXT", "MTEXT")
            and e.dxf.layer.upper() not in ("C", "CENTER", "DEFPOINTS")]
    rows = collections.defaultdict(list)
    for g in cluster(ents):
        cy = bbox.extents(g).center.y
        lab = min(labels, key=lambda l: abs(l[1] - cy))[0] if labels else "?"
        rows[lab].append(classify(g))

    items = []
    for size, views in sorted(rows.items(), key=lambda kv: float(kv[0][1:])):
        v = collections.defaultdict(dict)
        for kind, val in views:
            v[kind].update(val)
        if "oc_dung" in v or "oc_bang" in v:
            s = {**v.get("oc_bang", {}), **v.get("oc_dung", {})}
            lech = check(s, ISO4762.get(size, ()), ("dk", "k", "s", "t"))
            items.append(dict(ma=f"SHCS_{size}x{s.get('L', '?'):g}", loai="oc luc giac chim dau tru",
                              tieu_chuan="ISO 4762 / DIN 912", co_ren=size, kich_thuoc=s,
                              trang_thai="can_xac_nhan" if lech else "khop_tieu_chuan", lech=lech, nguon=Path(path).name))
        if any(k.startswith("dai_oc") for k in v):
            n = {}
            for k in ("dai_oc_goc", "dai_oc_canh", "dai_oc_bang"):
                n.update(v.get(k, {}))
            lech = check(n, ISO4032.get(size, ()), ("s", "m"))
            items.append(dict(ma=f"NUT_{size}", loai="dai oc luc giac", tieu_chuan="ISO 4032",
                              co_ren=size, kich_thuoc=n,
                              trang_thai="can_xac_nhan" if lech else "khop_tieu_chuan", lech=lech, nguon=Path(path).name))
        if v.get("khong_ro"):
            items.append(dict(ma=f"?_{size}", loai="khong nhan dien duoc", co_ren=size,
                              kich_thuoc=v["khong_ro"], trang_thai="can_xac_nhan", lech=[], nguon=Path(path).name))

    if cat_path:
        cp = Path(cat_path)
        cat = json.loads(cp.read_text(encoding="utf-8")) if cp.exists() else {"chi_tiet": []}
        old = {i["ma"]: i for i in cat["chi_tiet"]}
        for it in items:
            if old.get(it["ma"], {}).get("trang_thai") == "da_duyet":
                continue  # khong ghi de muc nguoi dung da duyet
            old[it["ma"]] = it
        cat["chi_tiet"] = sorted(old.values(), key=lambda i: i["ma"])
        cp.write_text(json.dumps(cat, ensure_ascii=False, indent=1), encoding="utf-8")
    return items


if __name__ == "__main__":
    for it in main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None):
        print(f"{it['ma']:14} {it['trang_thai']:16} {it['kich_thuoc']}  {'; '.join(it['lech'])}")
