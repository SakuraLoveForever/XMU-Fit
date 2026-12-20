"""Independent-review regressions using the real runner and temporary ledger."""
from datetime import datetime, timedelta
from unittest import TestCase
from unittest.mock import Mock, patch

import requests
from booking import RetryLater, Cancelled
from policies import BEIJING
from xdty_booking.api.endpoints import XdtyApi
import test_queue_runner as fixture


class BookingReviewTests(TestCase):
    setUp = fixture.QueueRunnerTests.setUp
    tearDown = fixture.QueueRunnerTests.tearDown

    def quota_api(self, message, *, submit=False):
        """Use the real API adapter and runner with two available courts."""
        group = self.api.get_intervals.return_value.time_slot_list[0]
        group.slots[1].price = 0
        payload = dict(status=1, data=dict(venue_id='8', time_slot_list=[dict(
            date=group.date, time_range=group.time_range, week=group.week,
            week_name=group.week_name, slots=[slot.to_dict() for slot in group.slots])]))
        self.b.api = XdtyApi(self.b.client, uid='quota-fixture')
        def response(path, **kwargs):
            if path.endswith('getInterval'):
                body = payload
            elif path.endswith('chooseVerify'):
                body = dict(status=1) if submit else dict(status=0, info=message)
            elif path.endswith('addOrder'):
                body = dict(status=0, info=message)
            else:
                body = dict(status=1, data={})
            result = Mock(status_code=200)
            result.json.return_value = body
            return result
        self.b.client.post = Mock(side_effect=response)
        self.b.client.get = Mock(return_value=Mock(content=b'GIF89afake', headers={'content-type':'image/gif'}))

    def test_daily_quota_precheck_never_changes_court(self):
        message = '您当日可预约次数已满'
        self.quota_api(message)
        done = Mock()
        self.runner.attempt(self.task, done, skip_validate=True)
        paths = [c.args[0] for c in self.b.client.post.call_args_list]
        self.assertEqual(sum(p.endswith('chooseVerify') for p in paths), 1)
        self.assertEqual(sum(p.endswith('getInterval') for p in paths), 1)
        self.assertEqual(sum(p.endswith('addOrder') for p in paths), 0)
        self.assertEqual(done.call_args.args[0], 'failed')
        self.assertNotIn(message, done.call_args.args[1])

    def test_daily_quota_after_submit_never_resubmits(self):
        message = '每个账号每天最多只能预约1个时段，预约名额已满'
        self.quota_api(message, submit=True)
        done = Mock()
        self.runner.attempt(self.task, done, skip_validate=True)
        paths = [c.args[0] for c in self.b.client.post.call_args_list]
        self.assertEqual(sum(p.endswith('chooseVerify') for p in paths), 1)
        self.assertEqual(sum(p.endswith('getInterval') for p in paths), 1)
        self.assertEqual(sum(p.endswith('addOrder') for p in paths), 1)
        self.assertEqual(done.call_args.args[0], 'failed')
        self.assertNotIn(message, done.call_args.args[1])

    def test_expiring_offset_cannot_extend_submission_deadline(self):
        local = [datetime(2098, 12, 31, 7, 3, 59, tzinfo=BEIJING)]
        mono = [119.0]
        self.b.client.server_offset_seconds = 60
        self.b.client._offset_at = 0
        self.task['deadline'] = '2098-12-31T07:05:00'
        def solve(image):
            mono[0] += 2
            local[0] += timedelta(seconds=2)
            self.assertEqual(self.b.client.booking_offset(), 0)
            return 'ABCD'
        self.app.solver.solve.side_effect = solve
        done = Mock()
        with patch('time.monotonic', side_effect=lambda: mono[0]), patch('queue_runner.now', side_effect=lambda: local[0]):
            self.runner.attempt(self.task, done, skip_validate=True)
        self.assertEqual(done.call_args.args[0], 'retry')
        self.api.add_order.assert_not_called()

    def test_explicit_monotonic_budget_remains_stricter(self):
        self.task['_deadline_monotonic'] = 101
        self.task['deadline'] = '2099-01-01T23:00:00'
        mono = [100.0]
        self.app.solver.solve.side_effect = lambda image: mono.__setitem__(0, 102) or 'ABCD'
        done = Mock()
        with patch('time.monotonic', side_effect=lambda: mono[0]):
            self.runner.attempt(self.task, done, skip_validate=True)
        self.assertEqual(done.call_args.args[0], 'retry')
        self.api.add_order.assert_not_called()

    def test_precheck_auth_expiry_recovers_once_with_fresh_selection(self):
        self.api.choose_verify.side_effect = [dict(status=-1), dict(status=1)]
        done = Mock()
        with patch.object(self.app.features, 'validate_client') as validate:
            self.runner.attempt(self.task, done, skip_validate=True)
        validate.assert_called_once()
        self.assertTrue(validate.call_args.kwargs['renew_expired'])
        self.assertEqual(self.api.get_intervals.call_count, 2)
        self.assertEqual(self.api.choose_verify.call_count, 2)
        self.assertEqual(self.api.add_order.call_count, 1)
        self.assertEqual(done.call_args.args[0], 'success')

    def test_repeated_precheck_expiry_never_renews_twice(self):
        self.api.choose_verify.return_value = dict(status=-1)
        done = Mock()
        with patch.object(self.app.features, 'validate_client') as validate:
            self.runner.attempt(self.task, done, skip_validate=True)
        validate.assert_called_once()
        self.assertEqual(done.call_args.args[0], 'failed')
        self.api.add_order.assert_not_called()

    def test_order_auth_refusal_never_reenters_auth_recovery(self):
        self.api.add_order.return_value = dict(status=-1, info='登录失效')
        done = Mock()
        with patch.object(self.app.features, 'validate_client') as validate:
            self.runner.attempt(self.task, done, skip_validate=True)
        validate.assert_not_called()
        self.api.add_order.assert_called_once()
        self.assertEqual(done.call_args.args[0], 'failed')

    def test_stopped_auth_recovery_preserves_cancellation(self):
        self.api.choose_verify.return_value = dict(status=-1)
        done = Mock()
        with patch.object(self.app.features, 'validate_client', side_effect=Cancelled('已停止')):
            self.runner.attempt(self.task, done, skip_validate=True)
        self.assertEqual(done.call_args.args[0], 'retry')
        self.api.add_order.assert_not_called()

    def test_context_repair_timeout_is_retry_and_retains_preflight(self):
        api = self.b.api = XdtyApi(self.b.client, uid='fixture')
        api._warmed_stadium = 16
        api._warmed_generation = self.b.client.session_generation
        api._known_contexts = {(9, self.b.client.session_generation)}
        response = Mock(status_code=200)
        response.json.return_value = dict(status=0, info='参数错误')
        self.b.client.post = Mock(side_effect=[response, requests.ReadTimeout('private-detail')])
        done, validated = Mock(), Mock()
        with self.assertLogs('fitness', level='INFO') as logs:
            self.runner.attempt(self.task, done, skip_validate=True, on_validated=validated)
        self.assertEqual(done.call_args.args[0], 'retry')
        validated.assert_not_called()
        self.assertIsNone(api._warmed_stadium)
        self.assertNotIn('private-detail', '\n'.join(logs.output))
        self.assertEqual(self.b.client.post.call_count, 2)

    def test_failed_activation_never_reaches_precheck(self):
        self.b.use_court(self.task['court'])
        api = self.b.api = XdtyApi(self.b.client, uid='fixture')
        response = Mock(status_code=200)
        response.json.return_value = dict(status=0, info='拒绝')
        self.b.client.post = Mock(return_value=response)
        with self.assertRaises(RetryLater):
            self.b.prepare(self.app.slots[0])
        self.assertEqual(self.b.client.post.call_count, 1)
        self.assertTrue(self.b.client.post.call_args.args[0].endswith('getStadiumDetails'))
