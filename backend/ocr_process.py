"""A private OCR process keeps native DLL loading out of the tray and Tk process."""
import os
from pathlib import Path
import struct
import json
import subprocess
import sys
import threading
import time
from platform_support import worker_command


def serve():
    # Reserve a private copy of stdout for the protocol, including during DLL imports.
    with os.fdopen(os.dup(sys.stdout.fileno()), "wb", buffering=0) as out:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        from captcha_solver import CaptchaSolver
        from booking import CaptchaError
        model = CaptchaSolver()
        out.write(b"ready\n")
        while header := sys.stdin.buffer.read(4):
            size, = struct.unpack("!I", header)
            if not 0 < size <= 2_000_000:
                return
            payload = sys.stdin.buffer.read(size)
            if len(payload) != size:
                return
            try:
                if payload[:1] == b"\x01":
                    challenge = json.loads(payload[1:].decode("utf-8"))
                    result = json.dumps(model.solve_behavior(challenge), separators=(",", ":")).encode("utf-8")
                else:
                    result = model.solve(payload).encode("ascii")
            except (CaptchaError, ValueError, KeyError, TypeError):
                result = b"invalid"
            out.write(result + b"\n")


if __name__ == "__main__":
    serve()
    sys.exit(0)


from booking import CaptchaError, SafeError
from diagnostics import logger
from process_lifecycle import stop_owned_process


class IsolatedSolver:
    def __init__(self):
        self._lock = threading.Lock()
        self._closed = threading.Event()
        self._child = None

    def _spawn(self):
        # Same Windows venv launch convention as multiprocessing.popen_spawn_win32.
        # The Popen handle owns the model itself, not a venv redirector.
        return subprocess.Popen(
            worker_command('ocr'),
            env=(dict(os.environ, __PYVENV_LAUNCHER__=sys.executable)
                 if sys.platform == 'win32' and sys.prefix != sys.base_prefix else dict(os.environ)),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

    def _exchange(self, proc, timeout, data=None):
        alarm = threading.Timer(timeout, stop_owned_process, (proc,))
        alarm.daemon = True
        alarm.start()
        try:
            if data is not None:
                proc.stdin.write(struct.pack("!I", len(data)) + data)
                proc.stdin.flush()
            reply = proc.stdout.readline(65536)
            if not reply.endswith(b"\n"):
                raise OSError("model unavailable")
            return reply.rstrip()
        finally:
            alarm.cancel()

    def _discard(self):
        proc, self._child = self._child, None
        if proc is not None:
            stop_owned_process(proc)
            for stream in (proc.stdin, proc.stdout):
                try:
                    stream.close()
                except OSError:
                    pass

    def _ready(self):
        if self._closed.is_set():
            raise SafeError("本地验证码模型已关闭")
        if self._child is not None and self._child.poll() is None:
            return
        self._discard()
        started = time.monotonic()
        try:
            self._child = self._spawn()
            if self._closed.is_set() or self._exchange(self._child, 45) != b"ready":
                raise OSError("model unavailable")
        except OSError:
            self._discard()
            raise SafeError("本地验证码模型加载失败或超时，请重试") from None
        logger.info("验证码模型已加载 elapsed_ms=%.1f", (time.monotonic()-started)*1000)

    def warmup(self):
        with self._lock:
            self._ready()

    def solve(self, image_bytes):
        if not isinstance(image_bytes, bytes) or not 0 < len(image_bytes) <= 2_000_000:
            raise CaptchaError("验证码图片无效")
        with self._lock:
            self._ready()
            try:
                result = self._exchange(self._child, 10, image_bytes)
            except OSError:
                self._discard()
                raise CaptchaError("本地验证码模型未响应") from None
            if len(result) != 4 or not result.isalnum():
                raise CaptchaError("验证码未识别出四位有效字符")
            return result.decode("ascii").lower()

    def solve_behavior(self, challenge):
        if not isinstance(challenge, dict):
            raise CaptchaError("行为验证码数据无效")
        try:
            encoded = json.dumps(challenge, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        except (TypeError, ValueError):
            raise CaptchaError("行为验证码数据无效") from None
        payload = b"\x01" + encoded
        if len(payload) > 2_000_000:
            raise CaptchaError("行为验证码数据无效")
        with self._lock:
            self._ready()
            try:
                reply = self._exchange(self._child, 45, payload)
            except OSError:
                self._discard()
                raise CaptchaError("本地验证码模型未响应") from None
        if reply == b"invalid":
            raise CaptchaError("行为验证码未识别成功")
        try:
            result = json.loads(reply.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self._discard()
            raise CaptchaError("行为验证码识别结果异常") from None
        if (not isinstance(result, dict)
                or result.get("captchaType") not in ("clickWord", "blockPuzzle")):
            self._discard()
            raise CaptchaError("行为验证码识别结果异常")
        return result

    def close(self):
        # Interrupt pending reads before waiting for the worker's lock.
        self._closed.set()
        stop_owned_process(self._child)
        if self._lock.acquire(blocking=False):
            try:
                self._discard()
            finally:
                self._lock.release()
