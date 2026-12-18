"""Offline startup regression, real hidden controller and fake school client."""
from datetime import date, timedelta
import unittest
from unittest.mock import Mock, patch

import test_gui as gui
from test_runtime_windows import FakeRoot, FakeTray, Memory, WindowsRuntime


class LaunchSettings(unittest.TestCase):
    def test_upgrade_and_restart(self):
        native = Mock()
        store = Memory()
        store.save("windows-runtime", {"close_to_tray": True})
        def launch():
            runtime = WindowsRuntime(FakeRoot(), storage=store, native=native, tray_factory=FakeTray)
            self.addCleanup(runtime.close)
            return runtime
        first = launch()
        self.assertTrue(first.settings["auto_book_on_launch"])
        first.configure(auto_book_on_launch=False)
        second = launch()
        self.assertFalse(second.settings["auto_book_on_launch"])
        self.assertTrue(second.settings["close_to_tray"])
        native.startup.assert_not_called()
        native.power.assert_called_once_with(False)


class LaunchTests(unittest.TestCase):
    def setUp(self):
        gui.WindowTests.setUp(self)
        gui.WindowTests.sync_worker(self)
        a = self.app
        a.runtime = Mock(settings={"auto_book_on_launch": True})
        a.client.account = "offline"
        self.today = date.today().isoformat()
        self.tomorrow = (date.today()+timedelta(days=1)).isoformat()
        a.client.query.return_value = [gui.slot(date=d, remaining=0) for d in (self.today, self.tomorrow)]
        a.both_days.set(True)
        a.poll = Mock()
        self.launch = lambda: a._initial_refresh(a.client, a.generation)

    tearDown = gui.WindowTests.tearDown

    def test_initial_timer_real_worker(self):
        import time
        fake = self.app.client
        data = {"session": {"sid":"isolated", "uid":"offline"},
                "settings":{"notifications_enabled":False, "monitor_start":"00:00"}}
        with patch.object(gui.gui, "load", side_effect=lambda key:data.get(key, {})), \
             patch.object(gui.gui, "Booking", return_value=fake), \
             patch("requests.sessions.Session.request", side_effect=AssertionError("HTTP forbidden")):
            window = gui.gui.App()
            window.withdraw()
            window.runtime = self.app.runtime
            window.solver = Mock()
            window.poll = Mock()
            try:
                limit = time.monotonic() + 4
                while not window.poll.called and time.monotonic() < limit:
                    window.update()
                    time.sleep(.01)
                window.poll.assert_called_once()
                fake.query.assert_called_once()
                self.assertTrue(window.monitoring)
            finally:
                gui.destroy_window(window)

    def test_enters_monitor_once(self):
        self.launch()
        a = self.app
        self.assertTrue(a.monitoring)
        self.assertEqual(a.target_dates, [self.today, self.tomorrow])
        a.stop()
        a.refresh()
        a.poll.assert_called_once()
        self.assertFalse(a.monitoring)

    def test_off_and_later_refresh(self):
        a = self.app
        a.runtime.settings["auto_book_on_launch"] = False
        self.launch()
        a.runtime.settings["auto_book_on_launch"] = True
        a.refresh()
        self.assertTrue(a.slots)
        a.poll.assert_not_called()

    def test_existing_plan_or_recovery(self):
        a = self.app
        a.features.plan.enabled = True
        self.launch()
        a.features.plan.enabled = False
        a.features.auto_resume.set(True)
        a.storage_load = Mock(return_value={"dates":[self.today], "account":"offline"})
        self.launch()
        a.poll.assert_not_called()
        a.features.tick()
        a.poll.assert_called_once()
        self.assertEqual(a.target_dates, [self.today])

    def test_no_recovery_available(self):
        self.app.features.auto_resume.set(True)
        self.launch()
        self.app.poll.assert_called_once()

    def test_wrong_account_or_empty_times(self):
        a = self.app
        a.settings["selection_account"] = "other"
        self.launch()
        a.settings.clear()
        a.features.day_times = {day:{"times":[]} for day in (self.today,self.tomorrow)}
        self.launch()
        a.poll.assert_not_called()

    def test_single_day_never_retargets(self):
        a = self.app
        a.both_days.set(False)
        a.settings["single_date"] = "2000-01-01"
        self.launch()
        a.poll.assert_not_called()
        a.settings["single_date"] = self.tomorrow
        self.launch()
        self.assertEqual(a.target_dates, [self.tomorrow])

    def test_stop_or_switch_during_query(self):
        a = self.app
        a.work = Mock()
        self.launch()
        done = a.work.call_args.args[1]
        a.stop()
        done(a.client.query(), None)
        self.launch()
        done = a.work.call_args.args[1]
        slots = a.client.query()
        a.client = Mock(account="other")
        done(slots, None)
        a.poll.assert_not_called()

    def test_query_error_no_late_launch(self):
        a = self.app
        a.client.query.side_effect = gui.gui.SafeError("离线")
        self.launch()
        a.client.query.side_effect = None
        a.refresh()
        a.poll.assert_not_called()

