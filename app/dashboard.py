"""Số liệu cho màn hình Tổng quan của chủ quán (xem nhanh trên điện thoại)."""
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from sqlalchemy import func
from sqlmodel import Session, select

from . import reports
from .audit import AuditLog
from .models import DiningTable, Order

WEEKDAYS = ["T2", "T3", "T4", "T5", "T6", "T7", "CN"]


@dataclass
class Overview:
    today: "reports.Report"
    discount: int = 0
    open_tables: int = 0
    open_amount: int = 0
    open_list: list = field(default_factory=list)    # (tên bàn, tiền, phút)
    cancels: int = 0
    cancel_amount: int = 0
    days: list = field(default_factory=list)         # (nhãn, ngày, doanh thu, % thanh)
    week_total: int = 0
    recent: list = field(default_factory=list)       # Order đã thu gần nhất
    updated: datetime = field(default_factory=datetime.now)


def build(s: Session) -> Overview:
    today = date.today()
    r = reports.build_report(s, "day", today)
    ov = Overview(today=r)
    ov.discount = sum(o.discount or 0 for o in r.paid)

    now = datetime.now()
    names = {t.id: t.name for t in s.exec(select(DiningTable)).all()}
    for o in s.exec(select(Order).where(Order.status == "open").order_by(Order.created_at)).all():
        amt = sum(l.amount for l in o.lines)
        if amt:
            ov.open_tables += 1
            ov.open_amount += amt
            ov.open_list.append((names.get(o.table_id, "?"), amt, int((now - o.created_at).total_seconds() // 60)))

    start = datetime.combine(today, datetime.min.time())
    rows = s.exec(select(AuditLog.action, func.count(), func.coalesce(func.sum(AuditLog.amount), 0))
                  .where(AuditLog.at >= start, AuditLog.action.in_(["order_cancel", "line_cancel"]))
                  .group_by(AuditLog.action)).all()
    ov.cancels = sum(n for _, n, _ in rows)
    ov.cancel_amount = sum(a for _, _, a in rows)

    first = today - timedelta(days=6)
    a = datetime.combine(first, datetime.min.time())
    b = datetime.combine(today + timedelta(days=1), datetime.min.time())
    per_day = {d: 0 for d in (first + timedelta(days=i) for i in range(7))}
    for paid_at, total in s.exec(select(Order.paid_at, Order.total)
                                 .where(Order.status == "paid", Order.paid_at >= a, Order.paid_at < b)).all():
        per_day[paid_at.date()] = per_day.get(paid_at.date(), 0) + (total or 0)
    top = max(per_day.values()) or 1
    ov.days = [("Hôm nay" if d == today else WEEKDAYS[d.weekday()], d, v, round(v * 100 / top)) for d, v in per_day.items()]
    ov.week_total = sum(per_day.values())
    ov.recent = list(reversed(r.paid[-5:]))
    return ov
