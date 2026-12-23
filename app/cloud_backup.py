"""Gửi bản sao lưu lên Nextcloud (WebDAV) và Google Drive, xem và lấy về để khôi phục.

- Thông tin đăng nhập nằm trong data/cloud.json (chỉ app đọc được), KHÔNG nằm trong DB nên không lọt vào bản sao lưu.
- Google: đăng nhập bằng mã thiết bị, vì app hay mở bằng IP nội bộ mà Google không nhận IP làm địa chỉ quay về.
  Chỉ xin quyền drive.file: app chỉ thấy file do chính ứng dụng này tạo, không đọc được phần còn lại của Drive.
- Mỗi quán (mỗi stack) phải dùng một thư mục riêng, nếu không các bản sẽ lẫn và dọn nhầm của nhau.
- Lỗi mạng không ảnh hưởng bán hàng: ghi lại lỗi, một giờ sau scheduler tự thử lại.
"""
import json
import logging
import os
import re
import threading
import unicodedata
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import httpx

from . import audit, backup, config

log = logging.getLogger("backup.cloud")
FILE = config.DATA_DIR / "cloud.json"
NAMES = {"nextcloud": "Nextcloud", "google": "Google Drive"}
KEEP = int(os.getenv("CLOUD_KEEP", "30"))     # số bản tự động giữ trên mỗi nơi; bản bấm tay giữ 90 ngày
G_AUTH, G_API = "https://oauth2.googleapis.com", "https://www.googleapis.com"
GOOGLE_DEVICE = "https://www.google.com/device"
SCOPE = "https://www.googleapis.com/auth/drive.file"
CHUNK = 40 * 1024 * 1024                  # dưới giới hạn 100 MB mỗi lần gửi của Cloudflare
RETRY = 3600                              # lỗi thì một giờ sau thử lại
_file_lock, _send_lock = threading.Lock(), threading.Lock()
pending: dict = {}                        # mã Google đang chờ anh nhập
busy: set[str] = set()


class CloudError(Exception):
    """Lỗi người dùng đọc được."""


@dataclass
class Row:
    key: str            # Nextcloud: tên file. Google: mã file
    name: str
    size: int
    created: datetime
    kind: str

    @property
    def kind_label(self) -> str:
        return backup.KINDS.get(self.kind, self.kind)


def _row(key: str, name: str, size: int) -> Row | None:
    m = backup.NAME_RX.fullmatch(name)
    return Row(key, name, size, datetime.strptime(name.split("_")[1], "%Y%m%d-%H%M%S"), m[1]) if m else None


def clean_folder(raw: str, default: str) -> str:
    parts = [p.strip() for p in re.split(r"[\\/]+", raw or "") if p.strip() and p.strip() not in (".", "..")]
    return "/".join(parts) or default


def default_folder(shop: str) -> str:
    t = unicodedata.normalize("NFD", (shop or "").replace("đ", "d").replace("Đ", "D"))
    t = re.sub(r"[^A-Za-z0-9]+", "-", "".join(c for c in t if not unicodedata.combining(c))).strip("-")
    return f"CafePOS-{t}" if t else "CafePOS-Backup"


def load() -> dict:
    try:
        return json.loads(FILE.read_text())
    except (OSError, ValueError):
        return {}


def update(target: str, replace: bool = False, **kw) -> None:
    with _file_lock:
        d = load()
        d[target] = kw if replace else {**d.get(target, {}), **kw}
        tmp = FILE.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(d, f)
        tmp.replace(FILE)


def disconnect(target: str) -> None:
    c = load().get(target, {})
    if target == "google":                # giữ mã ứng dụng để kết nối lại nhanh và thấy lại file cũ
        update(target, replace=True, **{k: c[k] for k in ("client_id", "client_secret", "folder") if k in c})
        pending.clear()
    else:
        update(target, replace=True)


def connected(target: str) -> bool:
    c = load().get(target, {})
    return bool(c.get("password") if target == "nextcloud" else c.get("refresh_token"))


