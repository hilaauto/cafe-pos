"""Cài app (PWA) và trang Tổng quan."""
from conftest import new_client


def test_file_cai_app_cong_khai():
    c = new_client()
    m = c.get("/manifest.webmanifest")
    assert m.status_code == 200 and m.json()["start_url"] == "/home" and m.json()["display"] == "standalone"
    assert c.get("/sw.js").headers.get("service-worker-allowed") == "/"
    assert c.get("/pwa/icon-192.png").headers["content-type"] == "image/png"
    assert c.get("/offline").status_code == 200


def test_chu_quan_mo_app_vao_tong_quan(admin):
    r = admin.get("/home")
    assert r.status_code == 303 and r.headers["location"] == "/tong-quan"
    r = admin.get("/tong-quan")
    assert r.status_code == 200 and "Doanh thu hôm nay" in r.text


def test_phuc_vu_khong_xem_duoc_tong_quan(waiter):
    assert waiter.get("/home").headers["location"] != "/tong-quan"
    assert waiter.get("/tong-quan").status_code in (302, 303, 403)
