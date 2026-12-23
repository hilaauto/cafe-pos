"""Sao lưu và khôi phục ngay trong app.

Một bản sao lưu = một file .zip trong data/backups/:
  cafe.db        bản chụp nhất quán của cơ sở dữ liệu (SQLite backup API, chạy được khi quán đang bán)
  images/...     ảnh món và logo
  manifest.json  thông tin để nhận ra bản sao lưu (quán, thời điểm, số món, số hoá đơn, phiên bản)

Không chứa secret.key, mật khẩu thư mục mạng (REMOTE_PASS), đăng nhập cloud (cloud.json): khôi phục sang máy mới thì mọi người chỉ phải đăng nhập lại.
Khôi phục: kiểm tra file -> tự sao lưu dữ liệu hiện tại -> chép đè nội dung DB bằng backup API
(không xoá file đang mở) -> bổ sung cột/bảng của phiên bản mới -> thay thư mục ảnh.
"""
import asyncio
import json
import logging
import re
import shutil
import sqlite3
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from . import config

log = logging.getLogger("backup")

BACKUP_DIR = config.DATA_DIR / "backups"
NAME_RX = re.compile(r"^cafe-backup_\d{8}-\d{6}_(manual|auto|pre-restore|pre-wipe|upload)\.zip$")
KINDS = {"manual": "Bấm tay", "auto": "Tự động", "pre-restore": "Trước khi khôi phục",
         "pre-wipe": "Trước khi xoá dữ liệu", "upload": "Tải lên"}
MAX_UPLOAD = 500 * 1024 * 1024          # 500 MB
MAX_UNZIPPED = 2 * 1024 * 1024 * 1024   # chặn file zip "bom"
APP_VERSION = "2026.12"


@dataclass
class BackupInfo:
    name: str
    path: Path
    size: int
    created: datetime
    kind: str
    meta: dict

    @property
    def kind_label(self) -> str:
        return KINDS.get(self.kind, self.kind)


class BackupError(Exception):
    """Lỗi người dùng đọc được (file sai, hỏng...)."""


def _now_name(kind: str) -> str:
    import time
    while True:  # hai bản cùng giây: chờ sang giây sau cho tên không trùng
        name = f"cafe-backup_{datetime.now():%Y%m%d-%H%M%S}_{kind}.zip"
        if not (BACKUP_DIR / name).exists():
            return name
        time.sleep(0.3)


def _counts(db: sqlite3.Connection) -> dict:
    out = {}
    for key, sql in (("items", "select count(*) from item"), ("users", "select count(*) from app_user"),
                     ("orders_paid", "select count(*) from \"order\" where status='paid'"),
                     ("last_order", "select max(paid_at) from \"order\" where status='paid'")):
        try:
            out[key] = db.execute(sql).fetchone()[0]
        except sqlite3.Error:
            out[key] = None
    try:
        row = db.execute("select value from app_setting where key='SHOP_NAME'").fetchone()
        out["shop"] = row[0] if row else ""
    except sqlite3.Error:
        out["shop"] = ""
    return out


def create(kind: str = "manual") -> BackupInfo:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    name = _now_name(kind)
    final = BACKUP_DIR / name
    with tempfile.TemporaryDirectory(dir=BACKUP_DIR) as tmp:
        snap = Path(tmp) / "cafe.db"
        src = sqlite3.connect(config.DB_PATH, timeout=30)
        dst = sqlite3.connect(snap)
        try:
            src.backup(dst)   # bản chụp nhất quán, không khoá quán lâu
            # mật khẩu thư mục mạng không đi theo file sao lưu (file có thể lên cloud); vacuum để không sót trong trang trống
            dst.execute("delete from app_setting where key='REMOTE_PASS'")
            dst.commit()
            dst.execute("vacuum")
            meta = {"app": "cafe-pos", "version": APP_VERSION, "created": datetime.now().isoformat(timespec="seconds"),
                    "kind": kind, "clean": True, **_counts(dst)}
        finally:
            dst.close()
            src.close()
        part = final.with_suffix(".part")
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            z.write(snap, "cafe.db")
            if config.IMG_DIR.exists():
                for f in sorted(config.IMG_DIR.rglob("*")):
                    if f.is_file() and "thumbs" not in f.relative_to(config.IMG_DIR).parts:   # ảnh thu nhỏ tự tạo lại được
                        z.write(f, f"images/{f.relative_to(config.IMG_DIR).as_posix()}", compress_type=zipfile.ZIP_STORED)
            z.writestr("manifest.json", json.dumps(meta, ensure_ascii=False, indent=2))
        part.rename(final)
    log.info("Đã tạo bản sao lưu %s (%.1f MB)", name, final.stat().st_size / 1e6)
    return info(final)


