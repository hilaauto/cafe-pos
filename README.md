# Cafe POS — quản lý quán cafe (FastAPI + HTMX + SQLite, 1 container)

Phần mềm bán hàng cho quán cafe gia đình 2–3 thiết bị: sơ đồ bàn, gọi món, màn pha chế realtime, màn Quầy một người, tính tiền kèm QR VietQR, in hoá đơn LAN/trình duyệt, báo cáo + Excel, phân quyền nhân viên, nhật ký thao tác, sao lưu tự động (kể cả sang thư mục mạng), cài như app (PWA). Chạy trong mạng LAN của quán, **mất Internet vẫn bán được**.

> **Dùng tự do, không hỗ trợ.** Dự án cá nhân, viết cho quán nhà mình và chia sẻ cho ai cần. Không nhận cài đặt, không hỗ trợ qua tin nhắn/điện thoại, không bảo đảm chạy đúng cho mọi trường hợp. Lỗi chức năng: mở Issue (có thể không được trả lời). Lỗi bảo mật: xem [SECURITY.md](SECURITY.md).

**Giấy phép:** [AGPL-3.0](LICENSE). Bạn được dùng, sửa, cài cho quán khác, kể cả có thu phí cài đặt. Nếu bạn sửa mã nguồn rồi cho người khác dùng (kể cả qua mạng), bạn phải công khai mã nguồn đã sửa theo cùng giấy phép.

## Chạy nhanh trên Docker host (Proxmox/Portainer)

```bash
cp .env.example .env          # chỉ cần ADMIN_PIN; thông tin quán nhập trong app (Cài đặt quán)
docker compose up -d --build
docker exec cafe-pos python -m scripts.seed   # (tuỳ chọn) menu mẫu + 12 bàn
```

Mở `http://<IP-host>:8088` trên tablet/điện thoại (cùng Wi-Fi). Mở bằng tên miền `https://` (Cloudflare Tunnel) thì cài được như app (PWA): trang **Tổng quan** có nút **Cài app**; iPhone dùng Safari → Chia sẻ → Thêm vào MH chính. Mở bằng `http://IP` chỉ tạo được lối tắt.

Portainer: Stacks → Add stack → Repository/Upload, dán `compose.yaml`, khai báo biến môi trường như `.env`.

## Chạy dev trên Windows (không Docker)

```powershell
python -m venv .venv; .venv\Scripts\activate
pip install -r requirements.txt
python -m scripts.seed
uvicorn app.main:app --reload --port 8000
```

## Màn hình

| URL | Dùng cho |
|---|---|
| `/` | Sơ đồ bàn: bàn trống / đang có khách, tạm tính, số món chưa gửi |
| `/t/{id}` | Order tại bàn: chọn món, ghi chú, +/−, gửi pha chế, chuyển/gộp bàn, thanh toán |
| `/bar` | Màn quầy pha chế: realtime (SSE), có chuông, đánh dấu "Xong", món chờ quá 10 phút thì viền đỏ |
| `/menu` | Thêm/sửa món, giá, nhóm, ẩn món hết hàng, thêm bàn |
| `/report` | Doanh thu ngày/tháng/quý/năm, so cùng kỳ, theo nhân viên, nút **Xuất Excel** |
| `/users` | Nhân viên & phân quyền theo từng chức năng |
| `/settings` | **Cài đặt quán**: logo, tên, địa chỉ, SĐT, giới thiệu, địa chỉ thực đơn khách, Wi-Fi, ngân hàng (VietQR), máy in + In thử. Lần đầu chủ quán đăng nhập sẽ được đưa vào đây |
| `/login` | Chạm tên → nhập PIN (bàn phím số to cho tablet) |
| `/thuc-don` | **Thực đơn cho khách** (công khai, không cần đăng nhập): ảnh, mô tả, giá, Wi-Fi |
| `/menu/qr` | In mã QR dẫn tới thực đơn khách, 1–8 thẻ / trang A4 |

## Ảnh món & thực đơn cho khách

- Thực đơn → chạm ô ảnh của món → chụp bằng camera tablet/điện thoại hoặc chọn ảnh. Server tự xoay đúng chiều, cắt vuông, nén còn ~100 KB (800×800 JPEG), lưu ở `data/images/` (trong volume).
- `/thuc-don` chỉ hiện món đang bán, theo nhóm; khách điện thoại cần mở được địa chỉ của máy chủ:
  - **Cùng Wi-Fi quán**: đặt `PUBLIC_MENU_URL=http://<IP-LAN-host>:8088`. IP Tailscale (100.x) khách KHÔNG vào được.
  - **Qua Internet (Cloudflare Tunnel)**: đặt `PUBLIC_MENU_URL=https://<tên-miền>`. Truy cập bằng tên miền đó (hoặc request có header `Cf-Connecting-IP`):
    - `/` → thực đơn (khách).
    - `/login` → **tên đăng nhập + mật khẩu từ xa** (không dùng PIN, không hiện danh sách nhân viên). Chỉ người được chủ quán cấp mật khẩu (≥10 ký tự, có chữ và số) mới đăng nhập từ xa được.
    - Báo lỗi chung "Sai tên đăng nhập hoặc mật khẩu"; khoá theo tài khoản (5 lần/5 phút) và theo IP (10 lần/15 phút); cookie `Secure`.
    - Đổi PIN hoặc mật khẩu → mọi phiên đăng nhập cũ (cả từ xa) hết hiệu lực.
    - Nội bộ (IP/Tailscale) vẫn chạm tên + PIN như cũ.

