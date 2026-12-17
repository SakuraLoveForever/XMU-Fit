"""Hidden Tk order reads stay independent from booking and publish safe partial results."""
from dataclasses import replace
import threading
import time
import unittest
from unittest.mock import Mock

from orders import fetch_orders, OrderSnapshot, ReconcileResult, OrdersError
from test_orders import raw, api_for
import test_gui as gui


class OrderDisplayTests(unittest.TestCase):
    setUp = gui.WindowTests.setUp
    tearDown = gui.WindowTests.tearDown

    def pump(self, condition):
        deadline=time.monotonic()+4
        while not condition() and time.monotonic()<deadline:
            self.app.update()
            time.sleep(.01)
        self.assertTrue(condition())

    def test_active_projection_visible_while_history_waits_and_lobby_refreshes(self):
        a=self.app;v=a.features.orders
        blocked=threading.Event();release=threading.Event()
        self.addCleanup(release.set)
        api=api_for([[raw('old',2),raw('active',1)],[]])
        def detail(oid,num):
            if oid=='old':
                blocked.set();release.wait(3)
            return {'status':1,'data':{'details':[{}]}}
        api.order_details.side_effect=detail
        v.reader_factory=lambda booking: lambda progress,partial:fetch_orders(api,progress=progress,on_records=partial)
        a.client.account='test-account'
        a.client.reconcile_orders.side_effect=lambda snapshot:ReconcileResult(snapshot)
        a.client.query.return_value=a.slots
        reconciled=Mock();v.on_reconciled=reconciled
        v.refresh()
        self.pump(lambda:blocked.is_set() and len(v.records)==2)
        self.assertTrue(v.loading)
        self.assertFalse(a.busy)
        self.assertEqual(v.filtered()[0].order_id,'active')
        self.assertEqual(api.order_details.call_args_list[0].args[0],'active')
        reconciled.assert_not_called()
        a.client.reconcile_orders.assert_not_called()
        a.refresh()
        self.pump(lambda:a.client.query.called and not a.busy)
        release.set()
        self.pump(lambda:not v.loading)
        reconciled.assert_called_once()
        self.assertTrue(reconciled.call_args.args[0].snapshot.complete)

    def test_superseded_refresh_cancels_at_next_boundary_without_reconciling(self):
        a=self.app;v=a.features.orders
        blocked=threading.Event();release=threading.Event();finished=threading.Event()
        self.addCleanup(release.set)
        api=api_for([[raw()],[]])
        def page(*,page):
            blocked.set();release.wait(3)
            return {'status':1,'data':[raw()]}
        api.my_subscribe.side_effect=page
        def factory(booking):
            def read(progress,partial):
                try:return fetch_orders(api,progress=progress,on_records=partial)
                finally:finished.set()
            return read
        v.reader_factory=factory
        a.client.account='first'
        v.refresh()
        self.pump(blocked.is_set)
        v.clear_account()
        a.client=Mock(account='second')
        release.set()
        self.pump(finished.is_set)
        self.app.update()
        self.assertEqual(api.my_subscribe.call_count,1)
        api.order_details.assert_not_called()
        self.assertFalse(v.records)
        self.assertFalse(v.loading)

    def test_success_receipt_appears_and_is_replaced_by_official_record(self):
        a=self.app;v=a.features.orders;a.client.account='first'
        slot=gui.slot()
        v.add_receipt(slot,'first')
        self.assertEqual(len(v.filtered()),1)
        receipt=v.records[0]
        self.assertEqual(receipt.order_id,'')
        self.assertEqual(receipt.area_id,slot.column_id)
        self.assertIn('待官方同步',receipt.status_text)
        v._merge((replace(receipt,order_id='old',state='cancelled'),))
        self.assertEqual(v.filtered(),[receipt])
        official=replace(receipt,order_id='official',status_text='有效预约')
        v._merge((official,))
        self.assertEqual(v.records,(official,))
        a.client.account='other'
        v.add_receipt(slot,'first')
        self.assertEqual(v.records,(official,))

    def test_display_merge_uses_confirmed_identity_or_unique_facility(self):
        a=self.app;v=a.features.orders;a.client.account='first'
        slot=gui.slot()
        v.add_receipt(slot,'first')
        receipt=v.records[0]
        row=replace(receipt,order_id='official',stadium_id='',venue_id='',area_id='',status_text='有效预约')
        v._merge((row,))
        self.assertEqual(v.records,(row,))
        v._official=()
        v.add_receipt(slot,'first')
        v._merge((row,replace(row,order_id='another')))
        self.assertEqual(len(v._receipts),1)
        v._receipts=(replace(receipt,order_id='confirmed'),)
        v._merge((replace(row,order_id='confirmed',venue=''),))
        self.assertFalse(v._receipts)

    def test_confirmed_receipt_is_replaced_by_official_terminal_detail(self):
        a=self.app;v=a.features.orders;a.client.account='first'
        v.add_receipt(gui.slot(),'first')
        receipt=replace(v.records[0],order_id='synthetic-order')
        for state in ('cancelled','ended'):
            with self.subTest(state=state):
                v._receipts=(receipt,)
                official=replace(receipt,state=state,status_text='已取消' if state=='cancelled' else '已核销')
                v._merge((official,))
                self.assertEqual(v.records,(official,))
                self.assertEqual(v.filtered(),[])

    def test_terminal_detail_requires_identity_and_matching_scope(self):
        a=self.app;v=a.features.orders;a.client.account='first'
        v.add_receipt(gui.slot(),'first')
        receipt=replace(v.records[0],order_id='synthetic-order',stadium_id='16',venue_id='14')
        cancelled=replace(receipt,state='cancelled',status_text='已取消')
        for changes in ({'order_id':'different'},{'order_id':''},{'date':'2099-01-01'},
                        {'time':'01:00-02:00'},{'area_id':'different-court'},
                        {'stadium_id':'different-stadium'}):
            with self.subTest(changes=changes):
                v._receipts=(receipt,)
                v._merge((replace(cancelled,**changes),))
                self.assertEqual(v.filtered(),[receipt])
        v._receipts=(replace(receipt,order_id=''),)
        v._merge((cancelled,))
        self.assertEqual(len(v.filtered()),1)

    def test_whole_cancelled_requires_unique_identity_association(self):
        a=self.app;v=a.features.orders;a.client.account='first'
        v.add_receipt(gui.slot(),'first')
        receipt=replace(v.records[0],order_id='synthetic-order')
        cancelled=replace(receipt,state='cancelled',status_text='已取消',date='',time='',area_id='',whole_cancelled=True)
        v._receipts=(receipt,)
        v._merge((cancelled,))
        self.assertFalse(v._receipts)
        self.assertEqual(v.filtered(),[])
        for official in ((replace(cancelled,whole_cancelled=False),),
                         (replace(cancelled,order_id=''),),
                         (cancelled,replace(cancelled,venue='another'))):
            with self.subTest(official=official):
                v._receipts=(receipt,)
                v._merge(official)
                self.assertEqual(v._receipts,(receipt,))
        second=replace(receipt,area_id='second-court')
        v._receipts=(receipt,second)
        v._merge((cancelled,))
        self.assertEqual(v._receipts,(receipt,second))

    def test_concurrent_task_marks_complete_read_non_unlocking(self):
        a=self.app;v=a.features.orders;a.client.account='first'
        a.client._lock=threading.RLock()
        snap=OrderSnapshot((),True,1)
        def factory(booking):
            def read(progress,partial):return snap
            read.safe_to_unlock=lambda:False
            return read
        v.reader_factory=factory
        a.client.reconcile_orders.side_effect=lambda snapshot:ReconcileResult(snapshot)
        v.refresh()
        self.pump(lambda:not v.loading)
        passed=a.client.reconcile_orders.call_args.args[0]
        self.assertTrue(passed.complete)
        self.assertTrue(passed.history_omitted)

    def test_partial_snapshot_never_unlocks(self):
        api=api_for([[raw('active',1)],[]])
        partial=[]
        result=fetch_orders(api,on_records=partial.append)
        self.assertTrue(partial)
        self.assertTrue(result.complete)
        self.assertTrue(all(isinstance(p,tuple) for p in partial))
        # The callback deliberately contains records only, never a complete snapshot.
        self.assertTrue(all(not isinstance(p,OrderSnapshot) for p in partial))
