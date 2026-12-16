#!/usr/bin/env bash
# Biến một máy Ubuntu Server 24.04 MỚI CÀI thành VM mẫu Cafe POS.
# Cách dùng (trên VM mới, có Internet), file cafe-pos-build.tar đặt cùng thư mục với script này:
#   sudo bash make-golden.sh
# Xong sẽ hỏi có dọn và tắt máy luôn (seal-image.sh) để xuất OVF hay không.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Chạy bằng sudo."; exit 1; }
HERE="$(cd "$(dirname "$0")" && pwd)"
TAR="${HERE}/cafe-pos-build.tar"
[ -f "$TAR" ] || TAR="$(ls "${HERE}"/../cafe-pos-build.tar 2>/dev/null || true)"
[ -f "$TAR" ] || { echo "Không thấy cafe-pos-build.tar cạnh script."; exit 1; }
ADMIN_USER="${SUDO_USER:-$(logname 2>/dev/null || echo root)}"
. /etc/os-release
[ "${VERSION_ID}" = "24.04" ] || echo "Cảnh báo: script viết cho Ubuntu 24.04, máy này là ${PRETTY_NAME}."

echo "== 1/6 Cập nhật hệ thống và cài gói"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get -yq upgrade
apt-get -yq install docker.io docker-compose-v2 open-vm-tools sqlite3 curl ufw unattended-upgrades
systemctl enable --now docker
usermod -aG docker "$ADMIN_USER"

echo "== 2/6 Giờ Việt Nam, tự vá bảo mật"
timedatectl set-timezone Asia/Ho_Chi_Minh
dpkg-reconfigure -f noninteractive unattended-upgrades

echo "== 3/6 Tường lửa: chỉ mở SSH và cổng app 8088"
ufw allow OpenSSH >/dev/null
ufw allow 8088/tcp >/dev/null
ufw --force enable >/dev/null

echo "== 4/6 Chép Cafe POS vào /opt/cafe-pos và build image"
mkdir -p /opt/cafe-pos
tar -xf "$TAR" -C /opt/cafe-pos
chmod +x /opt/cafe-pos/scripts/*.sh
chown -R "$ADMIN_USER":"$ADMIN_USER" /opt/cafe-pos
cd /opt/cafe-pos
docker compose build
docker image inspect cafe-pos:latest >/dev/null

echo "== 5/6 Màn hình đăng nhập của VM hiện sẵn địa chỉ app"
cat > /etc/issue <<'ISSUE'
Cafe POS  —  \n
Mo tren tablet:  http://\4:8088
Lan dau tren may quan moi: dang nhap roi chay  /opt/cafe-pos/scripts/first-setup.sh

ISSUE

echo "== 6/6 Sao lưu tự động 23:15 mỗi đêm (giữ 30 bản)"
mkdir -p /srv/backup/cafe
echo "15 23 * * * root /opt/cafe-pos/scripts/backup.sh /srv/backup/cafe >> /var/log/cafe-backup.log 2>&1" > /etc/cron.d/cafe-pos-backup

echo
echo "VM mẫu đã sẵn sàng. Image: $(docker image ls cafe-pos:latest --format '{{.Repository}}:{{.Tag}} {{.Size}}')"
read -rp "Dọn sạch và tắt máy ngay để xuất OVF? (c/k): " yn
if [ "$yn" = "c" ]; then
  bash /opt/cafe-pos/scripts/seal-image.sh
else
  echo "Khi sẵn sàng xuất: chạy /opt/cafe-pos/scripts/seal-image.sh"
fi
