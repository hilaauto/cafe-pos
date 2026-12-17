"""Tiện ích hiển thị nhỏ cho template (không đụng DB)."""
import zlib

AVATAR_COLORS = 10  # số lớp .av0 … .av9 trong app.css


def initial(name: str | None) -> str:
    """Chữ cái của tên gọi (chữ cuối trong họ tên): 'Đặng Hữu Hồng Đạm' -> 'Đ', 'Nguyễn Thị Lan' -> 'L'."""
    words = (name or "").split()
    return words[-1][:1].upper() if words else "?"


def avatar_class(name: str | None) -> str:
    """Màu cố định theo họ tên (crc32 ổn định giữa các lần chạy, khác hash() của Python)."""
    key = " ".join((name or "").split()).casefold()
    return f"av{zlib.crc32(key.encode()) % AVATAR_COLORS}"
