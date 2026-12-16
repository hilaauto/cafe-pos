# E2E phân quyền: ALLOW_WEAK_PIN=1 uvicorn app.main:app --port 8765 (DB mới, đã seed) rồi chạy file này. Cần: pip install playwright openpyxl && playwright install chromium
from playwright.sync_api import sync_playwright, expect
import openpyxl, io
B='http://127.0.0.1:8765'
def login(pg, name, pin):
    pg.goto(B+'/logout'); pg.locator('.who-card', has_text=name).click()
    for k in pin: pg.locator('.key', has_text=k).first.click()
    pg.locator('.key.ok').click(); pg.wait_for_url(lambda u: '/login' not in u); pg.wait_for_load_state('networkidle')
def nav(pg): return pg.locator('nav.rail a span').all_inner_texts()

with sync_playwright() as p:
    b=p.chromium.launch(); pg=b.new_page(viewport={'width':1280,'height':800}, accept_downloads=True)
    pg.goto(B+'/'); print('0. chưa đăng nhập ->', pg.url.replace(B,''))
    pg.screenshot(path='/tmp/a_login.png')
    login(pg,'Chủ quán','1234'); print('1. admin vào', pg.url.replace(B,''), '| menu:', nav(pg))

    # admin tạo 3 nhân viên bằng vai trò mẫu
    for name,user,pin,role in [('Lan','lan','1111','order'),('Hoa','hoa','2222','thu_ngan'),('Minh','minh','3333','pha_che')]:
        pg.goto(B+'/users'); pg.fill('input[name=name]',name); pg.fill('input[name=username]',user); pg.fill('input[name=pin]',pin)
        pg.select_option('#role', role); pg.locator('#user-form button.pay').click(); pg.wait_for_load_state('networkidle')
    print('2. đã tạo:', pg.locator('.ok-msg').inner_text(), '| tổng NV:', pg.locator('.staff-row').count())
    pg.goto(B+'/users?edit=2'); pg.screenshot(path='/tmp/a_users.png')

    # Lan - phục vụ
    login(pg,'Lan','1111'); print('3. Lan vào', pg.url.replace(B,''), '| menu:', nav(pg))
    pg.locator('a.tbl').first.click(); pg.wait_for_timeout(500)
    pg.get_by_role('button',name='Bạc xỉu').click(); pg.wait_for_timeout(300)
    pg.get_by_role('button',name='Gửi pha chế').click(); pg.wait_for_timeout(400)
    print('   nút thanh toán:', pg.locator('.tk-actions .btn').nth(1).inner_text(), '| nút huỷ HĐ:', pg.locator('text=Huỷ hoá đơn').count())
    pg.locator('.tl-qty button').first.click(); pg.wait_for_timeout(500)
    print('   bớt món đã gửi ->', pg.locator('.toast').inner_text()); pg.screenshot(path='/tmp/a_lan.png')
    r=pg.request.post(B+'/t/1/pay', form={'method':'cash'}, headers={'HX-Request':'true'})
    print('   gọi thẳng API thu tiền ->', 'BỊ CHẶN' if 'quyền' in r.text() else 'LỌT!!!')
    pg.goto(B+'/report'); print('   mở /report ->', pg.locator('h1').inner_text(), '| http', )
    pg.screenshot(path='/tmp/a_403.png')

    # Minh - pha chế
    login(pg,'Minh','3333'); print('4. Minh vào', pg.url.replace(B,''), '| menu:', nav(pg))
    pg.wait_for_timeout(800); print('   thấy món:', pg.locator('.bl-name').all_inner_texts())
    pg.get_by_role('button',name='Xong').click(); pg.wait_for_timeout(500)
    pg.goto(B+'/'); print('   mở sơ đồ bàn ->', pg.locator('h1').inner_text())

    # Hoa - thu ngân
    login(pg,'Hoa','2222'); print('5. Hoa vào', pg.url.replace(B,''), '| menu:', nav(pg))
    pg.goto(B+'/t/1'); pg.get_by_role('button',name='Thanh toán').click(); pg.wait_for_timeout(400)
    pg.get_by_role('button',name='Thu tiền mặt').click(); pg.wait_for_timeout(700)
    print('   thu xong, về', pg.url.replace(B,''))

    # sai PIN 5 lần -> khoá
    pg.goto(B+'/logout')
    for i in range(6):
        pg.goto(B+'/login?u=2'); pg.locator('.key', has_text='9').first.click(); pg.locator('.key', has_text='9').first.click()
        pg.locator('.key', has_text='9').first.click(); pg.locator('.key', has_text='9').first.click(); pg.locator('.key.ok').click(); pg.wait_for_load_state('networkidle')
    print('6. sai PIN 6 lần ->', pg.locator('.err').inner_text())

    # admin: báo cáo + Excel + không tự khoá được mình
    login(pg,'Chủ quán','1234')
    pg.goto(B+'/report'); print('7. NV thu:', pg.locator('.panel', has_text='Theo người thu').locator('tr').all_inner_texts()[1:])
    with pg.expect_download() as dl: pg.get_by_role('link', name='Xuất Excel').click()
    d=dl.value; data=open(d.path(),'rb').read(); print('8. tải về:', d.suggested_filename, len(data),'bytes')
    wb=openpyxl.load_workbook(io.BytesIO(data)); print('   sheet:', wb.sheetnames)
    ws=wb['Hoá đơn']; print('   dòng HĐ:', [[c.value for c in r] for r in ws.iter_rows(min_row=2, max_row=3)])
    pg.goto(B+'/users?edit=1'); pg.locator('input[name=perm_nhan_vien]').uncheck(); pg.locator('#user-form button.pay').click(); pg.wait_for_load_state('networkidle')
    print('9. admin tự bỏ quyền quản trị ->', pg.locator('.err').inner_text())
    pg.screenshot(path='/tmp/a_report.png')
    m=b.new_page(viewport={'width':390,'height':844}); m.goto(B+'/login'); m.screenshot(path='/tmp/a_login_m.png')
    m.goto(B+'/login?u=3'); m.screenshot(path='/tmp/a_pin_m.png')
    b.close()
