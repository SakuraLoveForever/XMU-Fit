"""Offline weekly execution using hidden Tk, temporary SQLite and blocked HTTP."""
from datetime import datetime, timedelta
import unittest
from unittest.mock import Mock, patch

from policies import BEIJING
from scheduling import Plan
import test_multi_monitor as fixture


class WeeklyRuntimeTests(unittest.TestCase):
    def setUp(self):
        fixture.MultiMonitorTests.setUp(self)
        a = self.app
        a.monitoring = False
        a.work = Mock()  # Never dispatch login, model loading, query or submission.
        a.automatic = Mock()
        a.storage_save = Mock()
        a.persist = Mock()
        a.both_days.set(True)
        a.date.set("")
        a.selection.times.clear()
        self.f = a.features
        self.f.shared_times.set(True)
        self.f.continuous.set(True)
        self.f.day_times = {self.day: {"times": [], "priority": "latest"}}
        self.f.policy.ordered = [self.slots[-1].time]
        self.when = datetime.fromisoformat(self.day).replace(hour=7, tzinfo=BEIJING) - timedelta(days=1)
        weekday = (self.when + timedelta(days=1)).weekday()
        self.rule = {"times": [self.slots[0].time, self.slots[-1].time], "priority": "earliest"}
        self.f.plan = Plan(dict(mode="weekly", enabled=True, weekdays=[weekday],
                                weekly_rules={str(weekday): self.rule}))
        self.f.preflight_done.add(self.when.isoformat())
        self.f.reminders.check_async = Mock()

    tearDown = fixture.MultiMonitorTests.tearDown

    def trigger(self):
        with patch("scheduling.now", return_value=self.when), patch("desktop_features.now", return_value=self.when), patch.object(self.app, "after", return_value=None):
            self.f.tick()

    def test_plan_isolated_and_priority_beats_lobby_order(self):
        a = self.app
        self.trigger()
        self.assertTrue(a.monitoring)
        self.f.roll_dates()
        self.assertEqual(a.target_dates, [self.day])
        self.assertEqual(a.task_times(self.day), self.rule["times"])
        a.advance(a.generation)
        a.automatic.assert_called_once_with(self.slots[0], a.generation)
        self.assertEqual(a.selection.times, set())
        self.assertEqual(a.date.get(), "")
        self.assertTrue(a.both_days.get())
        self.assertEqual(self.f.day_times, {self.day: {"times": [], "priority": "latest"}})
        self.assertEqual(self.f.policy.ordered, [self.slots[-1].time])
        a.persist.assert_not_called()

    def test_override_survives_resume_without_replacing_lobby(self):
        self.f.shared_times.set(False)
        self.f.plan.exceptions[self.day] = {"times": [self.slots[1].time]}
        self.trigger()
        saved = self.app.storage_save.call_args_list[0].args[1]
        self.assertEqual(saved["scheduled_rule"]["priority"], "earliest")
        self.app.stop(manual=False)
        self.f.plan.exceptions.clear()
        self.f.start_saved(saved, [self.day], None)
        self.assertEqual(self.app.task_times(self.day), [self.slots[1].time])
        self.assertEqual(self.f.day_times[self.day]["times"], [])

    def test_lobby_launch_and_recovery_blocked(self):
        a = self.app
        a.runtime = Mock(settings={"auto_book_on_launch": True})
        a.refresh = Mock()
        a.start = Mock()
        a.storage_load = Mock(return_value=dict(account=self.b.account, dates=[self.day], mode="monitor"))
        a._initial_refresh(a.client, a.generation)
        a.refresh.assert_called_once_with(None)
        self.f.restore(automatic=True)
        self.f.paused_run = a.storage_load.return_value
        self.assertFalse(self.f.resume_paused())
        a.start.assert_not_called()

    def test_legacy_fallback_and_explicit_empty(self):
        self.app.selection.times = {self.slots[1].time}
        legacy = self.f.execution_rule(Plan(dict(mode="weekly")), self.day)
        self.assertEqual(legacy["times"], [self.slots[1].time])
        self.assertFalse(legacy["explicit_priority"])
        self.rule["times"] = []
        self.f.event = Mock()
        self.trigger()
        self.assertFalse(self.app.monitoring)
        self.assertIn(self.when.isoformat(), self.f.completed_plans)

    def test_court_mismatch_skips_due_plan_without_polling(self):
        self.f.plan.court = dict(category_id="8", stadium_id="16", venue_id="14", area_id="67",
                                 stadium_name="翔安校区健身房", project_name="健身房", name="爱秋体育馆健身房")
        self.app.client.court = dict(category_id="9", stadium_id="25", venue_id="33", area_id="205",
                                     stadium_name="翔安校区一期网球场", project_name="网球", name="5号场")
        self.f.event = Mock()
        self.trigger()
        self.assertFalse(self.app.monitoring)
        self.assertIn(self.when.isoformat(), self.f.completed_plans)
        self.assertIn("目标场馆不一致", self.f.plan_status.get())
        self.f.event.assert_called_once()

    def test_occupied_queue_blocks_plan_tick(self):
        from types import SimpleNamespace
        self.app.booking_queue = SimpleNamespace(occupied=True)
        self.trigger()
        self.assertFalse(self.app.monitoring)
        self.assertNotIn(self.when.isoformat(), self.f.completed_plans)
