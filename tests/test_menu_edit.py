"""Sửa/xoá nhóm món, bàn, món: chỉ Quản trị được xoá; xoá không làm hỏng hoá đơn và báo cáo cũ."""
from sqlmodel import Session, select

from app.db import engine
from app.models import Category, DiningTable, Item, Order
from conftest import login, make_user, open_order


def _cat(name="Nhóm thử") -> Category:
    with Session(engine) as s:
        c = Category(name=name)
        s.add(c)
        s.commit()
        s.refresh(c)
        return c


def test_sua_nhom_va_ban(admin, table):
    c = _cat()
    r = admin.post(f"/menu/category/{c.id}", data={"name": "Trà trái cây", "sort": "3"})
    assert r.status_code == 303 and "ok=" in r.headers["location"]
    r = admin.post(f"/menu/table/{table.id}", data={"name": "VIP 1", "area": "Lầu 1", "sort": "5"})
    assert r.status_code == 303
    with Session(engine) as s:
        assert (s.get(Category, c.id).name, s.get(Category, c.id).sort) == ("Trà trái cây", 3)
        t = s.get(DiningTable, table.id)
        assert (t.name, t.area, t.sort) == ("VIP 1", "Lầu 1", 5)
    assert admin.post(f"/menu/category/{c.id}", data={"name": "  "}).headers["location"].startswith("/menu?err=")


def test_quan_ly_sua_duoc_nhung_khong_xoa_duoc(table):
    ql = login(make_user("quan_ly"))
    c = _cat()
    assert ql.post(f"/menu/category/{c.id}", data={"name": "Đổi tên"}).status_code == 303
    for url in (f"/menu/category/{c.id}/delete", f"/menu/table/{table.id}/delete"):
        assert ql.post(url).status_code in (302, 303, 403)
    with Session(engine) as s:
        assert s.get(Category, c.id) and s.get(DiningTable, table.id)
    assert 'formaction="/menu/table/' not in ql.get("/menu").text   # không hiện nút xoá


def test_khong_xoa_nhom_con_mon(admin, item):
    r = admin.post(f"/menu/category/{item.category_id}/delete")
    assert "err=" in r.headers["location"]
    with Session(engine) as s:
        assert s.get(Category, item.category_id)


def test_xoa_ban(admin, cashier, table, item):
    # bàn đang có khách -> chặn
    open_order(cashier, table, item, qty=1)
    assert "err=" in admin.post(f"/menu/table/{table.id}/delete").headers["location"]
    # thu tiền xong -> xoá được, nhưng còn hoá đơn nên chỉ ẩn, báo cáo giữ tên bàn
    assert cashier.post(f"/t/{table.id}/pay", data={"method": "cash", "discount": "0"}).status_code in (200, 303)
    assert "ok=" in admin.post(f"/menu/table/{table.id}/delete").headers["location"]
    with Session(engine) as s:
        t = s.get(DiningTable, table.id)
        assert t is not None and t.deleted
    assert f'data-t="{table.id}"' not in admin.get("/quay").text
    # bàn chưa từng dùng -> xoá hẳn
    with Session(engine) as s:
        t2 = DiningTable(name="Tạm")
        s.add(t2)
        s.commit()
        s.refresh(t2)
    admin.post(f"/menu/table/{t2.id}/delete")
    with Session(engine) as s:
        assert s.get(DiningTable, t2.id) is None


def test_xoa_mon(admin, cashier, table, item):
    hx = {"HX-Request": "true"}
    open_order(cashier, table, item, qty=1)
    r = admin.post(f"/menu/item/{item.id}/delete", headers=hx)
    assert "toast" in r.text            # đang trong hoá đơn mở -> chặn
    cashier.post(f"/t/{table.id}/pay", data={"method": "cash", "discount": "0"})
    assert admin.post(f"/menu/item/{item.id}/delete", headers=hx).text == ""
    with Session(engine) as s:
        it = s.get(Item, item.id)
        assert it.deleted and not it.active     # đã bán -> ẩn, hoá đơn cũ còn nguyên
        o = s.exec(select(Order).where(Order.table_id == table.id)).first()
        assert o.lines[0].item_name == item.name
    assert f'id="item-{item.id}"' not in admin.get("/menu").text
    assert admin.get("/report").status_code == 200
