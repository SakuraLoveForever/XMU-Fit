"""Real queue worker, Booking guards and SQLite; no school traffic."""
from dataclasses import replace
from datetime import timedelta
import threading
import unittest
from unittest.mock import Mock, patch

from orders import OrderSnapshot
from policies import now
from queue_runner import QueueRunner
import test_sports_desk as fixture


class QueueRunnerTests(unittest.TestCase):
    tearDown = fixture.SportsDeskTests.tearDown

    def setUp(self):
        fixture.SportsDeskTests.setUp(self)
        self.runner = QueueRunner(self.app)
        self.app.features.notify_success = Mock()
        self.app.solver.solve.return_value = "ABCD"
        self.task = dict(id="first", date=self.day, times=[self.tm], priority="latest",
                         court=dict(self.b.court, stadium_id="9", venue_id="8", category_id="3",
                                    area_id="23", user_range="[23,24]", badminton_mode="time",
                                    project_name="羽毛球", stadium_name="思明风雨球馆"))
        self.api.choose_verify.return_value = {"status": 1}
        self.api.get_captcha.return_value = b"GIF89afake"
        self.api.add_order.return_value = {"status": 1, "data": {"order_id": "123"}}
        self.identity = self.enterContext(patch("identity.IdentityManager.validate", return_value=Mock(state="valid")))
        self.orders = self.enterContext(patch("orders.fetch_orders", return_value=OrderSnapshot((), True, 1)))

    def attempt(self, expected):
        done = Mock()
        self.runner.attempt(self.task, done)
        self.assertFalse(self.runner.busy)
        done.assert_called_once()
        status, message = done.call_args.args
        self.assertEqual(status, expected, message)
        return message

    def adjacent_fixture(self, *, target_free=False):
        original = self.api.get_intervals.return_value.time_slot_list[0]
        groups = []
        for i, tm in enumerate(('15:00-16:00', '16:00-17:00', '17:00-18:00', self.tm, '19:00-20:00', '20:00-21:00')):
            free = tm != self.tm or target_free
            # Adjacent availability is exclusively on court 24.
            rows = [replace(original.slots[0], interval_id=str(100 + i), status='full', selected=1),
                    replace(original.slots[1], interval_id=str(100 + i), price=0,
                            status='available' if free else 'full', selected=0 if free else 1)]
            groups.append(replace(original, time_range=tm, slots=rows))
        self.api.get_intervals.return_value.time_slot_list = groups
        self.task['adjacent_times'] = True
        return groups

    def candidate_context_fixture(self):
        from xdty_booking.api.endpoints import XdtyApi
        # Keep the real Booking prepare/submit, queue and SQLite guards. Only the
        # network adapter is synthetic, including the activation helper itself.
        self.api.__class__ = XdtyApi
        self.api.client = self.b.client
        self.api.can_query_without_warm.return_value = True
        self.api.prepare_candidate_context.side_effect = lambda stadium, check: XdtyApi.prepare_candidate_context(self.api, stadium, check)

    def test_selected_activation_retry_completes_before_queue_yields(self):
        from requests import ReadTimeout
        self.candidate_context_fixture()
        self.api.warm_context.side_effect = ReadTimeout('fixture')
        self.attempt('success')
        self.api.get_stadium_details.assert_called_once_with(9, timeout=(3, 8))
        self.api.get_intervals.assert_called_once()
        self.api.choose_verify.assert_called_once()
        self.api.add_order.assert_called_once()

    def test_selected_activation_second_timeout_yields_without_submission(self):
        from requests import ReadTimeout
        self.candidate_context_fixture()
        self.api.warm_context.side_effect = ReadTimeout('fixture')
        self.api.get_stadium_details.side_effect = ReadTimeout('fixture')
        self.attempt('retry')
        self.api.warm_context.assert_called_once()
        self.api.get_stadium_details.assert_called_once()
        self.api.choose_verify.assert_not_called()
        self.api.add_order.assert_not_called()

    def test_stop_between_selected_activation_attempts_does_not_submit(self):
        from requests import ReadTimeout
        self.candidate_context_fixture()
        def timeout(stadium):
            self.runner.stop()
            raise ReadTimeout('fixture')
        self.api.warm_context.side_effect = timeout
        self.attempt('retry')
        self.api.get_stadium_details.assert_not_called()
        self.api.choose_verify.assert_not_called()
        self.api.add_order.assert_not_called()

    def test_selected_activation_retry_preserves_unknown_submission_guard(self):
        from requests import ReadTimeout
        self.candidate_context_fixture()
        self.api.warm_context.side_effect = ReadTimeout('fixture')
        self.api.add_order.return_value = {'status': 0, 'outcome_unknown': True}
        self.attempt('unknown')
        self.api.add_order.assert_called_once()
        self.api.choose_verify.assert_called_once()
        self.assertEqual(self.api.prepare_candidate_context.call_count, 1)

    def test_expiry_between_selected_activation_attempts_does_not_submit(self):
        from requests import ReadTimeout
        import time
        self.candidate_context_fixture()
        self.task['_deadline_monotonic'] = time.monotonic() + 60
        original = time.monotonic
        def timeout(stadium):
            self.enterContext(patch('queue_runner.time.monotonic', side_effect=lambda: original() + 120))
            raise ReadTimeout('fixture')
        self.api.warm_context.side_effect = timeout
        self.attempt('retry')
        self.api.get_stadium_details.assert_not_called()
        self.api.add_order.assert_not_called()

    def test_adjacent_disabled_default_never_selects_neighbor(self):
        self.adjacent_fixture()
        del self.task['adjacent_times']
        self.attempt('retry')
        self.api.add_order.assert_not_called()

    def test_adjacent_prefers_exact_target_over_later_neighbors(self):
        self.adjacent_fixture(target_free=True)
        self.attempt('success')
        self.assertEqual(self.api.add_order.call_args.kwargs['interval_time'], self.tm)

    def test_adjacent_selects_one_position_any_court(self):
        self.adjacent_fixture()
        self.task['priority'] = 'earliest'
        self.attempt('success')
        self.assertEqual(self.api.add_order.call_args.kwargs['interval_time'], '17:00-18:00')
        self.assertEqual(self.api.add_order.call_args.kwargs['area_id'], '24')

    def test_adjacent_does_not_skip_full_neighbors_or_guess_absent_target(self):
        groups = self.adjacent_fixture()
        for index in (2, 4):
            groups[index].slots = [replace(s, status='full', selected=1) for s in groups[index].slots]
        self.attempt('retry')
        groups.pop(3)
        self.attempt('retry')
        self.api.add_order.assert_not_called()

    def test_adjacent_explicit_rejection_tries_other_neighbor(self):
        self.adjacent_fixture()
        self.api.add_order.side_effect = [{'status':0, 'info':'已满'}, {'status':1}]
        self.attempt('success')
        self.assertEqual([c.kwargs['interval_time'] for c in self.api.add_order.call_args_list],
                         ['19:00-20:00', '17:00-18:00'])

    def test_capacity_refresh_counts_queries_and_logs_changed_courts(self):
        from copy import deepcopy
        self.adjacent_fixture()
        initial = self.api.get_intervals.return_value
        refreshed = deepcopy(initial)
        for group in refreshed.time_slot_list:
            group.slots = [replace(row, selected=1, status='full') for row in group.slots]
        self.api.get_intervals.side_effect = [initial, refreshed]
        self.api.add_order.return_value = {'status': 0, 'info': '已满'}
        with self.assertLogs('fitness', level='INFO') as logs:
            message = self.attempt('retry')
        self.assertIn('提交预约失败', message)
        self.assertIn('已满', message)
        self.assertEqual(self.api.get_intervals.call_count, 2)
        self.api.add_order.assert_called_once()
        summary = next(line for line in logs.output if '队列失败汇总' in line)
        self.assertIn('queries=2', summary)
        self.assertIn('submit:1', summary)
        changes = [line for line in logs.output if '队列场次详情 kind=changed' in line]
        self.assertTrue(any('time=19:00-20:00' in line and '24:0:已满' in line for line in changes))

    def test_refreshed_second_submission_rejection_counts_both_queries(self):
        self.adjacent_fixture()
        self.api.add_order.return_value = {'status': 0, 'info': '已满'}
        with self.assertLogs('fitness', level='INFO') as logs:
            message = self.attempt('retry')
        self.assertIn('提交预约失败', message)
        self.assertEqual(self.api.get_intervals.call_count, 2)
        self.assertEqual(self.api.add_order.call_count, 2)
        self.assertTrue(any('队列失败汇总' in line and 'queries=2' in line for line in logs.output))

    def test_refresh_timeout_preserves_prior_rejection_with_network_cause(self):
        self.adjacent_fixture()
        initial = self.api.get_intervals.return_value
        self.api.get_intervals.side_effect = [initial, TimeoutError('offline')]
        self.api.add_order.return_value = {'status': 0, 'info': '已满'}
        with self.assertLogs('fitness', level='INFO') as logs:
            message = self.attempt('retry')
        self.assertTrue(message.startswith('场次查询网络异常'), message)
        self.assertIn('此前提交预约失败', message)
        self.assertTrue(any('outcomes=network:1' in line and 'queries=1' in line for line in logs.output))
        self.api.add_order.assert_called_once()

    def test_optional_details_failure_does_not_interrupt_booking(self):
        with patch('queue_runner.query_details', side_effect=RuntimeError('diagnostic fixture')):
            self.attempt('success')
        self.api.add_order.assert_called_once()

    def test_details_handler_failure_does_not_interrupt_booking(self):
        from diagnostics import logger
        original = logger.info
        def logging_failure(message, *args, **kwargs):
            if message.startswith('队列场次详情'):
                raise RuntimeError('diagnostic handler fixture')
            return original(message, *args, **kwargs)
        with patch('queue_runner.logger.info', side_effect=logging_failure):
            self.attempt('success')
        self.api.add_order.assert_called_once()

    def test_adjacent_unknown_order_does_not_try_another_neighbor(self):
        self.adjacent_fixture()
        self.api.add_order.return_value = {'outcome_unknown':True, 'status':0}
        self.attempt('unknown')
        self.api.add_order.assert_called_once()

    def test_adjacent_precheck_timeout_returns_retry_without_submission(self):
        self.adjacent_fixture()
        self.api.choose_verify.side_effect = TimeoutError('offline timeout')
        self.attempt('retry')
        self.api.add_order.assert_not_called()
        self.assertEqual(self.api.get_intervals.call_count, 1)

    def test_adjacent_existing_target_does_not_add_nearby_booking(self):
        self.adjacent_fixture()
        with patch('booking.Booking.locked_times', return_value={self.tm:'success'}):
            self.attempt('success')
        self.api.add_order.assert_not_called()
        # Even with an unbooked second target, an existing target suppresses nearby fallback.
        self.task['times'].append('12:00-13:00')
        with patch('booking.Booking.locked_times', return_value={self.tm:'success'}):
            self.attempt('retry')
        self.api.add_order.assert_not_called()

    def test_adjacent_respects_policy_and_paid_court(self):
        groups = self.adjacent_fixture()
        # The later neighbor is paid. Policy disallows the earlier neighbor.
        groups[4].slots = [replace(s, price=10) for s in groups[4].slots]
        self.app.features.policy.activated['17:00-18:00'] = '2099-01-02T00:00:00+08:00'
        self.attempt('retry')
        self.api.add_order.assert_not_called()

    def test_adjacent_timetable_boundaries_dates_and_duplicates(self):
        from queue_runner import adjacent_times
        from types import SimpleNamespace
        rows = [SimpleNamespace(date=self.day, time=t) for t in ('17:00-18:00', self.tm, self.tm, '19:00-20:00')]
        rows.append(SimpleNamespace(date='2099-01-02', time='18:30-19:30'))
        self.assertEqual(adjacent_times(rows, self.day, {self.tm}), {'17:00-18:00', '19:00-20:00'})
        self.assertEqual(adjacent_times(rows, self.day, {'17:00-18:00'}), {self.tm})
        self.assertEqual(adjacent_times(rows, self.day, {'19:00-20:00'}), {self.tm})
        self.assertEqual(adjacent_times(rows, self.day, {'00:00-01:00'}), set())

    def test_retry_keeps_first_query_visible_even_in_short_log_tail(self):
        from log_rows import parse_logs
        from booking import RetryLater
        planned = now().replace(hour=6, minute=59, second=0, microsecond=0)
        self.task['_planned_start'] = planned.isoformat()
        with patch.object(self.b.client, 'booking_offset', return_value=0), \
             patch('queue_runner.now') as clock, \
             patch('booking.Booking.query', side_effect=RetryLater('场次查询网络异常')), \
             patch('queue_runner.logger.info') as log:
            for seconds, task_id in ((.037, 'first'), (254, 'first'), (255, 'other')):
                clock.return_value = planned + timedelta(seconds=seconds)
                self.task['id'] = task_id
                self.attempt('retry')
        rows = [parse_logs('2026-12-21 07:03:10.755 INFO ' + (fmt % tuple(args)))[0]
                for fmt, *args in (call.args for call in log.call_args_list)
                if 'phase=query_' in fmt]
        first, retry, other = rows
        self.assertIn('首次查询', first['message'])
        self.assertEqual(first['duration'], '37.0 ms')
        self.assertIn('重试', retry['message'])
        self.assertIn('06:59:00.037', retry['message'])
        self.assertNotEqual(retry['duration'], '254 s')
        self.assertIn('首次查询', other['message'])
        self.api.add_order.assert_not_called()

    def test_queue_registers_only_confirmed_test_order_for_task_court(self):
        self.app.set_test_mode(True, 6)
        self.api.my_subscribe.return_value = dict(status=1, data=[])
        self.attempt("success")
        state = self.app.test_cancellations.snapshot(self.b.account)
        self.assertEqual(state["pending"], 1)
        entry, = self.app.test_cancellations._rows(self.b.account)
        self.assertEqual((entry["stadium_id"],entry["venue_id"],entry["order_id"],entry["minutes"]), ("9","8","123",6))
        self.assertEqual(entry["old_ids"], [])

    def test_selection_logs_available_times_outside_target_without_submitting(self):
        self.task['times'] = ['12:00-13:00']
        with self.assertLogs('fitness', level='INFO') as logs:
            self.attempt('retry')
        detail = next(line for line in logs.output if '队列任务场次筛选' in line)
        self.assertIn('targets=12:00-13:00', detail)
        self.assertIn('available_times=' + self.tm, detail)
        self.assertIn('selected=未选中符合条件的场次', detail)
        self.api.add_order.assert_not_called()

    def complete_evening_table(self):
        from xdty_booking.core.models import DateItem
        group = self.api.get_intervals.return_value.time_slot_list[0]
        groups = [replace(group, time_range=f'{hour:02d}:00-{hour + 1:02d}:00',
                          slots=[replace(row, interval_id=str(hour), price=0)
                                 for row in group.slots]) for hour in range(16, 21)]
        response = self.api.get_intervals.return_value
        response.time_slot_list = groups
        response.date_list = [DateItem(self.day.replace('-', ''), self.day, '4', '周四')]
        return groups

    def test_ninety_minute_targets_fail_clearly_inside_complete_hourly_table(self):
        self.complete_evening_table()
        self.task['times'] = ['16:30-18:00', '18:00-19:30', '19:30-21:00']
        with self.assertLogs('fitness', level='INFO') as logs:
            message = self.attempt('failed')
        self.assertIn('目标时段不存在', message)
        self.assertIn('16:30-18:00', message)
        validation = next(line for line in logs.output if '队列时段校验' in line)
        self.assertIn('complete=True', validation)
        self.api.choose_verify.assert_not_called()
        self.api.add_order.assert_not_called()

    def test_missing_evening_not_conclusive_from_only_early_or_partial_rows(self):
        for partial in ('early', 'missing-court', 'unlisted-day', 'closed'):
            with self.subTest(partial=partial):
                groups = self.complete_evening_table()
                if partial == 'early':
                    groups[:] = groups[:1]
                elif partial == 'missing-court':
                    groups[-1].slots = groups[-1].slots[:1]
                elif partial == 'unlisted-day':
                    self.api.get_intervals.return_value.date_list = []
                else:
                    for group in groups:
                        group.slots = [replace(row, status='unopened') for row in group.slots]
                self.task['times'] = ['19:30-21:00']
                self.assertIn('不完整或尚未开放', self.attempt('retry'))
        self.api.add_order.assert_not_called()

    def test_date_list_accepts_canonical_day_in_date_int_field(self):
        from xdty_booking.core.models import DateItem
        self.complete_evening_table()
        self.api.get_intervals.return_value.date_list = [DateItem(self.day, '01-01', '4', '周四')]
        self.task['times'] = ['19:30-21:00']
        self.assertIn('目标时段不存在', self.attempt('failed'))

    def test_partial_missing_target_warns_and_keeps_valid_booking(self):
        self.complete_evening_table()
        self.task['times'] = ['19:30-21:00', '20:00-21:00']
        with self.assertLogs('fitness', level='INFO') as logs:
            self.attempt('success')
        self.assertTrue(any('missing=19:30-21:00' in line for line in logs.output))
        self.assertEqual(self.api.add_order.call_args.kwargs['interval_time'], '20:00-21:00')

    def test_details_first_then_changes_include_all_courts_without_lock_text(self):
        groups = self.complete_evening_table()
        self.task['times'] = ['19:30-21:00']
        # Keep evidence inconclusive so all three attempts remain valid retries.
        self.api.get_intervals.return_value.date_list = []
        groups[0].slots[1].lock_reason = 'student private free text'
        with self.assertLogs('fitness', level='INFO') as first:
            self.attempt('retry')
        details = [line for line in first.output if '队列场次详情' in line]
        self.assertEqual(len(details), 5)
        self.assertIn('23:1:可约', details[0])
        self.assertIn('24:0:学校锁定', details[0])
        self.assertNotIn('student private free text', '\n'.join(first.output))
        with self.assertLogs('fitness', level='INFO') as unchanged:
            self.attempt('retry')
        self.assertFalse(any('队列场次详情' in line for line in unchanged.output))
        groups[0].slots[0].selected = 1
        with self.assertLogs('fitness', level='INFO') as changed:
            self.attempt('retry')
        changed_rows = [line for line in changed.output if '队列场次详情' in line]
        self.assertEqual(len(changed_rows), 1)
        self.assertIn('kind=changed', changed_rows[0])
        self.assertIn('23:0:已满', changed_rows[0])

    def test_deadline_cancellation_preserves_real_last_failure(self):
        self.api.get_intervals.side_effect = TimeoutError('offline')
        self.attempt('retry')
        self.api.get_intervals.side_effect = None
        self.task['_deadline_monotonic'] = 0
        self.assertIn('场次查询网络异常', self.attempt('retry'))
        self.api.add_order.assert_not_called()

    def test_known_submission_rejection_and_unknown_keep_distinct_outcomes(self):
        self.api.add_order.return_value = {'status': 0, 'info': '其他拒绝'}
        self.assertIn('提交预约失败', self.attempt('failed'))
        self.api.add_order.return_value = {'status': 0, 'outcome_unknown': True}
        self.assertIn('提交结果待核对', self.attempt('unknown'))
        self.api.add_order.reset_mock()
        self.attempt('unknown')
        self.api.add_order.assert_not_called()

    def test_success_has_no_failure_summary_or_matching_warning(self):
        with self.assertLogs('fitness', level='INFO') as logs:
            self.attempt('success')
        self.assertFalse(any('队列失败汇总' in line for line in logs.output))
        self.assertTrue(any('INFO:fitness:队列时段校验' in line and 'missing=无' in line for line in logs.output))

    def test_policy_full_and_course_reasons_are_distinct(self):
        self.app.features.policy.activated[self.tm] = '2099-01-02T00:00:00+08:00'
        self.assertIn('策略排除', self.attempt('retry'))
        self.app.features.policy.activated.clear()
        original = self.api.get_intervals.return_value.time_slot_list[0]
        original.slots = [replace(row, price=0, selected=1, status='full') for row in original.slots]
        self.assertIn('暂无可用名额', self.attempt('retry'))
        original.slots = [replace(row, selected=0, status='locked') for row in original.slots]
        self.assertIn('教学占用', self.attempt('retry'))

    def test_diagnostic_fields_are_optional_on_legacy_slot_objects(self):
        from types import SimpleNamespace
        row = SimpleNamespace(date=self.day, time=self.tm, remaining=0,
                              column_id='23', key=(self.day, self.tm, '88', '23'))
        self.task['times'] = ['12:00-13:00']
        with patch('booking.Booking.query', return_value=[row]):
            self.assertIn('目标时段未返回', self.attempt('retry'))
        self.api.add_order.assert_not_called()

    def test_isolated_court_and_lobby(self):
        court, slots = self.b.court, self.app.slots
        self.b._court_rotation["lobby"] = 4
        self.b._prepared = "lobby"
        self.attempt("success")
        self.identity.assert_called_once()
        self.orders.assert_called_once()
        self.assertIs(self.b.court, court)
        self.assertEqual(self.b._court_rotation, {"lobby": 4})
        self.assertEqual(self.b._prepared, "lobby")
        self.assertIs(self.app.slots, slots)
        self.assertFalse(self.app.completed_dates)
        sent = self.api.add_order.call_args.kwargs
        self.assertEqual((sent["stadium_id"], sent["venue_id"], sent["area_id"]), (9, 8, "23"))
        self.app.features.notify_success.assert_called_once()

    def test_cross_campus_official_limit_and_opt_out(self):
        other = replace(self.row, stadium_id="99", venue_id="98", time="12:00-13:00")
        self.orders.return_value = OrderSnapshot((other,), True, 1)
        self.assertIn("已有官方预约", self.attempt("success"))
        self.api.add_order.assert_not_called()
        self.app.features.notify_success.assert_not_called()
        self.app.settings["daily_limits"] = {"3": False}
        self.attempt("success")
        self.attempt("success")
        self.api.add_order.assert_called_once()

    def test_saved_limit_is_independent_of_current_lobby(self):
        other = replace(self.row, stadium_id="99", venue_id="98", time="12:00-13:00")
        self.orders.return_value = OrderSnapshot((other,), True, 1)
        self.app.settings["daily_limits"] = {"3": False}
        self.task["daily_limit"] = True
        self.assertIn("已有官方预约", self.attempt("success"))
        self.api.add_order.assert_not_called()
        self.app.settings["daily_limits"]["3"] = True
        self.task["daily_limit"] = False
        self.attempt("success")
        self.api.add_order.assert_called_once()

    def test_incomplete_official_snapshot_and_expired_session(self):
        self.orders.return_value = OrderSnapshot((), False, 1)
        self.attempt("retry")
        self.identity.return_value = Mock(state="invalid", label="登录无效")
        self.attempt("failed")
        self.api.get_intervals.assert_not_called()

    def test_unknown_stops_even_when_daily_limit_disabled(self):
        self.app.settings["daily_limits"] = {"3": False}
        self.api.add_order.return_value = {"outcome_unknown": True, "status": 0}
        self.attempt("unknown")
        self.task["times"] = ["12:00-13:00"]
        self.attempt("unknown")
        self.api.add_order.assert_called_once()
        self.app.features.notify_success.assert_not_called()

    def test_badminton_rotation_after_explicit_rejection(self):
        group = self.api.get_intervals.return_value.time_slot_list[0]
        group.slots[1].price = 0
        self.api.add_order.side_effect = [{"status": 0, "info": "已满"}, {"status": 1}]
        self.attempt("success")
        self.assertEqual([c.kwargs["area_id"] for c in self.api.add_order.call_args_list], ["23", "24"])

    def test_fixed_court_any_time_priority_and_no_other_dates(self):
        self.task.update(times=[], any_time=True, priority="earliest")
        self.task["court"]["badminton_mode"] = "court"
        groups = self.api.get_intervals.return_value.time_slot_list
        early = replace(groups[0], time_range="09:00-10:00")
        groups.append(early)
        self.task["date"] = "2099-01-02"
        self.attempt("retry")
        self.task["date"] = self.day
        self.attempt("success")
        self.assertEqual(self.api.add_order.call_args.kwargs["interval_time"], early.time_range)

    def test_deadline_during_final_recheck(self):
        clock = now()
        self.task["deadline"] = (clock + timedelta(minutes=1)).replace(tzinfo=None).isoformat()
        with patch("queue_runner.now", return_value=clock) as current:
            def solve(image):
                current.return_value = clock + timedelta(minutes=1)
                return "ABCD"
            self.app.solver.solve.side_effect = solve
            self.attempt("retry")
        self.api.add_order.assert_not_called()
        self.app.solver.solve.side_effect = None
        self.attempt("success")

    def test_stop_during_solver_and_late_success(self):
        self.app.solver.solve.side_effect = lambda image: self.runner.stop() or "ABCD"
        self.attempt("retry")
        self.api.add_order.assert_not_called()
        self.app.solver.solve.side_effect = None
        self.api.add_order.side_effect = lambda **kwargs: self.runner.stop() or {"status": 1}
        self.attempt("success")
        self.app.features.notify_success.assert_called_once()

    def test_refused_work_and_owner_change_before_submit(self):
        with patch.object(self.app, "work", return_value=False):
            self.attempt("retry")
        self.identity.assert_not_called()

        def switch_owner(image):
            self.app.client = None
            return "ABCD"

        self.app.solver.solve.side_effect = switch_owner
        self.attempt("retry")
        self.api.add_order.assert_not_called()

    def test_async_busy_until_main_thread_callback(self):
        del self.app.work  # use App.work instead of the synchronous test fixture
        done = Mock()
        threads = []
        self.app.solver.solve.side_effect = lambda image: threads.append(threading.get_ident()) or "ABCD"
        self.runner.attempt(self.task, done)
        self.assertTrue(self.runner.busy)
        with self.assertRaises(RuntimeError):
            self.runner.attempt(self.task, done)
        callback, result, error, lane = self.app.events.get(timeout=5)
        self.assertFalse(lane)
        done.assert_not_called()
        self.assertTrue(self.runner.busy)
        self.assertEqual(len(threads), 1)
        self.assertNotEqual(threads, [threading.get_ident()])
        self.app.busy = False
        callback(result, error)
        self.assertFalse(self.runner.busy)
        self.assertEqual(done.call_args.args[0], "success")

    def test_validation_targets_task_day_and_supports_skip_validate(self):
        events = []
        done = Mock()
        with patch.object(self.app.features, "validate_client", wraps=self.app.features.validate_client) as validate:
            self.runner.attempt(self.task, done, on_validated=lambda *args: events.append(args))
            self.assertEqual(validate.call_args.kwargs["target_days"], (self.day,))
            self.assertEqual(events, [(self.b, self.day, True)])
            done.reset_mock()
            validate.reset_mock()
            self.runner.attempt(self.task, done, skip_validate=True, on_validated=lambda *args: events.append(args))
            validate.assert_not_called()
            self.assertEqual(done.call_args.args[0], "success")
            self.assertIn("已有官方预约", done.call_args.args[1])

    def test_queue_success_enqueues_feishu_notice_for_multiple_tasks(self):
        self.app.features.notifications.set(True)
        self.app.hook.set("https://open.feishu.cn/open-apis/bot/v2/hook/test-key")
        with patch.object(self.app, "send_notices") as send_notices, \
             patch.object(self.app, "save_notices") as save_notices:
            self.attempt("success")
            self.assertIsNotNone(self.app.pending)
            self.assertEqual(self.app.pending[2].notice_owner, self.b.account)
            self.assertEqual(self.app.pending[2].confirmed_id, "")
            self.assertEqual(len(self.app.notice_queue), 0)
            self.assertEqual(send_notices.call_count, 1)
            self.assertEqual(save_notices.call_count, 1)

            # Second distinct task succeeds while first notice is still pending.
            self.app.settings["daily_limits"] = {"3": False}
            self.task["times"] = ["12:00-13:00"]
            second_group = replace(self.api.get_intervals.return_value.time_slot_list[0],
                                   time_range="12:00-13:00",
                                   slots=[replace(s, interval_id="99")
                                          for s in self.api.get_intervals.return_value.time_slot_list[0].slots])
            self.api.get_intervals.return_value = replace(self.api.get_intervals.return_value,
                                                          time_slot_list=[second_group])
            self.attempt("success")
            self.assertEqual(len(self.app.notice_queue), 1)
            self.assertEqual(self.app.notice_queue[0][2].time, "12:00-13:00")
            self.assertEqual(send_notices.call_count, 2)

            # Duplicate notice for the same slot is ignored.
            self.assertFalse(self.app.enqueue_feishu_notice(self.app.pending[2], self.b.account))
            self.assertEqual(len(self.app.notice_queue), 1)

    def test_query_network_retry_keeps_validation_cache(self):
        events = []
        done = Mock()
        self.api.get_intervals.side_effect = TimeoutError("read timeout")
        # When skip_validate=True, a post-validation query timeout must NOT clear cache.
        self.runner.attempt(self.task, done, skip_validate=True, on_validated=lambda *args: events.append(args))
        self.assertEqual(done.call_args.args[0], "retry")
        self.assertEqual(events, [])

        # When validation ran in this attempt and succeeded, query timeout keeps it valid.
        done.reset_mock()
        self.runner.attempt(self.task, done, skip_validate=False, on_validated=lambda *args: events.append(args))
        self.assertEqual(done.call_args.args[0], "retry")
        self.assertEqual(events, [(self.b, self.day, True)])

        # Pre-validation network error MUST clear cache.
        events.clear()
        done.reset_mock()
        self.identity.return_value = Mock(state="network", label="网络故障，已保留凭据")
        self.runner.attempt(self.task, done, skip_validate=False, on_validated=lambda *args: events.append(args))
        self.assertEqual(done.call_args.args[0], "retry")
        self.assertEqual(events, [(self.b, self.day, False)])

    def test_warm_context_skips_same_stadium_and_refreshes_on_switch(self):
        from xdty_booking.api.endpoints import XdtyApi
        client = Mock()
        api = XdtyApi(client, uid="u1")
        client.post.return_value.json.return_value = {"status": 1, "data": {}}
        api.warm_context(16)
        api.warm_context(16)
        self.assertEqual(client.post.call_count, 1)
        api.warm_context(13)
        self.assertEqual(client.post.call_count, 2)
        api.warm_context(13)
        self.assertEqual(client.post.call_count, 2)
        # Failed response resets warmed stadium so next call retries.
        client.post.return_value.json.return_value = {"status": 0}
        from requests import HTTPError
        with self.assertRaises(HTTPError):
            api.warm_context(16)
        self.assertEqual(client.post.call_count, 3)
        self.assertIsNone(api._warmed_stadium)
        with self.assertRaises(HTTPError):
            api.warm_context(16)
        self.assertEqual(client.post.call_count, 4)

    def test_badminton_scarcity_fallback_and_fast_retry_flag(self):
        groups = self.adjacent_fixture(target_free=True)
        # 19:00-20:00 has 3 free courts while 20:00-21:00 has only 1 free court.
        base = groups[4].slots[0]
        groups[4] = replace(groups[4], slots=[
            replace(base, column_id=cid, area_name=cid + '号场', interval_id='104', price=0,
                    status='available', selected=0)
            for cid in ('23', '24', '25')
        ])
        groups[5] = replace(groups[5], slots=[
            replace(base, column_id='23', area_name='23号场', interval_id='105', price=0, status='full', selected=1),
            replace(base, column_id='24', area_name='24号场', interval_id='105', price=0, status='available', selected=0),
            replace(base, column_id='25', area_name='25号场', interval_id='105', price=0, status='full', selected=1),
        ])
        self.task['court'] = dict(self.task['court'], user_range='[23,24,25]')
        self.task['times'] = ['19:00-20:00', '20:00-21:00']
        self.task['priority'] = 'latest'
        self.task['adjacent_times'] = False
        self.api.choose_verify.side_effect = TimeoutError('read timeout')
        self.attempt('retry')
        self.assertEqual(self.api.choose_verify.call_args.args[2][0]['interval_time'], '19:00-20:00')
        self.assertTrue(self.runner.fast_retry)

        # Query timeout keeps normal poll interval (fast_retry=False).
        self.api.choose_verify.side_effect = None
        self.api.get_intervals.side_effect = TimeoutError('read timeout')
        self.attempt('retry')
        self.assertFalse(self.runner.fast_retry)
