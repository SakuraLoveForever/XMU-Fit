"""Task timetable previews use isolated copied selections and no booking I/O."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from booking import Booking, DEFAULT_COURT
from queue_runtime import QueueRuntime


class QueueSlotPreviewTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.enterContext(patch('requests.sessions.Session.request', side_effect=AssertionError('offline')))
        self.owner = Booking('fixture-session', 'fixture-owner', multi=True,
                             state_path=Path(temporary.name) / 'ledger.sqlite3')
        self.court = dict(DEFAULT_COURT, category_id='3', project_name='羽毛球',
                          venue_id='11', area_id='23', user_range='[23]', badminton_mode='time')
        self.task = dict(id='task', preset='preset', court=self.court)
        self.app = NS(client=self.owner, busy=False, monitoring=False, submitting=False, draining=False,
                      login_process=None, features=NS(plan=NS(enabled=False)), settings={
                          'booking_queues': {self.owner.account: {'tasks': [self.task], 'results': {}}}})
        self.desk = NS(directory={}, _saved=lambda: {'preset': {'court': self.court}})
        self.runtime = QueueRuntime(self.app, self.desk, False)
        self.jobs = []
        self.app.work = lambda read, done: self.jobs.append((read, done)) or True
        self.rows = [NS(date='2099-01-01', time='19:00-20:00', price=0),
                     NS(date='2099-01-01', time='20:00-21:00', price=10)]

    def test_saved_task_uses_own_court_without_lobby_or_settings_mutation(self):
        before = deepcopy(self.app.settings)
        lobby = dict(self.owner.court)
        self.owner._query_timetable = {'2099-01-01': dict(complete=True, opened=True)}
        with patch.object(Booking, 'query', autospec=True, return_value=self.rows) as query:
            self.runtime.read_slot_times({'id': 'task'})
            read, done = self.jobs.pop()
            done(read(), None)
        copied = query.call_args.args[0]
        self.assertIsNot(copied, self.owner)
        self.assertEqual(copied.court['category_id'], '3')
        self.assertEqual(self.owner.court, lobby)
        self.assertEqual(self.app.settings, before)
        self.assertEqual(self.runtime._slot_tables[0]['days'], {'2099-01-01': ['19:00-20:00']})
        self.assertEqual(self.runtime._slot_tables[0]['coverage'], {'2099-01-01': dict(complete=True, opened=True)})
        self.assertFalse(self.runtime._slot_preview['loading'])

    def test_new_task_can_read_template_and_unknown_saved_id_is_rejected(self):
        with patch.object(Booking, 'query', return_value=self.rows):
            self.runtime.read_slot_times({'preset': 'preset'})
            read, done = self.jobs.pop()
            done(read(), None)
        self.assertEqual(len(self.runtime._slot_tables), 1)
        with self.assertRaisesRegex(ValueError, '任务已变更'):
            self.runtime.read_slot_times({'id': 'removed', 'preset': 'preset'})

    def test_version_change_during_query_clears_loading_and_discards_result(self):
        self.runtime.read_slot_times({'id': 'task'})
        _, done = self.jobs.pop()
        self.runtime.version += 1
        done({'scope': {}, 'days': {}}, None)
        self.assertEqual(self.runtime._slot_preview, {})
        self.assertEqual(self.runtime._slot_tables, [])
        self.runtime.read_slot_times({'id': 'task'})
        self.assertTrue(self.runtime._slot_preview['loading'])

    def test_session_change_discards_old_preview_without_overwriting_new_request(self):
        self.runtime.read_slot_times({'id': 'task'})
        _, old_done = self.jobs.pop()
        self.app.client = NS(account='other')
        self.app.settings['booking_queues']['other'] = {'tasks': [self.task], 'results': {}}
        self.runtime.read_slot_times({'id': 'task'})
        new_preview = self.runtime._slot_preview
        old_done({'scope': {}, 'days': {}}, None)
        self.assertIs(self.runtime._slot_preview, new_preview)
        self.assertTrue(new_preview['loading'])

    def test_query_failure_and_worker_refusal_clear_loading(self):
        self.runtime.read_slot_times({'id': 'task'})
        _, done = self.jobs.pop()
        done(None, RuntimeError('fixture'))
        self.assertFalse(self.runtime._slot_preview['loading'])
        self.assertIn('待核验', self.runtime._slot_preview['error'])
        self.app.work = Mock(return_value=False)
        with self.assertRaises(ValueError):
            self.runtime.read_slot_times({'id': 'task'})
        self.assertFalse(self.runtime._slot_preview['loading'])

    def test_active_plan_busy_or_running_queue_prevents_preview_query(self):
        for target, attribute in ((self.app.features.plan, 'enabled'), (self.app, 'busy'),
                                  (self.app, 'monitoring'), (self.runtime.engine, 'running')):
            with self.subTest(attribute=attribute), patch.object(target, attribute, True):
                with self.assertRaises(ValueError):
                    self.runtime.read_slot_times({'id': 'task'})
        self.assertEqual(self.jobs, [])
