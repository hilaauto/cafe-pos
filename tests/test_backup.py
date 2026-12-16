"""Sao lưu và khôi phục."""
import zipfile

import pytest
from sqlmodel import Session, select

from app import backup
from app.db import engine
from app.models import Category, Item


def test_sao_luu_roi_khoi_phuc_lay_lai_mon_da_xoa():
    with Session(engine) as s:
        cat = Category(name="BK")
        s.add(cat)
        s.flush()
        s.add(Item(name="Món cần giữ", price=12_345, category_id=cat.id))
        s.commit()
    b = backup.create("manual")
    assert b.path.exists() and b.meta["items"] >= 1
    with Session(engine) as s:                     # lỡ tay xoá món
        for it in s.exec(select(Item).where(Item.name == "Món cần giữ")).all():
            s.delete(it)
        s.commit()
    backup.restore(b.path)
    with Session(engine) as s:
        got = s.exec(select(Item).where(Item.name == "Món cần giữ")).all()
    assert len(got) == 1 and got[0].price == 12_345
    assert any(x.kind == "pre-restore" for x in backup.list_backups())     # luôn có bản an toàn trước khi khôi phục


def test_tu_choi_file_khong_phai_ban_sao_luu(tmp_path):
    bad = tmp_path / "x.zip"
    bad.write_bytes(b"khong phai zip")
    with pytest.raises(backup.BackupError):
        backup.validate(bad)
    nodb = tmp_path / "y.zip"
    with zipfile.ZipFile(nodb, "w") as z:
        z.writestr("readme.txt", "x")
    with pytest.raises(backup.BackupError):
        backup.validate(nodb)


def test_tu_choi_zip_co_duong_dan_nguy_hiem(tmp_path):
    b = backup.create("manual")
    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(b.path) as src, zipfile.ZipFile(evil, "w") as z:
        z.writestr("cafe.db", src.read("cafe.db"))
        z.writestr("../../etc/evil", "x")
    with pytest.raises(backup.BackupError):
        backup.validate(evil)