## Đăng nhập & phân quyền

- **PIN yếu:** tài khoản có quyền Quản trị mà còn dùng PIN dễ đoán (1234, 0000, 1111, 123456…) sẽ bị chuyển thẳng tới trang đổi PIN sau khi đăng nhập và không dùng được chức năng nào khác cho tới khi đổi. Không đặt lại được PIN yếu cho tài khoản quản trị. Dev/test: đặt `ALLOW_WEAK_PIN=1` để tắt.
- **Giảm giá:** thu ngân chỉ giảm tối đa `Cài đặt → Giảm giá tối đa (%)` của tạm tính (mặc định 20%). Người có quyền Quản trị giảm được tới hết tạm tính. Vượt trần thì bị chặn và ghi vào Nhật ký ("Bị chặn: giảm giá quá mức"). Hình thức thanh toán chỉ nhận `cash` hoặc `transfer`.
- Lần chạy đầu app tự tạo tài khoản **Chủ quán** (`admin`) với PIN = `ADMIN_PIN` (mặc định 1234). Đổi ngay sau khi vào.
- 8 quyền: Sơ đồ bàn & gọi món · Thu tiền · Huỷ & xoá món đã gửi · Quầy pha chế · Thực đơn & bàn · Xem doanh thu · Xuất Excel · Nhân viên & phân quyền.
- Vai trò mẫu (Chủ quán, Quản lý ca, Thu ngân, Phục vụ, Pha chế) chỉ để tick nhanh; có thể chỉnh từng quyền cho từng người.
- Kiểm tra quyền ở **server** (middleware `app/auth.py`, bảng `RULES`), không chỉ ẩn nút. Gọi thẳng API vẫn bị chặn.
- Sai PIN 5 lần → khoá tài khoản 5 phút. Đổi PIN → phiên đăng nhập cũ ở các máy khác tự hết hạn.
- Luôn phải còn ít nhất 1 tài khoản đang hoạt động có quyền "Nhân viên & phân quyền".
- Hoá đơn lưu **người mở bàn** và **người thu tiền**; bill in có dòng "Thu ngan".

## Xuất Excel

`/report/export?p=day|month|quarter|year&d=YYYY-MM-DD` → 6 sheet: Tổng quan · Theo thời gian (kèm biểu đồ) · Món bán · Nhân viên · Hoá đơn · Chi tiết món. Bảng là Excel Table (lọc/sắp xếp sẵn), dòng Tổng dùng `SUBTOTAL` nên lọc vẫn đúng. Cả năm ~6.000 hoá đơn xuất trong ~3 giây.

## Luồng dữ liệu

- `order` (hoá đơn) có `status`: `open` → `paid` | `cancelled`. Mỗi bàn tối đa 1 hoá đơn `open`.
- `order_line` **chụp lại tên + giá lúc gọi món**, nên đổi giá menu không làm sai hoá đơn cũ.
- `bar_status` của từng món: `new` (chưa gửi) → `sent` (đang pha) → `done`.

## Máy in

Cài trong app: **Cài đặt → Máy in hoá đơn** (có ảnh xem trước bill).
- **Máy in mạng LAN** (Xprinter, Epson TM, Gprinter… cổng 9100): bill in **có dấu tiếng Việt + logo** bằng ảnh raster (lệnh ESC/POS `GS v 0`, chạy trên hầu hết máy in nhiệt, không cần font Việt trong máy). Máy in đời rất cũ: chọn kiểu "Không dấu".
- **In qua trình duyệt**: cho máy POS cầm tay Android có máy in liền (Sunmi, iMin…) hoặc máy in USB/Bluetooth: app mở trang bill khổ 58/80 mm và tự gọi hộp thoại In. Máy không có dịch vụ in thì cài app RawBT.
- Phiếu tạm tính có **mã VietQR tạo tại chỗ** (không cần Internet), phiếu pha chế chữ to, in lại hoá đơn (ghi nhật ký), mở két tiền khi thu tiền mặt.
- In chạy nền trong hàng đợi, thử lại 1 lần; máy in tắt/hết giấy **không chặn** bán hàng — lỗi ghi vào Nhật ký.
- Font in: `app/fonts/` (Be Vietnam Pro, SIL OFL).

## Nhật ký

