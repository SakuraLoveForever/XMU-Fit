"""Synthetic hidden-Tk badminton task limits, with actual Booking/SQLite."""
from dataclasses import replace
from datetime import date,timedelta
import unittest
from unittest.mock import Mock,patch
import test_multi_monitor as fixture
from booking import RetryLater

class BadmintonTaskTests(unittest.TestCase):
    def setUp(self):
        fixture.MultiMonitorTests.setUp(self)
        self.app.settings.pop("daily_limits",None)
        self.b.use_court({**self.b.court,'category_id':'3','project_name':'羽毛球','badminton_mode':'time'})
        self.slots[:]=[replace(s,category_id='3',project='羽毛球') for s in self.slots]
        self.app.features.validate_client=Mock()
        self.app.storage_save=Mock()

    def tearDown(self):
        fixture.MultiMonitorTests.tearDown(self)

    def test_time_mode_only_one_today_even_continuous(self):
        self.app.features.continuous.set(True)
        self.app.poll()
        self.assertEqual(self.attempts,[self.slots[-1].time])
        self.assertTrue(self.app.monitoring)
        self.assertIsNotNone(self.app.timer)
        self.assertIn(self.day,self.app.completed_dates)
        self.assertEqual(self.app.features.notify_success.call_count,1)

    def test_court_mode_unchecked_all_times(self):
        self.b.court['badminton_mode']='court'
        self.app.selection.times=set()
        self.app.features.day_times={self.day:{'times':[],'priority':'earliest'}}
        self.app.poll()
        self.assertEqual(self.attempts,[self.slots[0].time])
        self.assertFalse(self.app.monitoring)

    def test_failed_time_can_try_another_until_one_success(self):
        self.errors[self.slots[-1].time]=RetryLater('synthetic capacity change')
        self.app.poll()
        self.assertEqual(self.attempts,[self.slots[-1].time,self.slots[1].time])
        self.assertFalse(self.app.monitoring)
        self.assertEqual(self.app.features.notify_success.call_count,1)

    def test_two_days_one_each(self):
        nextday=(date.fromisoformat(self.day)+timedelta(days=1)).isoformat()
        self.slots.append(replace(self.slots[-1],date=nextday))
        self.app.target_dates=[self.day,nextday]
        self.app.poll()
        self.assertEqual(len(self.attempts),2)
        self.assertEqual(self.app.features.notify_success.call_count,2)
        self.assertFalse(self.app.monitoring)

    def test_unknown_other_target_day_stops_only_that_day(self):
        nextday=(date.fromisoformat(self.day)+timedelta(days=1)).isoformat()
        unknown=replace(self.slots[0],date=nextday)
        self.app.target_dates=[self.day,nextday]
        with self.b._db() as db:self.b._journal_attempt(db,unknown,'synthetic-unknown')
        self.app.poll()
        self.assertEqual(self.attempts,[self.slots[-1].time])
        self.assertFalse(self.app.monitoring)
        self.assertIn(nextday,self.app.features.stopped)
        self.assertNotIn(nextday,self.app.completed_dates)
        self.assertIn(self.day,self.app.completed_dates)
        self.assertEqual(self.app.features.notify_success.call_count,1)

    def test_inflight_unknown_stops_only_its_day(self):
        from booking import SafeError
        nextday=(date.fromisoformat(self.day)+timedelta(days=1)).isoformat()
        self.slots.append(replace(self.slots[-1],date=nextday))
        self.app.target_dates=[self.day,nextday]
        def uncertain(slot,*args):
            if slot.date==self.day:
                self.attempts.append(slot.time)
                with self.b._db() as db:self.b._journal_attempt(db,slot,'synthetic-unknown')
                raise SafeError('提交结果未知，请核对')
            self.book(slot)
        self.b.auto_book.side_effect=uncertain
        self.app.poll()
        self.assertEqual(len(self.attempts),2)
        self.assertEqual(self.app.features.notify_success.call_count,1)
        self.assertEqual(self.app.completed_dates,{self.day,nextday})
        self.assertFalse(self.app.monitoring)

    def test_unattributed_other_time_does_not_consume_badminton_quota(self):
        with self.b._db() as db:
            self.b._unattributed_schema(db)
            db.execute("INSERT INTO order_unattributed VALUES(?,?,?,?)",(self.b.account,self.day,'01:00-02:00','synthetic-unscoped'))
        self.app.poll()
        self.assertEqual(self.attempts,[self.slots[-1].time])
        self.assertFalse(self.app.monitoring)

    def test_existing_success_blocks_new_task_until_cancelled(self):
        self.book(self.slots[0]);self.attempts.clear()
        self.app.poll()
        self.assertEqual(self.attempts,[])
        self.assertFalse(self.app.monitoring)

    def test_court_mode_unopened_day_keeps_monitoring(self):
        self.b.court['badminton_mode']='court'
        self.app.selection.times=set()
        self.slots.clear()
        self.app.poll()
        self.assertTrue(self.app.monitoring)
        self.assertNotIn(self.day,self.app.completed_dates)
        self.assertIn('接口未返回匹配场次',self.app.status.get())
        self.assertEqual(self.attempts,[])

    def test_opt_out_books_all_selected_times(self):
        self.app.settings['daily_limits']={'3':False}
        self.app.poll()
        self.assertEqual(self.attempts,[s.time for s in reversed(self.slots)])
        self.assertEqual(self.app.features.notify_success.call_count,3)
        self.assertFalse(self.app.monitoring)

    def test_four_sports_default_submit_once_per_day(self):
        for category in ('2','3','8','9'):
            with self.subTest(category=category):
                with self.b._db() as db:
                    db.execute('DELETE FROM order_slots')
                self.b.court['category_id']=category
                self.slots[:]=[replace(slot,category_id=category) for slot in self.slots]
                self.attempts.clear()
                self.app.monitoring=True
                self.app.cancel_event.clear()
                self.app.completed_dates.clear()
                self.app.poll()
                self.assertEqual(self.attempts,[self.slots[-1].time])
                self.assertFalse(self.app.monitoring)

    def test_default_daily_limit_applies_to_four_sports(self):
        for category in ('2','3','8','9'):
            with self.subTest(category=category):
                self.b.court['category_id']=category
                self.assertTrue(self.app.daily_limit())
                self.app.settings['daily_limits']={category:False}
                self.assertFalse(self.app.daily_limit())
                self.app.settings.pop('daily_limits',None)

    def test_court_mode_start_without_times(self):
        self.app.monitoring=False
        self.b.court['badminton_mode']='court'
        self.app.selection.times=set()
        with patch.object(self.app,'poll') as poll:
            self.app.start()
        self.assertTrue(self.app.monitoring)
        poll.assert_called_once()

    def test_late_success_during_stop_still_blocks_restart(self):
        def stopping(slot,*args):
            self.book(slot)
            self.app.stop()
        self.b.auto_book.side_effect=stopping
        generation=self.app.generation
        self.app.poll()
        self.app.advance(generation)
        self.assertEqual(len(self.attempts),1)
        self.assertFalse(self.app.monitoring)
        self.assertIsNone(self.app.features.paused_run)
        self.b.auto_book.side_effect=self.book
        self.app.start()
        self.assertEqual(len(self.attempts),1)
        self.assertFalse(self.app.monitoring)

