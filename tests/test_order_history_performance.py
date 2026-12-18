"""History display may reuse terminal details, live reconciliation never does."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from booking import Booking
from orders import fetch_orders, _history_cache, _HISTORY_CACHE_LIMIT
from test_orders import raw, api_for
from reminders import ReminderService

class OrderReadPerformanceTests(unittest.TestCase):
    def setUp(self):
        _history_cache.clear()
        self.rows = [raw(str(i), 2) for i in range(44)] + [raw('active')]

    def api(self, uid='account-a', rows=None):
        api = api_for([self.rows if rows is None else rows, []])
        api._uid = uid
        api.client.base_url = 'https://synthetic.example'
        return api

    def test_display_repeat_reads_one_detail_but_manual_and_monitor_read_live(self):
        first = self.api()
        self.assertTrue(fetch_orders(first, use_history_cache=True).complete)
        self.assertEqual(first.order_details.call_count, 45)
        second = self.api()
        snap = fetch_orders(second, use_history_cache=True)
        self.assertEqual(second.order_details.call_count, 1)
        self.assertEqual(len(snap.records), 45)
        self.assertTrue(snap.history_omitted)
        manual = self.api()
        self.assertFalse(fetch_orders(manual).history_omitted)
        self.assertEqual(manual.order_details.call_count, 45)
        monitor = self.api(rows=[raw('cancelled',3),raw('active')])
        fetch_orders(monitor, monitor_ids={'cancelled'}, use_history_cache=True)
        self.assertEqual(monitor.order_details.call_count, 2)

    def test_cache_has_account_raw_field_expiry_and_size_boundaries(self):
        fetch_orders(self.api(),use_history_cache=True)
        other = self.api('account-b')
        fetch_orders(other,use_history_cache=True)
        self.assertEqual(other.order_details.call_count,45)
        changed = self.api(rows=[dict(self.rows[0], venue_name='changed')])
        fetch_orders(changed,use_history_cache=True)
        changed.order_details.assert_called_once()
        with patch('orders.time.monotonic',return_value=10**15):
            expired = self.api()
            fetch_orders(expired,use_history_cache=True)
            self.assertEqual(expired.order_details.call_count,45)
        rows=[raw(str(i),2) for i in range(_HISTORY_CACHE_LIMIT+5)]
        fetch_orders(self.api(rows=rows),use_history_cache=True)
        self.assertLessEqual(len(_history_cache),_HISTORY_CACHE_LIMIT)

    def test_active_only_keeps_all_pages_unknown_and_uncached_live_details(self):
        api=self.api(rows=[raw('ended',2),raw('cancelled',3),raw('active'),dict(raw('unknown',4),audit_status_text='未核销')])
        snap=fetch_orders(api,active_only=True,use_history_cache=True)
        self.assertTrue(snap.complete)
        self.assertTrue(snap.history_omitted)
        self.assertEqual([r.order_id for r in snap.records],['active','unknown'])
        self.assertEqual(api.my_subscribe.call_count,2)
        self.assertEqual(api.order_details.call_count,2)
        self.assertFalse(_history_cache)

    def test_cached_cancelled_display_cannot_unlock_and_fresh_manual_can(self):
        rows=[raw('cancelled',3)]
        fetch_orders(self.api(rows=rows),use_history_cache=True)
        cached=fetch_orders(self.api(rows=rows),use_history_cache=True)
        with tempfile.TemporaryDirectory() as folder:
            book=Booking('synthetic','synthetic',state_path=Path(folder)/'orders.db')
            with book._db() as db:
                db.execute('INSERT INTO orders VALUES (?,?,?)',(book.account,'2026-12-18','unknown'))
                db.execute('INSERT INTO order_meta VALUES (?,?,?,?,?)',(book.account,'2026-12-18','19:30-21:00','67','cancelled'))
            self.assertEqual(book.reconcile_orders(cached).unlocked,())
            self.assertEqual(book.reconcile_orders(fetch_orders(self.api(rows=rows))).unlocked,('2026-12-18',))

    def test_reminder_uses_live_active_projection_for_real_booking(self):
        with tempfile.TemporaryDirectory() as folder:
            book=Booking('synthetic','synthetic',state_path=Path(folder)/'orders.db')
            book.api=self.api()
            snap=ReminderService._official_snapshot(book)
            self.assertTrue(snap.complete)
            self.assertEqual([r.order_id for r in snap.records],['active'])
            book.api.order_details.assert_called_once_with('active','')

if __name__ == '__main__':
    unittest.main()
