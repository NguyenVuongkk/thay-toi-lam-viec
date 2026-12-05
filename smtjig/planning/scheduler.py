"""Lập kế hoạch sản xuất: tạo job từ chi tiết + chương trình CAM, xếp lịch máy, dự báo ngày giao.

Thuật toán xếp lịch (heuristic "list scheduling" có điều phối):
1. Máy CNC (kind='cnc_mill', active) bắt đầu rảnh tại max(bây giờ, kết thúc job đang chạy).
   Job running giữ nguyên máy; job done chỉ dùng làm mốc ràng buộc thứ tự.
2. Lặp: chọn máy rảnh sớm nhất còn job "sẵn sàng" (mọi job đi trước đã có lịch) và
   lắp vừa (phôi ≤ hành trình X/Y, cho phép xoay 90°). Trên máy đó:
   a. J0 = job khẩn nhất theo khóa (priority giảm dần, hạn giao EDD tăng dần, mã đơn).
   b. Gom vật liệu: nếu máy vừa chạy vật liệu M ≠ vật liệu J0, ưu tiên một job cùng
      vật liệu M, cùng priority, đã sẵn sàng, với điều kiện hạn của nó không quá
      `group_window_days` ngày làm việc sau hạn J0 VÀ chèn vào không làm J0 trễ hạn
      (J0 không có hạn → luôn được gom).
      Job liền sau cùng vật liệu được giảm thời gian gá (setup × `same_material_setup_factor`).
   c. Lấp khe: nếu J0 phải chờ job đi trước (mặt trên chưa xong) thì chạy trước một job
      khác kết thúc kịp trước khi J0 sẵn sàng.
3. Lắp ráp/QC xếp trên "máy" kind='assembly': lắp ráp chỉ bắt đầu khi mọi job gia công
   của đơn xong VÀ ngày vật tư về (purchasing.material_ready_date); QC sau lắp ráp.
   Thời lượng lắp ráp = est / assembly_workers.
Mọi mốc thời gian đều theo lịch làm việc (planning.calendar).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from ..auth import require as _require
from ..db import Database, now_str
from ..documents.fmt import minutes_text, num, parse_date, parse_dt, vn_date, vn_datetime
from .calendar import WorkCalendar, get_calendar

SIDE_NAMES = {"top": "MẶT TRÊN", "bottom": "MẶT DƯỚI"}
JOB_KINDS = {"machining": "Gia công", "assembly": "Lắp ráp", "qc": "Kiểm tra (QC)"}
JOB_STATUSES = {"pending": "Chờ", "running": "Đang chạy", "done": "Xong", "blocked": "Chờ vật tư"}
DEFAULT_SETUP_FACTOR = 0.7     # cùng vật liệu với job liền trước → setup còn 70% (giảm 30%)
DEFAULT_GROUP_WINDOW_DAYS = 2
CLOSED_ORDER_STATUSES = ("delivered", "cancelled")
_FAR = datetime(9999, 1, 1)
_DT = "%Y-%m-%d %H:%M:%S"


def _fmt(dt: Optional[datetime]) -> Optional[str]:
    return dt.strftime(_DT) if dt else None


def _setting_float(db: Database, key: str, default: float) -> float:
    try:
        return float(db.get_setting(key, str(default)) or default)
    except (TypeError, ValueError):
        return default


def material_label(material: Optional[str], thickness: Optional[float]) -> str:
    if not material:
        return ""
    return f"{material} {num(thickness)}mm" if thickness else str(material)


def parse_tools(s: Any) -> list[str]:
    if not s:
        return []
    if isinstance(s, (list, tuple)):
        return [str(t) for t in s]
    s = str(s)
    try:
        v = json.loads(s)
        if isinstance(v, list):
            return [str(t) for t in v]
    except (ValueError, TypeError):
        pass
    return [t.strip() for t in re.split(r"[\n;|]+", s) if t.strip()]


# ================================================================== tạo job
def create_jobs_for_order(db: Database, order_id: int, replace: bool = True) -> list[int]:
    """Tạo production_jobs cho đơn từ jig_parts (make='cnc') + cam_programs.

    replace=True: xóa các job pending/blocked cũ của đơn trước khi tạo (job running/done giữ nguyên).
    """
    o = db.q1("SELECT * FROM orders WHERE id=?", (order_id,))
    if not o:
        raise KeyError(f"Không tìm thấy đơn hàng id={order_id}")
    if replace:
        db.x("DELETE FROM production_jobs WHERE order_id=? AND status IN ('pending','blocked')", (order_id,))
    existing = {(r["cam_program_id"], r["kind"]) for r in
                db.q("SELECT cam_program_id, kind FROM production_jobs WHERE order_id=?", (order_id,))}
    prio = db.q1("SELECT COALESCE(MAX(priority),0) p FROM production_jobs WHERE order_id=?", (order_id,))["p"]
    ids: list[int] = []
    parts = db.q("SELECT * FROM jig_parts WHERE order_id=? AND COALESCE(make,'cnc')='cnc' ORDER BY part_no, id",
                 (order_id,))
    for p in parts:
        progs = db.q("SELECT * FROM cam_programs WHERE jig_part_id=? "
                     "ORDER BY CASE side WHEN 'top' THEN 0 ELSE 1 END, program_no", (p["id"],))
        for cp in progs:
            if (cp["id"], "machining") in existing:
                continue
            qty = int(p["qty"] or 1)
            est = float(cp["setup_minutes"] or 0) + float(cp["cut_minutes"] or 0) * qty
            title = f"{p['part_no']} - {p['name']} - {SIDE_NAMES.get(cp['side'], cp['side'].upper())}"
            ids.append(db.insert("production_jobs", order_id=order_id, jig_part_id=p["id"],
                                 cam_program_id=cp["id"], kind="machining", title=title, qty=qty,
                                 est_minutes=round(est, 1), status="pending", priority=prio,
                                 material=material_label(p["material"], p["thickness"])))
    # lắp ráp + QC
    asm_min = 0.0
    d = db.q1("SELECT design_json FROM designs WHERE order_id=? ORDER BY approved_at IS NULL, version DESC LIMIT 1",
              (order_id,))
    if d:
        try:
            asm_min = float(json.loads(d["design_json"]).get("assembly_minutes") or 0)
        except (ValueError, TypeError):
            asm_min = 0.0
    qty = int(o["quantity"] or 1)
    asm_machine = db.q1("SELECT id FROM machines WHERE kind='assembly' AND active=1 ORDER BY id LIMIT 1")
    mid = asm_machine["id"] if asm_machine else None
    kinds = {r["kind"] for r in db.q("SELECT kind FROM production_jobs WHERE order_id=?", (order_id,))}
    if "assembly" not in kinds:
        ids.append(db.insert("production_jobs", order_id=order_id, kind="assembly", machine_id=mid,
                             title=f"Lắp ráp {o['code']} ({qty} bộ)", qty=qty,
                             est_minutes=round(asm_min * qty, 1), status="pending", priority=prio))
    if "qc" not in kinds:
        qc_min = _setting_float(db, "qc_minutes_base", 20) + _setting_float(db, "qc_minutes_per_set", 10) * qty
        ids.append(db.insert("production_jobs", order_id=order_id, kind="qc", machine_id=mid,
                             title=f"Kiểm tra & đóng gói {o['code']} ({qty} bộ)", qty=qty,
                             est_minutes=round(qc_min, 1), status="pending", priority=prio))
    db.insert("order_history", order_id=order_id, at=now_str(), event=f"Tạo {len(ids)} công việc sản xuất")
    return ids


def set_order_priority(db: Database, order_id: int, priority: int) -> None:
    db.x("UPDATE production_jobs SET priority=? WHERE order_id=?", (int(priority), order_id))


# ================================================================== mô hình mô phỏng
@dataclass
class _Job:
    id: int
    order_id: int
    kind: str
    status: str
    title: str
    est: float
    setup: float = 0.0
    material: str = ""
    stock_x: float = 0.0
    stock_y: float = 0.0
    part_id: Optional[int] = None
    side: str = "top"
    priority: int = 0
    due: Optional[datetime] = None
    machine_id: Optional[int] = None
    preds: list = field(default_factory=list)
    release: Optional[datetime] = None        # không được bắt đầu trước (vật tư về)
    start: Optional[datetime] = None
    end: Optional[datetime] = None
    seq_hint: int = 0
    order_code: str = ""

    @property
    def scheduled(self) -> bool:
        return self.end is not None

    def key(self) -> tuple:
        return (-self.priority, self.due or _FAR, self.order_id, self.seq_hint)


@dataclass
class _Machine:
    id: Optional[int]
    name: str
    kind: str
    travel_x: float
    travel_y: float
    avail: datetime
    last_mat: Optional[str] = None
    queue: list = field(default_factory=list)

    def fits(self, j: _Job) -> bool:
        if self.kind != "cnc_mill":
            return True
        a, b = sorted([j.stock_x or 0, j.stock_y or 0], reverse=True)
        tx, ty = sorted([self.travel_x or 0, self.travel_y or 0], reverse=True)
        return a <= tx + 1e-6 and b <= ty + 1e-6


def _pool_of(kind: str) -> str:
    return "cnc_mill" if kind == "machining" else "assembly"


class _Planner:
    def __init__(self, db: Database, now: Optional[datetime] = None,
                 setup_factor: Optional[float] = None, group_window_days: Optional[int] = None):
        self.db = db
        self.cal: WorkCalendar = get_calendar(db)
        self.now = self.cal.next_work_moment((now or datetime.now()).replace(second=0, microsecond=0))
        self.setup_factor = (setup_factor if setup_factor is not None
                             else _setting_float(db, "sched_same_material_setup_factor", DEFAULT_SETUP_FACTOR))
        self.group_window = int(group_window_days if group_window_days is not None
                                else _setting_float(db, "sched_group_window_days", DEFAULT_GROUP_WINDOW_DAYS))
        self.workers = max(1.0, _setting_float(db, "assembly_workers", 1))
        from .actuals import time_factor
        self.factors = {k: time_factor(db, k) for k in ("machining", "assembly")}
        self.warnings: list[str] = []
        self.jobs: dict[int, _Job] = {}
        self.machines: list[_Machine] = []
        self._load()

    # ---------------------------------------------------------- nạp dữ liệu
    def _due_dt(self, s: Optional[str]) -> Optional[datetime]:
        d = parse_date(s)
        return self.cal.day_end(d) if d else None

    def _load(self) -> None:
        db = self.db
        for m in db.q("SELECT * FROM machines WHERE active=1 AND kind IN ('cnc_mill','assembly') ORDER BY id"):
            self.machines.append(_Machine(m["id"], m["name"], m["kind"], m["travel_x"] or 0, m["travel_y"] or 0,
                                          self.now))
        if not any(m.kind == "assembly" for m in self.machines):
            self.machines.append(_Machine(None, "Lắp ráp", "assembly", 0, 0, self.now))
        rows = db.q(f"""
            SELECT j.*, o.code AS order_code, o.promised_date, o.requested_date,
                   p.stock_x, p.stock_y, cp.side AS cp_side, cp.setup_minutes AS cp_setup
            FROM production_jobs j JOIN orders o ON o.id=j.order_id
            LEFT JOIN jig_parts p ON p.id=j.jig_part_id
            LEFT JOIN cam_programs cp ON cp.id=j.cam_program_id
            WHERE o.status NOT IN ({','.join('?' * len(CLOSED_ORDER_STATUSES))})
            ORDER BY j.order_id, j.id""", CLOSED_ORDER_STATUSES)
        for i, r in enumerate(rows):
            side = r["cp_side"] or ("bottom" if SIDE_NAMES["bottom"] in (r["title"] or "") else "top")
            j = _Job(id=r["id"], order_id=r["order_id"], kind=r["kind"], status=r["status"], title=r["title"],
                     est=float(r["est_minutes"] or 0), setup=float(r["cp_setup"] or 0),
                     material=r["material"] or "", stock_x=float(r["stock_x"] or 0),
                     stock_y=float(r["stock_y"] or 0), part_id=r["jig_part_id"], side=side,
                     priority=int(r["priority"] or 0),
                     due=self._due_dt(r["promised_date"] or r["requested_date"]),
                     machine_id=r["machine_id"], seq_hint=i, order_code=r["order_code"])
            self._scale(j)
            if j.status == "done":
                j.end = parse_dt(r["finished_at"]) or parse_dt(r["planned_end"]) or self.now
                j.start = parse_dt(r["started_at"]) or j.end
            elif j.status == "running":
                st = parse_dt(r["started_at"]) or self.now
                j.start = st
                j.end = max(self.cal.add_work_minutes(st, j.est), self.now)
            self.jobs[j.id] = j
        self._build_preds()
        # máy đang chạy job
        for j in self.jobs.values():
            if j.status == "running":
                m = self._machine(j.machine_id, _pool_of(j.kind))
                if m is None:
                    continue
                m.avail = max(m.avail, j.end)
                m.last_mat = j.material or m.last_mat
                m.queue.append(j)

    def _machine(self, mid: Optional[int], pool: str) -> Optional[_Machine]:
        for m in self.machines:
            if m.id == mid and m.kind == pool:
                return m
        return next((m for m in self.machines if m.kind == pool), None)

    def _build_preds(self) -> None:
        by_order: dict[int, list[_Job]] = {}
        for j in self.jobs.values():
            by_order.setdefault(j.order_id, []).append(j)
        for oid, lst in by_order.items():
            mach = [j for j in lst if j.kind == "machining"]
            asm = [j for j in lst if j.kind == "assembly"]
            for j in mach:
                if j.side == "bottom" and j.part_id is not None:
                    j.preds = [k.id for k in mach if k.part_id == j.part_id and k.side == "top"]
            for j in asm:
                j.preds = [k.id for k in mach]
            for j in lst:
                if j.kind == "qc":
                    j.preds = [k.id for k in (asm or mach)]
            if any(j.kind == "assembly" and j.status in ("pending", "blocked") for j in asm) and oid > 0:
                self._set_release(oid, asm)

    def _set_release(self, order_id: int, asm: list[_Job]) -> None:
        from ..purchasing.service import material_ready_date
        d = material_ready_date(self.db, order_id)
        rel = None
        if d and d > self.now.date():
            rel = self.cal.next_work_moment(self.cal.day_start(d))
        for j in asm:
            j.release = rel
            if j.status in ("pending", "blocked"):
                j.status = "blocked" if rel else "pending"

    # ---------------------------------------------------------- mô phỏng
    def _scale(self, j: _Job) -> None:
        """Nhân hệ số thời gian (thực tế/dự kiến) cho việc chưa xong."""
        f = self.factors.get(j.kind, 1.0)
        if j.status != "done" and f != 1.0:
            j.est *= f
            j.setup *= f

    def add_virtual(self, j: _Job) -> None:
        self._scale(j)
        self.jobs[j.id] = j

    def duration(self, j: _Job, m: _Machine) -> float:
        d = j.est
        if j.kind == "machining" and j.material and m.last_mat == j.material:
            d -= j.setup * (1.0 - self.setup_factor)
        elif j.kind == "assembly":
            d = j.est / self.workers
        return max(0.0, d)

    def ready_time(self, j: _Job) -> datetime:
        t = self.now
        for p in j.preds:
            pj = self.jobs.get(p)
            if pj is not None and pj.end is not None:
                t = max(t, pj.end)
        if j.release:
            t = max(t, j.release)
        return self.cal.next_work_moment(t)

    def _preds_scheduled(self, j: _Job) -> bool:
        return all(self.jobs[p].end is not None for p in j.preds if p in self.jobs)

    def _fits_any(self, j: _Job) -> bool:
        return any(m.fits(j) for m in self.machines if m.kind == _pool_of(j.kind))

    def _can_run(self, j: _Job, m: _Machine) -> bool:
        if m.kind != _pool_of(j.kind):
            return False
        if m.fits(j):
            return True
        # không máy nào vừa → cho máy hành trình lớn nhất
        pool = [x for x in self.machines if x.kind == m.kind]
        biggest = max(pool, key=lambda x: (x.travel_x or 0) * (x.travel_y or 0))
        return m is biggest and not self._fits_any(j)

    def run(self) -> None:
        todo = [j for j in self.jobs.values() if j.status in ("pending", "blocked")]
        for j in todo:
            if j.kind == "machining" and not self._fits_any(j):
                self.warnings.append(f"{j.order_code}: phôi {j.stock_x:g}x{j.stock_y:g} của '{j.title}' "
                                     "vượt hành trình mọi máy, tạm xếp vào máy lớn nhất")
        remaining = set(j.id for j in todo)
        while remaining:
            ready = [self.jobs[i] for i in remaining if self._preds_scheduled(self.jobs[i])]
            if not ready:
                self.warnings.append("Có ràng buộc vòng giữa các công việc, bỏ qua phần còn lại")
                break
            chosen = None
            for m in sorted(self.machines, key=lambda m: (m.avail, m.id or 0)):
                elig = [j for j in ready if self._can_run(j, m)]
                if elig:
                    chosen = (m, self._pick(m, elig))
                    break
            if chosen is None:
                for j in ready:
                    self.warnings.append(f"Không có máy phù hợp cho '{j.title}'")
                    remaining.discard(j.id)
                continue
            m, j = chosen
            start = max(m.avail, self.ready_time(j))
            start = self.cal.next_work_moment(start)
            dur = self.duration(j, m)
            j.start = start
            j.end = self.cal.add_work_minutes(start, dur)
            j.machine_id = m.id
            m.avail = j.end
            if j.kind == "machining":
                m.last_mat = j.material or None
            m.queue.append(j)
            remaining.discard(j.id)

    def _pick(self, m: _Machine, elig: list[_Job]) -> _Job:
        elig = sorted(elig, key=lambda j: j.key())
        j0 = elig[0]
        r0 = self.ready_time(j0)
        start0 = max(m.avail, r0)
        # (b) gom cùng vật liệu (chỉ khi không làm J0 trễ hạn thêm)
        if m.kind == "cnc_mill" and m.last_mat and j0.material != m.last_mat:
            for j in elig[1:]:
                if j.material != m.last_mat or j.priority != j0.priority or self.ready_time(j) > m.avail:
                    continue
                if j0.due is None:
                    return j
                if j.due is None or j.due.date() > self.cal.add_work_days(j0.due.date(), self.group_window):
                    continue
                end_j = self.cal.add_work_minutes(m.avail, self.duration(j, m))
                end0 = self.cal.add_work_minutes(max(end_j, r0), j0.est)
                if end0 <= j0.due:
                    return j
        # (c) lấp khe khi J0 phải chờ
        if start0 > m.avail:
            for j in elig[1:]:
                if self.ready_time(j) <= m.avail and \
                        self.cal.add_work_minutes(m.avail, self.duration(j, m)) <= start0:
                    return j
        return j0

    # ---------------------------------------------------------- kết quả
    def summary(self) -> dict:
        sched = [j for j in self.jobs.values() if j.status not in ("done",) and j.end is not None]
        ends = [j.end for j in sched]
        mk_end = max(ends) if ends else None
        late_jobs = [j for j in sched if j.due and j.end > j.due]
        order_end: dict[int, _Job] = {}
        for j in sched:
            if j.order_id not in order_end or j.end > order_end[j.order_id].end:
                order_end[j.order_id] = j
        late_orders = sorted({j.order_code for j in order_end.values() if j.due and j.end > j.due})
        per_machine = {}
        for m in self.machines:
            q = [j for j in m.queue if j.status != "done"]
            if q:
                per_machine[m.name] = {"jobs": len(q), "end": _fmt(max(j.end for j in q))}
        return {
            "now": _fmt(self.now),
            "jobs": len(sched),
            "makespan_end": _fmt(mk_end),
            "makespan_minutes": round(self.cal.work_minutes_between(self.now, mk_end), 1) if mk_end else 0.0,
            "late_jobs": len(late_jobs),
            "late_orders": late_orders,
            "machines": per_machine,
            "warnings": list(dict.fromkeys(self.warnings)),
        }


# ================================================================== API
def reschedule(db: Database, now: Optional[datetime] = None, setup_factor: Optional[float] = None,
               group_window_days: Optional[int] = None) -> dict:
    """Lập lịch lại mọi job pending/blocked, ghi machine_id/seq/planned_start/planned_end."""
    pl = _Planner(db, now, setup_factor, group_window_days)
    pl.run()
    cur = db.conn.cursor()
    for m in pl.machines:
        seq = 0
        for j in m.queue:
            if j.id <= 0:
                continue
            seq += 1
            if j.status == "running":
                cur.execute("UPDATE production_jobs SET seq=?, planned_start=?, planned_end=? WHERE id=?",
                            (seq, _fmt(j.start), _fmt(j.end), j.id))
            else:
                cur.execute("UPDATE production_jobs SET machine_id=?, seq=?, planned_start=?, planned_end=?, "
                            "status=? WHERE id=?",
                            (m.id, seq, _fmt(j.start), _fmt(j.end), j.status, j.id))
    db.conn.commit()
    return pl.summary()


def estimate_delivery(db: Database, machining: list[dict], assembly_minutes: float, purchase_lead_days: int,
                      start: Optional[datetime] = None, qc_minutes: Optional[float] = None) -> dict:
    """Mô phỏng (không ghi DB) một đơn giả định xếp sau hàng đợi hiện tại.

    machining: [dict(title, minutes, material, stock_x, stock_y, [setup_minutes], [side], [part])]
    """
    pl = _Planner(db, start)
    vid = -1
    vids = []
    by_part: dict[str, list[_Job]] = {}
    for i, m in enumerate(machining or []):
        j = _Job(id=vid, order_id=-1, kind="machining", status="pending", title=m.get("title", f"Chi tiết {i + 1}"),
                 est=float(m.get("minutes") or 0), setup=float(m.get("setup_minutes") or 0),
                 material=m.get("material") or "", stock_x=float(m.get("stock_x") or 0),
                 stock_y=float(m.get("stock_y") or 0), side=m.get("side", "top"), priority=-10 ** 6,
                 seq_hint=10 ** 6 + i, order_code="(dự kiến)")
        if m.get("part"):
            j.part_id = -(abs(hash(m["part"])) % 10 ** 9) - 1
            by_part.setdefault(m["part"], []).append(j)
        pl.add_virtual(j)
        vids.append(vid)
        vid -= 1
    for lst in by_part.values():
        tops = [j.id for j in lst if j.side == "top"]
        for j in lst:
            if j.side == "bottom":
                j.preds = tops
    today = pl.now.date()
    lead = max(0, int(purchase_lead_days or 0))
    mat_date = pl.cal.add_work_days(today, lead) if lead else today
    mat_ready = pl.now if lead == 0 else pl.cal.next_work_moment(pl.cal.day_start(mat_date))
    asm = _Job(id=vid, order_id=-1, kind="assembly", status="pending", title="Lắp ráp (dự kiến)",
               est=float(assembly_minutes or 0), priority=-10 ** 6, preds=list(vids), release=mat_ready,
               seq_hint=2 * 10 ** 6, order_code="(dự kiến)")
    pl.add_virtual(asm)
    qc = None
    if qc_minutes:
        qc = _Job(id=vid - 1, order_id=-1, kind="qc", status="pending", title="QC (dự kiến)",
                  est=float(qc_minutes), priority=-10 ** 6, preds=[asm.id], seq_hint=2 * 10 ** 6 + 1)
        pl.add_virtual(qc)
    pl.run()
    vjobs = [pl.jobs[i] for i in vids]
    first_start = min((j.start for j in vjobs if j.start), default=pl.now)
    mach_end = max((j.end for j in vjobs if j.end), default=pl.now)
    last = qc or asm
    asm_end = last.end or mach_end
    buffer_days = int(_setting_float(db, "qc_buffer_days", 1))
    delivery = pl.cal.add_work_days(asm_end.date(), buffer_days)
    names = {m.id: m.name for m in pl.machines}
    backlog = sum(j.est for j in pl.jobs.values() if j.id > 0 and j.kind == "machining"
                  and j.status in ("pending", "blocked", "running"))
    details = [{"title": j.title, "machine": names.get(j.machine_id, ""), "minutes": round(j.est, 1),
                "start": j.start, "end": j.end} for j in vjobs + [asm] + ([qc] if qc else [])]
    return {
        "start": pl.now,
        "machining_end": mach_end,
        "materials_ready": mat_date,
        "assembly_end": asm_end,
        "delivery_date": delivery,
        "queue_minutes_before": round(pl.cal.work_minutes_between(pl.now, first_start), 1) if vjobs else 0.0,
        "backlog_minutes": round(backlog, 1),
        "work_days": pl.cal.work_days_between(today, delivery),
        "details": details,
        "warnings": pl.warnings,
    }


# ------------------------------------------------------------------ hàng đợi / tiến độ
_QUEUE_SQL = """
SELECT j.*, o.code AS order_code, o.promised_date, o.requested_date, m.name AS machine_name, m.kind AS machine_kind,
       p.part_no, p.name AS part_name, p.material AS part_material, p.thickness, p.stock_x, p.stock_y,
       cp.side, cp.program_no, cp.path AS program_path, cp.tools AS program_tools
