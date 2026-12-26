"""Encrypted settings and isolated SMTP/Server Chan acceptance, no external sends."""
from copy import deepcopy
import json
from pathlib import Path
import smtplib
import os
import sys
import tempfile
import threading
import types
import time
import unittest
from unittest.mock import Mock, patch

from notification_delivery import email_send, serverchan_send, serverchan_url, smtp_config
from notification_channels import NotificationHub, CHANNELS


SMTP = dict(host='smtp.example.com', port=465, security='ssl', username='sender@example.com',
            sender='sender@example.com', recipient='receiver@example.com', password='private-password-marker')
KEY = 'SCT1234567890privatekey'


class Memory:
    def __init__(self):self.data={}
    def load(self,k):return deepcopy(self.data.get(k))
    def save(self,k,v):self.data[k]=deepcopy(v)


class ProviderTests(unittest.TestCase):
    def test_smtp_ssl_acceptance_and_verified_context(self):
        client=Mock();client.send_message.return_value={}
        with patch('notification_delivery.smtplib.SMTP_SSL',return_value=client) as factory:
            self.assertEqual(email_send(SMTP,'预约提醒','正文'),'accepted')
        context=factory.call_args.kwargs['context']
        self.assertTrue(context.check_hostname)
        self.assertEqual(int(context.verify_mode),2)
        client.login.assert_called_once_with(SMTP['username'],SMTP['password'])
        self.assertEqual(client.send_message.call_args.args[0]['To'],SMTP['recipient'])

    def test_starttls_before_credentials_and_no_plaintext_fallback(self):
        client=Mock();client.send_message.return_value={}
        with patch('notification_delivery.smtplib.SMTP',return_value=client):
            self.assertEqual(email_send(dict(SMTP,security='starttls',port=587),'提醒','正文'),'accepted')
        self.assertLess([c[0] for c in client.method_calls].index('starttls'),[c[0] for c in client.method_calls].index('login'))
        client.reset_mock();client.starttls.side_effect=smtplib.SMTPNotSupportedError('secret')
        with patch('notification_delivery.smtplib.SMTP',return_value=client):
            self.assertEqual(email_send(dict(SMTP,security='starttls',port=587),'提醒','正文'),'retry')
        client.login.assert_not_called();client.send_message.assert_not_called()

    def test_header_injection_never_connects(self):
        with patch('notification_delivery.smtplib.SMTP_SSL') as factory:
            for config,title in [(dict(SMTP,recipient='a@example.com\r\nBcc: b@example.com'),'提醒'),(SMTP,'通知\nBcc: bad')]:
                self.assertEqual(email_send(config,title,'正文'),'rejected')
        factory.assert_not_called()

    def test_smtp_auth_rejected_and_lost_data_response_unknown(self):
        client=Mock();client.login.side_effect=smtplib.SMTPAuthenticationError(535,b'private secret')
        with patch('notification_delivery.smtplib.SMTP_SSL',return_value=client):
            self.assertEqual(email_send(SMTP,'提醒','正文'),'rejected')
            client.login.side_effect=None;client.send_message.side_effect=TimeoutError('private secret')
            self.assertEqual(email_send(SMTP,'提醒','正文'),'unknown')

    def test_serverchan_fixed_https_endpoints(self):
        self.assertEqual(serverchan_url(KEY),'https://sctapi.ftqq.com/'+KEY+'.send')
        third='sctp123tprivatekey123'
        self.assertEqual(serverchan_url(third),'https://123.push.ft07.com/send/'+third+'.send')
        for key in ('https://evil.test/key','SCT\nprivatekey','sctp1t../../secret'):
            with self.assertRaises(ValueError):serverchan_url(key)

    def test_serverchan_only_numeric_zero_confirms_acceptance(self):
        for code,expected in [(0,'accepted'),(False,'unknown'),('0','unknown'),(1,'rejected')]:
            with self.subTest(code=code),patch('notification_delivery.requests.Session') as cls:
                session=cls.return_value.__enter__.return_value
                session.post.return_value=Mock(status_code=200,json=Mock(return_value={'code':code}))
                self.assertEqual(serverchan_send(KEY,'提醒','正文'),expected)
                self.assertFalse(session.trust_env)
                self.assertFalse(session.post.call_args.kwargs['allow_redirects'])

    def test_serverchan_bad_json_or_transport_is_unknown(self):
        with patch('notification_delivery.requests.Session') as cls:
            session=cls.return_value.__enter__.return_value
            session.post.return_value=Mock(status_code=200,json=Mock(side_effect=ValueError('private')))
            self.assertEqual(serverchan_send(KEY,'提醒','正文'),'unknown')
            session.post.side_effect=TimeoutError('private')
            self.assertEqual(serverchan_send(KEY,'提醒','正文'),'unknown')

    def test_expired_preflight_suppresses_before_smtp_data(self):
        client=Mock();client.login.side_effect=lambda *a: clock.__setitem__(0,1011)
        clock=[1000]
        with patch('notification_delivery.time.time',side_effect=lambda:clock[0]),patch('notification_delivery.smtplib.SMTP_SSL',return_value=client):
            self.assertEqual(email_send(SMTP,'提醒','正文',expires_at=1010),'suppressed')
        client.send_message.assert_not_called()
        with patch('notification_delivery.time.time',return_value=1011),patch('notification_delivery.requests.Session') as factory:
            self.assertEqual(serverchan_send(KEY,'提醒','正文',expires_at=1010),'suppressed')
            factory.assert_not_called()

    def test_unregistered_sendkey_paths_and_fields_are_redacted(self):
        import diagnostics
        for interference in (set(), {'123'}, {'s'}, {'https'}, {'private'}):
            with self.subTest(interference=interference),patch.object(diagnostics,'_secrets',interference):
                for raw in ['SendKey=SCT1234private456', 'SendKey=SCT[已隐藏]4private456', 'https://sctapi.ftqq.com/SCTprivate123.send?title=secret',
                            'https://123.push.ft07.com/send/sctp123tprivate456.send']:
                    safe=diagnostics.redact(raw)
                    self.assertNotIn('private',safe);self.assertNotIn('456',safe)
                    self.assertIn('[已隐藏]',safe)


class HubProviderTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'out.db';self.storage=Memory();self.now=1000.
        self.email=Mock(return_value='accepted');self.server=Mock(return_value='accepted')
        self.create()
    def create(self):
        self.hub=NotificationHub(self.path,storage=self.storage,clock=lambda:self.now,
                                 email_sender=self.email,serverchan_sender=self.server)
        self.addCleanup(self.hub.close)
    def drain(self):
        deadline=time.monotonic()+10.0
        while time.monotonic()<deadline:
            time.sleep(.01)
            with self.hub._lock:workers=list(self.hub._workers.values())
            if not self.hub._intake.unfinished_tasks and not self.hub._outbox_busy and not workers:
                time.sleep(.12)
                with self.hub._lock:again=list(self.hub._workers.values())
                if not self.hub._intake.unfinished_tasks and not self.hub._outbox_busy and not again:return
            for _,t in workers:t.join(.02)
        self.fail('provider did not finish')
    def enable(self):self.hub.configure(email=True,serverchan=True,smtp=SMTP,sendkey=KEY)
    def test_old_config_defaults_closed_and_snapshot_has_no_secrets(self):
        self.assertFalse(self.hub.settings['email']);self.assertFalse(self.hub.settings['serverchan'])
        self.enable();raw=json.dumps(self.hub.public_settings())
        self.assertNotIn(SMTP['password'],raw);self.assertNotIn(KEY,raw)
        self.assertTrue(self.hub.public_settings()['smtp_password_configured'])
        self.assertTrue(self.hub.public_settings()['sendkey_configured'])

    def test_blank_password_preserves_but_changed_server_requires_new_password(self):
        self.enable()
        self.hub.configure(email=True,smtp=dict(SMTP,password=''),sendkey='')
        self.assertEqual(self.hub.smtp['password'],SMTP['password'])
        for field,value in [('host','other.example.com'),('username','other@example.com'),('recipient','other@example.com'),('port',587)]:
            with self.subTest(field=field),self.assertRaises(ValueError):
                self.hub.configure(email=True,smtp={field:value,'password':''})
        self.assertEqual(self.hub.smtp,SMTP)

    def test_provider_delivery_dedup_and_sqlite_no_credentials(self):
        self.enable()
        self.assertEqual(self.hub.emit('booking_success','fixture','2099-01-01','提醒','正文'),2)
        self.drain()
        self.assertEqual(self.hub.emit('booking_success','fixture','2099-01-01','提醒','正文'),0)
        self.email.assert_called_once();self.server.assert_called_once()
        raw=self.path.read_bytes()
        self.assertNotIn(KEY.encode(),raw);self.assertNotIn(SMTP['password'].encode(),raw)
        self.assertTrue(all(r[3]=='accepted' for r in self.hub.history()))

    def test_preflight_separate_switch_dedup_and_expiry(self):
        self.enable()
        self.assertEqual(self.hub.emit('preflight_failed','fixture','2099-01-01','提醒','正文',expires_at=1100),0)
        categories=deepcopy(self.hub.categories)
        for c in CHANNELS:categories['events'][c]=False;categories['preflight_failed'][c]=True
        self.hub.configure(email=True,serverchan=True,categories=categories)
        self.assertEqual(self.hub.emit('preflight_failed','fixture','2099-01-01','提醒','正文',event_id='opening',expires_at=1100),2)
        self.drain()
        self.assertEqual(self.hub.emit('preflight_failed','fixture','2099-01-01','提醒','正文',event_id='opening',expires_at=1100),0)
        self.now=1200
        self.assertEqual(self.hub.emit('preflight_failed','fixture','2099-01-01','提醒','正文',event_id='late',expires_at=1100),0)
        self.assertEqual(self.email.call_count,1)

    def test_expiry_persists_across_restart_and_manual_retry(self):
        self.enable();self.email.return_value='retry'
        categories=deepcopy(self.hub.categories);categories['preflight_failed']['email']=True
        self.hub.configure(email=True,serverchan=False,categories=categories)
        self.hub.emit('preflight_failed','fixture','2099-01-01','提醒','正文',event_id='opening',expires_at=1010)
        self.drain();self.hub.close();self.now=1200;self.create()
        self.hub.retry('email',allow_unknown=True);self.drain()
        self.assertEqual(self.email.call_count,1)
        self.assertEqual(self.hub.history('email')[0][3],'suppressed')

    def test_recipient_change_clears_pending_and_other_channel_unchanged(self):
        self.enable();self.email.return_value='retry'
        self.hub.emit('booking_success','fixture','2099-01-01','提醒','正文');self.drain()
        self.hub.configure(email=True,serverchan=True,smtp=dict(SMTP,recipient='new@example.com'))
        self.now+=1000;self.drain()
        self.assertEqual(self.email.call_count,1);self.assertEqual(self.server.call_count,1)
        self.assertEqual(self.hub.history('email')[0][3],'cleared')
        self.hub.clear_credentials('email')
        self.assertEqual(self.hub.sendkey,KEY);self.assertTrue(self.hub.settings['serverchan'])
        self.assertFalse(self.hub.settings['email']);self.assertFalse(self.hub.smtp['password'])

    def test_unknown_not_automatically_resent(self):
        self.enable();self.email.return_value='unknown'
        self.hub.emit('booking_success','fixture','2099-01-01','提醒','正文');self.drain()
        self.now+=9999;self.drain()
        self.assertEqual(self.email.call_count,1)
        self.assertEqual(self.hub.retry('email'),0)

    def test_worker_receives_only_its_channel_credentials(self):
        self.enable();self.hub.provider_senders={'email':None,'serverchan':None}
        payloads=[]
        def create(*args,**kw):
            self.assertNotIn(KEY,str(args));self.assertNotIn(SMTP['password'],str(args))
            proc=Mock(returncode=0);proc.poll.return_value=0
            def receive(raw,**kwargs):
                payloads.append(json.loads(raw));return b'accepted',b''
            proc.communicate.side_effect=receive
            return proc
        with patch('notification_channels.subprocess.Popen',side_effect=create):
            self.hub.emit('booking_success','fixture','2099-01-01','提醒','正文');self.drain()
        self.assertEqual(len(payloads),2)
        for p in payloads:
            self.assertEqual(p['token'],'')
            if p['channel']=='email':
                self.assertEqual(p['credentials'],SMTP);self.assertNotIn(KEY,json.dumps(p))
            else:
                self.assertEqual(p['credentials'],KEY);self.assertNotIn(SMTP['password'],json.dumps(p))

    def test_invalid_new_config_does_not_overwrite_existing_config(self):
        self.enable();original=deepcopy(self.storage.data)
        for kwargs in [dict(smtp='invalid'),dict(sendkey=['invalid']),dict(smtp={'host':'host\r\nprivate'})]:
            with self.assertRaises(ValueError):self.hub.configure(email=True,serverchan=True,**kwargs)
        self.assertEqual(self.storage.data,original)

    def test_snapshot_does_not_wait_for_delivery_lock(self):
        entered=threading.Event();release=threading.Event()
        def hold():
            with self.hub._lock:entered.set();release.wait(2)
        t=threading.Thread(target=hold);t.start();self.assertTrue(entered.wait(1))
        try:
            began=time.monotonic();self.hub.public_settings()
            self.assertLess(time.monotonic()-began,.2)
        finally:release.set();t.join(1)

    def test_short_draft_credentials_do_not_redact_dates(self):
        from diagnostics import redact
        self.hub.configure(smtp={'password':'1'},sendkey='0')
        self.assertEqual(redact('2026-12-20 status=1 elapsed_ms=101.0'),'2026-12-20 status=1 elapsed_ms=101.0')

    def test_failed_pending_clear_never_persists_new_destination(self):
        self.enable();saved=deepcopy(self.storage.data)
        with patch.object(self.hub,'clear',side_effect=OSError('isolated database locked')):
            with self.assertRaises(OSError):self.hub.configure(email=True,smtp=dict(SMTP,recipient='other@example.com'))
        self.assertEqual(self.storage.data,saved)

    def test_actual_private_store_encrypts_new_credentials(self):
        import auth
        if sys.platform=='darwin':
            with patch.object(auth,'ROOT',Path(self.tmp.name)/'private'),patch.dict(os.environ,FITNESS_OFFLINE_STORAGE='1'),patch.object(auth,'_keychain',side_effect=AssertionError('isolated storage must not access keychain')):
                hub=NotificationHub(Path(self.tmp.name)/'encrypted.db',storage=auth)
                try:
                    hub.configure(email=True,serverchan=True,smtp=SMTP,sendkey=KEY)
                    self.assertEqual(auth.load('notification-channels')['smtp']['password'],SMTP['password'])
                    self.assertEqual(auth.load('notification-channels')['sendkey'],KEY)
                    self.assertFalse(auth.ROOT.exists())
                finally:
                    hub.close();auth.clear('notification-channels')
            return
        with patch.object(auth,'ROOT',Path(self.tmp.name)/'private'):
            hub=NotificationHub(Path(self.tmp.name)/'encrypted.db',storage=auth)
            try:
                hub.configure(email=True,serverchan=True,smtp=SMTP,sendkey=KEY)
                protected=(auth.ROOT/'notification-channels.bin').read_bytes()
                self.assertNotIn(KEY.encode(),protected);self.assertNotIn(SMTP['password'].encode(),protected)
                self.assertEqual(auth.load('notification-channels')['smtp']['password'],SMTP['password'])
            finally:hub.close()

    def test_windows_preflight_expiry_rechecked_at_dispatch(self):
        native=Mock(return_value=True)
        self.hub.windows_provider=native
        categories=deepcopy(self.hub.categories);categories['preflight_failed']['windows']=True
        self.hub.configure(windows=True,categories=categories)
        self.assertEqual(self.hub.emit('preflight_failed','fixture','2099-01-01','提醒','正文',event_id='native',expires_at=1010),1)
        deadline=time.monotonic()+10.0
        while self.hub._windows_requests.empty() and time.monotonic()<deadline:
            time.sleep(.01)
        self.assertFalse(self.hub._windows_requests.empty())
        self.now=1011;self.hub.dispatch_windows();self.drain()
        native.assert_not_called()
        self.assertEqual(self.hub.history('windows')[0][3],'suppressed')

    def test_mac_keychain_stores_provider_credentials_without_plaintext_file(self):
        import auth
        values={};keychain=Mock()
        keychain.set_password.side_effect=lambda service,name,value:values.__setitem__((service,name),value)
        keychain.get_password.side_effect=lambda service,name:values.get((service,name))
        keychain.delete_password.side_effect=lambda service,name:values.pop((service,name),None)
        errors=types.ModuleType('keyring.errors')
        errors.KeyringError=type('KeyringError',(Exception,),{})
        errors.PasswordDeleteError=type('PasswordDeleteError',(errors.KeyringError,),{})
        with patch.object(auth,'ROOT',Path(self.tmp.name)/'keychain-private'),patch.object(sys,'platform','darwin'),patch.dict(os.environ,FITNESS_OFFLINE_STORAGE='0'),patch.object(auth,'_keychain',return_value=keychain),patch.dict(sys.modules,{'keyring.errors':errors}):
            hub=NotificationHub(Path(self.tmp.name)/'keychain.db',storage=auth)
            try:
                hub.configure(email=True,serverchan=True,smtp=SMTP,sendkey=KEY)
                self.assertEqual(auth.load('notification-channels')['smtp']['password'],SMTP['password'])
                self.assertEqual(auth.load('notification-channels')['sendkey'],KEY)
                self.assertFalse(auth.ROOT.exists())
                keychain.set_password.assert_called_once()
            finally:
                hub.close();auth.clear('notification-channels')


if __name__=='__main__':unittest.main()
