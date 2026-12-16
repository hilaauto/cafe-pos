#!/usr/bin/env bash
# Chạy MỘT LẦN trên máy của quán mới, sau khi import VM mẫu.
# Tạo định danh riêng cho máy và khởi tạo Cafe POS trống với PIN chủ quán mới.
set -euo pipefail
cd /opt/cafe-pos
if docker volume ls -q | grep -q 'cafe-data$'; then
  echo "Máy này đã có dữ liệu Cafe POS. Dừng lại để không ghi đè."; exit 1
fi
read -rp 'Mã quán, viết liền không dấu (vd: caphe-anh-ba): ' SHOP
read -rp 'PIN chủ quán ban đầu (6 số): ' PIN
[[ "$PIN" =~ ^[0-9]{4,8}$ ]] || { echo "PIN phải là 4–8 chữ số."; exit 1; }

sudo hostnamectl set-hostname "pos-${SHOP}"
sudo ssh-keygen -A && sudo systemctl restart ssh   # khoá SSH riêng cho máy này
sed -i "s/ADMIN_PIN: \"[0-9]*\"/ADMIN_PIN: \"${PIN}\"/" compose.yaml
docker compose up -d                                # dùng image có sẵn, tạo volume trống + khoá phiên mới

for i in $(seq 1 20); do curl -fs http://127.0.0.1:8088/health >/dev/null && break; sleep 1; done
IP=$(hostname -I | awk '{print $1}')
echo
echo "Cafe POS đã chạy:  http://${IP}:8088"
echo "Đăng nhập Chủ quán bằng PIN ${PIN}, app sẽ tự mở trang Cài đặt quán."
echo "Nhớ đặt IP cố định cho máy này trên router của quán (DHCP reservation theo địa chỉ MAC):"
ip -br link | awk '$1!="lo" && $1 !~ /^(docker|br-|veth)/ {print "  " $1 "  MAC " $3}'
