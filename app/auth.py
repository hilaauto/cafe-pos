"""Đăng nhập bằng PIN + phân quyền theo từng chức năng.

- Mỗi nhân viên có một tập quyền (PERMS). Vai trò (ROLES) chỉ là bộ quyền mẫu để chọn nhanh,
  admin vẫn tick/bỏ tick từng quyền cho từng người.
- Cookie đăng nhập ký HMAC bằng SECRET_KEY, kèm 1 phần hash PIN -> đổi PIN là phiên cũ hết hiệu lực.
- Kiểm tra quyền tập trung ở middleware theo đường dẫn (RULES), template chỉ ẩn/hiện nút cho gọn.
"""
import ipaddress
import hashlib
import hmac
import re
import secrets
import time

from fastapi import Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlmodel import Session, select

from . import config
from .settings import S
from .db import engine
from .models import User

COOKIE = config.SESSION_COOKIE

# key -> (tên hiển thị, mô tả). Thứ tự = thứ tự hiển thị trong màn phân quyền.
PERMS: dict[str, tuple[str, str]] = {
    "ban":        ("Sơ đồ bàn & gọi món", "Xem bàn, gọi món, ghi chú, gửi pha chế, chuyển/gộp bàn"),
    "thanh_toan": ("Thu tiền", "Mở hộp thanh toán, giảm giá, chốt tiền mặt/chuyển khoản"),
    "huy":        ("Huỷ & xoá món đã gửi", "Huỷ cả hoá đơn, bớt/xoá món đã gửi quầy pha chế"),
    "pha_che":    ("Quầy pha chế", "Xem món chờ pha, bấm Xong"),
    "thuc_don":   ("Thực đơn & bàn", "Thêm/sửa món, giá, nhóm món, bàn (xoá cần quyền Quản trị)"),
    "doanh_thu":  ("Xem doanh thu", "Báo cáo ngày/tháng/quý/năm"),
    "xuat_excel": ("Xuất Excel", "Tải báo cáo doanh thu ra file Excel"),
    "nhan_vien":  ("Quản trị (nhân viên & cài đặt)", "Thêm nhân viên, đổi PIN, cấp/thu hồi quyền; logo, tên quán, ngân hàng, máy in; xem nhật ký"),
}

PERM_SHORT = {"ban": "Bàn", "thanh_toan": "Thu tiền", "huy": "Huỷ món", "pha_che": "Pha chế",
              "thuc_don": "Thực đơn", "doanh_thu": "Doanh thu", "xuat_excel": "Excel", "nhan_vien": "Quản trị"}

ROLES: dict[str, tuple[str, list[str]]] = {
    "admin":    ("Chủ quán (Admin)", list(PERMS)),
    "quan_ly":  ("Quản lý ca", ["ban", "thanh_toan", "huy", "pha_che", "thuc_don", "doanh_thu"]),
    "thu_ngan": ("Thu ngân", ["ban", "thanh_toan"]),
    "order":    ("Phục vụ / Order", ["ban"]),
    "pha_che":  ("Pha chế", ["pha_che"]),
    "custom":   ("Tuỳ chỉnh", []),
}

# Màn hình chính của từng quyền (dùng cho menu & trang mặc định sau đăng nhập)
HOME_BY_PERM = [("ban", "/"), ("pha_che", "/bar"), ("doanh_thu", "/report"), ("thuc_don", "/menu"),
                ("nhan_vien", "/settings")]

