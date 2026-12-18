"""Enabled plans keep idle preferences editable without cancelling the plan."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock
import unittest

from desktop_bridge import Bridge
import test_sports_presets


class WaitingPlanDailyLimitTests(unittest.TestCase):
    def test_enabled_plan_allows_idle_daily_limit_but_active_work_blocks_it(self):
        b = Bridge.__new__(Bridge)
        b.offline = False
        b.app = a = SimpleNamespace(client=SimpleNamespace(court={'category_id': '3'}),
            settings={}, persist=Mock(), draining=False, monitoring=False, busy=False,
            submitting=False, login_process=None)
        b.f = SimpleNamespace(plan=SimpleNamespace(enabled=True))
        b.snapshot = Mock()
        request = dict(action='daily_limit', enabled=False, category='3')
        b.dispatch(request)
        self.assertEqual(a.settings['daily_limits'], {'3': False})
        self.assertTrue(b.f.plan.enabled)
        for field in ('monitoring', 'busy', 'submitting', 'draining', 'login_process'):
            setattr(a, field, True)
            with self.subTest(field=field), self.assertRaises(ValueError):
                b.dispatch(request)
            setattr(a, field, None if field == 'login_process' else False)


class WaitingPlanSportsTests(unittest.TestCase):
    setUp = test_sports_presets.PresetTests.setUp
    tearDown = test_sports_presets.PresetTests.tearDown
    browse = test_sports_presets.PresetTests.browse

    def test_switch_and_presets_preserve_enabled_plan_and_rules(self):
        a = self.app
        plan = a.features.plan
        plan.enabled = True
        plan.once = '2099-01-01T07:00'
        plan.weekly_rules = {'0': {'times': ['18:00-19:00']}}
        before = deepcopy(plan.serialize())
        a.both_days.set(True)
        self.desk.preset('preset_save', 0)
        self.browse()
        self.desk.catalog('catalog_apply', {'area_id': '23'})
        self.assertEqual(self.b.court['category_id'], '3')
        self.assertEqual(plan.serialize(), before)
        self.desk.preset('preset_save', 1)
        self.desk.preset('preset_load', 0)
        self.assertEqual(self.b.court['category_id'], '8')
        self.assertEqual(plan.serialize(), before)
        self.api.add_order.assert_not_called()

    def test_catalog_and_presets_reject_actual_work_even_with_plan_enabled(self):
        a = self.app
        a.features.plan.enabled = True
        a.both_days.set(True)
        self.desk.preset('preset_save', 0)
        for field in ('monitoring', 'busy', 'submitting', 'draining', 'login_process'):
            setattr(a, field, True)
            with self.subTest(field=field):
                with self.assertRaises(ValueError):
                    self.desk.catalog('catalog_home', {})
                with self.assertRaises(ValueError):
                    self.desk.preset('preset_load', 0)
            setattr(a, field, None if field == 'login_process' else False)
