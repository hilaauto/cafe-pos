#!/usr/bin/env bash
# Sao lưu Cafe POS: DB (sao lưu nóng, an toàn khi app đang chạy) + ảnh món/logo. Giữ 30 bản DB gần nhất.
# Dùng:  ./backup.sh /duong/dan/thu-muc-sao-luu   [ten-container, mặc định cafe-pos]
# Cron:  15 23 * * *  /opt/cafe-pos/scripts/backup.sh /srv/backup/cafe >> /var/log/cafe-backup.log 2>&1
set -euo pipefail
DEST="${1:?Cần thư mục đích, VD /srv/backup/cafe}"
CT="${2:-cafe-pos}"
STAMP=$(date +%Y%m%d_%H%M)
mkdir -p "$DEST"

docker exec "$CT" sqlite3 /app/data/cafe.db ".backup '/app/data/_snap.db'"
docker cp "$CT:/app/data/_snap.db" "$DEST/cafe_$STAMP.db"
docker exec "$CT" rm -f /app/data/_snap.db
gzip -f "$DEST/cafe_$STAMP.db"

# ảnh món + logo (ít thay đổi -> giữ 1 bản mới nhất)
docker exec "$CT" tar -C /app/data -cf - images | gzip > "$DEST/images_latest.tar.gz"

ls -1t "$DEST"/cafe_*.db.gz | tail -n +31 | xargs -r rm --
echo "$(date '+%F %T') OK -> $DEST/cafe_$STAMP.db.gz"
