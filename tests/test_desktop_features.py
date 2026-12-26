import threading
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from policies import BEIJING, SlotPolicy, SubmissionGuard
from scheduling import Plan


def slot(day="2026-12-18", time="19:30-21:00", remaining=2):
    return SimpleNamespace(date=day,time=time,remaining=remaining)


class PolicyTests(unittest.TestCase):
    def test_explicit_only_and_backup_activation(self):
        early, late = slot(time="18:00-19:00"), slot()
        rule=SlotPolicy([early.time,late.time],{early.time:"2026-12-17T15:00"},30)
        before=datetime(2026,12,17,14,59,tzinfo=BEIJING)
        after=before+timedelta(minutes=1)
        self.assertIs(rule.choose([early,late],early.date,{early.time,late.time},moment=before),late)
        self.assertIs(rule.choose([early,late],early.date,{early.time,late.time},moment=after),early)
        self.assertIsNone(rule.choose([early],early.date,{late.time},moment=after))

    def test_exact_cutoff_and_different_entry_day(self):
        rule=SlotPolicy(cutoff_minutes=30)
        moment=datetime(2026,12,18,19,0,tzinfo=BEIJING)
        self.assertFalse(rule.allows(slot(),moment))
        self.assertTrue(rule.allows(slot(day="2026-12-19"),moment))

    def test_unrelated_ordered_slots_fall_back_to_priority(self):
        slots = [slot(time="09:00-10:00"), slot(time="15:00-16:00"), slot(time="20:00-21:00")]
        rule = SlotPolicy(["19:30-21:00", "18:00-19:30"], cutoff_minutes=5)
        moment = datetime(2026, 12, 18, 7, 0, tzinfo=BEIJING)
        times = {s.time for s in slots}
        self.assertEqual(rule.choose(slots, "2026-12-18", times, "latest", moment=moment).time, "20:00-21:00")
        self.assertEqual(rule.choose(slots, "2026-12-18", times, "earliest", moment=moment).time, "09:00-10:00")
        rule_partial = SlotPolicy(["19:30-21:00", "15:00-16:00"], cutoff_minutes=5)
        self.assertEqual(rule_partial.choose(slots, "2026-12-18", times, "latest", moment=moment).time, "15:00-16:00")

    def test_stop_restart_cannot_revive_old_guard(self):
        versions={};event=threading.Event();stopped=set()
        guard=SubmissionGuard(event,slot(),stopped,SlotPolicy(),clock=lambda:datetime(2026,12,17,tzinfo=BEIJING),day_versions=versions)
        self.assertFalse(guard.is_set())
        versions["2026-12-18"]=1
        stopped.clear()
        self.assertTrue(guard.is_set())


class PlanTests(unittest.TestCase):
    def test_once_trigger_minute_ignores_legacy_window_and_completed(self):
        plan=Plan(dict(once="2026-12-18T07:00",window_minutes=15))
        moment=datetime(2026,12,18,7,0,59,tzinfo=BEIJING)
        self.assertNotIn("window_minutes",plan.serialize())
        key,day=plan.due(moment)
        self.assertEqual(day,"2026-12-19")
        self.assertIsNone(plan.due(moment,[key]))
        self.assertIsNone(plan.due(moment+timedelta(seconds=1)))

    def test_weekly_entry_weekday_and_override_across_year(self):
        plan=Plan(dict(mode="weekly",weekdays=[4],entry_offset=1,exceptions={"2027-01-01":False,"2027-01-02":True}))
        rows=plan.occurrences(datetime(2026,12,31,tzinfo=BEIJING),days=3)
        self.assertEqual([day for when,day in rows],["2027-01-02"])

    def test_date_times_override_weekly_rule(self):
        plan=Plan(dict(weekly_rules={"4":{"times":["18:00-19:00"],"rest":False}},exceptions={"2027-01-01":{"times":["19:30-21:00"]}}))
        self.assertEqual(plan.rules_for("2027-01-01")["times"],["19:30-21:00"])

    def test_weekly_does_not_start_late_after_midnight(self):
        plan=Plan(dict(mode="weekly",open_time="23:55",window_minutes=15,entry_offset=1))
        moment=datetime(2027,1,1,0,5,tzinfo=BEIJING)
        self.assertIsNone(plan.due(moment))
        self.assertEqual(plan.next(moment)[1],"2027-01-02")


