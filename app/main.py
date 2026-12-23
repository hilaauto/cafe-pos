import asyncio
import io
import json
import logging
import re
import shutil
import secrets
import time
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from urllib.parse import quote

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import func
from sqlmodel import Session, select

from . import audit, auth, backup, cloud_backup, config, dashboard, pwa, remote_backup, events, images, logsetup, printing, receipt, reports
from .settings import BANKS, CHECKBOXES, FIELDS, HOME_SCREENS, PRINT_MODES, THEMES, S
from .db import get_session, init_db
from .models import Category, DiningTable, Item, Order, OrderLine, User

@asynccontextmanager
async def lifespan(_app):
    init_db()
    auth.ensure_admin()
    S.reload()
    n = audit.purge_old()
    log.info("Cafe POS khởi động — dữ liệu: %s, chế độ in: %s%s", config.DATA_DIR, S.PRINT_MODE,
             f", đã dọn {n} dòng nhật ký cũ" if n else "")
    task = asyncio.create_task(backup.scheduler())
    yield
    task.cancel()
    log.info("Cafe POS dừng")


logsetup.setup()
log = logging.getLogger("cafe")
access_log = logging.getLogger("access")
_QUIET = ("/static/", "/img/", "/events", "/health", "/manifest")

app = FastAPI(title="Cafe POS", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=config.BASE_DIR / "static"), name="static")
app.middleware("http")(auth.auth_middleware)


@app.middleware("http")
async def static_cache_headers(request: Request, call_next):  # noqa: D401
    resp = await call_next(request)
    if request.url.path.startswith("/static/"):
        # có ?v=<mã> -> giữ 1 năm; không có mã -> 5 phút để bản sửa lan nhanh
        resp.headers["Cache-Control"] = ("public, max-age=31536000, immutable" if request.query_params.get("v")
                                         else "public, max-age=300")
    elif "text/html" in resp.headers.get("content-type", ""):
        resp.headers["Cache-Control"] = "no-store"  # trang HTML luôn lấy mới (để thấy mã phiên bản mới)
    return resp
@app.middleware("http")
async def request_log(request: Request, call_next):
    """Mã request + thời gian xử lý + người dùng; lỗi không lường trước -> trang lỗi có mã để tra log."""
    rid = secrets.token_hex(3)
    token = logsetup.request_id.set(rid)
    t0 = time.perf_counter()
    path = request.url.path
    try:
        resp = await call_next(request)
    except Exception:
        log.exception("Lỗi xử lý %s %s", request.method, path)
        resp = HTMLResponse(status_code=500, content=f"""<!doctype html><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><link rel=stylesheet href=/static/app.css?v={config.ASSET_V}>
<div class="sheet login"><h1>Có lỗi xảy ra</h1><p class=hint>Thao tác chưa thực hiện được. Thử lại; nếu vẫn lỗi,
báo quản trị mã lỗi <b>{rid}</b> (xem trong Nhật ký → Log hệ thống).</p><a class="btn pay" href="/">Về trang chính</a></div>""")
    ms = (time.perf_counter() - t0) * 1000
    if not path.startswith(_QUIET):
        u = getattr(request.state, "user", None)
        lvl = logging.WARNING if resp.status_code >= 500 or ms > 3000 else logging.INFO
        if request.method == "GET" and path in ("/bar/list",) and resp.status_code < 400:
            lvl = logging.DEBUG
        access_log.log(lvl, "%s %s %d %.0fms user=%s ip=%s", request.method, path, resp.status_code, ms,
                       u.username if u else "-", auth.client_ip(request))
    resp.headers["X-Request-Id"] = rid
    logsetup.request_id.reset(token)
    return resp


from fastapi.exceptions import RequestValidationError  # noqa: E402


@app.exception_handler(RequestValidationError)
async def friendly_validation_error(request: Request, exc: RequestValidationError):
    """Form thiếu/sai dữ liệu: báo bằng tiếng Việt thay vì trả JSON kỹ thuật."""
    fields = ", ".join(str(e.get("loc", ["", "?"])[-1]) for e in exc.errors())
    log.warning("Dữ liệu gửi lên không hợp lệ %s %s: %s", request.method, request.url.path, exc.errors())
    msg = f"Thiếu hoặc sai thông tin ({fields}). Kiểm tra lại rồi thử lại."
    if request.headers.get("HX-Request") == "true":
        return HTMLResponse(f'<div class="toast err">{msg}</div>', headers={"HX-Retarget": "#modal", "HX-Reswap": "innerHTML"})
    return HTMLResponse(status_code=400, content=f"""<!doctype html><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><link rel=stylesheet href=/static/app.css?v={config.ASSET_V}>
<div class="sheet login"><h1>Chưa lưu được</h1><p class=hint>{msg}</p>
<a class="btn pay" href="javascript:history.back()">Quay lại</a></div>""")


templates = Jinja2Templates(directory=config.BASE_DIR / "templates")
templates.env.filters["vnd"] = lambda n: f"{int(n or 0):,}".replace(",", ".")
templates.env.globals["cfg"] = S  # cài đặt quán (DB) + fallback config
templates.env.globals["THEMES"] = THEMES
templates.env.filters["k"] = lambda n: (f"{int(n) // 1000}k" if int(n or 0) % 1000 == 0 else f"{int(n or 0):,}đ".replace(",", "."))


def _short_money(n) -> str:
    """32.492.000 -> '32,5 tr' · 850.000 -> '850k' (số gọn cho thẻ trên điện thoại)."""
    n = int(n or 0)
    if n >= 1_000_000:
        v = f"{n / 1_000_000:.1f}".rstrip("0").rstrip(".").replace(".", ",")
        return f"{v}\u00a0tr"
    return f"{n // 1000}k" if n >= 1000 else f"{n}đ"


