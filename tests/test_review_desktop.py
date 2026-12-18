"""Review-2 regressions using real Tk, fake APIs and temporary stores."""
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
import threading
import time
import unittest
from unittest.mock import Mock,patch
import test_gui as fixtures
from policies import now
from scheduling import Plan
from xdty_booking.core.models import IntervalResponse


class ReviewDesktopTests(unittest.TestCase):
    def setUp(self):fixtures.WindowTests.setUp(self)
    def tearDown(self):fixtures.WindowTests.tearDown(self)

    def test_future_plan_holds_power_and_disable_releases(self):
        power=Mock()
        self.app.runtime=SimpleNamespace(set_active=lambda active,summary:power(active),settings={'prevent_sleep':True})
        self.app.features.plan=Plan({'enabled':True,'once':(now()+timedelta(hours=1)).isoformat()})
        self.app.controls()
        power.assert_called_with(True)
        self.app.features.disable_plan()
        power.assert_called_with(False)

    def test_missed_once_recorded_once_and_restored_dedup(self):
        moment=now()
        plan=Plan({'enabled':True,'once':(moment-timedelta(minutes=16)).isoformat(),'window_minutes':15})
        self.app.features.plan=plan
        storage={}
        self.app.storage_save=lambda name,data:storage.__setitem__(name,data)
        with patch('desktop_features.now',return_value=moment),patch('scheduling.now',return_value=moment),patch.object(self.app.features,'event') as event,patch.object(self.app,'after',return_value='timer'):
            self.app.features.tick()
            self.app.features.completed_plans=set(storage.get('task_snapshot',{}).get('completed_plans',[]))
            self.app.features.tick()
        self.assertEqual([c.args[0] for c in event.call_args_list],['missed_plan'])
        self.assertEqual(len(self.app.features.completed_plans),1)

    def test_worker_query_records_telemetry_without_waiting_for_busy_tk(self):
        client=fixtures.gui.Booking('fixture','fixture',state_path=Path(self.task_temp.name)/'orders.db')
        client.api=Mock();client.api.get_intervals.return_value=IntervalResponse(1,'ok','14',[],[])
        self.app.client=client
        self.app.features.stats_enabled.set(True)
        client.observer=self.app.features.observe
        done=threading.Event();result={}
        def query():
            start=time.perf_counter();client.query();result['ms']=(time.perf_counter()-start)*1000;done.set()
        worker=threading.Thread(target=query)
        def busy():
            worker.start()
            result['finished_busy']=done.wait(.3)
            # Continue monopolizing Tk even after the fast query completes.
            if result['finished_busy']:time.sleep(.3)
            self.app.after(25,self.app.quit)
        self.app.after(0,busy);self.app.mainloop();worker.join(2)
        self.assertTrue(result.get('finished_busy'),result)
        self.assertLess(result['ms'],150,result)
        store=self.app.features.get_store()
        store.ready.wait(2);store.queue.join()
        details=store.details(account=client.account)
        self.assertIsNotNone(details['response_ms'])
        self.assertGreaterEqual(details['response_ms'],0)
        import json
        Path('validation/review-2-observer-fixed.json').write_text(json.dumps(dict(result,telemetry_response_ms=details['response_ms']),indent=2),encoding='utf-8')

    def test_statistics_toggle_and_captured_account_survive_account_switch(self):
        store=self.app.features.get_store()
        self.app.features.stats_enabled.set(True)
        first=SimpleNamespace(account='first-account');second=SimpleNamespace(account='second-account')
        observer=self.app.features.observer_for(first)
        self.app.client=second
        worker=threading.Thread(target=lambda:observer({'event_id':'first-query','elapsed_ms':3}))
        worker.start();worker.join(1)
        self.app.features.stats_enabled.set(False)
        worker=threading.Thread(target=lambda:observer({'event_id':'ignored-after-off','elapsed_ms':100}))
        worker.start();worker.join(1)
        store.ready.wait(1);store.queue.join()
        self.assertEqual(store.details(account='first-account')['response_ms'],3)
        self.assertIsNone(store.details(account='second-account')['response_ms'])

    def test_expiry_merge_preserves_stopped_task_and_auto_resume_refuses(self):
        moment=now()
        self.app.features.plan=Plan({'enabled':True,'once':(moment-timedelta(hours=1)).isoformat()})
        stopped={'stopped':True,'account':'synthetic-account','dates':[moment.date().isoformat()]}
        storage={'task_snapshot':stopped}
        self.app.storage_load=lambda name:storage.get(name,{})
        self.app.storage_save=lambda name,value:storage.__setitem__(name,value)
        with patch.object(self.app.features,'event'):
            self.app.features.expire_plans()
        self.assertTrue(storage['task_snapshot']['stopped'])
        self.assertEqual(storage['task_snapshot']['dates'],stopped['dates'])
        with patch.object(self.app,'start') as start:self.app.features.restore()
        start.assert_not_called()

    def test_weekly_midnight_expiry_and_boundary(self):
        moment=now().replace(hour=23,minute=59,second=59,microsecond=0)
        plan=Plan({'mode':'weekly','open_time':'23:59','authorized_at':moment.replace(second=0).isoformat(),'enabled':True})
        self.assertEqual(plan.expired(moment),[])
        expired=plan.expired(moment+timedelta(seconds=1))
        self.assertEqual(len(expired),1)
        self.assertEqual(expired[0][1],(moment.date()+timedelta(days=1)).isoformat())
        self.assertEqual(plan.expired(moment+timedelta(seconds=1),[expired[0][0].isoformat()]),[])

    def test_manual_stop_waiting_plan_releases_power_and_does_not_restart(self):
        active=Mock()
        self.app.runtime=SimpleNamespace(set_active=active)
        self.app.features.plan=Plan({'enabled':True,'once':(now()+timedelta(minutes=5)).isoformat()})
        self.app.controls();self.assertTrue(active.call_args.args[0])
        self.app.stop()
        self.assertFalse(self.app.features.plan.enabled)
        self.assertFalse(active.call_args.args[0])
        with patch.object(self.app,'start') as start,patch.object(self.app,'after',return_value='next'):
            self.app.features.tick()
        start.assert_not_called()

    def test_distant_weekly_date_exception_is_still_authorized_work(self):
        entry=(now()+timedelta(days=20)).date().isoformat()
        self.app.features.plan=Plan({'enabled':True,'mode':'weekly','weekdays':[],'exceptions':{entry:{'rest':False,'times':['19:30-21:00']}}})
        runtime=Mock();self.app.runtime=runtime
        self.app.controls()
        self.assertTrue(runtime.set_active.call_args.args[0])
        self.assertIn('等待计划',runtime.set_active.call_args.args[1])


if __name__=='__main__':unittest.main()
