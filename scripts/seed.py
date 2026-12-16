"""Tạo dữ liệu mẫu: python -m scripts.seed  (chỉ chạy khi DB còn trống)."""
from sqlmodel import Session, select

from app.db import engine, init_db
from app.models import Category, DiningTable, Item

MENU = {
    "Cà phê": [("Cà phê đen", 20000), ("Cà phê sữa", 25000), ("Bạc xỉu", 28000), ("Cold brew", 35000)],
    "Trà": [("Trà đào cam sả", 35000), ("Trà vải", 35000), ("Trà tắc", 20000)],
    "Sinh tố / Nước ép": [("Nước cam", 30000), ("Sinh tố bơ", 40000)],
    "Khác": [("Nước suối", 10000), ("Bánh mì que", 15000)],
}


def main():
    init_db()
    with Session(engine) as s:
        if s.exec(select(Item)).first():
            print("DB đã có dữ liệu, bỏ qua seed.")
            return
        for i, (cat, items) in enumerate(MENU.items()):
            c = Category(name=cat, sort=i)
            s.add(c)
            s.flush()
            for j, (name, price) in enumerate(items):
                s.add(Item(name=name, price=price, category_id=c.id, sort=j))
        for n in range(1, 9):
            s.add(DiningTable(name=str(n), area="Trong nhà", sort=n))
        for n in ("S1", "S2", "S3"):
            s.add(DiningTable(name=n, area="Sân vườn", sort=100))
        s.add(DiningTable(name="Mang về", area="Mang về", sort=999))
        s.commit()
        print("Đã tạo menu mẫu + 12 bàn.")


if __name__ == "__main__":
    main()