# (regex đường dẫn, method hoặc None = mọi method, quyền cần). Khớp quy tắc ĐẦU TIÊN.
RULES: list[tuple[re.Pattern, str | None, str | None]] = [
    (re.compile(r"^/t/\d+/pay$"), None, "thanh_toan"),
    (re.compile(r"^/t/\d+/cancel$"), None, "huy"),
    (re.compile(r"^/t/\d+/prebill$"), None, "thanh_toan"),
    (re.compile(r"^/print/test$"), None, "nhan_vien"),
    (re.compile(r"^/print/"), None, "thanh_toan"),
    (re.compile(r"^/logs"), None, "nhan_vien"),
    (re.compile(r"^/backup"), None, "nhan_vien"),
    (re.compile(r"^/quay"), None, "ban"),
    (re.compile(r"^/tong-quan"), None, "doanh_thu"),
    (re.compile(r"^/home$"), None, None),
    (re.compile(r"^/(t/|line/|$)"), None, "ban"),
    (re.compile(r"^/bar"), None, "pha_che"),
    (re.compile(r"^/menu/(item|category|table)/\d+/delete$"), None, "nhan_vien"),  # xoá: chỉ Quản trị
    (re.compile(r"^/menu"), None, "thuc_don"),
    (re.compile(r"^/report/export"), None, "xuat_excel"),
    (re.compile(r"^/report"), None, "doanh_thu"),
    (re.compile(r"^/users"), None, "nhan_vien"),
    (re.compile(r"^/settings"), None, "nhan_vien"),
    (re.compile(r"^/(events|me)"), None, None),  # chỉ cần đăng nhập
]
PUBLIC = re.compile(r"^/(login|logout|static/|health|manifest|thuc-don|img/|sw\.js$|offline$|pwa/)")
# đường dẫn khách ngoài Internet được xem
GUEST_OK = re.compile(r"^/(thuc-don|img/|static/)")


def is_guest(request: Request) -> bool:
    """Khách vào qua tên miền công khai / Cloudflare Tunnel (không phải mạng nội bộ)."""
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(":")[0].lower()
    if S.PUBLIC_HOST and host == S.PUBLIC_HOST:
        return True
    return "cf-connecting-ip" in request.headers  # mọi request đi qua Cloudflare đều có header này


# ---------------------------------------------------------------- PIN
def hash_pin(pin: str, rounds: int = 120_000) -> str:
    salt = secrets.token_hex(8)
    dk = hashlib.pbkdf2_hmac("sha256", pin.encode(), salt.encode(), rounds).hex()
    return f"{salt}${dk}" if rounds == 120_000 else f"{rounds}${salt}${dk}"


def check_pin(pin: str, stored: str) -> bool:
    parts = (stored or "").split("$")
    if len(parts) == 2:
        rounds, (salt, dk) = 120_000, parts
    elif len(parts) == 3 and parts[0].isdigit():
        rounds, salt, dk = int(parts[0]), parts[1], parts[2]
    else:
        return False
    test = hashlib.pbkdf2_hmac("sha256", pin.encode(), salt.encode(), rounds).hex()
    return hmac.compare_digest(test, dk)


# Mật khẩu đăng nhập từ xa: băm mạnh hơn PIN (600k vòng), tối thiểu 10 ký tự có cả chữ và số
PW_ROUNDS = 600_000


def hash_password(pw: str) -> str:
    return hash_pin(pw, rounds=PW_ROUNDS)


def password_problem(pw: str) -> str:
    if len(pw) < 10:
        return "Mật khẩu từ xa phải có ít nhất 10 ký tự."
    if not (re.search(r"[A-Za-zÀ-ỹ]", pw) and re.search(r"\d", pw)):
        return "Mật khẩu từ xa phải có cả chữ và số."
    if pw.isdigit():
        return "Mật khẩu từ xa không được chỉ có số."
    return ""


def cred_tag(user: User) -> str:
    """Dấu của PIN + mật khẩu hiện tại: đổi một trong hai -> mọi phiên đăng nhập cũ hết hiệu lực."""
    return hashlib.sha256((user.pin_hash + "|" + (user.pw_hash or "")).encode()).hexdigest()[:12]


# PIN quá dễ đoán. Tài khoản có quyền quản trị mà còn dùng PIN này bị buộc đổi trước khi làm gì khác.
WEAK_PINS = {"1234", "0000", "1111", "123456", "000000", "111111", "4321", "12345678"}
_weak_cache: dict[str, bool] = {}   # pin_hash -> còn dùng PIN yếu? (mỗi hash chỉ tính 1 lần / process)


