import auth
import logging
import json
from pathlib import Path
import tempfile
import unittest
import gc
import os
from unittest.mock import Mock, patch

import diagnostics as diag
from test_gui import gui, destroy_window


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def tearDown(self):
        for handler in diag.logger.handlers[:]:
            diag.logger.removeHandler(handler)
            handler.close()
        diag.logger.addHandler(logging.NullHandler())

    def test_version_reads_source_or_packaged_root_and_rejects_malformed_text(self):
        self.assertEqual(diag.application_version(), (Path(__file__).resolve().parents[1] / 'VERSION').read_text().strip())
        self.assertEqual(diag.application_version(self.root), 'unknown')
        version = self.root / 'VERSION'
        version.write_text('\ufeff1.2.3-rc.1\n', encoding='utf-8')
        self.assertEqual(diag.application_version(self.root), '1.2.3-rc.1')
        version.write_text('1.2.3\nuid=private', encoding='utf-8')
        self.assertEqual(diag.application_version(self.root), 'unknown')

    def test_frozen_version_reads_bundled_file_and_never_uses_environment_as_proof(self):
        with patch.object(diag.sys, 'frozen', True, create=True), \
                patch.object(diag.sys, '_MEIPASS', str(self.root), create=True), \
                patch.dict(os.environ, FITNESS_VERSION='9.9.9'):
            self.assertEqual(diag.application_version(), 'unknown')
            (self.root / 'VERSION').write_text('2.3.4\n', encoding='utf-8')
            self.assertEqual(diag.application_version(), '2.3.4')
            (self.root / 'VERSION').write_text('bad\nversion', encoding='utf-8')
            self.assertEqual(diag.application_version(), 'unknown')

    def test_macos_startup_reports_product_version_and_real_dependency_metadata(self):
        versions = dict(requests='2.1.0', pillow='12.1.0', ddddocr='1.6.1', onnxruntime='1.2.0')
        with patch.object(diag, 'VERSION', '2.3.4'), \
                patch.object(diag.platform, 'system', return_value='Darwin'), \
                patch.object(diag.platform, 'mac_ver', return_value=('27.3.1', (), 'arm64')), \
                patch.object(diag.platform, 'release', return_value='26.3.0'), \
                patch.object(diag.importlib.metadata, 'version', side_effect=versions.__getitem__):
            diag.configure_logging(self.root)
        text = diag.read_log()
        self.assertIn('软件启动 version=2.3.4 Python=', text)
        self.assertIn(' macOS=27.3.1', text)
        self.assertNotIn('Windows=', text)
        self.assertNotIn('26.3.0', text)
        for package, version in versions.items():
            self.assertIn(f'依赖 {package}={version}', text)

    def test_windows_startup_preserves_release_label_and_missing_metadata_stays_unknown(self):
        with patch.object(diag.platform, 'system', return_value='Windows'), \
                patch.object(diag.platform, 'release', return_value='11'), \
                patch.object(diag.importlib.metadata, 'version', side_effect=diag.importlib.metadata.PackageNotFoundError):
            diag.configure_logging(self.root)
        text = diag.read_log()
        self.assertIn(' Windows=11', text)
        self.assertNotIn('macOS=', text)
        self.assertIn('依赖 requests 未安装', text)

    def test_macos_missing_product_version_is_unknown_without_kernel_substitution(self):
        with patch.object(diag.platform, 'system', return_value='Darwin'), \
                patch.object(diag.platform, 'mac_ver', return_value=('', (), '')), \
                patch.object(diag.platform, 'release', return_value='26.3.0'):
            diag.configure_logging(self.root)
        text = diag.read_log()
        self.assertIn(' macOS=unknown', text)
        self.assertNotIn('26.3.0', text)

    def test_millisecond_success_history_accepts_old_and_new_without_timing_duplicates(self):
        old = '2026-12-20 07:00:01 INFO 预约成功 date=2026-12-21 time=18:00-19:00'
        new = old.replace('07:00:01', '07:00:01.123')
        self.assertTrue(diag.is_booking_success(old))
        self.assertTrue(diag.is_booking_success(new))
        self.assertFalse(diag.is_booking_success('2026-12-20 07:00:01.123 INFO 预约阶段耗时 phase=total outcome=success elapsed_ms=123'))
        path = diag.configure_logging(self.root)
        diag.logger.info('预约阶段耗时 phase=total outcome=success elapsed_ms=123')
        diag.logger.info('预约成功 date=2026-12-21 time=18:00-19:00')
        self.assertEqual(len(diag.read_logs()[1].splitlines()), 1)
        self.assertRegex(path.read_text(encoding='utf-8'), r'\d{2}:\d{2}:\d{2}\.\d{3} INFO')

    def test_rotation_is_bounded_and_utf8_readable(self):
        path = diag.configure_logging(self.root, max_bytes=900, backups=3)
        for number in range(200):
            diag.logger.info('轮转检查 %s %s', number, 'line ' * 12)
        self.assertTrue(path.exists())
        self.assertEqual(len(list(self.root.glob('fitness.log*'))), 4)
        self.assertIn('轮转检查', diag.read_log())
        self.assertFalse(diag.log_status()[1])

    def test_both_views_are_capped_and_only_booking_success_is_selected(self):
        diag.configure_logging(self.root, max_bytes=1048576)
        for number in range(525):
            diag.logger.info('预约成功 date=2026-12-18 time=%02d:%02d-23:59', number // 60, number % 60)
            diag.logger.info('场次查询成功 count=14')
            diag.logger.info('验证码识别成功')
        all_logs, successes = diag.read_logs()
        self.assertEqual(len(all_logs.splitlines()), 500)
        self.assertEqual(len(successes.splitlines()), 500)
        self.assertTrue(all(diag.is_booking_success(line) for line in successes.splitlines()))
        self.assertNotIn('time=00:00', successes)
        self.assertIn('time=08:44', successes)
        for number in range(560):
            diag.logger.info('普通轮询 %s', number)
        all_logs, after = diag.read_logs()
        self.assertEqual(successes, after)
        self.assertNotIn('预约成功', all_logs)
        saved = json.loads((self.root / 'booking-success.json').read_text(encoding='utf8'))
        self.assertEqual(len(saved), 500)
        self.assertEqual(saved, successes.splitlines())

    def test_success_history_survives_rotation_and_restart(self):
        diag.configure_logging(self.root, max_bytes=900, backups=3)
        diag.logger.info('预约成功 date=2026-12-18 time=19:30-21:00')
        for number in range(200):
            diag.logger.info('轮询 %s %s', number, 'line ' * 12)
        diag.configure_logging(self.root, max_bytes=900, backups=3)
        all_logs, successes = diag.read_logs()
        self.assertNotIn('预约成功', all_logs)
        self.assertEqual(len(successes.splitlines()), 1)
        self.assertIn('date=2026-12-18', successes)

    def test_recovers_old_successes_from_rotated_files_and_avoids_idle_reads(self):
        (self.root / 'fitness.log.1').write_text(
            '2026-12-17 08:00:00 INFO 预约成功 date=2026-12-18 time=19:30-21:00\n', encoding='utf8')
        path = diag.configure_logging(self.root)
        self.assertIn('date=2026-12-18', diag.read_logs()[1])
        with patch.object(Path, 'open', side_effect=AssertionError('unchanged files must not be reread')):
            self.assertIn('date=2026-12-18', diag.read_logs()[1])
        with path.open('ab') as stream:
            stream.write(b'2026-12-17 08:01:00 INFO extra\n')
        self.assertIn('extra', diag.read_log())
        self.assertEqual(len(diag.read_logs()[1].splitlines()), 1)

    def test_multiline_exception_counts_as_one_record(self):
        diag.configure_logging(self.root)
        for number in range(510):
            diag.logger.info('record %s\ncontinued %s', number, number)
        content = diag.read_log()
        self.assertEqual(len(diag._reader.records), 500)
        self.assertNotIn('record 9\n', content)
        self.assertIn('record 10\ncontinued 10', content)

    def test_formatter_redacts_dictionary_headers_urls_and_exception(self):
        diag.configure_logging(self.root)
        diag.register_secrets('exact-session-value', 'exact-hook-value', 'exact-secret-value')
        try:
            raise ValueError("sid=unregistered-session uid=123987 card_id=456987 token=unregistered-token secret=unregistered-secret captcha=abCd {'Webhook':'unregistered-webhook', 'student_num': 'student-456'} https://open.feishu.cn/open-apis/bot/v2/hook/unregistered-hook https://school.example/api?token=query-token")
        except ValueError:
            diag.logger.exception('异常含注册值 %s %s %s', 'exact-session-value', 'exact-hook-value', 'exact-secret-value')
        diag.logger.warning('Authorization: Bearer raw-bearer-value\nCookie: PHPSESSID=raw-cookie-one; another=raw-cookie-two')
        text = diag.read_log()
        for secret in ('exact-session-value', 'exact-hook-value', 'exact-secret-value', 'unregistered-session', '123987', '456987', 'unregistered-token', 'unregistered-secret', 'abCd', 'unregistered-webhook', 'student-456', 'unregistered-hook', 'query-token', 'raw-bearer-value', 'raw-cookie-one', 'raw-cookie-two'):
            self.assertNotIn(secret, text)
        self.assertIn('Traceback', text)
        self.assertIn('ValueError', text)

    def test_disk_and_missing_file_errors_do_not_escape(self):
        blocking = self.root / 'blocked'
        blocking.write_text('file', encoding='utf8')
        diag.configure_logging(blocking)
        diag.logger.error('still operational')
        self.assertIn('无法创建日志', diag.read_log())
        path = diag.configure_logging(self.root / 'working')
        handler = next(h for h in diag.logger.handlers if isinstance(h, diag.ResilientFileHandler))
        with patch.object(handler, 'doRollover', side_effect=PermissionError()), patch.object(handler, 'shouldRollover', return_value=True):
            diag.logger.info('cannot write')
        self.assertIn('写入失败', diag.log_status()[1])
        handler.close()
        path.unlink()
        self.assertIn('暂时不可读', diag.read_log())

    def test_existing_file_is_redacted_again_on_read(self):
        path = diag.configure_logging(self.root)
        with path.open('a', encoding='utf8') as stream:
            stream.write('token=old-token Cookie: PHPSESSID=old-one; key=old-two\n')
        text = diag.read_log()
        for value in ('old-token', 'old-one', 'old-two'):
            self.assertNotIn(value, text)

    def test_http_log_contains_route_and_status_without_payload(self):
        from xdty_booking.api.client import ApiClient
        diag.configure_logging(self.root)
        client = ApiClient()
        client.session.post = Mock(return_value=Mock(status_code=200))
        client.post('/some/route', data={'captcha': 'private-code', 'token': 'payload-token'})
        text = diag.read_log()
        self.assertIn('method=POST path=/some/route status=200 elapsed_ms=', text)
        self.assertNotIn('private-code', text)
        self.assertNotIn('payload-token', text)

    def test_business_info_is_limited_and_sensitive_fields_hidden(self):
        diag.configure_logging(self.root)
        diag.business_result('预约提交业务结果', {'status': 0, 'info': {'reason': '验证码错误', 'uid': 'protected-uid', 'student_num': 'protected-student'}, 'extra': 'never-log-full-response'})
        text = diag.read_log()
        self.assertIn('status=0', text)
        self.assertIn('验证码错误', text)
        for value in ('protected-uid', 'protected-student', 'never-log-full-response'):
            self.assertNotIn(value, text)
        diag.business_result('limited', {'status': 0, 'info': 'x' * 2000})
        self.assertNotIn('x' * 301, diag.read_log())

    def test_actual_booking_and_solver_paths_produce_phase_logs(self):
        from test_booking import BookingTests
        from captcha_solver import CaptchaSolver
        fixture = BookingTests()
        fixture.setUp()
        diag.configure_logging(self.root)
        try:
            with patch('ddddocr.DdddOcr') as model:
                model.return_value.classification.return_value = 'aBcD'
                solver = CaptchaSolver()
                fixture.b.auto_book(fixture.slot, solver)
            text = diag.read_log()
            for expected in ('自动验证码处理 attempt=1', '验证码识别成功', '预约预校验完成 status=1', '提交预约 date=', '预约成功 date=', '场次查询成功'):
                self.assertIn(expected, text)
            self.assertNotIn('aBcD', text)
            self.assertNotIn('abcd', text)
        finally:
            fixture.doCleanups()


class LogWindowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.task_env = patch.dict(os.environ,{"LOCALAPPDATA":self.tmp.name})
        self.task_env.start()
        self.task_auth=patch.object(auth,"ROOT",Path(self.tmp.name)/"private")
        self.task_auth.start()
        diag.configure_logging(self.tmp.name)
        self.loaded = patch.object(gui, 'load', return_value={})
        self.loaded.start()
        self.app = gui.App()
        self.app.withdraw()

    def tearDown(self):
        if self.app.log_window is not None and self.app.log_window.winfo_exists():
            self.app.log_window.close()
        destroy_window(self.app)
        self.loaded.stop()
        self.app=None
        gc.collect()
        self.task_auth.stop()
        self.task_env.stop()
        for handler in diag.logger.handlers[:]:
            diag.logger.removeHandler(handler)
            handler.close()
        diag.logger.addHandler(logging.NullHandler())
        self.tmp.cleanup()

    def test_main_window_has_only_log_button_and_single_instance(self):
        self.assertEqual(self.app.log_button.cget('text'), '查看日志')
        self.assertIsNone(self.app.log_window)
        self.app.show_logs()
        window = self.app.log_window
        window.attributes('-alpha', 0)
        window.update()
        self.app.show_logs()
        self.assertIs(self.app.log_window, window)
        self.assertTrue(window.text.winfo_exists())
        window.close()
        self.assertIsNone(window.timer)
        self.assertTrue(self.app.winfo_exists())
        self.app.show_logs()
        self.assertIsNot(self.app.log_window, window)

    def test_ui_callback_exception_is_logged_and_redacted(self):
        try:
            raise RuntimeError("secret=callback-secret")
        except RuntimeError as error:
            self.app.report_callback_exception(type(error), error, error.__traceback__)
        text = diag.read_log()
        self.assertIn('界面回调异常 type=RuntimeError', text)
        self.assertIn('Traceback', text)
        self.assertNotIn('callback-secret', text)
        self.assertIn('查看日志', self.app.status.get())

    def test_success_tab_color_copy_selection_and_independent_retention(self):
        self.app.show_logs()
        window = self.app.log_window
        window.attributes('-alpha', 0)
        window.update()
        diag.logger.info('预约成功 date=2026-12-18 time=19:30-21:00')
        diag.logger.info('场次查询成功 count=14')
        window.refresh()
        ranges = window.text.tag_ranges('success')
        self.assertEqual(len(ranges), 2)
        self.assertIn('预约成功', window.text.get(*ranges))
        self.assertNotIn('场次查询成功', window.success_text.get('1.0', 'end-1c'))
        self.assertEqual(window.success_text.tag_cget('success', 'foreground'), '#126231')
        window.tabs.select(1)
        window.update_idletasks()
        window.copy()
        self.assertEqual(window.clipboard_get(), window.success_text.get('1.0', 'end-1c'))
        window.select_all()
        self.assertTrue(window.success_text.tag_ranges('sel'))
        for number in range(550):
            diag.logger.info('poll %s', number)
        window.refresh()
        self.assertEqual(len(window.text.get('1.0', 'end-1c').splitlines()), 500)
        self.assertIn('date=2026-12-18', window.success_text.get('1.0', 'end-1c'))

    def test_log_window_refresh_copy_scroll_directory_and_close_timer(self):
        self.app.show_logs()
        window = self.app.log_window
        window.attributes('-alpha', 0)
        window.update()
        for i in range(150):
            diag.logger.info('scroll-line %s', i)
        window.refresh()
        self.assertIn('scroll-line', window.text.get('1.0', 'end-1c'))
        window.copy()
        self.assertIn('scroll-line', window.clipboard_get())
        window.text.yview_moveto(0)
        window.update_idletasks()
        old = window.text.yview()[0]
        diag.logger.info('new-line')
        window.refresh()
        self.assertAlmostEqual(window.text.yview()[0], old, places=2)
        window.select_all()
        self.assertTrue(window.text.tag_ranges('sel'))
        with patch('log_window.open_folder') as opened:
            window.open_directory()
        opened.assert_called_once()
        timer = window.timer
        window.close()
        self.assertNotIn(timer, self.app.tk.call('after', 'info'))
        self.assertFalse(self.app.monitoring)

    def test_mapped_small_and_default_main_layout_includes_log_button(self):
        self.app.attributes('-alpha', 0)
        self.app.deiconify()
        for width, height in ((660, 620), (860, 760)):
            self.app.geometry(f'{width}x{height}')
            self.app.update()
            for widget in (self.app.log_button, self.app.start_button, self.app.stop_button, self.app.footer):
                self.assertTrue(widget.winfo_ismapped())
                self.assertLessEqual(widget.winfo_rootx()+widget.winfo_width(), self.app.winfo_rootx()+width)
                self.assertLessEqual(widget.winfo_rooty()+widget.winfo_height(), self.app.winfo_rooty()+height)


if __name__ == '__main__':
    unittest.main()
