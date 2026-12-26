"""Fault-injected offline coverage for the JSONL request loop."""
import json
from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
BOOTSTRAP = r'''
from desktop_bridge import Bridge
import controller
import diagnostics
import log_rows
from concurrent.futures import Future

b = Bridge(True)
original_dispatch = b.dispatch
original_snapshot = b.snapshot
original_exceptions = diagnostics.read_exceptions
original_parse = log_rows.parse_logs
original_dumps = controller.json.dumps
fault = ''
browser_reply = None

class FailingText(str):
    def __add__(self, other):
        if fault == 'newline':
            raise MemoryError('private-newline-token')
        return FailingText(super().__add__(other))

    def encode(self, *args, **kwargs):
        if fault == 'utf8':
            raise MemoryError('private-utf8-token')
        return super().encode(*args, **kwargs)

def exceptions():
    if fault == 'read':
        raise MemoryError('private-exception-token')
    return original_exceptions()

def parse(value):
    if fault == 'parse':
        raise MemoryError('private-parser-token')
    return original_parse(value)

def dumps(value, *args, **kwargs):
    if fault == 'encode_all' and isinstance(value, dict) and 'ui' in value:
        raise MemoryError('private-final-encoder-token')
    if isinstance(value, dict) and value.get('logs', {}).get('error'):
        if fault == 'encode':
            raise MemoryError('private-encoder-token')
        if fault in ('newline', 'utf8'):
            return FailingText(original_dumps(value, *args, **kwargs))
    return original_dumps(value, *args, **kwargs)

def snapshot(**options):
    if fault == 'snapshot':
        raise RuntimeError('private-snapshot-token')
    return original_snapshot(**options)

def dispatch(payload):
    global fault, browser_reply
    if payload.get('action') == 'inject':
        fault = payload['fault']
        # A real state-changing action must run once even when its response fails.
        return original_dispatch({'action': 'app_activate'})
    if payload.get('action') == 'inject_rejected':
        fault = 'encode'
        return original_dispatch({'action': 'unsupported'})
    if payload.get('action') == 'hide':
        b.visible = False
        return original_dispatch({'action': 'snapshot'})
    if payload.get('action') == 'browser_result':
        return browser_reply.result(timeout=0)
    if payload.get('action') == 'recover':
        fault = ''
        return original_dispatch({'action': 'snapshot'})
    return original_dispatch(payload)

diagnostics.read_exceptions = exceptions
log_rows.parse_logs = parse
controller.json.dumps = dumps
b.snapshot = snapshot
b.dispatch = dispatch
diagnostics.logger.warning('Synthetic recovery test warning')
if '--browser-probe' in __import__('sys').argv:
    b.visible = False
    browser_reply = Future()
    b.requests.put(({'action': 'snapshot'}, browser_reply))
if '--text-output' in __import__('sys').argv:
    import io
    import sys
    captured = io.StringIO()
    sys.stdout = captured
    b.run()
    sys.__stdout__.write(captured.getvalue())
else:
    b.run()
'''


