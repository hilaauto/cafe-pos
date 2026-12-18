from sqlalchemy import event
from sqlmodel import Session, SQLModel, create_engine

from .config import DB_PATH

engine = create_engine(
    f"sqlite:///{DB_PATH}",
    connect_args={"check_same_thread": False, "timeout": 15},
)


@event.listens_for(engine, "connect")
def _sqlite_pragmas(dbapi_conn, _):
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")      # đọc/ghi song song
    cur.execute("PRAGMA synchronous=NORMAL")    # an toàn đủ dùng với WAL, nhanh hơn FULL
    cur.execute("PRAGMA foreign_keys=ON")
    cur.execute("PRAGMA busy_timeout=15000")
    cur.close()


# Migration tối giản: thêm cột mới vào bảng đã có (create_all không tự làm việc này).
# Chỉ THÊM cột, không bao giờ xoá/sửa -> an toàn cho DB đang chạy thật.
_ADD_COLUMNS = {
    "app_user": [("pw_hash", "VARCHAR NOT NULL DEFAULT ''"), ("tours", "VARCHAR NOT NULL DEFAULT ''")],
    "item": [("image", "VARCHAR NOT NULL DEFAULT ''"), ("description", "VARCHAR NOT NULL DEFAULT ''"),
             ("deleted", "BOOLEAN NOT NULL DEFAULT 0")],
    "dining_table": [("deleted", "BOOLEAN NOT NULL DEFAULT 0")],
    "order": [
        ("created_by", "INTEGER"), ("created_by_name", "VARCHAR NOT NULL DEFAULT ''"),
        ("paid_by", "INTEGER"), ("paid_by_name", "VARCHAR NOT NULL DEFAULT ''"),
    ],
}


def _migrate() -> None:
    with engine.begin() as conn:
        for table, cols in _ADD_COLUMNS.items():
            have = {r[1] for r in conn.exec_driver_sql(f'PRAGMA table_info("{table}")')}
            for name, ddl in cols:
                if name not in have:
                    conn.exec_driver_sql(f'ALTER TABLE "{table}" ADD COLUMN {name} {ddl}')


def init_db() -> None:
    from . import audit, models, settings  # noqa: F401  (đăng ký bảng)
    SQLModel.metadata.create_all(engine)
    _migrate()


def get_session():
    with Session(engine) as session:
        yield session
