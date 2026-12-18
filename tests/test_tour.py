"""Hướng dẫn từng bước: khai báo đúng trên 3 màn, tự hiện 1 lần cho mỗi nhân viên, xem lại được."""
import json
import re

from sqlmodel import Session

from app.db import engine
from app.models import User
from conftest import login, make_user, open_order


def _tour(html: str, key: str) -> list[dict]:
    m = re.search(rf'<script type="application/json" data-tour="{key}">(.*?)</script>', html, re.S)
    assert m, f"thiếu hướng dẫn {key}"
    steps = json.loads(m.group(1))
    assert steps and all({"sel", "title", "text"} <= set(s) for s in steps)
    return steps


def _seen(html: str) -> set[str]:
    m = re.search(r'id="tour-cfg" data-seen="([^"]*)"', html)
    assert m
    return {k for k in m.group(1).split(",") if k}


def test_ba_man_co_huong_dan(cashier, table, item):
    assert _tour(cashier.get("/quay").text, "quay")
    open_order(cashier, table, item, qty=1)
    assert _tour(cashier.get(f"/t/{table.id}").text, "order")
    pay = cashier.get(f"/t/{table.id}/pay", headers={"HX-Request": "true"})
    assert pay.status_code == 200 and _tour(pay.text, "pay")


def test_xem_mot_lan_roi_thoi_va_xem_lai_duoc():
    u = make_user("thu_ngan")
    c = login(u)
    assert _seen(c.get("/quay").text) == set()
    assert c.post("/me/tour/quay").status_code == 204
    assert c.post("/me/tour/quay").status_code == 204       # bấm lại không nhân đôi
    assert c.post("/me/tour/pay").status_code == 204
    assert _seen(c.get("/quay").text) == {"quay", "pay"}
    with Session(engine) as s:
        assert s.get(User, u.id).tours == "pay,quay"
    # nhân viên khác vẫn thấy hướng dẫn
    assert _seen(login(make_user("thu_ngan")).get("/quay").text) == set()
    # Tài khoản -> Xem lại hướng dẫn từ đầu
    r = c.post("/me/tours/reset")
    assert r.status_code == 303 and r.headers["location"] == "/me?ok=tour"
    assert _seen(c.get("/quay").text) == set()


def test_khoa_la_bi_tu_choi_va_phai_dang_nhap(cashier):
    assert cashier.post("/me/tour/xoa-het").status_code == 404
    from conftest import new_client
    assert new_client().post("/me/tour/quay").status_code in (302, 303, 401)


def test_script_huong_dan_khong_bi_cat_ngang(cashier):
    """Một chữ </script> lọt vào chú thích sẽ làm cả đoạn JS in ra màn hình."""
    html = cashier.get("/quay").text
    start = html.index("window.Tour ||")
    end = html.index("return { start, end, scan };")
    assert "</script>" not in html[start:end]
