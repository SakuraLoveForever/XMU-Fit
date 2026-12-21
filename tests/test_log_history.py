import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from threading import Event

from log_history import read_history, HistoryReader


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'fitness.log'
        self.enterContext(patch('diagnostics.log_status', return_value=(self.path, '')))
        self.path.with_name('fitness.log.1').write_text(''.join(
            f'2026-12-21 07:00:{i % 60:02}.000 INFO 轮转历史 row={i}\n' for i in range(150)), encoding='utf8')
        self.path.write_text(''.join(
            f'2026-12-21 07:02:{i % 60:02}.000 INFO 当前历史 row={i}\n' for i in range(150))
            + '2026-12-21 07:02:55.851 ERROR HTTP请求失败 path=/getInterval elapsed_ms=5000 token=secret-value\n'
            + 'Traceback evidence\nReadTimeout: request failed\n', encoding='utf8')

    def test_pages_cover_retained_files_and_keep_traceback_redacted(self):
        pages = [read_history(dict(page=i))['history'] for i in range(4)]
        self.assertEqual([len(p['rows']) for p in pages], [100, 100, 100, 1])
        self.assertEqual(pages[0]['total'], 301)
        self.assertIn('轮转历史', pages[0]['rows'][0]['raw'])
        last = pages[3]['rows'][0]['raw']
        self.assertIn('Traceback evidence', last)
        self.assertNotIn('secret-value', last)
        self.assertEqual(read_history(dict(page=30))['history']['page'], 3)

    def test_filters_apply_to_full_history_before_pagination(self):
        result = read_history(dict(day='2026-12-21', start='07:02:55', end='07:02:55', query='ReadTimeout', kind='error'))['history']
        self.assertEqual(result['total'], 1)
        self.assertEqual(len(result['rows']), 1)
        self.assertEqual(read_history(dict(query='轮转历史'))['history']['total'], 150)
        self.assertEqual(read_history(dict(day='2099-01-01'))['history']['total'], 0)

    def test_rejects_invalid_filters(self):
        for values in (dict(page=-1), dict(page=True), dict(start='07:02', end='07:00'), dict(day='../x'), dict(kind='bad')):
            with self.subTest(values=values), self.assertRaises(ValueError):
                read_history(values)

    def test_background_read_does_not_hold_controller(self):
        reader = HistoryReader()
        self.addCleanup(reader.pool.shutdown)
        release, entered = Event(), Event()
        def slow(request):
            entered.set()
            release.wait(3)
            return dict(history=dict(rows=[]))
        with patch('log_history.read_history', side_effect=slow):
            job = reader.start({})['history_job']
            try:
                self.assertTrue(entered.wait(1))
                self.assertEqual(reader.poll(dict(job=job)), dict(history_pending=True))
            finally:
                release.set()
            reader.future.result(2)
            self.assertIn('history', reader.poll(dict(job=job)))