templates.env.filters["tr"] = _short_money
templates.env.filters["mins"] = lambda dt: int((datetime.now() - dt).total_seconds() // 60) if dt else 0


# ---------------------------------------------------------------- helpers
def render(request: Request, name: str, **ctx) -> HTMLResponse:
    me = getattr(request.state, "user", None)
    ctx.setdefault("me", me)
    ctx.setdefault("perms", me.perm_set if me else set())
    ctx.setdefault("must_pin", auth.needs_pin_change(me))
    return templates.TemplateResponse(request, name, ctx)


def me(request: Request) -> User:
    return request.state.user


def _tables(s: Session) -> list[DiningTable]:
    """Bàn đang dùng (bỏ bàn đã xoá), theo thứ tự hiển thị."""
    return s.exec(select(DiningTable).where(DiningTable.deleted == False)  # noqa: E712
                  .order_by(DiningTable.sort, DiningTable.id)).all()


def get_open_order(s: Session, table_id: int, create: bool = False, by: User | None = None) -> Order | None:
    o = s.exec(select(Order).where(Order.table_id == table_id, Order.status == "open")).first()
    if o is None and create:
        o = Order(table_id=table_id, created_by=by.id if by else None, created_by_name=by.name if by else "")
        s.add(o)
        s.commit()
        s.refresh(o)
    return o


def subtotal(o: Order | None) -> int:
    return sum(l.amount for l in o.lines) if o else 0


PAY_METHODS = ("cash", "transfer")


def discount_cap(request: Request, sub_total: int) -> int:
    """Mức giảm tối đa (đ) người đang đăng nhập được áp. Quản trị: tới hết tạm tính; còn lại: theo % trong Cài đặt."""
    if "nhan_vien" in me(request).perm_set:
        return sub_total
    return sub_total * S.MAX_DISCOUNT_PCT // 100


def _from_quay(request: Request) -> bool:
    """Thao tác gửi từ màn hình Quầy một người (htmx gửi kèm URL trang hiện tại)."""
    return "/quay" in (request.headers.get("HX-Current-URL") or "")


def _home(request: Request) -> str:
    return "/quay" if _from_quay(request) else "/"


def order_panel(request: Request, s: Session, table_id: int) -> HTMLResponse:
    if _from_quay(request):
        return quay_live(request, s, table_id)
    table = s.get(DiningTable, table_id)
    o = get_open_order(s, table_id)
    tables = _tables(s)
    return render(request, "partials/order_panel.html", table=table, order=o,
                  subtotal=subtotal(o), tables=tables)


# ---------------------------------------------------------------- sơ đồ bàn
@app.get("/", response_class=HTMLResponse)
def tables_page(request: Request, area: str = "", map: int = 0, s: Session = Depends(get_session)):
    if S.HOME_SCREEN == "quay" and not map and "thanh_toan" in me(request).perm_set:
        return RedirectResponse("/quay", status_code=303)
    tables = _tables(s)
    opens = {o.table_id: o for o in s.exec(select(Order).where(Order.status == "open")).all()}
    now = datetime.now()
    info = {}
    for tid, o in opens.items():
        if not o.lines:
            continue
        info[tid] = {
            "total": subtotal(o),
            "mins": int((now - o.created_at).total_seconds() // 60),
            "qty": sum(l.qty for l in o.lines),
            "pending": sum(1 for l in o.lines if l.bar_status == "new"),
            "brewing": sum(1 for l in o.lines if l.bar_status == "sent"),
        }
    start = datetime.combine(date.today(), datetime.min.time())
    paid_today = s.exec(select(Order).where(Order.status == "paid", Order.paid_at >= start)).all()
    stats = {
        "revenue": sum(o.total for o in paid_today),
        "bills": len(paid_today),
        "busy": len(info),
        "tables": len(tables),
        "brewing": sum(v["brewing"] for v in info.values()),
    }
    areas: dict[str, list] = {}
    for t in tables:
        areas.setdefault(t.area, []).append(t)
    return render(request, "tables.html", areas=areas, info=info, stats=stats, area=area)


# ---------------------------------------------------------------- quầy một người
def _busy_info(s: Session) -> dict[int, dict]:
    now = datetime.now()
    info = {}
    for o in s.exec(select(Order).where(Order.status == "open")).all():
        if o.lines:
            info[o.table_id] = {"total": subtotal(o), "mins": int((now - o.created_at).total_seconds() // 60),
                                "pending": sum(1 for l in o.lines if l.bar_status == "new")}
    return info


def quay_live(request: Request, s: Session, table_id: int | None) -> HTMLResponse:
    """Phần thay đổi của màn hình Quầy: sơ đồ bàn (bên trái) + hoá đơn bàn đang chọn (bên phải)."""
    tables = _tables(s)
    table = s.get(DiningTable, table_id) if table_id else None
    table = table or (tables[0] if tables else None)
    o = get_open_order(s, table.id) if table else None
    areas: dict[str, list] = {}
    for t_ in tables:
        areas.setdefault(t_.area, []).append(t_)
    return render(request, "partials/quay_live.html", table=table, order=o, subtotal=subtotal(o),
                  tables=tables, areas=areas, info=_busy_info(s))


def _search_key(name: str) -> str:
    """Chuỗi tìm kiếm: tên không dấu + các kiểu viết tắt quen tay ở quầy.
    'Cà phê sữa đá' -> 'ca phe sua da' + 'cpsd' 'cfsd' 'csd' (chữ cuối cùng là các viết tắt, cách nhau bởi '|')."""
    plain = printing.unidecode(name).lower()
    words = plain.replace("/", " ").replace("-", " ").split()
    ini = "".join(w[0] for w in words)
    alts = {ini}
    j = " ".join(words)
    for short in ("cf", "c"):
        if "ca phe" in j:
            alts.add("".join(w[0] for w in j.replace("ca phe", "cafe").split()).replace("c", short, 1))
    return f"{plain} {'|'.join(sorted(alts))}"


@app.get("/quay", response_class=HTMLResponse)
def quay_page(request: Request, t: int = 0, s: Session = Depends(get_session)):
    cats = s.exec(select(Category).order_by(Category.sort, Category.id)).all()
    items = s.exec(select(Item).where(Item.active == True).order_by(Item.category_id, Item.sort, Item.name)).all()  # noqa: E712
    if not t:  # mặc định: bàn có khách vào sớm nhất, không có thì bàn đầu tiên
        first = s.exec(select(Order).where(Order.status == "open").order_by(Order.created_at)).first()
        t = first.table_id if first and first.lines else 0
    live = quay_live(request, s, t or None)
    return render(request, "quay.html", cats=cats, items=items, keys={i.id: _search_key(i.name) for i in items},
                  live=live.body.decode())


@app.get("/quay/live", response_class=HTMLResponse)
def quay_live_get(request: Request, t: int, s: Session = Depends(get_session)):
    return quay_live(request, s, t)


# ---------------------------------------------------------------- order tại bàn
@app.get("/t/{table_id}", response_class=HTMLResponse)
def order_page(table_id: int, request: Request, s: Session = Depends(get_session)):
    table = s.get(DiningTable, table_id)
    if not table:
        raise HTTPException(404)
    cats = s.exec(select(Category).order_by(Category.sort, Category.id)).all()
    items = s.exec(select(Item).where(Item.active == True).order_by(Item.category_id, Item.sort, Item.name)).all()  # noqa: E712
    o = get_open_order(s, table_id)
    tables = _tables(s)
    cat_idx = {c.id: i % 6 for i, c in enumerate(cats)}
    return render(request, "order.html", table=table, cats=cats, items=items, cat_idx=cat_idx,
                  any_img=any(it.image for it in items),
                  order=o, subtotal=subtotal(o), tables=tables)


@app.post("/t/{table_id}/add/{item_id}", response_class=HTMLResponse)
def add_item(table_id: int, item_id: int, request: Request, s: Session = Depends(get_session)):
    item = s.get(Item, item_id)
    if not item:
        raise HTTPException(404)
    o = get_open_order(s, table_id, create=True, by=me(request))
    # gộp vào dòng chưa gửi cùng món & không ghi chú
    line = next((l for l in o.lines if l.item_id == item_id and l.bar_status == "new" and not l.note), None)
    if line:
        line.qty += 1
    else:
        s.add(OrderLine(order_id=o.id, item_id=item.id, item_name=item.name, unit_price=item.price))
    s.commit()
    return order_panel(request, s, table_id)


@app.post("/line/{line_id}/{action}", response_class=HTMLResponse)
def line_action(line_id: int, action: str, request: Request,
                note: str = Form(""), s: Session = Depends(get_session)):
    line = s.get(OrderLine, line_id)
    if not line:
        raise HTTPException(404)
    table_id = line.order.table_id
    sent = line.bar_status != "new"
    if action in ("dec", "del") and sent and "huy" not in me(request).perm_set:
        return HTMLResponse('<div class="toast err">Món đã gửi pha chế. Cần quyền “Huỷ & xoá món đã gửi” để bớt.</div>',
                            headers={"HX-Retarget": "#modal", "HX-Reswap": "innerHTML"})
    if action in ("dec", "del") and sent:
        n = 1 if action == "dec" else line.qty
        tname = s.get(DiningTable, table_id).name
        audit.record(request, "line_cancel", f"Bàn {tname} · HĐ #{line.order_id}",
                     f"{'Bớt' if action == 'dec' else 'Xoá'} {n} × {line.item_name}"
                     f"{' (đã pha xong)' if line.bar_status == 'done' else ''}", line.unit_price * n)
    if action == "inc":
        line.qty += 1
    elif action == "dec":
        line.qty -= 1
        if line.qty <= 0:
            s.delete(line)
    elif action == "del":
        s.delete(line)
    elif action == "note":
        line.note = note.strip()
    s.commit()
    if action in ("dec", "del"):
        events.publish("bar")
    return order_panel(request, s, table_id)


@app.post("/t/{table_id}/send", response_class=HTMLResponse)
def send_to_bar(table_id: int, request: Request, s: Session = Depends(get_session)):
    o = get_open_order(s, table_id)
    if o:
        new = [l for l in o.lines if l.bar_status == "new"]
        if new:
            for l in new:
                l.bar_status = "sent"
            s.commit()
            tname = s.get(DiningTable, table_id).name
            printing.print_bar_ticket(tname, new, me(request).name)
            audit.record(request, "order_send", f"Bàn {tname} · HĐ #{o.id}",
                         ", ".join(f"{l.qty} × {l.item_name}" for l in new), sum(l.amount for l in new))
            events.publish("bar")
    return order_panel(request, s, table_id)


@app.post("/t/{table_id}/move", response_class=HTMLResponse)
def move_table(table_id: int, request: Request, to: int = Form(...), s: Session = Depends(get_session)):
    """Chuyển bàn; nếu bàn đích đang có khách thì gộp hoá đơn."""
    src = get_open_order(s, table_id)
    dst_table = s.get(DiningTable, to)
    if not dst_table or dst_table.deleted:
        return _toast("Bàn chuyển tới không còn dùng.")
    if src and to != table_id:
        dst = get_open_order(s, to)
        a, b = s.get(DiningTable, table_id).name, s.get(DiningTable, to).name
        if dst:
            for l in list(src.lines):
                l.order_id = dst.id
            src.status = "cancelled"
            src.note = f"gộp vào HĐ #{dst.id}"
            detail = f"Gộp HĐ #{src.id} vào HĐ #{dst.id}"
        else:
            src.table_id = to
            detail = f"HĐ #{src.id}"
        s.commit()
        audit.record(request, "order_move", f"Bàn {a} → Bàn {b}", detail)
        events.publish("bar")
    return Response(headers={"HX-Redirect": f"/quay?t={to}" if _from_quay(request) else f"/t/{to}"})


@app.post("/t/{table_id}/cancel")
def cancel_order(table_id: int, request: Request, s: Session = Depends(get_session)):
    o = get_open_order(s, table_id)
    if o:
        items = ", ".join(f"{l.qty} × {l.item_name}" for l in o.lines) or "(chưa có món)"
        amount = subtotal(o)
        o.status = "cancelled"
        o.note = f"huỷ bởi {me(request).name}"
        s.commit()
        audit.record(request, "order_cancel", f"Bàn {s.get(DiningTable, table_id).name} · HĐ #{o.id}", items, amount)
        events.publish("bar")
    return Response(headers={"HX-Redirect": _home(request)})


# ---------------------------------------------------------------- thanh toán
@app.get("/t/{table_id}/pay", response_class=HTMLResponse)
def pay_dialog(table_id: int, request: Request, discount: int = 0, s: Session = Depends(get_session)):
    o = get_open_order(s, table_id)
    if not o or not o.lines:
        return HTMLResponse("")
    cap = discount_cap(request, subtotal(o))
    discount = min(max(discount, 0), cap)
    total = max(subtotal(o) - discount, 0)
    qr = None
    if S.BANK_ID and S.BANK_ACC:
        tname = s.get(DiningTable, table_id).name
        payload = receipt.vietqr_payload(S.BANK_ID, S.BANK_ACC, total, f"HD{o.id} ban {tname}")
        if payload:   # tạo QR ngay trên máy chủ: mất Internet vẫn hiện
            import segno
            qr = segno.make(payload, error="m").svg_data_uri(scale=6, border=2, dark="#000")
        else:         # mã ngân hàng lạ, không ra được BIN: dùng dịch vụ vietqr.io (cần Internet)
            qr = (f"https://img.vietqr.io/image/{S.BANK_ID}-{S.BANK_ACC}-compact2.png"
                  f"?amount={total}&addInfo={quote(f'HD{o.id} ban {tname}')}&accountName={quote(S.BANK_ACC_NAME)}")
    return render(request, "partials/pay_dialog.html", order=o, table=s.get(DiningTable, table_id),
                  subtotal=subtotal(o), discount=discount, total=total, qr=qr, discount_cap=cap)


@app.post("/t/{table_id}/prebill", response_class=HTMLResponse)
def prebill(table_id: int, request: Request, s: Session = Depends(get_session)):
    """In phiếu tạm tính (máy in LAN) — có mã QR chuyển khoản đúng số tiền."""
    o = get_open_order(s, table_id)
    if not o or not o.lines:
        return _toast_here("Bàn chưa có món.")
    tname = s.get(DiningTable, table_id).name
    if not printing.lan_enabled():
        return _toast_here("Chưa cài máy in LAN.")
    printing.print_bill(o, tname, "prebill")
    audit.record(request, "prebill", f"Bàn {tname} · HĐ #{o.id}", "", subtotal(o))
    return _toast_here("Đã gửi phiếu tạm tính tới máy in.", err=False)


@app.post("/t/{table_id}/pay")
def pay(table_id: int, request: Request, method: str = Form("cash"), discount: int = Form(0),
        print_bill: bool = Form(False), s: Session = Depends(get_session)):
    o = get_open_order(s, table_id)
    if method not in PAY_METHODS:
        return _toast("Hình thức thanh toán không hợp lệ.")
    if o and o.lines:
        cap = discount_cap(request, subtotal(o))
        if discount < 0 or discount > cap:
            audit.record(request, "discount_denied", f"Bàn {s.get(DiningTable, table_id).name} · HĐ #{o.id}",
                         f"xin giảm {receipt.vnd(discount)}đ, tối đa được {receipt.vnd(cap)}đ", discount)
            return _toast(f"Giảm tối đa {receipt.vnd(cap)}đ ({S.MAX_DISCOUNT_PCT}% tạm tính). Nhờ quản lý nếu cần giảm nhiều hơn.")
        o.discount = discount
        o.total = max(subtotal(o) - o.discount, 0)
        o.payment_method = method
        o.status = "paid"
        o.paid_at = datetime.now()
        o.paid_by, o.paid_by_name = me(request).id, me(request).name
        for l in o.lines:
            if l.bar_status != "done":
                l.bar_status = "done"
        s.commit()
        s.refresh(o)
        tname = s.get(DiningTable, table_id).name
        how = "Tiền mặt" if method == "cash" else "Chuyển khoản"
        audit.record(request, "order_discount" if o.discount else "order_pay", f"Bàn {tname} · HĐ #{o.id}",
                     how + (f", giảm {receipt.vnd(o.discount)}đ trên {receipt.vnd(subtotal(o))}đ" if o.discount else ""),
                     o.total)
        events.publish("bar")
        if print_bill:
            if S.PRINT_MODE == "browser":
                return Response(headers={"HX-Redirect": f"/print/order/{o.id}?kind=bill&back={_home(request)}"})
            printing.print_bill(o, tname, "bill")
        elif method == "cash" and S.CASH_DRAWER == "1" and printing.lan_enabled():
            printing.submit(receipt.Doc(), "mở két", drawer=True)
    return Response(headers={"HX-Redirect": _home(request)})


# ---------------------------------------------------------------- in ấn
def _order_and_table(s: Session, order_id: int) -> tuple[Order, str]:
    o = s.get(Order, order_id)
    if not o:
        raise HTTPException(404)
    t = s.get(DiningTable, o.table_id) if o.table_id else None
    return o, (t.name if t else "?")


def _png(img) -> Response:
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return Response(buf.getvalue(), media_type="image/png", headers={"Cache-Control": "no-store"})


@app.get("/print/order/{order_id}.png")
def print_order_png(order_id: int, kind: str = "bill", s: Session = Depends(get_session)):
    o, tname = _order_and_table(s, order_id)
    kind = kind if kind in ("bill", "prebill", "reprint") else "bill"
    return _png(receipt.render_image(receipt.build_order_doc(S, o, tname, kind), printing.paper()))


@app.get("/print/order/{order_id}", response_class=HTMLResponse)
def print_order_page(order_id: int, request: Request, kind: str = "bill", back: str = "",
                     s: Session = Depends(get_session)):
    """In qua trình duyệt (máy POS cầm tay / máy in USB): trang chỉ có ảnh bill, tự mở hộp thoại In."""
    o, tname = _order_and_table(s, order_id)
    kind = kind if kind in ("bill", "prebill", "reprint") else "bill"
    if kind == "reprint":
        audit.record(request, "bill_reprint", f"HĐ #{o.id} · Bàn {tname}", "in qua trình duyệt", o.total)
    elif kind == "prebill":
        audit.record(request, "prebill", f"Bàn {tname} · HĐ #{o.id}", "in qua trình duyệt", subtotal(o))
    back = back if back.startswith("/") and not back.startswith("//") else ""
    return render(request, "print_page.html", src=f"/print/order/{o.id}.png?kind={kind}&t={int(time.time())}",
                  back=back, title=f"HĐ #{o.id}", paper=printing.paper())


@app.post("/print/order/{order_id}/reprint", response_class=HTMLResponse)
def reprint(order_id: int, request: Request, s: Session = Depends(get_session)):
    o, tname = _order_and_table(s, order_id)
    if o.status != "paid":
        return _toast("Chỉ in lại được hoá đơn đã thanh toán.")
    if not printing.lan_enabled():
        return _toast("Chưa cài máy in LAN.")
    printing.print_bill(o, tname, "reprint")
    audit.record(request, "bill_reprint", f"HĐ #{o.id} · Bàn {tname}", "máy in LAN", o.total)
    return _toast(f"Đã gửi lệnh in lại HĐ #{o.id}.", err=False)


@app.get("/print/test", response_class=HTMLResponse)
def print_test_page(request: Request):
    return render(request, "print_page.html", src=f"/settings/print-preview.png?kind=test&t={int(time.time())}",
                  back="", title="In thử", paper=printing.paper())


# ---------------------------------------------------------------- quầy pha chế
@app.get("/bar", response_class=HTMLResponse)
def bar_page(request: Request):
    return render(request, "bar.html")


@app.get("/bar/list", response_class=HTMLResponse)
def bar_list(request: Request, s: Session = Depends(get_session)):
    rows = s.exec(
        select(OrderLine, Order, DiningTable)
        .join(Order, OrderLine.order_id == Order.id)
        .join(DiningTable, Order.table_id == DiningTable.id)
        .where(Order.status == "open", OrderLine.bar_status == "sent")
        .order_by(OrderLine.created_at)
    ).all()
    groups: dict[int, dict] = {}
    for line, order, table in rows:
        g = groups.setdefault(order.id, {"table": table.name, "since": line.created_at, "lines": []})
        g["lines"].append(line)
    return render(request, "partials/bar_list.html", groups=groups.values(), now=datetime.now())


@app.post("/bar/line/{line_id}/done", response_class=HTMLResponse)
def bar_done(line_id: int, request: Request, s: Session = Depends(get_session)):
    line = s.get(OrderLine, line_id)
    if line:
        line.bar_status = "done"
        s.commit()
        events.publish("bar")
    return bar_list(request, s)


@app.get("/events")
async def sse(request: Request):
    q = events.subscribe()

    async def gen():
        try:
            yield "retry: 3000\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=20)
                    yield f"event: {ev}\ndata: 1\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"  # giữ kết nối qua proxy
        finally:
            events.unsubscribe(q)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------------------------------------------------------------- quản trị
@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "", u: int | None = None, err: str = "", msg: str = "",
               s: Session = Depends(get_session)):
    guest = getattr(request.state, "guest", False)
    # Qua Internet: KHÔNG lộ danh sách nhân viên (kể cả dò bằng ?u=1,2,3…) -> phải gõ tên đăng nhập
    users = [] if guest else s.exec(select(User).where(User.active == True).order_by(User.name)).all()  # noqa: E712
    picked = None if guest else (s.get(User, u) if u else None)
    menu_url = (S.PUBLIC_MENU_URL + "/thuc-don") if S.PUBLIC_MENU_URL else "/thuc-don"
    return render(request, "login.html", users=users, picked=picked, next=next, err=err, msg=msg[:200],
                  menu_url=menu_url, guest=guest)


@app.post("/login")
def login(request: Request, pin: str = Form(""), password: str = Form(""), uid: int | None = Form(None),
          username: str = Form(""), next: str = Form(""), s: Session = Depends(get_session)):
    guest = getattr(request.state, "guest", False)
    ip = auth.client_ip(request)
    nxt = f"next={quote(next)}&" if next else ""

    if guest:
        # Từ Internet: tên đăng nhập + MẬT KHẨU (không chấp nhận PIN)
        def fail(msg="Sai tên đăng nhập hoặc mật khẩu."):
            return RedirectResponse(f"/login?{nxt}err=" + quote(msg), status_code=303)

        wait = auth.ip_locked_for(ip)
        if wait:
            return fail(f"Thử sai quá nhiều lần. Thử lại sau {wait // 60 + 1} phút.")
        uname = username.strip().lower()
        user = s.exec(select(User).where(User.username == uname)).first() if uname else None
        if not user or not user.active or not user.pw_hash:
            auth.burn_time(password)  # tên sai / chưa được cấp đăng nhập từ xa: trả lời như sai mật khẩu
            auth.note_ip_fail(ip)
            audit.record(request, "login_fail", f"tên “{uname[:40]}”", "từ xa — tên không tồn tại hoặc chưa cấp mật khẩu",
                         user_name=user.name if user else "?")
            return fail()
        wait = auth.locked_for(user.id)
        if wait:
            audit.record(request, "login_locked", f"tài khoản {user.username}", "từ xa", user=user)
            return fail(f"Tài khoản tạm khoá do sai nhiều lần. Thử lại sau {wait // 60 + 1} phút.")
        if not auth.check_pin(password, user.pw_hash):
            auth.note_fail(user.id)
            auth.note_ip_fail(ip)
            audit.record(request, "login_fail", f"tài khoản {user.username}", "từ xa — sai mật khẩu", user=user)
            return fail()
    else:
        # Trong quán: chạm tên + PIN
        user = s.get(User, uid) if uid else None
        back = f"/login?u={uid}&{nxt}"
        if not user or not user.active:
            return RedirectResponse("/login", status_code=303)
        wait = auth.locked_for(user.id)
        if wait:
            audit.record(request, "login_locked", f"tài khoản {user.username}", "trong quán — PIN", user=user)
            return RedirectResponse(back + "err=" + quote(f"Sai PIN quá nhiều lần. Thử lại sau {wait // 60 + 1} phút."), status_code=303)
        if not auth.check_pin(pin, user.pin_hash):
            auth.note_fail(user.id)
            audit.record(request, "login_fail", f"tài khoản {user.username}", "trong quán — sai PIN", user=user)
            return RedirectResponse(back + "err=" + quote("Sai mã PIN."), status_code=303)

    auth.clear_fails(user.id)
    audit.record(request, "login", f"tài khoản {user.username}", "từ xa (mật khẩu)" if guest else "trong quán (PIN)",
                 user=user)
    # chỉ cho quay về đường dẫn nội bộ mà người này có quyền
    dest = auth.home_of(user)
    if auth.needs_pin_change(user):
        resp = RedirectResponse("/me?must=1", status_code=303)
        auth.set_login(resp, user, secure=auth.is_https(request))
        return resp
    if not S.SETUP_DONE and "nhan_vien" in user.perm_set:
        resp = RedirectResponse("/settings?first=1", status_code=303)
        auth.set_login(resp, user, secure=auth.is_https(request))
        return resp
    if next.startswith("/") and not next.startswith("//"):
        _, perm = auth.required_perm(next)
        if perm is None or perm in user.perm_set:
            dest = next
    resp = RedirectResponse(dest, status_code=303)
    auth.set_login(resp, user, secure=auth.is_https(request))
    return resp


@app.get("/logout")
def logout(request: Request):
    info = auth.read_cookie(request.cookies.get(auth.COOKIE))
    if info:
        from .db import engine
        with Session(engine) as s:
            u = s.get(User, info[0])
        if u:
            audit.record(request, "logout", f"tài khoản {u.username}", user=u)
    resp = RedirectResponse("/login", status_code=303)
    resp.delete_cookie(auth.COOKIE)
    return resp


@app.get("/me", response_class=HTMLResponse)
def my_page(request: Request):
    return render(request, "me.html", PERMS=auth.PERMS)


@app.post("/me/password")
def change_my_password(request: Request, pin: str = Form(...), new: str = Form(...), new2: str = Form(...),
                       s: Session = Depends(get_session)):
    u = s.get(User, me(request).id)
    if not u.pw_hash:
        return render(request, "me.html", PERMS=auth.PERMS, err="Tài khoản chưa được cấp đăng nhập từ xa. Báo chủ quán.")
    if not auth.check_pin(pin, u.pin_hash):
        return render(request, "me.html", PERMS=auth.PERMS, err="PIN hiện tại không đúng.")
    if new != new2:
        return render(request, "me.html", PERMS=auth.PERMS, err="Hai lần nhập mật khẩu mới không giống nhau.")
    prob = auth.password_problem(new)
    if prob:
        return render(request, "me.html", PERMS=auth.PERMS, err=prob)
    u.pw_hash = auth.hash_password(new)
    s.commit()
    audit.record(request, "pw_change", f"tài khoản {u.username}", "tự đổi")
    resp = RedirectResponse("/me?ok=pw", status_code=303)
    auth.set_login(resp, u, secure=auth.is_https(request))
    return resp


@app.post("/me/pin")
def change_my_pin(request: Request, old: str = Form(...), new: str = Form(...), s: Session = Depends(get_session)):
    u = s.get(User, me(request).id)
    if not auth.check_pin(old, u.pin_hash):
        return render(request, "me.html", PERMS=auth.PERMS, err="PIN hiện tại không đúng.")
    if not auth.valid_pin(new):
        return render(request, "me.html", PERMS=auth.PERMS, err="PIN mới phải là 4–8 chữ số.")
    if "nhan_vien" in u.perm_set and not config.ALLOW_WEAK_PIN and auth.is_weak_pin(new):
        return render(request, "me.html", PERMS=auth.PERMS,
                      err="PIN quản trị quá dễ đoán (1234, 0000, 1111, các số giống nhau…). Chọn PIN khác.")
    u.pin_hash = auth.hash_pin(new)
    s.commit()
    audit.record(request, "pin_change", f"tài khoản {u.username}", "tự đổi")
    auth._weak_cache.clear()
    first = not S.SETUP_DONE and "nhan_vien" in u.perm_set   # lần đầu: đổi PIN xong vào thẳng Cài đặt quán
    resp = RedirectResponse("/settings?first=1" if first else "/me?ok=1", status_code=303)
    auth.set_login(resp, u, secure=auth.is_https(request))  # PIN đổi -> phiên cũ ở máy khác tự hết hiệu lực
    return resp


# ---------- Hướng dẫn từng bước (tour) ----------
TOURS = ("quay", "order", "pay")   # khớp data-tour trong quay.html, order.html, partials/pay_dialog.html


@app.post("/me/tour/{key}")
def tour_seen(key: str, request: Request, s: Session = Depends(get_session)):
    """Đánh dấu nhân viên đã xem (hoặc bỏ qua) một hướng dẫn: lần sau không tự hiện nữa."""
    if key not in TOURS:
        return Response(status_code=404)
    u = s.get(User, me(request).id)
    seen = {k for k in u.tours.split(",") if k}
    if key not in seen:
        u.tours = ",".join(sorted(seen | {key}))
        s.commit()
    return Response(status_code=204)


@app.post("/me/tours/reset")
def tours_reset(request: Request, s: Session = Depends(get_session)):
    """Xem lại tất cả hướng dẫn từ đầu (nút ở trang Tài khoản)."""
    u = s.get(User, me(request).id)
    u.tours = ""
    s.commit()
    return RedirectResponse("/me?ok=tour", status_code=303)


@app.get("/menu", response_class=HTMLResponse)
def menu_page(request: Request, s: Session = Depends(get_session)):
    cats = s.exec(select(Category).order_by(Category.sort, Category.id)).all()
    items = s.exec(select(Item).where(Item.deleted == False).order_by(Item.category_id, Item.sort, Item.name)).all()  # noqa: E712
    tables = _tables(s)
    counts = {c.id: sum(1 for it in items if it.category_id == c.id) for c in cats}
    return render(request, "menu.html", cats=cats, items=items, tables=tables, counts=counts)


@app.post("/menu/category")
def add_category(request: Request, name: str = Form(...), s: Session = Depends(get_session)):
    s.add(Category(name=name.strip()))
    s.commit()
    audit.record(request, "category_create", name.strip())
    return RedirectResponse("/menu", status_code=303)


def _parse_money(v) -> int | None:
    """'25000', '25.000', '25,000đ', '25k' -> 25000. Rỗng/sai -> None."""
    s_ = str(v or "").strip().lower().replace("đ", "").replace(" ", "")
    mult = 1000 if s_.endswith("k") else 1
    digits = "".join(ch for ch in s_.rstrip("k") if ch.isdigit())
    return int(digits) * mult if digits else None


def _toast_here(msg: str, err: bool = True) -> HTMLResponse:
    """Thông báo chèn thêm, không thay hộp thoại đang mở."""
    return HTMLResponse(f'<div class="toast {"err" if err else ""}">{msg}</div>')


def _toast(msg: str, err: bool = True) -> HTMLResponse:
    return HTMLResponse(f'<div class="toast {"err" if err else ""}">{msg}</div>',
                        headers={"HX-Retarget": "#modal", "HX-Reswap": "innerHTML"})


def _menu_row(request: Request, s: Session, it: Item, saved: bool = False) -> HTMLResponse:
    cats = s.exec(select(Category).order_by(Category.sort, Category.id)).all()
    return render(request, "partials/menu_row.html", it=it, cats=cats, saved=saved)


@app.post("/menu/item")
async def add_item_menu(request: Request, name: str = Form(""), price: str = Form(""), category_id: str = Form(""),
                        description: str = Form(""), image: UploadFile | None = File(None),
                        s: Session = Depends(get_session)):
    name, price = name.strip(), _parse_money(price)
    if not name or price is None:
        return RedirectResponse("/menu?err=" + quote("Cần nhập tên món và giá (VD 25000)."), status_code=303)
    cat_id = int(category_id) if category_id.isdigit() and s.get(Category, int(category_id)) else None
    if cat_id is None:  # quán mới chưa tạo nhóm món -> tự tạo nhóm "Khác" thay vì báo lỗi
        cat = s.exec(select(Category).order_by(Category.sort, Category.id)).first()
        if not cat:
            cat = Category(name="Khác")
            s.add(cat)
            s.commit()
            s.refresh(cat)
        cat_id = cat.id
    it = Item(name=name, price=price, category_id=cat_id, description=description.strip())
    s.add(it)
    s.commit()
    audit.record(request, "item_create", it.name, f"giá {receipt.vnd(price)}đ", price)
    if image and image.filename:
        try:
            it.image = images.save_item_image(it.id, await image.read())
            s.commit()
        except images.ImageError:
            pass  # món vẫn được tạo; ảnh thêm lại sau trong danh sách
    return RedirectResponse("/menu", status_code=303)


@app.post("/menu/item/{item_id}", response_class=HTMLResponse)
def update_item(item_id: int, request: Request, name: str = Form(...), price: str = Form(...),
                category_id: int = Form(...), active: bool = Form(False), description: str = Form(""),
                s: Session = Depends(get_session)):
    it = s.get(Item, item_id)
    if not it:
        raise HTTPException(404)
    price = _parse_money(price)
    if price is None or not name.strip():
        return _toast("Cần nhập tên món và giá hợp lệ (VD 25000).")
    changes = []
    if it.name != name.strip():
        changes.append(f"tên “{it.name}” → “{name.strip()}”")
    if it.price != price:
        changes.append(f"giá {receipt.vnd(it.price)}đ → {receipt.vnd(price)}đ")
    if it.active != active:
        changes.append("mở bán lại" if active else "ngừng bán")
    if it.category_id != category_id:
        changes.append("đổi nhóm")
    if it.description != description.strip():
        changes.append("sửa mô tả")
    price_changed = it.price != price
    it.name, it.price, it.category_id, it.active = name.strip(), price, category_id, active
    it.description = description.strip()
    s.commit()
    if changes:
        audit.record(request, "item_price" if price_changed else "item_update", it.name, "; ".join(changes),
                     price if price_changed else 0)
    return _menu_row(request, s, it, saved=True)


@app.post("/menu/item/{item_id}/image", response_class=HTMLResponse)
async def upload_item_image(item_id: int, request: Request, image: UploadFile = File(...),
                            s: Session = Depends(get_session)):
    it = s.get(Item, item_id)
    if not it:
        raise HTTPException(404)
    try:
        it.image = images.save_item_image(it.id, await image.read(), old=it.image)
    except images.ImageError as e:
        return _toast(str(e))
    s.commit()
    return _menu_row(request, s, it)


@app.post("/menu/item/{item_id}/image/delete", response_class=HTMLResponse)
def delete_item_image(item_id: int, request: Request, s: Session = Depends(get_session)):
    it = s.get(Item, item_id)
    images.delete_image(it.image)
    it.image = ""
    s.commit()
    return _menu_row(request, s, it)


@app.get("/img/{name}")
def item_image(name: str, w: int = 0):
    path = config.IMG_DIR / name
    if not (images.NAME_RX.match(name) or images.LOGO_RX.match(name) or images.BG_RX.match(name)) or not path.exists():
        raise HTTPException(404)
    if w:   # ảnh thu nhỏ cho danh sách (màn Quầy): vài KB thay vì ~100 KB
        path = images.thumb_path(name, w)
        if path is None:
            raise HTTPException(404)
    # tên file đổi mỗi lần tải ảnh mới -> cho trình duyệt giữ lâu
    return FileResponse(path, media_type="image/png" if name.endswith(".png") else "image/jpeg", headers={"Cache-Control": "public, max-age=31536000, immutable"})


# ---------------------------------------------------------------- thực đơn cho khách
def _menu_sections(s: Session):
    cats = s.exec(select(Category).order_by(Category.sort, Category.id)).all()
    items = s.exec(select(Item).where(Item.active == True).order_by(Item.sort, Item.name)).all()  # noqa: E712
    by_cat: dict[int | None, list] = {}
    for it in items:
        by_cat.setdefault(it.category_id, []).append(it)
    sections = [(c, by_cat.get(c.id, [])) for c in cats if by_cat.get(c.id)]
    if by_cat.get(None):
        sections.append((None, by_cat[None]))
    return sections


@app.get("/thuc-don", response_class=HTMLResponse)
def public_menu(request: Request, s: Session = Depends(get_session)):
    return render(request, "public_menu.html", sections=_menu_sections(s))


@app.get("/menu/qr", response_class=HTMLResponse)
def menu_qr(request: Request, n: int = 4):
    import segno
    url = S.PUBLIC_MENU_URL or str(request.base_url).rstrip("/")
    url += "/thuc-don"
    svg = segno.make(url, error="m").svg_inline(scale=8, border=2, dark="#17332B")
    return render(request, "menu_qr.html", url=url, svg=svg, n=max(1, min(n, 8)),
                  from_request=not S.PUBLIC_MENU_URL)


@app.post("/menu/table")
def add_table(request: Request, name: str = Form(...), area: str = Form("Trong nhà"), s: Session = Depends(get_session)):
    s.add(DiningTable(name=name.strip(), area=area.strip() or "Trong nhà"))
    s.commit()
    audit.record(request, "table_create", f"Bàn {name.strip()}", area.strip())
    return RedirectResponse("/menu", status_code=303)


def _menu_back(ok: str = "", err: str = "") -> RedirectResponse:
    q = ("?ok=" + quote(ok)) if ok else ("?err=" + quote(err)) if err else ""
    return RedirectResponse("/menu" + q + "#ds-ban-nhom", status_code=303)


def _sort_val(v: str, default: int) -> int:
    v = (v or "").strip()
    return int(v) if v.lstrip("-").isdigit() else default


@app.post("/menu/category/{cat_id}")
def edit_category(cat_id: int, request: Request, name: str = Form(""), sort: str = Form(""),
                  s: Session = Depends(get_session)):
    c = s.get(Category, cat_id)
    if not c:
        raise HTTPException(404)
    name = name.strip()
    if not name:
        return _menu_back(err="Tên nhóm không được để trống.")
    old = c.name
    c.name, c.sort = name, _sort_val(sort, c.sort)
    s.commit()
    audit.record(request, "category_update", name, f"tên cũ: {old}" if old != name else f"thứ tự {c.sort}")
    return _menu_back(ok=f"Đã lưu nhóm {name}.")


@app.post("/menu/category/{cat_id}/delete")
def delete_category(cat_id: int, request: Request, s: Session = Depends(get_session)):
    c = s.get(Category, cat_id)
    if not c:
        raise HTTPException(404)
    live = s.exec(select(Item).where(Item.category_id == cat_id, Item.deleted == False)).all()  # noqa: E712
    if live:
        return _menu_back(err=f"Nhóm {c.name} còn {len(live)} món. Chuyển các món sang nhóm khác (hoặc xoá món) rồi mới xoá nhóm.")
    for it in s.exec(select(Item).where(Item.category_id == cat_id)).all():   # món đã xoá: bỏ liên kết nhóm
        it.category_id = None
    name = c.name
    s.delete(c)
    s.commit()
    audit.record(request, "category_delete", name)
    return _menu_back(ok=f"Đã xoá nhóm {name}.")


@app.post("/menu/table/{table_id}")
def edit_table(table_id: int, request: Request, name: str = Form(""), area: str = Form(""), sort: str = Form(""),
               s: Session = Depends(get_session)):
    t = s.get(DiningTable, table_id)
    if not t or t.deleted:
        raise HTTPException(404)
    name, area = name.strip(), area.strip() or t.area
    if not name:
        return _menu_back(err="Tên bàn không được để trống.")
    before = f"{t.name} · {t.area}"
    t.name, t.area, t.sort = name, area, _sort_val(sort, t.sort)
    s.commit()
    audit.record(request, "table_update", f"Bàn {name}", f"trước: {before}; khu {area}; thứ tự {t.sort}")
    events.publish("bar")
    return _menu_back(ok=f"Đã lưu bàn {name}.")


@app.post("/menu/table/{table_id}/delete")
def delete_table(table_id: int, request: Request, s: Session = Depends(get_session)):
    t = s.get(DiningTable, table_id)
    if not t or t.deleted:
        raise HTTPException(404)
    if get_open_order(s, table_id):
        return _menu_back(err=f"Bàn {t.name} đang có khách. Thanh toán hoặc chuyển bàn trước rồi mới xoá.")
    used = s.exec(select(Order.id).where(Order.table_id == table_id)).first() is not None
    name = t.name
    if used:      # còn hoá đơn cũ: ẩn bàn, giữ tên cho báo cáo
        t.deleted = True
    else:
        s.delete(t)
    s.commit()
    audit.record(request, "table_delete", f"Bàn {name}", "ẩn (còn hoá đơn cũ)" if used else "xoá hẳn")
    events.publish("bar")
    return _menu_back(ok=f"Đã xoá bàn {name}.")


@app.post("/menu/item/{item_id}/delete")
def delete_item(item_id: int, request: Request, s: Session = Depends(get_session)):
    it = s.get(Item, item_id)
    if not it or it.deleted:
        raise HTTPException(404)
    in_open = s.exec(select(OrderLine.id).join(Order).where(OrderLine.item_id == item_id, Order.status == "open")).first()
    if in_open is not None:
        return _toast(f"{it.name} đang có trong hoá đơn chưa thanh toán. Thu tiền xong rồi mới xoá.")
    used = s.exec(select(OrderLine.id).where(OrderLine.item_id == item_id)).first() is not None
    name, img = it.name, it.image
    if used:      # đã bán: ẩn hẳn, hoá đơn/báo cáo cũ vẫn giữ tên và giá đã chụp
        it.deleted, it.active = True, False
    else:
        s.delete(it)
    s.commit()
    if img:
        images.delete_image(img)
        if used:
            it.image = ""
            s.commit()
    audit.record(request, "item_delete", name, "ẩn (đã có trong hoá đơn)" if used else "xoá hẳn")
    return HTMLResponse("")   # HTMX: xoá dòng khỏi danh sách


@app.get("/report", response_class=HTMLResponse)
def report(request: Request, d: date | None = None, p: str = "day", s: Session = Depends(get_session)):
    d = d or date.today()
    r = reports.build_report(s, p, d)
    nxt = r.end if r.p != "day" else d + timedelta(days=1)
    prev = reports.period_range(r.p, r.start - timedelta(days=1))[0]
    top = r.items[:15]
    return render(request, "report.html", r=r, p=r.p, periods=reports.PERIODS, d=d,
                  orders=list(reversed(r.paid))[:30], top=top, top_max=(top[0][1] if top else 1),
                  bmax=max((v for _, v, _n in r.bars), default=0) or 1, prev=prev, next=nxt)


@app.get("/report/export")
def report_export(request: Request, d: date | None = None, p: str = "day", s: Session = Depends(get_session)):
    r = reports.build_report(s, p, d or date.today())
    data = reports.to_excel(s, r, exported_by=me(request).name)
    fname = reports.excel_filename(r)
    audit.record(request, "report_export", fname, f"{r.n_orders} hoá đơn", r.total)
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename=\"{fname}\""})


