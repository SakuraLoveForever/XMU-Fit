"""Account changes and scheduled-submit deadlines with isolated stores and APIs."""
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
import unittest

import test_gui as fixture
import test_captcha_guard_integration as captcha
from booking import Booking
from orders import OfficialOrder
from scheduling import Plan
from policies import BEIJING


class AccountIsolationTests(unittest.TestCase):
    setUp = fixture.WindowTests.setUp
    tearDown = fixture.WindowTests.tearDown

    def login(self, uid):
        session = dict(sid='synthetic-' + uid, uid=uid)
        self.app.features.identity.validate = Mock()
        self.app.refresh = Mock()
        with patch.object(fixture.gui, 'load', side_effect=lambda key: session if key == 'session' else {}):
            self.app._finish_login(session, None)
        return self.app.client.account

    def plan(self, account):
        f = self.app.features
        f.plan = Plan(dict(enabled=True, mode='weekly', weekdays=[0], open_time='07:00',
                           entry_offset=0, weekly_rules={'0': {'times': ['19:30-21:00']}}))
        f.plan.account = account
        f.plan.authorized_at = '2030-01-01T00:00:00+08:00'
        return f.plan

    def test_different_account_cannot_keep_or_execute_previous_authorization(self):
        owner = self.login('A')
        plan = self.plan(owner)
        a, f = self.app, self.app.features
        a.settings['selection_account'] = owner
        a.storage_save = Mock()
        a.solver = Mock()
        a.work = Mock()
        self.assertNotEqual(self.login('B'), owner)
        self.assertFalse(plan.enabled)
        moment = datetime(2030, 1, 7, 7, 0, tzinfo=BEIJING)
        f.preflight_done.add(moment.isoformat())
        with patch('scheduling.now', return_value=moment), patch('desktop_features.now', return_value=moment):
            f.tick()
        self.assertFalse(a.monitoring)
        a.work.assert_not_called()
        self.assertEqual(plan.account, owner)

    def test_same_account_refresh_keeps_plan_and_authorization(self):
        owner = self.login('A')
        plan = self.plan(owner)
        authorized = plan.authorized_at
        self.login('A')
        self.assertTrue(plan.enabled)
        self.assertEqual(plan.account, owner)
        self.assertEqual(plan.authorized_at, authorized)

    def test_login_completion_waits_for_inflight_order_owner(self):
        owner = self.login('A')
        self.plan(owner)
        a, f = self.app, self.app.features
        a.submitting = True
        f.session_changed = Mock()
        a._finish_login(dict(sid='synthetic-B', uid='B'), None)
        self.assertEqual(a.client.account, owner)
        f.session_changed.assert_called_once()
        a.submitting = False

    def test_due_plan_does_not_start_during_account_authentication(self):
        owner = self.login('A')
        self.plan(owner)
        a, f = self.app, self.app.features
        a.login_process = Mock()
        a.solver = Mock()
        a.work = Mock()
        moment = datetime(2030, 1, 7, 7, 0, tzinfo=BEIJING)
        f.preflight_done.add(moment.isoformat())
        with patch('scheduling.now', return_value=moment), patch('desktop_features.now', return_value=moment):
            f.tick()
        self.assertFalse(a.monitoring)
        a.work.assert_not_called()
        a.login_process = None

    def test_direct_switch_clears_orders_qr_stats_and_rejects_old_callbacks(self):
        owner = self.login('A')
        a, f = self.app, self.app.features
        v = f.orders
        row = OfficialOrder('fake-order', 'fake-number', '2030-01-07', '19:30-21:00',
                            '周一', '翔安', '翔安健身房', '16', '14', '67', 'active', '有效',
                            qr_payload='synthetic-private-qr')
        v.account = owner
        v.records = (row,)
        v.render()
        f.stats_view.show('private A statistics')
        pending = []
        f.stats_view.run_async = lambda work, done: pending.append((work, done)) or True
        f.stats_view.refresh()
        old_data = pending[0][0]()
        old_generation = v.generation
        stats_generation = f.stats_view.generation
        self.login('B')
        self.assertFalse(v.records)
        self.assertFalse(v.visible)
        self.assertGreater(v.generation, old_generation)
        self.assertGreater(f.stats_view.generation, stats_generation)
        self.assertEqual(f.stats_view.text.get('1.0', 'end-1c'), '')
        v._updates.put((old_generation, owner, (row,)))
        if v._timer:
            v.after_cancel(v._timer)
            v._timer = None
        v._drain_updates()
        pending[0][1](old_data, None)
        self.assertFalse(v.records)
        self.assertEqual(f.stats_view.text.get('1.0', 'end-1c'), '')

    def test_logout_disables_plan_and_clears_account_display(self):
        owner = self.login('A')
        plan = self.plan(owner)
        f = self.app.features
        f.stats_view.show('private A statistics')
        f.orders.open_cached = Mock()
        with patch.object(fixture.gui, 'load', return_value={}):
            f.session_changed()
        self.assertIsNone(self.app.client)
        self.assertFalse(plan.enabled)
        self.assertEqual(f.stats_view.text.get('1.0', 'end-1c'), '')

    def test_legacy_plan_uses_saved_selection_owner_during_startup(self):
        a, f = self.app, self.app.features
        a.client = None
        f.plan = Plan(dict(enabled=True, mode='once', once='2030-01-07T07:00'))
        a.settings['selection_account'] = 'previous-account'
        self.login('B')
        self.assertFalse(f.plan.enabled)
        self.assertEqual(f.plan.account, 'previous-account')

    def test_legacy_same_account_plan_is_bound_without_disabling(self):
        a, f = self.app, self.app.features
        owner = self.login('A')
        f.plan = Plan(dict(enabled=True, mode='once', once='2030-01-07T07:00'))
        a.settings['selection_account'] = owner
        a.client = None
        self.login('A')
        self.assertTrue(f.plan.enabled)
        self.assertEqual(f.plan.account, owner)

    def test_initial_same_account_keeps_completed_plans_and_single_day(self):
        owner = self.login('A')
        a, f = self.app, self.app.features
        a.client = None
        plan = self.plan(owner)
        f.completed_plans.add('2030-01-07T07:00:00+08:00')
        a.date.set('2030-01-07')
        self.login('A')
        self.assertTrue(plan.enabled)
        self.assertEqual(f.completed_plans, {'2030-01-07T07:00:00+08:00'})
        self.assertEqual(a.date.get(), '2030-01-07')

    def test_reenabled_while_logged_out_cannot_transfer_owner(self):
        owner = self.login('A')
        plan = self.plan(owner)
        a, f = self.app, self.app.features
        f.orders.open_cached = Mock()
        with patch.object(fixture.gui, 'load', return_value={}):
            f.session_changed()
        f.preview_plan = Mock()
        f.enable_plan(plan)
        self.assertEqual(plan.account, owner)
        self.login('B')
        self.assertFalse(plan.enabled)
        self.assertEqual(plan.account, owner)

    def test_current_account_can_explicitly_reauthorize_a_saved_plan(self):
        owner = self.login('A')
        plan = self.plan(owner)
        current = self.login('B')
        self.assertFalse(plan.enabled)
        self.app.features.preview_plan = Mock()
        self.app.features.enable_plan(plan)
        self.assertTrue(plan.enabled)
        self.assertEqual(plan.account, current)
        self.assertTrue(self.app.features.plan_account_allowed())

    def test_foreign_plan_owner_also_blocks_automatic_lobby_start_after_restart(self):
        owner = self.login('A')
        a, f = self.app, self.app.features
        self.plan(owner)
        self.login('B')
        a.runtime = Mock(settings={'auto_book_on_launch': True})
        a.settings.pop('selection_account', None)
        a.storage_load = Mock(return_value={})
        a.refresh = lambda done=None: done([fixture.slot(date=datetime.now(BEIJING).date().isoformat())], None)
        a.start = Mock()
        a._initial_refresh(a.client, a.generation)
        a.start.assert_not_called()
        a.runtime = None


