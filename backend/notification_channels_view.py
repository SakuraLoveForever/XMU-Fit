import sys
import tkinter as tk
from tkinter import ttk,messagebox
from notification_channels import CHANNELS

class NotificationChannelsView(ttk.LabelFrame):
    def __init__(self,parent,hub,on_changed=None):
        system_name='macOS' if sys.platform=='darwin' else 'Windows'
        super().__init__(parent,text='通知渠道',padding=10)
        self.hub=hub;self.on_changed=on_changed or (lambda:None);self.scheduler=self.winfo_toplevel();self.values={};self.labels={}
        for key,label in [('pushplus','PushPlus微信通知'),('windows',system_name+'系统通知'),('sound','系统通知提示音（不改变系统音量）')]:
            value=tk.BooleanVar(value=hub.settings[key]);self.values[key]=value
            ttk.Checkbutton(self,text=label,variable=value).pack(anchor='w')
        ttk.Label(self,text=('PushPlus Token（只在本机填写，保存至当前用户钥匙串）' if sys.platform=='darwin' else 'PushPlus Token（只在本机填写，当前用户DPAPI加密）')).pack(anchor='w')
        self.smtp_values={}
        for key,label in [('email','邮件通知'),('serverchan','Server 酱通知')]:
            self.values[key]=tk.BooleanVar(value=hub.settings[key])
            ttk.Checkbutton(self,text=label,variable=self.values[key]).pack(anchor='w')
        for key,label in [('host','SMTP服务器'),('port','SMTP端口'),('security','连接安全 ssl / starttls'),('username','SMTP账号'),('sender','发件邮箱'),('recipient','收件邮箱'),('password','SMTP授权码（留空保留）')]:
            ttk.Label(self,text=label).pack(anchor='w')
            self.smtp_values[key]=tk.StringVar(value='' if key=='password' else str(hub.smtp.get(key,'')))
            ttk.Entry(self,textvariable=self.smtp_values[key],show='●' if key=='password' else '',width=34).pack(anchor='w')
        ttk.Label(self,text='Server 酱 SendKey（留空保留）').pack(anchor='w')
        self.sendkey=tk.StringVar()
        ttk.Entry(self,textvariable=self.sendkey,show='●',width=34).pack(anchor='w')
        for channel,label in [('email','邮件'),('serverchan','Server 酱')]:
            ttk.Button(self,text='清除'+label+'凭据',command=lambda c=channel:self.clear_credentials(c)).pack(anchor='w')
        self.category_values={}
        for kind,label in [('booking_success','预约成功'),('events','异常事件'),('fitness_reminder','健身前提醒'),('preflight_failed','开抢前预检失败')]:
            row=ttk.Frame(self);row.pack(anchor='w')
            ttk.Label(row,text=label,width=12).pack(side='left')
            for channel,name in [('pushplus','微信'),('windows',system_name),('email','邮件'),('serverchan','Server 酱')]:
                value=tk.BooleanVar(value=hub.categories[kind][channel]);self.category_values[kind,channel]=value
                ttk.Checkbutton(row,text=name,variable=value).pack(side='left')
        self.event_values={}
        from event_notifications import KINDS
        for kind,label in KINDS.items():
            if kind=='preflight_failed':continue
            row=ttk.Frame(self);row.pack(anchor='w')
            ttk.Label(row,text=label,width=30).pack(side='left')
            for channel,name in [('pushplus','微信'),('windows',system_name if sys.platform=='darwin' else '系统'),('email','邮件'),('serverchan','Server 酱')]:
                value=tk.BooleanVar(value=hub.event_filters[kind][channel]);self.event_values[kind,channel]=value
                ttk.Checkbutton(row,text=name,variable=value).pack(side='left')
        self.token=tk.StringVar();ttk.Entry(self,textvariable=self.token,show='●',width=34).pack(anchor='w',pady=4)
        ttk.Label(self,text='留空保留已存Token；首次使用需在PushPlus关注公众号并获取Token。',wraplength=420).pack(anchor='w')
        ttk.Button(self,text='保存渠道设置',command=self.save).pack(anchor='w',pady=4)
        ttk.Button(self,text='清除Token并停用微信通知',command=self.clear_token).pack(anchor='w')
        for channel,label in [('pushplus','微信'),('windows',system_name),('email','邮件'),('serverchan','Server 酱')]:
            row=ttk.Frame(self);row.pack(anchor='w',pady=4)
            ttk.Button(row,text=label+'测试',command=lambda c=channel:self.test(c)).pack(side='left')
            ttk.Button(row,text='手动重试',command=lambda c=channel:self.retry(c)).pack(side='left')
            ttk.Button(row,text='清除待发',command=lambda c=channel:self.clear(c)).pack(side='left')
            status=ttk.Label(self,text=hub.status[channel],wraplength=420);status.pack(anchor='w');self.labels[channel]=status
        ttk.Label(self,text='平台/系统已接收不代表微信投递成功或用户已读。\n未知送达不自动重发；手动重试可能重复。每轮最多自动尝试5次。\n飞书仍使用原有独立队列；退出程序后不再通知。',wraplength=420).pack(anchor='w',pady=5)
        self.timer=self.scheduler.after(500,self.tick);self.bind('<Destroy>',self.destroyed,add='+')
    def save(self):
        try:
            self.hub.configure(**{k:v.get() for k,v in self.values.items()},token=self.token.get() or None,smtp={k:v.get() for k,v in self.smtp_values.items()},sendkey=self.sendkey.get(),categories={k:{c:self.category_values[k,c].get() for c in CHANNELS} for k in self.hub.categories},events={k:{c:self.event_values[k,c].get() if (k,c) in self.event_values else self.hub.event_filters[k][c] for c in CHANNELS} for k in self.hub.event_filters})
            self.token.set('');self.sendkey.set('');self.smtp_values['password'].set('');self.on_changed()
        except ValueError as error:self.labels['pushplus'].config(text=str(error))
        except OSError:self.labels['pushplus'].config(text='通知设置未保存，请稍后重试')
    def clear_credentials(self,c):
        self.hub.clear_credentials(c);self.values[c].set(False)
        if c=='email':self.smtp_values['password'].set('')
        else:self.sendkey.set('')
    def clear_token(self):
        self.hub.clear_token();self.token.set('');self.values['pushplus'].set(False)
    def test(self,c):
        if messagebox.askyesno('通知测试','立即发送一条真实渠道测试消息？不代表预约成功。',parent=self):self.hub.test(c)
    def retry(self,c):
        if messagebox.askyesno('手动重试','重试未接收或未知送达的通知？未知项可能重复。已接收项不会重发，明确开启新一轮最多5次自动尝试。',parent=self):self.hub.retry(c,allow_unknown=True)
    def clear(self,c):
        if messagebox.askyesno('清除待发','停止这些待发通知？防重记录会保留。',parent=self):self.hub.clear(c)
    def tick(self):
        self.hub.tick()
        for channel in CHANNELS:self.labels[channel].config(text=self.hub.status[channel])
        self.timer=self.scheduler.after(500,self.tick)
    def destroyed(self,event):
        if event.widget is self:
            try:self.scheduler.after_cancel(self.timer)
            except tk.TclError:pass