# ---------------------------------------------------------------- nhân viên & phân quyền
def _users_ctx(s: Session, **extra):
    users = s.exec(select(User).order_by(User.active.desc(), User.name)).all()
    return dict(users=users, PERMS=auth.PERMS, PERM_SHORT=auth.PERM_SHORT, ROLES=auth.ROLES, **extra)


def _active_admins(s: Session, exclude: int | None = None) -> int:
    return sum(1 for u in s.exec(select(User).where(User.active == True)).all()  # noqa: E712
               if "nhan_vien" in u.perm_set and u.id != exclude)


@app.post("/users/{uid}/delete")
def user_delete(uid: int, request: Request, s: Session = Depends(get_session)):
    u = s.get(User, uid)
    if not u:
        return RedirectResponse("/users", status_code=303)
    if u.id == me(request).id:
        return render(request, "users.html", **_users_ctx(s, editing=u, err="Không tự xoá tài khoản đang đăng nhập."))
    if u.active:
        return render(request, "users.html", **_users_ctx(s, editing=u,
                      err="Khoá nhân viên trước (bỏ chọn “Đang làm việc”, bấm Lưu) rồi mới xoá hẳn được."))
    if "nhan_vien" in u.perm_set and _active_admins(s, exclude=uid) == 0:
        return render(request, "users.html", **_users_ctx(s, editing=u, err="Phải còn ít nhất 1 tài khoản Quản trị."))
    name, username = u.name, u.username
    s.delete(u)
    s.commit()
    auth.clear_fails(uid)
    audit.record(request, "user_delete", f"{name} ({username})", "xoá hẳn; hoá đơn và nhật ký cũ giữ nguyên tên")
    return RedirectResponse("/users?msg=" + quote(f"Đã xoá {name}."), status_code=303)


