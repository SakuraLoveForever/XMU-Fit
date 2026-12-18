"""我的预约页面；不显示姓名、学号、订单标识或核销码。"""
import tkinter as tk
from tkinter import ttk, messagebox
from contextlib import contextmanager, nullcontext
from dataclasses import replace
import queue
import threading
from orders import OrdersError, OfficialOrder

class OrdersView(ttk.Frame):
    PAGE_SIZE = 20
    def __init__(self, parent, booking_provider, run_async, on_reconciled=None, reader_factory=None, history_load=None, query_allowed=None):
        super().__init__(parent, padding=8)
        self.provider, self.run_async = booking_provider, run_async
        self.reader_factory = reader_factory
        self.query_allowed = query_allowed or (lambda: "")
        self.history_load = history_load or (lambda name: {})
        self._keep_history = False
        self._cancel = threading.Event()
        self._updates = queue.Queue()
        self._receipts = ()
        self._official = ()
        self._closed = False
        self.loading = False
        self._timer = self.after(80, self._drain_updates)
        self.on_reconciled = on_reconciled or (lambda result:None)
        self.generation = 0
        self.account = None
        self.records = ()
        self.page = 0
        self.kind = tk.StringVar(value='有效预约')
        self.status = tk.StringVar(value='请刷新官方记录')
        top = ttk.Frame(self)
        top.pack(fill='x')
        self.refresh_button=ttk.Button(top,text='刷新并核对官方记录',command=self.refresh)
        self.refresh_button.pack(side='left')
        combo=ttk.Combobox(top,textvariable=self.kind,values=('有效预约','历史预约','全部记录'),state='readonly',width=12)
        combo.pack(side='left',padx=8)
        combo.bind('<<ComboboxSelected>>',self.filter_changed)
        ttk.Label(self,textvariable=self.status,wraplength=550).pack(fill='x',pady=6)
        frame=ttk.Frame(self)
        frame.pack(fill='both',expand=True)
        columns=('date','week','time','campus','venue','status')
        self.tree=ttk.Treeview(frame,columns=columns,show='headings',height=8)
        for c,label,width in zip(columns,('日期','星期','时段','校区','场馆','状态'),(100,50,110,60,160,160)):
            self.tree.heading(c,text=label)
            self.tree.column(c,width=width,minwidth=45)
        sy=ttk.Scrollbar(frame,orient='vertical',command=self.tree.yview)
        sx=ttk.Scrollbar(frame,orient='horizontal',command=self.tree.xview)
        self.tree.configure(yscrollcommand=sy.set,xscrollcommand=sx.set)
        self.tree.grid(row=0,column=0,sticky='nsew'); sy.grid(row=0,column=1,sticky='ns'); sx.grid(row=1,column=0,sticky='ew')
        frame.rowconfigure(0,weight=1); frame.columnconfigure(0,weight=1)
        bottom=ttk.Frame(self);bottom.pack(fill='x',pady=6)
        ttk.Button(bottom,text='上一页',command=lambda:self.move(-1)).pack(side='left')
        self.page_text=tk.StringVar(value='第 1 页')
        ttk.Label(bottom,textvariable=self.page_text).pack(side='left',padx=8)
        ttk.Button(bottom,text='下一页',command=lambda:self.move(1)).pack(side='left')
        ttk.Button(bottom,text='所选详情 / 人工核对',command=self.details).pack(side='right')
        self.tree.bind('<Double-1>',lambda _:self.details())
        self.tree.bind('<Return>',lambda _:self.details())
        self.bind('<Destroy>',lambda event:self.close() if event.widget is self else None)

    def filter_changed(self, _event=None):
        self.page=0;self.render()

    def filtered(self):
        kind=self.kind.get()
        return [r for r in self.records if kind=='全部记录' or (kind=='有效预约' and r.state=='active') or (kind=='历史预约' and r.state in ('cancelled','ended'))]

    def move(self, amount):
        count=len(self.filtered())
        self.page=max(0,min((max(count,1)-1)//self.PAGE_SIZE,self.page+amount));self.render()

    def clear_account(self):
        self._cancel.set()
        self.loading=False
        self._receipts=();self._official=()
        self.generation+=1;self.account=None;self.records=();self.page=0;self.render()
        self.status.set('账号已切换，请刷新官方记录')
        self.refresh_button.configure(state='normal')

    def _merge(self, records):
        if self._keep_history:
            records = self._with_history(records)
        self._official = tuple(records)
        def matches(receipt, row):
            if receipt.order_id and row.order_id:
                if receipt.order_id != row.order_id:
                    return False
                if (row.state == 'cancelled' and row.whole_cancelled and not row.date and not row.time):
                    # An empty-detail cancellation identifies the containing
                    # order only. Require a unique receipt and official row.
                    return (sum(r.order_id == receipt.order_id for r in self._receipts) == 1 and
                            sum(r.order_id == receipt.order_id for r in records) == 1)
                if row.state not in ('active','cancelled','ended'):
                    return False
                if any(left and right and left != right for left,right in
                       ((receipt.stadium_id,row.stadium_id),(receipt.venue_id,row.venue_id),
                        (receipt.area_id,row.area_id))):
                    return False
                return receipt.date == row.date and receipt.time == row.time
            if row.state != 'active':
                return False
            if receipt.date != row.date or receipt.time != row.time:
                return False
            if all((receipt.stadium_id,receipt.venue_id,receipt.area_id,row.stadium_id,row.venue_id,row.area_id)):
                return (receipt.stadium_id,receipt.venue_id,receipt.area_id) == (row.stadium_id,row.venue_id,row.area_id)
            # Presentation-only fallback. Never used to unlock or authorize cancellation.
            return bool(receipt.venue and row.venue and
                        receipt.venue in row.venue.split(' / ') and
                        receipt.campus == row.campus)
        self._receipts = tuple(r for r in self._receipts if sum(matches(r,o) for o in records) != 1)
        self.records = self._receipts + self._official
        self.render()

    def _with_history(self, records):
        incoming = tuple(records)
        ids = {row.order_id for row in incoming if row.date or row.state == 'active'}
        retained = tuple(row for row in self._official if row.state != 'active' and row.order_id not in ids)
        retained_ids = {row.order_id for row in retained}
        return retained + tuple(row for row in incoming if row.date or row.order_id not in retained_ids)

    def pause_for_booking(self, reason="预约任务执行中"):
        """Invalidate only the display read. In-flight HTTP may finish."""
        if self.loading:
            self._cancel.set()
            self.generation += 1
            self.loading = False
        self.status.set(reason + "，我的预约暂仅显示缓存和本地回执；任务结束后可刷新")
        self.refresh_button.configure(state='normal')

    @contextmanager
    def _reader_lock(self, booking, cancelled):
        # A cancelled display reader must not wait behind an order submission
        # and later acquire its lock to reconcile an obsolete snapshot.
        while not booking._lock.acquire(blocking=False):
            if cancelled.wait(.02):
                raise OrdersError('cancelled', '旧查询已取消')
        try:
            if cancelled.is_set():
                raise OrdersError('cancelled', '旧查询已取消')
            yield
        finally:
            booking._lock.release()

    def open_cached(self):
        booking = self.provider()
        if booking is None:
            self.clear_account()
            self.status.set('请先登录')
            return
        if self.account != booking.account:
            self.clear_account()
            self.account = booking.account
        try:
            saved = self.history_load('orders-history-' + booking.account) or {}
            entries = saved.get('records', ()) or [row for values in saved.get('details', {}).values() for row in values]
            records = tuple(OfficialOrder(**row) for row in entries)
            ids = {row.order_id for row in self._official}
            self._merge(self._official + tuple(row for row in records if row.state != 'active' and row.order_id not in ids))
        except (OSError, TypeError, ValueError, AttributeError):
            pass
        if self.loading:
            return
        self.refresh(cached=True)

    def add_receipt(self, slot, account):
        current = self.provider()
        if current is None or current.account != account:
            return
        if self.account != account:
            self.clear_account()
            self.account = account
        receipt = OfficialOrder(str(getattr(slot,'confirmed_id','')), '', slot.date, slot.time, getattr(slot,'week_name',''),
            getattr(slot,'campus','翔安'), getattr(slot,'venue','') or getattr(slot,'area_name',''),
            str(getattr(slot,'stadium_id',getattr(current,'STADIUM','16'))), str(getattr(slot,'venue_id',getattr(current,'VENUE','14'))),
            str(getattr(slot,'area_id',getattr(slot,'column_id',''))), 'active', '预约成功 · 待官方同步')
        key = lambda row:(row.date,row.time,row.stadium_id,row.venue_id,row.area_id)
        self._receipts = tuple(r for r in self._receipts if key(r)!=key(receipt)) + (receipt,)
        self._merge(self._official)
        self.status.set('预约成功，正在等待官方记录同步')

    def _drain_updates(self):
        self._timer = None
        if self._closed:
            return
        try:
            while True:
                generation, account, records = self._updates.get_nowait()
                current = self.provider()
                if generation == self.generation and current and current.account == account:
                    self._merge(records)
                    self.status.set('有效预约已显示，正在补全官方详情…')
        except queue.Empty:
            pass
        self._timer = self.after(80,self._drain_updates)

    def close(self):
        self._closed = True
        self.loading = False
        self._cancel.set()
        if self._timer:
            self.after_cancel(self._timer)
            self._timer = None

    def refresh(self, *, active_only=False, cached=False):
        booking=self.provider()
        if booking is None:
            self.clear_account();self.status.set('请先登录');return
        reason = self.query_allowed()
        if reason:
            self.pause_for_booking(reason)
            return
        self._cancel.set()
        self._cancel = cancelled = threading.Event()
        self.loading = True
        self._keep_history = True
        self.generation+=1
        generation=self.generation
        if self.account != booking.account:
            self._receipts=();self._official=();self.records=()
        self.account=booking.account
        self.page=0;self.render()
        self.status.set('正在读取官方预约，已有记录保留显示…')
        self.refresh_button.configure(state='disabled')
        def done(result,error):
            current=self.provider()
            if generation!=self.generation or self._closed:return
            self.loading = False
            self._drain_pending(generation,booking.account)
            self.refresh_button.configure(state='normal')
            if current is None or current.account!=booking.account:
                self.clear_account();return
            if error:
                self.status.set(str(error) if isinstance(error,OrdersError) else '查询失败，请检查网络；保留已有记录与防重')
                return
            self.on_reconciled(result)
            snapshot=result.snapshot
            saver = getattr(read, 'save_history', None) if self.reader_factory else None
            save_warning = ''
            if callable(saver):
                try:
                    saver()
                except Exception:
                    save_warning = '历史记录暂未保存，当前查询结果仍可查看。'
            # Partial/automatic reads never erase previously displayed history.
            self._keep_history = active_only or not snapshot.complete
            self._merge(snapshot.records)
            self.status.set(f'有效场次 {snapshot.active_count}；共 {len(snapshot.records)} 场，读取 {snapshot.pages} 页。'+(save_warning or snapshot.warning or ('已保留历史记录，仅同步当前预约' if active_only else '暂无记录' if not self.records else '官方核对完成')))
        if self.reader_factory:
            if active_only:
                read = self.reader_factory(booking, active_only=True)
            elif cached:
                read = self.reader_factory(booking, cached=True)
            else:
                read = self.reader_factory(booking)
            def work():
                def progress(_text):
                    if cancelled.is_set():
                        raise OrdersError('cancelled','旧查询已取消')
                def partial(records):
                    progress('')
                    self._updates.put((generation,booking.account,records))
                snapshot = read(progress,partial)
                progress('')
                guard = getattr(read, 'safe_to_unlock', None)
                with self._reader_lock(booking, cancelled) if guard else nullcontext():
                    progress('')
                    if cached or guard and not guard():
                        snapshot = replace(snapshot,history_omitted=True)
                    return booking.reconcile_orders(snapshot)
        else:
            work = booking.reconcile_orders
        if self.run_async(work,done) is False:
            self.loading = False
            self.refresh_button.configure(state='normal')
            self.status.set('官方记录正在查询，请稍后刷新')

    def _drain_pending(self, generation, account):
        try:
            while True:
                saved_generation,saved_account,records=self._updates.get_nowait()
                if saved_generation==generation and saved_account==account:
                    self._merge(records)
        except queue.Empty:
            pass

    def render(self):
        self.tree.delete(*self.tree.get_children())
        rows=self.filtered()
        self.visible=rows[self.page*self.PAGE_SIZE:(self.page+1)*self.PAGE_SIZE]
        for i,r in enumerate(self.visible):
            self.tree.insert('', 'end',iid=str(i),values=(r.date,r.week,r.time,r.campus,r.venue,r.status_text))
        self.page_text.set(f'第 {self.page+1} / {max(1,(len(rows)+self.PAGE_SIZE-1)//self.PAGE_SIZE)} 页')

    def details(self):
        selected=self.tree.selection()
        if selected:
            r=self.visible[int(selected[0])]
            messagebox.showinfo('官方预约详情',r.public_details+'\n\n请在学校官方小程序核对；此处不显示核销码，也不执行取消。',parent=self)
