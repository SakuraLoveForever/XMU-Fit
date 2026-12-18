"""Cancellation must clear only the identified attempt, including older test tasks."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock
import unittest

from booking import Booking, Slot
from booking_test_mode import BookingTestMode


class CancelledRebookingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.book = Booking('isolated', 'isolated', multi=True, state_path=Path(self.tmp.name)/'orders.db')
        self.slot = Slot('2099-01-01','12:00-13:00',1,'88','35','1号场地','4','周四',0,
                         _confirmed=True,stadium_id='14',venue_id='12',venue='风雨球馆')
        self.store = {}
        self.engine = BookingTestMode(lambda k: deepcopy(self.store.get(k, {})),
                                     lambda k,v: self.store.update({k:deepcopy(v)}))
        self.entry = dict(account=self.book.account, date=self.slot.date, time=self.slot.time,
                          stadium_id='14', venue_id='12', area_id='35', area_name='1号场地',
                          token_id='unique-test', old_ids=['10'], order_id='12', minutes=1,
                          target=dict(order_id='12',order_num='official',details_id='13',
                                      date=self.slot.date,time=self.slot.time,area_name='1号场地',school_id=''),
                          state='done')

    def journal(self, attempt='first'):
        with self.book._db() as db:
            self.book._journal_attempt(db,self.slot,attempt)
            self.book._confirm_attempt(db,self.slot,dict(data={}))
            event = db.execute("SELECT created FROM order_events ORDER BY id DESC LIMIT 1").fetchone()[0]
        self.entry['due_at'] = datetime.fromisoformat(event).replace(tzinfo=timezone.utc).timestamp()+60.5

    def restore(self):
        self.store['booking-test-'+self.book.account] = dict(entries=[deepcopy(self.entry)])
        self.engine = BookingTestMode(lambda k: deepcopy(self.store.get(k, {})),
                                     lambda k,v: self.store.update({k:deepcopy(v)}))
        self.engine.restore_order_links(self.book)

    def install_cancelled_api(self):
        raw = dict(order_id='12',order_num='official',audit_status=3,audit_status_text='已取消')
        self.book.api = Mock()
        self.book.api.my_subscribe.side_effect = lambda page: dict(status=1,data=[raw] if page==1 else [])
        self.book.api.order_details.return_value = dict(status=1,data=dict(raw,details=[]))

    def test_old_done_task_recovers_missing_id_and_live_cancel_releases_exact_slot(self):
        self.journal()
        with self.book._db() as db:
            db.execute("DROP TABLE order_attempts")
            db.execute("INSERT INTO order_slots VALUES (?,?,?,?,?,?,?,?)",
                       (self.book.account,self.slot.date,'16','14','19:30-21:00','67','success','other'))
        self.restore()
        with self.book._db() as db:
            oid=db.execute("SELECT order_id FROM order_slots WHERE stadium='14'").fetchone()[0]
        self.assertEqual(oid,'12')
        self.install_cancelled_api()
        result=self.book.reconcile_monitor()
        self.assertEqual(result.unlocked,(self.slot.date,))
        with self.book._db() as db:
            self.assertEqual(db.execute("SELECT stadium,order_id FROM order_slots").fetchall(), [('16','other')])
        self.assertIsNone(self.book.slot_state(self.slot))

    def test_old_evidence_cannot_bind_a_new_attempt_at_same_slot(self):
        self.journal()
        self.entry['attempt_id']='first'
        self.restore()
        with self.book._db() as db:
            db.execute("DELETE FROM order_slots")
        self.journal('second')
        self.restore()
        with self.book._db() as db:
            self.assertEqual(db.execute("SELECT order_id FROM order_slots").fetchone()[0],'')
        self.assertEqual(self.book.slot_state(self.slot),'success')

    def test_legacy_evidence_requires_latest_event_and_exact_target(self):
        self.journal()
        self.entry['due_at']-=10
        self.restore()
        with self.book._db() as db:
            self.assertEqual(db.execute("SELECT order_id FROM order_slots").fetchone()[0],'')
        self.entry['due_at']+=10
        self.entry['target']['time']='13:00-14:00'
        self.restore()
        with self.book._db() as db:
            self.assertEqual(db.execute("SELECT order_id FROM order_slots").fetchone()[0],'')

    def test_successful_attempt_binds_unique_active_names_then_external_cancel_unlocks(self):
        from orders import OrderSnapshot, _record
        self.journal()
        active = _record(dict(order_id='12',order_num='official',audit_status=1,
                         stadium_name=self.slot.venue), dict(date=self.slot.date,interval_time=self.slot.time,
                         area_name=self.slot.area_name))
        snap=OrderSnapshot((active,),True,1)
        self.book.reconcile_orders(snap)
        with self.book._db() as db:
            self.assertEqual(db.execute("SELECT order_id FROM order_slots").fetchone()[0],'12')
        self.install_cancelled_api()
        self.assertEqual(self.book.reconcile_monitor().unlocked,(self.slot.date,))
        self.assertIsNone(self.book.slot_state(self.slot))

    def test_unknown_or_ambiguous_names_never_bind(self):
        from orders import OrderSnapshot, _record
        self.journal()
        active = _record(dict(order_id='12',order_num='official',audit_status=1,
                         stadium_name=self.slot.venue), dict(date=self.slot.date,interval_time=self.slot.time,
                         area_name=self.slot.area_name))
        with self.book._db() as db:
            db.execute("UPDATE order_slots SET state='unknown'")
        self.book.reconcile_orders(OrderSnapshot((active,),True,1))
        with self.book._db() as db:
            self.assertEqual(db.execute("SELECT order_id FROM order_slots").fetchone()[0],'')
            db.execute("UPDATE order_slots SET state='success'")
        self.book.reconcile_orders(OrderSnapshot((active,replace(active,order_id='13')),True,1))
        with self.book._db() as db:
            self.assertEqual(db.execute("SELECT order_id FROM order_slots").fetchone()[0],'')

    def test_cached_or_partial_cancellation_retains_lock(self):
        from orders import OrderSnapshot, OfficialOrder
        self.journal()
        self.entry['attempt_id']='first'
        self.restore()
        self.install_cancelled_api()
        from orders import fetch_orders
        snapshot=fetch_orders(self.book.api)
        for changed in (replace(snapshot, complete=False),replace(snapshot,history_omitted=True)):
            self.assertEqual(self.book.reconcile_orders(changed).unlocked,())
            self.assertEqual(self.book.slot_state(self.slot),'success')

    def targeted(self, conflict=False, broken=False):
        self.journal()
        self.entry['attempt_id']='first'
        self.restore()
        raw = dict(order_id='12',order_num='official',audit_status=3,audit_status_text='已取消')
        history = [dict(order_id=str(100+i),order_num='old',audit_status=2) for i in range(46)]
        active = dict(order_id='50',order_num='active',audit_status=1,stadium_id='14' if conflict else '16',venue_id='12' if conflict else '14')
        rows=[raw,*history,active]
        api=self.book.api=Mock()
        api.my_subscribe.side_effect=lambda page: dict(status=1,data=rows[(page-1)*10:page*10])
        def details(oid,number):
            if broken:
                raise TimeoutError()
            data=(dict(raw,details=[]) if oid=='12' else
                  dict(active,details=[dict(date=self.slot.date,interval_time=self.slot.time,status=1,area_id='35')]) if oid=='50' else
                  dict(order_id=oid,order_num='old',audit_status=2,details=[dict(date='2098-01-01',interval_time='10:00-11:00',status=2)]))
            return dict(status=1,data=data)
        api.order_details.side_effect=details
        return api

    def test_targeted_48_orders_only_fetch_target_and_active_and_clear_process_cache(self):
        from xdty_booking.api import endpoints
        api=self.targeted()
        key=(self.book._cache_account,'14','12',self.slot.date,'test')
        endpoints._completed_orders[key]={'status':1}
        endpoints._order_contexts[key]=(self.slot.time,'35','12')
        try:
            self.assertTrue(self.book.release_test_order(self.entry))
            self.assertEqual(api.my_subscribe.call_count,6)
            self.assertEqual([c.args[0] for c in api.order_details.call_args_list],['12','100','101','102','103','50'])
            self.assertIsNone(self.book.slot_state(self.slot))
            self.assertNotIn(key,endpoints._completed_orders)
        finally:
            endpoints._completed_orders.pop(key,None)
            endpoints._order_contexts.pop(key,None)

    def test_targeted_known_unrelated_history_is_skipped_and_limit_is_configurable(self):
        api=self.targeted()
        original=api.my_subscribe.side_effect
        def lists(page):
            response=original(page)
            for row in response['data']:
                if row['order_id'].isdigit() and int(row['order_id'])>=100:
                    row['date']='2098-01-01'
            return response
        api.my_subscribe.side_effect=lists
        self.book.release_test_order(self.entry,recent_order_limit=3)
        self.assertEqual([c.args[0] for c in api.order_details.call_args_list],['12','50'])

    def test_targeted_conflict_network_missing_identity_and_partial_pages_keep_lock(self):
        for mode in ('conflict','network','attempt','pages'):
            with self.subTest(mode=mode):
                # Each case uses a fresh database and attempt.
                with self.book._db() as db:
                    db.execute("DELETE FROM order_slots")
                api=self.targeted(conflict=mode=='conflict',broken=mode=='network')
                entry=deepcopy(self.entry)
                if mode=='attempt':
                    entry['attempt_id']='another'
                if mode=='pages':
                    api.my_subscribe.side_effect=lambda page: dict(status=1,data=[dict(order_id='12',audit_status=3)])
                with self.assertRaises(Exception):
                    self.book.release_test_order(entry)
                self.assertEqual(self.book.slot_state(self.slot),'success')

if __name__ == '__main__':
    unittest.main()
