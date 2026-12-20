"""Pre-opening alerts use synthetic clocks and providers only."""
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch
import threading
import io
import json
import event_notifications

from booking import Cancelled, RetryLater, AuthenticationExpired
from desktop_features import DesktopFeatures
from event_notifications import EventNotifier
import test_queue_preflight_runtime as fixture


class PreflightEventTests(TestCase):
    def worker_result(self,payload,now):
        output=io.StringIO()
        with patch.object(event_notifications.sys,'stdin',NS(buffer=io.BytesIO(json.dumps(payload).encode('utf-8')))), patch.object(event_notifications.sys,'stdout',output), patch('event_notifications.time.time',return_value=now), patch('reminders.send_feishu') as send:
            event_notifications._process_main()
        return output.getvalue(),send

    def test_real_worker_rejects_notice_expired_during_process_start(self):
        state,send=self.worker_result(dict(hook='fixture-hook',secret='fixture-secret',text='safe',expires_at=1010),1011)
        self.assertEqual(state,'expired')
        send.assert_not_called()

    def test_real_worker_sends_live_and_legacy_events(self):
        for extra in ({},{'expires_at':1010}):
            state,send=self.worker_result(dict(hook='fixture-hook',secret='fixture-secret',text='safe',**extra),1000)
            self.assertEqual(state,'accepted')
            send.assert_called_once_with('fixture-hook','fixture-secret','safe')

    def test_worker_equal_or_invalid_deadline_is_suppressed(self):
        for deadline in (1000,'1010',True,float('nan'),float('inf')):
            with self.subTest(deadline=deadline):
                state,send=self.worker_result(dict(hook='fixture-hook',secret='fixture-secret',text='safe',expires_at=deadline),1000)
                self.assertEqual(state,'expired')
                send.assert_not_called()

    def test_parent_transmits_expiry_and_records_worker_expiration(self):
        with TemporaryDirectory() as folder:
            notifier=EventNotifier(Path(folder)/'events.db',clock=lambda:1000)
            notifier.configure(preflight_failed=True)
            proc=Mock(returncode=0)
            def communicate(raw,timeout):
                payload=json.loads(raw)
                self.assertEqual(payload['expires_at'],1010)
                state,send=self.worker_result(payload,1011)
                send.assert_not_called()
                return state.encode(),b''
            proc.communicate.side_effect=communicate
            try:
                with patch('event_notifications.subprocess.Popen',return_value=proc):
                    self.assertTrue(notifier.emit('preflight_failed','fixture','2099-01-01',expires_at=1010))
                    for worker in list(notifier._workers.values()):worker.join(2)
                self.assertEqual(notifier.history()[0][2],'expired')
                self.assertIn('过期',notifier.status)
            finally:notifier.close()

    def test_window_dedup_survives_restart_and_expiry_is_checked_before_send(self):
        with TemporaryDirectory() as folder:
            clock=[1000.]
            sender=Mock()
            notifier=EventNotifier(Path(folder)/'event.db',sender=sender,clock=lambda:clock[0])
            notifier.configure(preflight_failed=True)
            self.assertTrue(notifier.emit('preflight_failed','fixture','2099-01-01',event_id='window1',text='safe',expires_at=1010))
            notifier.close()
            restarted=EventNotifier(notifier.path,sender=sender,clock=lambda:clock[0])
            self.addCleanup(restarted.close)
            self.assertFalse(restarted.emit('preflight_failed','fixture','2099-01-01',event_id='window1',expires_at=1010))
            self.assertTrue(restarted.emit('preflight_failed','fixture','2099-01-01',event_id='window2',expires_at=1010))
            clock[0]=1020
            self.assertFalse(restarted.emit('preflight_failed','fixture','2099-01-01',event_id='window3',expires_at=1010))
            restarted.close()

    def test_expired_worker_has_no_side_effect(self):
        with TemporaryDirectory() as folder:
            clock=[1000.]
            notifier=EventNotifier(Path(folder)/'event.db',sender=Mock(),clock=lambda:clock[0])
            self.addCleanup(notifier.close)
            notifier.configure(preflight_failed=True)
            def delayed():
                clock[0]=1020
                return notifier._deliver('staged','preflight_failed','','','safe',1010)
            notifier._capacity.acquire()
            delayed()
            notifier.sender.assert_not_called()


