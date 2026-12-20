"""可选异常事件通知，默认全部关闭。"""
import tkinter as tk
from tkinter import ttk
from event_notifications import KINDS

class EventNotificationsView(ttk.LabelFrame):
    def __init__(self,parent,notifier):
        super().__init__(parent,text='可选异常事件提醒（飞书）',padding=10)
        self.notifier=notifier;self.values={};self.scheduler=self.winfo_toplevel()
        for kind,label in KINDS.items():
            var=tk.BooleanVar(value=notifier.settings[kind]);self.values[kind]=var
            ttk.Checkbutton(self,text=label,variable=var).pack(anchor='w')
        ttk.Button(self,text='保存异常提醒开关',command=self.save).pack(anchor='w',pady=5)
        self.label=ttk.Label(self,text=notifier.status,wraplength=420);self.label.pack(anchor='w')
        ttk.Label(self,text='每账号/目标日期/事件最多一条，预检按计划时刻去重；未知送达不重发。\n退出程序后不再发送；接口接收不代表用户已看到。',wraplength=420).pack(anchor='w',pady=5)
        self.timer=self.scheduler.after(1000,self.tick);self.bind('<Destroy>',self.destroyed,add='+')
    def save(self):
        try:self.notifier.configure(**{k:v.get() for k,v in self.values.items()});self.label.config(text=self.notifier.status)
        except OSError:self.label.config(text='异常通知设置保存失败，未新增发送')
    def tick(self):
        self.label.config(text=self.notifier.status);self.timer=self.scheduler.after(1000,self.tick)
    def destroyed(self,event):
        if event.widget is self:
            try:self.scheduler.after_cancel(self.timer)
            except tk.TclError:pass
