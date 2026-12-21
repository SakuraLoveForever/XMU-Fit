from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import Mock
from dataclasses import replace
from booking import Booking, Cancelled
from orders import fetch_orders, OrdersError, OrderSnapshot, OfficialOrder


def raw(oid='1', status=1, label='', **kw):
    return dict(order_id=oid,audit_status=status,status_name=label,stadium_id='16',venue_id='14',date='2026-12-18',interval_time='19:30-21:00',area_id='67',**kw)

def api_for(pages):
    api=Mock()
    api.my_subscribe.side_effect=[{'status':1,'data':p} for p in pages]
    api.order_details.return_value={'status':1,'data':{'details':[{}]}}
    return api

class OrdersTests(unittest.TestCase):
    def test_display_qr_is_per_active_session_and_opt_in(self):
        api = api_for([[raw()], []])
        api.order_details.return_value = {'status': 1, 'data': {'qrcode': 'private-token', 'details': [
            {'status': 1, 'details_id': 'session-a'}, {'status': '1', 'details_id': 42},
            {'status': 2, 'details_id': 'used'}, {'status': 3, 'details_id': 'cancelled'},
            {'details_id': 'unknown'}, {'status': 1}]}}
        records = fetch_orders(api, include_qr=True).records
        self.assertEqual([r.qr_payload for r in records], ['session-a|private-token', '42|private-token', '', '', '', ''])
        self.assertNotIn('private-token', repr(records))
        self.assertNotIn('private-token', records[0].public_details)
        api.my_subscribe.side_effect = [{'status': 1, 'data': [raw()]}, {'status': 1, 'data': []}]
        self.assertTrue(all(not r.qr_payload for r in fetch_orders(api).records))
        self.assertEqual(api.order_details.call_count, 2)

    def test_display_qr_invalid_or_inactive_and_never_saved(self):
        for token in (None, '', {}, True, 'x' * 2049, '码' * 400, '\ud800'):
            api = api_for([[raw()], []])
            api.order_details.return_value = {'status': 1, 'data': {'qrcode': token, 'details': [{'status': 1, 'details_id': 'a'}]}}
            self.assertEqual(fetch_orders(api, include_qr=True).records[0].qr_payload, '')
        api = api_for([[raw(status=3)], []])
        api._uid = 'user'
        api.client.base_url = 'test'
        api.order_details.return_value = {'status': 1, 'data': {'qrcode': 'private-token', 'details': [{'status': 1, 'details_id': 'a'}]}}
        saved = {}
        snap = fetch_orders(api, include_qr=True, saved_history=saved)
        self.assertEqual(snap.records[0].qr_payload, '')
        self.assertTrue(saved)
        self.assertNotIn('qr_payload', repr(saved))
        self.assertNotIn('private-token', repr(saved))

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'test.sqlite3'
        self.b=Booking('fake-session','fake-user',state_path=self.path)

    def test_multiple_pages_empty_terminates_and_private_fields_omitted(self):
        api=api_for([[raw('1',name='private person',qrcode='secret')],[raw('2',2,'已取消')],[]])
        snap=fetch_orders(api)
        self.assertTrue(snap.complete);self.assertEqual(snap.pages,3)
        self.assertEqual(snap.active_count,1);self.assertEqual(len(snap.records),2)
        self.assertNotIn('secret',repr(snap));self.assertNotIn('private person',repr(snap))

    def test_repeated_and_overlapping_pages(self):
        row=raw()
        snap=fetch_orders(api_for([[row],[row]]))
        self.assertFalse(snap.complete);self.assertEqual(len(snap.records),1)
        snap=fetch_orders(api_for([[row],[row,raw('2')],[]]))
        self.assertTrue(snap.complete);self.assertEqual(len(snap.records),2)

    def test_empty_and_statuses_unknown_numeric_not_inferred(self):
        self.assertTrue(fetch_orders(api_for([[]])).complete)
        snap=fetch_orders(api_for([[raw('1',99),raw('2',2,'已核销'),raw('3',3,'已取消')],[]]))
        self.assertEqual([r.state for r in snap.records],['unknown','ended','cancelled'])
        self.assertIn('99',snap.records[0].status_text)

    def test_verified_live_status_schema_and_unverified_no_show(self):
        rows=[dict(raw(str(code),code),audit_status_text=label) for code,label in ((1,'已预约'),(2,'已核销'),(3,'已取消'),(4,'未核销'))]
        snap=fetch_orders(api_for([rows,[]]))
        self.assertEqual([r.state for r in snap.records],['active','ended','cancelled','unknown'])
        self.assertIn('未核销',snap.records[3].status_text)

    def test_verified_details_without_ids_use_combined_facility_names(self):
        row=dict(order_id='synthetic',audit_status=1,audit_status_text='已预约',stadium_name='翔安校区体育馆',project_name='健身')
        api=api_for([[row],[]])
        api.order_details.return_value={'status':1,'data':{'venue_name':'健身房','name':'synthetic personal','student_num':'private','qrcode':'private','details':[{'details_id':1,'area_name':'健身房','date':'2026-12-18','week':'5','interval_time':'19:30-21:00','price':'0','status':1}]}}
        snap=fetch_orders(api)
        self.assertTrue(snap.records[0].is_gym)
        self.assertNotIn('private',repr(snap));self.assertNotIn('synthetic personal',repr(snap))
        self._local('success','')
        self.b.reconcile_orders(snap)
        row['audit_status']=3;row['audit_status_text']='已取消'
        api.my_subscribe.side_effect=[{'status':1,'data':[row]},{'status':1,'data':[]}]
        result=self.b.reconcile_orders(fetch_orders(api))
        self.assertEqual(result.unlocked,('2026-12-18',))

    def test_errors_distinguish_expired_offline_malformed(self):
        api=Mock();api.my_subscribe.return_value={'status':0,'info':'请登录'}
        with self.assertRaises(OrdersError) as e:fetch_orders(api)
        self.assertEqual(e.exception.kind,'expired')
        api.my_subscribe.side_effect=TimeoutError()
        with self.assertRaises(OrdersError) as e:fetch_orders(api)
        self.assertEqual(e.exception.kind,'offline')
        api.my_subscribe.side_effect=None;api.my_subscribe.return_value={'status':1,'data':{}}
        with self.assertRaises(OrdersError) as e:fetch_orders(api)
        self.assertEqual(e.exception.kind,'data')

    def test_detail_failure_is_incomplete_and_account_isolated(self):
        api=api_for([[raw()],[]]);api.order_details.side_effect=TimeoutError()
        snap=fetch_orders(api);self.assertFalse(snap.complete)
        self.b.reconcile_orders(snap)
        self.assertEqual(self.b.day_state('2026-12-18'),'success')
        other=Booking('another-session','another-user',state_path=self.path)
        self.assertIsNone(other.day_state('2026-12-18'))

    def _local(self,state='unknown',oid='1'):
        with self.b._db() as db:
            db.execute('INSERT INTO orders VALUES (?,?,?)',(self.b.account,'2026-12-18',state))
            db.execute('INSERT INTO order_meta VALUES (?,?,?,?,?)',(self.b.account,'2026-12-18','19:30-21:00','67',oid))

    def test_unknown_confirmed_once_and_survives_restart(self):
        self._local()
        snap=fetch_orders(api_for([[raw()],[]]))
        res=self.b.reconcile_orders(snap)
        self.assertEqual(len(res.confirmed),1)
        restarted=Booking('fake-session','fake-user',state_path=self.path)
        self.assertEqual(restarted.day_state('2026-12-18'),'success')
        self.assertEqual(restarted.reconcile_orders(snap).confirmed,())

    def test_missing_incomplete_or_conflicting_order_never_unlocks(self):
        self._local()
        self.b.reconcile_orders(OrderSnapshot((),True,1));self.assertEqual(self.b.day_state('2026-12-18'),'unknown')
        cancelled=fetch_orders(api_for([[raw(status=0,label='已取消')],[]]))
        self.b.reconcile_orders(replace(cancelled,complete=False));self.assertEqual(self.b.day_state('2026-12-18'),'unknown')
        conflict=fetch_orders(api_for([[raw(status=0,label='已取消'),raw('2',99)],[]]))
        self.b.reconcile_orders(conflict);self.assertEqual(self.b.day_state('2026-12-18'),'unknown')
        self.b.reconcile_orders(cancelled);self.assertIsNone(self.b.day_state('2026-12-18'))

    def test_legacy_unidentified_cancel_does_not_unlock_and_migration_reversible(self):
        with self.b._db() as db:db.execute('INSERT INTO orders VALUES (?,?,?)',(self.b.account,'2026-12-18','unknown'))
        snap=fetch_orders(api_for([[raw(status=0,label='已取消')],[]]))
        self.b.reconcile_orders(snap);self.assertEqual(self.b.day_state('2026-12-18'),'unknown')
        with self.b._db() as db:
            db.execute('DROP TABLE order_meta');db.execute('DROP TABLE order_events');db.execute('PRAGMA user_version=0')
        restarted=Booking('fake-session','fake-user',state_path=self.path)
        self.assertEqual(restarted.day_state('2026-12-18'),'unknown')

    def test_observer_reports_actual_http_and_never_blocks_booking(self):
        from test_booking import BookingTests
        case=BookingTests('test_live_mapping_and_full_or_course_locked');case.setUp()
        try:
            events=[];case.b.observer=events.append
            case.b.query();case.b.prepare(case.slot);case.b.submit(case.slot,'ABCD')
            submits=[e for e in events if e['kind']=='submit']
            self.assertEqual(len(submits),1);self.assertIs(submits[0]['captcha_ok'],True)
            self.assertTrue(all(e['elapsed_ms']>=0 for e in events))
            self.assertEqual(set(submits[0]),{'event_id','kind','elapsed_ms','captcha_ok'})
            with case.b._db() as db:
                reasons=[r[0] for r in db.execute('SELECT reason FROM order_events')]
            self.assertTrue(any(submits[0]['event_id'] in reason for reason in reasons))
            case.b.observer=lambda event:(_ for _ in ()).throw(RuntimeError())
            self.assertTrue(case.b.query())
        finally:case.doCleanups()

    def test_gate_cancels_after_journal_without_http_and_slot_compatibility(self):
        from test_booking import BookingTests
        case=BookingTests('test_live_mapping_and_full_or_course_locked')
        case.setUp()
        try:
            case.b.prepare(case.slot)
            with self.assertRaises(Cancelled):case.b.submit(case.slot,'ABCD',submit_gate=lambda:False)
            case.b.api.add_order.assert_not_called()
            self.assertIsNone(case.b.day_state(case.slot.date))
            self.assertEqual(case.slot.selected,9);self.assertEqual(case.slot.max_count,10)
            self.assertEqual(case.slot.availability_label,'紧张')
        finally:case.doCleanups()

    def test_cancellation_of_other_end_order_cannot_unlock_unidentified_original(self):
        self._local(oid='')
        different=raw('2');different['interval_time']='18:00-19:00'
        self.b.reconcile_orders(fetch_orders(api_for([[different],[]])))
        different['audit_status']=0;different['status_name']='已取消'
        self.b.reconcile_orders(fetch_orders(api_for([[different],[]])))
        self.assertEqual(self.b.day_state('2026-12-18'),'success')

    def test_official_lookup_enriches_known_success_order_identifier(self):
        self._local('success','')
        self.b.reconcile_orders(fetch_orders(api_for([[raw()],[]])))
        res=self.b.reconcile_orders(fetch_orders(api_for([[raw(status=0,label='已取消')],[]])))
        self.assertEqual(res.unlocked,('2026-12-18',))

if __name__=='__main__':unittest.main()