@app.get("/users", response_class=HTMLResponse)
def users_page(request: Request, edit: int | None = None, msg: str = "", s: Session = Depends(get_session)):
    return render(request, "users.html", **_users_ctx(s, editing=s.get(User, edit) if edit else None, msg=msg))


@app.post("/users")
async def user_save(request: Request, s: Session = Depends(get_session)):
    f = await request.form()
    uid = int(f.get("id") or 0)
    name = (f.get("name") or "").strip()
    username = (f.get("username") or "").strip().lower()
    pin = (f.get("pin") or "").strip()
    role = f.get("role") or "custom"
    perms = [p for p in auth.PERMS if f.get(f"perm_{p}")]
    active = bool(f.get("active"))
    password = f.get("password") or ""
    no_remote = bool(f.get("no_remote"))

    def fail(msg):
        return render(request, "users.html", **_users_ctx(s, editing=s.get(User, uid) if uid else None,
                                                         err=msg, form=dict(f)))

    if not name or not username or not username.replace("_", "").replace(".", "").isalnum():
        return fail("Cần nhập Tên và Tên đăng nhập (chỉ chữ, số, dấu chấm, gạch dưới).")
    dup = s.exec(select(User).where(User.username == username, User.id != uid)).first()
    if dup:
        return fail(f"Tên đăng nhập “{username}” đã có người dùng.")
    if pin and not auth.valid_pin(pin):
        return fail("PIN phải là 4–8 chữ số.")
    if not uid and not pin:
        return fail("Nhân viên mới cần có PIN.")
    if not perms:
        return fail("Chọn ít nhất 1 quyền.")
    if password and not no_remote:
        prob = auth.password_problem(password)
        if prob:
            return fail(prob)
    # không cho tự khoá mình / làm mất người quản trị cuối cùng
    if uid and ("nhan_vien" not in perms or not active) and _active_admins(s, exclude=uid) == 0:
        return fail("Phải còn ít nhất 1 tài khoản đang hoạt động có quyền “Quản trị (nhân viên & cài đặt)”.")

    u = s.get(User, uid) if uid else User(name=name, username=username, pin_hash="")
    u.name, u.username, u.role, u.perms, u.active = name, username, role, ",".join(perms), active
    if pin:
        u.pin_hash = auth.hash_pin(pin)
        auth.clear_fails(u.id or 0)
    if no_remote:
        u.pw_hash = ""
    elif password:
        u.pw_hash = auth.hash_password(password)
    notes = ["tạo mới" if not uid else "sửa"]
    notes.append("quyền: " + ", ".join(auth.PERM_SHORT[p] for p in perms))
    if pin:
        notes.append("đặt PIN mới")
    if no_remote:
        notes.append("thu hồi đăng nhập từ xa")
    elif password:
        notes.append("cấp mật khẩu từ xa")
    if not active:
        notes.append("ngừng hoạt động")
    s.add(u)
    s.commit()
    audit.record(request, "user_save", f"{name} ({username})", "; ".join(notes))
    resp = RedirectResponse("/users?msg=" + quote(f"Đã lưu {name}."), status_code=303)
    if uid == me(request).id and (pin or password or no_remote):
        auth.set_login(resp, u, secure=auth.is_https(request))  # tự đổi PIN của mình thì không bị đăng xuất
    return resp