class DesktopFlowTests(unittest.TestCase):
    def setUp(self):
        from test_gui import WindowTests
        WindowTests.setUp(self)

    def tearDown(self):
        from test_gui import WindowTests
        WindowTests.tearDown(self)

    def test_slow_first_notice_does_not_hold_second_or_booking(self):
        import time
        from unittest.mock import patch
        from test_gui import gui, slot as gui_slot
        entered=threading.Event();release=threading.Event();second=threading.Event();booked=threading.Event()
        self.app.pending=(self.app.hook.get(),"",gui_slot(date="2026-12-18"))
        self.app.notice_queue=[(self.app.hook.get(),"",gui_slot(date="2026-12-19"))]
        def send(hook,secret,value):
            if value.date=="2026-12-18":entered.set();release.wait(3)
            else:second.set()
        try:
            with patch.object(gui,"notify",side_effect=send):
                self.app.send_notices()
                self.assertTrue(entered.wait(1))
                self.assertTrue(second.wait(1))
                self.assertTrue(self.app.work(lambda:booked.set(),lambda result,error:None))
                self.assertTrue(booked.wait(1))
                release.set()
                deadline=time.monotonic()+2
                while self.app.pending and time.monotonic()<deadline:
                    self.app.update();time.sleep(.01)
                self.assertIsNone(self.app.pending)
        finally:release.set()

    def test_same_slot_different_account_notice_not_removed_together(self):
        from dataclasses import replace
        from unittest.mock import patch
        from test_gui import gui,slot as gui_slot,WindowTests
        WindowTests.sync_worker(self)
        first=replace(gui_slot(),notice_owner="account-a")
        second=replace(gui_slot(),notice_owner="account-b")
        self.app.pending=(self.app.hook.get(),"",first)
        self.app.notice_queue=[(self.app.hook.get(),"",second)]
        with patch.object(gui,"notify",side_effect=[gui.SafeError("模拟超时"),None]):self.app.send_notices()
        self.assertEqual(self.app.pending[2].notice_owner,"account-a")
        self.assertEqual(self.app.notice_queue,[])
        self.assertNotEqual(self.app.notice_key(first),self.app.notice_key(second))

    def test_manual_start_discards_old_scheduled_deadline(self):
        from test_gui import WindowTests
        WindowTests.sync_worker(self)
        self.app.run_deadline=datetime(2020,1,1,tzinfo=BEIJING)
        self.app.task_mode="scheduled"
        self.app.client.query.return_value=[]
        self.app.start()
        self.assertTrue(self.app.monitoring)
        self.assertIsNone(self.app.run_deadline)
        self.assertEqual(self.app.task_mode,"monitor")

    def test_long_pause_reconciles_other_client_order_before_submit(self):
        import time
        from pathlib import Path
        from unittest.mock import Mock,patch
        from test_gui import WindowTests,gui,slot as gui_slot
        WindowTests.sync_worker(self)
        client=gui.Booking('fixture','fixture',state_path=Path(self.task_temp.name)/'orders.sqlite3')
        target=gui_slot()
        client.query=Mock(return_value=[target]);client.auto_book=Mock()
        self.app.client=client;self.app.monitoring=True;self.app.target_dates=[target.date]
        self.app.last_poll_clock=(time.time()-3600,time.monotonic()-3600)
        def reconcile(_client, *, progress):
            progress("核对官方订单")
            with client._db() as db:db.execute('INSERT INTO orders VALUES (?,?,?)',(client.account,target.date,'success'))
        with patch.object(self.app.features,'validate_client',side_effect=reconcile) as validate:
            self.app.poll()
        from unittest.mock import ANY
        validate.assert_called_once_with(client, progress=ANY)
        self.assertTrue(callable(validate.call_args.kwargs["progress"]))
        client.query.assert_called_once_with()
        self.assertEqual(client.day_state(target.date),"success")
        client.auto_book.assert_not_called()

    def test_validate_client_skips_zero_slot_days_in_two_day_mode(self):
        from pathlib import Path
        from unittest.mock import Mock, patch
        from test_gui import gui
        client = gui.Booking('fixture', 'fixture', state_path=Path(self.task_temp.name) / 'zero-day.sqlite3', multi=True)
        client.reconcile_monitor = Mock(return_value=Mock(snapshot=Mock(complete=True)))
        self.app.client = client
        self.app.monitoring = True
        self.app.target_dates = ['2026-12-20', '2026-12-19']
        self.app.features.shared_times.set(False)
        self.app.features.day_times = {
            '2026-12-19': {'times': [], 'priority': 'latest'},
            '2026-12-20': {'times': ['19:00-20:00'], 'priority': 'latest'},
        }
        self.app._refresh_active_target_days()
        with patch('identity.IdentityManager.validate', return_value=Mock(state='valid')):
            self.app.features.validate_client(client)
        kwargs = client.reconcile_monitor.call_args.kwargs
        self.assertEqual(kwargs['target_days'], ('2026-12-20',))
        self.assertTrue(kwargs['scope_current_sport'])
        self.assertEqual(kwargs['recent_order_limit'], self.app.recent_order_limit)

    def test_plan_rest_and_empty_times_skip_without_stopping_tick(self):
        from unittest.mock import patch
        import scheduling
        moment=datetime(2026,12,18,7,tzinfo=BEIJING)
        for rules in ({'rest':True},{'times':[]}):
            with self.subTest(rules=rules):
                plan=Plan(dict(enabled=True,once='2026-12-18T07:00',exceptions={'2026-12-19':rules}))
                self.app.features.plan=plan
                self.app.features.completed_plans.clear()
                key=plan.occurrences(moment)[0][0].isoformat()
                self.app.features.preflight_done.add(key)
                with patch('desktop_features.now',return_value=moment),patch.object(scheduling,'now',return_value=moment),patch.object(self.app,'after',return_value='next') as timer,patch.object(self.app,'start') as start:
                    self.app.features.tick()
                start.assert_not_called()
                timer.assert_called_once_with(1000,self.app.features.tick)
                self.assertIn(key,self.app.features.completed_plans)

    def test_poll_dispatches_booking_before_render(self):
        from unittest.mock import patch
        from test_gui import WindowTests,slot as gui_slot
        WindowTests.sync_worker(self)
        target=gui_slot();calls=[]
        self.app.monitoring=True;self.app.target_dates=[target.date]
        self.app.client.query.return_value=[target]
        with patch.object(self.app,'automatic',side_effect=lambda *_:calls.append('booking')),patch.object(self.app,'render',side_effect=lambda:calls.append('render')):
            self.app.poll()
        self.assertEqual(calls,['booking','render'])

    def test_running_same_session_validation_keeps_task(self):
        from unittest.mock import patch
        self.app.monitoring=True
        self.app.loaded_session=('fixture-session','fixture-user')
        generation=self.app.generation
        with patch.object(self.app,'storage_load',return_value={'sid':'fixture-session','uid':'fixture-user'}),patch.object(self.app,'stop') as stop,patch.object(self.app,'start') as start:
            self.app.features.session_changed()
        stop.assert_not_called();start.assert_not_called()
        self.assertTrue(self.app.monitoring)
        self.assertEqual(self.app.generation,generation)

    def test_default_once_time_uses_next_future_open_time(self):
        from unittest.mock import patch
        self.app.features.plan = Plan({'open_time': '07:00'})
        with patch('desktop_features.now', return_value=datetime(2026, 12, 24, 6, 30, tzinfo=BEIJING)):
            self.assertEqual(self.app.features._default_once_time(), '2026-12-24T07:00')
        with patch('desktop_features.now', return_value=datetime(2026, 12, 24, 12, 30, tzinfo=BEIJING)):
            self.assertEqual(self.app.features._default_once_time(), '2026-12-25T07:00')

    def test_roll_dates_preserves_tomorrow_first_and_skips_redundant_snapshot(self):
        from unittest.mock import patch
        self.app.task_mode = 'monitor'
        self.app.both_days.set(True)
        self.app.features.continuous.set(True)
        self.app.features.tomorrow_first.set(True)
        self.app.target_dates = ['2026-12-27', '2026-12-26']
        with patch('desktop_features.now', return_value=datetime(2026, 12, 26, 7, 0, tzinfo=BEIJING)), \
                patch.object(self.app.features, 'snapshot') as snapshot:
            self.app.features.roll_dates()
        self.assertEqual(self.app.target_dates, ['2026-12-27', '2026-12-26'])
        snapshot.assert_not_called()
        with patch('desktop_features.now', return_value=datetime(2026, 12, 27, 0, 1, tzinfo=BEIJING)), \
                patch.object(self.app.features, 'snapshot') as snapshot:
            self.app.features.roll_dates()
        self.assertEqual(self.app.target_dates, ['2026-12-28', '2026-12-27'])
        snapshot.assert_called_once()


if __name__=="__main__":unittest.main()
