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

    def test_target_days_ignores_unrelated_cancelled_locks_and_fast_fails_incomplete_full_scan(self):
        with self.booking._db() as db:
            db.execute('INSERT INTO order_slots VALUES (?,?,?,?,?,?,?,?)',
                       (self.booking.account, '2026-12-18', '16', '14',
                        '19:30-21:00', '67', 'success', 'legacy'))
        self.install_api()
        # Booking 2026-12-20 must not expand all 44 historical orders for a cancelled 2026-12-18 lock.
        result = self.booking.reconcile_monitor(target_days=('2026-12-20',))
        self.assertTrue(result.snapshot.history_omitted)
        self.booking.api.order_details.assert_called_once_with('current', '')
        self.assertEqual(result.unlocked, ())
        # When the target day itself needs a full scan, stop immediately on the first detail failure.
        self.install_api()
        self.booking.api.order_details.side_effect = TimeoutError()
        with self.assertRaises(RetryLater):
            self.booking.reconcile_monitor(target_days=('2026-12-18',))
        self.assertEqual(self.booking.api.order_details.call_count, 1)
        # Once network recovers, targeting 2026-12-18 still unlocks safely with full live evidence.
        self.install_api()
        result = self.booking.reconcile_monitor(target_days=('2026-12-18',))
        self.assertFalse(result.snapshot.history_omitted)
        self.assertEqual(self.booking.api.order_details.call_count, 44)
        self.assertEqual(result.unlocked, ('2026-12-18',))

    def test_scope_current_sport_and_targeted_unlock_skip_unrelated_history(self):
        with self.booking._db() as db:
            # Cancelled tennis lock on 2026-12-18 (stadium=14, venue=12, category=9).
            db.execute('INSERT OR REPLACE INTO sport_venues VALUES (?,?,?)', ('14', '12', '9'))
            db.execute('INSERT INTO order_slots VALUES (?,?,?,?,?,?,?,?)',
                       (self.booking.account, '2026-12-18', '14', '12',
                        '15:00-16:00', '35', 'success', 'legacy'))
        # Current booking court is gym (16/14, category=8): same-day cancelled tennis lock must NOT expand history.
        self.install_api()
        result = self.booking.reconcile_monitor(target_days=('2026-12-18',), scope_current_sport=True, recent_order_limit=5)
        self.assertTrue(result.snapshot.history_omitted)
        self.booking.api.order_details.assert_called_once_with('current', '')
        self.assertEqual(result.unlocked, ())

        # Now add a cancelled gym lock on 2026-12-18 and run targeted unlock with recent_order_limit=5.
        with self.booking._db() as db:
            db.execute('INSERT INTO order_slots VALUES (?,?,?,?,?,?,?,?)',
                       (self.booking.account, '2026-12-18', '16', '14',
                        '19:30-21:00', '67', 'success', 'legacy'))
        self.install_api()
        result = self.booking.reconcile_monitor(target_days=('2026-12-18',), scope_current_sport=True, recent_order_limit=5)
        self.assertFalse(result.snapshot.history_omitted)
        # Only active ('current') + target cancelled ('legacy') = 2 calls instead of 44!
        self.assertEqual(self.booking.api.order_details.call_count, 2)
        self.assertEqual(result.unlocked, ('2026-12-18',))

        # A recent 未核销 conflict still blocks targeted unlock safely.
        with self.booking._db() as db:
            db.execute('INSERT INTO order_slots VALUES (?,?,?,?,?,?,?,?)',
                       (self.booking.account, '2026-12-18', '16', '14',
                        '19:30-21:00', '67', 'success', 'legacy'))
        conflict_rows = [raw('legacy', 3), raw('noshow', 4, audit_status_text='未核销')] + [raw(str(i), 2) for i in range(42)]
        self.booking.api = api_for([conflict_rows, []])
        result = self.booking.reconcile_monitor(target_days=('2026-12-18',), scope_current_sport=True, recent_order_limit=5)
        self.assertEqual(self.booking.api.order_details.call_count, 2)
        self.assertEqual(result.unlocked, ())

    def test_monitored_detail_cancellation_is_checked_under_any_header(self):
        for header in (1, 2, 4):
            with self.subTest(header=header):
                with self.booking._db() as db:
                    db.execute('INSERT OR REPLACE INTO order_slots VALUES (?,?,?,?,?,?,?,?)',
                               (self.booking.account, '2026-12-18', '16', '14',
                                '19:30-21:00', '67', 'success', 'locked'))
                rows = [raw('locked', header)] + [raw(str(i), 2) for i in range(42)]
                self.booking.api = api_for([rows, []])
                self.booking.api.order_details.return_value = {'status': 1, 'data': {'details': [{'status': 3}]}}
                result = self.booking.reconcile_monitor(target_days=('2026-12-18',),
                                                       scope_current_sport=True, recent_order_limit=5)
                self.assertEqual(result.unlocked, ('2026-12-18',))
                self.assertEqual(self.booking.sport_locks('2026-12-18'), {})
                self.booking.api.order_details.assert_called_once_with('locked', '')

    def test_monitored_non_cancelled_or_failed_detail_keeps_lock(self):
        for status in (1, 2, 4, 'timeout', 'missing'):
            with self.subTest(status=status):
                self.booking._monitor_order_states = {}
                with self.booking._db() as db:
                    db.execute('INSERT OR REPLACE INTO order_slots VALUES (?,?,?,?,?,?,?,?)',
                               (self.booking.account, '2026-12-18', '16', '14',
                                '19:30-21:00', '67', 'success', 'locked'))
                self.booking.api = api_for([([] if status == 'missing' else [raw('locked', 2)]), []])
                if status == 'timeout':
                    self.booking.api.order_details.side_effect = TimeoutError()
                else:
                    self.booking.api.order_details.return_value = {'status': 1, 'data': {'details': [{'status': status}]}}
                try:
                    result = self.booking.reconcile_monitor(target_days=('2026-12-18',),
                                                           scope_current_sport=True, recent_order_limit=5)
                    self.assertEqual(result.unlocked, ())
                except RetryLater:
                    self.assertEqual(status, 'timeout')
                self.assertEqual(self.booking.sport_locks('2026-12-18'),
                                 {'19:30-21:00': 'unknown' if status == 4 else 'success'})
                with self.booking._db() as db:
                    self.assertEqual(db.execute("SELECT state FROM order_slots WHERE order_id='locked'").fetchone()[0], 'success')

    def test_legacy_unverified_order_remains_protected_and_is_not_success(self):
        self.booking.multi = False
        self.booking.api = api_for([[raw('legacy', 4, audit_status_text='未核销')], []])
        self.booking.api.order_details.return_value = {'status': 1, 'data': {'details': [{'status': 4}]}}
        result = self.booking.reconcile_monitor(target_days=('2026-12-18',), recent_order_limit=5)
        self.assertEqual(result.unlocked, ())
        self.assertEqual(self.booking.day_state('2026-12-18'), 'unknown')



if __name__ == '__main__':
    unittest.main()
