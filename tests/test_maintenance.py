"""Xoá dữ liệu bán hàng bằng dòng lệnh (python -m app.maintenance), không có route web."""
from sqlmodel import Session, select

from app import backup, maintenance
from app.audit import AuditLog
from app.db import engine
from app.models import DiningTable, Item, Order, User


def test_xoa_ban_hang_co_sao_luu_va_giu_thuc_don(cashier, table, item):
    from conftest import open_order
    open_order(cashier, table, item, qty=2)
    cashier.post(f"/t/{table.id}/pay", data={"method": "cash", "discount": "0", "given": "0"})
    n = maintenance.counts()
    assert n["hoa_don"] >= 1 and n["dong_mon"] >= 1

    r = maintenance.wipe_sales()
    assert r["hoa_don"] == n["hoa_don"] and r["dong_mon"] == n["dong_mon"] and r["nhat_ky"] == 0
    with Session(engine) as s:
        assert s.exec(select(Order)).first() is None
        assert s.get(Item, item.id) and s.get(DiningTable, table.id) and s.exec(select(User)).first()
        assert s.exec(select(AuditLog).where(AuditLog.action == "sales_wipe")).first()
    # bản sao lưu trước khi xoá có đủ hoá đơn cũ, khôi phục được
    b = backup.info(backup.get(r["sao_luu"]))
    assert b.kind == "pre-wipe" and b.kind_label == "Trước khi xoá dữ liệu"
    backup.restore(b.path)
    with Session(engine) as s:
        assert len(s.exec(select(Order)).all()) == n["hoa_don"]


def test_xoa_ca_nhat_ky_chi_con_dong_ghi_viec_xoa():
    maintenance.wipe_sales(include_audit=True)
    with Session(engine) as s:
        rows = s.exec(select(AuditLog)).all()
    assert [r.action for r in rows] == ["sales_wipe"]


def test_thieu_yes_thi_khong_xoa(capsys):
    assert maintenance.main(["xoa-ban-hang"]) == 2
    assert maintenance.main(["dem"]) == 0
    assert "hoá đơn" in capsys.readouterr().out


def test_khong_co_route_web_nao_xoa_du_lieu(admin):
    from app.main import app
    paths = [r.path for r in app.routes]
    assert not any("wipe" in p or "xoa-du-lieu" in p for p in paths)
