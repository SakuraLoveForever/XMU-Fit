"""Actual worker/query dispatch races with synthetic Booking exits."""
from datetime import datetime, timedelta
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import Mock,patch
import test_gui as fixtures
from policies import BEIJING


class StopDayRaceTests(unittest.TestCase):
    def setUp(self):
        fixtures.WindowTests.setUp(self)
        self.client=fixtures.gui.Booking('fixture','fixture',state_path=Path(self.task_temp.name)/'orders.db')
        self.app.client=self.client;self.app.monitoring=True
        today=datetime.now(BEIJING).date()
        self.days=[(today+timedelta(days=offset)).isoformat() for offset in (1,2)]
        self.app.target_dates=self.days;self.app.target_date=self.days[0]
        self.app.slots=[fixtures.slot(date=day) for day in self.days]
        self.entered=threading.Event();self.release=threading.Event()
        self.closed=False

    def tearDown(self):
        self.release.set()
        if not self.closed:
            self.app.stop()
            self.pump(lambda:not self.app.busy)
            fixtures.WindowTests.tearDown(self)
        else:
            self.app=None
            self.task_auth.stop();self.task_env.stop();self.loaded.stop();self.saved.stop();self.task_temp.cleanup()
            import gc;gc.collect()

    def pump(self,predicate,timeout=2):
        end=time.monotonic()+timeout
        while not predicate() and time.monotonic()<end:self.app.update();time.sleep(.005)
        self.assertTrue(predicate())

    def test_query_failure_stop_day_never_creates_phantom_submission_and_can_exit(self):
        def query():
            self.entered.set();self.release.wait(2);raise fixtures.gui.RetryLater('场次查询网络异常')
        with patch.object(self.client,'query',side_effect=query),patch.object(self.client,'auto_book') as submit,patch.object(fixtures.gui.messagebox,'showinfo') as info:
            self.app.poll();self.assertTrue(self.entered.wait(1))
            self.app.stop_day(self.days[0])
            self.assertFalse(self.app.submitting)
            self.release.set();self.pump(lambda:not self.app.busy)
            self.assertFalse(self.app.submitting);submit.assert_not_called()
            self.app.stop();self.app.exit_app();info.assert_not_called()
            self.assertTrue(self.app._closing)
            import tkinter as tk
            with self.assertRaises(tk.TclError):self.app.winfo_exists()
            self.closed=True

    def test_successful_query_books_only_unstopped_day(self):
        calls=[]
        def query():
            self.entered.set();self.release.wait(2);return list(self.app.slots)
        def submit(value,*_):
            calls.append(value.date)
            object.__setattr__(value,'_confirmed',True)
        with patch.object(self.client,'query',side_effect=query),patch.object(self.client,'auto_book',side_effect=submit),patch.object(fixtures.gui,'notify'):
            self.app.poll();self.assertTrue(self.entered.wait(1))
            self.app.stop_day(self.days[0]);self.release.set()
            self.pump(lambda:len(calls)==1 and not self.app.submitting)
            self.assertEqual(calls,[self.days[1]])

    def test_actual_accepted_worker_keeps_submission_flag_until_return(self):
        calls=[]
        def submit(value,solver,cancel):
            calls.append(value.date);self.entered.set();self.release.wait(2)
            if cancel.is_set():raise fixtures.gui.Cancelled('stopped')
        with patch.object(self.client,'auto_book',side_effect=submit),patch.object(fixtures.gui.messagebox,'showinfo') as info:
            generation=self.app.generation
            self.app.automatic(self.app.slots[0],generation)
            self.assertTrue(self.entered.wait(1));self.assertTrue(self.app.submitting)
            self.app.stop_day(self.days[0]);self.app.resume_day(self.days[0]);self.app.resume_day(self.days[0])
            self.assertTrue(self.app.submitting)
            self.app.stop();self.app.exit_app()
            info.assert_called_once();self.assertTrue(self.app.submitting)
            self.app.advance(generation);self.app.automatic(self.app.slots[1],generation)
            self.assertEqual(calls,[self.days[0]])
            self.release.set();self.pump(lambda:not self.app.submitting and not self.app.busy)
            self.assertFalse(self.app.monitoring)

    def test_refused_dispatch_rolls_back_only_unaccepted_marker_and_uses_normal_interval(self):
        with patch.object(self.app,'work',return_value=False),patch.object(self.app,'after',return_value='deferred') as after:
            self.app.automatic(self.app.slots[1],self.app.generation)
        self.assertFalse(self.app.submitting);self.assertIsNone(self.app._submission_token)
        after.assert_called_once_with(self.app.poll_seconds*1000,self.app.poll)
        self.app.timer=None

    def test_repeated_stop_resume_during_query_does_not_dispatch_or_parallelize(self):
        calls=[]
        def query():
            self.entered.set();self.release.wait(2);return self.app.slots
        def submit(value,*_):calls.append(value.date)
        with patch.object(self.client,'query',side_effect=query) as query_mock,patch.object(self.client,'auto_book',side_effect=submit),patch.object(fixtures.gui,'notify'):
            self.app.poll();self.assertTrue(self.entered.wait(1))
            for _ in range(3):self.app.stop_day(self.days[0]);self.app.resume_day(self.days[0])
            self.app.stop_day(self.days[0]);self.assertFalse(self.app.submitting)
            self.assertEqual(calls,[]);query_mock.assert_called_once()
            self.release.set();self.pump(lambda:len(calls)==1 and not self.app.submitting)
            self.assertEqual(calls,[self.days[1]])


if __name__=='__main__':unittest.main()
