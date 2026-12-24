"""The desktop test switch authorizes new runs across booking modules."""
from unittest.mock import Mock, patch
import unittest
from pathlib import Path
import test_gui as fixture
from booking import Booking
from datetime import timedelta
from policies import now

gui = fixture.gui

class TestModeAppTests(unittest.TestCase):
    setUp = fixture.WindowTests.setUp
    tearDown = fixture.WindowTests.tearDown

    def test_default_off_atomic_validation_and_minutes_saved(self):
        a = self.app
        self.assertFalse(a.test_mode)
        self.assertEqual(a.test_minutes, 1)
        a.set_test_mode(True, 0)
        self.assertTrue(a.test_mode)
        self.assertEqual(a.test_minutes, 0)
        self.assertEqual(gui.save.call_args.args[1]['test_minutes'], 0)
        a.set_test_mode(True, 4)
        self.assertTrue(a.test_mode)
        self.assertEqual(a.test_minutes, 4)
        self.assertEqual(gui.save.call_args.args[1]['test_minutes'], 4)
        self.assertNotIn('test_mode', gui.save.call_args.args[1])
        for value in (-1, 1441, True, 1.5, '3', None):
            with self.assertRaises(gui.SafeError):
                a.set_test_mode(False, value)
            self.assertTrue(a.test_mode)
        a.monitoring = True
        with self.assertRaises(gui.SafeError):
            a.set_test_mode(False, 3)

    def test_scheduled_run_keeps_entry_rule_and_test_delay(self):
        a = self.app
        a.set_test_mode(True, 2)
        day = (now().date() + timedelta(days=1)).isoformat()
        rule = {"times": ["18:00-19:00"], "priority":"latest"}
        a.features.notifications.set(False)
        with patch.object(a, "work"), patch.object(a, "storage_save") as save:
            a.start(context={"mode":"scheduled", "entry":day, "rules":rule})
            self.assertTrue(a.monitoring)
            self.assertEqual((a.task_mode,a.target_dates,a.scheduled_rule,a._run_test_minutes), ("scheduled",[day],rule,2))
            self.assertTrue(save.call_args.args[1]["test_run"])

    def test_old_pending_blocks_new_run_and_stop_preserves_pending(self):
        a = self.app
        a.client.account = 'isolated'
        a.test_cancellations = Mock()
        a.test_cancellations.has_pending.return_value = True
        a.start()
        self.assertFalse(a.monitoring)
        self.assertIn('测试订单', a.status.get())
        a.stop()
        a.test_cancellations.process_due.assert_not_called()
        a.test_cancellations.register.assert_not_called()

    def test_success_inflight_after_stop_registers_captured_delay_and_token(self):
        a = self.app
        client = Booking('synthetic', 'isolated', state_path=Path(self.task_temp.name)/'test.db', multi=True)
        client.auto_book = Mock()
        a.client = client
        a.monitor_start_var.set("00:00")
        a._run_test_minutes = 4
        a.monitoring = True
        a.test_cancellations = Mock()
        a.features.orders.refresh = Mock()
        a.features.notify_success = Mock()
        a.features.notifications.set(False)
        a.features.plan.enabled = True
        a.solver = Mock()
        token = {'synthetic': True}
        a.test_cancellations.prepare.return_value = token
        callbacks = []
        a.work = lambda work, done: callbacks.append((work, done)) or True
        tomorrow = (now().date() + timedelta(days=1)).isoformat()
        a.automatic(fixture.slot(date=tomorrow), a.generation)
        callbacks[0][0]()
        a.stop(manual=False, pause_plan=False)
        callbacks[0][1](None, None)
        a.test_cancellations.register.assert_called_once_with(client, unittest.mock.ANY, 4, token=token)
        self.assertTrue(a.features.plan.enabled)
        self.assertFalse(a.monitoring)

    def test_stop_sets_cancellation_before_notification_or_persistence(self):
        a = self.app
        a.monitoring = True
        a.features.plan.enabled = True
        generation = a.generation
        def check(*args, **kw):
            self.assertTrue(a.cancel_event.is_set())
            self.assertFalse(a.monitoring)
            self.assertEqual(a.generation, generation + 1)
        a.features.event = Mock(side_effect=check)
        a.persist = Mock(side_effect=check)
        a.features.snapshot = Mock(side_effect=check)
        a.stop()
        a.features.event.assert_called_once()
        a.persist.assert_called_once()

    def test_restart_does_not_resume_test_as_normal_booking(self):
        a = self.app
        a.runtime = Mock(settings={'auto_book_on_launch': True})
        a.client.account = 'isolated'
        a.storage_load = Mock(return_value={'mode': 'test', 'stopped': False, 'dates': [a.date.get()]})
        a.features.restore()
        self.assertFalse(a.monitoring)
        self.assertIn('测试预约', a.features.plan_status.get())
        a.refresh = lambda done=None: done(a.slots, None)
        with patch.object(a, 'start') as start:
            a._initial_refresh(a.client, a.generation)
            start.assert_not_called()
        self.assertIn('测试预约', a.status.get())

    def test_due_cancel_runs_after_stop_and_keeps_shutdown_informed(self):
        a = self.app
        a.client = Booking('synthetic', 'isolated', state_path=Path(self.task_temp.name)/'tick.db', multi=True)
        a.test_cancellations = Mock()
        a.test_cancellations.next_action.return_value = True
        a.test_cancellations.snapshot.return_value = {'pending': 1, 'status': '等待核对取消'}
        fixture.WindowTests.sync_worker(self)
        a.test_mode_tick()
        a.test_cancellations.process_due.assert_called_once_with(a.client)
        self.assertFalse(a.submitting)
        self.assertEqual(a.status.get(), '等待核对取消')

    def test_cancel_cleanup_runs_in_worker_and_restores_controls_without_history_refresh(self):
        a=self.app
        a.client=Booking('synthetic','isolated',state_path=Path(self.task_temp.name)/'cleanup.db',multi=True)
        a.client.release_test_order=Mock(return_value=True)
        a.test_cancellations=Mock()
        a.test_cancellations.next_action.return_value=True
        a.test_cancellations.snapshot.return_value={'pending':0,'status':''}
        a.test_cancellations.process_due.return_value=dict(status='',confirmed_cancellations=[])
        jobs=[]
        a.work=lambda work,done: jobs.append((work,done)) or True
        with patch.object(a.features.orders,'refresh') as refresh:
            a.test_mode_tick()
            self.assertTrue(a._test_processing)
            self.assertTrue(a.submitting)
            a.test_cancellations.process_due.assert_not_called()
            result=jobs[0][0]()
            jobs[0][1](result,None)
            self.assertFalse(a.submitting)
            self.assertFalse(a._test_processing)
            refresh.assert_not_called()
            self.assertIn('处理完成',a.status.get())

    def test_cancel_worker_errors_or_rejection_restore_submitting(self):
        a=self.app
        a.client=Booking('synthetic','isolated',state_path=Path(self.task_temp.name)/'cleanup.db',multi=True)
        a.test_cancellations=Mock()
        a.test_cancellations.next_action.return_value=True
        a.test_cancellations.snapshot.return_value={'pending':1,'status':'核对中'}
        a.work=lambda work,done: False
        a.test_mode_tick()
        self.assertFalse(a.submitting)
        self.assertFalse(a._test_processing)
        self.assertIn('尚未开始',a.status.get())
        def failing(work,done):
            raise RuntimeError('worker failure')
        a.work=failing
        a.test_mode_tick()
        self.assertFalse(a.submitting)
        self.assertFalse(a._test_processing)

    def test_cleanup_failure_preserves_local_skip_state_and_uses_safe_status(self):
        a=self.app
        a.client=Booking('synthetic','isolated',state_path=Path(self.task_temp.name)/'cleanup.db',multi=True)
        a.client.release_test_order=Mock(side_effect=RuntimeError('private endpoint or credentials'))
        a.test_cancellations=Mock()
        a.test_cancellations.next_action.return_value=True
        a.test_cancellations.snapshot.return_value={'pending':0,'status':''}
        entry=dict(order_id='12',date='2099-01-01',time='12:00-13:00',stadium_id='14',venue_id='12',area_id='35')
        a.completed_dates={entry['date']}
        a.slot_locks={entry['date']:{entry['time']:'success'}}
        a.test_cancellations.process_due.return_value=dict(status='',confirmed_cancellations=[entry])
        fixture.WindowTests.sync_worker(self)
        a.test_mode_tick()
        self.assertFalse(a.submitting)
        self.assertFalse(a._test_processing)
        self.assertIn(entry['date'],a.completed_dates)
        self.assertEqual(a.slot_locks[entry['date']][entry['time']],'success')
        self.assertIn('本地防重待核对',a.status.get())
        self.assertNotIn('credentials',a.status.get())

    def test_stop_and_refresh_clear_stale_slot_lock_after_test_release_while_monitoring(self):
        a=self.app
        a.client=Booking('synthetic','isolated',state_path=Path(self.task_temp.name)/'released.db',multi=True)
        a.monitoring=True
        a.slot_locks={'2026-12-20':{'19:00-20:00':'success'}}
        a.stop(manual=True)
        self.assertEqual(a.slot_locks, {})
        a.slot_locks={'2026-12-20':{'19:00-20:00':'success'}}
        a.refreshed([fixture.slot(date='2026-12-20',time='19:00-20:00',remaining=1)], None)
        self.assertEqual(a.slot_locks, {})

if __name__ == '__main__':
    unittest.main()