def view() -> dict:
    """Trạng thái cho trang Sao lưu, KHÔNG kèm mật khẩu."""
    d = load()
    out = {t: {**{k: d.get(t, {}).get(k, "") for k in ("url", "folder", "client_id", "last", "last_at", "error", "hold")},
               "on": connected(t), "busy": t in busy} for t in NAMES}
    out["google"]["has_secret"] = bool(d.get("google", {}).get("client_secret"))
    out["google"]["code"] = pending.get("user_code", "")
    return out


def _client(**kw) -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(30, read=300, write=300), **kw)


def _parts(path: Path, start: int, size: int):
    with open(path, "rb") as f:
        f.seek(start)
        while size > 0 and (b := f.read(min(1 << 20, size))):
            size -= len(b)
            yield b


# ---------------------------------------------------------------- Nextcloud
class Nextcloud:
    def __init__(self, c: dict):
        self.base, self.uid, self.folder = c["url"], c["uid"], c["folder"]
        self.http = _client(auth=(c["user"], c["password"]))
        self.dir = f"{self.base}/remote.php/dav/files/{quote(self.uid)}/" + "".join(quote(p) + "/" for p in self.folder.split("/"))

    def call(self, method: str, url: str, ok: tuple, **kw) -> httpx.Response:
        try:
            r = self.http.request(method, url, **kw)
        except httpx.HTTPError as e:
            raise CloudError(f"Không kết nối được tới Nextcloud ({type(e).__name__}). Kiểm tra địa chỉ và mạng.") from None
        if r.status_code in ok:
            return r
        raise CloudError({401: "Nextcloud từ chối đăng nhập. Kiểm tra tên và mật khẩu ứng dụng.",
                          400: "Nextcloud từ chối địa chỉ này. Thêm địa chỉ vào trusted_domains trong config.php của Nextcloud.",
                          403: "Tài khoản Nextcloud không có quyền ghi vào thư mục này.",
                          404: "Không tìm thấy đường dẫn trên Nextcloud. Kiểm tra địa chỉ và tên đăng nhập.",
                          413: "Nextcloud từ chối vì file quá lớn.", 429: "Nextcloud tạm khóa vì thử sai nhiều lần, đợi ít phút.",
                          507: "Nextcloud hết dung lượng."}.get(r.status_code, f"Nextcloud báo lỗi {r.status_code}."))

    def ready(self) -> None:
        url = f"{self.base}/remote.php/dav/files/{quote(self.uid)}/"
        self.call("PROPFIND", url, (207,), headers={"Depth": "0"})
        for p in self.folder.split("/"):
            url += quote(p) + "/"
            self.call("MKCOL", url, (201, 405))        # 405 = đã có

    def files(self) -> list[Row]:
        r = self.call("PROPFIND", self.dir, (207,), headers={"Depth": "1"},
                      content='<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:getcontentlength/></d:prop></d:propfind>')
        out = []
        try:
            for x in ET.fromstring(r.content).iter("{DAV:}response"):
                name = unquote(x.findtext("{DAV:}href", "")).rstrip("/").rsplit("/", 1)[-1]
                if backup.NAME_RX.fullmatch(name):
                    out.append(_row(name, name, int(next(x.iter("{DAV:}getcontentlength")).text or 0)))
        except (ET.ParseError, StopIteration, ValueError):
            raise CloudError("Địa chỉ này không trả lời như một máy chủ Nextcloud.") from None
        return out

    def put(self, path: Path) -> None:
        self.ready()
        size, dest = path.stat().st_size, self.dir + path.name
        if size <= CHUNK:
            self.call("PUT", dest, (200, 201, 204), content=_parts(path, 0, size), headers={"Content-Length": str(size)})
        else:                              # chunked upload v2 của Nextcloud
            up = f"{self.base}/remote.php/dav/uploads/{quote(self.uid)}/cafe-{uuid.uuid4()}"
            h = {"Destination": dest, "OC-Total-Length": str(size)}
            self.call("MKCOL", up, (201,), headers=h)
            try:
                for n, at in enumerate(range(0, size, CHUNK), 1):
                    k = min(CHUNK, size - at)
                    self.call("PUT", f"{up}/{n:05d}", (200, 201, 204), content=_parts(path, at, k), headers={**h, "Content-Length": str(k)})
                self.call("MOVE", f"{up}/.file", (201, 204), headers=h)
            except CloudError:
                try:
                    self.http.request("DELETE", up)
                except httpx.HTTPError:
                    pass
                raise
        if {b.name: b.size for b in self.files()}.get(path.name) != size:
            raise CloudError("Đã gửi nhưng file trên Nextcloud không đủ dung lượng.")

    def fetch(self, key: str, to: Path) -> None:
        _download(self.http, self.dir + quote(key), to, {})

    def delete(self, key: str) -> None:
        self.call("DELETE", self.dir + quote(key), (200, 204, 404))


