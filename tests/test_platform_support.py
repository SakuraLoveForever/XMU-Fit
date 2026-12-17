"""Platform boundaries without network calls or changes to a real keychain."""
import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

import auth
import platform_support as support
from ocr_process import IsolatedSolver


class PlatformTests(unittest.TestCase):
    def test_mac_writable_data_path(self):
        environment = {key: value for key, value in os.environ.items() if key != 'LOCALAPPDATA'}
        with patch.object(sys, 'platform', 'darwin'), patch.dict(os.environ, environment, clear=True):
            self.assertEqual(support.data_root(), Path.home() / 'Library/Application Support/Fitness')
            with patch.dict(os.environ, LOCALAPPDATA='/isolated'):
                self.assertEqual(support.data_root(), Path('/isolated/Fitness'))

    def test_frozen_workers_reenter_bundled_executable(self):
        with patch.object(sys, 'frozen', True, create=True), patch.object(sys, 'executable', '/bundle/backend'):
            for kind in ('ocr', 'login', 'push', 'event'):
                self.assertEqual(support.worker_command(kind), ['/bundle/backend', '--' + kind + '-worker'])

    def test_mac_source_ocr_uses_venv_without_launcher_override(self):
        with patch.object(sys, 'platform', 'darwin'), patch.object(sys, 'frozen', False, create=True), patch('ocr_process.subprocess.Popen') as spawn:
            IsolatedSolver()._spawn()
            self.assertEqual(spawn.call_args.args[0][0], sys.executable)
            self.assertNotIn('__PYVENV_LAUNCHER__', spawn.call_args.kwargs['env'])

    def test_keychain_roundtrip_and_clear(self):
        values = {}
        backend = Mock()
        backend.set_password.side_effect = lambda service, name, value: values.__setitem__((service, name), value)
        backend.get_password.side_effect = lambda service, name: values.get((service, name))
        backend.delete_password.side_effect = lambda service, name: values.pop((service, name))
        errors = types.ModuleType('keyring.errors')
        errors.KeyringError = type('KeyringError', (Exception,), {})
        errors.PasswordDeleteError = type('PasswordDeleteError', (errors.KeyringError,), {})
        with tempfile.TemporaryDirectory() as temp, patch.object(auth, 'ROOT', Path(temp)), patch.object(sys, 'platform', 'darwin'), patch.object(auth, '_keychain', return_value=backend), patch.dict(sys.modules, {'keyring.errors': errors}), patch.dict(os.environ, FITNESS_OFFLINE_STORAGE='0'):
            self.assertEqual(auth.load('session'), {})
            data = dict(uid='synthetic', sid='synthetic-session')
            auth.save('session', data)
            self.assertEqual(auth.load('session'), data)
            self.assertFalse(list(Path(temp).iterdir()))
            auth.clear('session')
            self.assertEqual(auth.load('session'), {})
            backend.set_password.side_effect = errors.KeyringError('locked')
            with self.assertRaises(errors.KeyringError):
                auth.save('session', data)

    def test_offline_mac_storage_never_opens_keychain(self):
        with patch.object(sys, 'platform', 'darwin'), patch.dict(os.environ, FITNESS_OFFLINE_STORAGE='1'), patch.object(auth, '_keychain', side_effect=AssertionError('real keychain')):
            auth.save('platform-test', {'fake': True})
            self.assertEqual(auth.load('platform-test'), {'fake': True})
            auth.clear('platform-test')
            self.assertEqual(auth.load('platform-test'), {})

    @unittest.skipUnless(sys.platform == 'darwin' and os.environ.get('FITNESS_KEYCHAIN_TEST') == '1',
                         'Requires a disposable macOS CI keychain')
    def test_real_mac_keychain_roundtrip(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(auth, 'ROOT', Path(temp)), patch.dict(os.environ, FITNESS_OFFLINE_STORAGE='0'):
            try:
                auth.save('ci-platform-test', {'synthetic': 'test-only'})
                self.assertEqual(auth.load('ci-platform-test'), {'synthetic': 'test-only'})
                self.assertFalse(list(Path(temp).iterdir()))
            finally:
                auth.clear('ci-platform-test')
            self.assertEqual(auth.load('ci-platform-test'), {})

    @unittest.skipUnless(sys.platform == 'win32', 'Windows DPAPI regression')
    def test_windows_dpapi_file_roundtrip(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(auth, 'ROOT', Path(temp)):
            data = {'sid': 'synthetic-sensitive', 'uid': 'synthetic'}
            auth.save('session', data)
            raw = (Path(temp) / 'session.bin').read_bytes()
            self.assertNotIn(b'synthetic-sensitive', raw)
            self.assertEqual(auth.load('session'), data)
            auth.clear('session')
            self.assertEqual(auth.load('session'), {})


if __name__ == '__main__':
    unittest.main()
