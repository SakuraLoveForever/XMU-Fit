import tkinter as tk
from tkinter import ttk,messagebox
from datetime import datetime
from reminders import BJ

class StatsView(ttk.Frame):
    def __init__(self,parent,store_provider,account_provider,run_async=None,*,venue_provider=None):
        super().__init__(parent,padding=12)
        self.provider,self.account,self.run_async=store_provider,account_provider,run_async
        self.venue_provider=venue_provider or (lambda: (None, ''))
        self.days=7;self.generation=0
        row=ttk.Frame(self);row.pack(fill='x')
        for days in (7,30):ttk.Button(row,text=f'近{days}天',command=lambda d=days:self.refresh(d)).pack(side='left',padx=3)
        ttk.Button(row,text='清空统计',command=self.clear).pack(side='left',padx=3)
        row=ttk.Frame(self);row.pack(fill='x',pady=(4,0))
        self.retention=tk.StringVar(value='30')
        ttk.Label(row,text='保留天数').pack(side='left',padx=3)
        ttk.Entry(row,textvariable=self.retention,width=5).pack(side='left')
        ttk.Button(row,text='应用',command=self.apply_retention).pack(side='left',padx=3)
        ttk.Label(self,text='只复用正常查询；变化不等于退票，缺采样不能认定无空位。',wraplength=530).pack(fill='x',pady=6)
        frame=ttk.Frame(self);frame.pack(fill='both',expand=True)
        self.text=tk.Text(frame,wrap='word',state='disabled',height=10)
        sy=ttk.Scrollbar(frame,orient='vertical',command=self.text.yview);self.text.configure(yscrollcommand=sy.set)
        self.text.pack(side='left',fill='both',expand=True);sy.pack(side='right',fill='y')

    def show(self,text):
        self.text.configure(state='normal');self.text.delete('1.0','end');self.text.insert('1.0',text);self.text.configure(state='disabled')

    def refresh(self,days=7):
        self.days=days;self.generation+=1;generation=self.generation;account=self.account()
        venue,label=self.venue_provider()
        store=self.provider()
        self.retention.set(str(store.retention_days))
        def done(data,error):
            if generation!=self.generation or account!=self.account() or venue!=self.venue_provider()[0]:return
            if error:self.show('统计读取失败；预约继续独立运行。');return
            def value(number,suffix=''):return '无样本' if number is None else f'{number:.2f}'+suffix
            lines=[f'近{days}天，按当前账号与目标日期去重',
                f"任务成功率 {value(data['success_rate']*100 if data['success_rate'] is not None else None,'%')}，确认 {data['confirmed']} / 已授权目标日 {data['targets']}（含等待/失败/停止/未知）；未知 {data['unknown']}",
                f"定时成功 {data['scheduled_success']}，监控成功 {data['monitor_success']}；平均成功等待 {value(data['wait_seconds'],'秒')}",
                f"验证码通过 {value(data['captcha_rate']*100 if data['captcha_rate'] is not None else None,'%')}（{data['captcha_samples']} 个确认样本）；平均响应 {value(data['response_ms'],'ms')}",
                f"本次统计模块运行 {data['uptime_seconds']:.0f} 秒；可观察空位时长下界 {data['observed_available_seconds']:.0f} 秒；缺采样段 {data['gaps']}",
                '连续相同余量只更新采样心跳；长间隔拆段，持续时长不跨缺口。首次观察不宣称首次放票。', '', '星期/小时观察到空位的段数（北京时间；包括首次观察和缺口后再次观察）：']
            if label:lines.insert(4, f'余量统计仅包含 {label}，不含旧版未区分场馆的样本。')
            lines += [f'星期{week} {hour:02}:00：{count}' for (week,hour),count in sorted(data['appearances'].items())]
            lines += ['', '余量变化趋势：']
            for _,day,slot,first,last,remaining,occupation,count,appearance in data['rows']:
                stamp=datetime.fromtimestamp(first,BJ).strftime('%m-%d %H:%M:%S')
                lines.append(f'{stamp} | {day} {slot} | 余量{remaining} | {occupation} | {appearance} | {count}次采样')
            if not data['rows']:lines.append('无余量样本；请在系统设置启用统计并正常查询。')
            if data['error']:lines.append(data['error'])
            self.show('\n'.join(lines))
        # Independent reader lane: never claim App.work's booking worker.
        def read():
            return store.details(days,account,venue=venue)
        if self.run_async:self.run_async(read,done)
        else:done(read(),None)

    def apply_retention(self):
        try:
            days=int(self.retention.get())
            if not 1<=days<=365:raise ValueError()
            self.provider().set_retention(days)
            self.show('保留期限已应用；下次正常采样自动清理。')
        except (ValueError,OSError):self.show('保留天数应为1–365，且数据目录可写。')

    def clear(self):
        if messagebox.askyesno('清空统计','清除全部账号余量和统计任务记录？不会删除预约防重。',parent=self):
            self.provider().clear();self.show('已提交清空；稍后刷新。')
