"""Expiry notices wait for the same session's final identity check, without sends."""
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch
import time
import test_gui as fixture
from booking import AuthenticationExpired, SafeError
from desktop_features import DesktopFeatures


class LoginAlertRaceTests(TestCase):
    def setUp(self):
        self.f = DesktopFeatures.__new__(DesktopFeatures)
        self.callbacks = []
        self.owner = NS(account='fixture')
        self.panel = NS(busy=False, manager=NS(session={'sid':'fixture','uid':'fixture'}), validate=Mock())
        self.app = NS(client=self.owner, generation=1, _closing=False, login_process=None,
                      after=lambda delay, fn:self.callbacks.append((delay,fn)), account=Mock(), status=Mock())
        self.f.app = self.app
        self.f.identity = self.panel
        self.f.event = Mock()

    def request(self):
        self.f.defer_login_expiry(self.owner)
        self.callbacks.pop(next(i for i,item in enumerate(self.callbacks) if item[0]==500))[1]()

    def test_successful_validation_suppresses_without_claiming_notice(self):
        self.request()
        self.f.event.assert_not_called()
        self.panel.validate.assert_called_once()
        self.f.identity_status_changed(NS(state='valid', label='有效'))
        self.f.event.assert_not_called()
        self.app.status.set.assert_called_with('登录有效，场次获取失败，请刷新场次后重试')
        self.assertEqual(self.app.run_error,'')

    def test_repeated_valid_identity_cannot_loop_resume_failing_query(self):
        self.app.loaded_session=('fixture','fixture')
        self.app.storage_load=lambda key:dict(sid='fixture',uid='fixture')
        self.f.resume_paused=Mock()
        for _ in range(2):
            self.request()
            self.f.identity_status_changed(NS(state='valid',label='有效'))
            self.f.session_changed()
        self.f.resume_paused.assert_called_once()
        self.assertEqual(self.app.run_error,'')
        self.assertEqual(self.panel.validate.call_count,2)
        self.f.event.assert_not_called()

    def test_current_validation_finishes_before_expiry_decision(self):
        self.panel.busy = True
        self.request()
        self.panel.validate.assert_not_called()
        self.f.identity_status_changed(NS(state='valid', label='有效'))
        self.f.event.assert_not_called()

    def test_confirmed_expired_notifies_once(self):
        self.request()
        state=NS(state='expired',label='需要认证')
        self.f.identity_status_changed(state)
        self.f.identity_status_changed(state)
        self.f.event.assert_called_once_with('login_expired','登录失效，请重新扫码认证')

    def test_http_session_rotation_discards_old_expiry(self):
        self.owner.client=NS(session_generation=1)
        self.request()
        self.owner.client.session_generation=2
        self.f.identity_status_changed(NS(state='expired',label='需要认证'))
        self.f.event.assert_not_called()

    def test_network_invalid_changed_or_missing_does_not_claim_expiry(self):
        for state in ('network','invalid','changed','missing'):
            self.request()
            self.f.identity_status_changed(NS(state=state,label=state))
        self.f.event.assert_not_called()

    def test_network_result_replaces_pending_with_unconfirmed_state(self):
        self.request()
        self.f.identity_status_changed(NS(state='network',label='网络故障'))
        self.assertIn('暂未确认',self.app.run_error)
        self.assertNotIn('失效',self.app.run_error)
        self.app.status.set.assert_called_with(self.app.run_error)

    def test_unfinished_check_expires_without_false_pending_or_expiry(self):
        self.request()
        self.callbacks.pop(next(i for i,item in enumerate(self.callbacks) if item[0]==30000))[1]()
        self.assertIsNone(self.f._login_expiry_check)
        self.assertIn('验证未完成',self.app.run_error)
        self.assertNotIn('正在',self.app.run_error)
        self.f.event.assert_not_called()

    def test_old_owner_generation_and_credentials_are_ignored(self):
        for change in (lambda:setattr(self.app,'client',NS(account='other')),
                       lambda:setattr(self.app,'generation',2),
                       lambda:self.panel.manager.session.update(sid='new'),
                       lambda:setattr(self.app,'_closing',True)):
            self.setUp()
            self.request()
            change()
            self.f.identity_status_changed(NS(state='expired',label='需要认证'))
            self.f.event.assert_not_called()


