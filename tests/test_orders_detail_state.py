"""Official per-court cancellation can differ from the containing order header."""
import unittest
from unittest.mock import Mock
from orders import _record, fetch_orders
from test_orders import api_for, raw


class DetailStateTests(unittest.TestCase):
    def test_cancelled_detail_overrides_active_header(self):
        order=_record({'order_id':'1','order_num':'n','audit_status':1},
                      {'date':'2099-01-01','interval_time':'18:00-19:00','area_name':'1号场地','status':3})
        self.assertEqual(order.state,'cancelled')
        self.assertEqual(order.status_text,'已取消')

    def test_multiple_courts_preserve_each_detail_state(self):
        api=api_for([[raw()],[]])
        api.order_details.return_value={'status':1,'data':{'status':1,'details':[
            {'details_id':'one','area_id':'court-one','interval_time':'18:00-19:00','status':3},
            {'details_id':'two','area_id':'court-two','interval_time':'19:00-20:00','status':1}]}}
        snap=fetch_orders(api)
        self.assertTrue(snap.complete)
        self.assertEqual([(r.area_id,r.state) for r in snap.records],[('court-one','cancelled'),('court-two','active')])
        self.assertEqual(snap.active_count,1)

    def test_header_status_does_not_impersonate_detail_status(self):
        api=api_for([[raw()],[]])
        api.order_details.return_value={'status':1,'data':{'status':3,'details':[{}]}}
        self.assertEqual(fetch_orders(api).records[0].state,'active')
        api.my_subscribe.side_effect=[{'status':1,'data':[raw()]},{'status':1,'data':[]}]
        api.order_details.return_value={'status':1,'data':{'status':3,'details':[{'status':1}]}}
        self.assertEqual(fetch_orders(api).records[0].state,'active')

    def test_unknown_detail_state_does_not_become_effective(self):
        for code in (None,0,4,99,'bad',False):
            with self.subTest(code=code):
                self.assertEqual(_record(raw(),{'status':code}).state,'unknown')
        self.assertEqual(_record(raw(status=99),{'status':1}).state,'unknown')
        self.assertEqual(_record(raw(status=3),{'status':1}).state,'cancelled')
        self.assertEqual(_record(raw(status=99),{'status':'3'}).state,'cancelled')

    def test_cancelled_detail_cannot_reestablish_local_success(self):
        import tempfile
        from pathlib import Path
        from booking import Booking
        with tempfile.TemporaryDirectory() as folder:
            booking=Booking('isolated','isolated',state_path=Path(folder)/'orders.db')
            with booking._db() as db:
                db.execute('INSERT INTO orders VALUES (?,?,?)',(booking.account,'2026-12-18','success'))
                db.execute('INSERT INTO order_meta VALUES (?,?,?,?,?)',(booking.account,'2026-12-18','19:30-21:00','67','1'))
            api=api_for([[raw()],[]])
            api.order_details.return_value={'status':1,'data':{'details':[{'status':3}]}}
            result=booking.reconcile_orders(fetch_orders(api))
            self.assertEqual(result.unlocked,('2026-12-18',))
            self.assertIsNone(booking.day_state('2026-12-18'))
            api.my_subscribe.side_effect=[{'status':1,'data':[raw()]},{'status':1,'data':[]}]
            booking.reconcile_orders(fetch_orders(api))
            self.assertIsNone(booking.day_state('2026-12-18'))


class WholeCancelledTests(unittest.TestCase):
    def snapshot(self, row=None, payload=None):
        row = row if row is not None else {'order_id':'one','order_num':'number','audit_status':3,'audit_status_text':'已取消'}
        payload = payload if payload is not None else {'order_id':'one','order_num':'number','audit_status':3,'details':[]}
        api=api_for([[row],[]])
        api.order_details.return_value={'status':1,'data':payload}
        return fetch_orders(api)

    def test_matching_cancelled_headers_and_empty_details_are_complete(self):
        snap=self.snapshot()
        self.assertTrue(snap.complete)
        self.assertEqual(len(snap.records),1)
        record=snap.records[0]
        self.assertTrue(record.whole_cancelled)
        self.assertEqual((record.state,record.order_id,record.order_num),('cancelled','one','number'))
        self.assertEqual((record.date,record.time),('',''))

    def test_missing_or_conflicting_identity_never_confirms_whole_cancellation(self):
        baseline={'order_id':'one','order_num':'number','audit_status':3,'details':[]}
        for key,value in [('order_id',''),('order_num',''),('order_id','different'),
                          ('order_num','different'),('audit_status',1),('audit_status_text','已预约')]:
            with self.subTest(key=key,value=value):
                snap=self.snapshot(payload={**baseline,key:value})
                self.assertFalse(snap.complete)
                self.assertFalse(any(r.whole_cancelled for r in snap.records))
        for changes in ({'audit_status':1},{'audit_status_text':'已预约'},{'order_num':''}):
            row={'order_id':'one','order_num':'number','audit_status':3,'audit_status_text':'已取消',**changes}
            snap=self.snapshot(row=row)
            self.assertFalse(snap.complete)
            self.assertFalse(any(r.whole_cancelled for r in snap.records))

    def test_explicit_nonempty_details_keep_per_court_states(self):
        snap=self.snapshot(payload={'order_id':'one','order_num':'number','audit_status':3,
            'details':[{'date':'2099-01-01','interval_time':'18:00-19:00','status':3}]})
        self.assertTrue(snap.complete)
        self.assertEqual(snap.records[0].state,'cancelled')
        self.assertFalse(snap.records[0].whole_cancelled)
        self.assertEqual(snap.records[0].date,'2099-01-01')

    def test_verified_used_detail_and_unverified_no_show(self):
        self.assertEqual(_record(raw(),{'status':2}).state,'ended')
        self.assertEqual(_record(raw(),{'status':4}).state,'unknown')