FROM production_jobs j JOIN orders o ON o.id=j.order_id
LEFT JOIN machines m ON m.id=j.machine_id
LEFT JOIN jig_parts p ON p.id=j.jig_part_id
LEFT JOIN cam_programs cp ON cp.id=j.cam_program_id
"""


def machine_queue(db: Database, machine_id: Optional[int] = None, include_done: bool = False) -> list[dict]:
    where = [] if include_done else ["j.status != 'done'"]
    params: list = []
    if machine_id is not None:
        where.append("j.machine_id=?")
        params.append(machine_id)
    sql = _QUEUE_SQL + (" WHERE " + " AND ".join(where) if where else "") + \
        " ORDER BY m.id IS NULL, m.id, CASE j.status WHEN 'running' THEN 0 ELSE 1 END, j.seq, j.planned_start, j.id"
    out = []
    for r in db.q(sql, params):
        d = dict(r)
        d["kind_name"] = JOB_KINDS.get(d["kind"], d["kind"])
        d["status_name"] = JOB_STATUSES.get(d["status"], d["status"])
        d["side_name"] = SIDE_NAMES.get(d["side"] or "", "")
        out.append(d)
    return out


def _order_jobs(db: Database, order_id: int) -> list[Any]:
    return db.q("SELECT * FROM production_jobs WHERE order_id=?", (order_id,))


def start_job(db: Database, job_id: int, operator: str = "") -> None:
    _require(db, "prod.run")
    j = db.q1("SELECT * FROM production_jobs WHERE id=?", (job_id,))
    if not j:
        raise KeyError(f"Không tìm thấy công việc id={job_id}")
    if j["status"] == "done":
        raise ValueError("Công việc đã hoàn thành")
    jobs = _order_jobs(db, j["order_id"])
    if j["kind"] == "machining" and j["cam_program_id"]:
        cp = db.q1("SELECT side FROM cam_programs WHERE id=?", (j["cam_program_id"],))
        if cp and cp["side"] == "bottom":
            tops = db.q("""SELECT pj.status FROM production_jobs pj JOIN cam_programs c ON c.id=pj.cam_program_id
                           WHERE pj.jig_part_id=? AND c.side='top'""", (j["jig_part_id"],))
            if any(t["status"] != "done" for t in tops):
                raise ValueError("Phải gia công xong mặt trên trước khi gá mặt dưới")
    if j["kind"] == "assembly":
        if any(x["kind"] == "machining" and x["status"] != "done" for x in jobs):
            raise ValueError("Chưa gia công xong toàn bộ chi tiết của đơn")
        from ..purchasing.service import order_material_status
        st = order_material_status(db, j["order_id"])
        if not st["ready"]:
            raise ValueError("Vật tư chưa về đủ: " + ", ".join(m["code"] for m in st["missing"]))
    if j["kind"] == "qc" and any(x["kind"] == "assembly" and x["status"] != "done" for x in jobs):
        raise ValueError("Chưa lắp ráp xong")
    db.update("production_jobs", job_id, status="running", started_at=now_str(), operator=operator or "")
    o = db.q1("SELECT status FROM orders WHERE id=?", (j["order_id"],))
    if j["kind"] == "machining" and o["status"] in ("quoting", "design_review"):
        from ..orders import set_status
        set_status(db, j["order_id"], "machining", "bắt đầu gia công")
    if j["kind"] == "assembly" and o["status"] in ("quoting", "design_review", "machining"):
        from ..orders import set_status
        set_status(db, j["order_id"], "assembly", "bắt đầu lắp ráp")


def finish_job(db: Database, job_id: int, actual_minutes: Optional[float] = None) -> None:
    """Báo xong việc. actual_minutes: giờ thực tế (phút, cả việc) người dùng nhập; None = tự đo
    từ lúc bấm Bắt đầu đến lúc Hoàn thành (theo lịch làm việc). Số thực tế dùng để tự chỉnh hệ số."""
    _require(db, "prod.run")
    from ..orders import set_status
    from .actuals import measured_minutes, record_actual
    j = db.q1("SELECT * FROM production_jobs WHERE id=?", (job_id,))
    if not j:
        raise KeyError(f"Không tìm thấy công việc id={job_id}")
    t = now_str()
    db.update("production_jobs", job_id, status="done", finished_at=t, started_at=j["started_at"] or t)
    if actual_minutes is None and j["started_at"]:
        actual_minutes = measured_minutes(db, j["started_at"], t)
    if actual_minutes and actual_minutes > 0:
        record_actual(db, job_id, actual_minutes)
    jobs = _order_jobs(db, j["order_id"])
    o = db.q1("SELECT status FROM orders WHERE id=?", (j["order_id"],))
    mach = [x for x in jobs if x["kind"] == "machining"]
    rest = [x for x in jobs if x["kind"] in ("assembly", "qc")]
    if j["kind"] == "machining" and all(x["status"] == "done" for x in mach) \
            and o["status"] in ("quoting", "design_review", "machining"):
        set_status(db, j["order_id"], "assembly", "đã gia công xong mọi chi tiết")
        o = db.q1("SELECT status FROM orders WHERE id=?", (j["order_id"],))
    if j["kind"] == "assembly":
        try:
            from ..purchasing.service import consume_order_materials
            consume_order_materials(db, j["order_id"])
        except Exception:  # pragma: no cover
            pass
    if j["kind"] in ("assembly", "qc") and all(x["status"] == "done" for x in mach + rest) \
            and o["status"] in ("quoting", "design_review", "machining", "assembly"):
        set_status(db, j["order_id"], "waiting_delivery", "đã lắp ráp và kiểm tra xong")


def order_progress(db: Database, order_id: int) -> dict:
    jobs = _order_jobs(db, order_id)
    total = sum(float(j["est_minutes"] or 0) for j in jobs)
    cal = get_calendar(db)
    now = datetime.now()
    done = 0.0
    for j in jobs:
        est = float(j["est_minutes"] or 0)
        if j["status"] == "done":
            done += est
        elif j["status"] == "running" and j["started_at"]:
            done += min(est * 0.95, cal.work_minutes_between(parse_dt(j["started_at"]), now))
    ends = [parse_dt(j["planned_end"]) for j in jobs if j["status"] != "done" and j["planned_end"]]
    est_finish = max(ends) if ends else None
    pct = (100.0 * done / total) if total > 0 else (100.0 if jobs and all(j["status"] == "done" for j in jobs) else 0.0)
    delivery = cal.add_work_days(est_finish.date(), int(_setting_float(db, "qc_buffer_days", 1))) if est_finish else None
    return {"percent": round(pct, 1), "done_minutes": round(done, 1), "total_minutes": round(total, 1),
            "jobs_total": len(jobs), "jobs_done": sum(1 for j in jobs if j["status"] == "done"),
            "est_finish": est_finish, "est_delivery": delivery}


# ------------------------------------------------------------------ bảng gia công cho công nhân
WORK_SHEET_HEADERS = ["STT", "Mã đơn", "Mã chi tiết", "Tên", "Mặt gá", "Vật liệu/độ dày", "Kích thước phôi",
                      "Số lượng", "Chương trình", "Dao sử dụng", "Thời gian dự kiến", "Bắt đầu dự kiến",
                      "Kết thúc dự kiến", "Ký nhận"]


def work_sheet_data(db: Database, machine_id: Optional[int] = None) -> list[dict]:
    """[{machine: dict, rows: [list theo WORK_SHEET_HEADERS]}] — mỗi máy một bảng."""
    ms = db.q("SELECT * FROM machines WHERE active=1" + (" AND id=?" if machine_id is not None else "") +
              " ORDER BY CASE kind WHEN 'cnc_mill' THEN 0 ELSE 1 END, id",
              (machine_id,) if machine_id is not None else ())
    out = []
    for m in ms:
        rows = []
        for i, j in enumerate(machine_queue(db, m["id"]), 1):
            if j["kind"] == "machining":
                prog = ""
                if j["program_no"] is not None:
                    prog = f"O{int(j['program_no']):04d}"
                    if j["program_path"]:
                        prog += f"\n{Path(j['program_path']).name}"
                size = f"{num(j['stock_x'])} × {num(j['stock_y'])} × {num(j['thickness'])}" if j["stock_x"] else ""
                tools = "\n".join(parse_tools(j["program_tools"]))
                row = [i, j["order_code"], j["part_no"] or "", j["part_name"] or j["title"], j["side_name"],
                       j["material"] or material_label(j["part_material"], j["thickness"]), size, j["qty"],
                       prog, tools]
            else:
                row = [i, j["order_code"], "", j["title"], "", "", "", j["qty"], "", ""]
            if j["status"] == "running":
                row[3] = f"{row[3]} [ĐANG CHẠY]"
            row += [minutes_text(j["est_minutes"]), vn_datetime(j["planned_start"]),
                    vn_datetime(j["planned_end"]), ""]
            rows.append(row)
        out.append({"machine": dict(m), "rows": rows})
    return out


def export_work_sheet_xlsx(db: Database, path: Any, machine_id: Optional[int] = None) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.page import PageMargins

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    wb.remove(wb.active)
    thin = Side(style="thin", color="808080")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    head_fill = PatternFill("solid", fgColor="1F4E78")
    run_fill = PatternFill("solid", fgColor="FFF2CC")
    widths = [5, 14, 12, 26, 11, 16, 17, 7, 22, 30, 12, 16, 16, 14]
    company = db.get_setting("company_name")
    data = work_sheet_data(db, machine_id)
    if not data:
        data = [{"machine": {"name": "Không có máy"}, "rows": []}]
    used = set()
    for blk in data:
        name = re.sub(r"[\\/*?:\[\]]", "-", blk["machine"]["name"])[:31] or "Máy"
        base, k = name, 2
        while name in used:
            name = f"{base[:28]}-{k}"
            k += 1
        used.add(name)
        ws = wb.create_sheet(name)
        n = len(WORK_SHEET_HEADERS)
        last_col = get_column_letter(n)
        ws.merge_cells(f"A1:{last_col}1")
        ws["A1"] = company
        ws["A1"].font = Font(bold=True, size=11, color="1F4E78")
        ws.merge_cells(f"A2:{last_col}2")
        ws["A2"] = f"BẢNG THỨ TỰ GIA CÔNG — {blk['machine']['name']}"
        ws["A2"].font = Font(bold=True, size=15)
        ws["A2"].alignment = Alignment(horizontal="center")
        ws.merge_cells(f"A3:{last_col}3")
        ws["A3"] = f"Ngày in: {datetime.now().strftime('%d/%m/%Y %H:%M')}   •   Số công việc: {len(blk['rows'])}"
        ws["A3"].alignment = Alignment(horizontal="center")
        ws["A3"].font = Font(italic=True, size=9)
        hr = 5
        for c, h in enumerate(WORK_SHEET_HEADERS, 1):
            cell = ws.cell(row=hr, column=c, value=h)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = head_fill
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = border
            ws.column_dimensions[get_column_letter(c)].width = widths[c - 1]
        ws.row_dimensions[hr].height = 30
        for r_i, row in enumerate(blk["rows"], hr + 1):
            running = "[ĐANG CHẠY]" in str(row[3])
            for c, v in enumerate(row, 1):
                cell = ws.cell(row=r_i, column=c, value=v)
                cell.border = border
                cell.alignment = Alignment(vertical="center", wrap_text=True,
                                           horizontal="center" if c in (1, 5, 8) else "left")
                if running:
                    cell.fill = run_fill
            lines = max(1, str(row[9]).count("\n") + 1, str(row[8]).count("\n") + 1)
            ws.row_dimensions[r_i].height = max(32, 15 * lines)
        end = hr + len(blk["rows"]) + 2
        ws.cell(row=end, column=2, value="Người lập bảng").font = Font(bold=True)
        ws.cell(row=end, column=9, value="Tổ trưởng / Quản đốc").font = Font(bold=True)
        ws.freeze_panes = ws.cell(row=hr + 1, column=1)
        ws.print_title_rows = f"{hr}:{hr}"
        ws.page_setup.orientation = "landscape"
        ws.page_setup.paperSize = ws.PAPERSIZE_A4
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_margins = PageMargins(left=0.4, right=0.4, top=0.5, bottom=0.5)
        ws.print_options.horizontalCentered = True
        ws.oddFooter.center.text = "Trang &P / &N"
    wb.save(path)
    return path