# ---------------------------------------------------------------- cài đặt quán
@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, first: int = 0, msg: str = "", err: str = ""):
    return render(request, "settings.html", FIELDS=FIELDS, BANKS=BANKS, PRINT_MODES=PRINT_MODES,
                  HOME_SCREENS=HOME_SCREENS, THEMES=THEMES, first=first,
                  msg=msg, err=err, printer_status=printing.STATUS, preview_v=secrets.token_hex(3))


@app.post("/settings")
async def settings_save(request: Request, s: Session = Depends(get_session)):
    f = await request.form()
    values = {k: str(f.get(k, "")) for k in FIELDS if k not in ("LOGO", "BG_IMAGE", "SETUP_DONE") and k in f}
    if "PRINT_MODE" in f:  # form có phần máy in -> checkbox không tick = tắt
        for k in CHECKBOXES:
            values[k] = "1" if f.get(k) else ""
    if values.get("HOME_SCREEN") not in (None, *HOME_SCREENS):
        values["HOME_SCREEN"] = "tables"
    if values.get("PRINT_MODE") not in (None, *PRINT_MODES):
        values["PRINT_MODE"] = "off"
    if not values.get("SHOP_NAME", "").strip():
        return RedirectResponse("/settings?err=" + quote("Cần nhập Tên quán."), status_code=303)
    url = values.get("PUBLIC_MENU_URL", "").strip().rstrip("/")
    if url and not url.startswith(("http://", "https://")):
        url = "https://" + url
    values["PUBLIC_MENU_URL"] = url
    if "MAX_DISCOUNT_PCT" in values:
        d = "".join(ch for ch in values["MAX_DISCOUNT_PCT"] if ch.isdigit())
        values["MAX_DISCOUNT_PCT"] = str(min(int(d), 100)) if d else "20"
    values["BANK_ACC_NAME"] = values.get("BANK_ACC_NAME", "").upper()
    if values.get("BANK_ID") == "_other":
        values["BANK_ID"] = str(f.get("BANK_ID_OTHER", "")).strip()
    logo = f.get("logo")
    if logo is not None and getattr(logo, "filename", ""):
        try:
            values["LOGO"] = images.save_logo(await logo.read(), old=S.LOGO)
        except images.ImageError as e:
            return RedirectResponse("/settings?err=" + quote(str(e)), status_code=303)
    if "THEME" in values and values["THEME"] not in THEMES:
        values["THEME"] = "xanh"
    bg = f.get("bg_image")
    if bg is not None and getattr(bg, "filename", ""):
        try:
            values["BG_IMAGE"] = images.save_background(await bg.read(), old=S.BG_IMAGE)
        except images.ImageError as e:
            return RedirectResponse("/settings?err=" + quote(str(e)), status_code=303)
    first = not S.SETUP_DONE
    values["SETUP_DONE"] = "1"
    changed = [FIELDS[k][0] or k for k, v in values.items()
               if k != "SETUP_DONE" and (v or "").strip() != str(getattr(S, k))]
    S.save(s, values)
    printing.STATUS.update(err="", err_at=None)  # đổi cài đặt -> bỏ thông báo lỗi in cũ
    if first or changed:
        audit.record(request, "settings_save", "Cài đặt quán",
                     ("Lần đầu. " if first else "") + ("Đổi: " + ", ".join(changed) if changed else ""))
    if first:  # lần đầu: đi tiếp sang Thực đơn để nhập món
        return RedirectResponse("/menu?welcome=1", status_code=303)
    return RedirectResponse("/settings?msg=" + quote("Đã lưu cài đặt."), status_code=303)


