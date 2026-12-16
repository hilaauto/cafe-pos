"""Đăng nhập, phân quyền, khoá PIN, PIN yếu."""
from sqlmodel import Session

from app import auth
from app.db import engine
from app.models import User
from conftest import login, make_user, new_client

H = {"HX-Request": "true"}


def test_chua_dang_nhap_bi_dua_ve_login():
    c = new_client()
    r = c.get("/")
    assert r.status_code == 303 and r.headers["location"].startswith("/login")
    assert c.get("/report").status_code == 303
    assert c.post("/t/1/pay", data={"method": "cash"}).status_code == 303


def test_trang_cong_khai_khong_can_dang_nhap():
    c = new_client()
    assert c.get("/thuc-don").status_code == 200
    assert c.get("/health").status_code == 200


def test_phuc_vu_khong_vao_duoc_bao_cao_va_quan_tri(waiter):
    for path in ("/report", "/report/export", "/users", "/settings", "/logs", "/backup", "/menu"):
        r = waiter.get(path)
        assert r.status_code == 403, path


def test_goi_thang_api_van_bi_chan_theo_quyen(waiter, table):
    r = waiter.post(f"/t/{table.id}/pay", data={"method": "cash"}, headers=H)
    assert "quyền" in r.text
    r = waiter.post("/users", data={"name": "X", "username": "xx", "pin": "5555", "perm_ban": "1"}, headers=H)
    assert "quyền" in r.text or r.status_code == 403


def test_thu_ngan_khong_xem_duoc_doanh_thu(cashier):
    assert cashier.get("/report").status_code == 403
    assert cashier.get("/report/export").status_code == 403


def test_pha_che_chi_vao_man_pha_che():
    c = login(make_user("pha_che"))
    assert c.get("/bar").status_code == 200
    assert c.get("/").status_code == 403


def test_khoa_tai_khoan_sau_5_lan_sai_pin():
    u = make_user("order", pin="7391")
    c = new_client()
    for _ in range(auth.MAX_FAILS):
        c.post("/login", data={"uid": u.id, "pin": "0001"})
    r = c.post("/login", data={"uid": u.id, "pin": "7391"})      # PIN đúng nhưng đang bị khoá
    assert "quá nhiều lần" in r.headers["location"] or "%C3%A1" in r.headers["location"]
    auth.clear_fails(u.id)


def test_doi_pin_thi_phien_cu_het_hieu_luc():
    u = make_user("order", pin="7391")
    old = login(u)
    assert old.get("/me").status_code == 200
    new = login(u)
    r = new.post("/me/pin", data={"old": "7391", "new": "8264"})
    assert r.status_code == 303
    assert old.get("/me").status_code == 303                       # máy cũ bị đẩy ra
    assert new.get("/me").status_code == 200                       # máy vừa đổi vẫn dùng tiếp


def test_nguoi_ngung_hoat_dong_khong_dang_nhap_duoc():
    u = make_user("order")
    c = login(u)
    with Session(engine) as s:
        x = s.get(User, u.id)
        x.active = False
        s.add(x)
        s.commit()
    assert c.get("/me").status_code == 303


# ---------------------------------------------------------------- PIN yếu cho tài khoản quản trị
def test_admin_pin_yeu_bi_buoc_doi_truoc_khi_lam_gi_khac():
    u = make_user("admin", pin="1234")
    c = login(u, "1234")
    r = c.get("/")
    assert r.status_code == 303 and r.headers["location"] == "/me?must=1"
    r = c.get("/report")
    assert r.headers["location"] == "/me?must=1"
    r = c.post("/t/1/pay", data={"method": "cash"}, headers=H)     # HTMX: HX-Redirect
    assert r.headers.get("HX-Redirect") == "/me?must=1"
    assert "dễ đoán" in c.get("/me?must=1").text


def test_admin_khong_duoc_doi_sang_pin_yeu_khac():
    u = make_user("admin", pin="1234")
    c = login(u, "1234")
    for weak in ("0000", "1111", "123456", "5555"):
        r = c.post("/me/pin", data={"old": "1234", "new": weak})
        assert r.status_code == 200 and "dễ đoán" in r.text, weak
    r = c.post("/me/pin", data={"old": "1234", "new": "908172"})
    assert r.status_code == 303
    assert c.get("/report").status_code == 200                      # đổi xong dùng bình thường


def test_nhan_vien_thuong_pin_yeu_van_duoc():
    u = make_user("order", pin="1111")                              # không có quyền quản trị: không ép
    assert login(u, "1111").get("/").status_code == 200


def test_lan_dau_doi_pin_xong_vao_cai_dat_quan():
    """Quán mới (chưa cài đặt): chủ quán bị ép đổi PIN 1234, đổi xong vào thẳng Cài đặt quán."""
    from app.settings import S
    from conftest import make_user, login
    with Session(engine) as s:
        old = S.SETUP_DONE
        S.save(s, {"SETUP_DONE": ""})
    try:
        u = make_user("admin", pin="1234")
        c = login(u, "1234")
        r = c.post("/me/pin", data={"old": "1234", "new": "582047"})
        assert r.status_code == 303 and r.headers["location"] == "/settings?first=1"
    finally:
        with Session(engine) as s:
            S.save(s, {"SETUP_DONE": old or "1"})
