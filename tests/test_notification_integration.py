"""Multi-channel orchestration; no external messages or native UI automation."""
import unittest
from dataclasses import replace
from unittest.mock import Mock,patch
import test_gui as fixtures
gui=fixtures.gui
slot=fixtures.slot
from orders import OfficialOrder,OrderSnapshot,ReconcileResult


class NotificationIntegrationTests(unittest.TestCase):
    def setUp(self):
        fixtures.WindowTests.setUp(self)
        fixtures.WindowTests.sync_worker(self)
        import hashlib
        self.owner=hashlib.sha256(b'synthetic-account').hexdigest()
        self.app.client.account=self.owner

    def metadata(self):
        import hashlib
        return dict(account=self.owner,order_identity=hashlib.sha256(b"synthetic-order|2026-12-18|19:30-21:00").hexdigest(),date="2026-12-18",time="19:30-21:00")

    def tearDown(self):
        fixtures.WindowTests.tearDown(self)

    def disable_feishu(self):
        self.app.features.notifications.set(False)
        self.app.features.notification_master_changed()

    def test_success_routes_extras_with_feishu_off(self):
        self.disable_feishu()
        self.app.monitoring=True
        value=replace(slot(),_confirmed=True)
        with patch.object(self.app.features.channel_hub,'emit',return_value=2) as enqueue,patch.object(gui,'notify') as feishu:
            self.app.automatic(value,self.app.generation)
        enqueue.assert_called_once()
        self.assertEqual(enqueue.call_args.args[:3],('booking_success',self.owner,value.date))
        feishu.assert_not_called()
        self.assertIsNone(self.app.pending)

    def test_unknown_response_routes_no_success(self):
        self.disable_feishu()
        self.app.monitoring=True
        self.app.client.auto_book.side_effect=gui.SafeError('预约结果未知，请人工核对')
        with patch.object(self.app.features.channel_hub,'emit',return_value=0) as enqueue:
            self.app.automatic(slot(),self.app.generation)
        self.assertNotIn('booking_success',[call.args[0] for call in enqueue.call_args_list])

    def test_official_recovered_success_routes_extras_with_feishu_off(self):
        self.disable_feishu()
        record=OfficialOrder('offline-order','','2026-12-18','19:30-21:00','周五','翔安','翔安健身房','16','14','67','active','有效预约')
        result=ReconcileResult(OrderSnapshot((record,),True,1),confirmed=(record,))
        with patch.object(self.app.features.channel_hub,'emit',return_value=2) as enqueue,patch.object(gui,'notify') as feishu:
            self.app.features.apply_reconciliation(result)
        self.assertEqual(enqueue.call_args.args[:3],('booking_success',self.owner,record.date))
        self.assertIn(record.date,self.app.completed_dates)
        feishu.assert_not_called()

    def test_feishu_master_stops_events_and_reminders_without_affecting_extras(self):
        self.disable_feishu()
        with patch.object(self.app.features.event_notifier,'emit') as feishu,patch.object(self.app.features.channel_hub,'emit',return_value=1) as enqueue:
            self.app.features.event('login_expired','登录失效')
        feishu.assert_not_called()
        self.assertEqual(enqueue.call_args.args[0],'login_expired')
        self.assertFalse(self.app.features.reminder_channel_enabled('feishu'))
        hub=self.app.features.channel_hub
        hub.settings['windows']=True;hub.categories['fitness_reminder']['windows']=True
        self.assertTrue(self.app.features.reminder_channel_enabled('system'))
        with patch.object(hub,'emit',return_value=1) as enqueue:
            self.assertTrue(self.app.features.extra_reminder('system','健身提醒 2026-12-18 19:30','order-fixture',self.owner,self.metadata()))
        self.assertEqual(enqueue.call_args.kwargs['channels'],('system',))
        self.assertEqual(enqueue.call_args.kwargs['event_id'],'order-fixture')

    def test_windows_provider_uses_prepared_runtime_only(self):
        runtime=Mock();runtime.notify.return_value=True
        self.app.runtime=runtime
        self.assertEqual(self.app.features.windows_notice('title','body',False),'retry')
        runtime.notify.assert_not_called()
        self.app.features.windows_ready=True
        self.assertEqual(self.app.features.windows_notice('title','body',False),'accepted')
        runtime.notify.assert_called_once_with('title','body',False)
        runtime.enable_tray.assert_not_called()

    def test_paused_feishu_queue_is_retained(self):
        self.app.pending=(self.app.hook.get(),'',slot())
        self.disable_feishu()
        with patch.object(gui,'notify') as feishu:self.app.send_notices()
        feishu.assert_not_called()
        self.assertIsNotNone(self.app.pending)

    def test_real_hub_independent_channels_with_fake_providers(self):
        import time
        self.disable_feishu()
        hub=self.app.features.channel_hub
        push=Mock(return_value='accepted')
        hub.sender=push
        runtime=Mock();runtime.notify.return_value=True
        self.app.runtime=runtime;self.app.features.windows_ready=True
        categories={kind:{'pushplus':True,'windows':True} for kind in ('booking_success','events','fitness_reminder')}
        hub.configure(pushplus=True,windows=True,token='synthetic-test-token',categories=categories,events={'login_expired':{'pushplus':True,'windows':True}})
        from datetime import datetime
        from reminders import BJ
        moment=datetime(2026,12,18,19,29,tzinfo=BJ)
        hub.clock=lambda:moment.timestamp()
        service=self.app.features.reminders
        service.clock=lambda:moment
        service.account_provider=lambda:self.owner
        order=OfficialOrder('synthetic-order','','2026-12-18','19:30-21:00','周五','翔安','翔安健身房','16','14','67','active','有效预约')
        from types import SimpleNamespace
        service.booking_factory=lambda:SimpleNamespace(account=self.owner,fetch_orders=lambda:OrderSnapshot((order,),True,1))
        service.configure(True,15,False,False,wechat=True,system=True)
        self.app.monitoring=True
        self.app.automatic(replace(slot(),_confirmed=True),self.app.generation)
        self.app.features.event('login_expired','登录已过期')
        for channel in ('wechat','system'):
            self.assertTrue(self.app.features.extra_reminder(channel,'提醒：2026-12-18 19:30','synthetic-order',self.owner,self.metadata()))
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            hub.tick()
            rows=hub.history()
            if len(rows)==6 and all(row[3]=='accepted' for row in rows):break
            time.sleep(.01)
        self.assertEqual(len(rows),6)
        self.assertTrue(all(row[3]=='accepted' for row in rows),rows)
        self.assertEqual(push.call_count,3)
        self.assertEqual(runtime.notify.call_count,3)
        self.assertTrue(all(call.args[2] is False for call in runtime.notify.call_args_list))
        self.assertIsNone(self.app.pending)

    def test_reminder_factory_uses_snapshot_without_original_booking_lock(self):
        import threading
        from pathlib import Path
        source=gui.Booking('fixture-sid','fixture-user',state_path=Path(self.task_temp.name)/'fixture-orders.db')
        self.app.client=source
        self.app.features.capture_reminder_session({'sid':'fixture-sid','uid':'fixture-user'})
        reader=self.app.features.new_reminder_booking()
        done=threading.Event();apis=[]
        def fresh(api, *, active_only):
            apis.append(api);return OrderSnapshot((),True,1)
        source._lock.acquire()
        try:
            with patch('orders.fetch_orders',side_effect=fresh) as fetch:
                worker=threading.Thread(target=lambda:(reader.fetch_orders(),done.set()))
                worker.start();self.assertTrue(done.wait(.3));worker.join(1)
                fetch.assert_called_once_with(apis[0], active_only=True)
        finally:source._lock.release()
        self.assertEqual(reader.account,source.account)
        self.assertIsNot(apis[0].client,source.client)
        self.app.features._reminder_session=None
        self.assertIsNone(self.app.features.new_reminder_booking())
        self.assertEqual(self.app.features.reminder_account(),'')

    def test_reminder_account_snapshot_revokes_previous_account(self):
        from reminder_context import ReminderSession
        from datetime import datetime
        from reminders import BJ
        hub=self.app.features.channel_hub
        hub.settings['pushplus']=True;hub.categories['fitness_reminder']['pushplus']=True
        service=self.app.features.reminders
        service.configure(True,15,False,False,wechat=True)
        self.app.features._reminder_session=ReminderSession('sid','uid',self.owner)
        moment=datetime(2026,12,18,19,29,tzinfo=BJ)
        self.assertEqual(service.local_delivery_guard(self.metadata(),'pushplus',now=moment),'allow')
        self.app.features._reminder_session=ReminderSession('new-sid','new-uid','f'*64)
        self.assertEqual(service.local_delivery_guard(self.metadata(),'pushplus',now=moment),'terminal')


if __name__=='__main__':unittest.main()
