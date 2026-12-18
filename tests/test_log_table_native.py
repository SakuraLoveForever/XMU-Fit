"""Real hidden Tk log table with isolated synthetic logging."""
import unittest
import diagnostics as diag
import test_diagnostics as fixture


class NativeLogTableTests(unittest.TestCase):
    setUp = fixture.LogWindowTests.setUp
    tearDown = fixture.LogWindowTests.tearDown

    def window(self):
        self.app.show_logs()
        window = self.app.log_window
        window.attributes('-alpha', 0)
        window.update()
        return window

    def test_global_rows_filters_detail_and_filtered_clipboard(self):
        window = self.window()
        diag.logger.info("HTTP method=POST path=public/index.php/index/stadium/getInterval status=200 elapsed_ms=631.2")
        diag.logger.info("预约成功 date=2026-12-18 time=19:30-21:00")
        diag.logger.warning("请求频繁，暂停120秒")
        window.refresh()
        tree = window.tables[window.text]
        self.assertEqual(tuple(tree['columns']), ('time','module','status','message','http','duration','interval'))
        network = next(row for row in window.rows[window.text] if row['http'] == '200')
        self.assertNotEqual(network['status'], '预约成功')
        window.module.set('网络')
        self.assertEqual(len(tree.get_children()), 1)
        row = window.visible_rows[window.text][0]
        self.assertEqual(row['http'], '200')
        window.query.set('631')
        tree.selection_set(tree.get_children()[0])
        window.show_detail()
        self.assertEqual(window.detail.get('1.0','end-1c'), row['raw'])
        window.copy()
        self.assertEqual(window.clipboard_get(), row['raw'])
        window.query.set('不存在')
        self.assertFalse(tree.get_children())
        window.query.set('')
        window.module.set('全部模块')
        window.status_filter.set('预约成功')
        self.assertEqual(len(tree.get_children()), 1)
        values = tree.item(tree.get_children()[0], 'values')
        self.assertIn('✓', values[2])
        self.assertEqual(tree.item(tree.get_children()[0], 'tags'), ('success',))

    def test_append_preserves_position_and_follow_scrolls_at_bottom(self):
        window = self.window()
        for i in range(100):
            diag.logger.info('行 %s', i)
        window.refresh()
        window.update()
        tree = window.tables[window.text]
        tree.yview_moveto(0)
        window.follow_button.invoke()
        self.assertFalse(window.follow.get())
        window.update()
        old = tree.yview()[0]
        diag.logger.info('新行')
        window.refresh()
        window.update()
        self.assertAlmostEqual(tree.yview()[0], old, places=2)
        window.follow_button.invoke()
        self.assertTrue(window.follow.get())
        window.update()
        self.assertGreaterEqual(tree.yview()[1], .999)
        diag.logger.info('继续新行')
        window.refresh()
        window.update()
        self.assertGreaterEqual(tree.yview()[1], .999)

    def test_stack_trace_is_one_row_and_enter_shows_full_detail(self):
        window = self.window()
        try:
            raise RuntimeError('isolated exception')
        except RuntimeError:
            diag.logger.exception('后台操作失败 type=RuntimeError')
        window.refresh()
        window.tabs.select(2)
        window.update()
        tree = window.tables[window.exception_text]
        ids = tree.get_children()
        self.assertEqual(len(ids), 1)
        tree.selection_set(ids[0])
        self.assertEqual(window.show_detail(focus=True), 'break')
        self.assertIn('Traceback', window.detail.get('1.0','end-1c'))
        self.assertEqual(tree.item(ids[0], 'tags'), ('error',))
        self.assertEqual(str(window.module_box['state']), 'readonly')

if __name__ == '__main__':
    unittest.main()
