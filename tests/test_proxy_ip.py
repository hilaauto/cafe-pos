"""Header IP của proxy (Cf-Connecting-IP) chỉ được tin khi request đến từ proxy tin cậy."""
from types import SimpleNamespace

from app import auth


def _req(peer: str, **headers):
    return SimpleNamespace(client=SimpleNamespace(host=peer),
                           headers={k.lower().replace("_", "-"): v for k, v in headers.items()})


def test_header_tin_khi_den_tu_container_cloudflared():
    assert auth.client_ip(_req("172.20.0.5", cf_connecting_ip="1.2.3.4")) == "1.2.3.4"
    assert auth.client_ip(_req("127.0.0.1", x_forwarded_for="5.6.7.8, 10.0.0.1")) == "5.6.7.8"


def test_may_trong_lan_khong_gia_duoc_ip():
    # máy 192.168.x gọi thẳng cổng 8088 kèm header giả: app dùng IP thật của máy đó
    assert auth.client_ip(_req("192.168.1.23", cf_connecting_ip="9.9.9.9")) == "192.168.1.23"
    assert auth.client_ip(_req("10.133.3.68", x_forwarded_for="9.9.9.9")) == "10.133.3.68"


def test_khong_co_header_dung_ip_ket_noi():
    assert auth.client_ip(_req("172.20.0.5")) == "172.20.0.5"
    assert auth.client_ip(_req("testclient", cf_connecting_ip="1.1.1.1")) == "testclient"
