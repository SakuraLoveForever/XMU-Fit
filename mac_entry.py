"""PyInstaller console entry. All workers use the same bundled interpreter."""
from pathlib import Path
import runpy
import sys


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ''
    if mode.endswith('-worker'):
        del sys.argv[1]
    if mode == '--ocr-worker':
        from ocr_process import serve
        serve()
    elif mode == '--login-worker':
        runpy.run_path(str(Path(__file__).with_name('login.pyw')), run_name='__main__')
    elif mode == '--push-worker':
        from notification_channels import _push_process
        _push_process()
    elif mode == '--event-worker':
        from event_notifications import _process_main
        _process_main()
    else:
        from desktop_bridge import main as bridge_main
        bridge_main()


if __name__ == '__main__':
    main()