class BridgeRecoveryTests(unittest.TestCase):
    def run_requests(self, requests, *, browser_probe=False, text_output=False):
        data = ''.join(json.dumps(payload) + '\n' for payload in requests)
        try:
            result = subprocess.run(
                [sys.executable, '-X', 'utf8', '-c', BOOTSTRAP] +
                (['--browser-probe'] if browser_probe else []) +
                (['--text-output'] if text_output else []),
                cwd=ROOT, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding='utf-8', timeout=15,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
        except subprocess.TimeoutExpired:
            self.fail('The offline controller stopped processing requests after the injected fault')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        self.assertNotIn('private-', result.stdout)
        return [json.loads(line) for line in result.stdout.splitlines()]

    def check_log_fault(self, fault, **options):
        states = self.run_requests([
            {'action': 'inject', 'fault': fault},
            {'action': 'inject', 'fault': fault},
            {'action': 'recover'},
            {'action': 'exit'},
        ], **options)
        self.assertEqual(len(states), 4)
        for revision, state in enumerate(states[:2], 1):
            self.assertFalse(state['closed'])
            self.assertEqual(state['ui'], {'visible': True, 'page': '预约大厅', 'revision': revision})
            for key in ('slots', 'orders', 'queue', 'plan', 'settings', 'runtime'):
                self.assertIn(key, state)
            self.assertIn('error', state)
            self.assertEqual(set(state['logs']), {'all', 'success', 'error'})
            self.assertEqual(set(state['log_rows']), {'all', 'success', 'error'})
        recovered = states[2]
        self.assertNotIn('error', recovered)
        self.assertEqual(recovered['ui']['revision'], 2)
        self.assertIn('Synthetic recovery test warning', recovered['logs']['error'])
        self.assertTrue(states[3]['closed'])

    def test_repeated_log_read_memory_error_does_not_stop_controller(self):
        self.check_log_fault('read')

    def test_repeated_log_parse_memory_error_does_not_stop_controller(self):
        self.check_log_fault('parse')

    def test_repeated_response_encoding_memory_error_does_not_repeat_action(self):
        self.check_log_fault('encode')

    def test_newline_allocation_failure_does_not_stop_controller(self):
        self.check_log_fault('newline')

    def test_utf8_allocation_failure_does_not_stop_controller(self):
        self.check_log_fault('utf8')

    def test_text_output_without_a_binary_buffer_keeps_working(self):
        self.check_log_fault('encode', text_output=True)

    def test_failed_reduced_encoding_returns_a_complete_line_and_recovers(self):
        states = self.run_requests([
            {'action': 'inject', 'fault': 'encode_all'},
            {'action': 'recover'},
            {'action': 'exit'},
        ])
        self.assertEqual(len(states), 3)
        self.assertEqual(states[0]['error'], '本机状态暂时不可用')
        self.assertEqual(states[1]['ui']['revision'], 1)
        self.assertTrue(states[2]['closed'])

    def test_response_fallback_preserves_the_original_rejection(self):
        states = self.run_requests([
            {'action': 'inject_rejected'},
            {'action': 'recover'},
            {'action': 'exit'},
        ])
        self.assertEqual(states[0]['error'], '不支持的操作')
        self.assertIn('ui', states[0])
        self.assertFalse(states[1]['closed'])
        self.assertTrue(states[2]['closed'])

    def test_hidden_native_poll_omits_logs_and_activation_restores_them(self):
        states = self.run_requests([
            {'action': 'hide'},
            {'action': 'snapshot'},
            {'action': 'app_activate'},
            {'action': 'exit'},
        ])
        self.assertIn('Synthetic recovery test warning', states[0]['logs']['error'])
        hidden = states[1]
        self.assertFalse(hidden['ui']['visible'])
        self.assertEqual(hidden['logs'], {'all': '', 'success': '', 'error': ''})
        self.assertEqual(hidden['log_rows'], {'all': [], 'success': [], 'error': []})
        self.assertEqual(set(hidden), set(states[0]))
        self.assertTrue(states[2]['ui']['visible'])
        self.assertIn('Synthetic recovery test warning', states[2]['logs']['error'])
        self.assertTrue(states[3]['closed'])

    def test_hidden_browser_poll_keeps_logs(self):
        states = self.run_requests([
            {'action': 'browser_result'},
            {'action': 'exit'},
        ], browser_probe=True)
        self.assertFalse(states[0]['ui']['visible'])
        self.assertIn('Synthetic recovery test warning', states[0]['logs']['error'])
        self.assertTrue(states[1]['closed'])

    def test_snapshot_exception_returns_safe_error_and_next_request_recovers(self):
        states = self.run_requests([
            {'action': 'inject', 'fault': 'snapshot'},
            {'action': 'recover'},
            {'action': 'exit'},
        ])
        self.assertEqual(len(states), 3)
        self.assertIn('error', states[0])
        self.assertFalse(states[1]['closed'])
        self.assertEqual(states[1]['ui']['revision'], 1)
        self.assertTrue(states[2]['closed'])


if __name__ == '__main__':
    unittest.main()
