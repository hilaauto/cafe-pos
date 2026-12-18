"""Giao diện: chọn bộ màu, ảnh nền (nén nhỏ, chỉ ở màn đăng nhập + thực đơn khách)."""
import io
import re

from PIL import Image

from app import images
from app.settings import S
from conftest import new_client


def _jpeg(w=3000, h=2000) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (w, h), (90, 60, 40)).save(b, "JPEG", quality=95)
    return b.getvalue()


def test_chon_bo_mau(admin):
    assert admin.post("/settings", data={"SHOP_NAME": "Quán thử", "THEME": "toi"}).status_code == 303
    assert S.THEME == "toi"
    assert 'data-theme="toi"' in admin.get("/quay").text
    admin.post("/settings", data={"SHOP_NAME": "Quán thử", "THEME": "<script>"})          # giá trị lạ -> về mặc định
    assert S.THEME == "xanh"


def test_anh_nen_nen_nho_va_chi_hien_ngoai_app(admin):
    r = admin.post("/settings", data={"SHOP_NAME": "Quán thử"}, files={"bg_image": ("nen.jpg", _jpeg(), "image/jpeg")})
    assert r.status_code == 303
    name = S.BG_IMAGE
    assert images.BG_RX.match(name)
    p = images.IMG_DIR / name
    assert p.stat().st_size < 400_000 and max(Image.open(p).size) == 1600
    assert new_client().get(f"/img/{name}").status_code == 200        # màn đăng nhập tải được
    login_html = new_client().get("/login").text
    assert "has-bg" in login_html and name in login_html
    assert "has-bg" in new_client().get("/thuc-don").text
    assert not re.search(r'<body[^>]*has-bg', admin.get("/quay").text)   # màn bán hàng: nền trơn
    # thay ảnh mới -> ảnh cũ bị xoá
    admin.post("/settings", data={"SHOP_NAME": "Quán thử"}, files={"bg_image": ("b.jpg", _jpeg(800, 600), "image/jpeg")})
    assert not p.exists() and S.BG_IMAGE != name
    # xoá ảnh nền
    assert admin.post("/settings/bg/delete").status_code == 303
    assert S.BG_IMAGE == "" and "has-bg" not in new_client().get("/login").text


def test_anh_nen_sai_dinh_dang(admin):
    r = admin.post("/settings", data={"SHOP_NAME": "Quán thử"}, files={"bg_image": ("x.jpg", b"khong phai anh", "image/jpeg")})
    assert "err=" in r.headers["location"]


def test_chi_quan_tri_doi_giao_dien(cashier):
    assert cashier.post("/settings", data={"SHOP_NAME": "Quán thử", "THEME": "hong"}).status_code in (302, 303, 403)
    assert S.THEME != "hong"