class PreflightMessageTests(TestCase):
    def setUp(self):
        from datetime import datetime
        from policies import BEIJING
        self.start=datetime(2099,1,1,7,tzinfo=BEIJING)
        self.owner=NS(account='fixture-account')
        self.features=DesktopFeatures.__new__(DesktopFeatures)
        self.features.current_time=Mock(return_value=self.start-timedelta(minutes=1))
        self.features.channel_hub=Mock()
        self.features.feishu_master=True
        self.features.event_notifier=Mock(settings={'preflight_failed':True})
        self.features.app=NS(client=self.owner,_closing=False,hook=Mock(get=lambda:'hook'),secret=Mock(get=lambda:'secret'),background=lambda fn,done:fn())

    def test_message_is_contextual_and_does_not_expose_error(self):
        self.assertTrue(self.features.preflight_failed(self.owner,'2099-01-02',self.start,AuthenticationExpired('private credential uid=secret'),'login'))
        args=self.features.channel_hub.emit.call_args
        self.assertEqual(args.args[:3],('preflight_failed','fixture-account','2099-01-02'))
        self.assertIn('2099-01-02',args.kwargs['text'])
        self.assertIn('07:00',args.kwargs['text'])
        self.assertIn('重新登录',args.kwargs['text'])
        self.assertNotIn('secret',args.kwargs['text'])
        self.assertNotIn('fixture-account',args.kwargs['text'])
        self.assertGreater(args.kwargs['expires_at'],0)

    def test_effective_school_clock_and_network_reason(self):
        from desktop_features import NetworkWait
        self.owner.client=NS(booking_offset=lambda:61)
        self.assertFalse(self.features.preflight_failed(self.owner,'2099-01-02',self.start,RetryLater('network'),'orders'))
        self.owner.client.booking_offset=lambda:0
        self.features.preflight_failed(self.owner,'2099-01-02',self.start,NetworkWait('登录故障包含私密字段'),'login')
        text=self.features.channel_hub.emit.call_args.kwargs['text']
        self.assertIn('网络',text)
        self.assertNotIn('重新登录',text)

    def test_one_channel_exception_does_not_block_other_or_booking(self):
        self.features.channel_hub.emit.side_effect=RuntimeError('down')
        self.assertTrue(self.features.preflight_failed(self.owner,'2099-01-02',self.start,RetryLater('private'),'orders'))
        self.features.event_notifier.emit.assert_called_once()

    def test_cancelled_stale_account_and_opening_are_suppressed(self):
        self.assertFalse(self.features.preflight_failed(self.owner,'2099-01-02',self.start,Cancelled('stop')))
        self.features.app.client=NS(account='new')
        self.assertFalse(self.features.preflight_failed(self.owner,'2099-01-02',self.start,RetryLater('no')))
        self.features.app.client=self.owner
        self.features.current_time.return_value=self.start
        self.assertFalse(self.features.preflight_failed(self.owner,'2099-01-02',self.start,RetryLater('no')))
        self.features.channel_hub.emit.assert_not_called()


class QueuePreflightAlertTests(TestCase):
    setUp=fixture.QueuePreparationTests.setUp

    def test_order_failure_alerts_and_keeps_queue_running(self):
        self.app.features.preflight_failed=Mock()
        self.app.features.validate_client.side_effect=RetryLater('private')
        self.runtime.step()
        self.app.features.preflight_failed.assert_called_once()
        self.assertEqual(self.app.features.preflight_failed.call_args.args[-1],'orders')
        self.assertTrue(self.runtime.engine.running)

    def test_paused_or_late_callback_does_not_alert(self):
        self.app.features.preflight_failed=Mock()
        pending=[]
        self.app.work=lambda fn,done:pending.append(done) or True
        self.runtime.step()
        self.runtime.engine.command('queue_pause',{})
        pending[0](None,RetryLater('private'))
        self.app.features.preflight_failed.assert_not_called()

    def test_scheduled_login_failure_alerts_but_ordinary_keepalive_does_not(self):
        self.app.features.preflight_failed=Mock()
        self.clock=self.start-timedelta(seconds=300)
        with patch('identity.IdentityManager.validate',return_value=NS(state='network',label='network')):
            self.runtime.step()
        self.assertEqual(self.app.features.preflight_failed.call_args.args[-1],'login')
        self.app.features.preflight_failed.reset_mock()
        self.clock=self.start-timedelta(hours=2)
        self.runtime._last_keepalive-=601
        self.runtime._preflight_retry_at=0
        with patch('identity.IdentityManager.validate',return_value=NS(state='network',label='network')):
            self.runtime.step()
        self.app.features.preflight_failed.assert_not_called()

    def test_old_session_callback_and_transient_qualification_do_not_alert(self):
        self.app.features.preflight_failed=Mock()
        pending=[]
        self.app.work=lambda fn,done:pending.append(done) or True
        self.runtime.step()
        self.owner.client.session_generation+=1
        pending.pop()(None,RetryLater('private'))
        self.app.features.preflight_failed.assert_not_called()
        self.runtime._preflight_retry_at=0
        self.app.work=lambda fn,done:done(None,None) or True
        self.runtime.step()
        self.clock=self.start-timedelta(seconds=30)
        self.owner.warm_hot_path.side_effect=RetryLater('尚未开放')
        self.app.work=lambda fn,done:pending.append(done) or True
        self.runtime.step()
        pending.pop()(None,RetryLater('尚未开放'))
        self.app.features.preflight_failed.assert_not_called()