class ScheduledDeadlineTests(unittest.TestCase):
    setUp = captcha.CaptchaGuardIntegrationTests.setUp
    tearDown = captcha.CaptchaGuardIntegrationTests.tearDown
    pump = captcha.CaptchaGuardIntegrationTests.pump

    def attempt(self, crossing=False, start_expired=False, stop=False):
        self.app.advance = Mock()
        self.app.task_mode = 'scheduled'
        self.app.features.current_time.side_effect = lambda: captcha.Clock.moment
        self.app.run_deadline = captcha.Clock.moment + timedelta(seconds=1)
        if start_expired:
            captcha.Clock.moment += timedelta(seconds=2)
        def solve(_):
            if crossing:
                captcha.Clock.moment += timedelta(seconds=2)
            if stop:
                self.app.cancel_event.set()
            return 'AB12'
        self.app.solver.solve.side_effect = solve
        self.app.automatic(self.app.slots[0], self.app.generation)
        self.pump(lambda: not self.app.busy and not self.app.submitting)

    def test_normal_ocr_crosses_deadline_and_never_submits_or_locks(self):
        self.attempt(crossing=True)
        self.client.api.add_order.assert_not_called()
        self.assertIsNone(self.client.slot_state(self.app.slots[0]))

    def test_expired_before_verification_never_submits(self):
        self.attempt(start_expired=True)
        self.client.api.add_order.assert_not_called()
        self.assertIsNone(self.client.slot_state(self.app.slots[0]))

    def test_within_window_still_submits_once_and_protects_success(self):
        self.attempt()
        self.client.api.add_order.assert_called_once()
        self.assertEqual(self.client.slot_state(self.app.slots[0]), 'success')

    def test_manual_stop_during_verification_still_prevents_submit(self):
        self.attempt(stop=True)
        self.client.api.add_order.assert_not_called()
        self.assertIsNone(self.client.slot_state(self.app.slots[0]))


if __name__ == '__main__':
    unittest.main()