def is_weak_pin(pin: str) -> bool:
    return pin in WEAK_PINS or len(set(pin)) == 1


def needs_pin_change(user: User | None) -> bool:
    if user is None or config.ALLOW_WEAK_PIN or "nhan_vien" not in user.perm_set:
        return False
    ph = user.pin_hash
    if ph not in _weak_cache:
        _weak_cache[ph] = any(check_pin(p, ph) for p in WEAK_PINS)
    return _weak_cache[ph]


def valid_pin(pin: str) -> bool:
    return pin.isdigit() and 4 <= len(pin) <= 8


# chống dò PIN: sai 5 lần -> khoá tài khoản 5 phút (trong bộ nhớ, đủ cho 1 quán)
_fails: dict[int, list[float]] = {}
MAX_FAILS, LOCK_SECONDS = 5, 300


def locked_for(uid: int) -> int:
    recent = [t for t in _fails.get(uid, []) if time.time() - t < LOCK_SECONDS]
    _fails[uid] = recent
    return int(LOCK_SECONDS - (time.time() - recent[0])) if len(recent) >= MAX_FAILS else 0


def note_fail(uid: int) -> None:
    _fails.setdefault(uid, []).append(time.time())


def clear_fails(uid: int) -> None:
    _fails.pop(uid, None)


# thêm lớp khoá theo IP cho đăng nhập từ Internet: 10 lần sai / 15 phút -> khoá IP đó 15 phút
_ip_fails: dict[str, list[float]] = {}
IP_MAX, IP_WINDOW = 10, 900


_TRUSTED_NETS = []
for _n in config.TRUSTED_PROXIES:
    try:
        _TRUSTED_NETS.append(ipaddress.ip_network(_n, strict=False))
    except ValueError:
        pass


def _trusted_peer(peer: str) -> bool:
    try:
        ip = ipaddress.ip_address(peer)
    except ValueError:
        return False
    return any(ip in n for n in _TRUSTED_NETS)


def client_ip(request: Request) -> str:
    """IP thật của người gọi. Header proxy chỉ được tin khi request đến từ proxy tin cậy (cloudflared)."""
    peer = request.client.host if request.client else "?"
    if _trusted_peer(peer):
        fwd = (request.headers.get("cf-connecting-ip")
               or (request.headers.get("x-forwarded-for") or "").split(",")[0].strip())
        if fwd:
            return fwd
    return peer


def ip_locked_for(ip: str) -> int:
    recent = [t for t in _ip_fails.get(ip, []) if time.time() - t < IP_WINDOW]
    _ip_fails[ip] = recent
    return int(IP_WINDOW - (time.time() - recent[0])) if len(recent) >= IP_MAX else 0


def note_ip_fail(ip: str) -> None:
    _ip_fails.setdefault(ip, []).append(time.time())


_DUMMY_HASH = None


def burn_time(pin: str) -> None:
    """Tên đăng nhập không tồn tại vẫn tốn thời gian như kiểm tra PIN -> không dò được tên qua thời gian phản hồi."""
    global _DUMMY_HASH
    _DUMMY_HASH = _DUMMY_HASH or hash_password("khong-ton-tai-0")
    check_pin(pin, _DUMMY_HASH)


# ---------------------------------------------------------------- cookie
def _sign(payload: str) -> str:
    return hmac.new(config.SECRET_KEY.encode(), payload.encode(), hashlib.sha256).hexdigest()[:32]


def make_cookie(user: User) -> str:
    payload = f"{user.id}.{cred_tag(user)}.{int(time.time())}"
    return f"{payload}.{_sign(payload)}"


