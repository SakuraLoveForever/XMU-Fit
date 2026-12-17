"""后台选项面板；只有用户保存时才改变登录启动项。"""
import sys
import tkinter as tk
from tkinter import ttk

class RuntimePanel(ttk.LabelFrame):
    def __init__(self,parent,runtime):
        super().__init__(parent,text=('macOS后台运行' if sys.platform=='darwin' else 'Windows后台运行'),padding=10)
        self.runtime=runtime;self.values={}
        self.tray_name='菜单栏' if sys.platform=='darwin' else '托盘'
        for key,label in [('auto_book_on_launch','启动时自动开始预约'),('close_to_tray','关闭窗口时收至'+self.tray_name),('startup','登录macOS后启动（当前用户）' if sys.platform=='darwin' else '登录Windows后启动（当前用户）'),('minimized','启动后收至菜单栏' if sys.platform=='darwin' else '启动后最小化至托盘'),('prevent_sleep','任务执行期间防止系统自动休眠（允许熄屏）')]:
            value=tk.BooleanVar(value=runtime.settings[key]);self.values[key]=value
            ttk.Checkbutton(self,text=label,variable=value).pack(anchor='w')
        ttk.Button(self,text='保存后台选项',command=self.save).pack(anchor='w',pady=5)
        ttk.Button(self,text='显示'+self.tray_name+'图标',command=self.tray).pack(anchor='w')
        self.status=ttk.Label(self,text='退出程序后不执行任务',wraplength=400);self.status.pack(anchor='w',pady=5)
    def save(self):
        try:self.runtime.configure(**{k:v.get() for k,v in self.values.items()});self.status.config(text='已保存；真实退出将释放'+self.tray_name+'和电源请求')
        except Exception:self.status.config(text='保存失败，请检查当前用户权限')
    def tray(self):
        self.status.config(text=self.tray_name+'已注册' if self.runtime.enable_tray() else self.runtime.status)
