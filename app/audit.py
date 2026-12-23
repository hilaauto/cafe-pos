"""Nhật ký thao tác (audit log): ai làm gì, lúc nào, ở máy nào.

Ghi riêng một phiên DB (commit độc lập) để nhật ký vẫn còn kể cả khi thao tác chính lỗi sau đó.
Chỉ ghi các việc có ý nghĩa kiểm soát (thu tiền, huỷ, giảm giá, in lại, sửa giá, đăng nhập…),
không ghi từng lần chạm món để nhật ký gọn, dễ đọc.
"""
import logging
from datetime import datetime, timedelta
from typing import Optional

from fastapi import Request
from pydantic import NaiveDatetime
from sqlalchemy import delete
from sqlmodel import Field, Session, SQLModel

log = logging.getLogger("audit")

KEEP_DAYS = 400  # giữ hơn 1 năm để đối chiếu cùng kỳ năm trước

# mã -> (nhãn, mức, nhóm). mức: info | warn | danger
ACTIONS: dict[str, tuple[str, str, str]] = {
    "login": ("Đăng nhập", "info", "auth"),
    "login_fail": ("Đăng nhập sai", "warn", "auth"),
    "login_locked": ("Bị khoá do sai nhiều lần", "danger", "auth"),
    "logout": ("Đăng xuất", "info", "auth"),
    "pin_change": ("Đổi PIN", "info", "auth"),
    "pw_change": ("Đổi mật khẩu từ xa", "info", "auth"),
    "order_send": ("Gửi pha chế", "info", "order"),
    "line_cancel": ("Huỷ món đã gửi", "danger", "order"),
    "order_move": ("Chuyển / gộp bàn", "info", "order"),
    "order_cancel": ("Huỷ hoá đơn", "danger", "order"),
    "order_pay": ("Thu tiền", "info", "order"),
    "order_discount": ("Thu tiền có giảm giá", "warn", "order"),
    "discount_denied": ("Bị chặn: giảm giá quá mức", "warn", "order"),
    "prebill": ("In phiếu tạm tính", "info", "print"),
    "bill_reprint": ("In lại hoá đơn", "warn", "print"),
    "print_error": ("Lỗi máy in", "warn", "print"),
    "item_create": ("Thêm món", "info", "menu"),
    "item_update": ("Sửa món", "info", "menu"),
    "item_price": ("Đổi giá món", "warn", "menu"),
    "item_delete": ("Xoá món", "warn", "menu"),
    "category_create": ("Thêm nhóm món", "info", "menu"),
    "category_update": ("Sửa nhóm món", "info", "menu"),
    "category_delete": ("Xoá nhóm món", "warn", "menu"),
    "table_create": ("Thêm bàn", "info", "menu"),
    "table_update": ("Sửa bàn", "info", "menu"),
    "table_delete": ("Xoá bàn", "warn", "menu"),
    "user_save": ("Lưu nhân viên", "warn", "admin"),
    "user_delete": ("Xoá nhân viên", "danger", "admin"),
    "sales_wipe": ("Xoá dữ liệu bán hàng", "danger", "admin"),
    "settings_save": ("Lưu cài đặt quán", "warn", "admin"),
    "report_export": ("Xuất Excel doanh thu", "info", "admin"),
    "backup_create": ("Tạo bản sao lưu", "info", "admin"),
    "backup_download": ("Tải bản sao lưu về", "warn", "admin"),
    "backup_upload": ("Tải lên bản sao lưu", "warn", "admin"),
    "backup_delete": ("Xoá bản sao lưu", "warn", "admin"),
    "backup_restore": ("Khôi phục dữ liệu", "danger", "admin"),
    "backup_settings": ("Đổi lịch sao lưu tự động", "info", "admin"),
    "backup_remote": ("Gửi bản sao lưu ra thư mục mạng", "info", "admin"),
    "backup_remote_fail": ("Gửi sao lưu ra thư mục mạng lỗi", "danger", "admin"),
    "backup_remote_settings": ("Đổi thư mục mạng sao lưu", "warn", "admin"),
    "backup_cloud": ("Gửi bản sao lưu lên cloud", "info", "admin"),
    "backup_cloud_fail": ("Gửi sao lưu lên cloud lỗi", "danger", "admin"),
    "backup_cloud_settings": ("Đổi kết nối cloud sao lưu", "warn", "admin"),
    "backup_cloud_fetch": ("Lấy bản sao lưu từ cloud", "warn", "admin"),
    "backup_remote_fetch": ("Lấy bản sao lưu từ thư mục mạng", "warn", "admin"),
}

GROUPS = {"": "Tất cả", "alert": "Cần chú ý", "order": "Bán hàng", "print": "In ấn",
          "menu": "Thực đơn", "auth": "Đăng nhập", "admin": "Quản trị"}


class AuditLog(SQLModel, table=True):
    __tablename__ = "audit_log"
    id: Optional[int] = Field(default=None, primary_key=True)
    at: NaiveDatetime = Field(default_factory=datetime.now, index=True)
    user_id: Optional[int] = Field(default=None, index=True)
    user_name: str = ""
    action: str = Field(index=True)
    target: str = ""   # Bàn 5 / HĐ #123 / món Cà phê sữa …
    detail: str = ""
    amount: int = 0    # số tiền liên quan (để lọc/tổng hợp)
    ip: str = ""

    @property
    def label(self) -> str:
        return ACTIONS.get(self.action, (self.action, "info", ""))[0]

    @property
    def level(self) -> str:
        return ACTIONS.get(self.action, ("", "info", ""))[1]


def record(request: Optional[Request], action: str, target: str = "", detail: str = "", amount: int = 0,
           user=None, user_name: str = "") -> None:
    """Ghi 1 dòng nhật ký. Không bao giờ làm hỏng thao tác chính nếu ghi lỗi."""
    from .db import engine
    try:
        u = user or (getattr(request.state, "user", None) if request is not None else None)
        ip = ""
        if request is not None:
            from .auth import client_ip
            ip = client_ip(request)
        row = AuditLog(action=action, target=target[:120], detail=detail[:500], amount=int(amount or 0), ip=ip,
                       user_id=getattr(u, "id", None), user_name=user_name or getattr(u, "name", "") or "")
        label, level = ACTIONS.get(action, (action, "info", ""))[:2]
        msg = (row.user_name or "-", label, row.target, row.detail, "| " + f"{row.amount:,}".replace(",", ".") + "đ" if row.amount else "")
        with Session(engine) as s:
            s.add(row)
            s.commit()
        log.log(logging.WARNING if level == "danger" else logging.INFO, "%s | %s | %s | %s %s", *msg)
    except Exception:  # noqa: BLE001
        log.exception("Không ghi được nhật ký %s", action)


def purge_old() -> int:
    from .db import engine
    with Session(engine) as s:
        res = s.execute(delete(AuditLog).where(AuditLog.at < datetime.now() - timedelta(days=KEEP_DAYS)))
        s.commit()
        return res.rowcount or 0
