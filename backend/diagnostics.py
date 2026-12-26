"""本地诊断日志。只在程序入口显式初始化，导入与测试不创建真实日志。"""
import importlib.metadata
from platform_support import data_root
from collections import deque
from contextvars import ContextVar
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import platform
import re
import sys
import threading
import time
from urllib.parse import quote, quote_plus, urlsplit, urlunsplit

def application_version(root=None):
    """Read source-root or packaged runtime VERSION without trusting free text."""
    if root is None:
        root = (Path(sys._MEIPASS) if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS')
                else Path(__file__).resolve().parent.parent)
    else:
        root = Path(root)
    try:
        value = (root / 'VERSION').read_text(encoding='utf-8-sig').strip()
        if re.fullmatch(r'\d{1,4}\.\d{1,4}\.\d{1,4}(?:[-+][A-Za-z0-9.-]{1,40})?', value):
            return value
    except (OSError, UnicodeError):
        pass
    return 'unknown'


VERSION = application_version()
logger = logging.getLogger('fitness')
logger.setLevel(logging.INFO)
logger.propagate = False
logger.addHandler(logging.NullHandler())
_lock = threading.RLock()
_secrets = set()
_path = None
_error = '日志尚未初始化'
_reader = None
_backups = 3
_success_history = None
_exception_history = None
DISPLAY_LIMIT = 500
# Only regular monitoring queries have a start-to-start interval. Manual reads
# and the final availability check during submission never inherit this value.
poll_interval_ms = ContextVar('poll_interval_ms', default=None)
# Scoped to one synchronous order read, including concurrent worker threads.
order_query_batch = ContextVar('order_query_batch', default=None)
# Older logs replaced individual timestamp digits with the redaction marker.
_digit = r'(?:\d|\[已隐藏\])'
_pair = _digit + '{2}'
LOG_START = re.compile(
    rf'^{_pair}{_pair}-{_pair}-{_pair}[ T](?P<time>{_pair}:{_pair}:{_pair}(?:[.,]\d+)?)'
    r'(?:Z|[+-]\d{2}:\d{2})?\s+(?:(?P<level>DEBUG|INFO|WARNING|ERROR|CRITICAL)\s+)?(?P<message>.*)$'
)
_booking_success = re.compile(r'^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:[.,]\d+)? INFO 预约成功 date=\d{4}-\d{2}-\d{2} time=\d{2}:\d{2}-\d{2}:\d{2}$')
_keys = r'(?:phpsessid|sid|token|sendkey|cookie|cookies|authorization|uid|card_id|student_num|student_id|学生号|学号|webhook|secret|password|captcha|验证码|sign)'
_fields = re.compile(r'([\"\x27]?' + _keys + r'[\"\x27]?\s*[:=]\s*)(?:\"[^\"]*\"|\x27[^\x27]*\x27|(?:\[已隐藏\]|[^\s,}\]])+)', re.I)
_urls = re.compile(r'https?://[^\s<>\"\x27]+', re.I)


def register_secrets(*values):
    with _lock:
        for value in values:
            if isinstance(value, (str, int)) and str(value):
                text = str(value)
                _secrets.update((text, quote(text, safe=''), quote_plus(text)))


def redact(value):
    text = str(value)
    with _lock:
        secrets = sorted(_secrets, key=len, reverse=True)
    def clean_url(match):
        try:
            parts = urlsplit(match.group())
            path = re.sub(r'(/(?:hook|webhook)/).*', r'\1[已隐藏]', parts.path, flags=re.I)
            host=(parts.hostname or '').lower()
            if host=='sctapi.ftqq.com' or re.fullmatch(r'[0-9]+\.push\.ft07\.com',host):
                path='/[已隐藏]'
            return urlunsplit((parts.scheme, parts.hostname or '', path, '', ''))
        except ValueError:
            return '[链接已隐藏]'
    text = re.sub(r"(?im)\b(Authorization|Cookie|Set-Cookie)\s*:\s*[^\r\n]+", r"\1: [已隐藏]", text)
    text = re.sub(r"b(?:\"[^\"]*\"|'[^']*')", "[二进制内容已隐藏]", text)
    text = _urls.sub(clean_url, text)
    text = re.sub(r"(?i)(\b(?:uid|card_id|student_num|student_id)|学生号|学号)\s*(?:为|是|\s)\s*[A-Za-z0-9_-]+", r"\1 [已隐藏]", text)
    # Parse the original structure first. A registered substring must not break
    # a field or URL before its full sensitive value has been removed.
    text = _fields.sub(lambda match: match.group(1) + '[已隐藏]', text)
    for secret in secrets:
        text = text.replace(secret, '[已隐藏]')
    return text