def info(path: Path) -> BackupInfo:
    meta = {}
    try:
        with zipfile.ZipFile(path) as z:
            meta = json.loads(z.read("manifest.json"))
    except Exception:  # noqa: BLE001
        pass
    m = NAME_RX.match(path.name)
    kind = m.group(1) if m else "upload"
    try:
        created = datetime.strptime(path.name.split("_")[1], "%Y%m%d-%H%M%S")
    except (IndexError, ValueError):
        created = datetime.fromtimestamp(path.stat().st_mtime)
    return BackupInfo(path.name, path, path.stat().st_size, created, kind, meta)


def list_backups() -> list[BackupInfo]:
    if not BACKUP_DIR.exists():
        return []
    files = [p for p in BACKUP_DIR.iterdir() if p.is_file() and NAME_RX.match(p.name)]
    return sorted((info(p) for p in files), key=lambda b: b.created, reverse=True)


def get(name: str) -> Path:
    if not NAME_RX.match(name):
        raise BackupError("Tên bản sao lưu không hợp lệ.")
    p = BACKUP_DIR / name
    if not p.is_file():
        raise BackupError("Không tìm thấy bản sao lưu này.")
    return p


def delete(name: str) -> None:
    get(name).unlink()


def prune(keep: int) -> int:
    """Giữ `keep` bản tự động mới nhất; bản bấm tay, tải lên, trước-khôi-phục giữ 90 ngày."""
    removed = 0
    autos = [b for b in list_backups() if b.kind == "auto"]
    for b in autos[max(keep, 1):]:
        b.path.unlink(missing_ok=True)
        removed += 1
    cutoff = datetime.now() - timedelta(days=90)
    for b in list_backups():
        if b.kind != "auto" and b.created < cutoff:
            b.path.unlink(missing_ok=True)
            removed += 1
    return removed


def save_upload(fileobj, size_hint: int | None = None) -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    dest = BACKUP_DIR / _now_name("upload")
    written = 0
    with open(dest, "wb") as out:
        while chunk := fileobj.read(1024 * 1024):
            written += len(chunk)
            if written > MAX_UPLOAD:
                out.close()
                dest.unlink(missing_ok=True)
                raise BackupError("File quá lớn (tối đa 500 MB).")
            out.write(chunk)
    try:
        validate(dest)
    except BackupError:
        dest.unlink(missing_ok=True)
        raise
    return dest


def validate(path: Path) -> dict:
    """Kiểm tra file sao lưu trước khi khôi phục. Trả về manifest (hoặc số liệu đọc từ DB)."""
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise BackupError("File không phải bản sao lưu Cafe POS (không đọc được file .zip).") from None
    with z:
        names = z.namelist()
        if "cafe.db" not in names:
            raise BackupError("File .zip không có cafe.db — không phải bản sao lưu Cafe POS.")
        if sum(i.file_size for i in z.infolist()) > MAX_UNZIPPED:
            raise BackupError("Bản sao lưu giải nén ra quá lớn, từ chối để an toàn.")
        for n in names:
            if n.startswith("/") or ".." in Path(n).parts or not (n in ("cafe.db", "manifest.json") or n.startswith("images/")):
                raise BackupError(f"File lạ trong bản sao lưu: {n}")
        with tempfile.TemporaryDirectory(dir=BACKUP_DIR) as tmp:
            db = Path(tmp) / "cafe.db"
            with z.open("cafe.db") as src, open(db, "wb") as out:
                shutil.copyfileobj(src, out)
            con = sqlite3.connect(db)
            try:
                if con.execute("pragma integrity_check").fetchone()[0] != "ok":
                    raise BackupError("Cơ sở dữ liệu trong bản sao lưu bị hỏng.")
                tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
                if not {"item", "app_user", "order", "dining_table"} <= tables:
                    raise BackupError("Cơ sở dữ liệu không đúng cấu trúc Cafe POS.")
                counts = _counts(con)
            except sqlite3.DatabaseError as e:
                raise BackupError(f"Không đọc được cơ sở dữ liệu: {e}") from None
            finally:
                con.close()
        meta = {}
        if "manifest.json" in names:
            try:
                meta = json.loads(z.read("manifest.json"))
            except ValueError:
                meta = {}
        return {**counts, **meta}


