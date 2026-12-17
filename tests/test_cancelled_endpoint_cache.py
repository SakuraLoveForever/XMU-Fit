from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
import uuid
from unittest.mock import Mock,patch
from booking import Booking,Slot,SafeError
from orders import OfficialOrder,OrderSnapshot
from xdty_booking.api.endpoints import XdtyApi
import xdty_booking.api.endpoints as endpoints

class CancelledEndpointCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.uid='cache-test-'+uuid.uuid4().hex
        self.b=Booking('synthetic-session',self.uid,state_path=Path(self.tmp.name)/'orders.sqlite3')
        self.slot=Slot('2026-12-18','19:30-21:00',1,'slot-1','67','翔安健身房','5','周五',0)
        self.http=Mock();self.b.api=XdtyApi(self.http,self.uid)
        self.b._fresh=Mock(return_value=self.slot)
        self.record=OfficialOrder('confirmed-order','','2026-12-18','19:30-21:00','周五','翔安','翔安健身房','16','14','67','active','有效预约')
        self.addCleanup(self.clear_own_cache)
    def clear_own_cache(self):
        with endpoints._order_lock:
            for key in set(endpoints._completed_orders)|endpoints._uncertain_orders|set(endpoints._order_contexts):
                if key[0].startswith(self.uid):
                    endpoints._completed_orders.pop(key,None);endpoints._uncertain_orders.discard(key);endpoints._order_contexts.pop(key,None)
    def response(self):return Mock(status_code=200,json=Mock(return_value={'status':1,'data':{'order_id':'confirmed-order'}}))
    def submit(self):
        self.b._prepared=self.slot.key;self.b._prepared_at=time.monotonic()
        self.b.submit(self.slot,'ABCD')
    def snapshot(self,state='cancelled',complete=True):
        return OrderSnapshot((replace(self.record,state=state,status_text='已取消' if state=='cancelled' else '有效预约'),),complete,2)
    def first(self,lost=False):
        self.http.post.side_effect=[TimeoutError('synthetic-response-loss') if lost else self.response(),self.response()]
        if lost:
            with self.assertRaises(SafeError):self.submit()
        else:self.submit()
        self.b.reconcile_orders(self.snapshot('active'))
    def test_real_endpoint_success_and_response_loss_can_resubmit_after_strong_cancel(self):
        for lost in (False,True):
            with self.subTest(lost=lost):
                if lost:
                    self.clear_own_cache()
                    with self.b._db() as db:
                        db.execute('DELETE FROM orders');db.execute('DELETE FROM order_meta')
                self.http.reset_mock()
                self.first(lost)
                self.assertEqual(self.http.post.call_count,1)
                calls_before=self.http.post.call_count
                res=self.b.reconcile_orders(self.snapshot())
                self.assertEqual(res.unlocked,(self.slot.date,));self.assertIsNone(self.b.day_state(self.slot.date))
                self.submit()
                self.assertEqual(self.http.post.call_count,calls_before+1)
                self.assertEqual(self.b.day_state(self.slot.date),'success')
    def test_unidentified_lost_response_never_unlocks_without_prior_official_identification(self):
        self.http.post.side_effect=[TimeoutError('synthetic-response-loss')]
        with self.assertRaises(SafeError):self.submit()
        self.assertEqual(self.b.reconcile_orders(self.snapshot()).unlocked,())
        with self.assertRaises(SafeError):self.submit()
        self.assertEqual(self.http.post.call_count,1)

    def test_incomplete_or_inflight_cancel_never_unlocks_or_retries(self):
        self.first(True)
        self.assertEqual(self.b.reconcile_orders(self.snapshot(complete=False)).unlocked,())
        endpoints._order_lock.acquire()
        try:self.assertEqual(self.b.reconcile_orders(self.snapshot()).unlocked,())
        finally:endpoints._order_lock.release()
        with self.assertRaises(SafeError):self.submit()
        self.assertEqual(self.http.post.call_count,1)
    def test_other_cache_identities_survive_and_rollback_preserves_both_guards(self):
        self.first()
        sentinels=[(self.uid+'-other',16,14,self.slot.date,'other'),(self.uid,16,14,'2026-12-19','other'),(self.uid,16,14,self.slot.date,'other-time')]
        with endpoints._order_lock:
            for key in sentinels:
                endpoints._uncertain_orders.add(key);endpoints._order_contexts[key]=('18:00-19:00','67','other-order')
        original=self.b._db
        @contextmanager
        def failed_commit():
            with original() as db:
                yield db
                raise sqlite3.OperationalError('synthetic commit failure')
        with patch.object(self.b,'_db',failed_commit):
            with self.assertRaises(sqlite3.OperationalError):self.b.reconcile_orders(self.snapshot())
        self.assertEqual(self.b.day_state(self.slot.date),'success')
        key=(self.uid,16,14,self.slot.date,self.slot.interval_id)
        self.assertIn(key,endpoints._completed_orders)
        self.b.reconcile_orders(self.snapshot())
        self.assertNotIn(key,endpoints._completed_orders)
        self.assertTrue(all(k in endpoints._uncertain_orders for k in sentinels))
