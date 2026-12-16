#!/usr/bin/env bash
# Xoá toàn bộ hoá đơn (dữ liệu bán hàng) của MỘT quán, thường dùng để dọn bản demo.
# Chạy trên máy chủ Docker:   sudo bash scripts/xoa-du-lieu-ban-hang.sh <tên-container>
# Ví dụ:                      sudo bash scripts/xoa-du-lieu-ban-hang.sh cafechat
#
# - Bắt buộc ghi tên container và gõ lại tên đó để xác nhận: không thể xoá nhầm quán khác.
# - Tự sao lưu trước khi xoá (bản "Trước khi xoá dữ liệu" trong trang Sao lưu của app).
# - Giữ nguyên thực đơn, bàn, nhân viên, cài đặt, ảnh, các bản sao lưu.
# - Không có nút nào trong app làm việc này: chỉ ai SSH được vào máy chủ mới xoá được.
set -euo pipefail

C="${1:-}"
if [[ -z "$C" ]]; then
  echo "Cách dùng: sudo bash $0 <tên-container>"
  echo "Các container Cafe POS đang chạy:"
  docker ps --format '  {{.Names}}  ({{.Image}})' | grep -i -E 'cafe|pos' || echo "  (không thấy)"
  exit 1
fi

if ! docker ps --format '{{.Names}}' | grep -qx "$C"; then
  echo "Không thấy container đang chạy tên '$C'. Xem tên bằng: docker ps"
  exit 1
fi

if ! docker exec "$C" python -c "import app.maintenance" 2>/dev/null; then
  echo "Container '$C' đang chạy bản cũ (chưa có app/maintenance.py)."
  echo "Build lại image từ code mới rồi Update stack, sau đó chạy lại script này."
  exit 1
fi

echo "Container: $C"
echo -n "Hiện có: "
docker exec "$C" python -m app.maintenance dem
echo
echo "Sẽ XOÁ toàn bộ hoá đơn và doanh thu của '$C' (có sao lưu trước)."
echo "Giữ nguyên: thực đơn, bàn, nhân viên, cài đặt, ảnh."
read -r -p "Gõ lại tên container để xác nhận ($C): " CONFIRM
if [[ "$CONFIRM" != "$C" ]]; then
  echo "Không khớp. Huỷ, không xoá gì."
  exit 1
fi

read -r -p "Xoá luôn nhật ký thao tác? [c/K] (mặc định: không) " AUDIT
ARGS=(xoa-ban-hang --yes)
if [[ "${AUDIT,,}" == "c" || "${AUDIT,,}" == "co" || "${AUDIT,,}" == "y" ]]; then
  ARGS+=(--ca-nhat-ky)
fi

docker exec "$C" python -m app.maintenance "${ARGS[@]}"
echo -n "Còn lại: "
docker exec "$C" python -m app.maintenance dem
echo "Xong. Tải lại trang trên trình duyệt để thấy số liệu mới."