def nextcloud_save(url: str, user: str, password: str, folder: str) -> None:
    """Kiểm tra kết nối thật rồi mới lưu."""
    url = url.strip()
    if "://" not in url:
        url = "https://" + url
    url = re.split(r"/(?:index\.php|remote\.php|apps|login|settings)(?:/|$)", url)[0].split("?")[0].rstrip("/")
    u = urlsplit(url)
    if u.scheme not in ("http", "https") or not u.hostname or u.username:
        raise CloudError("Địa chỉ Nextcloud chưa đúng, ví dụ https://cloud.tenmien.com")
    if not user.strip() or not password:
        raise CloudError("Nhập tên đăng nhập và mật khẩu ứng dụng Nextcloud.")
    c = dict(url=url, user=user.strip(), uid=user.strip(), password=password.strip(), folder=clean_folder(folder, "CafePOS-Backup"))
    n = Nextcloud(c)
    try:                                   # đăng nhập bằng email thì mã người dùng thật khác email
        r = n.http.get(f"{url}/ocs/v1.php/cloud/user?format=json", headers={"OCS-APIRequest": "true"})
        c["uid"] = r.json()["ocs"]["data"]["id"] or c["uid"]
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        pass
    Nextcloud(c).ready()
    update("nextcloud", replace=True, **c)


# ---------------------------------------------------------------- Google Drive
def _google_post(path: str, **data) -> tuple[int, dict]:
    try:
        with _client() as h:
            r = h.post(G_AUTH + path, data=data)
            return r.status_code, r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise CloudError(f"Không kết nối được tới Google ({type(e).__name__}).") from None


def google_begin(client_id: str, client_secret: str, folder: str) -> None:
    client_id, client_secret = client_id.strip(), client_secret.strip()
    if not client_id.endswith(".apps.googleusercontent.com") or not client_secret:
        raise CloudError("Client ID phải có đuôi .apps.googleusercontent.com và cần cả Client secret.")
    st, d = _google_post("/device/code", client_id=client_id, scope=SCOPE)
    if st != 200:
        raise CloudError({"invalid_client": "Google không nhận Client ID này. Kiểm tra lại, và loại ứng dụng phải là “TVs and Limited Input devices”."
                          }.get(d.get("error"), f"Google báo lỗi: {d.get('error_description') or d.get('error') or st}"))
    pending.clear()
    pending.update(device_code=d["device_code"], user_code=d["user_code"],
                   until=datetime.now().timestamp() + int(d.get("expires_in", 1800)))
    update("google", client_id=client_id, client_secret=client_secret, folder=clean_folder(folder, "CafePOS-Backup").replace("/", " - "))


def google_finish() -> bool:
    """True = đã kết nối. False = anh chưa bấm Cho phép xong."""
    if not pending or pending["until"] < datetime.now().timestamp():
        pending.clear()
        raise CloudError("Mã đã hết hạn. Bấm kết nối lại để lấy mã mới.")
    c = load().get("google", {})
    st, d = _google_post("/token", client_id=c["client_id"], client_secret=c["client_secret"], device_code=pending["device_code"],
                         grant_type="urn:ietf:params:oauth:grant-type:device_code")
    if d.get("error") in ("authorization_pending", "slow_down"):
        return False
    if st != 200 or not d.get("refresh_token"):
        pending.clear()
        raise CloudError({"access_denied": "Anh đã bấm từ chối trên trang Google.", "expired_token": "Mã đã hết hạn, lấy mã mới.",
                          "invalid_client": "Client secret chưa đúng."}.get(d.get("error"), f"Google báo lỗi: {d.get('error', st)}"))
    if SCOPE not in d.get("scope", SCOPE).split():
        pending.clear()
        raise CloudError("Chưa cấp quyền Google Drive. Kết nối lại và tích vào ô cho phép.")
    update("google", refresh_token=d["refresh_token"], error="", error_at=0)
    pending.clear()
    return True


