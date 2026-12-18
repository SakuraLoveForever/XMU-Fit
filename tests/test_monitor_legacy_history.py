"""Resolved migration evidence must not expand every monitoring poll."""
from pathlib import Path
import tempfile
import unittest

from booking import Booking, RetryLater
from test_orders import raw, api_for


class LegacyHistoryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.booking = Booking('synthetic', 'legacy-history',
                               state_path=Path(folder.name)/'orders.db', multi=True)
        with self.booking._db() as db:
            db.execute('INSERT INTO orders VALUES (?,?,?)',
                       (self.booking.account, '2026-12-18', 'unknown'))
            db.execute('INSERT INTO order_meta VALUES (?,?,?,?,?)',
                       (self.booking.account, '2026-12-18', '19:30-21:00', '67', 'legacy'))
            db.execute('INSERT INTO order_legacy_resolved VALUES (?,?,?,?,?)',
                       (self.booking.account, '2026-12-18', '19:30-21:00', '67', 'legacy'))
        self.rows = [raw('legacy', 3)] + [raw(str(i), 2) for i in range(42)]
        self.rows.append(raw('current'))
        self.rows[-1]['date'] = '2026-12-19'

    def install_api(self):
        self.booking.api = api_for([self.rows, []])

    def test_resolved_cancelled_legacy_never_repeats_full_history(self):
        for _ in range(2):
            self.install_api()
            result = self.booking.reconcile_monitor()
            self.assertTrue(result.snapshot.history_omitted)
            self.booking.api.order_details.assert_called_once_with('current', '')
            self.assertEqual(result.unlocked, ())
        # The explicit history view still reads every official detail.
        self.install_api()
        self.assertEqual(len(self.booking.fetch_orders().records), 44)
        self.assertEqual(self.booking.api.order_details.call_count, 44)

    def test_new_legacy_attempt_does_not_match_old_migration_marker(self):
        with self.booking._db() as db:
            db.execute("UPDATE order_meta SET slot_time='18:00-19:00'")
        self.install_api()
        result = self.booking.reconcile_monitor()
        self.assertFalse(result.snapshot.history_omitted)
        self.assertEqual(self.booking.api.order_details.call_count, 44)

    def test_current_slot_using_same_identifier_still_requires_full_history(self):
        with self.booking._db() as db:
            db.execute('INSERT INTO order_slots VALUES (?,?,?,?,?,?,?,?)',
                       (self.booking.account, '2026-12-18', '16', '14',
                        '19:30-21:00', '67', 'unknown', 'legacy'))
        self.install_api()
        self.booking.api.order_details.side_effect = TimeoutError()
        with self.assertRaises(RetryLater):
            self.booking.reconcile_monitor()
        with self.booking._db() as db:
            self.assertEqual(db.execute("SELECT state FROM order_slots WHERE order_id='legacy'").fetchone()[0], 'unknown')
        self.install_api()
        result = self.booking.reconcile_monitor()
        self.assertFalse(result.snapshot.history_omitted)
        self.assertEqual(self.booking.api.order_details.call_count, 44)
        self.assertEqual(result.unlocked, ('2026-12-18',))

    def test_single_day_ledger_keeps_its_lock_despite_migration_marker(self):
        self.booking.multi = False
        self.install_api()
        result = self.booking.reconcile_monitor()
        self.assertFalse(result.snapshot.history_omitted)
        self.assertEqual(self.booking.api.order_details.call_count, 44)
        self.assertEqual(result.unlocked, ('2026-12-18',))


if __name__ == '__main__':
    unittest.main()
