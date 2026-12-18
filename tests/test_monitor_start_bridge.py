"""Offline bridge checks for the daily booking start setting."""
import json
from pathlib import Path
import subprocess
import sys
import unittest


class MonitorStartBridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.proc = subprocess.Popen(
            [sys.executable, '-X', 'utf8', '-c',
             'from desktop_bridge import Bridge; Bridge(True).run()'],
            cwd=Path(__file__).resolve().parents[1],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding='utf8',
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

    @classmethod
    def request(cls, action, **values):
        cls.proc.stdin.write(json.dumps(dict(action=action, **values)) + '\n')
        cls.proc.stdin.flush()
        line = cls.proc.stdout.readline()
        if not line:
            raise AssertionError(cls.proc.stderr.read())
        return json.loads(line)

    @classmethod
    def tearDownClass(cls):
        if cls.proc.poll() is None:
            cls.request('exit')
        cls.proc.wait(timeout=10)
        errors = cls.proc.stderr.read()
        for stream in (cls.proc.stdin, cls.proc.stdout, cls.proc.stderr):
            stream.close()
        if cls.proc.returncode or errors:
            raise AssertionError(f'{cls.proc.returncode} {errors}')

    def test_default_custom_and_atomic_validation(self):
        state = self.request('snapshot')
        self.assertEqual(state['monitor_start'], '07:00')
        plan = state['plan']
        state = self.request('selection', monitor_start='08:15')
        self.assertNotIn('error', state)
        self.assertEqual(state['monitor_start'], '08:15')
        self.assertEqual(state['plan'], plan)
        for value in ('7:00', '24:00', '07:60', '', None, True, '０７:００'):
            with self.subTest(value=value):
                state = self.request('selection', monitor_start=value, poll_seconds=42)
                self.assertIn('error', state)
                self.assertEqual(state['monitor_start'], '08:15')
                self.assertEqual(state['poll_seconds'], 10)
        for value in ('00:00', '23:59', '07:00'):
            state = self.request('selection', monitor_start=value)
            self.assertNotIn('error', state)
            self.assertEqual(state['monitor_start'], value)

    def test_independent_column_selection(self):
        state = self.request('settings_save', values={'shared_times': True})
        self.assertTrue(state['settings']['shared_times'])
        left, right = state['dates']
        original = state['times']
        times = [s['time'] for s in state['slots'] if s['date'] == left and not s.get('paid')]
        self.assertTrue(times)
        for day, other in ((left, right), (right, left)):
            for selected in (times, []):
                state = self.request('selection', day=day, times=selected, independent=True)
                self.assertNotIn('error', state)
                self.assertFalse(state['settings']['shared_times'])
                self.assertEqual(state['day_times'][day]['times'], selected)
                self.assertEqual(state['day_times'][other]['times'], original)
            original = []

    def test_recent_order_limit(self):
        self.assertEqual(self.request('snapshot')['recent_order_limit'], 5)
        for count in (1, 1000, 3):
            response = self.request('recent_order_limit_set', limit=count)
            self.assertNotIn('error', response)
            self.assertEqual(response['recent_order_limit'], count)
        for bad in (0, 1001, -1, 1.5, True, '5.2', None):
            with self.subTest(limit=bad):
                response = self.request('recent_order_limit_set', limit=bad)
                self.assertIn('error', response)
                self.assertEqual(self.request('snapshot')['recent_order_limit'], 3)