class RealRefreshAlertTests(TestCase):
    setUp = fixture.WindowTests.setUp
    tearDown = fixture.WindowTests.tearDown

    def delayed_panel_check(self, state):
        a=self.app
        panel=a.features.identity
        panel.manager.session={'sid':'fixture','uid':'fixture'}
        panel.manager.preferences={}
        def result(*args,**kwargs):
            time.sleep(.35)
            return NS(state=state,label='登录有效' if state=='valid' else '网络故障',checked_at=None)
        panel.manager.validate=Mock(side_effect=result)
        panel.on_session_changed=Mock()
        a.features.event=Mock()
        a.client.query.side_effect=AuthenticationExpired('学校登录已失效，需要重新验证')
        a.refresh()
        a.after(40,panel.validate)
        end=time.monotonic()+3
        while time.monotonic()<end:
            a.update()
            if panel.manager.validate.called and not panel.busy and not a.busy:break
            time.sleep(.005)
        self.assertFalse(panel.busy)
        self.assertFalse(a.busy)
        self.assertEqual(a.client.query.call_count,1)
        a.features.event.assert_not_called()
        return a.status.get()

    def test_real_delayed_valid_panel_has_no_fake_progress(self):
        self.assertEqual(self.delayed_panel_check('valid'),'登录有效，场次获取失败，请刷新场次后重试')

    def test_real_delayed_network_panel_does_not_leave_expired_state(self):
        text=self.delayed_panel_check('network')
        self.assertIn('暂未确认',text)
        self.assertNotIn('失效',text)

    def test_initial_query_expiry_waits_for_valid_panel_result(self):
        fixture.WindowTests.sync_worker(self)
        a = self.app
        a.features.feishu_master = True
        a.features.event_notifier.emit = Mock()
        a.features.channel_hub.emit = Mock()
        a.features.identity.validate = Mock()
        a.client.query.side_effect = AuthenticationExpired('学校登录已失效，需要重新验证')
        a.refresh()
        self.assertIn('登录状态待确认',a.status.get())
        self.assertNotIn('失效',a.status.get())
        a.features.event_notifier.emit.assert_not_called()
        a.features.channel_hub.emit.assert_not_called()
        a.features.identity_status_changed(NS(state='valid', label='登录有效'))
        self.assertEqual(a.status.get(),'登录有效，场次获取失败，请刷新场次后重试')
        self.assertEqual(a.client.query.call_count,1)
        a.features.event_notifier.emit.assert_not_called()
        a.features.channel_hub.emit.assert_not_called()

    def test_old_refresh_callback_cannot_stop_new_session_or_notify(self):
        a = self.app
        calls=[]
        a.work=lambda fn,done:calls.append(done)
        a.features.event=Mock()
        a.refresh()
        a.client=Mock()
        calls[0](None,AuthenticationExpired('expired'))
        a.features.event.assert_not_called()
        self.assertIsNone(getattr(a.features,'_login_expiry_check',None))

    def test_generic_error_with_login_hint_is_not_expiry(self):
        a=self.app
        a.features.feishu_master=True
        a.features.event_notifier.emit=Mock()
        a.features.channel_hub.emit=Mock()
        a.failed(SafeError('场次查询失败，请检查学校账号是否过期或重新登录'))
        self.assertNotEqual(a.features.event_notifier.emit.call_args.args[0],'login_expired')

    def test_expired_login_precheck_keeps_typed_failure(self):
        a=self.app
        with patch('identity.IdentityManager') as manager:
            manager.return_value.preferences={}
            manager.return_value.validate.return_value=NS(state='expired',label='需重新认证')
            with self.assertRaises(AuthenticationExpired):
                a.features.validate_client(a.client)

    def test_other_saved_session_is_not_verified_for_failed_client(self):
        from booking import Booking
        from pathlib import Path
        a=self.app
        a.client=Booking('failed-session','fixture',state_path=Path(self.task_temp.name)/'test.db')
        a.features.identity.manager.session={'sid':'new-session','uid':'fixture'}
        a.features.defer_login_expiry(a.client)
        self.assertIsNone(getattr(a.features,'_login_expiry_check',None))