@app.post("/settings/logo/delete")
def settings_logo_delete(s: Session = Depends(get_session)):
    images.delete_image(S.LOGO)
    S.save(s, {"LOGO": ""})
    return RedirectResponse("/settings?msg=" + quote("Đã xoá logo."), status_code=303)


@app.post("/settings/bg/delete")
def settings_bg_delete(request: Request, s: Session = Depends(get_session)):
    images.delete_image(S.BG_IMAGE)
    S.save(s, {"BG_IMAGE": ""})
    audit.record(request, "settings_save", "Cài đặt quán", "Xoá ảnh nền")
    return RedirectResponse("/settings?msg=" + quote("Đã xoá ảnh nền.") + "#giao-dien", status_code=303)


@app.post("/settings/test-print")
def settings_test_print(request: Request):
    if S.PRINT_MODE != "lan":
        return _toast("Đang không dùng máy in LAN. Chọn “Máy in mạng LAN”, bấm Lưu rồi in thử.")
    if not S.PRINTER_HOST:
        return _toast("Chưa nhập IP máy in. Nhập rồi bấm Lưu trước khi in thử.")
    ok, err = printing.print_now(receipt.build_test_doc(S, printing.paper()), "in thử")
    return _toast(f"Đã in thử tới {S.PRINTER_HOST}." if ok
                  else f"Không in được tới {S.PRINTER_HOST}:{S.PRINTER_PORT} — {err}. Kiểm tra máy in đã bật, "
                       "cùng mạng, đúng IP.", err=not ok)


class _Demo:
    """Hoá đơn mẫu để xem trước bill trong trang Cài đặt."""
    def __init__(self):
        now = datetime.now().replace(second=0, microsecond=0)
        L = type("L", (), {})
        self.lines = []
        for name, qty, price, note in (("Cà phê sữa đá", 2, 25000, ""), ("Bạc xỉu", 1, 29000, "ít ngọt"),
                                       ("Trà đào cam sả", 1, 39000, ""), ("Sinh tố bơ sữa dừa", 1, 45000, "")):
            ln = L()
            ln.item_name, ln.qty, ln.unit_price, ln.note, ln.amount = name, qty, price, note, qty * price
            self.lines.append(ln)
        self.id, self.discount = 1024, 10000
        self.created_at, self.paid_at = now - timedelta(minutes=47), now
        self.total = sum(l.amount for l in self.lines) - self.discount
        self.payment_method = "cash"
        self.created_by_name, self.paid_by_name = "Lan", "Hùng"


@app.get("/settings/print-preview.png")
def print_preview(kind: str = "bill"):
    demo = _Demo()
    if kind == "bar":
        doc = receipt.build_bar_doc("5", demo.lines[:3], "Lan")
    elif kind == "test":
        doc = receipt.build_test_doc(S, printing.paper())
    else:
        doc = receipt.build_order_doc(S, demo, "5", "prebill" if kind == "prebill" else "bill")
    return _png(receipt.render_image(doc, printing.paper()))


# ---------------------------------------------------------------- app trên điện thoại (PWA) + tổng quan
@app.get("/manifest.webmanifest")
def pwa_manifest():
    return Response(json.dumps(pwa.manifest(S), ensure_ascii=False), media_type="application/manifest+json",
                    headers={"Cache-Control": "no-cache"})


@app.get("/pwa/{kind}-{size}.png")
def pwa_icon(kind: str, size: int):
    if kind not in ("icon", "maskable"):
        raise HTTPException(404)
    return Response(pwa.icon_png(S.LOGO or "", size, kind == "maskable"), media_type="image/png",
                    headers={"Cache-Control": "public, max-age=86400"})


