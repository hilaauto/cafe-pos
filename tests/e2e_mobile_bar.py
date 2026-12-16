# E2E thanh dưới đáy điện thoại (Gửi pha chế / Thu tiền). Cần dữ liệu demo: tài khoản id=1 PIN 123456.
from playwright.sync_api import sync_playwright
B='http://127.0.0.1:8765'
def login(ctx, uid, pin):
    pg=ctx.new_page(); pg.goto(B+f'/login?u={uid}')
    for k in pin: pg.locator('.key', has_text=k).first.click()
    pg.locator('.key.ok').click(); pg.wait_for_load_state('networkidle'); return pg
with sync_playwright() as p:
    b=p.chromium.launch()
    for w,h in [(390,844),(360,740)]:
        pg=login(b.new_context(viewport={'width':w,'height':h}, device_scale_factor=2, locale='vi-VN', has_touch=True, is_mobile=True),1,'123456')
        pg.goto(B+'/t/1'); pg.wait_for_timeout(300)
        pg.locator('.dish', has_text='Trà vải').tap(); pg.wait_for_timeout(300)
        pg.locator('.dish', has_text='Nước cam').tap(); pg.wait_for_timeout(300)
        pg.locator('.dish', has_text='Bánh mì que').tap(); pg.wait_for_timeout(400)
        send=pg.locator('.tk-peek .pk-btn.send'); pay=pg.locator('.tk-peek .pk-btn.pay')
        print(f'[{w}px] nút gửi thấy={send.is_visible()} số món chờ={send.inner_text().strip()} | nút thu tiền thấy={pay.is_visible()}')
        pg.screenshot(path=f'/tmp/m_{w}_a.png')
        send.tap(); pg.wait_for_timeout(500)
        print(f'   bấm Gửi trên thanh -> nút gửi bị mờ: {pg.locator(".tk-peek .pk-btn.send").is_disabled()} | phiếu vẫn thu gọn: {"ticket-open" not in pg.evaluate("document.body.className")}')
        pg.locator('.tk-peek-sum').tap(); pg.wait_for_timeout(500)
        print(f'   chạm tên bàn -> mở phiếu: {"ticket-open" in pg.evaluate("document.body.className")}, thấy dòng món: {pg.locator(".tk-line").first.is_visible()}')
        pg.screenshot(path=f'/tmp/m_{w}_b.png')
        pg.locator('.tk-peek-sum').tap(); pg.wait_for_timeout(400)
        pg.locator('.tk-peek .pk-btn.pay').tap(); pg.wait_for_timeout(600)
        print(f'   bấm Thu tiền trên thanh -> hộp thanh toán: {pg.locator(".pay-sheet").is_visible()}')
        pg.screenshot(path=f'/tmp/m_{w}_c.png')
    # thu ngân? phục vụ không có quyền thu tiền: dùng Tuyết? tạo Lan order-only
    b.close()
