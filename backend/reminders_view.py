import tkinter as tk
from tkinter import ttk

class ReminderView(ttk.LabelFrame):
    def __init__(self,parent,service):
        super().__init__(parent,text='健身前提醒（退出后不提醒）',padding=8)
        self.service=service
        self.enabled=tk.BooleanVar(value=service.enabled)
        self.minutes=tk.StringVar(value=str(service.minutes))
        self.desktop=tk.BooleanVar(value=service.desktop)
        self.feishu=tk.BooleanVar(value=service.feishu)
        self.wechat=tk.BooleanVar(value=service.wechat)
        self.system=tk.BooleanVar(value=service.system)
        self.email=tk.BooleanVar(value=service.email)
        self.serverchan=tk.BooleanVar(value=service.serverchan)
        ttk.Checkbutton(self,text='启用提醒',variable=self.enabled).grid(row=0,column=0,sticky='w')
        ttk.Label(self,text='提前分钟').grid(row=0,column=1)
        ttk.Combobox(self,textvariable=self.minutes,values=('15','30','60'),width=6).grid(row=0,column=2)
        ttk.Checkbutton(self,text='程序内提示',variable=self.desktop).grid(row=1,column=0,sticky='w')
        ttk.Checkbutton(self,text='现有飞书渠道',variable=self.feishu).grid(row=1,column=1,columnspan=2,sticky='w')
        ttk.Checkbutton(self,text='PushPlus 微信',variable=self.wechat).grid(row=2,column=0,sticky='w')
        ttk.Checkbutton(self,text='Windows 系统通知',variable=self.system).grid(row=2,column=1,columnspan=2,sticky='w')
        ttk.Checkbutton(self,text='邮件',variable=self.email).grid(row=3,column=0,sticky='w')
        ttk.Checkbutton(self,text='Server 酱',variable=self.serverchan).grid(row=3,column=1,columnspan=2,sticky='w')
        ttk.Button(self,text='保存提醒设置',command=self.save).grid(row=4,column=0,columnspan=3,sticky='w',pady=4)
        self.status=tk.StringVar(value=service.status)
        ttk.Label(self,textvariable=self.status,wraplength=520).grid(row=5,column=0,columnspan=3,sticky='w')

    def save(self):
        try:self.service.configure(self.enabled.get(),self.minutes.get(),self.desktop.get(),self.feishu.get(),wechat=self.wechat.get(),system=self.system.get(),email=self.email.get(),serverchan=self.serverchan.get());self.status.set(self.service.status)
        except (ValueError,OSError):self.status.set('请检查提前分钟（1–1440）和至少一个渠道，或数据目录权限')
