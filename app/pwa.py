"""Cài app ra màn hình chính (PWA): manifest theo từng quán, icon tạo từ logo, service worker.

- Tên app = tên quán, icon = logo quán (không có logo: biểu tượng ly cà phê mặc định).
- Service worker chỉ cache file tĩnh (CSS, JS, font, ảnh) và trang "mất kết nối";
  dữ liệu bán hàng luôn lấy trực tiếp từ máy chủ, không bao giờ hiện số liệu cũ.
- Cài đầy đủ cần HTTPS (tên miền qua Cloudflare). Mở bằng http://IP trong quán thì
  trình duyệt chỉ cho tạo lối tắt.
"""
import io
from functools import lru_cache

from PIL import Image, ImageDraw

from . import config

THEME = "#17332B"
BG = "#F3F5F1"


def manifest(S) -> dict:
    name = S.SHOP_NAME or "Cafe POS"
    short = name if len(name) <= 14 else name.split()[0] if len(name.split()[0]) >= 4 else name[:14]
    v = f"?v={S.LOGO or 'mac-dinh'}"
    return {
        "name": name,
        "short_name": short,
        "description": f"Bán hàng và quản lý {name}",
        "lang": "vi",
        "id": "/home",
        "start_url": "/home",
        "scope": "/",
        "display": "standalone",
        "orientation": "any",
        "background_color": BG,
        "theme_color": THEME,
        "icons": [
            {"src": f"/pwa/icon-192.png{v}", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": f"/pwa/icon-512.png{v}", "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": f"/pwa/maskable-512.png{v}", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
        "shortcuts": [
            {"name": "Tổng quan", "url": "/tong-quan", "icons": [{"src": f"/pwa/icon-192.png{v}", "sizes": "192x192"}]},
            {"name": "Sơ đồ bàn", "url": "/?map=1"},
            {"name": "Quầy", "url": "/quay"},
        ],
    }


def _default_mark(size: int) -> Image.Image:
    """Ly cà phê đơn giản, vẽ bằng Pillow (khi quán chưa có logo)."""
    s = size
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    w = max(2, s // 22)
    amber, dark = (231, 164, 59, 255), (23, 51, 43, 255)
    d.rounded_rectangle((0, 0, s - 1, s - 1), radius=s // 4, fill=amber)
    d.rounded_rectangle((s * .25, s * .40, s * .66, s * .76), radius=s // 10, outline=dark, width=w)
    d.arc((s * .58, s * .46, s * .78, s * .64), -90, 90, fill=dark, width=w)
    for x in (.36, .46, .56):
        d.line((s * x, s * .22, s * x, s * .32), fill=dark, width=w)
    return im


@lru_cache(maxsize=16)
def icon_png(logo: str, size: int, maskable: bool) -> bytes:
    size = 512 if size > 256 else 192
    canvas = Image.new("RGBA", (size, size), (255, 255, 255, 255) if not maskable else (23, 51, 43, 255))
    try:
        src = Image.open(config.IMG_DIR / logo).convert("RGBA") if logo else _default_mark(512)
    except Exception:  # noqa: BLE001
        src = _default_mark(512)
    # maskable: hình phải nằm trong vùng an toàn 80% ở giữa; "any": chừa lề 6%
    box = int(size * (0.62 if maskable else 0.88))
    src.thumbnail((box, box), Image.LANCZOS)
    if maskable:  # nền trắng tròn dưới logo cho dễ nhìn trên nền xanh
        r = int(box * 0.56)
        ImageDraw.Draw(canvas).ellipse((size // 2 - r, size // 2 - r, size // 2 + r, size // 2 + r), fill=(255, 255, 255, 255))
    canvas.alpha_composite(src, ((size - src.width) // 2, (size - src.height) // 2))
    out = io.BytesIO()
    canvas.convert("RGB").save(out, "PNG")
    return out.getvalue()


SW_JS = r"""// Cafe POS service worker — chỉ cache file tĩnh và trang mất kết nối
const VERSION = 'cafe-__V__';
const CORE = ['/offline', '/static/app.css?v=__V__', '/static/htmx.min.js?v=__V__'];
self.addEventListener('install', e => {
  e.waitUntil(caches.open(VERSION).then(c => c.addAll(CORE)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(k => k !== VERSION).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== location.origin) return;
  if (req.mode === 'navigate') {            // trang: luôn lấy mới, mất mạng thì hiện trang báo
    e.respondWith(fetch(req).catch(() => caches.match('/offline')));
    return;
  }
  if (url.pathname.startsWith('/static/') || url.pathname.startsWith('/img/') || url.pathname.startsWith('/pwa/')) {
    e.respondWith(caches.match(req).then(hit => hit || fetch(req).then(res => {
      if (res.ok) { const copy = res.clone(); caches.open(VERSION).then(c => c.put(req, copy)); }
      return res;
    })));
  }
  // còn lại (dữ liệu bán hàng, /events…): để trình duyệt tự xử lý, không cache
});
"""


def sw_js() -> str:
    return SW_JS.replace("__V__", config.ASSET_V)
