"""Sao lưu gửi kèm sang thư mục mạng. Dùng đường dẫn cục bộ (/...) để không cần máy chủ SMB."""
import tempfile
from types import SimpleNamespace

import pytest

from app import backup, remote_backup as rb


def _cfg(path, keep="3"):
    return SimpleNamespace(REMOTE_BACKUP="1", REMOTE_PATH=path, REMOTE_USER="", REMOTE_PASS="", REMOTE_KEEP=keep)


def test_phan_tich_duong_dan():
    t = rb.parse(r"\\192.168.1.10\Backup\CafePOS\may1")
    assert (t.kind, t.server, t.share, t.folder, t.port) == ("smb", "192.168.1.10", "Backup", "CafePOS\\may1", 445)
    t = rb.parse("//nas:4445/share")
    assert (t.server, t.port, t.share, t.folder) == ("nas", 4445, "share", "")
    assert rb.parse("/mnt/nas/cafe").kind == "local"
    for bad in ["abc", r"\\server", r"C:\backup"]:
        with pytest.raises(rb.RemoteError):
            rb.parse(bad)


def test_gui_giu_dung_so_ban_va_lay_ve_khoi_phuc():
    root = tempfile.mkdtemp(prefix="cafe-share-")
    S = _cfg(f"{root}/cafe")
    assert "thành công" in rb.test(S)
    names = []
    for _ in range(4):
        b = backup.create("manual")
        names.append(b.name)
        rb.push(S, b)
    remote = [r["name"] for r in rb.list_remote(S)]
    assert remote == sorted(names, reverse=True)[:3]            # chỉ giữ 3 bản mới nhất
    backup.delete(names[-1])                                    # mất bản trên máy chủ
    p = rb.fetch(S, names[-1])                                  # lấy lại từ thư mục mạng
    assert p.exists() and backup.validate(p)


def test_loi_gui_khong_lam_hong_sao_luu_tren_may():
    from sqlmodel import Session
    from app.db import engine
    from app.settings import S
    with Session(engine) as s:
        S.save(s, {"REMOTE_BACKUP": "1", "REMOTE_PATH": "/khong-co-thu-muc-nay/cafe"})
    try:
        b = backup.create("manual")
        err = rb.after_backup(S, b)                             # không ném lỗi, trả về thông báo
        assert err and b.path.exists()
        assert S.REMOTE_LAST.startswith("err|")                 # trang Sao lưu hiện lần gửi lỗi
    finally:
        with Session(engine) as s:
            S.save(s, {"REMOTE_BACKUP": "", "REMOTE_PATH": "", "REMOTE_LAST": ""})


def test_ten_file_la_bi_tu_choi_khi_lay_ve():
    with pytest.raises(rb.RemoteError):
        rb.fetch(_cfg("/tmp"), "../../etc/passwd")
