"""Gửi hoá đơn / phiếu pha chế tới máy in nhiệt ESC/POS qua mạng LAN (cổng 9100).

- Kiểu in "image" (mặc định): ảnh raster có dấu tiếng Việt (xem receipt.py).
- Kiểu in "text": văn bản không dấu — cho máy in đời rất cũ không nhận lệnh in ảnh.
- In chạy trong 1 luồng nền riêng, lần lượt từng phiếu: thao tác bán hàng không phải chờ máy in,
  máy in tắt/hết giấy không làm treo màn hình. Thất bại được thử lại 1 lần, rồi ghi nhật ký.
"""
import logging
import threading
import time
import unicodedata
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime


def unidecode(text: str) -> str:
    """Bỏ dấu tiếng Việt cho máy in nhiệt không có font Việt (thay thư viện Unidecode — giấy phép GPL)."""
    text = text.replace("đ", "d").replace("Đ", "D")
    for a, b in (("–", "-"), ("—", "-"), ("“", '"'), ("”", '"'), ("‘", "'"), ("’", "'"), ("…", "..."),
                 ("·", "."), ("×", "x"), ("•", "*"), ("₫", "d")):
        text = text.replace(a, b)
    text = unicodedata.normalize("NFD", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    return unicodedata.normalize("NFC", text).encode("ascii", "replace").decode("ascii")


from . import receipt  # noqa: E402
from .settings import S  # noqa: E402

log = logging.getLogger("printing")

_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="printer")
_lock = threading.Lock()
STATUS: dict = {"ok_at": None, "err_at": None, "err": "", "jobs": 0}


def paper() -> int:
    return 80 if S.PRINTER_WIDTH >= 42 else 58


def lan_enabled() -> bool:
    return S.PRINT_MODE == "lan" and bool(S.PRINTER_HOST)


def _send(doc: receipt.Doc, drawer: bool) -> None:
    from escpos.printer import Network

    p = Network(S.PRINTER_HOST, port=S.PRINTER_PORT, timeout=6)
    try:
        p.hw("INIT")
        if doc.ops:
            if S.PRINT_STYLE == "text":
                p.text(receipt.render_text(doc, paper()) + "\n")
            else:
                img = receipt.render_image(doc, paper())
                p.image(img, impl="bitImageRaster", center=False, fragment_height=256)
            p.cut()
        if drawer:
            p.cashdraw(2)
    finally:
        p.close()


def _job(doc: receipt.Doc, what: str, drawer: bool) -> bool:
    for attempt in (1, 2):
        try:
            with _lock:
                _send(doc, drawer)
            STATUS.update(ok_at=datetime.now(), jobs=STATUS["jobs"] + 1)
            log.info("Đã in %s tới %s:%s", what, S.PRINTER_HOST, S.PRINTER_PORT)
            return True
        except Exception as e:  # noqa: BLE001
            log.warning("In %s lỗi (lần %d): %s", what, attempt, e)
            STATUS.update(err_at=datetime.now(), err=str(e))
            if attempt == 1:
                time.sleep(1.5)
    from . import audit
    audit.record(None, "print_error", what, f"{S.PRINTER_HOST}:{S.PRINTER_PORT} — {STATUS['err']}",
                 user_name="Hệ thống")
    return False


def submit(doc: receipt.Doc, what: str, drawer: bool = False) -> Future | None:
    """Xếp phiếu vào hàng đợi in (không chờ). None nếu đang không dùng máy in LAN."""
    if not lan_enabled():
        log.debug("Bỏ qua in %s (chế độ in: %s)", what, S.PRINT_MODE)
        return None
    return _pool.submit(_job, doc, what, drawer)


def print_now(doc: receipt.Doc, what: str) -> tuple[bool, str]:
    """In và chờ kết quả (dùng cho nút In thử)."""
    if not S.PRINTER_HOST:
        return False, "Chưa nhập IP máy in."
    try:
        fut = _pool.submit(_job, doc, what, False)
        ok = fut.result(timeout=25)
        return ok, "" if ok else STATUS["err"]
    except Exception as e:  # noqa: BLE001
        return False, str(e)


# --------- tương thích chỗ gọi cũ
def print_bill(order, table_name: str, kind: str = "bill") -> Future | None:
    drawer = kind == "bill" and order.payment_method == "cash" and S.CASH_DRAWER == "1"
    return submit(receipt.build_order_doc(S, order, table_name, kind), f"HĐ #{order.id} ({kind})", drawer)


def print_bar_ticket(table_name: str, lines, by_name: str = "") -> Future | None:
    if S.PRINT_BAR_TICKET != "1":
        return None
    return submit(receipt.build_bar_doc(table_name, lines, by_name), f"phiếu pha chế bàn {table_name}")
