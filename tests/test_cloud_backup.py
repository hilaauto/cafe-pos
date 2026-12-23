"""Sao lưu lên Nextcloud / Google Drive, dùng máy chủ giả trong tests/fake_cloud.py."""
import json
import stat
import time
import zipfile
from datetime import datetime, timedelta

import pytest
from sqlmodel import Session, select

from app import backup, cloud_backup as cb, config
from app.audit import AuditLog
from app.db import engine
from app.models import Item
from app.settings import S
from tests.fake_cloud import start

DIR = "/remote.php/dav/files/dam/Quán/Sao lưu/"
ID = "ok.apps.googleusercontent.com"


@pytest.fixture
def fake(monkeypatch):
    for p in backup.BACKUP_DIR.glob("*") if backup.BACKUP_DIR.exists() else []:
        p.unlink()
    cb.FILE.unlink(missing_ok=True)
    cb.pending.clear()
    st, url, srv = start()
    monkeypatch.setattr(cb, "G_AUTH", url)
    monkeypatch.setattr(cb, "G_API", url)
    monkeypatch.setattr(cb, "kick", cb.sync)            # gửi ngay trong test, không qua luồng nền
    yield st, url
    srv.shutdown()
    cb.FILE.unlink(missing_ok=True)


def nc(admin, url, **kw):
    return admin.post("/backup/cloud/nextcloud", data=dict(url=url + "/index.php/apps/files", user="dam@x.vn", password="app-pass",
                                                           folder="/Quán/Sao lưu/") | kw)


def page(admin, r=None):
    return admin.get(r.headers["location"] if r else "/backup").text


def fake_name(days, kind="auto"):
    return f"cafe-backup_{datetime.now() - timedelta(days=days):%Y%m%d}-233000_{kind}.zip"


def test_nextcloud_gui_va_khoi_phuc_khi_mat_ban_tren_may(admin, fake, item):
    st, url = fake
    assert "từ chối đăng nhập" in page(admin, nc(admin, url, password="sai")) and not cb.connected("nextcloud")
    assert "Đã kết nối Nextcloud" in page(admin, nc(admin, url))
    (path, data), = st.dav.items()
    name = path.removeprefix(DIR)
    assert data == (backup.BACKUP_DIR / name).read_bytes()
    n = len(st.log)
    cb.sync()
    assert len(st.log) == n                              # đã gửi rồi thì không gửi lại
    with Session(engine) as s:
        s.delete(s.get(Item, item.id))
        s.commit()
    (backup.BACKUP_DIR / name).unlink()                  # máy chủ hỏng, chỉ còn bản trên cloud
    assert "Lấy về và khôi phục" in admin.get("/backup/cloud/nextcloud/list").text
    r = admin.post(f"/backup/cloud/nextcloud/fetch/{name}")
    assert r.headers["location"] == f"/backup/restore/{name}"
    r = admin.post(r.headers["location"], data={"confirm": "KHOI PHUC", "pin": "482913"})
    assert r.headers["location"].startswith("/login")
    with Session(engine) as s:
        assert s.exec(select(Item).where(Item.name == item.name)).first()
    assert cb.connected("nextcloud")                     # khôi phục không làm mất kết nối


def test_google(admin, fake):
    st, _ = fake
    go = lambda cid=ID: admin.post("/backup/cloud/google", data=dict(client_id=cid, client_secret="bi-mat-gg", folder="Quán 'A'"))  # noqa: E731
    assert "không nhận Client ID" in page(admin, go("sai.apps.googleusercontent.com"))
    go()
    assert "ABCD-EFGH" in page(admin)
    assert "chưa báo xong" in page(admin, admin.post("/backup/cloud/google/done"))
    st.allow = True
    assert "Đã kết nối Google Drive" in page(admin, admin.post("/backup/cloud/google/done"))
    cb.update("google", last="")
    cb.sync()                                            # gửi lại không sinh file trùng
    files = [v for v in st.drive.values() if v.get("data")]
    assert len(files) == 1 and files[0]["data"] == (backup.BACKUP_DIR / files[0]["name"]).read_bytes()
    assert [v["name"] for v in st.drive.values() if "mimeType" in v] == ["Quán 'A'"]
    (backup.BACKUP_DIR / files[0]["name"]).unlink()
    assert admin.post(f"/backup/cloud/google/fetch/{files[0]['name']}").headers["location"].startswith("/backup/restore/")
    st.revoked = True
    assert "In production" in page(admin, admin.post("/backup/cloud/google/send"))
    admin.post("/backup/cloud/google/off")
    assert set(cb.load()["google"]) == {"client_id", "client_secret", "folder"}


