"""Polling status semantics, real hidden Tk and a synthetic school client."""
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import test_gui as fixture
from booking import Booking, RetryLater, Cancelled
from policies import BEIJING


gui = fixture.gui


class PollStatusTests(unittest.TestCase):
    def setUp(self):
        fixture.WindowTests.setUp(self)
        fixture.WindowTests.sync_worker(self)
        self.network = patch('requests.sessions.Session.request', side_effect=AssertionError('offline only'))
        self.network.start()
        self.app.features.notifications.set(False)
        self.app.client = Booking('synthetic', 'poll-status', state_path=Path(self.task_temp.name)/'orders.db')
        self.app.client.day_state = Mock(return_value=None)
        self.app.client.query = Mock()
        self.app.client.auto_book = Mock()
        self.day = (datetime.now(BEIJING).date()+timedelta(days=1)).isoformat()
        self.next_day = (datetime.now(BEIJING).date()+timedelta(days=2)).isoformat()
        self.app.target_dates = [self.day]
        self.app.target_date = self.day
        self.app.monitoring = True
        self.app.poll_seconds = 3

    def tearDown(self):
        self.network.stop()
        fixture.WindowTests.tearDown(self)

    def slot(self, **changes):
        return replace(fixture.slot(date=self.day), occupation='available', **changes)

    def query(self, slots):
        self.app.client.query.return_value = slots
        self.app.poll()
        return self.app.status.get()

    def test_successful_query_has_no_capacity(self):
        text = self.query([self.slot(remaining=0)])
        self.assertEqual(text, '暂无名额，3 秒后再次查询')
        self.app.client.auto_book.assert_not_called()

    def test_occupancy_and_unknown_are_not_capacity(self):
        for occupation, label in [('course','教学占用'), ('closed','场次未开放'), ('unknown','场次状态未知')]:
            with self.subTest(occupation=occupation):
                value = replace(self.slot(remaining=0), occupation=occupation)
                self.assertEqual(self.query([value]), label+'，3 秒后再次查询')

    def test_missing_matches_and_empty_selection(self):
        self.assertIn('接口未返回匹配场次', self.query([]))
        self.app.selection.times.clear()
        self.assertIn('未选择时段', self.query([self.slot(remaining=0)]))

    def test_failed_attempt_is_not_overwritten_and_next_round_resets(self):
        self.app.client.auto_book.side_effect = RetryLater('private-secret=not-for-display')
        text = self.query([self.slot()])
        self.assertEqual(text, '预约尝试暂时失败，3 秒后再次查询')
        self.assertNotIn('private', text)
        text = self.query([self.slot(remaining=0)])
        self.assertEqual(text, '暂无名额，3 秒后再次查询')
        self.assertEqual(self.app.client.auto_book.call_count, 1)

    def test_mixed_dates_preserve_both_results(self):
        self.app.target_dates = [self.day,self.next_day]
        self.app.client.auto_book.side_effect = RetryLater('synthetic')
        text = self.query([self.slot(), replace(self.slot(remaining=0),date=self.next_day)])
        self.assertIn('部分预约尝试暂时失败', text)
        self.assertIn('部分暂无名额', text)
        self.app.client.auto_book.assert_called_once()

    def test_cancelled_attempt_is_distinct(self):
        self.app.client.auto_book.side_effect = Cancelled('synthetic')
        self.assertEqual(self.query([self.slot()]), '本轮尝试已取消，3 秒后再次查询')

    def test_activation_wait_is_not_failure(self):
        self.app.features.policy.activated = {'19:30-21:00': self.day+'T18:00:00'}
        self.assertEqual(self.query([self.slot()]), '备选时段尚未启用，3 秒后再次查询')
        self.app.client.auto_book.assert_not_called()

    def test_cutoff_stops_without_claiming_completion(self):
        self.app.features.policy.cutoff_minutes = 10080
        text = self.query([self.slot()])
        self.assertIn('截止时间',text)
        self.assertNotIn('均已完成',text)
        self.assertFalse(self.app.monitoring)
        self.assertIn(self.day,self.app.features.stopped)
        self.app.client.auto_book.assert_not_called()

    def test_mixed_manual_stop_and_cutoff_is_not_all_completed(self):
        self.app.target_dates = [self.day, self.next_day]
        self.app.features.stopped.add(self.next_day)
        self.app.features.policy.cutoff_minutes = 10080
        self.assertEqual(self.query([self.slot()]), '所选日期已完成或停止，部分场次已到截止时间')
        self.assertFalse(self.app.monitoring)

    def test_network_backoff_reports_actual_wait_without_error_details(self):
        error = RetryLater('private-secret')
        error.network_failure = True
        self.app.client.query.side_effect = error
        self.app.features.validate_client = Mock()
        for wait in (3,6,12):
            self.app.poll()
            self.assertEqual(self.app.status.get(), f'场次查询网络异常，{wait} 秒后再次查询')
        self.app.client.auto_book.assert_not_called()

    def test_query_failure_does_not_reuse_old_capacity(self):
        self.app.client.query.side_effect = RetryLater('synthetic server failure')
        self.app.slots = [self.slot()]
        self.app.poll()
        self.assertEqual(self.app.status.get(), '场次查询暂时失败，3 秒后再次查询')
        self.app.client.auto_book.assert_not_called()