class Google:
    def __init__(self, c: dict):
        st, d = _google_post("/token", client_id=c["client_id"], client_secret=c["client_secret"],
                             refresh_token=c["refresh_token"], grant_type="refresh_token")
        if st != 200:
            raise CloudError("Google đã hết hạn quyền truy cập. Kết nối lại, và kiểm tra ứng dụng đã chuyển sang “In production” chưa."
                             if d.get("error") == "invalid_grant" else f"Google báo lỗi: {d.get('error', st)}")
        self.http = _client(headers={"Authorization": "Bearer " + d["access_token"]})
        self.folder, self._id = c.get("folder") or "CafePOS-Backup", ""

    def call(self, method: str, url: str, **kw) -> httpx.Response:
        try:
            r = self.http.request(method, url if url.startswith("https://") or url.startswith(G_API) else G_API + url, **kw)
        except httpx.HTTPError as e:
            raise CloudError(f"Không kết nối được tới Google Drive ({type(e).__name__}).") from None
        if r.status_code < 300:
            return r
        why = r.text
        if "storageQuotaExceeded" in why:
            raise CloudError("Google Drive hết dung lượng.")
        if "accessNotConfigured" in why or "SERVICE_DISABLED" in why:
            raise CloudError("Chưa bật Google Drive API trong dự án Google Cloud.")
        raise CloudError(f"Google Drive báo lỗi {r.status_code}.")

    def _list(self, q: str) -> list[dict]:
        out, token = [], None
        while True:
            p = {"q": q, "fields": "nextPageToken,files(id,name,size)", "pageSize": "1000", "orderBy": "createdTime"}
            d = self.call("GET", "/drive/v3/files", params=p | ({"pageToken": token} if token else {})).json()
            out += d.get("files", [])
            token = d.get("nextPageToken")
            if not token:
                return out

    def ready(self) -> str:
        if not self._id:
            esc = self.folder.replace("\\", "\\\\").replace("'", "\\'")
            kind = "application/vnd.google-apps.folder"
            have = self._list(f"name='{esc}' and mimeType='{kind}' and trashed=false")
            self._id = have[0]["id"] if have else self.call(
                "POST", "/drive/v3/files", json={"name": self.folder, "mimeType": kind}).json()["id"]
        return self._id

    def files(self) -> list[Row]:
        rows = (_row(f["id"], f["name"], int(f.get("size", 0))) for f in self._list(f"'{self.ready()}' in parents and trashed=false"))
        return [r for r in rows if r]

    def put(self, path: Path) -> None:
        size = path.stat().st_size
        r = self.call("POST", "/upload/drive/v3/files", params={"uploadType": "resumable", "fields": "id,size"},
                      json={"name": path.name, "parents": [self.ready()]},
                      headers={"X-Upload-Content-Type": "application/zip", "X-Upload-Content-Length": str(size)})
        up = r.headers.get("location", "")
        if not up.startswith(G_API + "/"):
            raise CloudError("Google Drive trả về địa chỉ tải lên lạ.")
        d = self.call("PUT", up, content=_parts(path, 0, size), headers={"Content-Length": str(size)}).json()
        if int(d.get("size", -1)) != size:
            raise CloudError("Đã gửi nhưng file trên Google Drive không đủ dung lượng.")

    def fetch(self, key: str, to: Path) -> None:
        _download(self.http, f"{G_API}/drive/v3/files/{quote(key, safe='')}", to, {"alt": "media"})

    def delete(self, key: str) -> None:
        self.call("DELETE", f"/drive/v3/files/{quote(key, safe='')}")


def _download(http: httpx.Client, url: str, to: Path, params: dict) -> None:
    try:
        with http.stream("GET", url, params=params) as r, open(to, "wb") as f:
            if r.status_code != 200:
                raise CloudError(f"Không lấy được file về (lỗi {r.status_code}).")
            n = 0
            for b in r.iter_bytes(1 << 20):
                n += len(b)
                if n > backup.MAX_UPLOAD:
                    raise CloudError("File quá lớn.")
                f.write(b)
    except httpx.HTTPError as e:
        raise CloudError(f"Đứt kết nối khi lấy file về ({type(e).__name__}).") from None