def test_thu_muc_da_co_ban_thi_dung_lai_hoi(admin, fake):
    """Hai stack lỡ dùng chung thư mục: không được gửi lẫn, không được dọn bản của nhau."""
    st, url = fake
    st.dirs |= {"/remote.php/dav/files/dam/Quán/", DIR}
    st.dav[DIR + fake_name(1)] = b"cua quan khac"
    backup.create("manual")
    assert "đã có 1 bản" in page(admin, nc(admin, url))
    cb.sync()
    assert list(st.dav.values()) == [b"cua quan khac"]
    assert "Đúng thư mục, bắt đầu gửi" in page(admin)
    admin.post("/backup/cloud/nextcloud/send")
    assert len(st.dav) == 2


def test_khong_lo_mat_khau(admin, fake):
    st, url = fake
    with Session(engine) as s:
        S.save(s, {"REMOTE_PASS": "mat-khau-nas-9"})
    try:
        nc(admin, url)
        st.allow = True
        admin.post("/backup/cloud/google", data=dict(client_id=ID, client_secret="bi-mat-gg", folder="Q"))
        admin.post("/backup/cloud/google/done")
        b = backup.create("manual")
        with zipfile.ZipFile(b.path) as z:
            raw = b"".join(z.read(n) for n in z.namelist())
        with Session(engine) as s:
            logs = " ".join(f"{a.target} {a.detail}" for a in s.exec(select(AuditLog)))
        for secret in ("mat-khau-nas-9", "app-pass", "bi-mat-gg", config.SECRET_KEY):
            assert secret.encode() not in raw and secret not in page(admin) and secret not in logs
        assert stat.S_IMODE(cb.FILE.stat().st_mode) == 0o600
        backup.restore(b.path)
        assert S.REMOTE_PASS == "mat-khau-nas-9"         # khôi phục vẫn giữ mật khẩu đang dùng
    finally:
        with Session(engine) as s:
            S.save(s, {"REMOTE_PASS": ""})


def test_khong_gui_ban_tao_truoc_khi_nang_cap(admin, fake):
    st, url = fake
    nc(admin, url)
    st.dav.clear()
    b = backup.create("manual")
    with zipfile.ZipFile(b.path) as z:
        files = {n: z.read(n) for n in z.namelist()}
    meta = json.loads(files["manifest.json"])
    del meta["clean"]                                    # bản cũ: trong DB còn mật khẩu thư mục mạng
    with zipfile.ZipFile(b.path, "w") as z:
        for n, d in files.items():
            z.writestr(n, json.dumps(meta) if n == "manifest.json" else d)
    cb.sync()
    assert not st.dav
    assert backup.validate(b.path)                       # vẫn khôi phục được bình thường


def test_mat_mang_thi_bao_loi_va_thu_lai(admin, fake):
    st, url = fake
    nc(admin, url)
    st.full = True
    b = backup.create("manual")
    time.sleep(1.1)
    b = backup.create("manual")
    cb.sync()
    assert b.path.exists() and "hết dung lượng" in page(admin)
    st.full = False
    n = len(st.log)
    cb.sync()
    assert len(st.log) == n                              # chưa đủ một giờ
    cb.update("nextcloud", error_at=time.time() - 3700)
    cb.sync()
    assert DIR + b.name in st.dav and "hết dung lượng" not in page(admin)


def test_file_lon_chia_nho(admin, fake, monkeypatch):
    st, url = fake
    monkeypatch.setattr(cb, "CHUNK", 3_000)
    nc(admin, url)
    (path, data), = st.dav.items()
    assert data == (backup.BACKUP_DIR / path.removeprefix(DIR)).read_bytes()
    assert sum(m == "PUT" and "/uploads/" in p for m, p in st.log) > 1


def test_don_ban_cu_khong_dung_file_khac(admin, fake, monkeypatch):
    st, url = fake
    nc(admin, url)
    monkeypatch.setattr(cb, "KEEP", 3)
    for i in range(1, 7):
        st.dav[DIR + fake_name(i)] = b"x"
    st.dav[DIR + fake_name(120, "manual")] = b"x"
    st.dav[DIR + "anh-gia-dinh.jpg"] = b"x"
    admin.post("/backup/cloud/nextcloud/send")
    left = {p.removeprefix(DIR) for p in st.dav}
    assert {n for n in left if "_auto" in n} == {fake_name(i) for i in (1, 2, 3)}
    assert "anh-gia-dinh.jpg" in left and fake_name(120, "manual") not in left


def test_chi_quan_tri_moi_dung_duoc(cashier, admin, fake):
    _, url = fake
    for u in ("/backup/cloud/nextcloud", "/backup/cloud/google/done", "/backup/cloud/nextcloud/off", "/backup/cloud/google/send"):
        r = cashier.post(u, data={"url": url})
        assert r.status_code == 403 or r.headers.get("location", "").split("?")[0] not in ("/backup",), u
    assert not cb.FILE.exists()
    assert admin.get("/backup/cloud/la/list").status_code == 404


def test_ten_thu_muc_mac_dinh():
    assert cb.default_folder("Cafe Chất Ba Tơ") == "CafePOS-Cafe-Chat-Ba-To"
    assert cb.default_folder("") == "CafePOS-Backup"
    assert cb.clean_folder("/a/../b\\c/", "x") == "a/b/c"
