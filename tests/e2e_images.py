# E2E ảnh món + thực đơn khách + QR. Cần ảnh mẫu p0..p4.jpg và fake.jpg trong /tmp/pics
from playwright.sync_api import sync_playwright
from PIL import Image
import io
B='http://127.0.0.1:8765'
with sync_playwright() as p:
    b=p.chromium.launch(); ctx=b.new_context(viewport={'width':1280,'height':800}); pg=ctx.new_page()
    pg.goto(B+'/login?u=1')
    for k in '1234': pg.locator('.key', has_text=k).first.click()
    pg.locator('.key.ok').click(); pg.wait_for_url(B+'/')
    pg.goto(B+'/menu')
    # tải ảnh cho 5 món đầu (ảnh 0 chụp dọc có EXIF xoay)
    for i in range(5):
        pg.locator('.ml-item').nth(i).locator('input[type=file]').set_input_files(f'/tmp/pics/p{i}.jpg'); pg.wait_for_timeout(700)
    srcs=[pg.locator('.ml-item').nth(i).locator('img').get_attribute('src') for i in range(5)]
    print('1. ảnh đã gắn:', sum(1 for s in srcs if s), '/5')
    r=pg.request.get(B+srcs[0]); im=Image.open(io.BytesIO(r.body()))
    print('   ảnh 0:', im.size, f'{len(r.body())//1024}KB', '| cache:', r.headers.get('cache-control'))
    # ảnh 3000x4000 có EXIF xoay -> sau xử lý: vuông 800, nền phần trên là màu nâu đậm (đúng chiều)
    # file không phải ảnh
    pg.locator('.ml-item').nth(6).locator('input[type=file]').set_input_files('/tmp/pics/fake.jpg'); pg.wait_for_timeout(600)
    print('2. file lỗi ->', pg.locator('.toast').inner_text())
    # mô tả
    row=pg.locator('.ml-item').nth(1); row.locator('input[name=description]').fill('Phin truyền thống, sữa đặc'); row.get_by_role('button', name='Lưu').click(); pg.wait_for_timeout(500)
    print('3. lưu mô tả:', pg.locator('.ml-item').nth(1).locator('input[name=description]').input_value())
    # thêm món mới kèm ảnh
    pg.fill('form[action="/menu/item"] input[name=name]','Cà phê muối'); pg.fill('form[action="/menu/item"] input[name=price]','32000')
    pg.fill('form[action="/menu/item"] input[name=description]','Kem muối béo nhẹ, đánh tay'); pg.set_input_files('form[action="/menu/item"] input[name=image]','/tmp/pics/p2.jpg')
    pg.locator('form[action="/menu/item"] button.pay').click(); pg.wait_for_load_state('networkidle')
    new=pg.locator('.ml-item', has=pg.locator('input[value="Cà phê muối"]'))
    print('4. món mới có ảnh:', new.locator('img').count()==1)
    pg.screenshot(path='/tmp/i_menu.png')
    # xoá ảnh
    pg.on('dialog', lambda d: d.accept())
    pg.locator('.ml-item').nth(4).locator('.ph-del').click(); pg.wait_for_timeout(600)
    print('5. xoá ảnh món 5 ->', pg.locator('.ml-item').nth(4).locator('.ph').count()==1)
    pg.goto(B+'/t/1'); pg.wait_for_timeout(500); print('6. màn gọi món: tile có ảnh =', pg.locator('.dish.has-img').count()); pg.screenshot(path='/tmp/i_order.png')
    pg.goto(B+'/menu/qr'); print('7. trang QR, svg:', pg.locator('.qr-code svg').count(), '| url:', pg.locator('.qr-tools b').first.inner_text())
    pg.screenshot(path='/tmp/i_qr.png', full_page=True)
    # khách: không đăng nhập
    guest=b.new_context(viewport={'width':390,'height':844}, device_scale_factor=2).new_page()
    guest.goto(B+'/thuc-don'); print('8. khách mở /thuc-don:', guest.locator('h1').inner_text(), '| nhóm:', guest.locator('.pm-nav a').all_inner_texts(), '| món:', guest.locator('.pm-item').count())
    guest.screenshot(path='/tmp/i_pm_m.png')
    guest.locator('.pm-nav a', has_text='Trà').click(); guest.wait_for_timeout(800); guest.screenshot(path='/tmp/i_pm_m2.png')
    guest.goto(B+'/'); print('9. khách mở trang quản lý ->', guest.url.replace(B,''))
    r=guest.request.get(B+'/menu/qr'); print('   khách mở /menu/qr ->', 'chặn' if '/login' in r.url else 'LỌT')
    wide=b.new_page(viewport={'width':1280,'height':900}); wide.goto(B+'/thuc-don'); wide.screenshot(path='/tmp/i_pm_wide.png')
    b.close()
