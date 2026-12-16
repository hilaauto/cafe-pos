"""Việc bảo trì chạy bằng dòng lệnh TRONG container, không có route web.

    python -m app.maintenance dem                 # đếm hoá đơn / dòng món / nhật ký
    python -m app.maintenance xoa-ban-hang --yes  # sao lưu rồi xoá toàn bộ hoá đơn
    python -m app.maintenance xoa-ban-hang --yes --ca-nhat-ky

Thường gọi qua scripts/xoa-du-lieu-ban-hang.sh (chạy trên máy chủ, có hỏi xác nhận).
Giữ nguyên: thực đơn, bàn, nhân viên, cài đặt, ảnh, các bản sao lưu.
"""
from __future__ import annotations

import argparse
import sqlite3
import sys

from . import backup, config


def _vnd(n: int) -> str:
    return f"{n:,}".replace(",", ".") + "đ"


def _connect() -> sqlite3.Connection:
    return sqlite3.connect(config.DB_PATH, timeout=30)


def counts() -> dict[str, int]:
    c = _connect()
    try:
        q = lambda sql: c.execute(sql).fetchone()[0]  # noqa: E731
        return {
            "hoa_don": q('select count(*) from "order"'),
            "hoa_don_da_thu": q("select count(*) from \"order\" where status = 'paid'"),
            "ban_dang_mo": q("select count(*) from \"order\" where status = 'open'"),
            "dong_mon": q("select count(*) from order_line"),
            "doanh_thu": q("select coalesce(sum(total), 0) from \"order\" where status = 'paid'"),
            "nhat_ky": q("select count(*) from audit_log"),
        }
    finally:
        c.close()


def wipe_sales(include_audit: bool = False) -> dict:
    """Sao lưu (kind 'pre-wipe') rồi xoá hoá đơn + dòng món (+ nhật ký nếu chọn). Trả về số liệu đã xoá."""
    before = counts()
    safety = backup.create("pre-wipe")          # lỡ tay: Sao lưu → Khôi phục bản "Trước khi xoá dữ liệu"
    c = _connect()
    try:
        with c:   # một giao dịch: hoặc xoá hết, hoặc không xoá gì
            n_line = c.execute("delete from order_line").rowcount
            n_order = c.execute('delete from "order"').rowcount
            n_audit = c.execute("delete from audit_log").rowcount if include_audit else 0
        try:
            c.execute("vacuum")                  # thu gọn file; app đang bận thì bỏ qua, không sao
        except sqlite3.OperationalError:
            pass
    finally:
        c.close()
    from .audit import record   # ghi lại chính việc xoá (dòng đầu tiên của nhật ký mới nếu đã xoá nhật ký)
    record(None, "sales_wipe", f"{n_order} hoá đơn, {n_line} dòng món" + (f", {n_audit} dòng nhật ký" if include_audit else ""),
           f"doanh thu đã xoá {_vnd(before['doanh_thu'])}; sao lưu trước khi xoá: {safety.name}",
           before["doanh_thu"], user_name="Máy chủ (dòng lệnh)")
    return {"hoa_don": n_order, "dong_mon": n_line, "nhat_ky": n_audit, "doanh_thu": before["doanh_thu"],
            "sao_luu": safety.name}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.maintenance")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("dem", help="đếm dữ liệu bán hàng")
    w = sub.add_parser("xoa-ban-hang", help="sao lưu rồi xoá toàn bộ hoá đơn")
    w.add_argument("--yes", action="store_true", help="bắt buộc, để không lỡ tay chạy")
    w.add_argument("--ca-nhat-ky", action="store_true", help="xoá luôn nhật ký thao tác")
    a = ap.parse_args(argv)
    import logging
    logging.getLogger("audit").setLevel(logging.ERROR)   # dòng lệnh: chỉ in kết quả, không in log app

    if a.cmd == "dem":
        n = counts()
        print(f"{n['hoa_don']} hoá đơn ({n['hoa_don_da_thu']} đã thu, {n['ban_dang_mo']} bàn đang mở), "
              f"{n['dong_mon']} dòng món, doanh thu {_vnd(n['doanh_thu'])}, {n['nhat_ky']} dòng nhật ký")
        return 0
    if not a.yes:
        print("Thiếu --yes. Không xoá gì.", file=sys.stderr)
        return 2
    r = wipe_sales(include_audit=a.ca_nhat_ky)
    print(f"Đã xoá {r['hoa_don']} hoá đơn, {r['dong_mon']} dòng món"
          + (f", {r['nhat_ky']} dòng nhật ký" if a.ca_nhat_ky else "") + ".")
    print(f"Bản sao lưu trước khi xoá: {r['sao_luu']} (xem trong trang Sao lưu).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
