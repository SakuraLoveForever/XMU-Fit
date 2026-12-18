"""Stop during reads keeps the worker serial and queues one explicit next action."""
import threading
import time
import unittest
from unittest.mock import Mock, patch

import test_gui as gui
from booking import Booking, Cancelled


class StopQueueTests(unittest.TestCase):
    setUp = gui.WindowTests.setUp
    tearDown = gui.WindowTests.tearDown

    def pump(self, check):
        end=time.monotonic()+4
        while not check() and time.monotonic()<end:
            self.app.update()
            time.sleep(.01)
        self.assertTrue(check(),self.app.status.get())

    def block_read(self):
        self.release=threading.Event()
        self.addCleanup(self.release.set)
        self.app.features.prewarm.set(False)
        self.app.features.notifications.set(False)
        self.app.monitoring=True
        self.app.work(lambda:self.release.wait(3),lambda result,error:None)
        self.app.stop()
        self.assertTrue(self.app.draining)
        self.assertTrue(self.app.busy)
        self.assertFalse(self.app.submitting)

    def test_refresh_runs_once_after_old_worker_releases(self):
        self.block_read()
        a=self.app
        a.client.query.return_value=[]
        for _ in range(3):a.refresh()
        self.assertEqual(a.queued_action,'refresh')
        a.client.query.assert_not_called()
        self.release.set()
        self.pump(lambda:not a.busy and not a.draining)
        a.client.query.assert_called_once()
        self.assertEqual(a.queued_action,'')

    def test_restart_waits_then_uses_original_start_once(self):
        self.block_read()
        a=self.app
        a.monitor_start_var.set("00:00")  # Exercise immediate restart even before 07:00.
        a.poll=Mock()
        a.start();a.start()
        self.assertEqual(a.queued_action,'start')
        self.assertFalse(a.monitoring)
        self.release.set()
        self.pump(lambda:a.poll.called)
        a.poll.assert_called_once()
        self.assertTrue(a.monitoring)
        self.assertFalse(a.draining)

    def test_second_stop_cancels_pending(self):
        self.block_read()
        a=self.app
        a.start();a.stop()
        self.assertEqual(a.queued_action,'')
        self.release.set()
        self.pump(lambda:not a.busy)
        self.assertFalse(a.monitoring)
        a.client.query.assert_not_called()

    def test_account_replacement_invalidates_pending(self):
        self.block_read()
        a=self.app
        a.refresh()
        old=a.client
        a.client=Mock()
        self.release.set()
        self.pump(lambda:not a.busy)
        old.query.assert_not_called()
        a.client.query.assert_not_called()
        self.assertEqual(a.queued_action,'')

    def test_inflight_submission_never_queues(self):
        a=self.app
        a.monitoring=True;a.busy=True;a.submitting=True
        a.stop()
        a.refresh();a.start()
        self.assertFalse(a.draining)
        self.assertEqual(a.queued_action,'')
        self.assertTrue(a.submitting)
        a.busy=False;a.submitting=False

    def test_stop_interrupts_page_and_detail_boundary(self):
        a=self.app
        a.monitoring=True
        progress=a.monitor_progress(a.generation,a.client,a.cancel_event)
        progress('first')
        a.stop()
        with self.assertRaises(Cancelled):progress('next page')

    def test_poll_recheck_passes_cancellation_progress(self):
        a=self.app
        a.features.prewarm.set(False)
        client=Booking('fake','queue',state_path=self.task_temp.name+'/orders.db')
        a.client=client
        a.monitor_start_var.set("00:00")
        a.monitoring=True;a.network_failures=1
        a.features.validate_client=Mock(side_effect=lambda c,progress: (a.stop(),progress('next detail')))
        a.poll()
        self.pump(lambda:not a.busy)
        self.assertTrue(a.features.validate_client.called)
        self.assertFalse(a.monitoring)
        self.assertFalse(a.draining)

    def test_reconciliation_stops_before_next_page_and_next_detail(self):
        from test_orders import raw, api_for
        for stage in ("page", "detail"):
            with self.subTest(stage=stage):
                a=self.app
                a.features.prewarm.set(False)
                client=Booking('fake','queue-'+stage,state_path=self.task_temp.name+'/'+stage+'.db')
                client.api=api_for([[raw('one'),raw('two')],[]])
                entered=threading.Event();release=threading.Event()
                if stage=="page":
                    def page(*args, **kwargs):
                        entered.set();release.wait(3)
                        return {"status":1,"data":[raw('one'),raw('two')]}
                    client.api.my_subscribe.side_effect=page
                else:
                    def detail(*args, **kwargs):
                        entered.set();release.wait(3)
                        return {"status":1,"data":{"details":[{}]}}
                    client.api.order_details.side_effect=detail
                a.client=client;a.monitoring=True
                a.cancel_event=threading.Event()
                check=a.monitor_progress(a.generation,client,a.cancel_event)
                completed=[]
                a.work(lambda:client.reconcile_monitor(check),lambda result,error:completed.append(error))
                self.pump(entered.is_set)
                a.stop();release.set()
                self.pump(lambda:not a.busy)
                self.assertIsInstance(completed[0],Cancelled)
                self.assertFalse(a.draining)
                self.assertEqual(client.api.my_subscribe.call_count,1 if stage=="page" else 2)
                self.assertEqual(client.api.order_details.call_count,0 if stage=="page" else 1)
