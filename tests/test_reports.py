"""Báo cáo doanh thu và xuất Excel."""
import io
from datetime import date, datetime

from openpyxl import load_workbook
from sqlmodel import Session

from app import reports
from app.db import engine
from app.models import DiningTable, Item, Order, OrderLine

H = {"HX-Request": "true"}


def _paid(s, table_id, lines, method="cash", discount=0, paid_by="Thu ngân A", when=None):
    o = Order(table_id=table_id, status="paid", payment_method=method, discount=discount,
              paid_at=when or datetime.now(), paid_by_name=paid_by)
    s.add(o)
    s.flush()
    sub = 0
    for name, price, qty in lines:
        s.add(OrderLine(order_id=o.id, item_id=1, item_name=name, unit_price=price, qty=qty, bar_status="done"))
        sub += price * qty
    o.total = sub - discount
    s.add(o)
    return o


def test_bao_cao_ngay_cong_dung_va_bo_hoa_don_huy_hoac_dang_mo(admin, table):
    day = date(2031, 5, 17)                       # ngày riêng, không lẫn với test khác
    at = datetime(2031, 5, 17, 9, 30)
    with Session(engine) as s:
        t = s.get(DiningTable, table.id)
        _paid(s, t.id, [("Cà phê", 25_000, 2), ("Bạc xỉu", 28_000, 1)], when=at)          # 78.000
        _paid(s, t.id, [("Cà phê", 25_000, 1)], method="transfer", discount=5_000, when=at)  # 20.000
        x = Order(table_id=t.id, status="cancelled", paid_at=at, total=999_999)
        y = Order(table_id=t.id, status="open", total=111_111)
        s.add(x)
        s.add(y)
        s.commit()
        r = reports.build_report(s, "day", day)
    assert r.n_orders == 2
    assert r.total == 98_000
    assert r.discount == 5_000
    assert r.by_method["cash"] == 78_000 and r.by_method["transfer"] == 20_000
    top = {name: (qty, amt) for name, qty, amt in r.items}
    assert top["Cà phê"] == (3, 75_000) and top["Bạc xỉu"] == (1, 28_000)
    assert r.avg == 49_000


def test_bao_cao_thang_gom_dung_ngay(admin, table):
    with Session(engine) as s:
        _paid(s, table.id, [("A", 10_000, 1)], when=datetime(2032, 2, 1, 8, 0))
        _paid(s, table.id, [("A", 10_000, 2)], when=datetime(2032, 2, 29, 23, 59))
        _paid(s, table.id, [("A", 10_000, 5)], when=datetime(2032, 3, 1, 0, 0))     # sang tháng sau
        s.commit()
        r = reports.build_report(s, "month", date(2032, 2, 10))
    assert r.total == 30_000 and r.n_orders == 2
    assert len(r.bars) == 29                       # 2032 nhuận


def test_trang_bao_cao_va_excel_mo_duoc(admin, table):
    day = "2033-07-04"
    with Session(engine) as s:
        _paid(s, table.id, [("Trà đào", 35_000, 2)], when=datetime(2033, 7, 4, 14, 0))
        s.commit()
    assert admin.get(f"/report?p=day&d={day}").status_code == 200
    r = admin.get(f"/report/export?p=day&d={day}")
    assert r.status_code == 200 and "spreadsheetml" in r.headers["content-type"]
    wb = load_workbook(io.BytesIO(r.content))
    assert len(wb.sheetnames) == 6
    text = " ".join(str(c.value) for ws in wb for row in ws.iter_rows() for c in row if c.value is not None)
    assert "Trà đào" in text and "70000" in text.replace(".", "").replace(",", "")
