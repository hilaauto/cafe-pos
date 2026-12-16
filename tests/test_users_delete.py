"""Xoá hẳn nhân viên: phải khoá trước, không tự xoá mình, hoá đơn cũ giữ tên."""
from sqlmodel import Session, select

from app.audit import AuditLog
from app.db import engine
from app.models import Order, User
from conftest import login, make_user, open_order


def test_xoa_nhan_vien_hoa_don_cu_giu_ten(admin, table, item):
    u = make_user("thu_ngan", pin="5826", name="Thu Ngân Nghỉ")
    c = login(u, "5826")
    open_order(c, table, item, qty=1)
    assert c.post(f"/t/{table.id}/pay", data={"method": "cash", "discount": "0", "given": "0"}).status_code == 200

    r = admin.post(f"/users/{u.id}/delete")                        # đang làm việc: chưa cho xoá
    assert "Khoá nhân viên trước" in r.text
    with Session(engine) as s:
        x = s.get(User, u.id); x.active = False; s.add(x); s.commit()
    r = admin.post(f"/users/{u.id}/delete")
    assert r.status_code == 303 and "/users?msg=" in r.headers["location"]
    with Session(engine) as s:
        assert s.get(User, u.id) is None
        assert s.exec(select(AuditLog).where(AuditLog.action == "user_delete")).first()
        o = s.exec(select(Order).where(Order.paid_by == u.id)).first()
        assert o and o.paid_by_name == "Thu Ngân Nghỉ"            # doanh thu cũ vẫn có tên


def test_khong_tu_xoa_minh(admin):
    with Session(engine) as s:
        me = s.exec(select(User).where(User.username == "admin")).first()
    r = admin.post(f"/users/{me.id}/delete")
    assert "Không tự xoá" in r.text


def test_phuc_vu_khong_xoa_duoc(waiter):
    other = make_user("thu_ngan", pin="5827")
    with Session(engine) as s:
        x = s.get(User, other.id); x.active = False; s.add(x); s.commit()
    assert waiter.post(f"/users/{other.id}/delete").status_code in (302, 303, 403)
    with Session(engine) as s:
        assert s.get(User, other.id) is not None
