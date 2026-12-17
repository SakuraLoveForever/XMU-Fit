import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
import auth
from identity import IdentityManager, OFFICIAL_LOGIN
from cas_client import CasQrLoginClient
from connection_diagnostics import ConnectionDiagnostics, ConnectionEvent

class Memory:
    def __init__(self, session=None):self.data={'session':session or {}}
    def load(self,key):return self.data.get(key,{})
    def save(self,key,value):self.data[key]=dict(value)
    def clear(self,key):self.data.pop(key,None)

class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.store=Memory({'sid':'test-only','uid':'simulation'})
        self.clock=Mock(return_value=1000)
        self.manager=IdentityManager(self.store,self.clock)
        self.booking=SimpleNamespace(api=Mock(),client=Mock(),_lock=threading.RLock())
        self.booking.api.my_subscribe.return_value={'status':1,'data':[]}
    def test_status_and_rate_limit(self):
        self.assertEqual(self.manager.snapshot().state,'local')
        self.assertEqual(self.manager.validate(self.booking).state,'valid')
        self.assertEqual(self.manager.snapshot().checked_at,1000)
        self.manager.validate(self.booking);self.booking.api.my_subscribe.assert_called_once()
        self.manager.validate(self.booking,force=True);self.assertEqual(self.booking.api.my_subscribe.call_count,2)
    def test_network_keeps_session(self):
        self.booking.api.my_subscribe.side_effect=TimeoutError('secret-not-to-display')
        status=self.manager.validate(self.booking)
        self.assertEqual(status.state,'network');self.assertNotIn('secret',status.label)
        self.assertEqual(self.store.data['session']['sid'],'test-only')
    def test_expired_and_mfa_keep_session(self):
        for info in ['登录失效','需二次认证']:
            self.booking.api.my_subscribe.return_value={'status':0,'info':info}
            self.assertEqual(self.manager.validate(self.booking,force=True).state,'expired')
        self.assertTrue(self.store.data['session'])
    def test_unknown_response_never_valid(self):
        for response in [None,[],{'status':0,'info':'unknown'},{'status':2}]:
            self.booking.api.my_subscribe.return_value=response
            self.assertEqual(self.manager.validate(self.booking,force=True).state,'invalid')
    def test_account_change_no_resume(self):
        status=self.manager.accept_session({'sid':'new-test','uid':'other-simulation'})
        self.assertTrue(status.uid_changed);self.assertEqual(status.state,'changed')
        self.booking.api.my_subscribe.return_value={'status':1,'data':[{'uid':'original-simulation'}]}
        self.assertEqual(self.manager.validate(self.booking,force=True).state,'changed')
    def test_preferences_and_clear(self):
        self.manager.set_preferences(account='test-account',remember_account=False,auto_login=True)
        self.assertEqual(self.manager.preferences['account'],'')
        self.manager.set_preferences(account='test-account',remember_account=True)
        self.assertEqual(self.manager.preferences['account'],'test-account')
        self.manager.clear();self.assertEqual(self.store.data,{})
        self.assertEqual(self.manager.snapshot().state,'missing')
    def test_disabled_renewal_makes_no_http(self):
        factory=Mock();self.assertEqual(self.manager.renew(self.booking,factory).state,'expired');factory.assert_not_called()
    def test_renewal_preserves_original_signature_and_checks_profile(self):
        params={'uid':'simulation','token':'test-token','timestamp':'123','nonce':'abc','sign':'original-sign'}
        self.manager.session['auth_params']=params
        self.manager.set_preferences(auto_login=True)
        client=Mock();client._do_check_login.return_value='new-sid'
        client._fetch_user_profile.return_value={'status':'有效 (Alive)'}
        self.assertEqual(self.manager.renew(self.booking,lambda:client).state,'local')
        client._do_check_login.assert_called_once_with(params)
        self.assertEqual(self.store.data['session']['sid'],'new-sid')
    def test_renewal_rejection_preserves_old(self):
        self.manager.session['auth_params']={'uid':'simulation','token':'test'}
        self.manager.set_preferences(auto_login=True)
        client=Mock();client._do_check_login.return_value=None
        self.assertEqual(self.manager.renew(self.booking,lambda:client).state,'expired')
        self.assertEqual(self.store.data['session']['sid'],'test-only')
    def test_renewal_attempt_rate_limited_across_managers(self):
        self.manager.session['auth_params']={'uid':'simulation','token':'test'}
        self.store.data['session']=self.manager.session
        self.manager.set_preferences(auto_login=True)
        client=Mock();client._do_check_login.return_value=None
        self.manager.renew(self.booking,lambda:client)
        self.manager.renew(self.booking,lambda:client)
        another=IdentityManager(self.store,self.clock)
        another.renew(self.booking,lambda:client)
        client._do_check_login.assert_called_once()
    def test_clear_during_renewal_does_not_recreate_session(self):
        self.manager.session['auth_params']={'uid':'simulation','token':'test'}
        self.manager.set_preferences(auto_login=True)
        client=Mock()
        def clear_and_return(params):
            self.manager.clear();return 'new-sid'
        client._do_check_login.side_effect=clear_and_return
        client._fetch_user_profile.return_value={'status':'有效 (Alive)'}
        self.assertEqual(self.manager.renew(self.booking,lambda:client).state,'missing')
        self.assertNotIn('session',self.store.data)
        self.booking.client.set_session_token.assert_not_called()
    def test_clear_during_verification_keeps_missing_state(self):
        def response(page):
            self.manager.clear();return {'status':1,'data':[]}
        self.booking.api.my_subscribe.side_effect=response
        self.assertEqual(self.manager.validate(self.booking).state,'missing')
    def test_official_browser_target(self):
        with patch('identity.webbrowser.open') as op:
            self.manager.open_official();op.assert_called_once_with(OFFICIAL_LOGIN)
        self.assertTrue(OFFICIAL_LOGIN.startswith('https://ids.xmu.edu.cn/'))
    def test_dpapi_not_plain_and_clear(self):
        with tempfile.TemporaryDirectory() as td, patch.object(auth,'ROOT',Path(td)):
            auth.save('session',{'sid':'offline-only-marker'})
            self.assertNotIn(b'offline-only-marker',(Path(td)/'session.bin').read_bytes())
            self.assertEqual(auth.load('session')['sid'],'offline-only-marker')
            auth.clear('session');self.assertEqual(auth.load('session'),{})
    def test_cas_404_stops_before_qr_session_creation(self):
        from cas_client import AuthenticationUnavailable
        cas=CasQrLoginClient();cas.session=Mock()
        cas.session.get.side_effect=[SimpleNamespace(headers={}),SimpleNamespace(status_code=404)]
        with self.assertRaisesRegex(AuthenticationUnavailable,'HTTP 404'):cas.init_qr_session()
        self.assertEqual(cas.session.get.call_count,2)
        self.assertIsNone(cas.uuid)
    def test_cas_rejects_non_school_redirect(self):
        for url in ['https://evil.example/xdLogin.html?token=x','http://xdty.xmu.edu.cn/','https://xdty.xmu.edu.cn.evil.example/','https://user@xdty.xmu.edu.cn/']:
            cas=CasQrLoginClient();cas.session=Mock()
            with self.assertRaises(RuntimeError):cas._finish_login(url)
            cas.session.get.assert_not_called()
    def test_cas_rejected_status_does_not_accept_cookie(self):
        cas=CasQrLoginClient();response=Mock();response.json.return_value={'status':0};response.cookies.get.return_value='test-cookie'
        with patch('cas_client.requests.Session') as factory:
            factory.return_value.post.return_value=response
            self.assertIsNone(cas._do_check_login({'uid':'test','token':'test'}))
    def test_cas_relative_redirects_exact_landing(self):
        cas=CasQrLoginClient();cas._do_check_login=Mock(return_value='test-cookie');cas._fetch_user_profile=Mock(return_value={'status':'有效 (Alive)'})
        cas.session=Mock();cas.session.get.return_value=SimpleNamespace(is_redirect=True,status_code=302,headers={'Location':'https://xdty.xmu.edu.cn/bdlp_h5_fitness_test/view/main/login/xdLogin.html?uid=test&token=offline'})
        result=cas._finish_login('/authserver/continue')
        self.assertTrue(result['success']);self.assertEqual(result['auth_params']['uid'],'test')

