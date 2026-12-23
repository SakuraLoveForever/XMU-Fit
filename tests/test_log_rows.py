"""Structured display semantics do not alter the original redacted log evidence."""
import unittest
from unittest.mock import patch
from diagnostics import register_secrets
from log_rows import parse_logs


class LogRowsTests(unittest.TestCase):
    def setUp(self):
        # Other suites register synthetic numeric credentials. Isolate this
        # fixture while keeping real redaction and per-test registration active.
        secrets = patch('diagnostics._secrets', set())
        secrets.start()
        self.addCleanup(secrets.stop)

    def row(self, message, level='INFO'):
        return parse_logs('2026-12-18 13:20:41 ' + level + ' ' + message)[0]

    def test_stage_timings_are_chinese_filterable_and_never_booking_success(self):
        for phase, label in [('query', '查询完成时本轮累计耗时'), ('prepare', '校方预校验与获取验证码执行耗时'),
                             ('ocr', '本地识别验证码执行耗时'), ('total', '本轮总耗时')]:
            row = self.row(f'预约阶段耗时 phase={phase} elapsed_ms=1234.5 outcome=success title=私密自定义标题')
            self.assertEqual((row['module'], row['message'], row['duration'], row['status']),
                             ('耗时', label, '1.234 s', '已完成'))
            self.assertNotIn('私密', row['message'])
        for value, expected in [('retry', '等待中'), ('failed', '失败'), ('unknown', '警告'),
                                ('cancelled', '已停止'), ('started', '进行中')]:
            self.assertEqual(self.row(f'预约阶段耗时 phase=total outcome={value} elapsed_ms=3')['status'], expected)
        self.assertEqual(self.row('预约阶段耗时 phase=unexpected elapsed_ms=12')['message'], '预约阶段计时')

    def test_stage_timestamp_precision_and_redacted_evidence(self):
        row = parse_logs('2026-12-20 07:00:00.012 INFO 预约阶段耗时 phase=ocr outcome=success elapsed_ms=9.3 token=never-show')[0]
        self.assertEqual((row['time'], row['duration']), ('07:00:00.012', '9.3 ms'))
        self.assertNotIn('never-show', row['raw'])

    def test_timing_sport_is_controlled_and_start_delay_is_explicit(self):
        for sport in ('羽毛球', '乒乓球', '健身房', '网球'):
            row = self.row(f'预约阶段耗时 phase=query_start sport={sport} outcome=started elapsed_ms=3.5')
            self.assertEqual(row['message'], sport + ' · 本轮查询距计划时间（含重试）')
            self.assertEqual(row['duration'], '3.5 ms')
        row = self.row('预约阶段耗时 phase=submit sport=private-123 title=个人任务 elapsed_ms=30 outcome=success')
        self.assertEqual(row['message'], '提交预约执行耗时')

    def test_http_success_is_separate_from_booking_success_and_business_failures(self):
        row = self.row('HTTP请求失败 method=POST path=stadium/getInterval error_kind=read_timeout elapsed_ms=5031.9')
        self.assertEqual(row['message'], '查询场次 · 读取响应超时')
        self.assertEqual(row['status'], '失败')
        old = parse_logs('2026-12-21 07:00:07.656 ERROR HTTP请求失败 method=POST path=stadium/getInterval elapsed_ms=5031.9\nrequests.exceptions.ReadTimeout: timed out')[0]
        self.assertEqual(old['message'], '查询场次 · 读取响应超时')
        detail = self.row('队列任务场次筛选 sport=羽毛球 date=2026-12-22 targets=13:00-14:00 available_times=18:00-19:00 locked_times=无 selected=未选中符合条件的场次')['message']
        for expected in ('目标时段 13:00-14:00', '当日有余量时段 18:00-19:00', '选中时段 未选中符合条件的场次'):
            self.assertIn(expected, detail)
        row = self.row('HTTP method=POST path=public/index.php/index/stadium/addOrder status=200 elapsed_ms=125.3')
        self.assertEqual((row['module'], row['status'], row['http'], row['duration']), ('网络', '请求成功', '200', '125.3 ms'))
        self.assertEqual(row['message'], '提交预约')
        self.assertEqual(self.row('预约提交业务结果 status=0 info=验证码错误')['status'], '失败')
        self.assertEqual(self.row('预约提交业务结果 status=1 info=预约成功')['status'], '预约成功')
        self.assertEqual(self.row('预约成功 date=2026-12-19 time=18:00-19:00')['status'], '预约成功')
        self.assertEqual(self.row('预约预校验完成 status=1 info=')['status'], '请求成功')
        self.assertEqual(self.row('预约预校验完成 status=0 info=不可预约')['status'], '失败')

    def test_login_options_preserve_log_digits(self):
        from identity import IdentityManager
        from unittest.mock import Mock
        session = dict(sid='session-private', uid='987654', auth_params=dict(
            course_id='0', term_id='1', school_id='788', type='1', login_type='4',
            user_type='2', token='private-token', student_num='123456789'))
        IdentityManager(storage=Mock(load=lambda key: session if key == 'session' else {}))
        row = self.row('HTTP method=POST path=x/orderDetails status=200 elapsed_ms=2701.4')
        self.assertEqual((row['time'], row['http'], row['duration'], row['message']),
                         ('13:20:41', '200', '2.701 s', '查询订单详情'))
        self.assertEqual(self.row('场次查询成功 count=10 available=0')['status'], '无余量')
        for value in ('session-private', '987654', 'private-token', '123456789'):
            self.assertNotIn(value, str(self.row('异常 ' + value)))

    def test_legacy_masked_records_keep_boundaries_and_skip_partial_metrics(self):
        from diagnostics import LogReader
        reader = LogReader(None, 0)
        prefix = '2[已隐藏]26-[已隐藏]2-[已隐藏]8 [已隐藏]5:28:22 INFO '
        for line in (prefix + 'HTTP method=POST path=x/orderDetails status=2[已隐藏][已隐藏] elapsed_ms=27[已隐藏].9',
                     prefix + '场次查询成功 count=2[已隐藏] available=[已隐藏] sport=健身房 campus=翔安',
                     '    traceback', '2026-12-18 15:28:23 INFO HTTP method=POST path=x/orderDetails status=200'):
            reader._line(line)
        self.assertEqual(len(reader.records), 3)
        a, b, c = parse_logs('\n'.join(reader.records))
        self.assertEqual((a['time'], a['duration'], a['http'], a['message']), ('', '', '', '查询订单详情'))
        self.assertEqual(b['message'], '健身房 · 翔安 · 场次查询完成')
        self.assertIn('traceback', b['raw'])
        self.assertEqual(c['http'], '200')

    def test_monitor_summary(self):
        row = self.row("开始自动预约 date=2026-12-18 times=['18:00-19:00', '19:00-20:00'] interval_seconds=5 priority=latest")
        self.assertEqual(row['message'], '开始自动预约 日期 2026-12-18 18:00-19:00, 19:00-20:00 每 5 秒查询 较晚优先')
        self.assertEqual(self.row("监控日期 dates=['2[已隐藏]26-12-18', '2[已隐藏]26-12-19']")['message'], '监控日期')
        self.assertEqual(self.row('操作停止 type=SafeError reason=未通过')['message'], '操作停止 未通过')

    def test_detailed_timeline_has_readable_counts_and_cautious_validation(self):
        details = self.row('队列场次详情 kind=first sport=羽毛球 date=2026-12-24 time=20:00-21:00 courts=3:1:可约,4:0:已满')
        self.assertEqual(details['module'], '场次')
        self.assertIn('首轮完整场次', details['message'])
        self.assertIn('场地 3 余量 1（可约）', details['message'])
        validation = self.row('队列时段校验 targets=19:30-21:00 timetable=未返回 missing=19:30-21:00 complete=False', 'WARNING')
        self.assertNotIn('不存在', validation['message'])
        self.assertIn('本轮未返回的目标时段', validation['message'])
        self.assertIn('尚未确认时段表完整开放', validation['message'])
        summary = self.row('队列失败汇总 sport=羽毛球 attempts=49 queries=41 outcomes=full:40,network:8 last=网络超时')
        self.assertIn('执行轮次 49', summary['message'])
        self.assertIn('成功查询次数 41', summary['message'])
        self.assertIn('目标时段无余量 40 次', summary['message'])
        self.assertIn('网络异常 8 次', summary['message'])
        self.assertIn('最近原因 网络超时', summary['message'])

    def test_request_latency_and_retry_signals(self):
        row = self.row('HTTP method=POST path=x/orderDetails status=200 elapsed_ms=2528.4 headers_ms=2505.3 after_headers_ms=23.1')
        self.assertEqual(row['duration'], '2.528 s')
        self.assertNotIn('elapsed_ms', row['message'])
        self.assertIn('headers_ms=2505.3', row['raw'])
        self.assertEqual(self.row('HTTP method=POST path=x status=429 elapsed_ms=200')['status'], '限流')
        self.assertEqual(self.row('HTTP服务端退避信号 method=POST path=x status=503 rate_limited=False retry_after_seconds=60', 'WARNING')['status'], '失败')

    def test_all_sports_and_real_poll_timing(self):
        for sport in ('羽毛球', '健身房', '网球', '乒乓球'):
            row = self.row(f'场次查询成功 count=24 available=0 elapsed_ms=630.8 sport={sport} campus=翔安 interval_ms=5000.1')
            self.assertEqual((row['module'], row['status'], row['interval']), ('场次', '无余量', '5 s'))
            self.assertIn(sport, row['message'])
            self.assertIn('24 个时段', row['message'])
        self.assertEqual(self.row('场次查询成功 count=24 available=1 elapsed_ms=500')['status'], '请求成功')

    def test_tracebacks_are_one_row_and_time_keeps_precision(self):
        text = ('2026-12-18T13:20:41.123456+08:00 ERROR HTTP请求失败 method=POST path=x elapsed_ms=10000\n'
                'Traceback (most recent call last):\n  File "isolated.py", line 1\nTimeoutError: timed out\n'
                '2026-12-18 13:20:42 INFO 软件启动 version=1.1.0')
        rows = parse_logs(text)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['time'], '13:20:41.123456')
        self.assertEqual(rows[1]['status'], '已启动')
        self.assertIn('TimeoutError', rows[0]['raw'])
        self.assertEqual(rows[0]['duration'], '10 s')

    def test_temporary_polls_and_system_sources(self):
        row = parse_logs('2026-12-18T13:20:10.442+08:00 poll 172 翔安 发起 13:20:09.768 | 启动间隔 5.000s | 查询 674ms | HTTP 200 | 无符合场次')[0]
        self.assertEqual((row['time'], row['module'], row['status'], row['http'], row['interval']), ('13:20:10.442', '场次', '无余量', '200', '5.000s'))
        self.assertEqual(self.row('飞书接口确认接收通知 elapsed_ms=600')['status'], '已接收')
        self.assertEqual(self.row('监控订单核对完成 pages=6 details=2 history_omitted=True')['status'], '已同步')
        self.assertEqual(self.row('监控订单核对完成 pages=6 details=2 history_omitted=True')['message'], '核对 6 页 · 2 条详情 · 已跳过无关历史')
        self.assertEqual(self.row('学校认证交接完成')['status'], '已登录')
        self.assertEqual(self.row('停止自动预约 in_flight=False')['status'], '已停止')

    def test_test_and_manual_cancellation(self):
        row = self.row('测试预约已登记 sport=羽毛球 date=2026-12-19 time=20:00-21:00 delay_minutes=3')
        self.assertEqual((row['module'], row['status']), ('测试', '等待中'))
        for message in ('测试订单已确认取消', '官方订单已确认取消'):
            self.assertEqual(self.row(message)['status'], '已取消')
        self.assertEqual(self.row('测试订单取消待核对', 'WARNING')['status'], '警告')

    def test_redaction_cached_mutations_and_empty_values(self):
        text = '2026-12-18 13:20:41 ERROR 请求失败 token=synthetic-secret https://example.test/webhook/private?secret=hidden'
        first = parse_logs(text)
        self.assertNotIn('synthetic-secret', str(first))
        self.assertNotIn('private?', str(first))
        first[0]['status'] = 'changed'
        self.assertNotEqual(parse_logs(text)[0]['status'], 'changed')
        source = '2026-12-18 13:20:42 INFO synthetic-later-credential'
        parse_logs(source)
        register_secrets('synthetic-later-credential')
        self.assertNotIn('synthetic-later-credential', str(parse_logs(source)))
        self.assertEqual(parse_logs(None), [])
        self.assertEqual(parse_logs(''), [])
        self.assertEqual(parse_logs('日志尚未初始化')[0]['status'], '信息')


if __name__ == '__main__':
    unittest.main()