def read_cookie(raw: str | None) -> tuple[int, str] | None:
    if not raw or raw.count(".") != 3:
        return None
    payload, sig = raw.rsplit(".", 1)
    if not hmac.compare_digest(sig, _sign(payload)):
        return None
    uid, pin_tail, issued = payload.split(".")
    if time.time() - int(issued) > config.SESSION_DAYS * 86400:
        return None
    return int(uid), pin_tail


def set_login(resp: Response, user: User, secure: bool = False) -> None:
    resp.set_cookie(COOKIE, make_cookie(user), max_age=config.SESSION_DAYS * 86400,
                    httponly=True, samesite="lax", secure=secure)


def is_https(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"


# ---------------------------------------------------------------- người dùng
def ensure_admin() -> None:
    """Lần chạy đầu (chưa có nhân viên): tạo tài khoản admin với PIN = ADMIN_PIN."""
    with Session(engine) as s:
        if s.exec(select(User)).first() is None:
            s.add(User(name="Chủ quán", username="admin", pin_hash=hash_pin(config.ADMIN_PIN),
                       role="admin", perms=",".join(PERMS)))
            s.commit()


def home_of(user: User) -> str:
    for perm, url in HOME_BY_PERM:
        if perm in user.perm_set:
            return url
    return "/me"


def required_perm(path: str) -> tuple[bool, str | None]:
    """-> (có quy tắc khớp?, quyền cần)."""
    for rx, _m, perm in RULES:
        if rx.search(path):
            return True, perm
    return False, "nhan_vien"  # đường dẫn lạ: chỉ người quản trị


def _deny(request: Request, status: int, to: str, msg: str = "") -> Response:
    is_htmx = request.headers.get("HX-Request") == "true"
    if status == 401:
        if is_htmx:
            return Response(status_code=200, headers={"HX-Redirect": to})
        return RedirectResponse(to, status_code=303)
    if is_htmx:  # thông báo ngắn ngay tại chỗ, không phá giao diện
        return HTMLResponse(f'<div class="toast err">{msg}</div>', status_code=200,
                            headers={"HX-Retarget": "#modal", "HX-Reswap": "innerHTML"})
    return HTMLResponse(status_code=403, content=f"""<!doctype html><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><link rel=stylesheet href=/static/app.css?v={config.ASSET_V}>
<div class="sheet login"><h1>Không có quyền</h1><p class=hint>{msg}</p>
<a class="btn pay" href="{to}">Về màn hình của tôi</a> <a class="btn quiet" href="/logout">Đổi người dùng</a></div>""")


async def auth_middleware(request: Request, call_next):
    path = request.url.path
    request.state.user = None
    request.state.guest = guest = is_guest(request)
    if guest and GUEST_OK.search(path):
        return await call_next(request)
    if guest and path == "/" and not read_cookie(request.cookies.get(COOKIE)):
        return RedirectResponse("/thuc-don", status_code=302)  # khách gõ tên miền -> thực đơn
    if PUBLIC.search(path):
        return await call_next(request)

    info = read_cookie(request.cookies.get(COOKIE))
    user = None
    if info:
        with Session(engine) as s:
            u = s.get(User, info[0])
            if u and u.active and cred_tag(u) == info[1]:
                s.expunge(u)
                user = u
    if user is None:
        nxt = path if request.method == "GET" and path != "/" else ""
        resp = _deny(request, 401, "/login" + (f"?next={nxt}" if nxt else ""))
        resp.delete_cookie(COOKIE)
        return resp

    request.state.user = user
    if needs_pin_change(user) and not re.match(r"^/(me|logout|events)", path):
        return _deny(request, 401, "/me?must=1")   # buộc đổi PIN yếu trước (HTMX: HX-Redirect)
    _, perm = required_perm(path)
    if perm and perm not in user.perm_set:
        label = PERMS[perm][0]
        return _deny(request, 403, home_of(user), f"Tài khoản {user.name} chưa được cấp quyền “{label}”.")
    return await call_next(request)


def can(request: Request, perm: str) -> bool:
    u = getattr(request.state, "user", None)
    return bool(u and perm in u.perm_set)
