"""Plan mode, venue scope and next-occurrence regressions without school I/O."""
from copy import deepcopy
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch
import unittest

from desktop_features import DesktopFeatures
from policies import BEIJING
from scheduling import Plan
import test_captcha_guard_integration as captcha
import test_weekly_bridge as fixture
from xdty_booking.core.models import SlotItem, TimeSlotGroup


GYM = dict(category_id="8", stadium_id="16", venue_id="14", area_id="67")
TENNIS = dict(category_id="9", stadium_id="25", venue_id="33", area_id="205")


class PlanModeRegressions(unittest.TestCase):
    def setUp(self):
        setup = fixture.WeeklyBridgeTests()
        setup.setUp()
        self.f = setup.f
        self.bridge = setup.bridge
        self.f.app.client = SimpleNamespace(court=GYM, account="synthetic-owner")
        self.f.app.selection.times = {"19:30-21:00"}
        self.f.plan = Plan(dict(mode="weekly", account="synthetic-owner", court=GYM,
            weekdays=[0], weekly_rules={"0": {"times": ["16:00-17:30"], "priority": "earliest"}},
            exceptions={"2030-01-07": {"times": ["18:00-19:00"], "priority": "earliest"}}))
        self.f.once.set("2030-01-07T07:00")

    def test_switching_to_once_uses_shared_lobby_and_retains_weekly_draft(self):
        self.f.mode.set("once")
        self.f.shared_times.set(True)
        self.f.day_times["2030-01-07"] = {"times": ["12:00-13:00"], "priority": "earliest"}
        self.bridge.dispatch(dict(action="plan_save", values=dict(mode="once", bind_court=True)))
        restored = Plan(self.f.plan.serialize())
        rule = self.f.execution_rule(restored, "2030-01-07")
        self.assertEqual(rule["times"], ["19:30-21:00"])
        self.assertEqual(rule["priority"], "latest")
        self.assertFalse(rule.get("rest"))
        self.assertEqual(restored.weekly_rules["0"]["times"], ["16:00-17:30"])
        self.assertEqual(restored.exceptions["2030-01-07"]["times"], ["18:00-19:00"])
        self.assertEqual(restored.account, "synthetic-owner")
        self.f.mode.set("weekly")
        weekly = self.f.read_plan()
        self.assertEqual(self.f.execution_rule(weekly, "2030-01-07")["times"], ["18:00-19:00"])

    def test_once_uses_target_day_independent_lobby_including_empty_selection(self):
        self.f.mode.set("once")
        self.f.shared_times.set(False)
        self.f.day_times["2030-01-07"] = {"times": ["12:00-13:00"], "priority": "earliest"}
        plan = self.f.read_plan()
        self.assertEqual(self.f.execution_rule(plan, "2030-01-07")["times"], ["12:00-13:00"])
        self.assertEqual(self.f.execution_rule(plan, "2030-01-07")["priority"], "earliest")
        self.f.day_times["2030-01-07"]["times"] = []
        self.assertEqual(self.f.execution_rule(plan, "2030-01-07")["times"], [])

    def test_legacy_once_containing_weekly_rules_uses_lobby(self):
        plan = Plan(dict(mode="once", weekly_rules={"0": {"times": ["16:00-17:30"]}},
                         exceptions={"2030-01-07": False}))
        self.f.shared_times.set(True)
        rule = self.f.execution_rule(plan, "2030-01-07")
        self.assertEqual(rule["times"], ["19:30-21:00"])
        self.assertFalse(rule.get("rest"))

    def test_legacy_explicit_once_date_rule_is_retained(self):
        plan = Plan(dict(mode="once", exceptions={"2030-01-07": {"times": ["18:00-19:00"], "priority": "earliest"}}))
        self.assertEqual(self.f.execution_rule(plan, "2030-01-07")["times"], ["18:00-19:00"])
        self.assertTrue(self.f.execution_rule(plan, "2030-01-07")["explicit_priority"])

    def test_other_venue_refresh_preserves_bound_weekly_and_date_rules(self):
        before = deepcopy(self.f.plan.serialize())
        self.f.app.client.court = TENNIS
        self.assertFalse(self.f.clean_plan_slots([SimpleNamespace(time="12:00-13:00", price=0)]))
        self.assertEqual(self.f.plan.serialize(), before)
        self.f.app.persist.assert_not_called()
        self.f.app.client.court = GYM
        self.assertEqual(self.f.execution_rule(self.f.plan, "2030-01-07")["times"], ["18:00-19:00"])

    def test_same_venue_and_unbound_stale_slots_still_clean(self):
        for court in (GYM, None):
            with self.subTest(court=court):
                self.f.plan = Plan(dict(mode="weekly", court=court,
                    weekly_rules={"0": {"times": ["16:00-17:30", "19:30-21:00"]}},
                    exceptions={"2030-01-07": {"times": ["18:00-19:00"]}}))
                self.assertTrue(self.f.clean_plan_slots([SimpleNamespace(time="19:30-21:00", price=0)]))
                self.assertEqual(self.f.plan.weekly_rules["0"]["times"], ["19:30-21:00"])
                self.assertEqual(self.f.plan.exceptions["2030-01-07"]["times"], [])


