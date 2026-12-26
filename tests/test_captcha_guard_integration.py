"""Actual App.automatic + Booking.auto_book; only school API/model/clock replaced."""
from datetime import datetime
from pathlib import Path
import _tkinter
import threading
import time
import unittest
from unittest.mock import Mock,patch
import test_gui as fixtures
from policies import BEIJING,SubmissionGuard,SlotPolicy
from xdty_booking.core.models import SlotItem,TimeSlotGroup,IntervalResponse


class Clock(datetime):
    moment=datetime(2026,12,18,18,0,tzinfo=BEIJING)
    @classmethod
    def now(cls,tz=None):return cls.moment if tz else cls.moment.replace(tzinfo=None)


class GuardWaitTests(unittest.TestCase):
    def guard(self,event=None,stopped=None,versions=None):
        return SubmissionGuard(event or threading.Event(),fixtures.slot(),stopped if stopped is not None else set(),SlotPolicy(),clock=lambda:datetime(2026,12,18,18,tzinfo=BEIJING),day_versions=versions)

    def test_zero_negative_and_bounded_timeout(self):
        guard=self.guard()
        self.assertFalse(guard.wait(0));self.assertFalse(guard.wait(-1))
        began=time.monotonic();self.assertFalse(guard.wait(.05))
        self.assertGreaterEqual(time.monotonic()-began,.04)
        guard.set();self.assertTrue(guard.wait(0))

    def test_none_wait_wakes_on_global_event(self):
        guard=self.guard();timer=threading.Timer(.04,guard.set)
        timer.start()
        try:self.assertTrue(guard.wait(None))
        finally:timer.join(1)

    def test_none_wait_observes_local_version_without_global_event(self):
        versions={};event=threading.Event();guard=self.guard(event=event,versions=versions)
        timer=threading.Timer(.04,lambda:versions.__setitem__('2026-12-18',1))
        timer.start()
        try:self.assertTrue(guard.wait(None));self.assertFalse(event.is_set())
        finally:timer.join(1)


