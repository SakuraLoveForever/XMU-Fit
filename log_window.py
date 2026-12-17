"""按需打开的独立日志窗口。"""
from platform_support import open_folder
import os
import tkinter as tk
from tkinter import ttk
from diagnostics import read_logs, read_exceptions, log_status, is_booking_success


class LogWindow(tk.Toplevel):
    def __init__(self, parent):
        super().__init__(parent)
        self.title('翔安健身房 · 运行日志')
        self.geometry('920x560')
        self.minsize(520, 320)
        self.timer = None
        self.protocol('WM_DELETE_WINDOW', self.close)
        body = ttk.Frame(self, padding=12)
        body.pack(fill='both', expand=True)
        ttk.Label(body, text='运行日志', font=('Microsoft YaHei UI', 15, 'bold')).pack(anchor='w')
        self.info = ttk.Label(body, text='每页最多显示最近 100 条，预约成功以绿色标注。')
        self.info.pack(anchor='w', pady=(4, 8))
        actions = ttk.Frame(body)
        actions.pack(fill='x', pady=(0, 8))
        ttk.Button(actions, text='刷新', command=self.refresh).pack(side='left')
        ttk.Button(actions, text='复制日志', command=self.copy).pack(side='left', padx=8)
        ttk.Button(actions, text='打开日志目录', command=self.open_directory).pack(side='left')
        self.tabs = ttk.Notebook(body)
        self.tabs.pack(fill='both', expand=True)
        self.text = self.make_text('全部日志')
        self.success_text = self.make_text('预约成功')
        self.exception_text = self.make_text('异常日志')
        self.refresh()
        self.tick()

    def make_text(self, title):
        area = ttk.Frame(self.tabs)
        self.tabs.add(area, text=title)
        text = tk.Text(area, wrap='none', state='disabled', font=('Consolas', 10),
                       background='#ffffff', foreground='#24344b')
        vertical = ttk.Scrollbar(area, orient='vertical', command=text.yview)
        horizontal = ttk.Scrollbar(area, orient='horizontal', command=text.xview)
        text.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        vertical.pack(side='right', fill='y')
        horizontal.pack(side='bottom', fill='x')
        text.pack(fill='both', expand=True)
        text.tag_configure('success', foreground='#126231', background='#e9f7ee')
        text.bind('<Control-a>', self.select_all)
        return text

    def current_text(self):
        return (self.text, self.success_text, self.exception_text)[self.tabs.index('current')]

    def refresh(self):
        for text, content in zip((self.text, self.success_text, self.exception_text), (*read_logs(), read_exceptions())):
            previous = text.yview()
            bottom = not text.get('1.0', 'end-1c') or previous[1] >= .999
            if content != text.get('1.0', 'end-1c'):
                text.configure(state='normal')
                text.delete('1.0', 'end')
                text.insert('1.0', content)
                for number, line in enumerate(content.splitlines(), 1):
                    if is_booking_success(line):
                        text.tag_add('success', f'{number}.0', f'{number}.end')
                text.configure(state='disabled')
                if bottom:
                    text.see('end')
                else:
                    text.yview_moveto(previous[0])
        path, error = log_status()
        self.info.configure(text=error or ('每页最多 100 条 · 预约成功以绿色标注' if path else '日志尚未初始化'))

    def tick(self):
        self.refresh()
        self.timer = self.after(1000, self.tick)

    def copy(self):
        try:
            self.clipboard_clear()
            self.clipboard_append(self.current_text().get('1.0', 'end-1c'))
            self.info.configure(text='日志已复制')
        except tk.TclError:
            self.info.configure(text='无法复制，请重试')

    def select_all(self, _event=None):
        text = _event.widget if _event is not None else self.current_text()
        text.tag_add('sel', '1.0', 'end-1c')
        return 'break'

    def open_directory(self):
        path, _ = log_status()
        try:
            if path is None or not path.parent.is_dir():
                raise OSError()
            open_folder(path.parent)
        except OSError:
            self.info.configure(text='无法打开日志目录，请检查目录是否存在')

    def close(self):
        if self.timer:
            self.after_cancel(self.timer)
            self.timer = None
        self.destroy()
