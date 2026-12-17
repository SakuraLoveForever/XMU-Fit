"""Real ReminderService+Hub lifecycle; official records/providers are synthetic."""
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
import hashlib
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock,patch
import auth
from notification_channels import NotificationHub
from reminders import ReminderService,BJ
from orders import OfficialOrder,OrderSnapshot

class HubReminderLifecycleTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name);self.patcher=patch.object(auth,'ROOT',self.path/'private');self.patcher.start()
  self.now=datetime(2026,12,18,19,20,tzinfo=BJ).timestamp();self.account='a'*64
  self.order=OfficialOrder('synthetic-order','','2026-12-18','19:30-21:00','周五','翔安','翔安健身房','16','14','67','active','已预约')
  self.book=SimpleNamespace(account=self.account,fetch_orders=Mock(return_value=OrderSnapshot((self.order,),True,2)))
  self.service=ReminderService(self.path/'reminders.db',booking_factory=lambda:self.book,account_provider=lambda:self.account,clock=lambda:self.now)
  self.service.configure(True,15,False,False,wechat=True,system=True)
  self.sender=Mock(return_value='retry');self.native=Mock(return_value=True)
  self.make_hub()
 def make_hub(self,guards=True):
  self.hub=NotificationHub(self.path/'hub.db',windows_provider=self.native,pushplus_sender=self.sender,clock=lambda:self.now,reminder_guard=self.service.delivery_guard if guards else None,reminder_local_guard=self.service.local_delivery_guard if guards else None)
  self.hub.configure(pushplus=True,windows=True,token='synthetic-token')
 def tearDown(self):self.hub.close();self.service.close();self.patcher.stop();self.tmp.cleanup()
 def enqueue(self,channel='pushplus',metadata=True):
  return self.hub.emit('fitness_reminder',self.account,'2026-12-18','reminder','synthetic content',channels=(channel,),event_id='order',reminder_metadata=self.service.metadata_for(self.order,self.book.account) if metadata else None)
 def drain(self):
  for _ in range(200):
   self.hub.tick();time.sleep(.01)
   with self.hub._lock:workers=[t for _,t in self.hub._workers.values()]
   if not workers and self.hub._intake.unfinished_tasks==0:
    time.sleep(.12)
    self.hub.tick()
    with self.hub._lock:
     if not self.hub._workers:return
  self.fail('workers did not drain')
 def state(self):return next(r[3:] for r in self.hub.history('pushplus') if r[1]=='fitness_reminder')
 def test_retry_rechecks_cancelled_official_order_before_start(self):
  self.enqueue();self.drain();self.assertEqual(self.state(),('retry',1))
  before=self.book.fetch_orders.call_count;self.book.fetch_orders.return_value=OrderSnapshot((replace(self.order,state='cancelled'),),True,2)
  self.now+=60;self.drain();self.assertEqual(self.state(),('suppressed',1));self.sender.assert_called_once()
  self.assertGreater(self.book.fetch_orders.call_count,before)
 def test_retry_after_entry_time_never_calls_provider(self):
  self.now=datetime(2026,12,18,19,29,tzinfo=BJ).timestamp();self.enqueue();self.drain()
  self.now+=600;self.drain();self.assertEqual(self.state(),('suppressed',1));self.sender.assert_called_once()
 def test_disabled_reminder_does_not_spend_retry_budget(self):
  self.enqueue();self.drain();self.service.configure(False,15,False,False,wechat=True)
  self.now+=60;self.drain();self.assertEqual(self.state(),('guard_wait',1));self.sender.assert_called_once()
  self.service.configure(True,15,False,False,wechat=True);self.sender.return_value='accepted';self.now+=60
  self.drain();self.assertEqual(self.state(),('accepted',2))
 def test_network_guard_waits_without_repeated_remote_calls_and_other_kind_runs(self):
  self.enqueue();self.drain();self.book.fetch_orders.side_effect=TimeoutError('synthetic')
  self.now+=60;self.drain();self.assertEqual(self.state(),('guard_wait',1));count=self.book.fetch_orders.call_count
  self.drain();self.assertEqual(self.book.fetch_orders.call_count,count)
  self.sender.return_value='accepted'
  self.assertEqual(self.hub.emit('booking_success',self.account,'2026-12-19','success','body',channels=('pushplus',)),1)
  self.drain();self.assertEqual(self.sender.call_count,2)
  self.book.fetch_orders.side_effect=None;self.now+=60;self.drain();self.assertEqual(self.state(),('accepted',2))
 def test_restart_uses_persisted_metadata_and_rechecks_current_official_record(self):
  self.enqueue();self.drain();self.hub.close();self.book.fetch_orders.return_value=OrderSnapshot((replace(self.order,state='cancelled'),),True,2)
  self.now+=60;self.make_hub();self.drain();self.assertEqual(self.state(),('suppressed',1));self.sender.assert_called_once()
 def test_legacy_metadata_missing_and_unregistered_guards_do_not_send(self):
  self.enqueue(metadata=False);self.drain();self.assertEqual(self.state(),('suppressed',0));self.sender.assert_not_called()
  self.hub.close();self.make_hub(guards=False)
  self.hub.emit('fitness_reminder',self.account,'2026-12-18','x','x',channels=('pushplus',),event_id='other',reminder_metadata=self.service.metadata_for(self.order,self.account))
  self.drain();self.sender.assert_not_called();self.assertIn(('pending',0),[r[3:] for r in self.hub.history()])
 def test_late_guard_attachment_does_not_consume_or_delay_send_budget(self):
  self.hub.set_reminder_guards(None,None);self.now=datetime(2026,12,18,19,29,50,tzinfo=BJ).timestamp()
  self.sender.return_value='accepted';self.enqueue();self.drain()
  self.assertEqual(self.state(),('pending',0));self.sender.assert_not_called();self.book.fetch_orders.assert_not_called()
  self.hub.set_reminder_guards(self.service.delivery_guard,self.service.local_delivery_guard)
  self.drain();self.assertEqual(self.state(),('accepted',1));self.sender.assert_called_once()
 def test_native_final_dispatch_rechecks_time_disabled_and_account_without_network(self):
  for change in ('time','disabled','account'):
   with self.subTest(change=change):
    self.now=datetime(2026,12,18,19,20,tzinfo=BJ).timestamp();self.account='a'*64
    self.service.configure(True,15,False,False,wechat=True,system=True)
    self.hub.emit('fitness_reminder',self.account,'2026-12-18','x','x',channels=('windows',),event_id=change,reminder_metadata=self.service.metadata_for(self.order,self.account))
    end=time.monotonic()+1
    while self.hub._windows_requests.empty() and time.monotonic()<end:time.sleep(.01)
    self.assertFalse(self.hub._windows_requests.empty());checks=self.book.fetch_orders.call_count
    if change=='time':self.now+=660
    elif change=='disabled':self.service.configure(False,15,False,False,system=True)
    else:self.account='c'*64
    self.hub.tick();self.drain();self.native.assert_not_called();self.assertEqual(self.book.fetch_orders.call_count,checks)
 def test_official_checks_are_worker_only_and_switch_during_check_blocks_provider(self):
  entered=threading.Event();release=threading.Event();threads=[]
  def fetch():
   threads.append(threading.current_thread());entered.set();release.wait(2)
   return OrderSnapshot((self.order,),True,2)
  self.book.fetch_orders.side_effect=fetch
  try:
   self.enqueue();self.assertTrue(entered.wait(1));self.service.configure(False,15,False,False,wechat=True);release.set();self.drain()
  finally:release.set()
  self.sender.assert_not_called();self.assertTrue(all(t is not threading.main_thread() for t in threads));self.assertEqual(self.state(),('guard_wait',0))

if __name__=='__main__':unittest.main()
