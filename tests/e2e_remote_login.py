# E2E đăng nhập từ xa bằng mật khẩu (giả lập Cloudflare bằng header Cf-Connecting-IP). DB cần admin(PIN 1234) + hanh(PIN 1111), chưa có mật khẩu.
from playwright.sync_api import sync_playwright
B='http://127.0.0.1:8765'
G={'Cf-Connecting-IP':'1.1.1.1','X-Forwarded-Proto':'https'}
def remote_login(b, user, pw, ip='1.1.1.1'):
    pg=b.new_context(extra_http_headers={**G,'Cf-Connecting-IP':ip}).new_page()
    pg.goto(B+'/login'); pg.fill('input[name=username]',user); pg.fill('input[name=password]',pw)
    pg.get_by_role('button', name='Đăng nhập').click(); pg.wait_for_load_state('networkidle'); return pg
def local_login(b, uid, pin):
    pg=b.new_page(); pg.goto(B+f'/login?u={uid}')
    for k in pin: pg.locator('.key', has_text=k).first.click()
    pg.locator('.key.ok').click(); pg.wait_for_load_state('networkidle'); return pg
with sync_playwright() as p:
    b=p.chromium.launch()
    g=b.new_context(extra_http_headers=G).new_page(); g.goto(B+'/login')
    print('1. /login từ xa: ô mật khẩu =', g.locator('input[name=password]').count(), '| bàn phím PIN =', g.locator('.key').count(), '| thẻ tên =', g.locator('.who-card').count())
    pg=remote_login(b,'admin','1234'); print('2. admin dùng PIN đăng nhập từ xa ->', pg.locator('.err').inner_text())
    a=local_login(b,1,'1234'); print('3. admin đăng nhập ở quán bằng PIN ->', a.url.replace(B,''))
    a.goto(B+'/users?edit=1'); a.fill('input[name=password]','abc123')
    print('4. mật khẩu ngắn: trình duyệt chặn =', not a.eval_on_selector('input[name=password]','e=>e.checkValidity()'))
    a.evaluate("document.querySelector('input[name=password]').removeAttribute('minlength')")
    a.locator('#user-form button.pay').click(); a.wait_for_load_state('networkidle')
    print('   bỏ chặn trình duyệt, server vẫn chặn ->', a.locator('.err').inner_text())
    for pw,label in [('12345678901','toàn số'),('Cafe2026BaTo','hợp lệ')]:
        a.goto(B+'/users?edit=1'); a.fill('input[name=password]',pw); a.locator('#user-form button.pay').click(); a.wait_for_load_state('networkidle')
        print(f'4. đặt mật khẩu {label:8} ->', (a.locator('.err').all_inner_texts() or a.locator('.ok-msg').all_inner_texts())[0])
    print('   cảnh báo tên dễ đoán:', a.locator('.warn-msg').inner_text()[:60], '…')
    print('   badge Từ xa:', a.locator('.staff-row', has_text='Chủ quán').locator('.pchip.remote').count())
    r=remote_login(b,'admin','Cafe2026BaTo'); print('5. admin + mật khẩu từ xa ->', r.url.replace(B,''), '| cookie secure:', [c['secure'] for c in r.context.cookies() if c['name']=='cafe_session'])
    h=remote_login(b,'hanh','1111'); print('6. Hạnh (chưa cấp mật khẩu) ->', h.locator('.err').inner_text())
    # đổi PIN ở quán -> phiên từ xa cũ hết hạn
    a.goto(B+'/users?edit=1'); a.fill('input[name=pin]','246810'); a.locator('#user-form button.pay').click(); a.wait_for_load_state('networkidle')
    r.goto(B+'/report'); print('7. đổi PIN -> phiên từ xa cũ ->', r.url.replace(B,'').split('?')[0])
    a.goto(B+'/report'); print('   phiên của chính người đổi (ở quán) vẫn giữ ->', a.url.replace(B,''))
    # /me đổi mật khẩu
    a.goto(B+'/me'); a.fill('form[action="/me/password"] input[name=pin]','0000'); a.fill('form[action="/me/password"] input[name=new]','Moi2026caphe'); a.fill('form[action="/me/password"] input[name=new2]','Moi2026caphe')
    a.locator('form[action="/me/password"] button').click(); a.wait_for_load_state('networkidle'); print('8. /me đổi mật khẩu sai PIN ->', a.locator('.err').inner_text())
    a.fill('form[action="/me/password"] input[name=pin]','246810'); a.fill('form[action="/me/password"] input[name=new]','Moi2026caphe'); a.fill('form[action="/me/password"] input[name=new2]','Moi2026caphe')
    a.locator('form[action="/me/password"] button').click(); a.wait_for_load_state('networkidle'); print('   đúng PIN ->', a.locator('.ok-msg').inner_text())
    print('   mật khẩu cũ ->', remote_login(b,'admin','Cafe2026BaTo').locator('.err').inner_text(), '| mới ->', remote_login(b,'admin','Moi2026caphe').url.replace(B,''))
    # tắt đăng nhập từ xa
    a.goto(B+'/users?edit=1'); a.check('input[name=no_remote]'); a.locator('#user-form button.pay').click(); a.wait_for_load_state('networkidle')
    print('9. tắt từ xa ->', remote_login(b,'admin','Moi2026caphe').locator('.err').inner_text())
    x=None
    for i in range(11): x=remote_login(b,'admin','sai'+str(i), ip='9.9.9.9')
    print('10. 11 lần sai từ 1 IP ->', x.locator('.err').inner_text())
    m=b.new_context(viewport={'width':390,'height':844}, device_scale_factor=2, extra_http_headers=G).new_page(); m.goto(B+'/login'); m.screenshot(path='/tmp/pw_login_m.png')
    a.goto(B+'/users?edit=2'); a.set_viewport_size({'width':1280,'height':900}); a.screenshot(path='/tmp/pw_users.png')
    b.close()