def restore(path: Path) -> BackupInfo:
    """Khôi phục. Luôn tạo bản 'pre-restore' của dữ liệu hiện tại trước. Trả về bản pre-restore."""
    from .db import engine, init_db
    from .settings import S

    validate(path)
    remote_pass = S.REMOTE_PASS          # giữ mật khẩu thư mục mạng đang dùng
    safety = create("pre-restore")
    with tempfile.TemporaryDirectory(dir=BACKUP_DIR) as tmp:
        tmpdir = Path(tmp)
        with zipfile.ZipFile(path) as z:
            z.extract("cafe.db", tmpdir)
            img_names = [n for n in z.namelist() if n.startswith("images/") and not n.endswith("/")]
            new_img = tmpdir / "images"
            new_img.mkdir()
            for n in img_names:
                target = new_img / Path(n).relative_to("images")
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(n) as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
        engine.dispose()  # đóng các kết nối đang giữ, rồi chép đè nội dung
        src = sqlite3.connect(tmpdir / "cafe.db")
        dst = sqlite3.connect(config.DB_PATH, timeout=30)
        try:
            src.backup(dst)
        finally:
            src.close()
            dst.close()
        engine.dispose()
        init_db()          # bản sao lưu cũ: bổ sung bảng/cột của phiên bản hiện tại
        S.reload()
        if remote_pass:
            from sqlmodel import Session
            with Session(engine) as s:
                S.save(s, {"REMOTE_PASS": remote_pass})
        # ảnh: thay nội dung thư mục (giữ chính thư mục vì có thể là điểm mount)
        config.IMG_DIR.mkdir(parents=True, exist_ok=True)
        for f in config.IMG_DIR.iterdir():
            if f.is_file():
                f.unlink()
            elif f.is_dir():
                shutil.rmtree(f)
        for f in new_img.iterdir():
            shutil.move(str(f), config.IMG_DIR / f.name)
    log.warning("Đã khôi phục dữ liệu từ %s (bản an toàn trước đó: %s)", path.name, safety.name)
    return safety


# ---------------------------------------------------------------- sao lưu tự động
def _due(now: datetime, hhmm: str, last: datetime | None) -> bool:
    try:
        h, m = (int(x) for x in hhmm.split(":"))
    except ValueError:
        return False
    slot = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if now < slot:  # chưa tới giờ hôm nay: xét mốc hôm qua (máy tắt đêm qua thì sáng nay bù)
        slot -= timedelta(days=1)
    return last is None or last < slot


async def scheduler() -> None:
    """Chạy nền trong app: đến giờ đã đặt thì tạo bản sao lưu tự động và dọn bản cũ."""
    from . import audit, cloud_backup
    from .settings import S
    while True:
        try:
            await asyncio.sleep(60)
            cloud_backup.kick()         # có bản chưa gửi được (mất mạng...) thì thử lại; không có gì thì thôi
            if S.AUTO_BACKUP != "1":
                continue
            autos = [b for b in list_backups() if b.kind == "auto"]
            last = autos[0].created if autos else None
            if _due(datetime.now(), S.BACKUP_TIME or "23:30", last):
                from . import remote_backup
                b = await asyncio.to_thread(create, "auto")
                await asyncio.to_thread(remote_backup.after_backup, S, b)
                cloud_backup.kick()
                n = prune(int(S.BACKUP_KEEP or 30))
                audit.record(None, "backup_create", b.name, f"tự động, {b.size / 1e6:.1f} MB"
                             + (f", dọn {n} bản cũ" if n else ""), user_name="Hệ thống")
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("Sao lưu tự động lỗi")
