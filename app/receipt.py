"""Dựng nội dung hoá đơn / phiếu pha chế MỘT lần, xuất ra 2 dạng:

- render_image(): ảnh đen trắng đúng số chấm của đầu in (58 mm = 384 chấm, 80 mm = 576 chấm),
  chữ tiếng Việt CÓ DẤU bằng font Be Vietnam Pro. In bằng lệnh raster ESC/POS (GS v 0) nên
  chạy trên hầu hết máy in nhiệt, không cần máy in có bảng mã tiếng Việt.
- render_text(): văn bản không dấu theo số ký tự/dòng — cho máy in quá cũ hoặc in nhanh.

Cùng một ảnh dùng cho máy in LAN, cho chế độ in qua trình duyệt (máy POS cầm tay) và xem trước.
"""
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT_DIR = Path(__file__).parent / "fonts"
DOTS = {58: 384, 80: 576}
CHARS = {58: 32, 80: 48}


def vnd(n: int) -> str:
    return f"{int(n or 0):,}".replace(",", ".")


@dataclass
class Op:
    kind: str                 # text | row | item | head | rule | image | qr | feed
    a: str = ""
    b: str = ""
    size: str = "n"           # s | n | b (nhỏ / thường / to) | x (rất to)
    bold: bool = False
    align: str = "left"
    extra: dict = field(default_factory=dict)


class Doc:
    def __init__(self):
        self.ops: list[Op] = []

    def text(self, s: str, align="left", size="n", bold=False):
        if s:
            self.ops.append(Op("text", s, align=align, size=size, bold=bold))
        return self

    def row(self, left: str, right: str, size="n", bold=False):
        self.ops.append(Op("row", left, right, size=size, bold=bold))
        return self

    def head(self, wide: bool):
        self.ops.append(Op("head", extra={"wide": wide}))
        return self

    def item(self, name: str, qty: int, price: int, amount: int, note: str = ""):
        self.ops.append(Op("item", name, note, extra={"qty": qty, "price": price, "amount": amount}))
        return self

    def rule(self, heavy=False):
        self.ops.append(Op("rule", extra={"heavy": heavy}))
        return self

    def image(self, img: Image.Image, frac=0.42):
        self.ops.append(Op("image", extra={"img": img, "frac": frac}))
        return self

    def qr(self, matrix, frac=0.62):
        self.ops.append(Op("qr", extra={"matrix": matrix, "frac": frac}))
        return self

    def feed(self, px=16):
        self.ops.append(Op("feed", extra={"px": px}))
        return self


# ---------------------------------------------------------------- ảnh
@lru_cache(maxsize=32)
def _font(size: int, bold: bool) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT_DIR / ("BeVietnamPro-Bold.ttf" if bold else "BeVietnamPro-Regular.ttf")), size)


def _sizes(dots: int) -> dict[str, int]:
    # cỡ chữ (px) — 1 chấm = 0,125 mm; cỡ "n" 24 chấm ≈ 3 mm, đọc rõ trên giấy nhiệt
    if dots >= 576:
        return {"s": 22, "n": 26, "b": 34, "x": 46}
    return {"s": 19, "n": 22, "b": 28, "x": 38}


def _wrap(text: str, font, width: int) -> list[str]:
    out = []
    for para in text.split("\n"):
        words, line = para.split(" "), ""
        for w in words:
            cand = f"{line} {w}".strip()
            if font.getlength(cand) <= width or not line:
                # từ quá dài (VD số tài khoản) -> cắt cứng theo ký tự
                while font.getlength(cand) > width and len(cand) > 1:
                    cut = len(cand)
                    while cut > 1 and font.getlength(cand[:cut]) > width:
                        cut -= 1
                    out.append(cand[:cut])
                    cand = cand[cut:]
                line = cand
            else:
                out.append(line)
                line = w
        out.append(line)
    return out


