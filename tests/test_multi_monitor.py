"""Synthetic multi-slot monitoring using a real hidden Tk controller and SQLite."""
from dataclasses import replace
from datetime import datetime,timedelta
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import Mock,patch

import test_gui as fixture
from booking import Booking,RetryLater,SafeError
from policies import BEIJING

gui=fixture.gui

class MultiMonitorTests(unittest.TestCase):
    def setUp(self):
        fixture.WindowTests.setUp(self)
        fixture.WindowTests.sync_worker(self)
        self.network=patch('requests.sessions.Session.request',side_effect=AssertionError('offline only'))
        self.network.start()
        self.app.settings["daily_limits"] = {key:False for key in ("2","3","8","9")}
        self.app.features.notifications.set(False)
        self.app.features.notify_success=Mock()
        self.app.features.orders.refresh=Mock()
        self.app.features.prewarm.set(False)
        self.b=Booking('synthetic','multi-monitor',state_path=Path(self.task_temp.name)/'multi.db',multi=True)
        self.day=(datetime.now(BEIJING).date()+timedelta(days=1)).isoformat()
        self.slots=[replace(fixture.slot(date=self.day),time=tm,interval_id=str(i),occupation='available') for i,tm in enumerate(('10:00-11:00','12:00-13:00','19:30-21:00'))]
        self.app.client=self.b
        self.app.slots=self.slots
        self.app.selection.times={s.time for s in self.slots}
        self.app.date.set(self.day)
        self.app.target_date=self.day
        self.app.target_dates=[self.day]
        self.app.monitoring=True
        self.b.query=Mock(side_effect=lambda:list(self.slots))
        self.attempts=[]
        self.errors={}
        def book(slot,*args):
            self.attempts.append(slot.time)
            if slot.time in self.errors:raise self.errors[slot.time]
            with self.b._db() as db:
                self.b._journal_attempt(db,slot,'synthetic-attempt')
                self.b._confirm_attempt(db,slot,{'data':{'order_id':slot.interval_id}})
            object.__setattr__(slot,'_confirmed',True)
        self.book=book
        self.b.auto_book=Mock(side_effect=book)

    def tearDown(self):
        self.network.stop()
        fixture.WindowTests.tearDown(self)

    def test_latest_priority_books_all_three_in_order(self):
        self.app.poll()
        self.assertEqual(self.attempts,[s.time for s in reversed(self.slots)])
        self.assertTrue(all(self.b.slot_state(s)=='success' for s in self.slots))
        self.assertFalse(self.app.monitoring)
        self.assertEqual(self.app.features.notify_success.call_count,3)

    def test_earliest_and_explicit_order(self):
        self.app.selection.priority='earliest'
        self.app.features.policy.ordered=[self.slots[1].time,self.slots[2].time,self.slots[0].time]
        self.app.poll()
        self.assertEqual(self.attempts,[self.slots[i].time for i in (1,2,0)])

    def test_earliest_priority_without_explicit_order(self):
        self.app.selection.priority='earliest'
        self.app.poll()
        self.assertEqual(self.attempts,[s.time for s in self.slots])

    def test_failed_slot_does_not_block_other_times_and_retries_next_round(self):
        self.errors[self.slots[-1].time]=RetryLater('synthetic full')
        self.app.poll()
        self.assertEqual(self.attempts,[s.time for s in reversed(self.slots)])
        self.assertTrue(self.app.monitoring)
        self.errors.clear()
        self.app.poll()
        self.assertEqual(self.attempts[-1],self.slots[-1].time)
        self.assertEqual(len(self.attempts),4)
        self.assertFalse(self.app.monitoring)

    def test_full_remaining_slot_keeps_monitoring(self):
        self.slots[-1]=replace(self.slots[-1],remaining=0)
        self.app.poll()
        self.assertEqual(self.attempts,[self.slots[1].time,self.slots[0].time])
        self.assertTrue(self.app.monitoring)
        self.assertNotIn(self.day,self.app.completed_dates)
        self.slots[-1]=replace(self.slots[-1],remaining=1)
        self.app.poll()
        self.assertEqual(self.attempts[-1],self.slots[-1].time)
        self.assertEqual(len(self.attempts),3)

    def test_existing_unknown_is_not_resubmitted_and_other_times_continue(self):
        with self.b._db() as db:self.b._journal_attempt(db,self.slots[-1],'unknown-attempt')
        self.app.poll()
        self.assertEqual(self.attempts,[self.slots[1].time,self.slots[0].time])
        self.assertEqual(self.b.slot_state(self.slots[-1]),'unknown')
        self.assertFalse(self.app.monitoring)

    def test_only_selected_times_are_submitted(self):
        self.app.selection.times={self.slots[1].time}
        self.app.poll()
        self.assertEqual(self.attempts,[self.slots[1].time])
        self.assertIsNone(self.b.slot_state(self.slots[0]))
        self.assertIsNone(self.b.slot_state(self.slots[-1]))

    def test_stop_after_first_success_prevents_remaining_or_late_advance(self):
        def stopped(slot,*args):
            self.book(slot)
            self.app.stop()
        self.b.auto_book.side_effect=stopped
        generation=self.app.generation
        self.app.poll()
        self.app.advance(generation)
        self.assertEqual(self.attempts,[self.slots[-1].time])
        self.assertFalse(self.app.monitoring)
        self.assertIsNone(self.b.slot_state(self.slots[0]))

    def test_actual_worker_submits_serially_until_all_selected_are_locked(self):
        self.app.work=gui.App.work.__get__(self.app)
        self.app.features.last_login_check=time.monotonic()
        active=0
        peak=0
        def slow(slot,*args):
            nonlocal active,peak
            active+=1;peak=max(peak,active)
            try:
                time.sleep(.015)
                self.book(slot)
            finally:active-=1
        self.b.auto_book.side_effect=slow
        self.app.poll()
        deadline=time.monotonic()+6
        while self.app.monitoring and time.monotonic()<deadline:
            self.app.update();time.sleep(.005)
        self.assertFalse(self.app.monitoring,self.app.status.get())
        self.assertEqual(self.attempts,[s.time for s in reversed(self.slots)])
        self.assertEqual(peak,1)
        self.assertFalse(self.app.busy)
        self.assertFalse(self.app.submitting)

if __name__=='__main__':unittest.main()
