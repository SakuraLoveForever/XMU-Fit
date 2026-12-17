"""Offline independent slot locks, migration, cancellation and account isolation."""
from dataclasses import replace
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock

from booking import Booking, Slot, SafeError, Cancelled, CaptchaRejected
from orders import OfficialOrder, OrderSnapshot

class MultiLedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'orders.db'
        self.b=Booking('synthetic','multi-test',state_path=self.path,multi=True)
        self.first=Slot('2026-12-20','10:00-11:00',3,'one','67','synthetic gym','7','周日',0)
        self.second=replace(self.first,time='11:00-12:00',interval_id='two')
        self.b.api=Mock()
        self.b.api.add_order.side_effect=lambda **kw:dict(status=1,data={'order_id':kw['interval_id']})
        self.b._fresh=lambda slot:slot
    def submit(self,slot,booking=None):
        b=booking or self.b
        b._prepared=slot.key;b._prepared_at=time.monotonic()
        b.submit(slot,'ABCD')
    def record(self,slot=None,**kw):
        slot=slot or self.first
        values=dict(order_id=slot.interval_id,order_num='',date=slot.date,time=slot.time,week='周日',campus='翔安',venue='synthetic gym',stadium_id='16',venue_id='14',area_id=slot.column_id,state='active',status_text='有效预约')
        values.update(kw)
        return OfficialOrder(**values)
    def snapshot(self,*records,complete=True,history_omitted=False):
        return OrderSnapshot(records,complete,2,history_omitted=history_omitted)
    def test_two_times_same_day_and_restart(self):
        self.submit(self.first);self.submit(self.second)
        self.assertEqual(self.b.api.add_order.call_count,2)
        self.assertIsNone(self.b.day_state(self.first.date))
        self.assertEqual(self.b.slot_state(self.first),'success')
        restarted=Booking('new-session','multi-test',state_path=self.path,multi=True)
        self.assertEqual(restarted.slot_state(self.second),'success')
        with self.assertRaises(SafeError):self.submit(self.first)
        self.assertEqual(self.b.api.add_order.call_count,2)
    def test_change_court_same_time_does_not_duplicate(self):
        self.submit(self.first)
        another=replace(self.first,column_id='68',interval_id='other-court')
        self.assertEqual(self.b.slot_state(another),'success')
        with self.assertRaises(SafeError):self.submit(another)
    def test_unknown_is_persistent_and_other_slot_remains_available(self):
        self.b.api.add_order.side_effect=TimeoutError('synthetic')
        with self.assertRaises(SafeError):self.submit(self.first)
        restarted=Booking('new-session','multi-test',state_path=self.path,multi=True)
        self.assertEqual(restarted.slot_state(self.first),'unknown')
        self.assertIsNone(restarted.slot_state(self.second))
        with self.assertRaises(SafeError):self.submit(self.first)
        self.assertEqual(self.b.api.add_order.call_count,1)
    def test_rejection_and_gate_cancel_release_only_attempt(self):
        self.submit(self.first)
        self.b.api.add_order.side_effect=None
        self.b.api.add_order.return_value={'status':0,'info':'验证码错误'}
        with self.assertRaises(CaptchaRejected):self.submit(self.second)
        self.assertEqual(self.b.slot_state(self.first),'success')
        self.assertIsNone(self.b.slot_state(self.second))
        self.b._prepared=self.second.key;self.b._prepared_at=time.monotonic()
        with self.assertRaises(Cancelled):self.b.submit(self.second,'ABCD',submit_gate=lambda:False)
        self.assertIsNone(self.b.slot_state(self.second))
        self.assertEqual(self.b.api.add_order.call_count,2)
    def test_account_and_stadium_isolation(self):
        self.submit(self.first)
        other=Booking('synthetic','another-user',state_path=self.path,multi=True)
        self.assertIsNone(other.slot_state(self.first))
        self.b.STADIUM=24;self.b.VENUE=30
        self.assertIsNone(self.b.slot_state(self.first))
        self.submit(self.first)
        self.assertEqual(self.b.api.add_order.call_count,2)
    def test_official_active_import_blocks_same_slot(self):
        self.b.reconcile_orders(self.snapshot(self.record()))
        self.assertEqual(self.b.slot_state(self.first),'success')
        self.assertIsNone(self.b.slot_state(self.second))
    def test_exact_cancellation_unlocks_only_one_time(self):
        self.submit(self.first);self.submit(self.second)
        result=self.b.reconcile_orders(self.snapshot(self.record(state='cancelled'),self.record(self.second)))
        self.assertEqual(result.unlocked,(self.first.date,))
        self.assertIsNone(self.b.slot_state(self.first))
        self.assertEqual(self.b.slot_state(self.second),'success')
        self.submit(self.first)
        self.assertEqual(self.b.api.add_order.call_count,3)
    def test_missing_incomplete_or_conflicting_cancellation_never_unlocks(self):
        self.submit(self.first)
        scenarios=(self.snapshot(),self.snapshot(self.record(state='cancelled'),complete=False),
                   self.snapshot(self.record(state='cancelled'),history_omitted=True),
                   self.snapshot(self.record(state='cancelled',order_id='different')),
                   self.snapshot(self.record(state='cancelled'),self.record(order_id='conflict')))
        for snap in scenarios:
            self.b.reconcile_orders(snap)
            self.assertEqual(self.b.slot_state(self.first),'success')
    def test_persisted_order_id_can_supply_omitted_scope_only(self):
        self.submit(self.first)
        cancelled=self.record(state='cancelled',stadium_id='',venue_id='',area_id='')
        self.b.reconcile_orders(self.snapshot(cancelled))
        self.assertIsNone(self.b.slot_state(self.first))
        self.submit(self.first)
        self.b.reconcile_orders(self.snapshot(replace(cancelled,venue_id='unexpected')))
        self.assertEqual(self.b.slot_state(self.first),'success')
    def test_unknown_without_identifier_not_unlocked_by_other_cancel(self):
        self.b.api.add_order.side_effect=TimeoutError('synthetic')
        with self.assertRaises(SafeError):self.submit(self.first)
        cancelled=self.record(state='cancelled',stadium_id='',venue_id='',area_id='')
        self.b.reconcile_orders(self.snapshot(cancelled))
        self.assertEqual(self.b.slot_state(self.first),'unknown')
        self.b.reconcile_orders(self.snapshot(self.record()))
        self.assertEqual(self.b.slot_state(self.first),'success')
        self.b.reconcile_orders(self.snapshot(cancelled))
        self.assertIsNone(self.b.slot_state(self.first))
    def legacy(self,meta=True):
        with self.b._db() as db:
            db.execute('INSERT INTO orders VALUES (?,?,?)',(self.b.account,self.first.date,'unknown'))
            if meta:db.execute('INSERT INTO order_meta VALUES (?,?,?,?,?)',(self.b.account,self.first.date,self.first.time,self.first.column_id,self.first.interval_id))
    def test_legacy_unknown_blocks_day_until_strong_official_identification(self):
        self.legacy()
        self.assertEqual(self.b.slot_state(self.second),'unknown')
        self.b.reconcile_orders(self.snapshot(self.record(self.second)))
        self.assertEqual(self.b.slot_state(self.second),'unknown')
        self.b.reconcile_orders(self.snapshot(self.record()))
        self.assertIsNone(self.b.day_state(self.first.date))
        self.assertEqual(self.b.slot_state(self.first),'success')
        self.assertEqual(self.b.slot_state(self.second),'success')
        with self.b._db() as db:self.assertEqual(db.execute('SELECT state FROM orders').fetchone()[0],'unknown')
    def test_legacy_unidentified_record_stays_locked(self):
        self.legacy(meta=False)
        self.b.reconcile_orders(self.snapshot(self.record(),self.record(state='cancelled')))
        self.assertEqual(self.b.day_state(self.first.date),'unknown')

    def test_conflicting_unattributed_order_prevents_cancellation_unlock(self):
        self.submit(self.first)
        conflict=self.record(order_id='other',stadium_id='',venue_id='',area_id='',state='unknown')
        self.b.reconcile_orders(self.snapshot(self.record(state='cancelled'),conflict))
        self.assertEqual(self.b.slot_state(self.first),'success')

    def test_legacy_marker_does_not_hide_a_later_legacy_attempt(self):
        self.legacy()
        self.b.reconcile_orders(self.snapshot(self.record()))
        self.assertIsNone(self.b.day_state(self.first.date))
        with self.b._db() as db:
            db.execute("UPDATE order_meta SET slot_time=?,order_id='' WHERE account=? AND day=?",(self.second.time,self.b.account,self.first.date))
        self.assertEqual(self.b.day_state(self.first.date),'unknown')

    def test_two_instances_never_submit_same_slot_twice(self):
        other=Booking('synthetic','multi-test',state_path=self.path,multi=True)
        other.api=Mock()
        other.api.add_order.return_value={'status':1,'data':{'order_id':'other'}}
        barrier=threading.Barrier(2)
        for b in (self.b,other):
            b._fresh=lambda slot:(barrier.wait(3),slot)[1]
            b._prepared=self.first.key;b._prepared_at=time.monotonic()
        errors=[]
        def submit(b):
            try:b.submit(self.first,'ABCD')
            except SafeError as e:errors.append(e)
        workers=[threading.Thread(target=submit,args=(b,)) for b in (self.b,other)]
        for w in workers:w.start()
        for w in workers:w.join(5)
        self.assertTrue(all(not w.is_alive() for w in workers))
        self.assertEqual(len(errors),1)
        self.assertEqual(self.b.api.add_order.call_count+other.api.add_order.call_count,1)
        self.assertEqual(self.b.slot_state(self.first),'success')

    def missing_scope(self,**kw):
        return self.record(stadium_id='',venue_id='',area_id='',**kw)

    def test_official_missing_scope_blocks_its_time_on_new_machine(self):
        self.b.reconcile_orders(self.snapshot(self.missing_scope()))
        self.assertEqual(self.b.slot_state(self.first),'success')
        self.assertEqual(self.b.locked_times(self.first.date),{self.first.time:'success'})
        self.assertIsNone(self.b.slot_state(self.second))
        with self.assertRaises(SafeError):self.submit(self.first)
        self.b.api.add_order.assert_not_called()
        restarted=Booking('new-session','multi-test',state_path=self.path,multi=True)
        self.assertEqual(restarted.slot_state(self.first),'success')
        other=Booking('new-session','different-user',state_path=self.path,multi=True)
        self.assertIsNone(other.slot_state(self.first))

    def test_missing_scope_lock_survives_empty_partial_history_or_wrong_cancel(self):
        self.b.reconcile_orders(self.snapshot(self.missing_scope()))
        cancelled=self.missing_scope(state='cancelled')
        for snap in (self.snapshot(),self.snapshot(cancelled,complete=False),
                     self.snapshot(cancelled,history_omitted=True),
                     self.snapshot(replace(cancelled,order_id='different')),
                     self.snapshot(replace(cancelled,time=self.second.time)),
                     self.snapshot(cancelled,self.missing_scope())):
            self.b.reconcile_orders(snap)
            self.assertEqual(self.b.slot_state(self.first),'success')

    def test_complete_exact_cancel_releases_only_that_official_order(self):
        self.b.reconcile_orders(self.snapshot(self.missing_scope(),self.record(self.second,stadium_id='',venue_id='',area_id='')))
        self.b.reconcile_orders(self.snapshot(self.missing_scope(state='cancelled')))
        self.assertIsNone(self.b.slot_state(self.first))
        self.assertEqual(self.b.slot_state(self.second),'success')
        self.assertEqual(self.b.locked_times(self.first.date),{self.second.time:'success'})

    def test_cancel_unattributed_order_never_releases_local_unknown(self):
        with self.b._db() as db:self.b._journal_attempt(db,self.first,'unknown')
        self.b.reconcile_orders(self.snapshot(self.missing_scope(order_id='foreign')))
        self.b.reconcile_orders(self.snapshot(self.missing_scope(order_id='foreign',state='cancelled')))
        self.assertEqual(self.b.slot_state(self.first),'unknown')
        self.assertEqual(self.b.locked_times(self.first.date)[self.first.time],'unknown')

    def test_later_known_scope_moves_lock_without_blocking_other_stadium(self):
        self.b.reconcile_orders(self.snapshot(self.missing_scope()))
        self.b.reconcile_orders(self.snapshot(self.record()))
        with self.b._db() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM order_unattributed').fetchone()[0],0)
        self.assertEqual(self.b.slot_state(self.first),'success')
        self.b.STADIUM=24;self.b.VENUE=30
        self.assertIsNone(self.b.slot_state(self.first))

    def test_known_local_id_does_not_create_unattributed_lock(self):
        self.submit(self.first)
        self.b.reconcile_orders(self.snapshot(self.missing_scope()))
        with self.b._db() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM order_unattributed').fetchone()[0],0)
        self.b.STADIUM=24;self.b.VENUE=30
        self.assertIsNone(self.b.slot_state(self.first))

    def test_two_unattributed_orders_same_time_require_both_cancelled(self):
        self.b.reconcile_orders(self.snapshot(self.missing_scope(),self.missing_scope(order_id='second')))
        self.b.reconcile_orders(self.snapshot(self.missing_scope(state='cancelled')))
        self.assertEqual(self.b.slot_state(self.first),'success')
        self.b.reconcile_orders(self.snapshot(self.missing_scope(order_id='second',state='cancelled')))
        self.assertIsNone(self.b.slot_state(self.first))

    def test_unidentified_official_active_record_stays_conservative(self):
        self.b.reconcile_orders(self.snapshot(self.missing_scope(order_id='')))
        self.b.reconcile_orders(self.snapshot(self.missing_scope(order_id='',state='cancelled')))
        self.assertEqual(self.b.slot_state(self.first),'success')

    def whole_cancel(self,oid=None,**changes):
        values=dict(order_id=oid or self.first.interval_id,date='',time='',state='cancelled',
                    stadium_id='',venue_id='',area_id='',whole_cancelled=True)
        values.update(changes)
        return replace(self.record(),**values)

    def test_whole_cancel_with_cleared_details_unlocks_known_slot_only(self):
        self.submit(self.first);self.submit(self.second)
        result=self.b.reconcile_orders(self.snapshot(self.whole_cancel()))
        self.assertEqual(result.unlocked,(self.first.date,))
        self.assertIsNone(self.b.slot_state(self.first))
        self.assertEqual(self.b.slot_state(self.second),'success')
        self.assertEqual(result.snapshot.records[0].date,self.first.date)

    def test_whole_cancel_unlocks_unattributed_order_without_touching_unknown(self):
        self.b.reconcile_orders(self.snapshot(self.missing_scope()))
        with self.b._db() as db:self.b._journal_attempt(db,self.second,'unknown')
        self.b.reconcile_orders(self.snapshot(self.whole_cancel()))
        self.assertIsNone(self.b.slot_state(self.first))
        self.assertEqual(self.b.slot_state(self.second),'unknown')

    def test_whole_cancel_legacy_identifier_uses_original_cache_path(self):
        self.legacy()
        self.b.reconcile_orders(self.snapshot(self.whole_cancel()))
        self.assertIsNone(self.b.day_state(self.first.date))

    def test_whole_cancel_requires_complete_unambiguous_and_nonconflicting_proof(self):
        self.submit(self.first)
        for snap in (self.snapshot(self.whole_cancel(),complete=False),
                     self.snapshot(self.whole_cancel(),history_omitted=True),
                     self.snapshot(self.whole_cancel(whole_cancelled=False)),
                     self.snapshot(self.whole_cancel(state='unknown')),
                     self.snapshot(self.whole_cancel(venue_id='different')),
                     self.snapshot(self.whole_cancel('different-id')),
                     self.snapshot(self.whole_cancel(),self.record())):
            self.b.reconcile_orders(snap)
            self.assertEqual(self.b.slot_state(self.first),'success')

    def test_whole_cancel_cannot_choose_between_two_known_slot_associations(self):
        self.submit(self.first)
        with self.b._db() as db:
            self.b._journal_attempt(db,self.second,'another')
            self.b._confirm_attempt(db,self.second,{'data':{'order_id':self.first.interval_id}})
        self.b.reconcile_orders(self.snapshot(self.whole_cancel()))
        self.assertEqual(self.b.slot_state(self.first),'success')
        self.assertEqual(self.b.slot_state(self.second),'success')

    def test_whole_cancel_inflight_submit_lock_preserves_then_clears_exact_cache(self):
        from test_cancelled_endpoint_cache import CancelledEndpointCacheTests
        import xdty_booking.api.endpoints as endpoints
        case=CancelledEndpointCacheTests('test_real_endpoint_success_and_response_loss_can_resubmit_after_strong_cancel')
        case.setUp()
        try:
            case.b.multi=True
            case.first()
            snap=case.snapshot()
            whole=replace(snap.records[0],date='',time='',stadium_id='',venue_id='',area_id='',whole_cancelled=True)
            snapshot=replace(snap,records=(whole,))
            key=(case.uid,16,14,case.slot.date,case.slot.interval_id)
            self.assertIn(key,endpoints._completed_orders)
            with endpoints._order_lock:
                case.b.reconcile_orders(snapshot)
                self.assertEqual(case.b.slot_state(case.slot),'success')
                self.assertIn(key,endpoints._completed_orders)
            case.b.reconcile_orders(snapshot)
            self.assertIsNone(case.b.slot_state(case.slot))
            self.assertNotIn(key,endpoints._completed_orders)
            case.submit()
            self.assertEqual(case.http.post.call_count,2)
        finally:
            case.doCleanups()

if __name__=='__main__':unittest.main()
