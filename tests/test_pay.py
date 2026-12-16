"""Thanh toán, giảm giá, huỷ hoá đơn."""
from sqlmodel import Session

from app.db import engine
from app.models import Item
from conftest import get_order, open_order

H = {"HX-Request": "true"}


def pay(client, table, **form):
    form.setdefault("method", "cash")
    return client.post(f"/t/{table.id}/pay", data=form, headers=H)


def test_thu_tien_mat_dung_tong_tien(cashier, table, item):
    o = open_order(cashier, table, item, qty=2)          # 2 × 50.000
    r = pay(cashier, table)
    assert r.status_code == 200 and "HX-Redirect" in r.headers
    o = get_order(o.id)
    assert o.status == "paid" and o.total == 100_000 and o.discount == 0
    assert o.payment_method == "cash" and o.paid_by_name and o.paid_at is not None


def test_hoa_don_giu_gia_luc_goi_mon(cashier, table, item):
    o = open_order(cashier, table, item, qty=1)
    with Session(engine) as s:                           # chủ quán đổi giá sau khi khách đã gọi
        it = s.get(Item, item.id)
        it.price = 999_000
        s.add(it)
        s.commit()
    pay(cashier, table)
    assert get_order(o.id).total == 50_000


def test_giam_gia_trong_tran_cua_thu_ngan(cashier, table, item):
    o = open_order(cashier, table, item, qty=2)          # tạm tính 100.000, trần mặc định 20% = 20.000
    pay(cashier, table, discount="20000")
    o = get_order(o.id)
    assert o.status == "paid" and o.discount == 20_000 and o.total == 80_000


def test_giam_gia_vuot_tran_bi_chan(cashier, table, item):
    o = open_order(cashier, table, item, qty=2)
    r = pay(cashier, table, discount="30000")
    assert "Giảm tối đa" in r.text
    assert get_order(o.id).status == "open"              # chưa thu, hoá đơn còn nguyên


def test_giam_gia_am_bi_chan(cashier, table, item):
    o = open_order(cashier, table, item, qty=1)
    pay(cashier, table, discount="-5000")
    assert get_order(o.id).status == "open"


def test_chu_quan_giam_nhieu_nhung_khong_qua_tam_tinh(admin, table, item):
    o = open_order(admin, table, item, qty=2)
    r = pay(admin, table, discount="100001")             # quá tạm tính 1đ
    assert get_order(o.id).status == "open" and "Giảm tối đa" in r.text
    pay(admin, table, discount="100000")                 # miễn phí hoàn toàn: được, có ghi nhật ký
    o = get_order(o.id)
    assert o.status == "paid" and o.total == 0 and o.discount == 100_000


def test_hinh_thuc_thanh_toan_la_gia_tri_la(cashier, table, item):
    o = open_order(cashier, table, item, qty=1)
    r = pay(cashier, table, method="bitcoin")
    assert "không hợp lệ" in r.text and get_order(o.id).status == "open"


def test_chuyen_khoan(cashier, table, item):
    o = open_order(cashier, table, item, qty=1)
    pay(cashier, table, method="transfer")
    assert get_order(o.id).payment_method == "transfer"


def test_bam_thanh_toan_hai_lan_khong_tinh_tien_hai_lan(cashier, table, item):
    o = open_order(cashier, table, item, qty=1)
    pay(cashier, table)
    pay(cashier, table)                                  # lần 2: bàn không còn hoá đơn mở
    from sqlmodel import select, func
    from app.models import Order
    with Session(engine) as s:
        n = s.exec(select(func.count()).select_from(Order).where(Order.table_id == table.id, Order.status == "paid")).one()
    assert n == 1 and get_order(o.id).total == 50_000


def test_ban_trong_khong_tao_hoa_don_khi_thu_tien(cashier, table):
    r = pay(cashier, table)
    assert r.status_code == 200


def test_huy_hoa_don_can_quyen_huy(waiter, admin, table, item):
    o = open_order(waiter, table, item, qty=1)
    r = waiter.post(f"/t/{table.id}/cancel", headers=H)
    assert "quyền" in r.text and get_order(o.id).status == "open"
    admin.post(f"/t/{table.id}/cancel", headers=H)
    assert get_order(o.id).status == "cancelled"


def test_qr_chuyen_khoan_tao_tai_cho(cashier, table, item):
    """Hộp thanh toán hiện QR VietQR tạo ngay trên máy chủ, không cần Internet."""
    from app.settings import S
    with Session(engine) as s:
        S.save(s, {"BANK_ID": "VCB", "BANK_ACC": "0123456789", "BANK_ACC_NAME": "NGUYEN VAN A"})
    try:
        open_order(cashier, table, item, qty=2)
        r = cashier.get(f"/t/{table.id}/pay", headers=H)
        assert r.status_code == 200
        assert "data:image/svg+xml" in r.text and "img.vietqr.io" not in r.text
        # chuỗi VietQR đúng chuẩn EMV: có BIN Vietcombank, số tiền 100000 và CRC ở cuối
        from app import receipt
        p = receipt.vietqr_payload("VCB", "0123456789", 100_000, "HD1 ban 1")
        assert "970436" in p and "5406100000" in p and p[-8:-4] == "6304"
    finally:
        with Session(engine) as s:
            S.save(s, {"BANK_ID": "", "BANK_ACC": "", "BANK_ACC_NAME": ""})
