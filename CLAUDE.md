# CLAUDE.md — hướng dẫn cho Claude Code khi làm tiếp dự án này

## Bối cảnh
POS cho 1 quán cafe gia đình (2–3 thiết bị: tablet order, màn quầy pha chế, điện thoại chủ quán).
Người dùng cuối không rành công nghệ, nên **ưu tiên thao tác ít bước, nút to, không lỗi**.
Chủ dự án là kỹ sư IT: trả lời bằng tiếng Việt, đi thẳng vào việc.

## Stack (KHÔNG đổi nếu chưa được yêu cầu)
- FastAPI + SQLModel + SQLite (WAL), 1 process uvicorn
- Jinja2 + HTMX 2 (file `app/static/htmx.min.js`, không dùng CDN vì phải chạy được khi mất internet)
- Không dùng React/Vue/Node build. JS chỉ viết inline nhỏ trong template.
- Realtime: SSE `/events` + `app/events.py` (pub/sub trong bộ nhớ)

## Phân quyền (app/auth.py)
- Thêm route mới → thêm quy tắc vào `RULES` (regex đường dẫn → quyền). Route không khớp quy tắc nào chỉ người có `nhan_vien` vào được.
- Thêm quyền mới → thêm vào `PERMS`, `PERM_SHORT`, và các `ROLES` phù hợp.
- Template nhận sẵn `me` (User) và `perms` (set) qua `render()`; chỉ dùng để ẩn/hiện, việc chặn thật nằm ở middleware.
- Báo cáo: tính trong `app/reports.py` (`build_report`), trang web và Excel dùng chung — sửa số liệu ở đó, không tính lại trong route.

## Trang công khai
- `auth.PUBLIC` = các đường dẫn không cần đăng nhập: `/login /logout /static/ /health /thuc-don /img/`. Không thêm gì có dữ liệu nội bộ vào đây.
- Ảnh món: `app/images.py` (Pillow) — luôn đi qua `save_item_image`, không lưu file người dùng gửi nguyên trạng.
- Chế độ khách: `auth.is_guest()` = Host trùng `PUBLIC_HOST` (từ `PUBLIC_MENU_URL`) hoặc có header `Cf-Connecting-IP`. Khách: `/` chưa đăng nhập → `/thuc-don`; `/login` không lộ danh sách tên (bỏ qua `?u=`), phải gõ username + **mật khẩu từ xa** (`User.pw_hash`, PBKDF2 600k vòng); PIN không dùng được từ Internet; có khoá theo IP (`ip_locked_for`). Cookie ký kèm `cred_tag` (PIN+mật khẩu) → đổi một trong hai là phiên cũ hết hạn. Đăng nhập rồi thì dùng app theo quyền như nội bộ.

## Cài đặt quán (app/settings.py)
- Thông tin quán lưu bảng `app_setting` (key/value), đọc qua `S.<KEY>` (Python) / `cfg.<KEY>` (template). Env cùng tên chỉ là mặc định.
- Thêm cài đặt mới: thêm vào `FIELDS` + `_DEFAULTS`, rồi thêm ô nhập trong `templates/settings.html`. KHÔNG đọc `config.SHOP_*` trực tiếp nữa.
- `S.save()` tự nạp lại cache (1 process). Logo: `images.save_logo` (PNG nền trong suốt, khung 512px).

## Quy ước
- Tiền là `int` VND, hiển thị qua filter `|vnd`.
- Thời gian lưu giờ địa phương, kiểu `NaiveDatetime` (pydantic). Container đặt `TZ=Asia/Ho_Chi_Minh`.
- Route HTMX trả về partial trong `templates/partials/`. Hành động cần chuyển trang thì trả header `HX-Redirect`.
- Thay đổi gì ảnh hưởng đến quầy pha chế thì gọi `events.publish("bar")`.
- In ấn: dựng nội dung bằng `receipt.build_*_doc()` (1 lần) → `printing.submit()` (hàng đợi nền, LAN) hoặc trang `/print/order/{id}` (trình duyệt). Không gọi máy in trực tiếp trong request.
- Thao tác nhạy cảm (tiền, huỷ, giá, quyền, cài đặt) phải gọi `audit.record(request, "<mã>", target, detail, amount)`; mã mới thêm vào `audit.ACTIONS`.
- Đổi schema: bảng mới → `create_all` tự tạo. Cột mới trên bảng cũ → thêm vào `_ADD_COLUMNS` trong `app/db.py` (chỉ ADD COLUMN, có DEFAULT). **Không** xoá DB thật. Khi thay đổi phức tạp hơn thì chuyển sang Alembic.

