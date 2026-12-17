"""Màn Quầy: bàn chia theo khu (bàn trùng tên ở khu khác vẫn phân biệt được), ảnh món thu nhỏ nhẹ."""
import io

from PIL import Image
from sqlmodel import Session

from app import backup, config, images
from app.db import engine
from app.models import DiningTable, Item


def _jpeg(size=900):
    b = io.BytesIO()
    Image.new("RGB", (size, size), (180, 120, 60)).save(b, "JPEG", quality=95)
    return b.getvalue()


def test_anh_thu_nho_nhe_va_xoa_kem(admin, item):
    name = images.save_item_image(item.id, _jpeg())
    full = admin.get(f"/img/{name}")
    small = admin.get(f"/img/{name}?w=96")
    assert small.status_code == 200 and small.headers["content-type"] == "image/jpeg"
    assert len(small.content) < len(full.content) / 5          # vài KB thay vì cả trăm KB
    assert Image.open(io.BytesIO(small.content)).size == (96, 96)
    assert admin.get(f"/img/{name}?w=500").status_code == 404   # chỉ cho các cỡ định sẵn
    assert (images.THUMB_DIR / f"96_{name}").exists()
    images.delete_image(name)
    assert not (images.THUMB_DIR / f"96_{name}").exists()


def test_sao_luu_khong_chua_anh_thu_nho(admin, item):
    name = images.save_item_image(item.id, _jpeg())
    admin.get(f"/img/{name}?w=96")
    import zipfile
    b = backup.create("manual")
    names = zipfile.ZipFile(b.path).namelist()
    assert f"images/{name}" in names and not any("thumbs" in n for n in names)


def test_quay_chia_khu_va_hien_ten_khu(admin, item):
    with Session(engine) as s:
        a = DiningTable(name="Bàn 01", area="Sân nhà"); b = DiningTable(name="Bàn 01", area="Hông nhà")
        s.add(a); s.add(b); s.commit(); s.refresh(a); s.refresh(b)
        bid = b.id
        it = s.get(Item, item.id); it.image = images.save_item_image(it.id, _jpeg()); s.add(it); s.commit()
        img = it.image
    r = admin.get(f"/quay?t={bid}")
    assert r.status_code == 200
    assert 'class="q-zone" data-area="Sân nhà"' in r.text and 'class="q-zone" data-area="Hông nhà"' in r.text
    assert 'q-bill-area">Hông nhà<' in r.text                    # hoá đơn ghi rõ khu của bàn đang chọn
    assert f"/img/{img}?w=96" in r.text                          # danh sách món dùng ảnh thu nhỏ
