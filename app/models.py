from datetime import datetime
from typing import Optional

from pydantic import NaiveDatetime
from sqlmodel import Field, Relationship, SQLModel

# Quán 1 nơi: lưu giờ địa phương (TZ=Asia/Ho_Chi_Minh), không timezone cho đơn giản


class Category(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    sort: int = 0
    items: list["Item"] = Relationship(back_populates="category")


class Item(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    price: int  # VND
    category_id: Optional[int] = Field(default=None, foreign_key="category.id")
    active: bool = True
    image: str = ""        # tên file trong data/images
    description: str = ""  # mô tả ngắn hiện trên thực đơn cho khách
    deleted: bool = False  # đã xoá nhưng còn trong hoá đơn cũ -> ẩn khỏi mọi danh sách
    sort: int = 0
    category: Optional[Category] = Relationship(back_populates="items")


class DiningTable(SQLModel, table=True):
    __tablename__ = "dining_table"
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    area: str = "Trong nhà"
    deleted: bool = False  # đã xoá nhưng còn hoá đơn cũ -> ẩn, giữ tên cho báo cáo
    sort: int = 0


class Order(SQLModel, table=True):
    """Một hoá đơn. status: open -> paid | cancelled"""
    id: Optional[int] = Field(default=None, primary_key=True)
    table_id: Optional[int] = Field(default=None, foreign_key="dining_table.id", index=True)
    status: str = Field(default="open", index=True)
    created_at: NaiveDatetime = Field(default_factory=datetime.now)
    paid_at: Optional[NaiveDatetime] = Field(default=None, index=True)
    discount: int = 0
    total: int = 0  # chốt khi thanh toán
    payment_method: Optional[str] = None  # cash | transfer
    note: str = ""
    # ai mở / ai thu tiền — lưu cả tên để báo cáo không đổi khi sửa/xoá nhân viên
    created_by: Optional[int] = None
    created_by_name: str = ""
    paid_by: Optional[int] = None
    paid_by_name: str = ""
    lines: list["OrderLine"] = Relationship(back_populates="order")


class OrderLine(SQLModel, table=True):
    """Một dòng món. Giá & tên được chụp lại lúc gọi để sửa menu không làm sai hoá đơn cũ.
    bar_status: new (chưa gửi) -> sent (đã gửi quầy) -> done (pha xong)"""
    __tablename__ = "order_line"
    id: Optional[int] = Field(default=None, primary_key=True)
    order_id: int = Field(foreign_key="order.id", index=True)
    item_id: int = Field(foreign_key="item.id")
    item_name: str
    unit_price: int
    qty: int = 1
    note: str = ""
    bar_status: str = Field(default="new", index=True)
    created_at: NaiveDatetime = Field(default_factory=datetime.now)
    order: Optional[Order] = Relationship(back_populates="lines")

    @property
    def amount(self) -> int:
        return self.unit_price * self.qty


class User(SQLModel, table=True):
    """Nhân viên. perms = chuỗi các quyền cách nhau dấu phẩy (xem auth.PERMS)."""
    __tablename__ = "app_user"
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    username: str = Field(index=True, unique=True)
    pin_hash: str
    pw_hash: str = ""   # mật khẩu đăng nhập từ xa (qua Internet); rỗng = không được đăng nhập từ xa
    tours: str = ""     # các hướng dẫn từng bước đã xem, cách nhau dấu phẩy (quay,order,pay)
    role: str = "custom"
    perms: str = ""
    active: bool = True
    created_at: NaiveDatetime = Field(default_factory=datetime.now)

    @property
    def perm_set(self) -> set[str]:
        return {p for p in self.perms.split(",") if p}
