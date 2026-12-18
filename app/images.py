"""Ảnh món: nhận ảnh chụp từ điện thoại (thường 3–8 MB), xoay đúng chiều, cắt vuông giữa ảnh,
thu nhỏ còn 800px, lưu JPEG ~80–150 KB trong data/images (nằm trong volume -> không mất khi cập nhật)."""
import re
import secrets
from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError

from .config import IMG_DIR

MAX_UPLOAD = 15 * 1024 * 1024
SIZE = 800
NAME_RX = re.compile(r"^item\d+_[0-9a-f]{8}\.jpg$")
LOGO_RX = re.compile(r"^logo_[0-9a-f]{8}\.png$")
BG_RX = re.compile(r"^bg_[0-9a-f]{8}\.jpg$")


class ImageError(ValueError):
    pass


def save_item_image(item_id: int, data: bytes, old: str = "") -> str:
    if not data:
        raise ImageError("Chưa chọn ảnh.")
    if len(data) > MAX_UPLOAD:
        raise ImageError("Ảnh lớn quá 15 MB.")
    try:
        im = Image.open(BytesIO(data))
        im.load()
    except (UnidentifiedImageError, OSError):
        raise ImageError("File không phải ảnh (dùng JPG, PNG, WEBP hoặc HEIC đã đổi sang JPG).")
    im = ImageOps.exif_transpose(im)          # ảnh điện thoại chụp dọc không bị xoay ngang
    if im.mode in ("RGBA", "LA", "P"):
        bg = Image.new("RGB", im.size, (255, 255, 255))
        im = im.convert("RGBA")
        bg.paste(im, mask=im.split()[-1])
        im = bg
    im = ImageOps.fit(im.convert("RGB"), (SIZE, SIZE), Image.Resampling.LANCZOS)  # cắt vuông giữa ảnh
    name = f"item{item_id}_{secrets.token_hex(4)}.jpg"
    im.save(IMG_DIR / name, "JPEG", quality=82, optimize=True, progressive=True)
    delete_image(old)
    return name


THUMB_SIZES = (96, 192)            # 96: danh sách món màn Quầy; 192: cùng chỗ trên màn hình nét cao (2x)
THUMB_DIR = IMG_DIR / "thumbs"


def thumb_path(name: str, size: int):
    """Ảnh thu nhỏ (JPEG ~3–8 KB) tạo một lần từ ảnh 800px rồi giữ trên đĩa. None nếu không có ảnh gốc."""
    src = IMG_DIR / name
    if size not in THUMB_SIZES or not NAME_RX.match(name) or not src.exists():
        return None
    dst = THUMB_DIR / f"{size}_{name}"
    if not dst.exists():
        THUMB_DIR.mkdir(parents=True, exist_ok=True)
        with Image.open(src) as im:
            im = im.convert("RGB")
            im.thumbnail((size, size), Image.Resampling.LANCZOS)
            tmp = dst.with_suffix(".part")
            im.save(tmp, "JPEG", quality=78, optimize=True)
            tmp.replace(dst)        # đổi tên một phát: hai yêu cầu cùng lúc không đọc phải file dở
    return dst


def delete_image(name: str) -> None:
    if name and (NAME_RX.match(name) or LOGO_RX.match(name) or BG_RX.match(name)):
        (IMG_DIR / name).unlink(missing_ok=True)
        for size in THUMB_SIZES:
            (THUMB_DIR / f"{size}_{name}").unlink(missing_ok=True)


def save_logo(data: bytes, old: str = "") -> str:
    """Logo: GIỮ nền trong suốt, không cắt — co vào khung vuông 512px (thêm viền trong suốt nếu ảnh dài)."""
    if not data:
        raise ImageError("Chưa chọn ảnh.")
    if len(data) > MAX_UPLOAD:
        raise ImageError("Ảnh lớn quá 15 MB.")
    try:
        im = Image.open(BytesIO(data))
        im.load()
    except (UnidentifiedImageError, OSError):
        raise ImageError("File không phải ảnh (dùng PNG, JPG hoặc WEBP).")
    im = ImageOps.exif_transpose(im).convert("RGBA")
    im.thumbnail((512, 512), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    canvas.paste(im, ((512 - im.width) // 2, (512 - im.height) // 2), im)
    name = f"logo_{secrets.token_hex(4)}.png"
    canvas.save(IMG_DIR / name, "PNG", optimize=True)
    delete_image(old)
    return name


def save_background(data: bytes, old: str = "") -> str:
    """Ảnh nền màn đăng nhập / thực đơn khách: cạnh dài tối đa 1600px, JPEG ~78% (vài trăm KB) để tải nhanh."""
    if not data:
        raise ImageError("Chưa chọn ảnh.")
    if len(data) > MAX_UPLOAD:
        raise ImageError("Ảnh lớn quá 15 MB.")
    try:
        im = Image.open(BytesIO(data))
        im.load()
    except (UnidentifiedImageError, OSError):
        raise ImageError("File không phải ảnh (dùng PNG, JPG hoặc WEBP).")
    im = ImageOps.exif_transpose(im).convert("RGB")
    im.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
    name = f"bg_{secrets.token_hex(4)}.jpg"
    im.save(IMG_DIR / name, "JPEG", quality=78, optimize=True, progressive=True)
    delete_image(old)
    return name
