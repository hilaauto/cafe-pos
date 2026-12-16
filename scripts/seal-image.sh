#!/usr/bin/env bash
# Dọn VM MẪU trước khi xuất OVF/OVA để nhân bản cho quán mới.
# XOÁ SẠCH dữ liệu quán (đơn, món, nhân viên, khoá phiên) và định danh máy.
# Chỉ chạy trên VM mẫu, KHÔNG BAO GIỜ chạy trên máy đang bán hàng.
set -euo pipefail
cd /opt/cafe-pos
echo "Máy: $(hostname). Lệnh này xoá toàn bộ dữ liệu Cafe POS trên máy này."
read -rp 'Gõ XOA để tiếp tục: ' ok
[ "$ok" = "XOA" ] || { echo "Đã huỷ."; exit 1; }

docker compose down -v                      # xoá container + volume (cafe.db, secret.key, ảnh, log)
docker image inspect cafe-pos:latest >/dev/null && echo "Giữ image cafe-pos:latest (quán mới không cần Internet để build)"
docker builder prune -af >/dev/null || true # bỏ cache build cho file VM nhỏ hơn

sudo rm -f /etc/ssh/ssh_host_*              # mỗi máy khách sẽ có khoá SSH riêng (first-setup.sh tạo lại)
sudo truncate -s 0 /etc/machine-id          # systemd tự sinh machine-id mới ở lần khởi động đầu
sudo rm -f /var/lib/dbus/machine-id
sudo cloud-init clean --logs 2>/dev/null || true
sudo journalctl --rotate >/dev/null && sudo journalctl --vacuum-time=1s >/dev/null
sudo rm -rf /tmp/* /var/tmp/*
rm -f ~/.bash_history; history -c
sudo fstrim -av >/dev/null 2>&1 || true     # giúp VMware "Compact" đĩa nhỏ lại
echo "Xong. Máy sẽ tắt. Sau đó trong VMware: Compact disk rồi File > Export to OVF."
sleep 3
sudo shutdown -h now
