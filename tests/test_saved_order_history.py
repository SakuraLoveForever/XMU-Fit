"""Saved history survives restarts without becoming live booking evidence."""
from copy import deepcopy
from dataclasses import asdict
from types import SimpleNamespace
from unittest.mock import Mock, patch
import unittest
from orders import fetch_orders, OrderSnapshot, ReconcileResult, OrdersError, _record
from test_orders import raw, api_for
import test_gui as fixture


class SavedHistoryTests(unittest.TestCase):
    def api(self, rows, uid='one'):
        api = api_for([rows, []])
        api._uid = uid
        api.client.base_url = 'https://isolated.example'
        return api

    def test_saved_fingerprints_survive_restart_and_refresh_changes(self):
        rows = [raw('ended', 2), raw('missed', 4, audit_status_text='未核销'), raw('active')]
        saved = {}
        fetch_orders(self.api(rows), saved_history=saved)
        self.assertEqual(len(saved), 2)
        restarted = deepcopy(saved)
        api = self.api(rows)
        snap = fetch_orders(api, saved_history=restarted, reuse_saved=True)
        api.order_details.assert_called_once_with('active', '')
        self.assertTrue(snap.history_omitted)
        changed = self.api([dict(rows[0], date='2026-12-19'), *rows[1:]])
        fetch_orders(changed, saved_history=restarted, reuse_saved=True)
        self.assertEqual(changed.order_details.call_count, 2)
        other = self.api(rows, 'different')
        fetch_orders(other, saved_history=deepcopy(saved), reuse_saved=True)
        self.assertEqual(other.order_details.call_count, 3)
        forced = self.api(rows)
        self.assertFalse(fetch_orders(forced, saved_history=saved).history_omitted)
        self.assertEqual(forced.order_details.call_count, 3)

    def test_failed_read_never_replaces_saved_details(self):
        saved = {}
        fetch_orders(self.api([raw('old', 2)]), saved_history=saved)
        previous = deepcopy(saved)
        failed = self.api([raw('new', 2)])
        failed.order_details.side_effect = TimeoutError()
        self.assertFalse(fetch_orders(failed, saved_history=saved).complete)
        self.assertEqual(saved, previous)


