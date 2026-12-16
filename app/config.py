import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.getenv("DATA_DIR", BASE_DIR.parent / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "cafe.db"
IMG_DIR = DATA_DIR / "images"


def _asset_version() -> str:
    """Mã phiên bản của CSS/JS: đổi khi nội dung file đổi -> Cloudflare & trình duyệt tải bản mới."""
    import hashlib
    h = hashlib.sha1()
    for f in sorted((BASE_DIR / "static").glob("*.*")):
        h.update(f.read_bytes())
    return h.hexdigest()[:10]


ASSET_V = _asset_version()
IMG_DIR.mkdir(parents=True, exist_ok=True)

SHOP_NAME = os.getenv("SHOP_NAME", "Cafe Nhà Mình")
SHOP_ADDRESS = os.getenv("SHOP_ADDRESS", "")

# VietQR: mã ngân hàng (VCB, TCB, MB, ACB...), số TK, tên chủ TK (không dấu, IN HOA)
BANK_ID = os.getenv("BANK_ID", "")
BANK_ACC = os.getenv("BANK_ACC", "")
BANK_ACC_NAME = os.getenv("BANK_ACC_NAME", "")

# Máy in nhiệt ESC/POS qua LAN (cổng 9100). Để trống = không in, chỉ ghi log.
PRINTER_HOST = os.getenv("PRINTER_HOST", "")
PRINTER_PORT = int(os.getenv("PRINTER_PORT", "9100"))
PRINTER_WIDTH = int(os.getenv("PRINTER_WIDTH", "32"))  # 32 ký tự cho giấy 58mm, 48 cho 80mm

# PIN ban đầu của tài khoản "admin" — CHỈ dùng khi DB chưa có nhân viên nào (lần chạy đầu).
# Sau đó đổi PIN trong màn Nhân viên.
ADMIN_PIN = os.getenv("ADMIN_PIN", "") or "1234"

# Khoá ký cookie đăng nhập. Để trống: tự sinh và lưu vào data/secret.key
SECRET_KEY = os.getenv("SECRET_KEY", "")
if not SECRET_KEY:
    _kf = DATA_DIR / "secret.key"
    if not _kf.exists():
        import secrets
        _kf.write_text(secrets.token_hex(32))
    SECRET_KEY = _kf.read_text().strip()

SESSION_DAYS = int(os.getenv("SESSION_DAYS", "14"))
# Nhiều quán chạy trên CÙNG một máy (khác cổng) phải đặt tên cookie khác nhau,
# vì trình duyệt dùng chung cookie cho cùng IP/tên máy dù khác cổng -> đăng nhập quán này sẽ đá văng quán kia.
SESSION_COOKIE = os.getenv("SESSION_COOKIE", "cafe_session")

# Thực đơn cho khách (/thuc-don)
# Địa chỉ đầy đủ mà điện thoại KHÁCH mở được (IP LAN của máy chủ hoặc tên miền qua Cloudflare).
# Để trống: lấy theo địa chỉ đang mở trang In mã QR.
PUBLIC_MENU_URL = os.getenv("PUBLIC_MENU_URL", "").rstrip("/")
# Tên miền công khai (lấy từ PUBLIC_MENU_URL). Truy cập qua tên miền này hoặc qua Cloudflare
# -> chỉ thấy thực đơn; truy cập bằng IP nội bộ/Tailscale -> đầy đủ app.
PUBLIC_HOST = ""
if PUBLIC_MENU_URL:
    from urllib.parse import urlparse
    PUBLIC_HOST = (urlparse(PUBLIC_MENU_URL).hostname or "").lower()
MENU_TAGLINE = os.getenv("MENU_TAGLINE", "")       # dòng giới thiệu dưới tên quán
WIFI_NAME = os.getenv("WIFI_NAME", "")             # hiện trên thực đơn cho khách nếu có
WIFI_PASS = os.getenv("WIFI_PASS", "")

# 1 = cho phép PIN yếu (1234, 0000...) cho tài khoản quản trị. Chỉ dùng khi dev/test.
ALLOW_WEAK_PIN = os.getenv("ALLOW_WEAK_PIN", "").lower() in ("1", "true", "yes")

# Chỉ tin header IP (Cf-Connecting-IP, X-Forwarded-For) khi request đến từ các dải này:
# mạng Docker nội bộ (container cloudflared) và chính máy. Máy trong LAN gọi thẳng cổng 8088
# không giả được IP để né khoá. Đổi bằng biến TRUSTED_PROXIES nếu mạng Docker dùng dải khác.
TRUSTED_PROXIES = [x.strip() for x in os.getenv("TRUSTED_PROXIES", "172.16.0.0/12,127.0.0.0/8,::1/128").split(",") if x.strip()]

