"""An toàn dữ liệu: sao lưu / khôi phục, tự sao lưu hằng ngày, kiểm tra & sửa CSDL khi khởi động.

File sao lưu là .zip gồm:
  - smtjig.db  : bản chụp CSDL (dùng sqlite backup API nên an toàn kể cả khi đang mở)
  - files/...  : file đính kèm (Gerber, PDF, DXF, NC...)
  - info.txt   : thời điểm, người tạo, ghi chú
"""
from __future__ import annotations

import shutil
import sqlite3
import tempfile
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

DB_NAME = "smtjig.db"
AUTO_PREFIX = "auto_"
MANUAL_PREFIX = "saoluu_"


# ============================================================ sao lưu
def backup_dir(data_dir: Path, custom: str = "") -> Path:
    p = Path(custom) if custom else Path(data_dir) / "backups"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _snapshot_db(src: sqlite3.Connection | Path, dest: Path) -> None:
    """Chụp CSDL ra file dest bằng backup API (nhất quán, không cần đóng kết nối)."""
    own = not isinstance(src, sqlite3.Connection)
    sconn = sqlite3.connect(str(src)) if own else src
    try:
        dconn = sqlite3.connect(str(dest))
        try:
            sconn.backup(dconn)
        finally:
            dconn.close()
    finally:
        if own:
            sconn.close()


