"""Log hệ thống: ra màn hình (docker logs) + file xoay vòng trong volume dữ liệu.

- data/logs/app.log, mỗi file tối đa 5 MB, giữ 10 file -> tối đa ~55 MB, không bao giờ đầy đĩa.
- Mỗi request có mã ngắn (rid) in kèm mọi dòng log của request đó; trang lỗi 500 hiện mã này
  để tra đúng dòng lỗi trong log.
- Mức log chỉnh bằng biến môi trường LOG_LEVEL (DEBUG | INFO | WARNING), mặc định INFO.
"""
import contextvars
import logging
import os
from logging.handlers import RotatingFileHandler

from . import config

LOG_DIR = config.DATA_DIR / "logs"
LOG_FILE = LOG_DIR / "app.log"
request_id: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")

FMT = "%(asctime)s %(levelname)-7s [%(rid)s] %(name)s: %(message)s"


class _RidFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # python-escpos ghi log thông tin bằng root logger ("Network printer enabled"…) -> bỏ cho gọn
        if record.levelno < logging.WARNING and "escpos" in record.pathname:
            return False
        record.rid = request_id.get()
        return True


def setup() -> None:
    root = logging.getLogger()
    if getattr(root, "_cafe_configured", False):
        return
    level = getattr(logging, os.environ.get("LOG_LEVEL", "INFO").upper(), logging.INFO)
    root.setLevel(level)
    for h in list(root.handlers):
        root.removeHandler(h)
    fmt = logging.Formatter(FMT, "%Y-%m-%d %H:%M:%S")
    rid = _RidFilter()
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    console.addFilter(rid)
    root.addHandler(console)
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        fh = RotatingFileHandler(LOG_FILE, maxBytes=5 * 1024 * 1024, backupCount=10, encoding="utf-8")
        fh.setFormatter(fmt)
        fh.addFilter(rid)
        root.addHandler(fh)
    except OSError as e:  # thư mục không ghi được: vẫn chạy, chỉ log ra màn hình
        logging.getLogger("logsetup").warning("Không mở được file log %s: %s", LOG_FILE, e)
    # log truy cập do middleware của app ghi (có người dùng, thời gian xử lý) -> tắt log trùng của uvicorn
    logging.getLogger("uvicorn.access").disabled = True
    for noisy in ("escpos", "PIL", "multipart", "python_multipart"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    root._cafe_configured = True


def tail(n: int = 300) -> list[str]:
    """n dòng cuối của file log hiện tại (đọc từ cuối file, không nạp cả file)."""
    if not LOG_FILE.exists():
        return []
    with open(LOG_FILE, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        block, data = 64 * 1024, b""
        while size > 0 and data.count(b"\n") <= n:
            step = min(block, size)
            size -= step
            f.seek(size)
            data = f.read(step) + data
    return data.decode("utf-8", "replace").splitlines()[-n:]