class CaptchaGuardIntegrationTests(unittest.TestCase):
    def setUp(self):
        fixtures.WindowTests.setUp(self)
        Clock.moment=datetime(2026,12,18,18,0,tzinfo=BEIJING)
        self.clock_patch=patch('policies.datetime',Clock);self.clock_patch.start()
        self.no_network=patch('requests.sessions.Session.request',side_effect=AssertionError('Synthetic APIs only'));self.no_network.start()
        self.client=fixtures.gui.Booking('fixture','captcha-fixture',state_path=Path(self.task_temp.name)/'orders.db')
        self.client.api=Mock()
        groups=[]
        for day in ('2026-12-18','2026-12-19'):
            raw=SlotItem('67',day,'爱秋体育馆健身房','fixture-interval',0,1,10,'available',is_lock=1)
            groups.append(TimeSlotGroup('19:30-21:00','19:30','21:00',day,'5','周五',[raw]))
        self.client.api.get_intervals.return_value=IntervalResponse(1,'ok','14',[],groups)
        self.client.api.choose_verify.return_value={'status':1}
        self.client.api.add_order.return_value={'status':1}
        self.images=[]
        def image():
            value=b'\x89PNG\r\n\x1a\n'+str(len(self.images)).encode();self.images.append(value);return value
        self.client.api.get_captcha.side_effect=image
        self.app.client=self.client;self.app.slots=self.client.query();self.app.monitoring=True
        self.app.target_dates=[self.app.slots[0].date];self.app.target_date=self.app.slots[0].date
        self.app.features.notifications.set(False)
        self.app.solver=Mock();self.app.solver.solve.return_value='AB12'
        self.errors=[]
        self.error_patch=patch.object(self.app,'failed',side_effect=lambda error:self.errors.append(error));self.error_patch.start()

    def tearDown(self):
        self.app.stop();self.pump(lambda:not self.app.busy and not self.app.submitting)
        self.error_patch.stop();self.no_network.stop();self.clock_patch.stop()
        fixtures.WindowTests.tearDown(self)

    def pump(self,predicate,timeout=4):
        until=time.monotonic()+timeout
        # App._drain uses after() to deliver the real worker result on Tk's thread.
        # Process one timer/idle event at a time so native macOS window events
        # cannot trap update() before the timeout or predicate is checked again.
        events=_tkinter.TIMER_EVENTS|_tkinter.IDLE_EVENTS|_tkinter.DONT_WAIT
        while not predicate() and time.monotonic()<until:
            self.app.tk.dooneevent(events)
            time.sleep(.005)
        self.assertTrue(predicate(),self.app.status.get())

    def test_pump_delivers_real_worker_completion_without_native_update(self):
        done=Mock()
        with patch.object(self.app,'update',side_effect=AssertionError('native update must not run')):
            self.assertTrue(self.app.work(lambda:'synthetic-result',done))
            self.pump(lambda:not self.app.busy)
        done.assert_called_once_with('synthetic-result',None)

    def test_invalid_first_ocr_gets_fresh_image_and_succeeds(self):
        self.app.solver.solve.side_effect=['?','AB12']
        self.app.automatic(self.app.slots[0],self.app.generation)
        self.pump(lambda:not self.app.busy and not self.app.submitting)
        self.assertEqual(self.errors,[])
        self.assertEqual(len(self.images),2);self.assertNotEqual(*self.images)
        self.client.api.add_order.assert_called_once()
        self.assertEqual(self.client.day_state(self.app.target_date),'success')

    def test_school_rejected_captcha_gets_fresh_image(self):
        self.client.api.add_order.side_effect=[{'status':0,'info':'验证码错误'},{'status':1}]
        self.app.automatic(self.app.slots[0],self.app.generation)
        self.pump(lambda:not self.app.busy and not self.app.submitting)
        self.assertEqual(self.errors,[]);self.assertEqual(len(self.images),2)
        self.assertEqual(self.client.api.add_order.call_count,2)

    def test_three_invalid_codes_continue_to_other_day(self):
        self.app.target_dates=[value.date for value in self.app.slots]
        self.app.solver.solve.side_effect=['?','?','?','AB12']
        self.app.automatic(self.app.slots[0],self.app.generation)
        self.pump(lambda:self.client.day_state(self.app.slots[1].date)=='success' and not self.app.submitting)
        self.assertEqual(self.errors,[]);self.assertEqual(len(self.images),4)
        self.assertEqual(self.client.api.add_order.call_args.kwargs['date'],self.app.slots[1].date)
        self.assertTrue(self.app.monitoring)

    def test_global_stop_during_retry_wait_prevents_new_prepare(self):
        self.app.solver.solve.return_value='?'
        self.app.automatic(self.app.slots[0],self.app.generation)
        self.pump(lambda:self.app.solver.solve.call_count==1)
        time.sleep(.05);self.assertTrue(self.app.submitting)
        self.app.stop();self.assertTrue(self.app.submitting)
        self.pump(lambda:not self.app.busy and not self.app.submitting)
        self.assertEqual(len(self.images),1);self.client.api.add_order.assert_not_called()

    def test_stop_resume_old_guard_during_wait_never_revives(self):
        self.app.solver.solve.return_value='?'
        day=self.app.slots[0].date
        waiting=threading.Event();release=threading.Event()
        original_wait=self.app.cancel_event.wait
        def synchronized_wait(timeout=None):
            # Stop/resume while the real guard is inside its cancellation wait.
            # Event synchronization keeps this boundary independent of Tk latency.
            waiting.set()
            if not release.wait(4):raise AssertionError('stop/resume did not release guard wait')
            return original_wait(timeout)
        with patch.object(self.app.cancel_event,'wait',side_effect=synchronized_wait):
            try:
                self.app.automatic(self.app.slots[0],self.app.generation)
                self.pump(waiting.is_set)
                self.assertEqual(self.app.solver.solve.call_count,1)
                self.app.stop_day(day);self.app.resume_day(day)
                self.assertTrue(self.app.submitting)
            finally:release.set()
            self.pump(lambda:not self.app.busy and not self.app.submitting)
        self.assertEqual(len(self.images),1);self.client.api.add_order.assert_not_called()

    def test_cutoff_during_wait_prevents_next_prepare(self):
        self.app.features.policy=SlotPolicy(cutoff_minutes=30)
        Clock.moment=datetime(2026,12,18,18,59,59,tzinfo=BEIJING)
        self.app.solver.solve.return_value='?'
        self.app.automatic(self.app.slots[0],self.app.generation)
        self.pump(lambda:self.app.solver.solve.call_count==1)
        time.sleep(.05);Clock.moment=datetime(2026,12,18,19,0,tzinfo=BEIJING)
        self.pump(lambda:not self.app.busy and not self.app.submitting)
        self.assertEqual(len(self.images),1);self.client.api.add_order.assert_not_called()


if __name__=='__main__':unittest.main()
