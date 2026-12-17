import tkinter as tk
from tkinter import ttk
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from orders import OfficialOrder,OrderSnapshot,ReconcileResult
from orders_view import OrdersView
from stats_view import StatsView
from reminders import ReminderService
from reminders_view import ReminderView
from statistics_store import StatisticsStore

class OrderViewTests(unittest.TestCase):
    def setUp(self):
        self.root=tk.Tk();self.root.withdraw();self.addCleanup(self.root.destroy)
        self.callbacks=[]
        self.booking=SimpleNamespace(account='account',reconcile_orders=lambda:None)
        self.view=OrdersView(self.root,lambda:self.booking,lambda fn,done:self.callbacks.append(done))
        self.order=OfficialOrder('synthetic','','2026-12-18','19:30-21:00','周五','翔安','翔安健身房','16','14','67','active','有效预约')
    def test_refresh_discards_stale_account_result_and_enables_button(self):
        self.view.refresh();done=self.callbacks.pop()
        self.booking=SimpleNamespace(account='other')
        done(ReconcileResult(OrderSnapshot((self.order,),True,2)),None)
        self.assertEqual(self.view.records,());self.assertEqual(str(self.view.refresh_button['state']),'normal')
    def test_filters_paging_bounded_and_pending_worker(self):
        self.view.records=tuple(self.order for _ in range(45));self.view.render()
        self.assertEqual(len(self.view.tree.get_children()),20)
        self.view.move(1);self.assertEqual(self.view.page,1)
        self.view.move(1);self.assertEqual(len(self.view.tree.get_children()),5)
        self.view.kind.set('历史预约');self.view.filter_changed();self.assertEqual(self.view.tree.get_children(),())
        self.view.run_async=lambda *args:False
        self.view.refresh();self.assertEqual(str(self.view.refresh_button['state']),'normal')

class OtherViewsTests(unittest.TestCase):
    def test_statistics_actions_mapped_at_high_dpi_before_fonts_created(self):
        root=tk.Tk();root.attributes('-alpha',0)
        root.tk.call('tk','scaling',2.0)
        ttk.Style(root).configure('.',font=('Segoe UI',10))
        try:
            with TemporaryDirectory() as tmp:
                store=StatisticsStore(Path(tmp)/'stats.db');store.ready.wait(2)
                try:
                    view=StatsView(root,lambda:store,lambda:'account');view.pack(fill='both',expand=True)
                    for width,height in ((660,620),(860,760)):
                        root.geometry(f'{width}x{height}');root.update()
                        buttons=[]
                        def walk(widget):
                            for child in widget.winfo_children():
                                if child.winfo_class()=='TButton':buttons.append(child)
                                walk(child)
                        walk(view)
                        self.assertEqual(len(buttons),4)
                        for button in buttons:
                            self.assertTrue(button.winfo_ismapped(),button['text'])
                            self.assertLessEqual(button.winfo_rootx()-root.winfo_rootx()+button.winfo_width(),width,button['text'])
                finally:store.close()
        finally:root.destroy()

    def test_real_tk_statistics_and_reminder_controls(self):
        root=tk.Tk();root.withdraw()
        try:
            with TemporaryDirectory() as tmp:
                store=StatisticsStore(Path(tmp)/'stats.db');store.ready.wait(2)
                service=ReminderService(Path(tmp)/'reminders.db')
                try:
                    stats=StatsView(root,lambda:store,lambda:'account');stats.pack();stats.refresh()
                    self.assertIn('无样本',stats.text.get('1.0','end'))
                    view=ReminderView(root,service);view.pack();view.enabled.set(True);view.minutes.set('15');view.save()
                    self.assertTrue(service.enabled);self.assertEqual(service.minutes,15)
                    for width,height in ((660,620),(860,760)):
                        root.geometry(f'{width}x{height}');root.update_idletasks()
                    view.enabled.set(False);view.save();self.assertFalse(service.enabled)
                finally:service.close();store.close()
        finally:root.destroy()
