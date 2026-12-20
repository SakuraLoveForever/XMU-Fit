"""Exercise notification setup through the real isolated browser bridge."""
import json, os, subprocess, sys, tempfile, time
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
from verify_web import child
ROOT=Path(__file__).resolve().parents[1]

def verify():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        address=Path(folder)/'address'
        env=dict(os.environ,LOCALAPPDATA=folder,TEMP=folder,TMP=folder,FITNESS_TEST_PATH=str(address))
        guard="""
import sys
def no_external(event,args):
    if event=='socket.connect' and isinstance(args[1],tuple) and args[1][0] not in ('127.0.0.1','::1','localhost'):
        raise RuntimeError('Only loopback is allowed')
sys.addaudithook(no_external)
"""
        proc=subprocess.Popen([sys.executable,'-B','-X','utf8','-u','-c',guard+child],cwd=ROOT,env=env,
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf8')
        try:
            for _ in range(200):
                if address.exists() and address.stat().st_size:break
                if proc.poll() is not None:raise RuntimeError(proc.stderr.read()[-1500:])
                time.sleep(.1)
            url=address.read_text()
            with sync_playwright() as pw:
                browser=pw.chromium.launch(channel='msedge',headless=True,args=['--no-proxy-server','--disable-background-networking'])
                for width,height in [(1080,800),(660,620),(1440,900)]:
                    ctx=browser.new_context(viewport=dict(width=width,height=height),reduced_motion='reduce')
                    ctx.route('**/*',lambda r:r.continue_() if r.request.url.startswith(url) else r.abort())
                    page=ctx.new_page();errors=[];requests=[]
                    page.on('pageerror',lambda e:errors.append(str(e)))
                    page.on('request',lambda r:requests.append(r.post_data_json) if r.url==url+'api/request' and r.method=='POST' else None)
                    def save(label):
                        with page.expect_response(lambda r:r.url==url+'api/request' and r.request.post_data_json.get('action')=='channels_save'):
                            page.get_by_role('button',name=label,exact=True).click()
                        expect(page.get_by_role('button',name=label,exact=True)).to_be_enabled()
                    page.goto(url)
                    page.get_by_role('button',name='系统设置',exact=True).click()
                    page.get_by_role('tab',name='通知渠道',exact=True).click()
                    email=page.locator('[data-provider="email"]');email.locator('summary').click()
                    server=page.locator('[data-provider="serverchan"]')
                    page.get_by_label('SMTP 服务器',exact=True).fill('smtp.example.test')
                    page.get_by_label('SMTP 端口',exact=True).fill('465')
                    page.get_by_label('SMTP 登录账号',exact=True).fill('fixture@example.test')
                    page.get_by_label('发件地址',exact=True).fill('fixture@example.test')
                    page.get_by_label('收件地址',exact=True).fill('recipient@example.test')
                    expect(email.locator('.notification-provider-status')).to_have_text('未配置')
                    expect(server.locator('.notification-provider-status')).to_have_text('未配置')
                    expect(email.get_by_role('switch',name='启用邮件通知',exact=True)).to_have_class('v-switch')
                    expect(server.get_by_role('switch',name='启用 Server 酱',exact=True,include_hidden=True)).to_have_class('v-switch')
                    expect(page.get_by_role('button',name='测试系统通知',exact=True)).to_be_visible()
                    password=page.get_by_label('SMTP 密码或授权码',exact=True)
                    password.fill('fixture-notification-password')
                    save('保存邮件')
                    expect(password).to_have_value('')
                    expect(password).to_have_attribute('placeholder','已保存，留空保留')
                    expect(email.locator('.notification-provider-status')).to_have_text('未启用')
                    server=page.locator('[data-provider="serverchan"]');server.locator('summary').click()
                    key=page.get_by_label('Server 酱 SendKey',exact=True)
                    key.fill('SCT1234567890fixtureabcdefghijklmnop')
                    save('保存 Server 酱')
                    expect(key).to_have_value('')
                    expect(key).to_have_attribute('placeholder','已保存，留空保留')
                    assert password.get_attribute('type')=='password' and key.get_attribute('type')=='password'
                    key.fill('SCT1234567890unsavedabcdefghijklmnop')
                    save('保存邮件')
                    expect(password).to_have_attribute('placeholder','已保存，留空保留')
                    expect(key).to_have_value('SCT1234567890unsavedabcdefghijklmnop')
                    password.fill('fixture-unsaved-password')
                    save('保存 Server 酱')
                    expect(password).to_have_value('fixture-unsaved-password')
                    save('保存设置')
                    expect(password).to_have_value('')
                    expect(key).to_have_value('')
                    security=page.get_by_label('SMTP 加密方式',exact=True)
                    security.select_option('starttls')
                    expect(page.get_by_label('SMTP 端口',exact=True)).to_have_value('587')
                    security.select_option('ssl')
                    expect(page.get_by_label('SMTP 端口',exact=True)).to_have_value('465')
                    for c in ['微信','Windows','邮件','Server 酱']:
                        check=page.get_by_role('checkbox',name='预检失败 '+c,exact=True)
                        check.uncheck();check.focus();check.press('Space');expect(check).to_be_checked()
                    assert page.get_by_text('开抢前预检失败',exact=True).count()==1
                    save('保存设置')
                    for c in ['微信','Windows','邮件','Server 酱']:
                        expect(page.get_by_role('checkbox',name='预检失败 '+c,exact=True)).to_be_checked()
                    saved=page.evaluate("async () => (await fetch('/api/request',{method:'POST',headers:{'Content-Type':'application/json','X-Fitness-Client':'browser'},body:JSON.stringify({action:'snapshot'})})).json()")
                    dump=json.dumps(saved)
                    assert 'fixture-notification-password' not in dump and 'SCT1234567890fixtureabcdefghijklmnop' not in dump and 'fixture-unsaved-password' not in dump and 'SCT1234567890unsavedabcdefghijklmnop' not in dump
                    assert saved['settings']['channels']['smtp_password_configured'] and saved['settings']['channels']['sendkey_configured']
                    assert not saved['settings']['channels']['email'] and not saved['settings']['channels']['serverchan']
                    email.get_by_role('switch',name='启用邮件通知',exact=True).check()
                    server.get_by_role('switch',name='启用 Server 酱',exact=True).check()
                    save('保存设置')
                    expect(email.locator('.notification-provider-status')).to_have_text('已启用')
                    expect(server.locator('.notification-provider-status')).to_have_text('已启用')
                    expect(page.get_by_role('button',name='测试邮件',exact=True)).to_be_enabled()
                    expect(page.get_by_role('button',name='测试 Server 酱',exact=True)).to_be_enabled()
                    for button in ['测试邮件','测试 Server 酱']:
                        with page.expect_response(lambda r:r.url==url+'api/request' and r.request.post_data_json.get('action')=='notification_test') as response:
                            page.get_by_role('button',name=button,exact=True).click()
                        assert '隔离验收禁止' in response.value.json().get('error','')
                        expect(page.get_by_role('button',name=button,exact=True)).to_be_enabled()
                    assert {r.get('channel') for r in requests if r.get('action')=='notification_test'}=={'email','serverchan'}
                    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
                    assert email.evaluate('e=>e.scrollWidth<=e.clientWidth+1') and server.evaluate('e=>e.scrollWidth<=e.clientWidth+1')
                    assert page.evaluate("!JSON.stringify(localStorage).includes('fixture-notification-password')")
                    page.get_by_role('button',name='清除邮件凭据',exact=True).click()
                    expect(password).to_have_attribute('placeholder','填写邮箱授权码')
                    expect(key).to_have_attribute('placeholder','已保存，留空保留')
                    page.get_by_role('button',name='清除 Server 酱凭据',exact=True).click()
                    expect(key).to_have_attribute('placeholder','填写 SCT 或 sctp 开头的 SendKey')
                    assert not errors,errors
                    print(width,height,'PASS configuration/keys/matrix/keyboard/no-send/overflow',flush=True)
                    ctx.unroute_all(behavior='wait');ctx.close()
                browser.close()
        finally:
            if proc.poll() is None:
                proc.stdin.write('{"action":"exit"}'+chr(10));proc.stdin.flush()
                try:proc.wait(10)
                except subprocess.TimeoutExpired:proc.terminate();proc.wait(10)
            for stream in [proc.stdin,proc.stdout,proc.stderr]:stream.close()
if __name__=='__main__':verify()