@app.get("/sw.js")
def pwa_sw():
    return Response(pwa.sw_js(), media_type="text/javascript; charset=utf-8",
                    headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


@app.get("/offline", response_class=HTMLResponse)
def pwa_offline():
    return HTMLResponse(f"""<!doctype html><html lang="vi"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Mất kết nối</title>
<link rel="stylesheet" href="/static/app.css?v={config.ASSET_V}">
<div class="sheet login"><h1>Mất kết nối tới quán</h1>
<p class="hint">Điện thoại chưa kết nối được máy chủ của quán. Kiểm tra Wi-Fi hoặc 4G rồi thử lại.
Dữ liệu bán hàng vẫn an toàn trên máy chủ.</p>
<button class="btn pay" onclick="location.reload()">Thử lại</button></div></html>""")


@app.get("/home")
def pwa_home(request: Request):
    """Điểm mở app từ màn hình chính: chủ quán vào Tổng quan, nhân viên vào màn hình của mình."""
    u = me(request)
    return RedirectResponse("/tong-quan" if "doanh_thu" in u.perm_set else auth.home_of(u), status_code=303)


@app.get("/tong-quan", response_class=HTMLResponse)
def overview_page(request: Request, s: Session = Depends(get_session)):
    ov = dashboard.build(s)
    tpl = "partials/overview_body.html" if request.headers.get("HX-Request") == "true" and \
        request.headers.get("HX-Target") == "ov-body" else "overview.html"
    return render(request, tpl, ov=ov, r=ov.today)


# ---------------------------------------------------------------- sao lưu / khôi phục
def _bk_redirect(msg: str = "", err: str = "", extra: str = "") -> RedirectResponse:
    q = "&".join(x for x in (f"msg={quote(msg)}" if msg else "", f"err={quote(err)}" if err else "", extra) if x)
    return RedirectResponse("/backup" + (f"?{q}" if q else ""), status_code=303)


@app.get("/backup", response_class=HTMLResponse)
def backup_page(request: Request, msg: str = "", err: str = "", new: str = ""):
    items = backup.list_backups()
    usage = shutil.disk_usage(config.DATA_DIR)
    autos = [b for b in items if b.kind == "auto"]
    last = (S.REMOTE_LAST or "").split("|", 2)
    remote_last = {"ok": last[0] == "ok", "at": last[1], "msg": last[2]} if len(last) == 3 else None
    return render(request, "backup.html", items=items, msg=msg, err=err, new=new, last_auto=autos[0] if autos else None,
                  remote_last=remote_last, cloud=cloud_backup.view(), cloud_folder=cloud_backup.default_folder(S.SHOP_NAME),
                  free_gb=usage.free / 1e9, total_mb=sum(b.size for b in items) / 1e6)


@app.post("/backup/create")
async def backup_create(request: Request):
    try:
        b = await asyncio.to_thread(backup.create, "manual")
    except Exception as e:  # noqa: BLE001
        log.exception("Tạo bản sao lưu lỗi")
        return _bk_redirect(err=f"Không tạo được bản sao lưu: {e}")
    audit.record(request, "backup_create", b.name, f"bấm tay, {b.size / 1e6:.1f} MB")
    cloud_backup.kick()
    err = await asyncio.to_thread(remote_backup.after_backup, S, b, request)
    if S.REMOTE_BACKUP == "1" and S.REMOTE_PATH:
        if err:
            return _bk_redirect(f"Đã tạo bản sao lưu {b.name} trên máy.", err=f"Chưa gửi được sang thư mục mạng: {err}",
                                extra=f"new={b.name}")
        return _bk_redirect(f"Đã tạo bản sao lưu {b.name} và gửi sang thư mục mạng.", extra=f"new={b.name}")
    return _bk_redirect(f"Đã tạo bản sao lưu {b.name}. Nên tải về giữ ở máy khác.", extra=f"new={b.name}")


@app.get("/backup/download/{name}")
def backup_download(name: str, request: Request):
    try:
        p = backup.get(name)
    except backup.BackupError:
        raise HTTPException(404)
    audit.record(request, "backup_download", name, f"{p.stat().st_size / 1e6:.1f} MB")
    return FileResponse(p, media_type="application/zip", filename=name)


@app.post("/backup/delete/{name}")
def backup_delete(name: str, request: Request):
    try:
        backup.delete(name)
    except backup.BackupError as e:
        return _bk_redirect(err=str(e))
    audit.record(request, "backup_delete", name)
    return _bk_redirect(f"Đã xoá {name}.")


@app.post("/backup/upload")
async def backup_upload(request: Request, file: UploadFile = File(...)):
    if not (file.filename or "").lower().endswith(".zip"):
        return _bk_redirect(err="Chọn file .zip là bản sao lưu của Cafe POS.")
    try:
        p = await asyncio.to_thread(backup.save_upload, file.file)
    except backup.BackupError as e:
        return _bk_redirect(err=str(e))
    audit.record(request, "backup_upload", p.name, f"từ file {file.filename[:80]}")
    return RedirectResponse(f"/backup/restore/{p.name}", status_code=303)


@app.get("/backup/restore/{name}", response_class=HTMLResponse)
def backup_restore_page(name: str, request: Request, err: str = ""):
    try:
        p = backup.get(name)
        meta = backup.validate(p)
    except backup.BackupError as e:
        return _bk_redirect(err=str(e))
    return render(request, "backup_restore.html", b=backup.info(p), meta=meta, err=err)


@app.post("/backup/restore/{name}")
async def backup_restore(name: str, request: Request, confirm: str = Form(""), pin: str = Form("")):
    u = me(request)
    back = f"/backup/restore/{name}?err="
    if confirm.strip().upper() != "KHOI PHUC":
        return RedirectResponse(back + quote("Gõ đúng KHOI PHUC để xác nhận."), status_code=303)
    if not auth.check_pin(pin, u.pin_hash):
        audit.record(request, "login_fail", f"tài khoản {u.username}", "sai PIN khi xác nhận khôi phục")
        return RedirectResponse(back + quote("Sai mã PIN của bạn."), status_code=303)
    try:
        p = backup.get(name)
        safety = await asyncio.to_thread(backup.restore, p)
    except backup.BackupError as e:
        return RedirectResponse(back + quote(str(e)), status_code=303)
    except Exception as e:  # noqa: BLE001
        log.exception("Khôi phục lỗi")
        return RedirectResponse(back + quote(f"Khôi phục lỗi: {e}. Dữ liệu cũ vẫn còn trong bản sao lưu trước khôi phục."),
                                status_code=303)
    # ghi vào CSDL vừa khôi phục, để nhật ký sau khôi phục có dấu vết
    audit.record(request, "backup_restore", name, f"bản an toàn của dữ liệu trước đó: {safety.name}",
                 user_name=u.name)
    events.publish("bar")
    resp = RedirectResponse("/login?msg=" + quote("Đã khôi phục dữ liệu. Mọi người đăng nhập lại."), status_code=303)
    resp.delete_cookie(auth.COOKIE)
    return resp


@app.post("/backup/remote/settings")
def backup_remote_settings(request: Request, s: Session = Depends(get_session), REMOTE_BACKUP: str = Form(""),
                           REMOTE_PATH: str = Form(""), REMOTE_USER: str = Form(""), REMOTE_PASS: str = Form(""),
                           REMOTE_KEEP: str = Form("60"), clear_pass: str = Form("")):
    path = REMOTE_PATH.strip()
    if path:
        try:
            remote_backup.parse(path)
        except remote_backup.RemoteError as e:
            return _bk_redirect(err=str(e))
    elif REMOTE_BACKUP:
        return _bk_redirect(err="Nhập đường dẫn thư mục mạng trước khi bật.")
    keep = max(3, min(int(REMOTE_KEEP) if REMOTE_KEEP.isdigit() else 60, 999))
    vals = {"REMOTE_BACKUP": "1" if REMOTE_BACKUP else "", "REMOTE_PATH": path, "REMOTE_USER": REMOTE_USER.strip(),
            "REMOTE_KEEP": str(keep)}
    if clear_pass:
        vals["REMOTE_PASS"] = ""
    elif REMOTE_PASS:  # để trống = giữ mật khẩu đã lưu
        vals["REMOTE_PASS"] = REMOTE_PASS
    S.save(s, vals)
    audit.record(request, "backup_remote_settings", path or "(trống)",
                 f"{'bật' if REMOTE_BACKUP else 'tắt'}, tài khoản {REMOTE_USER.strip() or '(không)'}, giữ {keep} bản"
                 + (", đổi mật khẩu" if REMOTE_PASS else ""))
    return _bk_redirect("Đã lưu thư mục mạng. Bấm Kiểm tra kết nối để thử.")


@app.post("/backup/remote/test")
async def backup_remote_test(request: Request):
    try:
        msg = await asyncio.to_thread(remote_backup.test, S)
    except remote_backup.RemoteError as e:
        return _bk_redirect(err=str(e))
    return _bk_redirect(msg)


@app.post("/backup/remote/push/{name}")
async def backup_remote_push(name: str, request: Request):
    try:
        info = backup.info(backup.get(name))
        msg = await asyncio.to_thread(remote_backup.push, S, info)
    except (backup.BackupError, remote_backup.RemoteError) as e:
        return _bk_redirect(err=str(e))
    audit.record(request, "backup_remote", name, msg)
    return _bk_redirect(msg)


@app.get("/backup/remote/list", response_class=HTMLResponse)
async def backup_remote_list(request: Request):
    try:
        rows = await asyncio.to_thread(remote_backup.list_remote, S)
        err = ""
    except remote_backup.RemoteError as e:
        rows, err = [], str(e)
    local = {b.name for b in backup.list_backups()}
    return render(request, "partials/remote_list.html", rows=rows, err=err, local=local)


@app.post("/backup/remote/fetch/{name}")
async def backup_remote_fetch(name: str, request: Request):
    try:
        p = await asyncio.to_thread(remote_backup.fetch, S, name)
    except remote_backup.RemoteError as e:
        return _bk_redirect(err=str(e))
    audit.record(request, "backup_remote_fetch", name, "lấy về máy để khôi phục")
    return RedirectResponse(f"/backup/restore/{p.name}", status_code=303)


# ---- sao lưu lên Nextcloud / Google Drive
def _cloud_on(request: Request, target: str) -> RedirectResponse:
    """Vừa kết nối xong: tạo một bản mới và gửi lên. Thư mục đã có bản cũ thì nhắc, tránh hai quán dùng chung."""
    name = cloud_backup.NAMES[target]
    folder = cloud_backup.load()[target].get("folder", "")
    audit.record(request, "backup_cloud_settings", name, f"kết nối, thư mục {folder}")
    try:
        have = len(cloud_backup.listing(target))
    except cloud_backup.CloudError as e:
        cloud_backup.update(target, error=str(e), error_at=0)
        return _bk_redirect(err=f"{name}: {e}")
    if have:       # chưa gửi gì vội: có thể là máy mới cần khôi phục, hoặc nhập nhầm thư mục của quán khác
        cloud_backup.update(target, hold=True)
        return _bk_redirect(f"Đã kết nối {name}.", err=f"Thư mục “{folder}” đã có {have} bản sao lưu. Của quán này thì bấm "
                            "“Đúng thư mục, bắt đầu gửi”, hoặc xem và khôi phục. Của quán khác thì ngắt kết nối, đặt tên thư mục khác.")
    backup.create("manual")
    cloud_backup.kick()
    return _bk_redirect(f"Đã kết nối {name}. Đang gửi bản đầu tiên, tải lại trang sau ít phút để xem kết quả.")


@app.post("/backup/cloud/nextcloud")
def backup_nextcloud(request: Request, url: str = Form(""), user: str = Form(""), password: str = Form(""), folder: str = Form("")):
    try:
        cloud_backup.nextcloud_save(url[:300], user[:200], password[:300], folder[:200])
    except cloud_backup.CloudError as e:
        return _bk_redirect(err=str(e))
    return _cloud_on(request, "nextcloud")


@app.post("/backup/cloud/google")
def backup_google(client_id: str = Form(""), client_secret: str = Form(""), folder: str = Form("")):
    old = cloud_backup.load().get("google", {})
    try:
        cloud_backup.google_begin(client_id[:300] or old.get("client_id", ""), client_secret[:300] or old.get("client_secret", ""),
                                  folder[:200])
    except cloud_backup.CloudError as e:
        return _bk_redirect(err=str(e))
    return RedirectResponse("/backup#google", status_code=303)


@app.post("/backup/cloud/google/done")
def backup_google_done(request: Request):
    try:
        if not cloud_backup.google_finish():
            return _bk_redirect(err="Google chưa báo xong. Nhập mã, bấm Cho phép, đợi vài giây rồi thử lại.")
    except cloud_backup.CloudError as e:
        return _bk_redirect(err=str(e))
    return _cloud_on(request, "google")


def _cloud_target(target: str) -> str:
    if target not in cloud_backup.NAMES:
        raise HTTPException(404)
    return target


@app.post("/backup/cloud/{target}/off")
def backup_cloud_off(target: str, request: Request):
    cloud_backup.disconnect(_cloud_target(target))
    audit.record(request, "backup_cloud_settings", cloud_backup.NAMES[target], "ngắt kết nối")
    return _bk_redirect(f"Đã ngắt {cloud_backup.NAMES[target]}. Các bản đã gửi vẫn còn trên đó.")


@app.post("/backup/cloud/{target}/send")
def backup_cloud_send(target: str):
    if not cloud_backup.connected(_cloud_target(target)):
        return _bk_redirect(err="Chưa kết nối dịch vụ này.")
    cloud_backup.update(target, hold=False, error="", error_at=0)
    backup.create("manual")
    cloud_backup.sync()
    if err := cloud_backup.load()[target].get("error"):
        return _bk_redirect(err=f"{cloud_backup.NAMES[target]}: {err}")
    return _bk_redirect(f"Đã gửi bản mới nhất lên {cloud_backup.NAMES[target]}.")


@app.get("/backup/cloud/{target}/list", response_class=HTMLResponse)
def backup_cloud_list(target: str, request: Request):
    rows, err = [], ""
    try:
        rows = cloud_backup.listing(_cloud_target(target))
    except cloud_backup.CloudError as e:
        err = str(e)
    return render(request, "partials/cloud_list.html", rows=rows, err=err, target=target, where=cloud_backup.NAMES[target],
                  local={b.name for b in backup.list_backups()})


@app.post("/backup/cloud/{target}/fetch/{name}")
def backup_cloud_fetch(target: str, name: str, request: Request):
    try:
        p = cloud_backup.fetch(_cloud_target(target), name)
    except cloud_backup.CloudError as e:
        return _bk_redirect(err=str(e))
    audit.record(request, "backup_cloud_fetch", name, f"lấy từ {cloud_backup.NAMES[target]} về máy để khôi phục")
    return RedirectResponse(f"/backup/restore/{p.name}", status_code=303)


@app.post("/backup/settings")
def backup_settings(request: Request, s: Session = Depends(get_session), AUTO_BACKUP: str = Form(""),
                    BACKUP_TIME: str = Form("23:30"), BACKUP_KEEP: str = Form("30")):
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", BACKUP_TIME):
        return _bk_redirect(err="Giờ sao lưu dạng HH:MM, ví dụ 23:30.")
    keep = max(3, min(int(BACKUP_KEEP) if BACKUP_KEEP.isdigit() else 30, 365))
    S.save(s, {"AUTO_BACKUP": "1" if AUTO_BACKUP else "", "BACKUP_TIME": BACKUP_TIME, "BACKUP_KEEP": str(keep)})
    audit.record(request, "backup_settings", "Sao lưu tự động",
                 f"{'bật' if AUTO_BACKUP else 'tắt'}, lúc {BACKUP_TIME}, giữ {keep} bản")
    return _bk_redirect("Đã lưu lịch sao lưu.")


# ---------------------------------------------------------------- nhật ký
def _log_query(s: Session, d1: date, d2: date, user: int | None, g: str, q: str):
    from sqlalchemy import or_
    A = audit.AuditLog
    stmt = select(A).where(A.at >= datetime.combine(d1, datetime.min.time()),
                           A.at < datetime.combine(d2 + timedelta(days=1), datetime.min.time()))
    if user:
        stmt = stmt.where(A.user_id == user)
    if g == "alert":
        stmt = stmt.where(A.action.in_([k for k, v in audit.ACTIONS.items() if v[1] in ("warn", "danger")]))
    elif g and g in audit.GROUPS:
        stmt = stmt.where(A.action.in_([k for k, v in audit.ACTIONS.items() if v[2] == g]))
    elif g in audit.ACTIONS:
        stmt = stmt.where(A.action == g)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(A.target.ilike(like), A.detail.ilike(like), A.user_name.ilike(like)))
    return stmt


