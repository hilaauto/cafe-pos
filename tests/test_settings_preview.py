"""Ô xem trước ảnh nền/logo không được gọi URL.createObjectURL trong onchange inline
(trong thuộc tính onchange, `URL` là document.URL -> lỗi, mất ô chọn file)."""
import re


def test_khong_dung_url_trong_onchange(admin):
    html = admin.get("/settings").text
    for handler in re.findall(r'onchange="([^"]*)"', html):
        assert "URL." not in handler, handler
    assert 'name="bg_image"' in html and "previewBg(this)" in html
