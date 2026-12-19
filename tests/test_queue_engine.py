"""Queue scheduling with a fake clock and no HTTP or real account storage."""
from datetime import datetime, timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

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
