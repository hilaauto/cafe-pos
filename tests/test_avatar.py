from app import ui


def test_initial_lay_chu_cua_ten_goi():
    assert ui.initial("Đặng Hữu Hồng Đạm") == "Đ"
    assert ui.initial("Nguyễn Thị Lan") == "L"
    assert ui.initial("  admin ") == "A"
    assert ui.initial("") == "?" and ui.initial(None) == "?"


def test_mau_co_dinh_va_hop_le():
    a = ui.avatar_class("Nguyễn Thị Lan")
    assert a == ui.avatar_class("nguyễn  thị lan")  # không phụ thuộc hoa/thường, khoảng trắng
    assert a.startswith("av") and 0 <= int(a[2:]) < ui.AVATAR_COLORS


def test_trang_nhan_vien_hien_avatar_mau(admin, cashier):
    r = admin.get("/users")
    assert r.status_code == 200
    assert 'class="avatar av' in r.text
