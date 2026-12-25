"""Official H5 limits, renewed sessions and bounded fallback. All HTTP is mocked."""
from dataclasses import replace
from unittest import TestCase
from unittest.mock import Mock, patch

from booking import SafeError, AuthenticationExpired
from xdty_booking.core.models import IntervalResponse
import test_booking as booking_fixture
import test_queue_runner as queue_fixture


class BookingLimitTests(TestCase):
    setUp = booking_fixture.BookingTests.setUp

    def limits_response(self, **limits):
        raw = self.raw.to_dict()
        for key in ('is_available', 'is_locked', 'is_course_occupied', 'remaining_capacity'):
            raw.pop(key, None)
        raw['selected'] = 0
        return IntervalResponse.from_dict(dict(status=1, data=dict(
            venue_id='14', time_slot_list=[dict(date=self.group.date,
                time_range=self.group.time_range, slots=[raw])], **limits)))

    def test_h5_choice_and_minimum_people_reject_before_verify(self):
        for value in [self.limits_response(is_can_choose=0), self.limits_response(venue_appointment_min_num=2)]:
            self.b.api.get_intervals.return_value = value
            with self.assertRaises(SafeError):
                self.b.query()
        self.b.api.choose_verify.assert_not_called()
        self.b.api.add_order.assert_not_called()

    def test_personal_capacity_is_intersection_with_slot_capacity(self):
        for cap, expected in [(1, 1), (0, 0), (100, 10)]:
            self.b.api.get_intervals.return_value = self.limits_response(personal_num=cap)
            self.assertEqual(self.b.query()[0].remaining, expected)
        self.b.api.get_intervals.return_value = self.limits_response(personal_num='invalid')
        self.assertEqual(self.b.query()[0].remaining, 0)

    def test_full_wording_and_auth_have_distinct_types(self):
        from booking import CapacityFull, response_failure
        for message in ['已满', '已约满', '场地已被占用', '名额不足']:
            self.assertIsInstance(response_failure(message, '拒绝'), CapacityFull)
        self.assertIsInstance(response_failure('登录信息失效', '拒绝'), AuthenticationExpired)
        self.assertNotIsInstance(response_failure('每天最多1场', '拒绝'), CapacityFull)

    def test_account_quota_refusals_take_priority_over_full_and_retry_hints(self):
        from booking import CapacityFull, QualificationError, RetryLater, response_failure
        for message in (
            '您当日可预约次数已满', '您的预约额度已满，请稍后重试',
            '个人预约名额不足', '每人预约上限已满', '预约资格不足',
            '每个账号每天最多只能预约1个时段', '每日最多只能预约1场，场次已满',
        ):
            with self.subTest(message=message):
                error = response_failure(message, '拒绝')
                self.assertIsInstance(error, QualificationError)
                self.assertNotIsInstance(error, (CapacityFull, RetryLater))
                self.assertNotIn(message, str(error))
        self.assertIsInstance(response_failure('预约请求过于频繁，请稍后', '拒绝'), RetryLater)
        self.assertIsInstance(response_failure('请求次数过于频繁，请稍后', '拒绝'), RetryLater)
        for message in ('请求次数超过限制，请稍后再试', '访问次数达到上限，请稍后再试'):
            error = response_failure(message, '拒绝')
            self.assertIsInstance(error, RetryLater)
            self.assertNotIsInstance(error, (CapacityFull, QualificationError))
        self.assertIsInstance(response_failure('每日预约次数达到上限，请稍后再试', '拒绝'), QualificationError)
        self.assertIsInstance(response_failure('访问次数达到上限，每日预约次数已满', '拒绝'), QualificationError)
        for message in ('场次已满', '该场地已被占用', '本时段名额不足'):
            self.assertIsInstance(response_failure(message, '拒绝'), CapacityFull)

    def test_negative_status_without_message_is_auth_expiry(self):
        self.b.api.get_intervals.return_value = IntervalResponse.from_dict({'status': -1})
        with self.assertRaises(AuthenticationExpired):
            self.b.query()

    def test_qualification_phone_requirement_prevents_prepare(self):
        from booking import QualificationError
        self.b.api.get_venue_config.return_value = dict(status=1, data=dict(info=dict(verify_phone=1, phone='')))
        with self.assertRaises(QualificationError):
            self.b.warm_hot_path(qualification=True)
        with self.assertRaises(QualificationError):
            self.b.prepare(self.slot)
        self.b.api.choose_verify.assert_not_called()

    def test_behavior_captcha_warms_without_blocking_and_uses_behavior_challenge(self):
        self.b.api.get_venue_config.return_value = dict(
            status=1, data=dict(info=dict(behavior_captcha=True, behavior_captcha_type='clickWord')))
        self.b.warm_hot_path(qualification=True)
        self.assertEqual(self.b._cached_behavior_kind(), 'clickWord')
        challenge = dict(captchaType='clickWord', challengeToken='token-1',
                         secretKey='0123456789abcdef', originalImageBase64='ZmFrZQ==', wordList=['甲', '乙'])
        self.b.api.get_behavior_captcha.return_value = dict(status=1, data=challenge)
        prepared = self.b.prepare(self.slot)
        self.assertEqual(prepared, challenge)
        self.b.api.get_captcha.assert_not_called()
        self.assertEqual(self.b.api.get_behavior_captcha.call_count, 1)

    def test_temporary_qualification_closure_does_not_set_hard_cache(self):
        from booking import RetryLater
        self.b.api.get_venue_config.return_value = dict(status=1, data=dict(info=dict(isCanAppoint=0, isCanAppointMsg='尚未开放')))
        with self.assertRaises(RetryLater):
            self.b.warm_hot_path(qualification=True)
        self.assertNotIsInstance(getattr(self.b.api, '_qualification', None), tuple)