## Bảo mật & tiền (đã làm, đừng làm ngược)
- Giảm giá: `discount_cap()` trong `main.py`. Thu ngân bị giới hạn theo `MAX_DISCOUNT_PCT` (Cài đặt), quản trị tới hết tạm tính, mọi trường hợp không âm. Vượt trần → chặn + audit `discount_denied`. `method` chỉ nhận `PAY_METHODS`.
- PIN yếu: `auth.needs_pin_change()` + middleware ép về `/me?must=1` với tài khoản có quyền `nhan_vien`. `config.ALLOW_WEAK_PIN` chỉ để dev/test.
- Sửa logic tiền, quyền, sao lưu → **chạy `pytest -q` trước khi xong** và thêm test cho hành vi mới.
- **Chủ dự án yêu cầu: test xong mới bảo merge/pull.** Mọi thay đổi có giao diện phải chạy lại đúng thao tác người dùng trên trình duyệt thật (Playwright: bấm, chọn file, Lưu, F5 kiểm tra đã lưu), không chỉ test gọi thẳng API — lỗi ảnh nền v5.6 lọt qua vì test chỉ POST thẳng.

## Chạy & kiểm tra
```bash
python -m scripts.seed
uvicorn app.main:app --reload --port 8000
```
Tự động: `pip install -r requirements-dev.txt && pytest -q` (75 test, dùng DB tạm). Thủ công, sau mỗi thay đổi giao diện: chạy lại luồng bàn → thêm món → gửi pha chế → /bar "Xong" → thanh toán → /report.

## Backlog (giai đoạn 2, làm theo thứ tự)
1. Sửa hoá đơn đã thu (đổi hình thức TT, hoàn tiền) — quyền riêng + nhật ký ai sửa gì
2. Topping/size (bảng `item_option`), giá cộng thêm
3. Kho nguyên liệu + định lượng (recipe) → trừ kho khi bán
4. Ca làm việc: mở ca, chốt ca, đối soát tiền mặt
5. Khách thân thiết theo SĐT, tích điểm
6. Alembic migration (pytest cho thanh toán, giảm giá, báo cáo, phân quyền, sao lưu đã có trong `tests/`)
7. Tách `app/main.py` (1.200+ dòng, ~60 route) thành các router: `routes/tables.py`, `routes/admin.py`, `routes/backup.py`… Làm khi đã có test bao quanh, mỗi lần tách một nhóm rồi chạy `pytest`.

