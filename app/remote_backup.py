"""Gửi bản sao lưu sang thư mục chia sẻ qua mạng.

Hai kiểu đích, nhận ra theo cách viết đường dẫn:
- Thư mục chia sẻ Windows / NAS (SMB):  \\\\192.168.1.10\\Backup\\CafePOS   hoặc  //192.168.1.10/Backup/CafePOS
  Dùng thư viện smbprotocol (MIT), không cần cài gì thêm trong container hay mount ổ.
- Thư mục đã mount sẵn vào container:   /mnt/nas/cafe

Mỗi lần tạo bản sao lưu (bấm tay hoặc tự động) app gửi thêm một bản sang đích, rồi dọn bớt bản cũ
trên đích theo số bản cần giữ. Lỗi mạng không làm hỏng bản sao lưu trên máy.
"""
import logging
import re
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath

from . import backup

log = logging.getLogger("backup.remote")
NAME_RX = backup.NAME_RX
_PORT = 445


class RemoteError(Exception):
    pass


@dataclass
class Target:
    kind: str          # smb | local
    server: str = ""
    share: str = ""
    folder: str = ""   # đường dẫn trong share (SMB) hoặc thư mục cục bộ
    port: int = _PORT

    def unc(self, name: str = "") -> str:
        parts = [f"\\\\{self.server}\\{self.share}"] + [p for p in self.folder.split("\\") if p] + ([name] if name else [])
        return "\\".join(parts)

    @property
    def label(self) -> str:
        return self.unc() if self.kind == "smb" else self.folder


def parse(path: str) -> Target:
    p = (path or "").strip()
    if not p:
        raise RemoteError("Chưa nhập đường dẫn thư mục mạng.")
    if p.startswith(("\\\\", "//")):
        parts = [x for x in re.split(r"[\\/]+", p) if x]
        if len(parts) < 2:
            raise RemoteError("Đường dẫn chia sẻ phải có dạng \\\\máy-chủ\\tên-thư-mục-chia-sẻ.")
        host, port = parts[0], _PORT
        if ":" in host:
            host, _, ps = host.partition(":")
            port = int(ps) if ps.isdigit() else _PORT
        return Target("smb", host, parts[1], "\\".join(parts[2:]), port)
    if p.startswith("/"):
        return Target("local", folder=str(PurePosixPath(p)))
    raise RemoteError("Đường dẫn bắt đầu bằng \\\\ (thư mục chia sẻ) hoặc / (thư mục đã mount).")


# ---------------------------------------------------------------- thao tác trên đích
class _Smb:
    def __init__(self, t: Target, user: str, password: str):
        import smbclient
        self.c, self.t = smbclient, t
        # mọi lệnh đều phải mang port + tài khoản, nếu không smbclient tự mở phiên mới tới cổng 445
        self.kw = dict(port=t.port, username=user or None, password=password or None, connection_timeout=8)
        try:
            smbclient.register_session(t.server, **self.kw)
        except Exception as e:  # noqa: BLE001
            raise RemoteError(_explain(e, t)) from None

    def ensure_dir(self):
        # tự tạo từng cấp: NAS/Windows trả mã lỗi "chưa có" khác nhau nên không dựa vào makedirs
        path = f"\\\\{self.t.server}\\{self.t.share}"
        for part in [p for p in self.t.folder.split("\\") if p]:
            path += "\\" + part
            try:
                self.c.mkdir(path, **self.kw)
            except OSError:
                try:
                    ok = self.c.path.isdir(path, **self.kw)
                except OSError:
                    ok = False
                if not ok:
                    raise

    def put(self, src: Path, name: str):
        tmp = self.t.unc(name + ".part")
        with open(src, "rb") as f, self.c.open_file(tmp, mode="wb", **self.kw) as out:
            shutil.copyfileobj(f, out, 1024 * 1024)
        if self.c.path.exists(self.t.unc(name), **self.kw):
            self.c.remove(self.t.unc(name), **self.kw)
        self.c.rename(tmp, self.t.unc(name), **self.kw)

    def get(self, name: str, dest: Path):
        with self.c.open_file(self.t.unc(name), mode="rb", **self.kw) as f, open(dest, "wb") as out:
            shutil.copyfileobj(f, out, 1024 * 1024)

    def list(self) -> list[tuple[str, int]]:
        out = []
        for e in self.c.scandir(self.t.unc(), **self.kw):
            if e.is_file() and NAME_RX.match(e.name):
                out.append((e.name, int(e.smb_info.end_of_file)))  # không gọi stat(): nó mở phiên mới cổng 445
        return out

    def remove(self, name: str):
        self.c.remove(self.t.unc(name), **self.kw)

    def probe(self):
        test = self.t.unc(f".cafe-pos-test-{datetime.now():%H%M%S}")
        with self.c.open_file(test, mode="wb", **self.kw) as f:
            f.write(b"ok")
        self.c.remove(test, **self.kw)

    def close(self):
        try:
            self.c.reset_connection_cache()
        except Exception:  # noqa: BLE001
            pass


class _Local:
    def __init__(self, t: Target):
        self.d = Path(t.folder)
        if not self.d.parent.exists():
            raise RemoteError(f"Không thấy thư mục {self.d.parent} trong container. Kiểm tra volume đã mount chưa.")

    def ensure_dir(self):
        self.d.mkdir(parents=True, exist_ok=True)

    def put(self, src: Path, name: str):
        tmp = self.d / (name + ".part")
        shutil.copyfile(src, tmp)
        tmp.replace(self.d / name)

    def get(self, name: str, dest: Path):
        shutil.copyfile(self.d / name, dest)

    def list(self):
        return [(p.name, p.stat().st_size) for p in self.d.iterdir() if p.is_file() and NAME_RX.match(p.name)]

    def remove(self, name: str):
        (self.d / name).unlink(missing_ok=True)

    def probe(self):
        p = self.d / f".cafe-pos-test-{datetime.now():%H%M%S}"
        p.write_bytes(b"ok")
        p.unlink()

    def close(self):
        pass


