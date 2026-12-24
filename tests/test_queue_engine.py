"""Queue scheduling with a fake clock and no HTTP or real account storage."""
from datetime import datetime, timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from queue_engine import QueueEngine


NOW = datetime(2026, 12, 18, 7)
DAY = "2026-12-19"  # Saturday; starts on Friday.


class Sports:
    def __init__(self):
        self.saved = {"p": {"court": {"name": "馆一"}}}

    def sync(self):
        pass

    def _saved(self):
        return self.saved

    def templates(self):
        return [dict(id=k, title="周末", detail="馆一", times=["08:30-10:00"],
                     priority="latest", any_time=k == "all") for k in self.saved]


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.app = SimpleNamespace(client=SimpleNamespace(account="A"), settings={},
                                   persist=Mock(), poll_seconds=5)
        self.sports = Sports()
        self.engine = QueueEngine(self.app, self.sports)

    def save(self, *tasks):
        rows = [dict({"id": "", "date": DAY, "preset": "p"}, **task) for task in tasks]
        self.engine.command("queue_save", {"tasks": rows})
        return [t["id"] for t in self.rows()]

    def rows(self):
        return self.engine.snapshot()["tasks"]

    def command(self, action):
        self.engine.command("queue_" + action, {})

    def test_atomic_validation_and_untrusted_metadata(self):
        self.save(dict(court={"name": "伪造"}, status="success", title="伪造"))
        original = self.rows()
        self.assertNotIn("court", original[0])
        self.assertEqual(original[0]["title"], "周末")
        self.assertEqual(original[0]["status"], "waiting")
        for bad in [dict(mode="daily"), dict(mode="weekly"), dict(weekdays=[True]),
                    dict(weekdays=[7]), dict(skip=["2026-02-29"]), dict(date="20261219"),
                    dict(advance=True),
                    dict(enabled=1), dict(fallback="true"), dict(preset="missing"),
                    dict(time="7:00"), dict(time="24:00"), dict(priority="other"),
                    dict(times=[], any_time=True), dict(times=["10:00-09:00"]),
                    dict(times=["10:00/11:00"]), dict(id="stale")]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.save({}, bad)
        with self.assertRaises(ValueError):
            self.save(original[0], original[0])
        self.app.persist.side_effect = OSError
        with self.assertRaises(OSError):
            self.save()
        self.assertEqual(self.rows(), original)

    def test_adjacent_option_default_validation_and_restart(self):
        self.save({})
        self.assertFalse(self.rows()[0]['adjacent_times'])
        self.assertFalse(self.rows()[0]['supports_adjacent_times'])
        for value in (True, 1, 'true'):
            with self.assertRaises(ValueError):
                self.save(dict(adjacent_times=value))
        self.sports.saved['p']['court'].update(category_id='3', badminton_mode='time')
        self.save(dict(adjacent_times=True))
        row, = self.rows()
        self.assertTrue(row['supports_adjacent_times'])
        restarted = QueueEngine(self.app, self.sports)
        self.assertTrue(restarted.snapshot()['tasks'][0]['adjacent_times'])
        restarted.command('queue_start', {})
        self.assertTrue(restarted.tick(NOW)['adjacent_times'])

    def test_legacy_default_save_keeps_failure_and_changed_option_clears_it(self):
        self.sports.saved['p']['court'].update(category_id='3', badminton_mode='time')
        self.save({})
        data = self.app.settings['booking_queues']['A']
        task, = data['tasks']
        del task['adjacent_times']
        data['results'][DAY] = {task['id']:dict(status='failed', message='原失败')}
        self.engine.command('queue_save', dict(tasks=self.rows()))
        self.assertIn(task['id'], data['results'][DAY])
        self.assertEqual(self.rows()[0]['status'], 'failed')
        row, = self.rows()
        row['adjacent_times'] = True
        self.engine.command('queue_save', dict(tasks=[row]))
        self.assertEqual(self.rows()[0]['status'], 'waiting')

    def test_frozen_court_and_account_isolation(self):
        self.save({})
        row, = self.rows()
        self.sports.saved.clear()
        self.save(dict(row, priority="earliest"))
        self.command("start")
        active = self.engine.tick(NOW)
        self.assertEqual(active["court"], {"name": "馆一"})
        self.assertEqual(active["priority"], "earliest")
        self.app.client.account = "B"
        self.assertEqual(self.rows(), [])
        self.assertFalse(self.engine.running)
        self.engine.finish("success", "账户已切换")
        with self.assertRaises(ValueError):
            self.save(row)
        self.app.client.account = "A"
        self.assertEqual(self.rows()[0]["status"], "unknown")
        self.app.client = None
        with self.assertRaises(ValueError):
            self.command("start")

    def test_any_time_comes_from_template(self):
        self.sports.saved["all"] = {"court": {"name": "场地一"}}
        self.save(dict(preset="all", times=[], any_time=False))
        self.assertTrue(self.rows()[0]["any_time"])

    def test_weekly_skip_and_cross_midnight_window(self):
        self.save(dict(mode="weekly", weekdays=[5], time="23:58", skip=[DAY]))
        self.command("start")
        saturday = datetime(2026, 12, 19, 0, 1)
        self.assertIsNone(self.engine.tick(saturday))
        self.assertIsNone(self.engine.tick(NOW + timedelta(days=7)))
        task = self.engine.tick(saturday + timedelta(days=7))
        self.assertEqual(task["date"], "2026-12-26")
        self.engine.finish("success", "已预约")
        self.assertIsNone(self.engine.tick(saturday + timedelta(days=7)))
        self.assertEqual(self.engine.tick(saturday + timedelta(days=14))["date"], "2027-01-02")

    def test_daily_rolling_weekly_task_advances_automatically_without_false_missed_error(self):
        self.save(dict(mode="weekly", date="", weekdays=[0, 1, 2, 3, 4, 5, 6], time="06:59", advance=1))
        self.command("start")
        evening = datetime(2026, 12, 19, 19, 16)
        self.assertIsNone(self.engine.tick(evening))
        # Starting in the evening must NOT mark today/tomorrow morning as failed.
        self.assertEqual(self.rows()[0]["status"], "waiting")
        # Next start correctly looks ahead to 12-20 06:59 -> 2026-12-21 entry.
        self.assertEqual(self.engine.next_start(evening), (datetime(2026, 12, 20, 6, 59), "2026-12-21"))
        # Next morning at 06:59 it books 2026-12-21 automatically.
        task1 = self.engine.tick(datetime(2026, 12, 20, 6, 59))
        self.assertEqual(task1["date"], "2026-12-21")
        self.engine.finish("success", "已预约")
        # The following morning at 06:59 it automatically advances to 2026-12-22.
        task2 = self.engine.tick(datetime(2026, 12, 21, 6, 59))
        self.assertEqual(task2["date"], "2026-12-22")

    def test_serial_priority_retries_and_stop_after_success(self):
        backup, first, second = self.save(dict(fallback=True), {}, {})
        self.command("start")
        self.assertIsNone(self.engine.tick(NOW - timedelta(seconds=1)))
        self.assertEqual(self.engine.tick(NOW)["id"], first)
        self.assertIsNone(self.engine.tick(NOW))
        self.engine.finish("retry", "无余量")
        self.assertEqual(self.engine.tick(NOW)["id"], second)
        self.engine.finish("success", "已预约")
        self.assertIsNone(self.engine.tick(NOW + timedelta(seconds=4)))
        self.assertEqual(self.engine.tick(NOW + timedelta(seconds=5))["id"], first)
        self.engine.finish("failed", "已满")
        self.assertIsNone(self.engine.tick(NOW + timedelta(seconds=6)))
        self.assertEqual(self.rows()[0]["status"], "skipped")
        self.assertFalse(self.engine.running)

    def test_three_slow_tasks_all_run_before_any_retry_and_oldest_due_retries_first(self):
        first, second, third = self.save({}, {}, {})
        self.command('start')
        selected = []
        for seconds in (0, 20, 40, 60, 80, 100):
            moment = NOW + timedelta(seconds=seconds)
            selected.append(self.engine.tick(moment)['id'])
            self.engine.finish('retry', '读取超时', moment + timedelta(seconds=20))
        self.assertEqual(selected, [first, second, third, first, second, third])

    def test_fair_retry_keeps_user_order_for_equal_due_times(self):
        first, second, third = self.save({}, {}, {})
        self.command('start')
        for expected in (first, second, third):
            self.assertEqual(self.engine.tick(NOW)['id'], expected)
            self.engine.finish('retry', '无余量')
        self.assertIsNone(self.engine.tick(NOW + timedelta(seconds=4)))
        self.assertEqual(self.engine.tick(NOW + timedelta(seconds=5))['id'], first)

    def test_default_backup_gets_own_window_then_first_success_stops_backups(self):
        first, second, backup, other = self.save({}, dict(time="07:01"),
                                                  dict(fallback=True), dict(fallback=True))
        self.command("start")
        self.assertEqual(self.engine.tick(NOW)["id"], first)
        self.engine.finish("retry", "失败")
        self.assertEqual(self.engine.tick(NOW + timedelta(minutes=5))["id"], second)
        self.engine.finish("failed", "失败", NOW + timedelta(minutes=6))
        task = self.engine.tick(NOW + timedelta(minutes=10))
        self.assertEqual(task["id"], backup)
        self.assertEqual(task["deadline"], (NOW + timedelta(minutes=11)).isoformat())
        self.engine.finish("success", "成功")
        self.assertIsNone(self.engine.tick(NOW + timedelta(minutes=10)))
        self.assertFalse(self.engine.running)

    def test_retry_timeout_opens_one_window_but_late_restart_does_not_extend_it(self):
        self.save({}, dict(fallback=True))
        self.command("start")
        self.engine.tick(NOW)
        self.engine.finish("retry", "无余量")
        task = self.engine.tick(NOW + timedelta(minutes=5))
        self.assertTrue(task["fallback"])
        self.assertEqual(task["deadline"], (NOW + timedelta(minutes=10)).isoformat())
        self.assertIn("无余量", self.rows()[0]["message"])
        self.engine.finish("retry", "无余量")
        self.command("stop")
        self.command("start")
        self.assertIsNone(self.engine.tick(NOW + timedelta(minutes=10)))
        self.assertFalse(self.engine.running)

    def test_expired_attempt_logs_final_state_once(self):
        self.save({})
        self.command('start')
        self.engine.tick(NOW)
        self.engine.finish('retry', '无余量')
        with patch('queue_engine.logger.warning') as log:
            self.engine.tick(NOW + timedelta(minutes=5))
            self.engine.tick(NOW + timedelta(minutes=6))
        log.assert_called_once()
        self.assertIn('status=failed', log.call_args.args[0])
        self.assertIn('执行窗口已结束', log.call_args.args[0])

    def test_edit_expired_window_but_do_not_repeat_success(self):
        self.save({})
        self.command("start")
        later = NOW + timedelta(minutes=5)
        self.assertIsNone(self.engine.tick(later))
        self.save(dict(self.rows()[0], time="07:05"))
        self.command("start")
        self.assertEqual(self.engine.tick(later)["date"], DAY)
        self.engine.finish("success", "成功")
        self.command("stop")
        self.save(dict(self.rows()[0], time="07:06"))
        self.command("start")
        self.assertIsNone(self.engine.tick(later + timedelta(minutes=1)))

    def test_missed_schedule_or_different_day_does_not_open_backup(self):
        self.save({}, dict(fallback=True), dict(date="2026-12-18", advance=0, fallback=True, minutes=60))
        self.command("start")
        self.assertIsNone(self.engine.tick(NOW + timedelta(minutes=5)))
        self.assertFalse(self.engine.running)
        self.assertEqual([row["status"] for row in self.rows()], ["failed", "skipped", "skipped"])

    def test_pause_stop_and_restart_do_not_cancel_inflight_or_replay(self):
        self.save({})
        self.command("start")
        self.command("pause")
        self.assertIsNone(self.engine.tick(NOW))
        with self.assertRaises(ValueError):
            self.save()
        self.command("resume")
        self.engine.tick(NOW)
        self.command("stop")
        self.assertIsNotNone(self.engine.active)
        self.engine.finish("success", "已预约")
        self.engine = QueueEngine(self.app, self.sports)
        self.command("start")
        self.assertIsNone(self.engine.tick(NOW))
        self.assertEqual(self.rows()[0]["status"], "success")

    def test_unknown_pauses_and_crash_marker_blocks_replay(self):
        self.save({}, dict(fallback=True))
        self.command("start")
        self.engine.tick(NOW)
        restarted = QueueEngine(self.app, self.sports)
        restarted.command("queue_start", {})
        self.assertIsNone(restarted.tick(NOW))
        self.engine.finish("unknown", "等待核对")
        self.assertTrue(self.engine.paused)
        self.command("resume")
        self.assertIsNone(self.engine.tick(NOW))
        self.assertFalse(self.engine.running)

    def test_clock_sample_expiry_never_extends_a_retry_window(self):
        self.save({})
        self.command('start')
        with patch('queue_engine.time.monotonic', return_value=100):
            first = self.engine.tick(NOW)
            self.engine.finish('retry', '查询超时', NOW)
        self.assertEqual(first['_deadline_monotonic'], 400)
        # Local time falls back one minute when the offset sample expires.
        with patch('queue_engine.time.monotonic', return_value=220):
            retry = self.engine.tick(NOW + timedelta(seconds=60))
            self.engine.finish('retry', '仍无余量', NOW + timedelta(seconds=60))
        self.assertEqual(retry['_deadline_monotonic'], 400)
        self.assertEqual(retry['deadline'], first['deadline'])
        self.command('pause')
        self.command('resume')
        with patch('queue_engine.time.monotonic', return_value=400):
            self.assertIsNone(self.engine.tick(NOW + timedelta(minutes=4)))
        self.assertEqual(self.rows()[0]['status'], 'failed')
        self.assertFalse(self.engine.running)

    def test_rollback_and_sleep_expire_all_primary_windows_before_backup(self):
        self.save({}, {}, dict(fallback=True))
        self.command('start')
        with patch('queue_engine.time.monotonic', return_value=100):
            first = self.engine.tick(NOW)
            self.engine.finish('retry', '无余量', NOW)
            second = self.engine.tick(NOW)
            self.engine.finish('retry', '无余量', NOW)
        self.assertEqual(first['_deadline_monotonic'], second['_deadline_monotonic'])
        with patch('queue_engine.time.monotonic', return_value=401):
            backup = self.engine.tick(NOW - timedelta(minutes=2))
            self.assertTrue(backup['fallback'])
            self.assertEqual(backup['deadline'], (NOW + timedelta(minutes=10)).isoformat())
            self.assertEqual(backup['_deadline_monotonic'], 700)
            self.engine.finish('retry', '无余量', NOW - timedelta(minutes=2))
        with patch('queue_engine.time.monotonic', return_value=701):
            self.assertIsNone(self.engine.tick(NOW + timedelta(minutes=7)))
        self.assertFalse(self.engine.running)

    def test_offset_expiry_retry_keeps_full_poll_interval(self):
        self.save({})
        self.command('start')
        with patch('queue_engine.time.monotonic', return_value=100):
            self.engine.tick(NOW)
            self.engine.finish('retry', '查询超时', NOW)
        with patch('queue_engine.time.monotonic', return_value=220):
            self.assertIsNotNone(self.engine.tick(NOW + timedelta(seconds=60)))
            self.engine.finish('retry', '查询超时', NOW + timedelta(seconds=60))
        for mono in (220, 221, 224.9):
            with self.subTest(mono=mono), patch('queue_engine.time.monotonic', return_value=mono):
                self.assertIsNone(self.engine.tick(NOW + timedelta(seconds=mono - 160)))
        with patch('queue_engine.time.monotonic', return_value=225):
            self.assertIsNotNone(self.engine.tick(NOW + timedelta(seconds=65)))

    def test_fast_retry_schedules_short_backoff_without_changing_normal_poll(self):
        self.save({})
        self.command('start')
        with patch('queue_engine.time.monotonic', return_value=100):
            self.engine.tick(NOW)
            self.engine.finish('retry', '预校验超时', NOW, fast_retry=True)
            self.assertIsNone(self.engine.tick(NOW + timedelta(seconds=0.2)))
            self.assertIsNotNone(self.engine.tick(NOW + timedelta(seconds=0.25)))
            self.engine.finish('retry', '无余量', NOW + timedelta(seconds=0.25), fast_retry=False)
            self.assertIsNone(self.engine.tick(NOW + timedelta(seconds=5.2)))
            self.assertIsNotNone(self.engine.tick(NOW + timedelta(seconds=5.25)))