@app.get("/logs", response_class=HTMLResponse)
def logs_page(request: Request, d1: date | None = None, d2: date | None = None, user: int | None = None,
              g: str = "", q: str = "", page: int = 1, s: Session = Depends(get_session)):
    today = date.today()
    d2 = d2 or today
    d1 = d1 or d2 - timedelta(days=6)
    if d1 > d2:
        d1, d2 = d2, d1
    stmt = _log_query(s, d1, d2, user, g, q)
    total = s.exec(select(func.count()).select_from(stmt.subquery())).one()
    per = 100
    page = max(1, page)
    rows = s.exec(stmt.order_by(audit.AuditLog.at.desc(), audit.AuditLog.id.desc()).offset((page - 1) * per).limit(per)).all()
    # thẻ tóm tắt việc cần chú ý trong khoảng đã chọn
    base = _log_query(s, d1, d2, user, "", "")
    counts: dict[str, int] = {}
    sub = base.subquery()
    for act, n in s.exec(select(sub.c.action, func.count()).group_by(sub.c.action)).all():
        counts[act] = n
    users = s.exec(select(User).order_by(User.name)).all()
    return render(request, "logs.html", rows=rows, total=total, page=page, pages=max(1, -(-total // per)),
                  d1=d1, d2=d2, user=user, g=g, q=q, users=users, counts=counts,
                  GROUPS=audit.GROUPS, ACTIONS=audit.ACTIONS, tab="audit")


@app.get("/logs/export")
def logs_export(request: Request, d1: date, d2: date, user: int | None = None, g: str = "", q: str = "",
                s: Session = Depends(get_session)):
    from openpyxl import Workbook
    from openpyxl.styles import Font
    rows = s.exec(_log_query(s, d1, d2, user, g, q).order_by(audit.AuditLog.at)).all()
    wb = Workbook()
    ws = wb.active
    ws.title = "Nhật ký"
    ws.append(["Thời gian", "Người thực hiện", "Hành động", "Mức", "Đối tượng", "Chi tiết", "Số tiền", "IP"])
    for c in ws[1]:
        c.font = Font(bold=True)
    lv = {"info": "Thường", "warn": "Chú ý", "danger": "Nghiêm trọng"}
    for r in rows:
        ws.append([r.at, r.user_name, r.label, lv.get(r.level, ""), r.target, r.detail, r.amount or None, r.ip])
    for col, w in zip("ABCDEFGH", (18, 18, 24, 12, 28, 60, 12, 16)):
        ws.column_dimensions[col].width = w
    for c in ws["A"][1:]:
        c.number_format = "dd/mm/yyyy hh:mm:ss"
    for c in ws["G"][1:]:
        c.number_format = "#,##0"
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    buf = io.BytesIO()
    wb.save(buf)
    fname = f"NhatKy_{d1:%Y%m%d}-{d2:%Y%m%d}.xlsx"
    audit.record(request, "report_export", fname, f"nhật ký thao tác, {len(rows)} dòng")
    return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename=\"{fname}\""})


@app.get("/logs/system", response_class=HTMLResponse)
def logs_system(request: Request, n: int = 400, level: str = ""):
    lines = logsetup.tail(max(50, min(n, 3000)))
    if level == "warn":
        lines = [l for l in lines if " WARNING " in l or " ERROR " in l or " CRITICAL " in l or l.startswith(("Traceback", " "))]
    return render(request, "logs.html", tab="system", lines=lines, n=n, level=level,
                  log_file=str(logsetup.LOG_FILE), printer_status=printing.STATUS)


@app.get("/logs/system/download")
def logs_system_download():
    if not logsetup.LOG_FILE.exists():
        raise HTTPException(404)
    return FileResponse(logsetup.LOG_FILE, media_type="text/plain; charset=utf-8",
                        filename=f"cafe-pos-log-{datetime.now():%Y%m%d-%H%M}.log")


@app.get("/health")
def health():
    return {"ok": True}
