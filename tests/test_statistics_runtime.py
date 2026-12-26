"""Regression coverage for live dispatch, venue switching and the read-only heatmap."""
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch
import unittest

import test_captcha_guard_integration as captcha
import test_queue_runner as queue_fixture
import test_sports_desk as sports
from test_gui import slot


class LedgerProjectionTests(unittest.TestCase):
    def test_read_only_legacy_projection_excludes_resolved_and_supports_old_schema(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import sqlite3
        from statistics_store import StatisticsStore
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'ledger.db'
            with sqlite3.connect(path) as db:
                db.executescript("CREATE TABLE orders(account,day,state); CREATE TABLE order_meta(account,day,slot_time,area_id,order_id);")
                db.execute('INSERT INTO orders VALUES (?,?,?)', ('owner','2099-01-01','unknown'))
                db.execute('INSERT INTO order_meta VALUES (?,?,?,?,?)', ('owner','2099-01-01','19:30-21:00','67','official'))
            db.close()
            before = path.read_bytes()
            self.assertEqual(StatisticsStore._pending_rows(path,'owner','2099-01-01'), [('16','14','67','19:30-21:00')])
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(StatisticsStore._pending_rows(path,'another','2099-01-01'), [])
            with sqlite3.connect(path) as db:
                db.executescript('CREATE TABLE order_legacy_resolved(account,day,slot_time,area_id,order_id);')
                db.execute('INSERT INTO order_legacy_resolved VALUES (?,?,?,?,?)', ('owner','2099-01-01','19:30-21:00','67','official'))
            db.close()
            before = path.read_bytes()
            self.assertEqual(StatisticsStore._pending_rows(path,'owner','2099-01-01'), [])
            self.assertEqual(path.read_bytes(), before)


class VenueStatisticsTests(unittest.TestCase):
    setUp = sports.SportsDeskTests.setUp
    tearDown = sports.SportsDeskTests.tearDown

    def test_same_time_in_two_venues_has_distinct_history_and_heatmaps(self):
        app = self.app
        features = app.features
        features.stats_enabled.set(True)
        store = features.get_store()
        view = features.stats_view
        view.run_async = None
        first = dict(self.b.court)
        second = dict(first, stadium_id="9", venue_id="8", category_id="3", area_id="23",
                      user_range="[23,24]", badminton_mode="time", project_name="羽毛球",
                      stadium_name="思明风雨球馆")
        sample = replace(slot(self.tm, self.day, 1), occupation="available")
        # The previous release did not identify the venue reliably.
        store.record([replace(sample, remaining=99)], self.b.account, "16")
        for court in (first, second, first):
            self.b.use_court(court)
            app.refreshed([replace(sample, stadium_id=court["stadium_id"],
                                   venue_id=court["venue_id"], column_id=court["area_id"])], None)
        store.queue.join()
        rows = store.details(account=self.b.account)["rows"]
        self.assertEqual(len({row[0] for row in rows}), 3)
        self.assertEqual(sorted(row[7] for row in rows), [1, 1, 2])
        for court, samples in ((first, 2), (second, 1)):
            self.b.use_court(court)
            view.refresh()
            text = view.text.get("1.0", "end-1c")
            self.assertIn(court["stadium_name"], text)
            self.assertIn(f"{samples}次采样", text)
            self.assertEqual(text.count("次采样"), 1)
            self.assertNotIn("余量99", text)
        self.api.add_order.assert_not_called()

    def test_previous_court_callback_cannot_overwrite_report(self):
        view = self.app.features.stats_view
        deferred = []
        view.run_async = lambda fn, done: deferred.append((fn, done))
        view.refresh()
        fn, done = deferred.pop()
        self.b.use_court(dict(self.b.court, stadium_id="25", venue_id="33", category_id="9"))
        view.show("当前场馆")
        done(fn(), None)
        self.assertEqual(view.text.get("1.0", "end-1c"), "当前场馆")


class SubmissionStatisticsTests(unittest.TestCase):
    setUp = captcha.CaptchaGuardIntegrationTests.setUp
    tearDown = captcha.CaptchaGuardIntegrationTests.tearDown
    pump = captcha.CaptchaGuardIntegrationTests.pump

    def unknown(self, limit):
        a = self.app
        a.settings["daily_limits"] = {"8": limit}
        self.client.multi = True
        f = a.features
        f.stats_enabled.set(True)
        target = a.slots[0]
        f.record_task(target.date, "waiting")
        self.client.api.add_order.return_value = {"status": 0, "outcome_unknown": True}
        a.advance = Mock()
        a.automatic(target, a.generation)
        self.pump(lambda: not a.busy and not a.submitting)
        store = f.get_store()
        store.queue.join()
        data = store.details(account=self.client.account)
        self.assertEqual(self.client.slot_state(target), "unknown")
        self.client.api.add_order.assert_called_once()
        self.assertEqual((data["targets"], data["confirmed"], data["unknown"]), (1, 0, 1))
        f.record_task(target.date, "waiting")
        store.queue.join()
        self.assertEqual(store.details(account=self.client.account)["unknown"], 1)
        # Statistics cannot release a lock, even if later upgraded to confirmed.
        store.task(self.client.account, target.date, "success")
        store.queue.join()
        self.assertEqual(store.details(account=self.client.account)["unknown"], 1)
        f.record_task(target.date, "success", owner=self.client, slot=replace(target, time="18:00-19:00"))
        store.queue.join()
        self.assertEqual(store.details(account=self.client.account)["unknown"], 1)
        f.record_task(target.date, "success", owner=self.client, slot=target)
        store.queue.join()
        self.assertEqual(store.details(account=self.client.account)["unknown"], 0)
        self.assertEqual(self.client.slot_state(target), "unknown")

    def test_unknown_submission_with_limit(self):
        self.unknown(True)

    def test_unknown_submission_without_limit(self):
        self.unknown(False)

    def test_same_day_success_and_unknown_survive_restart_until_exact_confirmation(self):
        a, client = self.app, self.client
        client.multi = True
        a.settings["daily_limits"] = {"8": False}
        a.features.stats_enabled.set(True)
        a.advance = Mock()
        a.features.orders.refresh = Mock()
        original = a.slots[0]
        response = client.api.get_intervals.return_value
        first_group = response.time_slot_list[0]
        other_group = replace(first_group, time_range="20:00-21:00", start_time="20:00", end_time="21:00",
                              slots=[replace(first_group.slots[0], interval_id="second-interval")])
        response.time_slot_list.append(other_group)
        targets = [s for s in client.query() if s.date == original.date]
        self.assertEqual(len(targets), 2)
        client.api.add_order.side_effect = [{"status": 1}, {"status": 0, "outcome_unknown": True}]
        for target in targets:
            a.automatic(target, a.generation)
            self.pump(lambda: not a.busy and not a.submitting)
        store = a.features.get_store()
        store.queue.join()
        self.assertEqual([client.slot_state(s) for s in targets], ["success", "unknown"])
        self.assertEqual(tuple(store.details(account=client.account)[k] for k in ("targets", "confirmed", "unknown")), (1, 1, 1))
        from statistics_store import StatisticsStore
        store.close()
        reopened = StatisticsStore(store.path)
        self.addCleanup(reopened.close)
        self.assertTrue(reopened.ready.wait(2))
        a.features.store = reopened
        a.features.record_task(targets[0].date, "success", owner=client, slot=targets[0])
        reopened.queue.join()
        self.assertEqual(reopened.details(account=client.account)["unknown"], 1)
        wrong_court = replace(targets[1], column_id="another-area")
        a.features.record_task(wrong_court.date, "success", owner=client, slot=wrong_court)
        reopened.queue.join()
        self.assertEqual(reopened.details(account=client.account)["unknown"], 1)
        a.features.record_task(targets[1].date, "success", owner=client, slot=targets[1])
        reopened.queue.join()
        self.assertEqual(reopened.details(account=client.account)["unknown"], 0)
        self.assertEqual(client.slot_state(targets[1]), "unknown")

    def test_official_reconciliation_only_resolves_matching_pending_slot(self):
        from orders import OfficialOrder, OrderSnapshot
        a, client = self.app, self.client
        client.multi = True
        a.settings["daily_limits"] = {"8": False}
        a.features.stats_enabled.set(True)
        a.features.notify_success = Mock()
        a.advance = Mock()
        target = a.slots[0]
        client.api.add_order.return_value = {"status": 0, "outcome_unknown": True}
        a.automatic(target, a.generation)
        self.pump(lambda: not a.busy and not a.submitting)
        store = a.features.get_store()
        store.queue.join()
        order = OfficialOrder("confirmed-official", "official-number", target.date,
                              target.time, "周五", "翔安", target.venue,
                              target.stadium_id, target.venue_id, target.column_id, "active", "有效预约")
        other = replace(order, order_id="other-order", time="20:00-21:00")
        result = client._reconcile_slots(OrderSnapshot((other,), True, 1))
        a.features.apply_reconciliation(result)
        store.queue.join()
        self.assertEqual(store.details(account=client.account)["unknown"], 1)
        self.assertEqual(client.slot_state(target), "unknown")
        result = client._reconcile_slots(OrderSnapshot((order,), True, 1))
        self.assertEqual([r.time for r in result.confirmed], [target.time])
        a.features.apply_reconciliation(result)
        store.queue.join()
        self.assertEqual(store.details(account=client.account)["unknown"], 0)
        self.assertEqual(client.slot_state(target), "success")

    def test_confirmed_cancellation_then_new_unknown_at_same_slot(self):
        from orders import OfficialOrder, OrderSnapshot
        a, client = self.app, self.client
        client.multi = True
        a.settings["daily_limits"] = {"8": False}
        a.features.stats_enabled.set(True)
        a.features.orders.refresh = Mock()
        a.advance = Mock()
        target = a.slots[0]
        client.api.add_order.return_value = {"status": 1, "data": {"order_id": "first-order"}}
        a.automatic(target, a.generation)
        self.pump(lambda: not a.busy and not a.submitting)
        cancelled = OfficialOrder("first-order", "number", target.date, target.time, "周五", "翔安",
                                  target.venue, target.stadium_id, target.venue_id, target.column_id,
                                  "cancelled", "已取消")
        client.reconcile_orders(OrderSnapshot((cancelled,), True, 1))
        self.assertIsNone(client.slot_state(target))
        target = next(s for s in client.query() if s.date == target.date and s.time == target.time)
        client.api.add_order.return_value = {"status": 0, "outcome_unknown": True}
        a.automatic(target, a.generation)
        self.pump(lambda: not a.busy and not a.submitting)
        store = a.features.get_store()
        store.queue.join()
        data = store.details(account=client.account)
        self.assertEqual((data["targets"], data["confirmed"], data["unknown"]), (1, 1, 1))
        self.assertEqual(client.slot_state(target), "unknown")

    def test_optional_statistics_failure_and_incomplete_slot_do_not_escape(self):
        f = self.app.features
        f.stats_enabled.set(True)
        with patch.object(f, "get_store", side_effect=OSError("offline fixture")):
            f.record_task(self.app.slots[0].date, "success", slot=self.app.slots[0])
        f.record_task(self.app.slots[0].date, "success", slot=SimpleNamespace(stadium_id=None))
        self.client.api.add_order.assert_not_called()

    def test_existing_unknown_discovered_after_statistics_enabled_survives_other_success(self):
        a, client = self.app, self.client
        client.multi = True
        a.settings["daily_limits"] = {"8": False}
        real_advance = a.advance
        a.advance = Mock()
        a.features.orders.refresh = Mock()
        first = a.slots[0]
        group = client.api.get_intervals.return_value.time_slot_list[0]
        other = replace(group, time_range="20:00-21:00", start_time="20:00", end_time="21:00",
                        slots=[replace(group.slots[0], interval_id="second-interval")])
        client.api.get_intervals.return_value.time_slot_list.append(other)
        client.api.add_order.side_effect = [{"status": 0, "outcome_unknown": True}, {"status": 1}]
        a.automatic(first, a.generation)
        self.pump(lambda: not a.busy and not a.submitting)
        self.assertEqual(client.slot_state(first), "unknown")
        a.features.stats_enabled.set(True)
        a.monitoring = True
        a.features.stopped.clear()
        a.completed_dates.clear()
        a.attempted_dates.clear()
        a.selection.times = {first.time, other.time_range}
        a.slots = client.query()
        real_advance(a.generation)
        self.pump(lambda: not a.busy and not a.submitting)
        store = a.features.get_store()
        store.queue.join()
        data = store.details(account=client.account)
        self.assertEqual((data['targets'], data['confirmed'], data['unknown']), (1, 1, 1))
        self.assertEqual(client.api.add_order.call_count, 2)
        from orders import OfficialOrder, OrderSnapshot
        order = OfficialOrder('late-confirmation', 'number', first.date, first.time, '周五', '翔安', first.venue,
                              first.stadium_id, first.venue_id, first.column_id, 'active', '有效预约')
        a.features.apply_reconciliation(client._reconcile_slots(OrderSnapshot((order,), True, 1)))
        store.queue.join()
        self.assertEqual(store.details(account=client.account)['unknown'], 0)
        a.features.record_pending_submissions(client, first.date)
        store.queue.join()
        self.assertEqual(store.details(account=client.account)['unknown'], 0)


class QueueStatisticsTests(unittest.TestCase):
    setUp = queue_fixture.QueueRunnerTests.setUp
    tearDown = queue_fixture.QueueRunnerTests.tearDown

    def test_unknown_response_does_not_count_as_retry_or_success(self):
        self.app.features.stats_enabled.set(True)
        self.api.add_order.side_effect = TimeoutError()
        done = Mock()
        self.runner.attempt(self.task, done, skip_validate=True)
        self.assertEqual(done.call_args.args[0], "unknown")
        self.api.add_order.assert_called_once()
        store = self.app.features.get_store()
        store.queue.join()
        self.assertEqual(store.details(account=self.b.account)["unknown"], 1)

    def test_preexisting_unknown_uses_ledger_scope_without_another_submission(self):
        self.api.add_order.side_effect = TimeoutError()
        self.runner.attempt(self.task, Mock(), skip_validate=True)
        self.app.features.stats_enabled.set(True)
        done = Mock()
        self.runner.attempt(self.task, done, skip_validate=True)
        self.assertEqual(done.call_args.args[0], 'unknown')
        self.api.add_order.assert_called_once()
        store = self.app.features.get_store()
        store.queue.join()
        data = store.details(account=self.b.account)
        self.assertEqual(data['unknown'], 1)
        rows = store._read('SELECT identity FROM task_submissions WHERE account=?', (self.b.account,))
        import json
        self.assertEqual([json.loads(row[0]) for row in rows], [['9', '8', '23', self.tm]])
        store.task(self.b.account, self.day, 'success', submission=json.dumps(['16','14','67',self.tm], separators=(',', ':')))
        store.queue.join()
        self.assertEqual(store.details(account=self.b.account)['unknown'], 1)
