"""Bộ test tự động (pytest). Chạy:  pip install -r requirements.txt -r requirements-dev.txt && pytest -q

Mỗi lần chạy dùng thư mục dữ liệu tạm, KHÔNG đụng tới data/ thật.
"""
import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="cafe-test-")
os.environ["DATA_DIR"] = _TMP
os.environ["ADMIN_PIN"] = "482913"          # PIN mạnh: test PIN yếu tự tạo riêng
os.environ.pop("ALLOW_WEAK_PIN", None)
os.environ["TZ"] = "Asia/Ho_Chi_Minh"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import itertools  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlmodel import Session, select  # noqa: E402

from app import auth  # noqa: E402
from app.db import engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Category, DiningTable, Item, User  # noqa: E402

_seq = itertools.count(1)


@pytest.fixture(scope="session", autouse=True)
def _app_started():
    with TestClient(app):   # chạy lifespan: tạo DB + tài khoản admin
        yield


def new_client() -> TestClient:
    return TestClient(app, follow_redirects=False)


def make_user(role: str, pin: str = "7391", perms: list[str] | None = None, name: str | None = None) -> User:
    n = next(_seq)
    plist = perms if perms is not None else auth.ROLES[role][1]
    with Session(engine) as s:
        u = User(name=name or f"NV{n}", username=f"{role}{n}", pin_hash=auth.hash_pin(pin),
                 role=role, perms=",".join(plist))
        s.add(u)
        s.commit()
        s.refresh(u)
        return u


def login(user: User, pin: str = "7391") -> TestClient:
    c = new_client()
    r = c.post("/login", data={"uid": user.id, "pin": pin})
    assert r.status_code == 303, r.text
    return c


@pytest.fixture
def admin() -> TestClient:
    with Session(engine) as s:
        u = s.exec(select(User).where(User.username == "admin")).one()
    return login(u, "482913")


@pytest.fixture
def cashier() -> TestClient:
    return login(make_user("thu_ngan"))


@pytest.fixture
def waiter() -> TestClient:
    return login(make_user("order"))


@pytest.fixture
def table() -> DiningTable:
    with Session(engine) as s:
        t = DiningTable(name=f"T{next(_seq)}")
        s.add(t)
        s.commit()
        s.refresh(t)
        return t


@pytest.fixture
def item() -> Item:
    with Session(engine) as s:
        c = s.exec(select(Category)).first()
        if c is None:
            c = Category(name="Test")
            s.add(c)
            s.flush()
        it = Item(name=f"Món {next(_seq)}", price=50_000, category_id=c.id)
        s.add(it)
        s.commit()
        s.refresh(it)
        return it


def open_order(client: TestClient, table: DiningTable, item: Item, qty: int = 2):
    """Gọi `qty` phần `item` ở `table` rồi gửi pha chế. Trả về Order."""
    from app.models import Order
    for _ in range(qty):
        r = client.post(f"/t/{table.id}/add/{item.id}", headers={"HX-Request": "true"})
        assert r.status_code == 200, r.text
    client.post(f"/t/{table.id}/send", headers={"HX-Request": "true"})
    with Session(engine) as s:
        return s.exec(select(Order).where(Order.table_id == table.id, Order.status == "open")).one()


def get_order(order_id: int):
    from app.models import Order
    with Session(engine) as s:
        return s.get(Order, order_id)