def _explain(e: Exception, t: Target) -> str:
    s = f"{type(e).__name__}: {e}"
    low = s.lower()
    if "timed out" in low or "timeout" in low or "no route" in low or "refused" in low or "unreachable" in low:
        return (f"Không kết nối được tới {t.server}:{t.port}. Kiểm tra máy đó đang bật, cùng mạng, "
                "và tường lửa cho phép chia sẻ file (cổng 445).")
    if "logon" in low or "c000006d" in low or "wrong password" in low:
        return "Sai tên đăng nhập hoặc mật khẩu của thư mục chia sẻ."
    if "access_denied" in low or "access is denied" in low or "c0000022" in low or "permission" in low:
        return ("Tài khoản đăng nhập được nhưng không có quyền ghi vào thư mục này. "
                "Trên máy chia sẻ, cấp quyền Change/Full control (Share) và Modify (Security) cho tài khoản đó.")
    if "bad_network_name" in low or "network name" in low or "c00000cc" in low or (
            "c0000225" in low and t.kind == "smb"):
        return f"Không có thư mục chia sẻ tên “{t.share}” trên {t.server}."
    if "c0000034" in low or "c000003a" in low or "no such file" in low:
        return "Không thấy file hoặc thư mục đó trên thư mục mạng (có thể đã bị xoá hoặc đổi tên)."
    if "name or service not known" in low or "getaddrinfo" in low:
        return f"Không tìm thấy máy “{t.server}”. Dùng địa chỉ IP thay cho tên máy."
    return s[:300]


def _open(path: str, user: str, password: str):
    t = parse(path)
    return t, (_Smb(t, user, password) if t.kind == "smb" else _Local(t))


def _run(S, fn):
    t, conn = _open(S.REMOTE_PATH, S.REMOTE_USER, S.REMOTE_PASS)
    try:
        return fn(t, conn)
    except RemoteError:
        raise
    except Exception as e:  # noqa: BLE001
        raise RemoteError(_explain(e, t)) from None
    finally:
        conn.close()


# ---------------------------------------------------------------- dùng từ app
def test(S) -> str:
    def go(t, c):
        c.ensure_dir()
        c.probe()
        return f"Kết nối và ghi thử thành công vào {t.label} ({len(c.list())} bản sao lưu đang có ở đó)."
    return _run(S, go)


def push(S, info: "backup.BackupInfo") -> str:
    def go(t, c):
        c.ensure_dir()
        c.put(info.path, info.name)
        keep = max(int(S.REMOTE_KEEP or 60), 3)
        files = sorted(c.list(), reverse=True)        # tên có ngày giờ -> sắp tên là sắp thời gian
        removed = 0
        for name, _ in files[keep:]:
            c.remove(name)
            removed += 1
        return f"Đã gửi {info.name} tới {t.label}" + (f", dọn {removed} bản cũ" if removed else "")
    return _run(S, go)


def list_remote(S) -> list[dict]:
    def go(t, c):
        rows = []
        for name, size in c.list():
            try:
                created = datetime.strptime(name.split("_")[1], "%Y%m%d-%H%M%S")
            except (IndexError, ValueError):
                continue
            rows.append({"name": name, "size": size, "created": created})
        return sorted(rows, key=lambda r: r["created"], reverse=True)
    return _run(S, go)


def fetch(S, name: str) -> Path:
    """Lấy một bản từ thư mục mạng về máy (thư mục backups) để khôi phục."""
    if not NAME_RX.match(name):
        raise RemoteError("Tên file không hợp lệ.")
    dest = backup.BACKUP_DIR / name
    if dest.exists():
        return dest

    def go(t, c):
        backup.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        part = dest.with_suffix(".part")
        c.get(name, part)
        try:
            backup.validate(part)
        except backup.BackupError:
            part.unlink(missing_ok=True)
            raise
        part.rename(dest)
        return dest
    try:
        return _run(S, go)
    except backup.BackupError as e:
        raise RemoteError(str(e)) from None


def after_backup(S, info: "backup.BackupInfo", request=None) -> str | None:
    """Gọi sau mỗi lần tạo bản sao lưu. Trả về thông báo lỗi (nếu có) — không bao giờ ném lỗi."""
    from . import audit
    from .db import engine
    from sqlmodel import Session
    if S.REMOTE_BACKUP != "1" or not S.REMOTE_PATH:
        return None
    now = f"{datetime.now():%H:%M %d/%m/%Y}"
    try:
        msg = push(S, info)
        with Session(engine) as s:
            S.save(s, {"REMOTE_LAST": f"ok|{now}|{msg}"})
        audit.record(request, "backup_remote", info.name, msg, user_name="" if request else "Hệ thống")
        log.info(msg)
        return None
    except Exception as e:  # noqa: BLE001
        err = str(e) if isinstance(e, RemoteError) else f"{type(e).__name__}: {e}"
        with Session(engine) as s:
            S.save(s, {"REMOTE_LAST": f"err|{now}|{err}"})
        audit.record(request, "backup_remote_fail", info.name, err, user_name="" if request else "Hệ thống")
        log.warning("Gửi bản sao lưu ra thư mục mạng lỗi: %s", err)
        return err