class NextWeeklyRegressions(unittest.TestCase):
    moment = datetime(2030, 1, 7, 8, tzinfo=BEIJING)

    def test_after_only_selected_weekday_still_finds_next_week(self):
        plan = Plan(dict(mode="weekly", weekdays=[0], entry_offset=0, open_time="07:00"))
        when, entry = plan.next(self.moment)
        self.assertEqual(when, datetime(2030, 1, 14, 7, tzinfo=BEIJING))
        self.assertEqual(entry, "2030-01-14")
        self.assertIsNone(plan.due(self.moment))

    def test_completed_and_multiple_rest_weeks_still_find_future_day(self):
        plan = Plan(dict(mode="weekly", weekdays=[0], entry_offset=0,
                         exceptions={"2030-01-14": False, "2030-01-21": False}))
        completed = {"2030-01-28T07:00:00+08:00"}
        self.assertEqual(plan.next(self.moment, completed)[1], "2030-02-04")

    def test_entry_offset_and_extra_enabled_date_keep_earliest_operation(self):
        plan = Plan(dict(mode="weekly", weekdays=[1], entry_offset=1,
                         exceptions={"2030-01-10": {"rest": False, "times": ["19:30-21:00"]}}))
        when, entry = plan.next(self.moment)
        self.assertEqual(when, datetime(2030, 1, 9, 7, tzinfo=BEIJING))
        self.assertEqual(entry, "2030-01-10")

    def test_only_explicit_exception_and_all_recurring_rest_terminate(self):
        plan = Plan(dict(mode="weekly", weekdays=[], entry_offset=0,
                         exceptions={"2030-04-01": {"rest": False, "times": ["19:30-21:00"]}}))
        self.assertEqual(plan.next(self.moment)[1], "2030-04-01")
        self.assertIsNone(plan.next(datetime(2030, 4, 1, 8, tzinfo=BEIJING)))
        plan = Plan(dict(mode="weekly", weekdays=[0], weekly_rules={"0": {"rest": True}}, entry_offset=0))
        self.assertIsNone(plan.next(self.moment))

    def test_pending_plan_keeps_runtime_authorized_for_next_week(self):
        f = DesktopFeatures.__new__(DesktopFeatures)
        f.plan = Plan(dict(mode="weekly", enabled=True, weekdays=[0], entry_offset=0))
        f.completed_plans = set()
        f.stopped = set()
        f.app = SimpleNamespace(runtime=Mock(), monitoring=False, submitting=False,
            target_dates=[], completed_dates=set(), badminton_mode=lambda: "", booking_queue=None,
            client=SimpleNamespace(account="synthetic-owner"), settings={}, storage_load=Mock(return_value={}))
        f.plan.account = "synthetic-owner"
        with patch("scheduling.now", return_value=self.moment):
            f.sync_runtime()
        args = f.app.runtime.set_active.call_args.args
        self.assertTrue(args[0])
        self.assertIn("01-14 07:00", args[1])


class OnceSubmissionRegressions(unittest.TestCase):
    setUp = captcha.CaptchaGuardIntegrationTests.setUp
    tearDown = captcha.CaptchaGuardIntegrationTests.tearDown
    pump = captcha.CaptchaGuardIntegrationTests.pump

    def test_once_submits_lobby_slot_and_existing_success_prevents_duplicate(self):
        a, client = self.app, self.client
        f = a.features
        captcha.Clock.moment = datetime(2026, 12, 18, 12, tzinfo=BEIJING)
        f.current_time.side_effect = lambda: captcha.Clock.moment
        f.validate_client = Mock()
        client.warm_hot_path = Mock()
        a.monitoring = False
        a.both_days.set(False)
        a.selection.times = {"19:30-21:00"}
        f.shared_times.set(True)
        f.plan = Plan(dict(mode="weekly", weekly_rules={"4": {"times": ["16:00-17:30"], "priority": "earliest"}},
                           exceptions={"2026-12-18": {"times": ["16:00-17:30"]}}))
        f.mode.set("once")
        f.once.set("2026-12-18T12:00")
        f.offset.set("0")
        plan = f.read_plan()
        target = a.slots[0]
        raw = SlotItem("67", target.date, "合成健身房", "fixture-other", 0, 1, 10, "available", is_lock=1)
        other = TimeSlotGroup("16:00-17:30", "16:00", "17:30", target.date, "5", "周五", [raw])
        client.api.get_intervals.return_value.time_slot_list.append(other)
        rule = f.execution_rule(plan, target.date)
        context = dict(mode="scheduled", entry=target.date,
                       deadline=captcha.Clock.moment + timedelta(minutes=15), rules=rule)
        a.start(context=context)
        self.pump(lambda: not a.busy and not a.submitting and client.api.add_order.called)
        client.api.add_order.assert_called_once()
        self.assertEqual(client.api.add_order.call_args.kwargs["interval_time"], "19:30-21:00")
        self.assertEqual(client.slot_state(target), "success")
        a.stop(manual=False)
        a.start(context=context)
        self.pump(lambda: not a.busy and not a.submitting)
        client.api.add_order.assert_called_once()


if __name__ == "__main__":
    unittest.main()
