"""按需打开的全局日志明细表。"""
from platform_support import open_folder
import tkinter as tk
from tkinter import ttk
from diagnostics import DISPLAY_LIMIT, read_logs, read_exceptions, log_status, is_booking_success
from log_rows import parse_logs


class _SourceText(tk.Text):
    """Raw text buffer retained for clipboard and existing native integrations."""
    def yview(self, *args):
        return self.table.yview(*args) if hasattr(self, 'table') else super().yview(*args)

    def yview_moveto(self, fraction):
        return self.table.yview_moveto(fraction)

    def see(self, index):
        if hasattr(self, 'table') and self.table.get_children():
            self.table.see(self.table.get_children()[-1])


class LogWindow(tk.Toplevel):
    def __init__(self, parent):
        super().__init__(parent)
        self.title('厦大体育预约 · 运行日志')
        self.geometry('1080x650')
        self.minsize(660, 420)
        self.timer = None
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.sources = {}
        self.tables = {}
        self.rows = {}
        self.visible_rows = {}
        self._content = {}
        self.follow = tk.BooleanVar(self, True)
        self.module = tk.StringVar(self, '全部模块')
        self.status_filter = tk.StringVar(self, '全部状态')
        self.query = tk.StringVar(self, '')
        style = ttk.Style(self)
        style.configure('FitnessLogs.Treeview', background='#181b25',
                        fieldbackground='#181b25', foreground='#edf0f8', rowheight=33,
                        borderwidth=0)
        style.map('FitnessLogs.Treeview', background=[('selected', '#403661')],
                  foreground=[('selected', '#ffffff')])
        style.configure('FitnessLogs.Treeview.Heading', padding=(8, 9))
        body = ttk.Frame(self, padding=12)
        body.pack(fill='both', expand=True)
        ttk.Label(body, text='运行日志', font=('Microsoft YaHei UI', 15, 'bold')).pack(anchor='w')
        self.info = ttk.Label(body, text='最近 500 条 · 点击事件查看原文')
        self.info.pack(anchor='w', pady=(4, 8))
        actions = ttk.Frame(body)
        actions.pack(fill='x', pady=(0, 8))
        ttk.Button(actions, text='刷新', command=self.refresh).pack(side='left')
        ttk.Button(actions, text='复制日志', command=self.copy).pack(side='left', padx=8)
        ttk.Button(actions, text='打开日志目录', command=self.open_directory).pack(side='left')
        self.follow_button = ttk.Checkbutton(actions, text='自动滚动', variable=self.follow)
        self.follow_button.pack(side='right')
        filters = ttk.Frame(body)
        filters.pack(fill='x', pady=(0, 8))
        self.module_box = ttk.Combobox(filters, textvariable=self.module, values=('全部模块',),
                                      state='readonly', width=11)
        self.module_box.pack(side='left')
        self.state_box = ttk.Combobox(filters, textvariable=self.status_filter, values=('全部状态',),
                                     state='readonly', width=11)
        self.state_box.pack(side='left', padx=8)
        ttk.Label(filters, text='搜索').pack(side='left')
        search = ttk.Entry(filters, textvariable=self.query)
        search.pack(side='left', fill='x', expand=True, padx=(6, 0))
        self.tabs = ttk.Notebook(body)
        self.tabs.pack(fill='both', expand=True)
        self.text = self.make_table('全部日志')
        self.success_text = self.make_table('预约成功')
        self.exception_text = self.make_table('异常日志')
        ttk.Label(body, text='事件原文 · 选择表格行，或按 Enter 查看').pack(anchor='w', pady=(7, 2))
        self.detail = tk.Text(body, height=4, wrap='word', state='disabled',
                              font=('Consolas', 10), background='#11141d',
                              foreground='#cdd2e0', relief='flat', padx=9, pady=6)
        self.detail.pack(fill='x')
        self.follow.trace_add('write', self.follow_changed)
        for var in (self.module, self.status_filter, self.query):
            var.trace_add('write', lambda *_: self.render_all())
        self.tabs.bind('<<NotebookTabChanged>>', lambda _event: self.show_detail())
        self.refresh()
        self.timer = self.after(1000, self.tick)

    def make_table(self, title):
        area = ttk.Frame(self.tabs)
        self.tabs.add(area, text=title)
        columns = ('time', 'module', 'status', 'message', 'http', 'duration', 'interval')
        tree = ttk.Treeview(area, columns=columns, show='headings', selectmode='extended',
                            style='FitnessLogs.Treeview')
        for key, label, width, anchor in (
                ('time','时间',104,'w'), ('module','模块',70,'w'),
                ('status','业务状态',100,'w'), ('message','事件',360,'w'),
                ('http','HTTP',55,'e'), ('duration','耗时',80,'e'),
                ('interval','间隔',76,'e')):
            tree.heading(key, text=label)
            tree.column(key, width=width, minwidth=width if key != 'message' else 160,
                        stretch=key == 'message', anchor=anchor)
        vertical = ttk.Scrollbar(area, orient='vertical', command=tree.yview)
        horizontal = ttk.Scrollbar(area, orient='horizontal', command=tree.xview)
        tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        vertical.pack(side='right', fill='y')
        horizontal.pack(side='bottom', fill='x')
        tree.pack(fill='both', expand=True)
        for tag, color in (('success','#70e4b3'), ('error','#ff9eae'),
                           ('warning','#ffd08b'), ('cancel','#cfbfff'), ('info','#b1cafa')):
            tree.tag_configure(tag, foreground=color)
        tree.bind('<<TreeviewSelect>>', lambda _event: self.show_detail())
        tree.bind('<Return>', lambda _event: self.show_detail(focus=True))
        tree.bind('<Double-1>', lambda _event: self.show_detail(focus=True))
        tree.bind('<Control-a>', lambda _event: self.select_all())
        source = _SourceText(area, state='disabled')
        source.table = tree
        source.tag_configure('success', foreground='#126231', background='#e9f7ee')
        self.tables[source] = tree
        self.sources[str(area)] = source
        self.rows[source] = []
        self.visible_rows[source] = []
        return source

    @staticmethod
    def status_style(status):
        if status in ('预约成功','成功','已登录','已同步','已送达','已确认'):
            return '✓ ' + status, 'success'
        if any(word in status for word in ('失败','异常','错误')):
            return '× ' + status, 'error'
        if any(word in status for word in ('限流','重试','警告','待核对')):
            return '⚠ ' + status, 'warning'
        if '取消' in status:
            return '↶ ' + status, 'cancel'
        if any(word in status for word in ('等待','停止','无余量','已满')):
            return '◷ ' + status, 'info'
        return '○ ' + status, 'info'

    def current_text(self):
        return self.sources[self.tabs.select()]

    def follow_changed(self, *_args):
        if self.follow.get():
            for tree in self.tables.values():
                rows = tree.get_children()
                if rows:
                    tree.see(rows[-1])

    def render_all(self):
        if not hasattr(self, 'detail'):
            return
        for source in self.tables:
            self.render(source)
        self.show_detail()

    def render(self, source):
        tree = self.tables[source]
        previous = tree.yview()
        at_bottom = previous[1] >= .999
        selected = [self.visible_rows[source][int(i)].get('raw','')
                    for i in tree.selection() if int(i) < len(self.visible_rows[source])]
        query = self.query.get().strip().casefold()
        rows = [row for row in self.rows[source]
                if (self.module.get() == '全部模块' or row.get('module') == self.module.get())
                and (self.status_filter.get() == '全部状态' or row.get('status') == self.status_filter.get())
                and (not query or query in row.get('raw','').casefold()
                     or query in ' '.join(str(v) for v in row.values()).casefold())]
        tree.delete(*tree.get_children())
        self.visible_rows[source] = rows
        for i, row in enumerate(rows):
            label, tag = self.status_style(row.get('status',''))
            tree.insert('', 'end', iid=str(i), values=(
                row.get('time',''), row.get('module',''), label, row.get('message',''),
                row.get('http','') or '—', row.get('duration','') or '—',
                row.get('interval','') or '—'), tags=(tag,))
            if row.get('raw','') in selected:
                tree.selection_add(str(i))
        if self.follow.get() and at_bottom and rows:
            tree.see(str(len(rows)-1))
        else:
            tree.yview_moveto(previous[0])

    def refresh(self):
        changed = False
        for source, content in zip((self.text, self.success_text, self.exception_text),
                                   (*read_logs(), read_exceptions())):
            if content == self._content.get(source):
                continue
            self._content[source] = content
            source.configure(state='normal')
            source.delete('1.0', 'end')
            source.insert('1.0', content)
            for number, line in enumerate(content.splitlines(), 1):
                if is_booking_success(line):
                    source.tag_add('success', f'{number}.0', f'{number}.end')
            source.configure(state='disabled')
            self.rows[source] = parse_logs(content)[-DISPLAY_LIMIT:]
            changed = True
        if changed:
            rows = [row for entries in self.rows.values() for row in entries]
            self.module_box.configure(values=['全部模块'] + sorted({r.get('module','') for r in rows if r.get('module')}))
            self.state_box.configure(values=['全部状态'] + sorted({r.get('status','') for r in rows if r.get('status')}))
            self.render_all()
        path, error = log_status()
        self.info.configure(text=error or ('最近 500 条 · 按模块、状态和关键词筛选 · 选择事件查看原文' if path else '日志尚未初始化'))

    def show_detail(self, focus=False):
        if not hasattr(self, 'detail'):
            return 'break'
        source = self.current_text()
        selection = self.tables[source].selection()
        content = '\n\n'.join(self.visible_rows[source][int(i)].get('raw','')
                                for i in selection if int(i) < len(self.visible_rows[source]))
        self.detail.configure(state='normal')
        self.detail.delete('1.0', 'end')
        self.detail.insert('1.0', content)
        self.detail.configure(state='disabled')
        if focus:
            self.detail.focus_set()
        return 'break'

    def tick(self):
        self.refresh()
        self.timer = self.after(1000, self.tick)

    def copy(self):
        try:
            source = self.current_text()
            self.clipboard_clear()
            self.clipboard_append('\n'.join(row.get('raw','') for row in self.visible_rows[source]))
            self.info.configure(text='当前筛选日志已复制')
        except tk.TclError:
            self.info.configure(text='无法复制，请重试')

    def select_all(self, _event=None):
        source = self.current_text()
        source.tag_add('sel', '1.0', 'end-1c')
        tree = self.tables[source]
        tree.selection_set(tree.get_children())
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