- **Thao tác nhân viên** (`/logs`, quyền Quản trị): đăng nhập/sai PIN, gửi pha chế, huỷ món đã gửi, huỷ hoá đơn, chuyển bàn, thu tiền + giảm giá, in tạm tính/in lại, đổi giá món, sửa nhân viên, cài đặt, xuất Excel. Lọc theo ngày/nhân viên/loại, xuất Excel. Giữ 400 ngày (bảng `audit_log`).
- **Log hệ thống**: `data/logs/app.log` trong volume (xoay vòng 5 MB × 10), mỗi request có mã `rid`; trang lỗi 500 hiện mã này để tra. Xem/tải ngay trong app (Nhật ký → Log hệ thống) hoặc `docker logs cafe-pos`. Mức log: biến `LOG_LEVEL`.

## Sao lưu

```bash
# crontab -e trên host Docker: 23:15 hằng ngày, đẩy sang thư mục Nextcloud, giữ 30 bản
15 23 * * * /opt/cafe-pos/scripts/backup.sh /mnt/nextcloud/cafe-backup >> /var/log/cafe-backup.log 2>&1
```

Khôi phục: dừng container, `gunzip` bản backup thành `data/cafe.db`, chạy lại.

**Quan trọng:** bản sao lưu tạo trong app (menu Sao lưu, và tự động mỗi đêm) nằm trong `data/backups`, tức **cùng volume với dữ liệu thật**. Mất ổ đĩa hoặc xoá volume là mất cả hai. Vì vậy bật **Gửi kèm sang thư mục chia sẻ qua mạng** trong trang Sao lưu (SMB `\\IP\share\thư-mục` của Windows/NAS, hoặc thư mục đã mount `/mnt/...`; khác mạng thì dùng IP Tailscale), hoặc cron `backup.sh` đẩy sang Nextcloud/NAS. Mỗi tháng thử khôi phục một bản sang máy thử (nút **Lấy về và khôi phục**) để chắc chắn dùng được. Bản sao lưu không chứa `secret.key`, nên sau khi khôi phục mọi người đăng nhập lại một lần.

### Xoá dữ liệu bán hàng (dọn bản demo)
Không có nút trong app, cố ý để chỉ người SSH được vào máy chủ mới làm được. Trên máy chủ, trong thư mục code:

```bash
sudo bash scripts/xoa-du-lieu-ban-hang.sh cafechat     # tên container của quán cần dọn
```

Script in số hoá đơn hiện có, bắt gõ lại tên container, tự sao lưu (bản "Trước khi xoá dữ liệu" trong trang Sao lưu), xoá hoá đơn + dòng món, hỏi có xoá nhật ký không (mặc định không). Thực đơn, bàn, nhân viên, cài đặt giữ nguyên. Lỡ tay: trang Sao lưu → khôi phục bản "Trước khi xoá dữ liệu".

## Chạy test tự động

```powershell
pip install -r requirements.txt -r requirements-dev.txt
pytest -q
```

Test (41 test) dùng thư mục dữ liệu tạm, không đụng tới `data/` thật. Phủ: thanh toán, giảm giá và trần giảm giá, huỷ hoá đơn, phân quyền (cả gọi thẳng API), khoá PIN, PIN yếu, báo cáo ngày/tháng và file Excel, sao lưu/khôi phục (kèm file zip độc hại), gửi sao lưu sang thư mục và lấy về, QR chuyển khoản tạo tại chỗ, IP sau proxy, cài app (PWA) và trang Tổng quan, đổi PIN lần đầu. Các file `tests/e2e_*.py` là kịch bản Playwright chạy tay để xem giao diện; cần `ALLOW_WEAK_PIN=1` khi chạy vì chúng đăng nhập bằng PIN 1234.

## Lưu ý vận hành

- Giữ **1 worker** uvicorn: SQLite và bộ phát SSE trong bộ nhớ chỉ đúng với 1 process.
- Host và router nên cắm UPS. App chạy trong LAN nên mất internet vẫn bán được (chỉ ảnh QR VietQR cần internet ở thiết bị hiển thị).
- Không mở cổng 8088 ra Internet. Nếu cần xem từ xa, dùng Tailscale/WireGuard hoặc Cloudflare Tunnel (xem mục Đăng nhập từ xa).
- Chế độ "khách/từ xa" nhận diện bằng tên miền công khai hoặc header `Cf-Connecting-IP` (có header là bị hạn chế hơn, nên giả header không lợi gì). IP để khoá đăng nhập chỉ lấy từ header khi request đến từ proxy tin cậy (`TRUSTED_PROXIES`, mặc định mạng Docker `172.16.0.0/12` và localhost, tức container cloudflared); máy trong LAN gọi thẳng cổng 8088 bị tính theo IP thật, không giả được để né khoá. Mạng Docker dùng dải khác thì đặt biến `TRUSTED_PROXIES`.
#   c a f e - p o s 
 
 