"""Exercise the controller without Tk, a scheduler loop, or any network calls."""
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock, patch

from desktop_bridge import Bridge
from desktop_features import DesktopFeatures
from scheduling import Plan


class Var:
    def __init__(self, value):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class WeeklyBridgeTests(unittest.TestCase):
    def setUp(self):
        self.bridge = bridge = Bridge.__new__(Bridge)
        bridge.offline = True
        bridge.snapshot = Mock()
        bridge.app = SimpleNamespace(monitoring=False, busy=False, submitting=False,
                                     login_process=None, persist=Mock(), badminton_mode=lambda: "",
                                     selection=SimpleNamespace(times={"08:00-09:00"}, priority="latest"))
        self.f = bridge.f = f = DesktopFeatures.__new__(DesktopFeatures)
        f.app = bridge.app
        f.app.selected_priority = lambda: "latest"
        f.shared_times = Var(False)
        f.day_times = {}
        f.plan = Plan({"exceptions": {"2030-01-07": {"times": ["12:00-13:00"], "priority": "latest"}}})
        f.preview = Mock()
        f.plan_status = Var("")
        f.sync_runtime = Mock()
        for name, value in dict(mode="weekly", once="2030-01-01T07:00", weekdays="1",
                                open_time="07:00", offset="1", preflight="5", exceptions="").items():
            setattr(f, name, Var(value))
        self.rule = dict(times=["18:00-19:30"], priority="earliest")

    def dispatch(self, action, **values):
        self.bridge.dispatch(dict(action=action, values=values))

    def test_remove_override_and_keep_calendar_rest(self):
        day = "2030-01-07"
        self.f.plan.weekly_rules["0"] = self.rule
        self.dispatch("day_rule_delete", rule_day=day)
        self.assertEqual(self.f.plan.rules_for(day), self.rule)
        self.f.app.persist.assert_called_once()
        self.f.plan = Plan({"exceptions": {day: {"rest": True}}})
        with self.assertRaises(ValueError):
            self.dispatch("day_rule_delete", rule_day=day)
        self.assertIs(self.f.plan.exceptions[day], False)

    def test_one_priority_for_all_weekdays_and_date_overrides(self):
        rules = {"0": {"times": ["09:00-10:00"]}, "1": {"times": ["18:00-19:00"]}}
        self.dispatch("plan_save", weekdays="1,2", weekly_priority="earliest", weekly_rules=rules)
        restored = Plan(self.f.plan.serialize())
        for day, time in [("2030-01-07", "12:00-13:00"), ("2030-01-08", "18:00-19:00"),
                          ("2030-01-14", "09:00-10:00")]:
            rule = restored.rules_for(day)
            self.assertEqual(rule["priority"], "earliest")
            self.assertEqual(rule["times"], [time])
        with self.assertRaisesRegex(ValueError, "全周"):
            self.dispatch("plan_save", weekdays="1,2", weekly_priority="bad", weekly_rules=rules)
        self.assertEqual(self.f.plan.weekly_priority, "earliest")

    def test_preview_is_not_a_save_and_date_rules_win(self):
        old = self.f.plan
        with patch.object(Plan, "occurrences", return_value=[
                (datetime(2030, 1, 6, 7), "2030-01-07"), (datetime(2030, 1, 13, 7), "2030-01-14")]):
            self.dispatch("plan_preview", weekly_rules={"0": self.rule})
        preview = self.f.preview.insert.call_args.args[1]
        self.assertIn("12:00-13:00", preview)
        self.assertIn("18:00-19:30", preview)
        self.assertIn("earliest", preview)
        self.assertNotIn("08:00-09:00", preview)
        self.assertIs(self.f.plan, old)
        self.assertEqual(old.weekly_rules, {})
        self.f.app.persist.assert_not_called()

    def test_switch_is_explicit_and_persists_across_saves(self):
        rules = {"0": self.rule}
        self.assertFalse(self.f.plan.enabled)
        self.dispatch("plan_save", weekly_rules=rules)
        self.assertFalse(Plan(self.f.plan.serialize()).enabled)
        self.dispatch("plan_enable", weekly_rules=rules)
        self.assertTrue(self.f.plan.enabled)
        self.assertIsNotNone(self.f.plan.authorized_at)
        self.dispatch("plan_save", weekly_rules=rules)
        self.assertTrue(Plan(self.f.plan.serialize()).enabled)
        self.dispatch("plan_disable")
        restored = Plan(self.f.plan.serialize())
        self.assertFalse(restored.enabled)
        self.assertIsNone(restored.authorized_at)
        self.assertEqual(restored.weekly_rules, rules)
        self.f.app.storage_load = Mock(return_value={"mode":"scheduled"})
        self.f.restore(automatic=True)
        self.assertEqual(self.f.plan_status.get(), "计划已关闭")

    def test_save_and_legacy_request_keep_date_rules(self):
        self.dispatch("plan_save", weekdays="7", weekly_rules={"6": self.rule})
        self.assertFalse(self.f.plan.enabled)
        self.assertEqual(self.f.plan.weekly_rules, {"6": self.rule})
        self.f.app.persist.assert_called_once()
        self.dispatch("plan_save", window="15")
        self.assertEqual(self.f.plan.weekly_rules, {"6": self.rule})
        self.assertEqual(self.f.plan.exceptions["2030-01-07"]["times"], ["12:00-13:00"])

    def test_forced_date_requires_times_and_rest_false_cannot_enable_an_extra_weekday(self):
        rules = {"0": self.rule, "1": dict(self.rule, rest=False)}
        with self.assertRaisesRegex(ValueError, "2030-01-08"):
            self.dispatch("plan_save", weekly_rules=rules, exceptions="2030-01-08=1")
        self.dispatch("plan_save", weekly_rules=rules, exceptions="2030-01-08=0")
        self.assertEqual(self.f.plan.weekly_rules, {"0": self.rule})

    def test_court_mode_supports_empty_times(self):
        self.f.app.badminton_mode = lambda: "court"
        self.dispatch("plan_save", weekly_rules={"0": dict(self.rule, times=[])})
        self.assertEqual(self.f.plan.weekly_rules["0"]["times"], [])

    def test_stale_plan_slots_are_cleaned_silently(self):
        self.f.plan = Plan({
            "weekly_rules": {"0": {"times": ["17:00-18:00", "19:30-21:00"]}},
            "exceptions": {"2030-01-07": {"times": ["18:00-19:00"], "priority": "latest"}},
        })
        slots = [SimpleNamespace(time="19:30-21:00", price=0),
                 SimpleNamespace(time="18:00-19:00", price=5)]
        self.assertTrue(self.f.clean_plan_slots(slots))
        self.assertEqual(self.f.plan.weekly_rules["0"]["times"], ["19:30-21:00"])
        self.assertEqual(self.f.plan.exceptions["2030-01-07"]["times"], [])
        self.f.app.persist.assert_called_once()
        self.assertFalse(self.f.clean_plan_slots(slots))
        self.f.app.persist.assert_called_once()
        self.assertEqual(self.f.plan_status.get(), "")

    def test_invalid_rules_are_atomic(self):
        for action in ("plan_save", "plan_preview"):
            for rules in (None, [], {}, {"6": self.rule}, {"0": self.rule, "7": self.rule},
                          {"0": dict(self.rule, priority="bad")}, {"0": dict(self.rule, times=[])},
                          {"0": dict(self.rule, times=["20:00-19:30"])},
                          {"0": dict(self.rule, times=["25:00-26:00"])},
                          {"0": dict(self.rule, times="18:00-19:30")}):
                with self.subTest(action=action, rules=rules), self.assertRaises(ValueError):
                    self.dispatch(action, open_time="09:00", weekly_rules=rules)
                self.assertEqual(self.f.open_time.get(), "07:00")
                self.assertEqual(self.f.plan.weekly_rules, {})
        self.f.app.persist.assert_not_called()
        self.f.preview.insert.assert_not_called()

    def test_plan_binds_court_and_rejects_foreign_venue_slots(self):
        gym = dict(category_id="8", stadium_id="16", venue_id="14", area_id="67",
                   stadium_name="翔安校区健身房", project_name="健身房", name="爱秋体育馆健身房")
        tennis = dict(category_id="9", stadium_id="25", venue_id="33", area_id="205",
                      stadium_name="翔安校区一期网球场", project_name="网球", name="5号场")
        self.bridge.app.client = SimpleNamespace(court=gym)
        self.bridge.app.slots = [SimpleNamespace(time="18:00-19:30", price=0),
                                 SimpleNamespace(time="19:30-21:00", price=0)]
        # Pre-existing exception 12:00-13:00 from setUp is also rejected for gym.
        with self.assertRaisesRegex(ValueError, "12:00-13:00"):
            self.dispatch("plan_save", weekdays="1", weekly_priority="latest", weekly_rules={"0": {"times": ["18:00-19:30"]}})
        self.f.plan.exceptions.clear()
        self.dispatch("plan_save", weekdays="1", weekly_priority="latest", weekly_rules={"0": {"times": ["18:00-19:30"]}})
        self.assertEqual(self.f.plan.court["stadium_id"], "16")
        self.assertEqual(self.f.plan.court["area_id"], "67")

        # Switching to tennis with 1-hour slots rejects stale 1.5-hour gym rules.
        self.bridge.app.client.court = tennis
        self.bridge.app.slots = [SimpleNamespace(time="18:00-19:00", price=0),
                                 SimpleNamespace(time="19:00-20:00", price=0),
                                 SimpleNamespace(time="20:00-21:00", price=0)]
        with self.assertRaisesRegex(ValueError, "18:00-19:30"):
            self.dispatch("plan_enable", weekdays="1", weekly_priority="latest", weekly_rules={"0": {"times": ["18:00-19:30"]}})
        self.assertFalse(self.f.plan.enabled)
        self.assertEqual(self.f.plan.court["stadium_id"], "16")

        # Re-enabling without new rules on a mismatched court is also blocked.
        with self.assertRaisesRegex(ValueError, "不一致"):
            self.dispatch("plan_enable")
        self.assertFalse(self.f.plan.enabled)

        # Day rules also reject slots that do not belong to the active venue.
        for name, value in dict(rule_day="2030-01-07", rule_times="", rule_priority="latest", rule_rest=False).items():
            setattr(self.f, name, Var(value))
        with self.assertRaisesRegex(ValueError, "19:30-21:00"):
            self.dispatch("day_rule", rule_day="2030-01-08", rule_times="19:30-21:00",
                          rule_priority="latest", rule_rest=False)

        # Valid tennis slots save and rebind the plan to tennis.
        self.f.plan.exceptions.clear()
        self.dispatch("plan_enable", weekdays="1", weekly_priority="latest", weekly_rules={"0": {"times": ["19:00-20:00"]}})
        self.assertTrue(self.f.plan.enabled)
        self.assertEqual(self.f.plan.court["stadium_id"], "25")
        self.assertEqual(self.f.plan.court["area_id"], "205")

        # Once mode supports explicitly rebinding to the current court on save.
        self.bridge.app.client.court = gym
        self.dispatch("plan_save", mode="once", once="2099-01-01T07:00", bind_court=True)
        self.assertEqual(self.f.plan.court["stadium_id"], "16")
