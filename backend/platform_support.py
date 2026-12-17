"""Shared paths and subprocess commands for source and bundled applications."""
import os
from pathlib import Path
import subprocess
import sys
import webbrowser


def data_root():
    base = os.environ.get('LOCALAPPDATA')
    if base:
        return Path(base) / 'Fitness'
    if sys.platform == 'darwin':
        return Path.home() / 'Library' / 'Application Support' / 'Fitness'
    return Path.home() / 'Fitness'


def worker_command(kind):
    if getattr(sys, 'frozen', False):
        return [sys.executable, '--' + kind + '-worker']
    root = Path(__file__).resolve().parent
    if kind == 'login':
        return [sys.executable, str(root / 'login.pyw')]
    if kind == 'ocr':
        if sys.platform == 'win32':
            return [sys._base_executable, '-B', '-X', 'utf8', '-u', str(root / 'ocr_process.py')]
        return [sys.executable, '-B', '-X', 'utf8', '-u', str(root / 'ocr_process.py')]
    modules = {'push': ('notification_channels', '_push_process'),
               'event': ('event_notifications', '_process_main')}
    module, method = modules[kind]
    return [sys.executable, '-c', f'from {module} import {method}; {method}()']


def open_folder(path):
    if sys.platform == 'win32':
        os.startfile(path)
    elif sys.platform == 'darwin':
        subprocess.Popen(['/usr/bin/open', str(path)])
    else:
        webbrowser.open(Path(path).as_uri())
