"""Queue opening and coverage contracts with temporary ledgers and no network."""
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from booking import Booking, DEFAULT_COURT
from policies import BEIJING
from queue_runtime import QueueRuntime


class QueuePreparationTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(patch.stopall)
        patch('requests.sessions.Session.request', side_effect=AssertionError('offline')).start()
        self.owner = Booking('fixture-session', 'fixture-owner', multi=True,
                             state_path=Path(tmp.name) / 'state.db')
        self.owner.client.session_generation = 0
        self.owner.client.booking_offset = Mock(return_value=0)
        self.owner.client.retry_not_before = 0
        self.owner.warm_hot_path = Mock()
        self.start = datetime(2098, 12, 31, 7, tzinfo=BEIJING)
        self.clock = self.start - timedelta(seconds=120)
        self.clock_patch = patch('queue_runtime.now', side_effect=lambda: self.clock)
        self.clock_patch.start()
        court = dict(DEFAULT_COURT, category_id='3', stadium_id='13', venue_id='11',
                     project_name='羽毛球', area_id='23', user_range='[23]', badminton_mode='time')
        def task(tid, chosen, **extra):
            return dict(id=tid, title=tid, enabled=True, date='2099-01-01', mode='once',
                        time='07:00', advance=1, weekdays=[], skip=[], times=['18:00-19:00'],
                        priority='latest', fallback=False, court=chosen, **extra)
        self.tasks = [task('first', court), task('second', dict(DEFAULT_COURT))]
        self.tasks.append(dict(self.tasks[1], id='backup', fallback=True, court=dict(court)))
        features = NS(plan=NS(enabled=False), identity=NS(busy=False),
                      sync_runtime=Mock(), validate_client=Mock(), prewarm=Mock(get=Mock(return_value=True)))
        self.app = NS(client=self.owner, features=features, test_mode=False, _closing=False,
                      _test_processing=False, monitoring=False, busy=False, submitting=False,
                      draining=False, queued_action=False, login_process=None,
                      test_account=lambda: 'fixture', test_cancellations=Mock(), prepare_solver=Mock(),
                      storage_load=Mock(return_value={}), storage_save=Mock(), persist=Mock(),
                      poll_seconds=5, after=Mock(), settings={'booking_queues': {
                          self.owner.account: dict(tasks=self.tasks, results={})}})
        self.app.test_cancellations.has_pending.return_value = False
        def work(fn, done):
            try:
                result = fn()
            except Exception as error:
                done(None, error)
            else:
                done(result, None)
            return True
        self.app.work = work
        self.runtime = QueueRuntime(self.app, NS(cancelling=False, directory={}), False)
        self.runtime.runner.attempt = Mock()
        self.runtime.command('queue_start', {})

    def test_preparation_trace_has_ordered_stages_without_session_or_error_text(self):
        with self.assertLogs('fitness', level='INFO') as trace:
            self.clock = self.start - timedelta(minutes=5)
            with patch('identity.IdentityManager.validate', return_value=NS(state='valid')):
                self.runtime.step()
            self.clock = self.start - timedelta(minutes=2)
            self.runtime.step()
            self.clock = self.start - timedelta(seconds=30)
            self.owner.warm_hot_path.side_effect = RuntimeError('private-error-detail')
            self.runtime.step()
        messages = [r.getMessage() for r in trace.records if r.getMessage().startswith('队列预检')]
        self.assertEqual([m.split(' date=')[0] for m in messages], [
            '队列预检开始 stage=login', '队列预检完成 stage=login',
            '队列预检开始 stage=orders', '队列预检完成 stage=orders',
            '队列预检开始 stage=qualification', '队列预检失败 stage=qualification'])
        self.assertTrue(all('date=2099-01-01 opening=07:00:00' in m for m in messages))
        self.assertIn('RuntimeError', messages[-1])
        for private in ('private-error-detail', 'fixture-session', 'fixture-owner'):
            self.assertNotIn(private, str(messages))

    def test_preflight_covers_actual_queue_courts_including_backup_once(self):
        self.runtime.step()
        self.app.features.validate_client.assert_called_once()
        args = self.app.features.validate_client.call_args
        self.assertIs(args.args[0], self.owner)
        self.assertEqual(args.kwargs['queue_courts'], tuple(t['court'] for t in self.tasks))
        self.assertEqual(args.kwargs['target_days'], ('2099-01-01',))
        self.runtime.step()
        self.assertTrue(self.runtime._is_validated('2099-01-01'))
        self.app.features.validate_client.assert_called_once()
        self.owner.warm_hot_path.assert_not_called()

    def test_first_priority_court_warms_before_drop_and_attempt_reuses_coverage(self):
        self.runtime.step()
        self.clock = self.start - timedelta(seconds=30)
        with patch.object(Booking, 'use_court', autospec=True) as use:
            self.runtime.step()
        self.assertEqual(use.call_args.args[1], self.tasks[0]['court'])
        self.owner.warm_hot_path.assert_called_once()
        self.assertTrue(self.owner.warm_hot_path.call_args.kwargs["qualification"])
        self.assertEqual(self.owner.court, DEFAULT_COURT)
        self.clock = self.start
        self.runtime.step()
        kwargs = self.runtime.runner.attempt.call_args.kwargs
        self.assertTrue(kwargs['skip_validate'])
        self.assertEqual(kwargs['queue_courts'], tuple(t['court'] for t in self.tasks))

    def test_coverage_invalidates_for_generation_queue_scope_account_and_wall_jump(self):
        self.runtime.step()
        for mutate, undo in [
            (lambda: setattr(self.owner.client, 'session_generation', 1),
             lambda: setattr(self.owner.client, 'session_generation', 0)),
            (lambda: setattr(self.runtime, 'version', self.runtime.version + 1),
             lambda: setattr(self.runtime, 'version', self.runtime.version - 1)),
            (lambda: self.tasks[1]['court'].update(category_id='9'),
             lambda: self.tasks[1]['court'].update(category_id='8')),
            (lambda: setattr(self.owner, 'account', 'changed'),
             lambda: setattr(self.owner, 'account', self.runtime.engine.owner)),
        ]:
            mutate()
            self.assertFalse(self.runtime._is_validated('2099-01-01'))
            undo()
        self.assertFalse(self.runtime._is_validated('2099-01-02'))
        with patch('queue_runtime.time.time', return_value=self.runtime._validated[2] + 20):
            self.assertFalse(self.runtime._is_validated('2099-01-01'))

    def test_corrected_opening_deadline_and_adaptive_wakeup(self):
        self.runtime.step()
        self.clock = self.start - timedelta(seconds=1.3)
        self.owner.client.booking_offset.return_value = 1.3
        self.runtime.step()
        task = self.runtime.runner.attempt.call_args.args[0]
        self.assertEqual(task['deadline'], '2098-12-31T07:05:00')

    def test_negative_correction_before_opening_can_delay_unstarted_tasks(self):
        self.clock = self.start - timedelta(minutes=1)
        self.runtime.step()
        self.owner.client.booking_offset.return_value = -60
        self.clock = self.start
        self.runtime.step()
        self.runtime.runner.attempt.assert_not_called()
        self.assertFalse(self.runtime.engine._window_deadlines)
        self.clock = self.start + timedelta(minutes=1)
        self.runtime.step()
        self.runtime.runner.attempt.assert_called_once()

    def test_tick_targets_final_fraction_and_backoff_defers_io_without_extending_window(self):
        self.runtime.step()
        self.clock = self.start - timedelta(seconds=.12)
        self.runtime.tick()
        delay = self.app.after.call_args.args[0]
        self.assertLessEqual(delay, 120)
        self.assertGreater(delay, 0)
        self.owner.client.retry_not_before = 10**12
        self.clock = self.start
        self.runtime.step()
        self.runtime.runner.attempt.assert_not_called()
        self.owner.client.retry_not_before = 0
        self.clock = self.start + timedelta(minutes=6)
        self.runtime.step()
        self.runtime.runner.attempt.assert_not_called()

    def test_login_and_optional_model_prepare_five_minutes_before_without_order_scan(self):
        self.clock = self.start - timedelta(seconds=300)
        with patch('identity.IdentityManager.validate', return_value=NS(state='valid')) as valid:
            self.runtime.step()
            self.runtime.step()
        valid.assert_called_once()
        self.app.prepare_solver.assert_called_once()
        self.app.features.validate_client.assert_not_called()
        self.owner.warm_hot_path.assert_not_called()

    def test_resumed_event_loop_rechecks_even_with_unexpired_validation(self):
        with patch('queue_runtime.time.monotonic', return_value=100):
            self.runtime.step()
        self.assertTrue(self.app.features.validate_client.called)
        self.app.features.validate_client.reset_mock()
        self.clock = self.start
        with patch('queue_runtime.time.monotonic', return_value=145):
            self.runtime.step()
        self.assertFalse(self.runtime.runner.attempt.call_args.kwargs['skip_validate'])

    def test_pause_during_inflight_preflight_cannot_reestablish_validation(self):
        pending = []
        self.app.work = lambda fn, done: pending.append(done) or True
        self.runtime.step()
        self.runtime.command('queue_pause', {})
        pending[0](None, None)
        self.assertFalse(self.runtime._is_validated('2099-01-01'))

    def test_overnight_keepalive_does_not_replace_final_login_check(self):
        self.clock = self.start - timedelta(hours=2)
        self.runtime._last_keepalive -= 601
        with patch('identity.IdentityManager.validate', return_value=NS(state='valid')) as valid:
            self.runtime.step()
            self.clock = self.start - timedelta(minutes=5)
            self.runtime.step()
        self.assertEqual(valid.call_count, 2)

    def test_optional_warm_skips_when_started_too_close_to_opening(self):
        self.runtime.step()
        self.clock = self.start - timedelta(seconds=5)
        self.runtime.step()
        self.owner.warm_hot_path.assert_not_called()
        self.runtime.runner.attempt.assert_not_called()
        self.clock = self.start
        self.runtime.step()
        self.runtime.runner.attempt.assert_called_once()

    def test_tick_rearms_after_boundary_crossing_and_inspection_error(self):
        self.runtime.step = Mock()
        self.runtime._moment = Mock(side_effect=[
            self.start.replace(tzinfo=None) - timedelta(milliseconds=1),
            self.start.replace(tzinfo=None) + timedelta(milliseconds=1)])
        self.runtime.tick()
        self.assertEqual(self.app.after.call_args.args[0], 1)
        self.runtime._moment = Mock(return_value=self.start.replace(tzinfo=None))
        self.runtime.engine.next_start = Mock(side_effect=ValueError('invalid schedule'))
        self.runtime._halt = Mock()
        self.runtime.tick()
        self.runtime._halt.assert_called_once()
        self.assertEqual(self.app.after.call_count, 2)

    def test_warm_skips_finished_first_task_and_keeps_qualification_failure_visible(self):
        from booking import SafeError
        self.app.settings['booking_queues'][self.owner.account]['results'] = {
            '2099-01-01': {'first': dict(status='success', message='已预约')}}
        self.runtime.step()
        self.clock = self.start - timedelta(seconds=30)
        self.owner.warm_hot_path.side_effect = SafeError('模拟场馆需要资料')
        with patch.object(Booking, 'use_court', autospec=True) as use:
            self.runtime.step()
        self.assertEqual(use.call_args.args[1], self.tasks[1]['court'])
        self.assertIn('资格需要处理', self.runtime.engine.message)
        self.assertNotIn('模拟', self.runtime.engine.message)

    def test_real_preflight_clears_only_cancelled_other_sport_and_unknown_stays_protected(self):
        import queue
        from desktop_features import DesktopFeatures
        from policies import SlotPolicy
        from queue_runner import QueueRunner
        from test_orders import raw, api_for
        from xdty_booking.core.models import IntervalResponse
        for status in (3, 4):
            with self.subTest(status=status):
                self.runtime._validated = None
                self.runtime.engine.active = None
                self.runtime.engine.paused = False
                self.runtime.engine.running = True
                self.runtime.engine._next.clear()
                self.runtime.engine._failure_clocks.clear()
                self.runtime.engine._window_deadlines.clear()
                self.app.settings['booking_queues'][self.owner.account]['results'] = {}
                self.clock = self.start - timedelta(seconds=120)
                self.owner._monitor_order_states = {}
                with self.owner._db() as db:
                    db.execute('DELETE FROM order_slots')
                    db.execute('INSERT OR REPLACE INTO sport_venues VALUES (?,?,?)', ('13','11','3'))
                    db.execute('INSERT INTO order_slots VALUES (?,?,?,?,?,?,?,?)',
                               (self.owner.account, '2099-01-01', '13', '11', '18:00-19:00', '23', 'success', 'target'))
                row = raw('target', status)
                row.update(date='2099-01-01', stadium_id='13', venue_id='11', area_id='23', interval_time='18:00-19:00')
                if status == 4:
                    row['audit_status_text'] = '未核销'
                self.owner.api = api_for([[row], []])
                self.owner.api.order_details.return_value = dict(status=1, data=dict(details=[dict(status=status)]))
                self.owner.api.get_intervals.side_effect = lambda venue, stadium, *args: IntervalResponse.from_dict(
                    dict(status=1, data=dict(venue_id=venue, time_slot_list=[])))
                features = self.app.features
                features._reminder_session = None
                features.reconciliations = queue.Queue()
                features.app = self.app
                features.policy = SlotPolicy()
                features.validate_client = lambda *args, **kwargs: DesktopFeatures.validate_client(features, *args, **kwargs)
                self.app.daily_limit = lambda client: True
                self.runtime.runner = QueueRunner(self.app)
                with patch('identity.IdentityManager.validate', return_value=NS(state='valid')):
                    self.runtime.step()
                    self.assertTrue(self.runtime._is_validated('2099-01-01'))
                    self.owner.api.order_details.assert_called_once_with('target', '')
                    self.clock = self.start
                    self.runtime.step()
                state = self.runtime.engine._sync()['results']['2099-01-01']['first']['status']
                self.assertEqual(state, 'retry' if status == 3 else 'unknown')
                if status == 3:
                    self.assertTrue(self.owner.api.get_intervals.called)
                else:
                    self.owner.api.get_intervals.assert_not_called()
                    self.assertTrue(self.runtime.engine.paused)
                self.owner.api.add_order.assert_not_called()

    def test_final_keepalive_runs_once_at_six_seconds_after_warm_without_re_warming_qualification(self):
        self.runtime.step()
        self.clock = self.start - timedelta(seconds=30)
        self.runtime.step()
        self.owner.warm_hot_path.assert_called_once()
        self.owner.api.get_venue_config = Mock(return_value={'status': 1, 'data': {}})
        self.clock = self.start - timedelta(seconds=6)
        self.runtime.step()
        self.runtime.step()
        self.owner.api.get_venue_config.assert_called_once_with(13, 11, 3, timeout=(1.5, 2.0))
        self.owner.warm_hot_path.assert_called_once()

    def test_tick_does_not_busy_spin_while_preflighting_or_paused(self):
        self.runtime.step()
        self.clock = self.start - timedelta(seconds=6)
        self.runtime._preflighting = True
        self.runtime.tick()
        self.assertEqual(self.app.after.call_args.args[0], 500)
        self.runtime._preflighting = False
        self.runtime.engine.paused = True
        self.runtime.tick()
        self.assertEqual(self.app.after.call_args.args[0], 500)

    def test_final_keepalive_skips_too_close_to_opening(self):
        self.runtime.step()
        self.clock = self.start - timedelta(seconds=30)
        self.runtime.step()
        self.owner.api.get_venue_config = Mock(return_value={'status': 1, 'data': {}})
        self.clock = self.start - timedelta(seconds=2)
        self.runtime.step()
        self.owner.api.get_venue_config.assert_not_called()

    def test_tick_wakes_with_millisecond_precision_for_pending_retry(self):
        self.runtime.step()
        self.clock = self.start
        now_naive = self.start.replace(tzinfo=None)
        self.runtime.engine.tick(now_naive)
        self.runtime.engine.finish('retry', '暂无名额', now_naive)
        # Put the second primary task into retry as well so tick() waits for the earliest retry.
        self.runtime.engine.tick(now_naive)
        self.runtime.engine.finish('retry', '暂无名额', now_naive)
        # Both retries are due at start + 5s; at start + 4.85s tick should schedule ~150ms instead of 500ms.
        self.clock = self.start + timedelta(seconds=4.85)
        self.runtime.tick()
        delay = self.app.after.call_args.args[0]
        self.assertLessEqual(delay, 160)
        self.assertGreater(delay, 0)
