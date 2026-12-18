"""Cài đặt quán (logo, tên, địa chỉ, Wi-Fi, ngân hàng, máy in, tên miền) — lưu trong DB, sửa trên giao diện.

Biến môi trường cũ (SHOP_NAME, BANK_ID, …) chỉ còn là GIÁ TRỊ MẶC ĐỊNH cho lần chạy đầu.
Dùng: `from .settings import S` rồi `S.SHOP_NAME`; trong template là `cfg.SHOP_NAME` như trước.
"""
from typing import Optional
from urllib.parse import urlparse

from sqlmodel import Field, Session, SQLModel, select

from . import config


class Setting(SQLModel, table=True):
    __tablename__ = "app_setting"
    key: str = Field(primary_key=True)
    value: str = ""


# key -> (nhãn, gợi ý). Thứ tự = thứ tự trên trang Cài đặt
FIELDS: dict[str, tuple[str, str]] = {
    "SHOP_NAME": ("Tên quán", "Hiện ở màn đăng nhập, thực đơn khách, hoá đơn, mã QR"),
    "SHOP_ADDRESS": ("Địa chỉ", "In trên hoá đơn và thực đơn khách"),
    "SHOP_PHONE": ("Số điện thoại", "In trên hoá đơn, hiện trên thực đơn khách"),
    "MENU_TAGLINE": ("Câu giới thiệu", "Một dòng dưới tên quán trên thực đơn khách"),
    "LOGO": ("Logo", ""),
    "THEME": ("Bộ màu", ""),
    "BG_IMAGE": ("Ảnh nền", ""),
    "PUBLIC_MENU_URL": ("Địa chỉ thực đơn cho khách", "VD: https://cafe.tenmien.com hoặc http://192.168.1.50:8088"),
    "WIFI_NAME": ("Tên Wi-Fi", "Hiện trên thực đơn khách và thẻ QR"),
    "WIFI_PASS": ("Mật khẩu Wi-Fi", ""),
    "BANK_ID": ("Ngân hàng", ""),
    "BANK_ACC": ("Số tài khoản", ""),
    "BANK_ACC_NAME": ("Tên chủ tài khoản", "IN HOA, không dấu, đúng như trên app ngân hàng"),
    "PRINTER_HOST": ("IP máy in", "Máy in nhiệt LAN, VD 192.168.1.80. Để trống nếu chưa có"),
    "PRINTER_PORT": ("Cổng máy in", "Thường là 9100"),
    "PRINTER_WIDTH": ("Khổ giấy", ""),
    "HOME_SCREEN": ("Cách bán hàng", ""),
    "PRINT_MODE": ("Cách in", ""),
    "PRINT_STYLE": ("Kiểu chữ trên bill", ""),
    "PRINT_AUTO_BILL": ("Tự tick “In hoá đơn” khi thu tiền", ""),
    "PRINT_BAR_TICKET": ("In phiếu pha chế khi gửi món", ""),
    "CASH_DRAWER": ("Mở két tiền khi thu tiền mặt", ""),
    "BILL_FOOTER": ("Lời cảm ơn cuối bill", "VD: Cảm ơn quý khách, hẹn gặp lại!"),
    "AUTO_BACKUP": ("Tự động sao lưu mỗi ngày", ""),
    "BACKUP_TIME": ("Giờ sao lưu", ""),
    "BACKUP_KEEP": ("Giữ bao nhiêu bản tự động", ""),
    "MAX_DISCOUNT_PCT": ("Giảm giá tối đa của thu ngân (%)", "Người có quyền Quản trị không bị giới hạn (tối đa bằng tạm tính). 0 = không cho giảm"),
    "REMOTE_BACKUP": ("Gửi kèm sang thư mục mạng", ""),
    "REMOTE_PATH": ("Thư mục chia sẻ", ""),
    "REMOTE_USER": ("Tên đăng nhập", ""),
    "REMOTE_PASS": ("Mật khẩu", ""),
    "REMOTE_KEEP": ("Giữ trên thư mục mạng (bản)", ""),
    "REMOTE_LAST": ("", ""),
    "SETUP_DONE": ("", ""),
}

# Mã BIN theo chuẩn Napas/VietQR (img.vietqr.io nhận BIN, mã hoặc tên viết tắt)
BANKS: list[tuple[str, str]] = [
    ("970436", "Vietcombank"), ("970415", "VietinBank"), ("970418", "BIDV"), ("970405", "Agribank"),
    ("970407", "Techcombank"), ("970422", "MB Bank"), ("970416", "ACB"), ("970432", "VPBank"),
    ("970423", "TPBank"), ("970403", "Sacombank"), ("970437", "HDBank"), ("970441", "VIB"),
    ("970443", "SHB"), ("970448", "OCB"), ("970426", "MSB"), ("970454", "Bản Việt"),
]

