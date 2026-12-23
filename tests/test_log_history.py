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

    def test_day_filter_precedes_expensive_parsing_and_preserves_traceback(self):
        from log_rows import parse_logs
        original = self.path.read_text(encoding='utf8')
        self.path.write_text('2026-12-20 07:00:00 INFO unrelated retained day\n'
                             'old traceback\n' + original +
                             '2026-12-22 07:00:00 INFO later day\n', encoding='utf8')
        with patch('log_history.parse_logs', wraps=parse_logs) as parser:
            result = read_history(dict(day='2026-12-21', query='ReadTimeout'))['history']
        self.assertEqual(result['total'], 1)
        self.assertIn('Traceback evidence', result['rows'][0]['raw'])
        parsed_text = '\n'.join(call.args[0] for call in parser.call_args_list)
        self.assertNotIn('unrelated retained day', parsed_text)
        self.assertNotIn('old traceback', parsed_text)
        self.assertNotIn('later day', parsed_text)

    def test_rejects_invalid_filters(self):
        for values in (dict(page=-1), dict(page=True), dict(start='07:02', end='07:00'), dict(day='../x'), dict(kind='bad'), dict(timeline='true')):
            with self.subTest(values=values), self.assertRaises(ValueError):
                read_history(values)

    def test_daily_timeline_keeps_early_candidates_and_failure_evidence(self):
        early = ('2026-12-21 07:00:12.299 INFO 队列任务场次筛选 sport=羽毛球 selected=13:00-14:00\n'
                 '2026-12-21 07:00:15.304 ERROR HTTP请求失败 path=/getStadiumDetails error_kind=read_timeout token=secret-value\n'
                 'Traceback evidence\nReadTimeout: request failed\n'
                 '2026-12-21 07:00:15.354 INFO 队列任务等待重试 reason=学校场馆会话准备暂未完成\n')
        self.path.with_name('fitness.log.1').write_text(early, encoding='utf8')
        self.path.write_text(''.join(
            '2026-12-21 07:03:00 INFO HTTP method=POST path=/mySubscribe status=200\n' for _ in range(150)) +
            '2026-12-21 07:03:43.918 INFO 预约提交业务结果 status=1 info=预约成功\n' +
            '2026-12-22 07:03:43.918 INFO 预约成功\n', encoding='utf8')
        timeline = read_history(dict(day='2026-12-21', timeline=True))['history']
        self.assertEqual(timeline['total'], 4)
        self.assertEqual(timeline['rows'][0]['time'], '07:00:12.299')
        self.assertIn('Traceback evidence', timeline['rows'][1]['raw'])
        self.assertNotIn('secret-value', str(timeline))
        self.assertEqual(timeline['rows'][-1]['status'], '预约成功')
        self.assertEqual(read_history(dict(day='2026-12-21'))['history']['total'], 154)
        filtered = read_history(dict(day='2026-12-21', timeline=True, kind='error'))['history']
        self.assertEqual(filtered['total'], 1)
        self.assertEqual(read_history(dict(timeline=True, query='13:00'))['history']['total'], 1)

    def test_timeline_paginates_all_events_and_includes_stop(self):
        self.path.with_name('fitness.log.1').write_text('', encoding='utf8')
        self.path.write_text(''.join(
            f'2026-12-21 07:00:{i % 60:02} INFO 队列任务等待重试 reason=无余量 row={i}\n' for i in range(105)) +
            '2026-12-21 07:04:00 INFO 队列任务结束 status=failed title=羽毛球 date=2026-12-22 reason=执行窗口已结束\n' +
            '2026-12-21 07:04:00 INFO 停止自动预约 in_flight=False\n', encoding='utf8')
        first = read_history(dict(timeline=True))['history']
        last = read_history(dict(timeline=True, page=1))['history']
        self.assertEqual((first['total'], len(first['rows']), last['pages'], len(last['rows'])), (107, 100, 2, 7))
        self.assertIn('执行窗口已结束', last['rows'][-2]['raw'])
        self.assertIn('停止自动预约', last['rows'][-1]['raw'])

    def test_timeline_keeps_every_stage_and_priority_retry(self):
        self.path.with_name('fitness.log.1').write_text('', encoding='utf8')
        messages = [
            '预约阶段耗时 phase=query_first outcome=started sport=羽毛球 elapsed_ms=24',
            '场次查询成功 count=24 available=11 sport=羽毛球',
            '自动验证码处理 attempt=1',
            '预约阶段耗时 phase=query outcome=success elapsed_ms=100',
            '预约阶段耗时 phase=total outcome=retry elapsed_ms=200',
            '队列任务本轮开始 sport=羽毛球',
            '已选场次会话准备优先重试 sport=羽毛球 attempt=1',
            '预约阶段耗时 phase=total outcome=unknown elapsed_ms=200',
        ]
        self.path.write_text(''.join('2026-12-21 07:00:12 INFO ' + m + '\n' for m in messages), encoding='utf8')
        rows = read_history(dict(timeline=True))['history']['rows']
        self.assertEqual(len(rows), len(messages))
        self.assertIn('query_first', rows[0]['raw'])
        self.assertIn('优先重试', rows[-2]['raw'])
        self.assertIn('outcome=unknown', rows[-1]['raw'])

    def test_timeline_preserves_preflight_and_full_five_minute_run(self):
        self.path.with_name('fitness.log.1').write_text(
            '2026-12-21 06:15:00 INFO HTTP path=/mySubscribe status=200\n'
            '2026-12-21 06:55:01 INFO HTTP path=/mySubscribe status=200\n'
            '2026-12-21 06:58:00 INFO 队列预检开始 stage=orders opening=07:00\n'
            '2026-12-21 06:58:04 INFO 监控订单核对完成 pages=8 details=0\n'
            '2026-12-21 06:59:31 INFO HTTP path=/getStadiumDetails status=200\n'
            '2026-12-21 06:59:32 INFO HTTP path=/getVenueConfig status=200\n', encoding='utf8')
        messages = ['队列任务本轮开始 sport=羽毛球'] + [
            f'队列场次详情 kind={"first" if i == 0 else "changed"} time=20:00-21:00 courts=A1 row={i}'
            for i in range(415)] + ['队列失败汇总 queries=41 network=8',
                                  '队列任务结束 status=failed reason=目标时段不存在']
        self.path.write_text(''.join('2026-12-21 07:00:00 INFO ' + m + '\n' for m in messages), encoding='utf8')
        pages = [read_history(dict(day='2026-12-21', timeline=True, page=i))['history'] for i in range(5)]
        rows = [row for page in pages for row in page['rows']]
        self.assertEqual(pages[0]['total'], 423)
        self.assertEqual(len(rows), 423)
        self.assertEqual(rows[0]['time'], '06:55:01')
        self.assertIn('getVenueConfig', rows[4]['raw'])
        self.assertIn('队列任务本轮开始', rows[5]['raw'])
        self.assertIn('队列失败汇总', rows[-2]['raw'])
        self.assertIn('目标时段不存在', rows[-1]['raw'])

    def test_timeline_keeps_guarded_completion_and_all_terminal_outcomes(self):
        self.path.with_name('fitness.log.1').write_text('', encoding='utf8')
        completions = [
            '队列任务完成 title=羽毛球 date=2026-12-22 result=当日已有官方预约，未重复提交',
            '队列任务完成 title=羽毛球 date=2026-12-22 result=所选时段已有官方预约，未重复提交',
            '队列任务完成 title=健身房 date=2026-12-22 result=预约成功',
        ]
        endings = [f'队列任务结束 status={status} title=羽毛球 date=2026-12-22 reason=已结束'
                   for status in ('failed', 'unknown', 'cancelled')]
        timings = [f'预约阶段耗时 phase=total outcome={status} sport=羽毛球 elapsed_ms=12'
                   for status in ('success', 'failed', 'unknown', 'cancelled')]
        messages = completions + endings + timings
        self.path.write_text(''.join('2026-12-21 07:00:12 INFO ' + m + '\n' for m in messages), encoding='utf8')
        rows = read_history(dict(timeline=True))['history']['rows']
        self.assertEqual(len(rows), len(messages))
        self.assertTrue(all(message in row['raw'] for message, row in zip(messages, rows)))
        self.assertIn('未重复提交', rows[0]['message'])
        self.assertIn('未重复提交', rows[1]['message'])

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