class DiagnosticTests(unittest.TestCase):
    def test_filtered_and_bounded(self):
        engine=ConnectionDiagnostics(limit=2)
        self.assertFalse(engine.add(ConnectionEvent(1,'evil.example',1,'connected')))
        self.assertFalse(engine.add(ConnectionEvent(1,'xdty.xmu.edu.cn?token=secret',1,'connected')))
        self.assertFalse(engine.add(ConnectionEvent(1,'xdty.xmu.edu.cn',1,'password=secret')))
        self.assertFalse(engine.add(ConnectionEvent(float('nan'),'xdty.xmu.edu.cn',1,'connected')))
        for i in range(4):engine.add(ConnectionEvent(i,'xdty.xmu.edu.cn',1,'connected',attribution='secret'))
        self.assertEqual(len(engine.records),2)
        self.assertNotIn('secret',str(engine.records))
    def test_stops_no_late_records(self):
        engine=ConnectionDiagnostics(probe=lambda host:ConnectionEvent(1,host,1,'connected'))
        engine.start();time.sleep(.03);engine.stop();self.assertFalse(engine.running)
        size=len(engine.records);time.sleep(.03);self.assertEqual(size,len(engine.records))
    def test_timeout(self):
        engine=ConnectionDiagnostics(probe=lambda host:ConnectionEvent(1,host,1,'connected'))
        engine.start(duration=1);engine._thread.join(2);self.assertFalse(engine.running)
    def test_exception_cleanup_and_restart(self):
        def probe(host):raise ValueError('simulated')
        engine=ConnectionDiagnostics(probe=probe)
        # exceptions in test probe are cleaned; production probe classifies exceptions itself
        with patch('threading.excepthook'):
            engine.start(duration=1);engine._thread.join(1)
        self.assertFalse(engine.running)
        engine.probe=lambda host:ConnectionEvent(1,host,1,'connected')
        self.assertTrue(engine.start());engine.stop()
    def test_export_clear_and_duration(self):
        engine=ConnectionDiagnostics();engine.add(ConnectionEvent(1,'ids.xmu.edu.cn',1,'timeout'))
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'report.json';engine.export(p);self.assertIn('timeout',p.read_text(encoding='utf-8'))
        engine.clear();self.assertFalse(engine.records);self.assertTrue(engine.events.empty())
        for duration in [0,121]:
            with self.assertRaises(ValueError):engine.start(duration)

class IdentityGuiTests(unittest.TestCase):
    def test_real_tk_panel_and_diagnostic_lifecycle(self):
        import tkinter as tk
        from identity_view import IdentityPanel
        from connection_diagnostics import DiagnosticsWindow
        root=tk.Tk();root.withdraw()
        engine=ConnectionDiagnostics(probe=lambda host:ConnectionEvent(1,host,1,'connected'))
        try:
            panel=IdentityPanel(root,manager=IdentityManager(Memory()))
            panel.pack(fill='both',expand=True)
            root.geometry('660x620');root.update_idletasks()
            panel.account.set('temporary-account');panel.remember.set(True);panel.save_preferences()
            self.assertEqual(panel.manager.preferences['account'],'temporary-account')
            window=DiagnosticsWindow(root,engine=engine);root.update_idletasks()
            self.assertFalse(engine.running)
            window.start();time.sleep(.03);window.tick()
            self.assertTrue(window.tree.get_children())
            window.close();self.assertFalse(engine.running)
            panel.destroy();root.update_idletasks()
        finally:root.destroy()

if __name__=='__main__':unittest.main()
