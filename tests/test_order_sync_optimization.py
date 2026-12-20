"""Display cache savings and exact live cancellation evidence stay independent."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
import threading
import unittest

from booking import Booking
from diagnostics import order_query_batch
from orders import fetch_orders, OrdersError
from test_orders import api_for, raw
from xdty_booking.api import ApiClient


class OrderSyncOptimizationTests(unittest.TestCase):
    def api(self, rows, pages=None):
        api = api_for(pages if pages is not None else [rows, []])
        api._uid = 'isolated-account'
        api.client.base_url = 'https://synthetic.example'
        return api

    def test_48_orders_repeated_manual_reads_only_active_and_changed_history(self):
        rows = [raw(str(i), 2) for i in range(47)] + [raw('active')]
        saved = {}
        first = self.api(rows)
        fetch_orders(first, saved_history=saved, reuse_saved=True)
        self.assertEqual(first.order_details.call_count, 48)
        second = self.api(rows)
        result = fetch_orders(second, saved_history=deepcopy(saved), reuse_saved=True, unlock_ids={'active'})
        second.order_details.assert_called_once_with('active', '')
        self.assertTrue(result.history_omitted)
        changed = self.api([dict(rows[0], date='2026-12-19'), *rows[1:]])
        fetch_orders(changed, saved_history=deepcopy(saved), reuse_saved=True)
        self.assertEqual([c.args[0] for c in changed.order_details.call_args_list], ['active', '0'])

    def test_manual_cancelled_lock_uses_full_live_evidence_and_can_unlock(self):
        rows = [raw('cancelled', 3), raw('old', 2)]
        saved = {}
        fetch_orders(self.api(rows), saved_history=saved)
        with TemporaryDirectory() as folder:
            book = Booking('synthetic', 'synthetic', state_path=Path(folder)/'orders.db')
            with book._db() as db:
                db.execute('INSERT INTO orders VALUES (?,?,?)', (book.account, '2026-12-18', 'unknown'))
                db.execute('INSERT INTO order_meta VALUES (?,?,?,?,?)', (book.account, '2026-12-18', '19:30-21:00', '67', 'cancelled'))
            api = self.api(rows)
            snapshot = fetch_orders(api, saved_history=saved, reuse_saved=True, unlock_ids=book.order_unlock_candidates())
            self.assertEqual(api.order_details.call_count, 2)
            self.assertFalse(snapshot.history_omitted)
            self.assertEqual(book.reconcile_orders(snapshot).unlocked, ('2026-12-18',))

    def test_partial_cancel_in_active_header_triggers_full_live_read(self):
        rows = [raw('mixed'), raw('old', 2)]
        saved = {}
        fetch_orders(self.api(rows), saved_history=saved)
        api = self.api(rows, pages=[rows, [], rows, []])
        api.order_details.side_effect = lambda oid, _: {'status': 1, 'data': {'details': [{'status': 3 if oid == 'mixed' else 2}]}}
        snapshot = fetch_orders(api, saved_history=saved, reuse_saved=True, unlock_ids={'mixed'})
        self.assertEqual(api.order_details.call_count, 3)
        self.assertFalse(snapshot.history_omitted)
        self.assertEqual(snapshot.records[0].state, 'cancelled')

    def test_unidentified_lock_and_failed_live_fallback_keep_original_safety(self):
        rows = [raw('cancelled', 3)]
        saved = {}
        fetch_orders(self.api(rows), saved_history=saved)
        api = self.api(rows)
        api.order_details.side_effect = TimeoutError()
        snap = fetch_orders(api, saved_history=saved, reuse_saved=True, unlock_ids=None)
        self.assertFalse(snap.complete)
        self.assertFalse(snap.history_omitted)
        api.order_details.assert_called_once()

    def response(self, code=200, retry=None):
        response = Mock(status_code=code, history=[])
        response.headers = {'Retry-After': retry} if retry is not None else {}
        response.elapsed.total_seconds.return_value = .1
        return response

    def test_batch_http_logging_retains_errors_backoff_and_unrelated_requests(self):
        client = ApiClient('https://synthetic.example')
        client.session.post = Mock(return_value=self.response())
        with patch('xdty_booking.api.client.logger') as logger, patch('xdty_booking.api.client.time.monotonic', return_value=100) as clock:
            token = order_query_batch.set({})
            try:
                client.post('x/orderDetails')
                logger.info.assert_not_called()
                client.post('x/getInterval')
                self.assertEqual(logger.info.call_count, 1)
                client.session.post.return_value = self.response(429, '5')
                client.post('x/mySubscribe')
                logger.warning.assert_called_once()
                client.session.post.side_effect = TimeoutError()
                from xdty_booking.api.client import ServerBackoff
                calls = client.session.post.call_count
                with self.assertRaises(ServerBackoff): client.post('x/orderDetails')
                self.assertEqual(client.session.post.call_count, calls)
                clock.return_value = 106
                with self.assertRaises(TimeoutError): client.post('x/orderDetails')
                logger.exception.assert_called_once()
            finally:
                order_query_batch.reset(token)
            client.session.post.side_effect = None
            client.session.post.return_value = self.response()
            before = logger.info.call_count
            client.post('x/orderDetails')
            self.assertEqual(logger.info.call_count, before + 1)

    def test_summary_counts_business_errors_and_context_cleanup(self):
        with self.assertLogs('fitness', level='INFO') as logs:
            snap = fetch_orders(self.api([raw('a'), raw('old', 2)]))
        self.assertIn('订单同步完成 count=2 list_requests=2 cache_hits=0 detail_requests=2', logs.output[-1])
        api = self.api([])
        api.my_subscribe.side_effect = [{'status': 0}]
        outer = {}
        token = order_query_batch.set(outer)
        try:
            with self.assertLogs('fitness', level='WARNING') as logs:
                with self.assertRaises(OrdersError): fetch_orders(api)
            self.assertIn('订单列表业务请求失败', logs.output[0])
            self.assertIn('订单同步未完成', logs.output[-1])
            self.assertIs(order_query_batch.get(), outer)
            values = []
            worker = threading.Thread(target=lambda: values.append(order_query_batch.get()))
            worker.start(); worker.join()
            self.assertEqual(values, [None])
        finally:
            order_query_batch.reset(token)


    def test_recent_display_limit_keeps_cache_but_does_not_fetch_old_missed_history(self):
        rows=[raw('active'),raw('new',2)]+[raw(str(i),4,audit_status_text='未核销') for i in range(46)]
        saved={}
        warm=self.api(rows)
        fetch_orders(warm,saved_history=saved)
        second=self.api(rows)
        snap=fetch_orders(second,saved_history=saved,reuse_saved=True,recent_order_limit=5)
        self.assertTrue(snap.history_omitted)
        second.order_details.assert_called_once_with('active','')
        self.assertEqual(len(snap.records),48)
        cold=self.api(rows)
        snap=fetch_orders(cold,saved_history={},reuse_saved=True,recent_order_limit=5)
        self.assertEqual(cold.order_details.call_count,5)
        self.assertEqual(len(snap.records),48)
        self.assertTrue(snap.history_omitted)
        cancelled=[raw('locked',3),*rows[1:]]
        full=self.api(cancelled)
        snap=fetch_orders(full,saved_history={},reuse_saved=True,recent_order_limit=5,unlock_ids={'locked'})
        self.assertEqual(full.order_details.call_count,48)
        self.assertFalse(snap.history_omitted)

if __name__ == '__main__':
    unittest.main()