# ---------------------------------------------------------------- dùng chung
def drive(target: str):
    if target not in NAMES or not connected(target):
        raise CloudError("Chưa kết nối dịch vụ này.")
    return {"nextcloud": Nextcloud, "google": Google}[target](load()[target])


def listing(target: str) -> list[Row]:
    return sorted(drive(target).files(), key=lambda b: b.created, reverse=True)


def fetch(target: str, name: str) -> Path:
    """Lấy một bản về thư mục backups trên máy, kiểm tra xong mới nhận."""
    d = drive(target)
    row = next((b for b in d.files() if b.name == name), None)
    if not row:
        raise CloudError("Không còn bản này trên " + NAMES[target] + ".")
    dest = backup.BACKUP_DIR / row.name
    if dest.exists():
        return dest
    backup.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    tmp = backup.BACKUP_DIR / f"{uuid.uuid4().hex}.part"
    try:
        d.fetch(row.key, tmp)
        backup.validate(tmp)
        tmp.rename(dest)
        return dest
    except backup.BackupError as e:
        raise CloudError(str(e)) from None
    finally:
        tmp.unlink(missing_ok=True)


def _newest() -> Path | None:
    """Bản tự động / bấm tay mới nhất. Bỏ qua bản tạo từ trước v5.7: trong đó còn mật khẩu thư mục mạng."""
    if not backup.BACKUP_DIR.exists():
        return None
    names = sorted((p.name for p in backup.BACKUP_DIR.iterdir()
                    if (m := backup.NAME_RX.fullmatch(p.name)) and m[1] in ("auto", "manual")), reverse=True)
    if not names or not backup.info(backup.BACKUP_DIR / names[0]).meta.get("clean"):
        return None
    return backup.BACKUP_DIR / names[0]


def _expired(rows: list[Row]) -> list[Row]:
    old = datetime.now() - timedelta(days=90)
    autos = sorted((b for b in rows if b.kind == "auto"), key=lambda b: b.created, reverse=True)
    return autos[max(KEEP, 1):] + [b for b in rows if b.kind != "auto" and b.created < old]


def sync() -> None:
    """Gửi bản mới nhất lên các nơi đã kết nối mà chưa có. Không bao giờ ném lỗi."""
    if not any(connected(t) for t in NAMES):
        return
    with _send_lock:
        new = _newest()
        for t in NAMES:
            c = load().get(t, {})
            if not new or not connected(t) or c.get("hold") or c.get("last") == new.name:
                continue
            if c.get("error") and datetime.now().timestamp() - c.get("error_at", 0) < RETRY:
                continue
            busy.add(t)
            try:
                d = drive(t)
                if t == "google":                       # Drive cho phép hai file trùng tên: xoá bản gửi dở trước
                    for b in d.files():
                        if b.name == new.name:
                            d.delete(b.key)
                d.put(new)
                update(t, last=new.name, last_at=f"{datetime.now():%H:%M %d/%m/%Y}", error="", error_at=0)
                gone = _expired(d.files())
                for b in gone:
                    d.delete(b.key)
                audit.record(None, "backup_cloud", new.name, f"lên {NAMES[t]}" + (f", dọn {len(gone)} bản cũ" if gone else ""),
                             user_name="Hệ thống")
            except Exception as e:  # noqa: BLE001
                msg = str(e) if isinstance(e, CloudError) else f"Lỗi không rõ ({type(e).__name__})."
                log.warning("Gửi lên %s lỗi: %s", NAMES[t], msg)
                if connected(t):
                    update(t, error=msg, error_at=datetime.now().timestamp())
                    audit.record(None, "backup_cloud_fail", new.name, f"{NAMES[t]}: {msg}", user_name="Hệ thống")
            finally:
                busy.discard(t)


def kick() -> None:
    """Gửi ngay ở luồng nền, trang web không phải chờ."""
    threading.Thread(target=sync, daemon=True, name="cloud-backup").start()