class RedactingFormatter(logging.Formatter):
    def format(self, record):
        return redact(super().format(record))


class ResilientFileHandler(RotatingFileHandler):
    def handleError(self, record):
        global _error
        _error = '日志写入失败，请检查日志目录权限或磁盘空间'

    def emit(self, record):
        try:
            super().emit(record)
        except Exception:
            self.handleError(record)


def configure_logging(directory=None, *, max_bytes=1048576, backups=3):
    global _path, _error, _reader, _backups, _success_history, _exception_history
    _reader = None
    _success_history = None
    _backups = backups
    folder = Path(directory) if directory is not None else data_root() / 'logs'
    _path = folder / 'fitness.log'
    for handler in logger.handlers[:]:
        logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:
            pass
    logger.addHandler(logging.NullHandler())
    try:
        folder.mkdir(parents=True, exist_ok=True)
        handler = ResilientFileHandler(_path, maxBytes=max_bytes, backupCount=backups, encoding='utf-8')
        handler.setFormatter(RedactingFormatter('%(asctime)s.%(msecs)03d %(levelname)s %(message)s', datefmt='%Y-%m-%d %H:%M:%S'))
        logger.addHandler(handler)
        _error = ''
        _reader = LogReader(_path, backups)
        _reader.refresh()
        _success_history = SuccessHistoryHandler(folder / 'booking-success.json', _reader.successes)
        _success_history.setFormatter(handler.formatter)
        logger.addHandler(_success_history)
        _exception_history = ExceptionHistoryHandler(folder / 'exceptions.json')
        _exception_history.setFormatter(handler.formatter)
        logger.addHandler(_exception_history)
        system = platform.system()
        system_name = 'macOS' if system == 'Darwin' else system
        system_version = (platform.mac_ver()[0] or 'unknown') if system == 'Darwin' else platform.release()
        logger.info('软件启动 version=%s Python=%s %s=%s', VERSION, platform.python_version(), system_name, system_version)
        for package in ('requests', 'pillow', 'ddddocr', 'onnxruntime'):
            try:
                logger.info('依赖 %s=%s', package, importlib.metadata.version(package))
            except importlib.metadata.PackageNotFoundError:
                logger.info('依赖 %s 未安装', package)
    except Exception:
        _error = '无法创建日志，请检查日志目录权限或磁盘空间'
    return _path


def log_status():
    return _path, _error


def is_booking_success(line):
    """仅匹配提交接口确认后写入的预约成功事件。"""
    return bool(_booking_success.fullmatch(line))


class SuccessHistoryHandler(logging.Handler):
    """独立保存最近成功记录，普通日志轮转不会挤掉成功历史。"""
    def __init__(self, path, recovered):
        super().__init__()
        self.path = path
        saved = []
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(data, list):
                saved = [redact(line) for line in data if isinstance(line, str) and is_booking_success(line)]
        except (OSError, ValueError):
            pass
        combined = dict.fromkeys(saved + list(recovered))
        self.history = deque(sorted(combined, key=lambda line: line[:19])[-DISPLAY_LIMIT:], maxlen=DISPLAY_LIMIT)
        if self.history:
            self._save()

    def _save(self):
        global _error
        try:
            temporary = self.path.with_suffix('.tmp')
            payload = json.dumps(list(self.history), ensure_ascii=False)
            # Windows antivirus/indexers can briefly hold a freshly written
            # file, making the atomic rename fail with PermissionError. Retry
            # a few times so a transient scanner lock cannot mark diagnostics
            # as failed or lose the latest booking success history.
            for attempt in range(6):
                try:
                    temporary.write_text(payload, encoding='utf-8')
                    os.replace(temporary, self.path)
                    return
                except PermissionError:
                    if attempt == 5:
                        raise
                    time.sleep(0.01 * (attempt + 1))
        except OSError:
            # A detached handler from an earlier logging directory (for example
            # a late worker callback) must not poison the active log view.
            if self is _success_history:
                _error = '成功历史写入失败，请检查日志目录权限或磁盘空间'

    def emit(self, record):
        if not record.getMessage().startswith('预约成功 date='):
            return
        line = self.format(record)
        if is_booking_success(line):
            if line not in self.history:
                self.history.append(line)
                self._save()


