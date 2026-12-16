"""Tính số liệu doanh thu (dùng chung cho trang web và file Excel) + xuất Excel."""
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from io import BytesIO

from sqlalchemy import func
from sqlmodel import Session, select

from . import config
from .settings import S
from .models import DiningTable, Order, OrderLine

PERIODS = {"day": "Ngày", "month": "Tháng", "quarter": "Quý", "year": "Năm"}
METHOD_VI = {"cash": "Tiền mặt", "transfer": "Chuyển khoản"}


def period_range(p: str, d: date) -> tuple[date, date]:
    """[start, end) của kỳ chứa ngày d."""
    if p == "month":
        start = d.replace(day=1)
        end = (start + timedelta(days=32)).replace(day=1)
    elif p == "quarter":
        m = (d.month - 1) // 3 * 3 + 1
        start = date(d.year, m, 1)
        end = date(d.year + (m + 2) // 12, (m + 2) % 12 + 1, 1)
    elif p == "year":
        start, end = date(d.year, 1, 1), date(d.year + 1, 1, 1)
    else:
        start, end = d, d + timedelta(days=1)
    return start, end


def period_label(p: str, start: date) -> str:
    return {"day": f"ngày {start:%d/%m/%Y}", "month": f"tháng {start.month}/{start.year}",
            "quarter": f"quý {(start.month - 1) // 3 + 1}/{start.year}", "year": f"năm {start.year}"}[p]


def _dt(d: date) -> datetime:
    return datetime.combine(d, datetime.min.time())


@dataclass
class Report:
    p: str
    d: date
    start: date
    end: date
    label: str
    paid: list
    total: int = 0
    prev_total: int = 0
    change: int | None = None
    prev_note: str = ""
    is_current: bool = False
    by_method: dict = field(default_factory=dict)
    bars: list = field(default_factory=list)        # (nhãn, doanh thu, số HĐ)
    chart_title: str = ""
    best: tuple | None = None
    items: list = field(default_factory=list)       # (tên món, SL, tiền) — toàn bộ, đã sắp theo SL
    staff: list = field(default_factory=list)       # (tên thu ngân, số HĐ, doanh thu)

    @property
    def n_orders(self) -> int:
        return len(self.paid)

    @property
    def avg(self) -> int:
        return self.total // len(self.paid) if self.paid else 0

    @property
    def discount(self) -> int:
        return sum(o.discount for o in self.paid)


def build_report(s: Session, p: str, d: date) -> Report:
    p = p if p in PERIODS else "day"
    start, end = period_range(p, d)
    a, b = _dt(start), _dt(end)
    paid = s.exec(select(Order).where(Order.status == "paid", Order.paid_at >= a, Order.paid_at < b)
                  .order_by(Order.paid_at)).all()
    r = Report(p=p, d=d, start=start, end=end, label=period_label(p, start), paid=paid)
    r.total = sum(o.total for o in paid)

    # so với kỳ trước; kỳ đang chạy dở thì so cùng khoảng thời gian đã trôi qua
    prev_start, _ = period_range(p, start - timedelta(days=1))
    r.is_current = start <= date.today() < end
    pa, pb = _dt(prev_start), _dt(start)
    if r.is_current:
        pb = min(pa + (datetime.now() - a), pb)
    r.prev_total = s.exec(select(func.coalesce(func.sum(Order.total), 0))
                          .where(Order.status == "paid", Order.paid_at >= pa, Order.paid_at < pb)).one()
    r.change = round((r.total - r.prev_total) / r.prev_total * 100) if r.prev_total else None
    if not r.is_current:
        r.prev_note = period_label(p, prev_start)
    elif p == "day":
        r.prev_note = f"hôm trước đến cùng giờ {pb:%H:%M}"
    else:
        r.prev_note = f"cùng kỳ trước ({pa:%d/%m} → {pb:%d/%m})"

    r.by_method = {"cash": 0, "transfer": 0}
    staff: dict[str, list[int]] = {}
    for o in paid:
        m = o.payment_method or "cash"
        r.by_method[m] = r.by_method.get(m, 0) + o.total
        st = staff.setdefault(o.paid_by_name or "(chưa ghi nhận)", [0, 0])
        st[0] += 1
        st[1] += o.total
    r.staff = sorted(((k, v[0], v[1]) for k, v in staff.items()), key=lambda x: -x[2])

    # cột biểu đồ: ngày→giờ, tháng→ngày, quý→tuần, năm→tháng
    if p == "day":
        keys = list(range(6, 24)); labels = [f"{h}h" for h in keys]; r.chart_title = "Theo giờ"
        key_of = lambda o: o.paid_at.hour  # noqa: E731
    elif p == "month":
        keys = list(range(1, (end - start).days + 1)); labels = [str(k) for k in keys]; r.chart_title = "Theo ngày"
        key_of = lambda o: o.paid_at.day  # noqa: E731
    elif p == "quarter":
        n = ((end - start).days + 6) // 7
        keys = list(range(n)); labels = [f"T{k + 1}" for k in keys]; r.chart_title = "Theo tuần (T1 = tuần đầu quý)"
        key_of = lambda o: (o.paid_at.date() - start).days // 7  # noqa: E731
    else:
        keys = list(range(1, 13)); labels = [f"Th{k}" for k in keys]; r.chart_title = "Theo tháng"
        key_of = lambda o: o.paid_at.month  # noqa: E731
    sums, cnts = dict.fromkeys(keys, 0), dict.fromkeys(keys, 0)
    for o in paid:
        k = key_of(o)
        if k in sums:
            sums[k] += o.total
            cnts[k] += 1
    r.bars = [(lab, sums[k], cnts[k]) for k, lab in zip(keys, labels)]
    if r.total:
        lab, v, _ = max(r.bars, key=lambda x: x[1])
        name = {"day": f"lúc {lab}", "month": f"ngày {lab}", "quarter": f"tuần {lab[1:]}", "year": f"tháng {lab[2:]}"}[p]
        r.best = (name, v)

    r.items = s.exec(
        select(OrderLine.item_name, func.sum(OrderLine.qty), func.sum(OrderLine.qty * OrderLine.unit_price))
        .join(Order, OrderLine.order_id == Order.id)
        .where(Order.status == "paid", Order.paid_at >= a, Order.paid_at < b)
        .group_by(OrderLine.item_name).order_by(func.sum(OrderLine.qty).desc())
    ).all()
    return r


# ---------------------------------------------------------------- Excel
def to_excel(s: Session, r: Report, exported_by: str) -> bytes:
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, Reference
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    from openpyxl.styles import NamedStyle
    from openpyxl.worksheet.table import Table, TableStyleInfo

    MONEY = '#,##0'
    GREEN = "1F6F5C"
    total_font = Font(bold=True)
    total_fill = PatternFill("solid", fgColor="FFF3D1")

    wb = Workbook()
    # style đặt tên: gán theo tên rẻ hơn rất nhiều so với tạo định dạng mới cho từng ô
    money = NamedStyle(name="money", number_format=MONEY)
    when = NamedStyle(name="when", number_format="dd/mm/yyyy hh:mm")
    pct = NamedStyle(name="pct", number_format="0.0%")
    for st in (money, when, pct):
        wb.add_named_style(st)
    tcount = [0]

    def table(ws, top_row: int, headers: list[str], rows: list[list], money_cols=(), widths=None,
              total_row: list | None = None, styles: dict | None = None):
        """Ghi bảng thành Excel Table (sọc dòng + bộ lọc sẵn), dòng tổng nằm ngay dưới bảng."""
        styles = dict(styles or {})
        for c in money_cols:
            styles[c] = "money"
        ws.append(headers) if top_row == 1 else None
        for row in rows:
            ws.append(row)
        if styles:
            for c, st in styles.items():
                for (cell,) in ws.iter_rows(min_row=top_row + 1, max_row=top_row + len(rows), min_col=c, max_col=c):
                    cell.style = st
        last = top_row + len(rows)
        if rows:
            tcount[0] += 1
            ref = f"A{top_row}:{get_column_letter(len(headers))}{last}"
            t = Table(displayName=f"Bang{tcount[0]}", ref=ref)
            t.tableStyleInfo = TableStyleInfo(name="TableStyleMedium7", showRowStripes=True)
            ws.add_table(t)
        if total_row is not None and rows:
            last += 1
            for c, v in enumerate(total_row, 1):
                cell = ws.cell(last, c, v)
                cell.font, cell.fill = total_font, total_fill
                if c in money_cols:
                    cell.number_format = MONEY
        ws.freeze_panes = ws.cell(top_row + 1, 1)
        for c, w in enumerate(widths or [], 1):
            ws.column_dimensions[get_column_letter(c)].width = w
        return last

    def sum_formula(col: int, first: int, last: int) -> str:
        L = get_column_letter(col)
        return f"=SUBTOTAL(9,{L}{first}:{L}{last})"  # SUBTOTAL: vẫn đúng khi lọc

    # 1. Tổng quan
    ws = wb.active
    ws.title = "Tổng quan"
    ws["A1"] = f"BÁO CÁO DOANH THU {r.label.upper()}"
    ws["A1"].font = Font(bold=True, size=15, color=GREEN)
    ws["A2"] = S.SHOP_NAME
    ws["A3"] = f"Từ {r.start:%d/%m/%Y} đến {(r.end - timedelta(days=1)):%d/%m/%Y} · xuất lúc {datetime.now():%d/%m/%Y %H:%M} bởi {exported_by}"
    ws["A3"].font = Font(italic=True, color="5F6B65")
    kpis = [
        ("Tổng thu", r.total),
        ("Số hoá đơn", r.n_orders),
        ("Trung bình / hoá đơn", r.avg),
        ("Tiền mặt", r.by_method.get("cash", 0)),
        ("Chuyển khoản", r.by_method.get("transfer", 0)),
        ("Đã giảm giá", r.discount),
        (f"Kỳ so sánh: {r.prev_note}", r.prev_total),
        ("Tăng/giảm so với kỳ so sánh", (r.change / 100) if r.change is not None else "—"),
    ]
    for i, (k, v) in enumerate(kpis, 5):
        ws.cell(i, 1, k).font = Font(bold=True)
        c = ws.cell(i, 2, v)
        if isinstance(v, (int, float)):
            c.number_format = "0%" if k.startswith("Tăng/giảm") else MONEY
    ws["B5"].font = Font(bold=True, size=13, color=GREEN)
    ws.column_dimensions["A"].width = 46
    ws.column_dimensions["B"].width = 18
    ws.cell(14, 1, "Ghi chú: doanh thu món tính theo giá bán, chưa trừ giảm giá trên hoá đơn.").font = Font(italic=True, color="5F6B65")

    # 2. Theo thời gian + biểu đồ
    ws = wb.create_sheet("Theo thời gian")
    rows = [[lab, v, n] for lab, v, n in r.bars]
    last = table(ws, 1, [r.chart_title, "Doanh thu (đ)", "Số hoá đơn"], rows, money_cols=(2,),
                 widths=[16, 18, 14], total_row=["Tổng", sum_formula(2, 2, len(rows) + 1), sum_formula(3, 2, len(rows) + 1)])
    if rows:
        ch = BarChart()
        ch.title = f"Doanh thu {r.label} – {r.chart_title.lower()}"
        ch.y_axis.title = "đồng"
        ch.y_axis.numFmt = MONEY
        ch.legend = None
        ch.height, ch.width = 9, 22
        ch.add_data(Reference(ws, min_col=2, min_row=1, max_row=len(rows) + 1), titles_from_data=True)
        ch.set_categories(Reference(ws, min_col=1, min_row=2, max_row=len(rows) + 1))
        ch.series[0].graphicalProperties.solidFill = GREEN
        ws.add_chart(ch, "E2")

    # 3. Món bán
    ws = wb.create_sheet("Món bán")
    item_total = sum(x[2] for x in r.items) or 1
    rows = [[i + 1, name, qty, amt, amt / item_total] for i, (name, qty, amt) in enumerate(r.items)]
    last = table(ws, 1, ["#", "Món", "Số lượng", "Thành tiền (đ)", "Tỷ trọng"], rows, money_cols=(4,),
                 widths=[6, 32, 12, 18, 11],
                 total_row=["", "Tổng", sum_formula(3, 2, len(rows) + 1), sum_formula(4, 2, len(rows) + 1), ""],
                 styles={5: "pct"})

    # 4. Nhân viên thu
    ws = wb.create_sheet("Nhân viên")
    rows = [[n, c, v] for n, c, v in r.staff]
    table(ws, 1, ["Người thu tiền", "Số hoá đơn", "Doanh thu (đ)"], rows, money_cols=(3,), widths=[28, 14, 18],
          total_row=["Tổng", sum_formula(2, 2, len(rows) + 1), sum_formula(3, 2, len(rows) + 1)])

    # 5. Hoá đơn + 6. Chi tiết món
    tables = {t.id: t.name for t in s.exec(select(DiningTable)).all()}
    ids = [o.id for o in r.paid]
    lines = []
    for i in range(0, len(ids), 500):  # giới hạn số tham số của SQLite
        lines += s.exec(select(OrderLine).where(OrderLine.order_id.in_(ids[i:i + 500]))).all()
    by_order: dict[int, list] = {}
    for ln in lines:
        by_order.setdefault(ln.order_id, []).append(ln)

    ws = wb.create_sheet("Hoá đơn")
    rows = []
    for o in r.paid:
        sub = sum(l.qty * l.unit_price for l in by_order.get(o.id, []))
        rows.append([o.id, o.paid_at, tables.get(o.table_id, ""), o.created_by_name, o.paid_by_name,
                     METHOD_VI.get(o.payment_method or "cash", o.payment_method), sub, o.discount, o.total])
    n = len(rows)
    table(ws, 1, ["Số HĐ", "Thời gian thu", "Bàn", "Người mở", "Người thu", "Hình thức", "Tạm tính", "Giảm giá", "Thực thu"],
          rows, money_cols=(7, 8, 9), widths=[9, 18, 10, 16, 16, 14, 14, 12, 14],
          total_row=["Tổng", "", "", "", "", "", sum_formula(7, 2, n + 1), sum_formula(8, 2, n + 1), sum_formula(9, 2, n + 1)],
          styles={2: "when"})

    ws = wb.create_sheet("Chi tiết món")
    paid_at = {o.id: o.paid_at for o in r.paid}
    rows = [[ln.order_id, paid_at.get(ln.order_id), ln.item_name, ln.qty, ln.unit_price, ln.qty * ln.unit_price, ln.note]
            for ln in sorted(lines, key=lambda x: (paid_at.get(x.order_id), x.id))]
    n = len(rows)
    table(ws, 1, ["Số HĐ", "Thời gian", "Món", "SL", "Đơn giá", "Thành tiền", "Ghi chú"], rows, money_cols=(5, 6),
          widths=[9, 18, 28, 7, 12, 14, 24],
          total_row=["Tổng", "", "", sum_formula(4, 2, n + 1), "", sum_formula(6, 2, n + 1), ""],
          styles={2: "when"})

    for w in wb.worksheets:
        w.sheet_view.showGridLines = w.title != "Tổng quan"
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def excel_filename(r: Report) -> str:
    tag = {"day": f"{r.start:%Y-%m-%d}", "month": f"{r.start:%Y-%m}",
           "quarter": f"{r.start.year}-Q{(r.start.month - 1) // 3 + 1}", "year": f"{r.start.year}"}[r.p]
    return f"doanh-thu_{tag}.xlsx"