def create_backup(db, dest: Optional[Path] = None, *, auto: bool = False, note: str = "",
                  include_files: bool = True) -> Path:
    """Tạo file .zip sao lưu. `db` là smtjig.db.Database. Trả về đường dẫn file zip."""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    if dest is None:
        folder = backup_dir(db.data_dir, db.get_setting("backup_dir", ""))
        dest = folder / f"{AUTO_PREFIX if auto else MANUAL_PREFIX}{stamp}.zip"
        i = 1
        while dest.exists():  # không bao giờ ghi đè bản sao lưu khác tạo cùng giây
            dest = folder / f"{AUTO_PREFIX if auto else MANUAL_PREFIX}{stamp}_{i}.zip"
            i += 1
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    db.conn.commit()
    with tempfile.TemporaryDirectory() as td:
        snap = Path(td) / DB_NAME
        _snapshot_db(db.conn, snap)
        tmp_zip = dest.with_suffix(".tmp")
        with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(snap, DB_NAME)
            files = db.data_dir / "files"
            n = 0
            if include_files and files.is_dir():
                for f in files.rglob("*"):
                    if f.is_file():
                        z.write(f, "files/" + f.relative_to(files).as_posix())
                        n += 1
            z.writestr("info.txt",
                       f"SMT Jig Manager backup\nthoi_diem={datetime.now():%Y-%m-%d %H:%M:%S}\n"
                       f"nguoi_tao={getattr(db, 'user', '')}\nloai={'tu_dong' if auto else 'thu_cong'}\n"
                       f"so_file_dinh_kem={n}\nghi_chu={note}\n")
        tmp_zip.replace(dest)
    if auto:
        db.set_setting("last_auto_backup", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    if hasattr(db, "log_action"):
        db.log_action("backup", "", None, "", f"Sao lưu {'tự động' if auto else 'thủ công'}: {dest.name}")
    return dest


def list_backups(db) -> list[dict]:
    folder = backup_dir(db.data_dir, db.get_setting("backup_dir", ""))
    out = []
    for f in sorted(folder.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True):
        out.append({"path": str(f), "name": f.name, "size_mb": round(f.stat().st_size / 1048576, 2),
                    "time": datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                    "auto": f.name.startswith(AUTO_PREFIX)})
    return out


def prune_auto_backups(db, keep: Optional[int] = None) -> int:
    """Chỉ xóa bản TỰ ĐỘNG cũ, giữ `keep` bản mới nhất. Bản thủ công không bao giờ bị xóa."""
    keep = keep if keep is not None else int(float(db.get_setting("backup_keep", "30") or 30))
    autos = [b for b in list_backups(db) if b["auto"]]
    removed = 0
    for b in autos[max(keep, 1):]:
        try:
            Path(b["path"]).unlink()
            removed += 1
        except OSError:
            pass
    return removed


def auto_backup_due(db) -> bool:
    if db.get_setting("backup_auto", "1") != "1":
        return False
    last = db.get_setting("last_auto_backup", "")
    return not last.startswith(datetime.now().strftime("%Y-%m-%d"))


def run_auto_backup(db) -> Optional[Path]:
    """Gọi khi khởi động và định kỳ: nếu hôm nay chưa sao lưu thì sao lưu + dọn bản cũ."""
    if not auto_backup_due(db):
        return None
    p = create_backup(db, auto=True)
    prune_auto_backups(db)
    return p


# ============================================================ khôi phục
def check_backup_file(path: Path) -> tuple[bool, str]:
    """Kiểm tra file sao lưu hợp lệ (có smtjig.db và CSDL không lỗi)."""
    path = Path(path)
    try:
        with zipfile.ZipFile(path) as z:
            if DB_NAME not in z.namelist():
                return False, "File không chứa smtjig.db — không phải file sao lưu của phần mềm."
            bad = z.testzip()
            if bad:
                return False, f"File nén bị hỏng ở mục: {bad}"
            with tempfile.TemporaryDirectory() as td:
                z.extract(DB_NAME, td)
                ok, msg = integrity_ok(Path(td) / DB_NAME)
                if not ok:
                    return False, "CSDL trong file sao lưu bị lỗi: " + msg
                c = sqlite3.connect(str(Path(td) / DB_NAME))
                try:
                    n = c.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
                except sqlite3.Error:
                    n = None
                finally:
                    c.close()
    except zipfile.BadZipFile:
        return False, "File không phải định dạng .zip hợp lệ."
    return True, (f"Hợp lệ — có {n} đơn hàng." if n is not None else "Hợp lệ.")


def restore_backup(db, path: Path) -> Path:
    """Khôi phục từ file zip. Tự sao lưu dữ liệu hiện tại trước khi ghi đè.

    Mở lại kết nối của `db` tại chỗ nên các trang giao diện đang giữ `db` vẫn dùng được.
    Trả về đường dẫn bản sao lưu an toàn (trước khi khôi phục).
    """
    path = Path(path)
    ok, msg = check_backup_file(path)
    if not ok:
        raise ValueError(msg)
    safety = create_backup(db, note=f"Truoc khi khoi phuc tu {path.name}")
    data_dir = db.data_dir
    with tempfile.TemporaryDirectory() as td:
        with zipfile.ZipFile(path) as z:
            z.extractall(td)
        db.conn.close()
        try:
            src_db = Path(td) / DB_NAME
            for suffix in ("-wal", "-shm", "-journal"):
                Path(str(db.path) + suffix).unlink(missing_ok=True)
            shutil.copy2(src_db, db.path)
            src_files = Path(td) / "files"
            if src_files.is_dir():
                dst_files = data_dir / "files"
                if dst_files.exists():
                    shutil.rmtree(dst_files, ignore_errors=True)
                shutil.copytree(src_files, dst_files)
        finally:
            db.reopen()
    db.log_action("restore", "", None, "", f"Khôi phục từ {path.name} (bản trước khôi phục: {safety.name})")
    return safety


# ============================================================ kiểm tra / sửa CSDL
@dataclass
class CheckReport:
    ok: bool = True
    repaired: bool = False
    messages: list[str] = field(default_factory=list)

    def add(self, msg: str) -> None:
        self.messages.append(msg)

    def text(self) -> str:
        return "\n".join(self.messages)


def integrity_ok(path: Path) -> tuple[bool, str]:
    try:
        c = sqlite3.connect(str(path))
        try:
            rows = [r[0] for r in c.execute("PRAGMA integrity_check").fetchall()]
        finally:
            c.close()
    except sqlite3.DatabaseError as e:
        return False, str(e)
    if rows == ["ok"]:
        return True, "ok"
    return False, "; ".join(rows[:5])


def fix_foreign_keys(conn: sqlite3.Connection) -> list[str]:
    """Sửa dòng 'mồ côi' (tham chiếu tới bản ghi đã mất): cột cho phép NULL → đặt NULL, ngược lại xóa dòng."""
    msgs: list[str] = []
    for _ in range(5):  # lặp vì xóa dòng có thể sinh mồ côi mới
        viol = conn.execute("PRAGMA foreign_key_check").fetchall()
        if not viol:
            break
        for table, rowid, parent, fkid in viol:
            fks = conn.execute(f"PRAGMA foreign_key_list({table})").fetchall()
            fk = next((f for f in fks if f[0] == fkid), None)
            if fk is None or rowid is None:
                continue
            col = fk[3]
            notnull = {r[1]: r[3] for r in conn.execute(f"PRAGMA table_info({table})")}.get(col, 0)
            if notnull:
                conn.execute(f"DELETE FROM {table} WHERE rowid=?", (rowid,))
                msgs.append(f"Xóa dòng #{rowid} bảng {table} (tham chiếu {parent} không còn).")
            else:
                conn.execute(f"UPDATE {table} SET {col}=NULL WHERE rowid=?", (rowid,))
                msgs.append(f"Bỏ liên kết {table}.{col} dòng #{rowid} ({parent} không còn).")
        conn.commit()
    return msgs


def _rebuild_by_dump(path: Path) -> Path:
    """Đọc được bao nhiêu thì chép bấy nhiêu sang file mới (bỏ qua bảng/dòng hỏng)."""
    new = path.with_name(path.stem + "_rebuild.db")
    new.unlink(missing_ok=True)
    src = sqlite3.connect(str(path))
    dst = sqlite3.connect(str(new))
    try:
        tables = src.execute("SELECT name, sql FROM sqlite_master WHERE type='table' "
                             "AND name NOT LIKE 'sqlite_%'").fetchall()
        for name, sql in tables:
            dst.execute(sql)
            try:
                rows = src.execute(f"SELECT * FROM {name}").fetchall()
            except sqlite3.DatabaseError:
                rows = []
                # đọc từng dòng theo rowid để cứu tối đa
                try:
                    ids = [r[0] for r in src.execute(f"SELECT rowid FROM {name}")]
                except sqlite3.DatabaseError:
                    ids = []
                for i in ids:
                    try:
                        rows.append(src.execute(f"SELECT * FROM {name} WHERE rowid=?", (i,)).fetchone())
                    except sqlite3.DatabaseError:
                        pass
            if rows:
                qs = ",".join("?" * len(rows[0]))
                dst.executemany(f"INSERT OR IGNORE INTO {name} VALUES ({qs})", rows)
        for (sql,) in src.execute("SELECT sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL"):
            try:
                dst.execute(sql)
            except sqlite3.DatabaseError:
                pass
        dst.commit()
    finally:
        src.close()
        dst.close()
    return new


def latest_backup_db(data_dir: Path, backup_folder: str = "") -> Optional[Path]:
    """Tìm file zip sao lưu mới nhất còn hợp lệ."""
    folder = Path(backup_folder) if backup_folder else Path(data_dir) / "backups"
    if not folder.is_dir():
        return None
    for f in sorted(folder.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True):
        if check_backup_file(f)[0]:
            return f
    return None


def check_and_repair(path: Path, backup_folder: str = "") -> CheckReport:
    """Chạy TRƯỚC khi mở Database khi khởi động.

    1. PRAGMA integrity_check. Lỗi → giữ bản hỏng (corrupt_*.db), thử REINDEX, thử dựng lại bằng cách chép
       dữ liệu đọc được; nếu vẫn không được → lấy bản sao lưu gần nhất.
    2. PRAGMA foreign_key_check → sửa dòng mồ côi.
    """
    path = Path(path)
    rep = CheckReport()
    if not path.exists():
        rep.add("Chưa có CSDL — sẽ tạo mới.")
        return rep
    ok, msg = integrity_ok(path)
    if not ok:
        rep.ok = False
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        keep = path.with_name(f"corrupt_{stamp}.db")
        shutil.copy2(path, keep)
        rep.add(f"CSDL bị lỗi: {msg}")
        rep.add(f"Đã giữ bản lỗi để đối chiếu: {keep.name}")
        fixed = False
        try:
            c = sqlite3.connect(str(path))
            try:                                  # luôn đóng kết nối: Windows khóa file đang mở
                c.execute("REINDEX")
                c.commit()
            finally:
                c.close()
            fixed = integrity_ok(path)[0]
            if fixed:
                rep.add("Đã sửa bằng cách dựng lại chỉ mục (REINDEX).")
        except sqlite3.DatabaseError:
            pass
        if not fixed:
            try:
                new = _rebuild_by_dump(path)
                if integrity_ok(new)[0]:
                    new.replace(path)
                    fixed = True
                    rep.add("Đã dựng lại CSDL từ phần dữ liệu còn đọc được. Hãy kiểm tra lại các đơn gần đây.")
            except sqlite3.DatabaseError as e:
                rep.add(f"Không dựng lại được: {e}")
        if not fixed:
            bk = latest_backup_db(path.parent, backup_folder)
            if bk is None:
                rep.add("KHÔNG có bản sao lưu hợp lệ để khôi phục. CSDL lỗi được đổi tên, phần mềm tạo CSDL mới.")
                path.unlink(missing_ok=True)
            else:
                with zipfile.ZipFile(bk) as z, tempfile.TemporaryDirectory() as td:
                    z.extract(DB_NAME, td)
                    shutil.copy2(Path(td) / DB_NAME, path)
                rep.add(f"Đã khôi phục CSDL từ bản sao lưu gần nhất: {bk.name}. "
                        "Dữ liệu nhập sau thời điểm đó cần nhập lại.")
            fixed = True
        rep.repaired = fixed
    try:
        c = sqlite3.connect(str(path))
        try:
            fk_msgs = fix_foreign_keys(c)
        finally:
            c.close()
    except sqlite3.DatabaseError as e:
        fk_msgs = [f"Không kiểm tra được liên kết: {e}"]
    if fk_msgs:
        rep.repaired = True
        rep.add(f"Sửa {len(fk_msgs)} liên kết dữ liệu bị hỏng:")
        rep.messages.extend("  • " + m for m in fk_msgs[:20])
        if len(fk_msgs) > 20:
            rep.add(f"  … và {len(fk_msgs) - 20} mục khác")
    if rep.ok and not rep.repaired:
        rep.add("CSDL bình thường.")
    return rep