class SavedViewTests(unittest.TestCase):
    setUp = fixture.WindowTests.setUp
    tearDown = fixture.WindowTests.tearDown

    def test_custom_limit_survives_restart_and_does_not_skip_older_active_orders(self):
        from booking import Booking
        from pathlib import Path
        self.app.recent_order_limit = 2
        with patch.object(fixture.gui, 'save') as save:
            self.app.persist()
            settings = save.call_args.args[1]
        self.assertEqual(settings['recent_order_limit'], 2)
        with patch.object(fixture.gui, 'load', side_effect=lambda name: settings if name == 'settings' else {}):
            app = fixture.gui.App()
            app.withdraw()
        try:
            self.assertEqual(app.recent_order_limit, 2)
            book = Booking('isolated', 'one', multi=True, state_path=Path(self.task_temp.name)/'limit.db')
            with book._db() as db:
                db.execute("INSERT INTO order_slots VALUES (?,?,?,?,?,?,?,?)",
                           (book.account,'2026-12-19','16','14','19:30-21:00','67','success',''))
            app.features._reminder_session = SimpleNamespace(account=book.account, sid='isolated', uid='one')
            rows = [raw(str(i), 2) for i in range(47)] + [raw('active')]
            api = SavedHistoryTests().api(rows)
            with patch('xdty_booking.api.ApiClient'), patch('xdty_booking.api.XdtyApi', return_value=api):
                result = app.features.orders_reader(book)(None, None)
            self.assertEqual([call.args[0] for call in api.order_details.call_args_list], ['active','0','1'])
            self.assertTrue(result.history_omitted)
        finally:
            fixture.destroy_window(app)

    def test_open_restores_account_history_before_async_read(self):
        v = self.app.features.orders
        self.app.client.account = 'one'
        old = _record(raw('saved', 2), {})
        v.history_load = Mock(return_value={'records': [asdict(old)]})
        v.refresh = Mock()
        v.open_cached()
        self.assertEqual(v.records, (old,))
        v.refresh.assert_called_once_with(cached=True)
        self.app.client.account = 'two'
        v.history_load.return_value = {}
        v.open_cached()
        self.assertEqual(v.records, ())
        v.history_load.assert_called_with('orders-history-two')

    def test_partial_and_active_refresh_preserve_detailed_history(self):
        v = self.app.features.orders
        v.account = self.app.client.account
        old = _record(raw('old', 2), {})
        v._merge((old,))
        v._keep_history = True
        v._merge((_record({'order_id': 'old', 'audit_status': 2}, {}), _record(raw('active'), {})))
        self.assertIn(old, v.records)
        self.assertEqual(len(v.records), 2)
        v._merge((_record(raw('active'), {}),))
        self.assertIn(old, v.records)

    def test_same_account_receipt_then_open_restores_history(self):
        v = self.app.features.orders
        self.app.client.account = 'one'
        v.add_receipt(fixture.slot(), self.app.client.account)
        old = _record(raw('old', 2), {})
        v.history_load = lambda name: {'details': {'saved': [asdict(old)]}}
        v.refresh = Mock()
        v.open_cached()
        self.assertIn(old, v.records)
        self.assertEqual(len(v._receipts), 1)

    def test_superseded_read_never_saves_and_storage_failure_keeps_live_result(self):
        app = self.app
        v = app.features.orders
        queued = []
        v.run_async = lambda work, done: queued.append((work, done)) or True
        old = _record(raw('old', 2), {})
        saver = Mock(side_effect=OSError('isolated storage failure'))
        def factory(booking, **kw):
            read = Mock(return_value=OrderSnapshot((old,), True, 1))
            read.safe_to_unlock = lambda: False
            read.save_history = saver
            return read
        v.reader_factory = factory
        app.client.reconcile_orders.side_effect = lambda snapshot: ReconcileResult(snapshot)
        v.refresh(cached=True)
        work, done = queued.pop()
        result = work()
        v.clear_account()
        done(result, None)
        saver.assert_not_called()
        v.refresh(cached=True)
        work, done = queued.pop()
        done(work(), None)
        saver.assert_called_once()
        self.assertIn(old, v.records)
        self.assertIn('暂未保存', v.status.get())
        self.assertFalse(v.loading)

    def test_reader_persists_only_complete_history_and_never_overwrites_on_active_refresh(self):
        app = self.app
        app.client.account = 'one'
        data = {}
        app.storage_load = lambda name: deepcopy(data.get(name, {}))
        app.storage_save = lambda name, value: data.__setitem__(name, deepcopy(value))
        app.features._reminder_session = SimpleNamespace(account='one', sid='isolated', uid='one')
        rows = [raw('old', 2), raw('active')]
        with patch('xdty_booking.api.ApiClient'), patch('xdty_booking.api.XdtyApi', return_value=SavedHistoryTests().api(rows)):
            read = app.features.orders_reader(app.client)
            result = read(None, None)
            read.save_history()
        saved = deepcopy(data)
        self.assertEqual([row['order_id'] for values in data['orders-history-one']['details'].values() for row in values], ['old'])
        api = SavedHistoryTests().api(rows)
        with patch('xdty_booking.api.ApiClient'), patch('xdty_booking.api.XdtyApi', return_value=api):
            read = app.features.orders_reader(app.client, cached=True)
            result = read(None, None)
            read.save_history()
        api.order_details.assert_called_once_with('active', '')
        self.assertTrue(result.history_omitted)
        api = SavedHistoryTests().api([raw('active')])
        with patch('xdty_booking.api.ApiClient'), patch('xdty_booking.api.XdtyApi', return_value=api):
            app.features.orders_reader(app.client, active_only=True)(None, None)
        self.assertEqual(data, saved)

if __name__ == '__main__':
    unittest.main()
