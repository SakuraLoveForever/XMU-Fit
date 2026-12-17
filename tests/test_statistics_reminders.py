from pathlib import Path
from datetime import datetime,timedelta
from dataclasses import replace
from types import SimpleNamespace
import sqlite3
import tempfile
import time
import unittest
from statistics_store import StatisticsStore
from reminders import ReminderService,BJ
from orders import OfficialOrder,OrderSnapshot

class StatisticsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'stats.db';self.store=StatisticsStore(self.path,max_gap=60)
        self.addCleanup(self.store.close);self.assertTrue(self.store.ready.wait(2));self.at=time.time()
    def flush(self):self.store.queue.join()
    def slot(self,remaining):return SimpleNamespace(date='2026-12-18',time='19:30-21:00',remaining=remaining,occupation='available')
    def test_heartbeats_dedupe_gaps_do_not_infer_duration(self):
        for dt,n in ((0,1),(10,1),(20,0),(30,2),(200,2)):
            self.store.record([self.slot(n)],'account','16',self.at+dt)
        self.flush();data=self.store.details(account='account',now=self.at+210)
        self.assertEqual(len(data['rows']),4)
        self.assertEqual(data['rows'][0][7],2)
        self.assertEqual(data['observed_available_seconds'],10)
        self.assertEqual(data['gaps'],1)
        self.assertEqual(sum(data['appearances'].values()),3)
    def test_account_venue_isolation_retention_clear(self):
        self.store.record([self.slot(1)],'first','16',self.at-40*86400)
        self.store.record([self.slot(2)],'first','16',self.at)
        self.store.record([self.slot(3)],'second','16',self.at)
        self.store.record([self.slot(4)],'first','99',self.at)
        self.flush()
        self.assertEqual(len(self.store.details(account='first')['rows']),2)
        self.assertEqual(len(self.store.details(account='second')['rows']),1)
        self.store.clear();self.flush();self.assertEqual(self.store.details(account='first')['rows'],[])
    def test_task_telemetry_restart_dedupe_and_empty_denominators(self):
        self.assertIsNone(self.store.details(account='account')['success_rate'])
        self.store.task('account','2026-12-18','waiting','scheduled')
        self.store.task('account','2026-12-18','success','scheduled',wait_seconds=12)
        self.store.task('account','2026-12-18','unknown')
        self.store.task('account','2026-12-19','unknown')
        self.store.telemetry('sample-id','account',captcha_ok=True,response_ms=30)
        self.store.telemetry('sample-id','account',captcha_ok=False,response_ms=999)
        self.flush();data=self.store.details(account='account')
        self.assertEqual((data['targets'],data['confirmed'],data['unknown']),(2,1,1))
        self.assertEqual(data['success_rate'],.5);self.assertEqual(data['response_ms'],30)
        self.assertEqual(data['captcha_rate'],1);self.assertEqual(data['scheduled_success'],1)
        self.store.close();new=StatisticsStore(self.path);self.addCleanup(new.close);new.ready.wait(2)
        self.assertEqual(new.details(account='account')['targets'],2)
    def test_retention_persists_and_bad_storage_does_not_block(self):
        self.store.set_retention(7)
        other=StatisticsStore(self.path);self.addCleanup(other.close);other.ready.wait(2)
        self.assertEqual(other.retention_days,7)
        bad=StatisticsStore(Path(self.tmp.name)/'stats.db'/'invalid');self.addCleanup(bad.close);bad.ready.wait(2)
        start=time.perf_counter();bad.record([self.slot(2)],'account');self.assertLess(time.perf_counter()-start,.1)
        self.assertTrue(bad.error)

class ReminderTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'reminders.db';self.sent=[]
        self.service=ReminderService(self.path,lambda hook,secret,text:self.sent.append(text));self.addCleanup(self.service.close)
        self.now=datetime(2026,12,18,19,0,tzinfo=BJ)
        self.service.clock=lambda:self.now
        self.order=OfficialOrder('synthetic-order','','2026-12-18','19:30-21:00','周五','翔安','翔安健身房','16','14','67','active','有效预约')
        self.book=SimpleNamespace(account=('a'*64),fetch_orders=lambda:OrderSnapshot((self.order,),True,2))
    def test_disabled_by_default_and_channels_once_across_restart(self):
        self.service.check(self.book,now=self.now);self.assertEqual(self.sent,[])
        self.service.configure(True,30,True,True)
        self.service.check(self.book,now=self.now,hook='synthetic')
        self.service.check(self.book,now=self.now,hook='synthetic')
        self.assertEqual(len(self.sent),1);self.assertEqual(len(self.service.desktop_events(('a'*64))),1)
        other=ReminderService(self.path,lambda *args:self.fail('duplicate after restart'));self.addCleanup(other.close)
        other.check(self.book,now=self.now);self.assertEqual(other.desktop_events(('a'*64)),[])
    def test_cancelled_incomplete_past_other_venue_and_outside_window(self):
        self.service.configure(True,15,True,True)
        self.service.check(self.book,now=self.now);self.assertFalse(self.sent)
        for order,complete in ((replace(self.order,state='cancelled'),True),(self.order,False),(replace(self.order,stadium_id='99',venue='其他'),True)):
            self.book.fetch_orders=lambda o=order,c=complete:OrderSnapshot((o,),c,2)
            self.service.check(self.book,now=self.now+timedelta(minutes=20))
        self.book.fetch_orders=lambda:OrderSnapshot((self.order,),True,2)
        self.service.check(self.book,now=self.now+timedelta(minutes=31))
        self.assertFalse(self.sent)
    def test_delivery_unknown_reserved_and_no_automatic_resend(self):
        self.service.configure(True,60,False,True)
        attempts=[]
        def fail(*args):attempts.append(1);raise TimeoutError()
        self.service.sender=fail
        self.service.check(self.book,now=self.now);self.service.check(self.book,now=self.now)
        self.assertEqual(attempts,[1]);self.assertIn('人工核对',self.service.status)
    def test_new_channels_independent_of_feishu_and_deduped_across_restart(self):
        submitted=[]
        self.service.extra_sender=lambda channel,text,event_id,account,metadata:submitted.append((channel,event_id,account))
        self.service.sender=lambda *args:self.fail('feishu disabled')
        self.service.configure(True,30,False,False,wechat=True,system=True)
        self.service.check(self.book,now=self.now)
        self.service.check(self.book,now=self.now)
        self.assertEqual([r[0] for r in submitted],['wechat','system'])
        self.assertEqual(len(set(r[1] for r in submitted)),2)
        self.assertTrue(all(r[2]==('a'*64) for r in submitted))
        other=ReminderService(self.path,extra_sender=lambda *args:self.fail('repeat after restart'))
        try:
            self.assertTrue(other.wechat);self.assertTrue(other.system)
            self.assertFalse(other.feishu);self.assertFalse(other.desktop)
            other.check(self.book,now=self.now)
        finally:other.close()

    def test_master_channel_gate_skips_without_consuming_dedup(self):
        submitted=[]
        allowed={'wechat':True,'system':True,'feishu':False,'desktop':False}
        self.service.channel_enabled=lambda channel:allowed.get(channel,False)
        self.service.extra_sender=lambda *args:submitted.append(args[0])
        self.service.configure(True,30,True,True,wechat=True,system=True)
        self.service.check(self.book,now=self.now)
        self.assertEqual(submitted,['wechat','system']);self.assertEqual(self.sent,[])
        self.assertEqual(self.service.desktop_events(('a'*64)),[])
        allowed['feishu']=True
        self.service.check(self.book,now=self.now)
        self.assertEqual(len(self.sent),1)
        self.assertEqual(submitted,['wechat','system'])

    def test_new_channels_official_cancel_and_failure_protected(self):
        submitted=[]
        self.service.extra_sender=lambda *args:submitted.append(args) or False
        self.service.configure(True,60,False,False,wechat=True,system=True)
        self.book.fetch_orders=lambda:OrderSnapshot((replace(self.order,state='cancelled'),),True,2)
        self.service.check(self.book,now=self.now)
        self.assertEqual(submitted,[])
        self.book.fetch_orders=lambda:OrderSnapshot((self.order,),False,2)
        self.service.check(self.book,now=self.now)
        self.assertEqual(submitted,[])
        self.book.fetch_orders=lambda:OrderSnapshot((self.order,),True,2)
        self.service.check(self.book,now=self.now);self.service.check(self.book,now=self.now)
        self.assertEqual(len(submitted),2)
        self.assertIn('人工核对',self.service.status)

    def test_account_separation_stop_and_settings_validation(self):
        self.service.configure(True,60,True,False)
        self.service.check(self.book,now=self.now)
        self.assertEqual(self.service.desktop_events('another-account'),[])
        with self.assertRaises(ValueError):self.service.configure(True,0)
        with self.assertRaises(ValueError):self.service.configure(True,30,False,False)
        self.service.close();self.service.check(self.book,now=self.now)
        self.assertEqual(self.service.desktop_events(('a'*64)),[])
