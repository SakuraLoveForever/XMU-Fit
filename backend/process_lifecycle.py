"""Reap only Popen handles created and owned by this application."""
import subprocess


def stop_owned_process(process,timeout=.5):
    if process is None:return True
    if process.poll() is not None:return True
    try:process.terminate()
    except OSError:pass
    try:process.wait(timeout=timeout);return True
    except subprocess.TimeoutExpired:pass
    try:process.kill()
    except OSError:pass
    try:process.wait(timeout=timeout);return True
    except subprocess.TimeoutExpired:return False