## Tình trạng hiện tại
- Bản: `cafe-pos-build_v5` = bản đầy đủ (Quầy một người, Tổng quan, cài app PWA, sao lưu gửi sang thư mục mạng `remote_backup.py`) gộp với v4 (trần giảm giá, PIN yếu, kiểm tra hình thức thanh toán, pytest).
- v5 thêm: QR chuyển khoản trong hộp thanh toán tạo tại chỗ (`receipt.vietqr_payload` + segno, chỉ dùng img.vietqr.io khi mã ngân hàng không ra BIN); `auth.client_ip` chỉ tin header proxy khi peer thuộc `config.TRUSTED_PROXIES`; trang `/me?must=1` chỉ hiện ô đổi PIN; đổi PIN lần đầu xong vào thẳng `/settings?first=1`.
- v5.1: xoá hẳn nhân viên (`POST /users/{id}/delete`): chỉ khi đã khoá, không tự xoá mình, không xoá Quản trị cuối; hoá đơn/nhật ký giữ tên vì lưu `paid_by_name`/`user_name`.
- v5.2: xoá dữ liệu bán hàng chỉ bằng dòng lệnh (`scripts/xoa-du-lieu-ban-hang.sh` → `python -m app.maintenance`), sao lưu kind `pre-wipe` trước, audit `sales_wipe`. **Không** thêm route/nút web cho việc này (chủ dự án đã quyết định, vì lý do an toàn).
- v5.3: màn Quầy vẽ bàn thu nhỏ chia theo khu (`.q-zone`/`.q-plan`/`.q-tbl` + `.q-top`), tiêu đề hoá đơn kèm tên khu; danh sách món có ảnh thu nhỏ `/img/<tên>?w=96|192` (`images.thumb_path`, lưu `data/images/thumbs/`, không đưa vào sao lưu, xoá kèm ảnh gốc). Khu có chữ "mang" (Mang về/Mang đi) vẽ ô nét đứt, vẫn hiện tên bàn.
- v5.4: hướng dẫn từng bước (tour) ở 3 màn: Quầy (`quay`), gọi món tại bàn (`order`), hộp tính tiền (`pay`). Bước khai báo bằng `<script type="application/json" data-tour="khoá">` ngay trong template; bộ chạy viết inline trong `base.html` (`window.Tour`, không thư viện). Tự hiện 1 lần/nhân viên, lưu `User.tours` qua `POST /me/tour/{khoá}` (khoá phải có trong `TOURS` ở main.py); nút "? Hướng dẫn" góc trái dưới (điện thoại: nút tròn "?" góc phải, trên thanh menu) để xem lại; trang Tài khoản có "Xem lại hướng dẫn từ đầu" (`POST /me/tours/reset`). Bước nào không thấy trên màn (thiếu quyền, chưa bật QR/máy in, phiếu bàn đang đóng trên điện thoại) thì tự bỏ qua. **Đổi giao diện 3 màn này thì sửa luôn selector trong data-tour.** Không viết chữ `</script>` trong JS inline (có test chặn).
- v5.5: trang Thực đơn sửa được nhóm món (tên, thứ tự) và bàn (tên, khu, thứ tự); **xoá** nhóm/bàn/món chỉ cho quyền Quản trị (`RULES`: `^/menu/(item|category|table)/\d+/delete$` → `nhan_vien`). Nhóm còn món không xoá được. Bàn đang có khách, món đang trong hoá đơn mở không xoá được. Bàn/món đã có hoá đơn cũ thì chỉ ẩn (`deleted=True`), hoá đơn và báo cáo cũ giữ nguyên tên; chưa từng dùng thì xoá hẳn. Danh sách bàn lấy qua `_tables(s)` (bỏ bàn đã xoá). Audit: `category_update/delete`, `table_update/delete`, `item_delete`.
- v5.6: Cài đặt → Giao diện: 5 bộ màu (`settings.THEMES`: xanh, nau, hong, bien, toi) áp qua `<html data-theme>` + biến CSS trong `app.css` (`[data-theme=...]`). **Màu mới viết bằng biến** (`--paper`, `--paper-2`, `--line`, `--ink`, `--muted`, `--enamel(-2)`, `--rail`, `--rail-ink`, `--rail-muted`, `--chair`), không viết mã màu cứng; vàng/đỏ (có khách, trễ, huỷ) giữ nguyên mọi bộ màu. Ảnh nền `BG_IMAGE` (`images.save_background`: cạnh dài 1600px, JPEG 78%, tên `bg_xxxxxxxx.jpg`) chỉ hiện ở màn đăng nhập (`body.has-bg` khi chưa đăng nhập) và đầu thực đơn khách; màn bán hàng giữ nền trơn. Xem trước ảnh dùng hàm `previewBg` (không gọi `URL.createObjectURL` trong onchange inline: ở đó `URL` là `document.URL`, có test chặn).
- v5.7: sao lưu lên Nextcloud (WebDAV, mật khẩu ứng dụng) và Google Drive (mã thiết bị, quyền `drive.file`) trong `app/cloud_backup.py`. Đăng nhập cloud nằm ở `data/cloud.json` (0600), **không** đưa vào DB, log, audit hay file sao lưu; `REMOTE_PASS` bị gỡ khỏi bản sao lưu (`manifest.clean`), bản tạo trước v5.7 không được gửi lên cloud. Mỗi stack một thư mục: kết nối vào thư mục đã có bản thì `hold`, chờ chủ quán xác nhận. Lỗi gửi thì `scheduler` thử lại sau 1 giờ. Test dùng máy chủ giả `tests/fake_cloud.py`.
- Đã biết, chưa làm: `main.py` chưa tách; forced-change chỉ bắt các PIN yếu trong danh sách `WEAK_PINS` (PIN kiểu 5555 chỉ bị chặn lúc đặt).

## Test giao diện
`tests/e2e_roles.py` (Playwright): chạy app ở cổng 8765 với DB mới seed, rồi `python tests/e2e_roles.py`.
Phủ: đăng nhập PIN, tạo nhân viên theo vai trò, chặn quyền (cả gọi thẳng API), pha chế, thu tiền, khoá PIN, Excel.