class ExceptionHistoryHandler(SuccessHistoryHandler):
    def __init__(self, path):
        logging.Handler.__init__(self)
        self.path = path
        try:
            saved = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            saved = []
        self.history = deque((redact(x) for x in saved if isinstance(x, str)), maxlen=DISPLAY_LIMIT) if isinstance(saved, list) else deque(maxlen=DISPLAY_LIMIT)

    def emit(self, record):
        if record.levelno >= logging.WARNING:
            self.history.append(self.format(record))
            self._save()


def read_exceptions():
    if _exception_history is None:
        return ''
    _exception_history.acquire()
    try:
        return redact('\n'.join(_exception_history.history))
    finally:
        _exception_history.release()


class LogReader:
    """首次读取轮转历史，随后按文件身份与偏移只读取新增内容。"""
    def __init__(self, path, backups):
        self.path = path
        self.backups = backups
        self.records = deque(maxlen=DISPLAY_LIMIT)
        self.successes = deque(maxlen=DISPLAY_LIMIT)
        self.offsets = {}

    def _line(self, line):
        line = redact(line)
        if LOG_START.match(line) or not self.records:
            self.records.append(line)
        else:
            self.records[-1] += '\n' + line
        if is_booking_success(line) and line not in self.successes:
            self.successes.append(line)

    def refresh(self):
        active = set()
        for path in [self.path.with_name(self.path.name + f'.{i}')
                     for i in range(self.backups, 0, -1)] + [self.path]:
            try:
                stat = path.stat()
            except FileNotFoundError:
                continue
            identity = (stat.st_dev, stat.st_ino)
            active.add(identity)
            offset, fragment, modified = self.offsets.get(identity, (0, b'', None))
            if stat.st_size < offset:
                offset, fragment = 0, b''
            if stat.st_size == offset and stat.st_mtime_ns == modified:
                continue
            with path.open('rb') as stream:
                stream.seek(offset)
                data = fragment + stream.read()
                offset = stream.tell()
            lines = data.split(b'\n')
            fragment = lines.pop()
            for line in lines:
                self._line(line.rstrip(b'\r').decode('utf-8', errors='replace'))
            self.offsets[identity] = (offset, fragment, stat.st_mtime_ns)
        self.offsets = {key: value for key, value in self.offsets.items() if key in active}


def read_logs():
    """返回最近 500 条运行日志和独立保留的最近 500 条预约成功。"""
    global _reader
    if _path is None:
        return _error, ''
    if _reader is None:
        _reader = LogReader(_path, _backups)
    try:
        if not _path.is_file():
            raise FileNotFoundError()
        _reader.refresh()
        content = redact('\n'.join(_reader.records)) or '日志文件暂时为空'
    except OSError:
        content = '日志文件暂时不可读或尚未创建'
    successes = []
    if _success_history is not None:
        _success_history.acquire()
        try:
            successes.extend(_success_history.history)
        finally:
            _success_history.release()
    successes.extend(_reader.successes)
    latest = sorted(dict.fromkeys(successes), key=lambda line: line[:19])[-DISPLAY_LIMIT:]
    return ((_error + '\n') if _error else '') + content, redact('\n'.join(latest))


def read_log():
    return read_logs()[0]


def business_result(stage, result):
    """仅记录业务状态和截断脱敏提示，不接收完整响应作日志正文。"""
    try:
        if isinstance(result, dict):
            status = result.get('status')
            info = result.get('info', '')
        else:
            status = getattr(result, 'status', None)
            info = getattr(result, 'info', '')
        status = status if isinstance(status, (int, bool)) else 'unknown'
        logger.info('%s status=%s info=%s', stage, status, redact(info)[:300])
    except Exception:
        logger.warning('%s 业务状态无法记录', stage)