class QueueFallbackTests(TestCase):
    setUp = queue_fixture.QueueRunnerTests.setUp
    tearDown = queue_fixture.QueueRunnerTests.tearDown

    def test_full_candidate_moves_within_authorized_time_and_courts(self):
        group = self.api.get_intervals.return_value.time_slot_list[0]
        group.slots[1].price = 0
        self.api.choose_verify.side_effect = [dict(status=0, info='已约满'), dict(status=1)]
        done = Mock()
        self.runner.attempt(self.task, done, skip_validate=True)
        self.assertEqual(done.call_args.args[0], 'success')
        self.assertEqual(self.api.get_intervals.call_count, 2)
        self.assertEqual(self.api.add_order.call_count, 1)
        self.assertEqual(self.api.add_order.call_args.kwargs['area_id'], '24')

    def test_unknown_never_changes_candidate(self):
        group = self.api.get_intervals.return_value.time_slot_list[0]
        group.slots[1].price = 0
        self.api.add_order.return_value = dict(status=0, outcome_unknown=True)
        done = Mock()
        self.runner.attempt(self.task, done, skip_validate=True)
        self.assertEqual(done.call_args.args[0], 'unknown')
        self.assertEqual(self.api.get_intervals.call_count, 1)
        self.assertEqual(self.api.add_order.call_count, 1)

    def test_auth_expired_uses_single_authorized_renewal_and_order_recheck(self):
        response = self.api.get_intervals.return_value
        self.api.get_intervals.side_effect = [replace(response, status=0, info='登录已失效'), response]
        done = Mock()
        with patch.object(self.app.features, 'validate_client') as validate:
            self.runner.attempt(self.task, done, skip_validate=True)
        self.assertEqual(done.call_args.args[0], 'success')
        validate.assert_called_once()
        self.assertTrue(validate.call_args.kwargs['renew_expired'])

    def test_qualification_refusal_keeps_validated_other_projects(self):
        self.api.choose_verify.return_value = dict(status=0, info='每天最多1场')
        done, validated = Mock(), Mock()
        self.runner.attempt(self.task, done, skip_validate=True, on_validated=validated)
        self.assertEqual(done.call_args.args[0], 'failed')
        validated.assert_not_called()
        self.api.add_order.assert_not_called()

    def test_timing_logs_have_controlled_sport_and_no_lock_records(self):
        done = Mock()
        with self.assertLogs('fitness', level='INFO') as logs:
            self.runner.attempt(self.task, done, skip_validate=True)
        stages = [line for line in logs.output if '预约阶段耗时' in line]
        self.assertTrue(stages)
        for line in stages:
            self.assertIn('sport=羽毛球', line)
            self.assertNotIn('sport={', line)
            self.assertNotIn(self.b.account, line)

    def test_cross_stadium_empty_queries_only_warm_verified_scopes_once(self):
        from copy import copy
        from booking import DEFAULT_COURT
        from xdty_booking.api.endpoints import XdtyApi
        api = XdtyApi(self.b.client, uid='fixture')
        self.b.client.post = Mock()
        def response(path, **kwargs):
            data = kwargs.get('data', {})
            payload = dict(status=1, data={})
            if path.endswith('getInterval'):
                payload['data'] = dict(venue_id=str(data['venue_id']), time_slot_list=[])
            result = Mock(status_code=200)
            result.json.return_value = payload
            return result
        self.b.client.post.side_effect = response
        self.b.api = api
        for i in range(26):
            client = copy(self.b)
            client._court_rotation = {}
            client.use_court(DEFAULT_COURT if i % 2 else self.task['court'])
            client.warm_hot_path(query_only=True)
            self.assertEqual(client.query(), [])
        self.assertEqual(sum(c.args[0].endswith('getStadiumDetails') for c in self.b.client.post.call_args_list), 2)
        self.assertEqual(sum(c.args[0].endswith('getInterval') for c in self.b.client.post.call_args_list), 26)
        self.b.client.set_session_token('new-fixture')
        self.b.warm_hot_path(query_only=True)
        self.assertEqual(sum(c.args[0].endswith('getStadiumDetails') for c in self.b.client.post.call_args_list), 3)

    def test_strict_context_stops_extra_probes_after_first_rejection(self):
        from copy import copy
        from booking import DEFAULT_COURT
        from xdty_booking.api.endpoints import XdtyApi
        api = self.b.api = XdtyApi(self.b.client, uid='fixture')
        current = [None]
        def response(path, **kwargs):
            data = kwargs.get('data', {})
            if path.endswith('getStadiumDetails'):
                current[0] = data['id']
                payload = dict(status=1, data={})
            elif data['stadium_id'] != current[0]:
                payload = dict(status=0, info='参数错误')
            else:
                payload = dict(status=1, data=dict(venue_id=str(data['venue_id']), time_slot_list=[]))
            result = Mock(status_code=200)
            result.json.return_value = payload
            return result
        self.b.client.post = Mock(side_effect=response)
        for i in range(26):
            client = copy(self.b)
            client._court_rotation = {}
            client.use_court(DEFAULT_COURT if i % 2 else self.task['court'])
            client.warm_hot_path(query_only=True)
            self.assertEqual(client.query(), [])
        calls = self.b.client.post.call_args_list
        self.assertLessEqual(sum(c.args[0].endswith('getInterval') for c in calls), 27)
        self.assertEqual(sum(c.args[0].endswith('getStadiumDetails') for c in calls), 26)
