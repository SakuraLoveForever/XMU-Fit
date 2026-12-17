from dataclasses import replace
from datetime import datetime,timedelta
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock,patch
from reminders import ReminderService,BJ
from orders import OfficialOrder,OrderSnapshot

class ReminderDeliveryGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.clock=[datetime(2026,12,18,19,29,tzinfo=BJ)]
        self.account='a'*64;self.authorized=[self.account]
        self.order=OfficialOrder('synthetic-order','','2026-12-18','19:30-21:00','周五','翔安','翔安健身房','16','14','67','active','已预约')
        self.book=SimpleNamespace(account=self.account,fetch_orders=Mock(return_value=OrderSnapshot((self.order,),True,2)))
        self.service=ReminderService(Path(self.tmp.name)/'reminder.db',booking_factory=lambda:self.book,account_provider=lambda:self.authorized[0],clock=lambda:self.clock[0])
        self.addCleanup(self.service.close);self.service.configure(True,15,False,False,wechat=True,system=True)
        self.metadata=self.service.metadata_for(self.order,self.account)
    def test_every_attempt_reads_fresh_official_state_cancelled_no_delivery(self):
        self.assertEqual(self.service.delivery_guard(self.metadata,'pushplus'),'allow')
        self.book.fetch_orders.return_value=OrderSnapshot((replace(self.order,state='cancelled'),),True,2)
        self.assertEqual(self.service.delivery_guard(self.metadata,'pushplus'),'terminal')
        self.assertEqual(self.book.fetch_orders.call_count,2)
    def test_disable_reenable_account_change_missing_metadata_and_expiry(self):
        self.service.configure(False,15,False,False,wechat=True,system=True)
        self.assertEqual(self.service.delivery_guard(self.metadata,'pushplus'),'disabled')
        self.service.configure(True,15,False,False,wechat=True,system=True)
        self.assertEqual(self.service.delivery_guard(self.metadata,'pushplus'),'allow')
        self.authorized[0]='b'*64
        self.assertEqual(self.service.delivery_guard(self.metadata,'pushplus'),'terminal')
        self.authorized[0]=self.account
        self.assertEqual(self.service.delivery_guard(None,'pushplus'),'terminal')
        self.clock[0]+=timedelta(minutes=10)
        self.assertEqual(self.service.delivery_guard(self.metadata,'pushplus'),'terminal')
    def test_incomplete_or_network_wait_and_local_guard_is_io_free(self):
        self.book.fetch_orders.return_value=OrderSnapshot((self.order,),False,1)
        self.assertEqual(self.service.delivery_guard(self.metadata,'windows'),'wait')
        self.book.fetch_orders.side_effect=TimeoutError()
        self.assertEqual(self.service.delivery_guard(self.metadata,'windows'),'wait')
        with patch.object(self.service,'_db',side_effect=AssertionError('local guard cannot read db')):
            self.assertEqual(self.service.local_delivery_guard(self.metadata,'windows'),'allow')
    def test_restart_uses_persisted_disabled_settings_and_live_session(self):
        self.service.configure(False,15,False,False,wechat=True,system=True)
        restarted=ReminderService(self.service.path,booking_factory=lambda:self.book,account_provider=lambda:self.account,clock=lambda:self.clock[0])
        try:self.assertEqual(restarted.delivery_guard(self.metadata,'pushplus'),'disabled')
        finally:restarted.close()
    def test_slow_fresh_check_crossing_start_rejects(self):
        def fetch():
            self.clock[0]+=timedelta(minutes=2)
            return OrderSnapshot((self.order,),True,2)
        self.book.fetch_orders.side_effect=fetch
        self.assertEqual(self.service.delivery_guard(self.metadata,'pushplus'),'terminal')
    def test_later_initial_channel_crossing_start_does_not_send(self):
        calls=[]
        def sender(channel,text,event_id,account,metadata):
            calls.append((channel,metadata));self.clock[0]+=timedelta(minutes=2)
        self.service.extra_sender=sender
        self.service.check(self.book,now=self.clock[0])
        self.assertEqual([row[0] for row in calls],['wechat'])
        self.assertEqual(set(calls[0][1]),{'account','order_identity','date','time'})
        self.assertNotIn('synthetic-order',str(calls[0][1]))
        self.service.check(self.book,now=self.clock[0]);self.assertEqual(len(calls),1)
