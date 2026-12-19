"""独立账号设置面板。所有Tk操作只在主线程执行。"""
from platform_support import worker_command
from datetime import datetime
from pathlib import Path
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import ttk, messagebox
import auth
from identity import IdentityManager
from connection_diagnostics import DiagnosticsWindow

class IdentityPanel(ttk.Frame):
    def __init__(self,parent,on_session_changed=None,manager=None,on_status=None):
        super().__init__(parent,padding=10)
        self.manager=manager or IdentityManager()
        self.on_session_changed=on_session_changed or (lambda:None)
        self.on_status=on_status or (lambda status:None)
        self.events=queue.Queue();self.busy=False;self.process=None;self.diagnostic=None
        self.status=tk.StringVar(value=self.manager.snapshot().label)
        ttk.Label(self,text='小程序会话与后台认证',font=('Microsoft YaHei UI',12,'bold')).pack(anchor='w')
        ttk.Label(self,textvariable=self.status,wraplength=440).pack(anchor='w',pady=8)
        ttk.Label(self,text='扫码取得本人学校会话后，查询与预约全程后台HTTP执行，无需点击微信界面。\n登录过期时使用原签名续期，或重新扫码授权。',wraplength=440).pack(anchor='w')
        row=ttk.Frame(self);row.pack(anchor='w',pady=6)
        ttk.Button(row,text='官方页面（人工回退）',command=self.open_official).pack(side='left')
        ttk.Button(row,text='企业微信扫码 / 更新',command=self.qr_login).pack(side='left',padx=4)
        self.account=tk.StringVar(value=self.manager.preferences.get('account',''))
        self.remember=tk.BooleanVar(value=self.manager.preferences.get('remember_account',False))
        self.auto=tk.BooleanVar(value=self.manager.preferences.get('auto_login',False))
        ttk.Label(self,text='账号备注（不向第三方发送）').pack(anchor='w')
        ttk.Entry(self,textvariable=self.account,width=28).pack(anchor='w',pady=3)
        ttk.Checkbutton(self,text='记住账号（当前用户DPAPI）',variable=self.remember,command=self.save_preferences).pack(anchor='w')
        ttk.Checkbutton(self,text='自动登录：尝试学校已签发会话续期（不存密码）',variable=self.auto,command=self.save_preferences).pack(anchor='w')
        ttk.Button(self,text='保存账号偏好',command=self.save_preferences).pack(anchor='w',pady=3)
        actions=ttk.Frame(self);actions.pack(anchor='w',pady=8)
        ttk.Button(actions,text='验证登录',command=self.validate).pack(side='left')
        ttk.Button(actions,text='退出 / 清除凭据',command=self.clear).pack(side='left',padx=4)
        ttk.Button(actions,text='切换账号',command=self.switch).pack(side='left')
        ttk.Button(self,text='学校连接诊断（非代理抓包）',command=self.show_diagnostics).pack(anchor='w')
        self._timer=self.winfo_toplevel().after(150,self.tick)
        self.bind('<Destroy>',self._destroy,add='+')

    def save_preferences(self):
        try:
            self.manager.set_preferences(account=self.account.get(),remember_account=self.remember.get(),auto_login=self.auto.get())
            self.status.set('账号偏好已加密保存；未保存密码')
        except OSError:self.status.set('保存失败，请检查本地权限')

    def open_official(self):
        self.save_preferences();self.manager.open_official()
        self.status.set('请在官方页面完成密码或二次认证；本助手仍需扫码授权')

    def qr_login(self):
        if self.process and self.process.poll() is None:
            self.status.set('扫码窗口已打开');return
        self.process=subprocess.Popen(worker_command('login'),creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        self.status.set('请在扫码窗口完成学校认证')

    def validate(self):
        if self.busy:return
        self.busy=True;self.status.set('正在验证…')
        def work():
            try:
                from booking import Booking
                session=self.manager.session
                if not session.get('sid') or not session.get('uid'):
                    self.events.put(('state',self.manager.snapshot()));return
                booking=Booking(session['sid'],session['uid'])
                status=self.manager.validate(booking,force=True)
                if status.state=='expired' and self.manager.preferences.get('auto_login'):
                    status=self.manager.renew(booking)
                    if status.state=='local':status=self.manager.validate(booking,force=True)
                self.events.put(('state',status))
            except Exception:self.events.put(('error','验证未完成，已保留本地凭据'))
        threading.Thread(target=work,daemon=True).start()

    def clear(self):
        if not messagebox.askyesno('清除认证','清除本助手保存的账号与会话？不会删除预约防重记录或取消学校订单。',parent=self):return False
        if self.process:
            from process_lifecycle import stop_owned_process
            if not stop_owned_process(self.process):
                self.status.set('登录窗口未能退出，请手动关闭后再清除凭据');return False
            self.process=None
        self.manager.clear();self.account.set('');self.remember.set(False);self.auto.set(False)
        self.status.set(self.manager.snapshot().label);self.on_session_changed();return True

    def switch(self):
        if self.clear():self.qr_login()

    def show_diagnostics(self):
        if self.diagnostic and self.diagnostic.winfo_exists():self.diagnostic.lift()
        else:self.diagnostic=DiagnosticsWindow(self)

    def tick(self):
        if self.process and self.process.poll() is not None:
            self.process=None
            session=auth.load('session')
            if session.get('sid') and session!=self.manager.session:
                status=self.manager.accept_session(session)
                self.status.set(status.label);self.on_session_changed()
                self.validate()
            else:self.status.set('认证窗口已关闭；未更新登录')
        while not self.events.empty():
            kind,value=self.events.get_nowait();self.busy=False
            if kind=='state':
                suffix=(' · 最近验证 '+datetime.fromtimestamp(value.checked_at).strftime('%m-%d %H:%M:%S')) if value.checked_at else ''
                self.status.set(value.label+suffix)
                self.on_status(value)
                if value.state=='valid':self.on_session_changed()
            else:self.status.set(value)
        self._timer=self.winfo_toplevel().after(150,self.tick)

    def _destroy(self,event):
        if event.widget is not self:return
        try:self.winfo_toplevel().after_cancel(self._timer)
        except tk.TclError:pass
        if self.diagnostic and self.diagnostic.winfo_exists():self.diagnostic.close()
        if self.process:
            from process_lifecycle import stop_owned_process
            if not stop_owned_process(self.process):
                __import__('logging').getLogger(__name__).error('本程序认证子进程未能回收')
            self.process=None