# Bộ màu: khoá -> (tên, 3 màu mẫu để vẽ ô chọn). CSS: [data-theme="khoá"] trong app.css
THEMES: dict[str, tuple[str, tuple[str, str, str]]] = {
    "xanh": ("Xanh men", ("#17332B", "#1F6F5C", "#E9ECE7")),
    "nau": ("Nâu cà phê", ("#3B2A20", "#7A4E2D", "#EFE9E3")),
    "hong": ("Hồng pastel", ("#5A2E45", "#B4507A", "#F6EEF1")),
    "bien": ("Xanh biển", ("#16324A", "#2F6FA8", "#E8EDF2")),
    "toi": ("Tối (ban đêm)", ("#0E1714", "#2E8C72", "#1B2420")),
}

_DEFAULTS = {
    "SHOP_NAME": config.SHOP_NAME, "SHOP_ADDRESS": config.SHOP_ADDRESS, "SHOP_PHONE": "",
    "MENU_TAGLINE": config.MENU_TAGLINE, "LOGO": "", "THEME": "xanh", "BG_IMAGE": "", "PUBLIC_MENU_URL": config.PUBLIC_MENU_URL,
    "WIFI_NAME": config.WIFI_NAME, "WIFI_PASS": config.WIFI_PASS,
    "BANK_ID": config.BANK_ID, "BANK_ACC": config.BANK_ACC, "BANK_ACC_NAME": config.BANK_ACC_NAME,
    "PRINTER_HOST": config.PRINTER_HOST, "PRINTER_PORT": str(config.PRINTER_PORT),
    "PRINTER_WIDTH": str(config.PRINTER_WIDTH), "SETUP_DONE": "",
    "HOME_SCREEN": "tables", "AUTO_BACKUP": "1", "BACKUP_TIME": "23:30", "BACKUP_KEEP": "30", "REMOTE_KEEP": "60",
    "MAX_DISCOUNT_PCT": "20",
    "PRINT_STYLE": "image", "PRINT_AUTO_BILL": "1", "PRINT_BAR_TICKET": "1", "CASH_DRAWER": "",
    "BILL_FOOTER": "Cảm ơn quý khách, hẹn gặp lại!",
}
HOME_SCREENS = {"tables": "Nhiều nhân viên — sơ đồ bàn, quầy pha chế riêng",
                "quay": "Một người làm hết — màn hình Quầy: chọn bàn, gọi món, tính tiền trên một trang"}
CHECKBOXES = ("PRINT_AUTO_BILL", "PRINT_BAR_TICKET", "CASH_DRAWER")
PRINT_MODES = {"lan": "Máy in mạng LAN (Wi-Fi/dây, cổng 9100)",
               "browser": "In qua trình duyệt — máy POS cầm tay, máy in USB/Bluetooth",
               "off": "Không in"}


class _Settings:
    """Đọc cài đặt: DB (nếu đã lưu) -> biến môi trường -> mặc định. Cache trong bộ nhớ (1 process)."""

    def __init__(self):
        self._cache: Optional[dict[str, str]] = None

    def reload(self, s: Session | None = None) -> None:
        from .db import engine
        own = s is None
        s = s or Session(engine)
        try:
            self._cache = {r.key: r.value for r in s.exec(select(Setting)).all()}
        finally:
            if own:
                s.close()

    def _get(self, key: str) -> str:
        if self._cache is None:
            self.reload()
        if key in self._cache:
            return self._cache[key]
        if key == "PRINT_MODE":  # bản cũ chưa có tuỳ chọn này: có IP máy in thì in LAN
            return "lan" if self._get("PRINTER_HOST") else "off"
        return _DEFAULTS.get(key, "")

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)
        if name in FIELDS:
            v = self._get(name)
            if name == "MAX_DISCOUNT_PCT":
                try:
                    return min(max(int(v), 0), 100)
                except ValueError:
                    return 20
            if name in ("PRINTER_PORT", "PRINTER_WIDTH"):
                try:
                    return int(v)
                except ValueError:
                    return 9100 if name == "PRINTER_PORT" else 32
            return v
        if name == "PUBLIC_HOST":
            url = self._get("PUBLIC_MENU_URL")
            return (urlparse(url).hostname or "").lower() if url else ""
        if name == "BANK_NAME":
            bid = self._get("BANK_ID")
            return dict(BANKS).get(bid, bid)
        return getattr(config, name)  # ASSET_V, IMG_DIR, …

    def save(self, s: Session, values: dict[str, str]) -> None:
        for k, v in values.items():
            if k not in FIELDS:
                continue
            row = s.get(Setting, k) or Setting(key=k)
            row.value = (v or "").strip()
            s.add(row)
        s.commit()
        self.reload(s)


S = _Settings()