class BadmintonLaunchTests(unittest.TestCase):
    def setUp(self):
        import test_launch_booking
        test_launch_booking.LaunchTests.setUp(self)
        self.app.client.court={'category_id':'3','badminton_mode':'court'}
        self.app.selection.times=set()
        self.app.features.day_times={}

    def tearDown(self):
        import test_launch_booking
        test_launch_booking.LaunchTests.tearDown(self)

    def test_initial_auto_start_requires_no_checked_times(self):
        self.launch()
        self.assertTrue(self.app.monitoring)
        self.app.poll.assert_called_once()

    def test_initial_auto_start_when_court_temporarily_returns_no_slots(self):
        self.app.client.query.return_value=[]
        self.launch()
        self.assertTrue(self.app.monitoring)
        self.app.poll.assert_called_once()
        self.assertTrue(self.app.date.get())

    def test_scheduled_court_mode_with_empty_times_is_not_skipped(self):
        from datetime import datetime
        import scheduling
        from scheduling import Plan
        from policies import BEIJING
        moment=datetime(2026,12,18,7,tzinfo=BEIJING)
        plan=Plan(dict(enabled=True,once='2026-12-18T07:00',exceptions={'2026-12-19':{'times':[]}}))
        f=self.app.features
        f.plan=plan
        key=plan.occurrences(moment)[0][0].isoformat()
        f.preflight_done.add(key)
        with patch('desktop_features.now',return_value=moment),patch.object(scheduling,'now',return_value=moment),patch.object(self.app,'after',return_value='next'),patch.object(self.app,'start') as start:
            f.tick()
        start.assert_called_once()
        self.assertNotIn(key,f.completed_plans)

if __name__=='__main__':unittest.main()