def render_image(doc: Doc, paper: int = 58) -> Image.Image:
    W = DOTS.get(paper, 384)
    M = 6  # lề trái/phải (chấm) — đầu in đã có lề cứng
    inner = W - 2 * M
    sz = _sizes(W)
    canvas = Image.new("L", (W, 6000), 255)
    d = ImageDraw.Draw(canvas)
    y = 4

    def line_h(px):
        return int(px * 1.32)

    def put(txt, x, yy, px, bold, anchor="la"):
        d.text((x, yy), txt, font=_font(px, bold), fill=0, anchor=anchor)

    qty_w = int(W * 0.09)
    amt_w = int(W * 0.25)
    price_w = int(W * 0.21)

    for op in doc.ops:
        if y > 5600:
            break
        if op.kind == "text":
            px = sz[op.size]
            f = _font(px, op.bold)
            for ln in _wrap(op.a, f, inner):
                x = {"left": M, "center": W // 2, "right": W - M}[op.align]
                put(ln, x, y, px, op.bold, {"left": "la", "center": "ma", "right": "ra"}[op.align])
                y += line_h(px)
        elif op.kind == "row":
            px = sz[op.size]
            f = _font(px, op.bold)
            rw = f.getlength(op.b)
            lines = _wrap(op.a, f, max(inner - rw - 12, 40))
            put(op.b, W - M, y, px, op.bold, "ra")
            for ln in lines:
                put(ln, M, y, px, op.bold)
                y += line_h(px)
        elif op.kind == "head":
            px = sz["s"]
            wide = W >= 576
            put("Tên món", M, y, px, True)
            put("SL", W - M - amt_w - (price_w if wide else 0) - qty_w // 2, y, px, True, "ma")
            if wide:
                put("Đ.giá", W - M - amt_w - 4, y, px, True, "ra")
            put("T.tiền", W - M, y, px, True, "ra")
            y += line_h(px)
        elif op.kind == "item":
            px = sz["n"]
            e = op.extra
            wide = W >= 576
            name_w = inner - amt_w - qty_w - (price_w if wide else 0) - 6
            f = _font(px, False)
            lines = _wrap(op.a, f, name_w)
            qx = W - M - amt_w - (price_w if wide else 0) - qty_w // 2
            put(str(e["qty"]), qx, y, px, True, "ma")
            if wide:
                put(vnd(e["price"]), W - M - amt_w - 4, y, px, False, "ra")
            put(vnd(e["amount"]), W - M, y, px, False, "ra")
            for ln in lines:
                put(ln, M, y, px, False)
                y += line_h(px)
            if not wide and e["qty"] > 1:  # khổ 58: in đơn giá ở dòng phụ
                put(f"  {vnd(e['price'])} / món", M, y, sz["s"], False)
                y += line_h(sz["s"])
            if op.b:
                for ln in _wrap("• " + op.b, _font(sz["s"], False), name_w):
                    put(ln, M + 8, y, sz["s"], False)
                    y += line_h(sz["s"])
        elif op.kind == "rule":
            y += 6
            if op.extra["heavy"]:
                d.rectangle((M, y, W - M, y + 2), fill=0)
            else:
                for x in range(M, W - M, 10):  # nét đứt kiểu hoá đơn
                    d.rectangle((x, y, min(x + 5, W - M), y + 1), fill=0)
            y += 10
        elif op.kind == "image":
            img: Image.Image = op.extra["img"]
            w = int(W * op.extra["frac"])
            h = max(1, int(img.height * w / img.width))
            if h > w * 1.2:  # logo dọc: giới hạn chiều cao
                h = int(w * 1.2)
                w = max(1, int(img.width * h / img.height))
            im = img.resize((w, h), Image.LANCZOS).convert("1").convert("L")  # Floyd–Steinberg
            canvas.paste(im, ((W - w) // 2, y))
            y += h + 8
        elif op.kind == "qr":
            m = op.extra["matrix"]
            n = len(m)
            mod = max(3, int(W * op.extra["frac"]) // n)
            size = n * mod
            x0 = (W - size) // 2
            for r, rowv in enumerate(m):
                for c, v in enumerate(rowv):
                    if v:
                        d.rectangle((x0 + c * mod, y + r * mod, x0 + (c + 1) * mod - 1, y + (r + 1) * mod - 1), fill=0)
            y += size + 8
        elif op.kind == "feed":
            y += op.extra["px"]

    y += 8
    out = canvas.crop((0, 0, W, y))
    return out.point(lambda v: 0 if v < 150 else 255, mode="1")


# ---------------------------------------------------------------- văn bản không dấu
def render_text(doc: Doc, paper: int = 58) -> str:
    from .printing import unidecode
    w = CHARS.get(paper, 32)
    out: list[str] = []

    def row(l, r):
        sp = w - len(l) - len(r)
        if sp < 1:
            l, sp = l[: max(w - len(r) - 1, 1)], 1
        return l + " " * sp + r

    for op in doc.ops:
        if op.kind == "text":
            t = op.a.upper() if op.size in ("b", "x") else op.a
            for ln in _wrap_chars(t, w):
                out.append(ln.center(w) if op.align == "center" else ln.rjust(w) if op.align == "right" else ln)
        elif op.kind == "row":
            out.append(row(op.a, op.b))
        elif op.kind == "head":
            out.append(row("Ten mon", "SL   T.tien"))
        elif op.kind == "item":
            e = op.extra
            out.append(op.a[:w])
            out.append(row(f"  {e['qty']} x {vnd(e['price'])}", vnd(e["amount"])))
            if op.b:
                out.append(f"   * {op.b}"[:w])
        elif op.kind == "rule":
            out.append(("=" if op.extra["heavy"] else "-") * w)
        elif op.kind == "feed":
            out.append("")
    return unidecode("\n".join(out))


def _wrap_chars(text: str, w: int) -> list[str]:
    words, lines, cur = text.split(), [], ""
    for wd in words:
        if len(cur) + len(wd) + 1 > w and cur:
            lines.append(cur)
            cur = wd
        else:
            cur = f"{cur} {wd}".strip()
    lines.append(cur)
    return lines


# ---------------------------------------------------------------- VietQR (chuẩn EMVCo / Napas 247)
_BANK_CODE_BIN = {
    "VCB": "970436", "ICB": "970415", "CTG": "970415", "BIDV": "970418", "VBA": "970405", "TCB": "970407",
    "MB": "970422", "ACB": "970416", "VPB": "970432", "TPB": "970423", "STB": "970403", "HDB": "970437",
    "VIB": "970441", "SHB": "970443", "OCB": "970448", "MSB": "970426", "VCCB": "970454",
}


def _tlv(tag: str, val: str) -> str:
    return f"{tag}{len(val):02d}{val}"


def _crc16(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
            crc &= 0xFFFF
    return crc


def vietqr_payload(bank_id: str, account: str, amount: int = 0, info: str = "") -> str | None:
    """Chuỗi VietQR tạo tại chỗ (không cần Internet). None nếu không xác định được mã BIN ngân hàng."""
    from .printing import unidecode
    bank_id = (bank_id or "").strip().upper()
    bin_ = bank_id if bank_id.isdigit() and len(bank_id) == 6 else _BANK_CODE_BIN.get(bank_id)
    account = (account or "").strip()
    if not bin_ or not account:
        return None
    acc = _tlv("00", "A000000727") + _tlv("01", _tlv("00", bin_) + _tlv("01", account)) + _tlv("02", "QRIBFTTA")
    p = _tlv("00", "01") + _tlv("01", "12" if amount else "11") + _tlv("38", acc) + _tlv("53", "704")
    if amount:
        p += _tlv("54", str(int(amount)))
    p += _tlv("58", "VN")
    info = "".join(c for c in unidecode(info) if c.isalnum() or c == " ")[:25].strip()
    if info:
        p += _tlv("62", _tlv("08", info))
    p += "6304"
    return p + f"{_crc16(p.encode()):04X}"


def qr_matrix(data: str):
    import segno
    q = segno.make(data, error="m", micro=False)
    return [[bool(v) for v in row] for row in q.matrix_iter(scale=1, border=0)]


# ---------------------------------------------------------------- mẫu nội dung
def build_order_doc(S, order, table_name: str, kind: str = "bill", printed_at: datetime | None = None) -> Doc:
    """kind: bill (hoá đơn đã thu) | prebill (phiếu tạm tính, có QR) | reprint (in lại)."""
    from . import config
    d = Doc()
    if S.LOGO:
        try:
            p = config.IMG_DIR / S.LOGO
            logo = Image.open(p).convert("RGBA")
            bg = Image.new("RGBA", logo.size, (255, 255, 255, 255))
            d.image(Image.alpha_composite(bg, logo).convert("L"), frac=0.36)
        except Exception:  # noqa: BLE001 — logo lỗi không được chặn in
            pass
    d.text(S.SHOP_NAME, "center", "b", True)
    d.text(S.SHOP_ADDRESS, "center", "s")
    if S.SHOP_PHONE:
        d.text(f"ĐT: {S.SHOP_PHONE}", "center", "s")
    d.rule(heavy=True)
    title = {"bill": "HOÁ ĐƠN THANH TOÁN", "prebill": "PHIẾU TẠM TÍNH", "reprint": "HOÁ ĐƠN THANH TOÁN"}[kind]
    d.text(title, "center", "b", True)
    if kind == "reprint":
        d.text("(Bản in lại)", "center", "s")
    d.feed(4)
    d.row(f"Số HĐ: #{order.id}", f"Bàn: {table_name}", bold=True)
    d.row("Giờ vào:", f"{order.created_at:%H:%M %d/%m/%Y}", size="s")
    if order.paid_at and kind != "prebill":
        d.row("Giờ ra:", f"{order.paid_at:%H:%M %d/%m/%Y}", size="s")
    if order.created_by_name:
        d.row("Phục vụ:", order.created_by_name, size="s")
    if order.paid_by_name and kind != "prebill":
        d.row("Thu ngân:", order.paid_by_name, size="s")
    d.rule()
    d.head(wide=True)
    d.rule()
    lines = list(order.lines)
    for ln in lines:
        d.item(ln.item_name, ln.qty, ln.unit_price, ln.amount, ln.note)
    d.rule()
    sub = sum(l.amount for l in lines)
    discount = order.discount if kind != "prebill" else 0
    total = (order.total or max(sub - discount, 0)) if kind != "prebill" else sub
    d.row(f"Tổng số lượng: {sum(l.qty for l in lines)}", "", size="s")
    if discount:
        d.row("Tạm tính", vnd(sub))
        d.row("Giảm giá", "-" + vnd(discount))
    d.row("TỔNG CỘNG", vnd(total) + "đ", size="b", bold=True)
    if order.payment_method and kind != "prebill":
        d.row("Thanh toán", "Tiền mặt" if order.payment_method == "cash" else "Chuyển khoản", size="s")
    if kind == "prebill" or order.payment_method == "transfer":
        payload = vietqr_payload(S.BANK_ID, S.BANK_ACC, total, f"HD{order.id} ban {table_name}")
        if payload and kind == "prebill":
            d.rule()
            d.text("Quét mã để chuyển khoản", "center", "s", True)
            d.qr(qr_matrix(payload), frac=0.6)
            d.text(f"{S.BANK_NAME} · {S.BANK_ACC}", "center", "s")
            d.text(S.BANK_ACC_NAME, "center", "s", True)
    d.rule(heavy=True)
    d.text(S.BILL_FOOTER or "Cảm ơn quý khách, hẹn gặp lại!", "center", "n", True)
    if S.WIFI_NAME:
        d.text(f"Wi-Fi: {S.WIFI_NAME}" + (f" · Mật khẩu: {S.WIFI_PASS}" if S.WIFI_PASS else ""), "center", "s")
    d.text(f"In lúc {(printed_at or datetime.now()):%H:%M:%S %d/%m/%Y}", "center", "s")
    d.feed(24)
    return d


def build_bar_doc(table_name: str, lines, by_name: str = "", printed_at: datetime | None = None) -> Doc:
    d = Doc()
    d.text("PHIẾU PHA CHẾ", "center", "b", True)
    d.text(f"Bàn {table_name}", "center", "x", True)
    d.row(f"{(printed_at or datetime.now()):%H:%M %d/%m}", by_name, size="s")
    d.rule(heavy=True)
    for ln in lines:
        d.text(f"{ln.qty} × {ln.item_name}", "left", "b", True)
        if ln.note:
            d.text(f"   • {ln.note}", "left", "n")
    d.rule()
    d.text(f"Tổng: {sum(l.qty for l in lines)} món", "right", "s")
    d.feed(24)
    return d


def build_test_doc(S, paper: int) -> Doc:
    d = Doc()
    d.text(S.SHOP_NAME, "center", "b", True)
    d.rule(heavy=True)
    d.text("IN THỬ — MÁY IN HOẠT ĐỘNG TỐT", "center", "n", True)
    d.text("Tiếng Việt có dấu: Cà phê sữa đá, Trà đào cam sả, Bạc xỉu, Sinh tố bơ", "left", "n")
    d.row("Khổ giấy", f"{paper} mm")
    d.row("Máy in", f"{S.PRINTER_HOST}:{S.PRINTER_PORT}" if S.PRINTER_HOST else "—")
    d.rule()
    d.text(f"In lúc {datetime.now():%H:%M:%S %d/%m/%Y}", "center", "s")
    d.feed(24)
    return d
