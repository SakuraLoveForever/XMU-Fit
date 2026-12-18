import ctypes
import sys
import io
import logging
import queue
import threading
import time
import tkinter as tk
from PIL import Image, ImageTk
from auth import save
from cas_client import CasQrLoginClient, AuthenticationUnavailable

logging.disable(logging.CRITICAL)
events = queue.Queue()


def login():
    try:
        cas = CasQrLoginClient()
        _, raw = cas.init_qr_session()
        events.put(("qr", raw))
        for _ in range(90):
            time.sleep(2)
            code, desc = cas.check_status()
            if code == "1":
                events.put(("status", "正在验证场馆登录状态…"))
                result = cas.exchange_and_login()
                uid = result["auth_params"]["uid"]
                if not uid or not result["phpsessid"]:
                    raise ValueError()
                save("session", dict(uid=uid, sid=result["phpsessid"], auth_params=result["auth_params"]))
                events.put(("done", None))
                return
            if code == "3":
                break
            events.put(("status", desc if code in ("0", "2") else "网络异常，正在重试…"))
        events.put(("error", "二维码已过期，请刷新"))
    except AuthenticationUnavailable as e:
        events.put(("error", str(e)))
    except Exception as e:
        events.put(("error", "认证未完成，请重试 · " + type(e).__name__))


def start():
    refresh.config(state="disabled")
    status.config(text="正在获取学校登录二维码…")
    qr.config(image="")
    threading.Thread(target=login, daemon=True).start()


def tick():
    while not events.empty():
        kind, value = events.get()
        if kind == "done":
            root.authenticated = True
            root.destroy()
            return
        if kind == "qr":
            img = Image.open(io.BytesIO(value))
            qr.image = ImageTk.PhotoImage(img.resize((300, 300), Image.Resampling.NEAREST))
            qr.config(image=qr.image)
            status.config(text="请用企业微信扫码并确认登录")
        else:
            status.config(text=value)
            if kind == "error":
                qr.config(image="")
                refresh.config(state="normal")
    root.after(120, tick)


if __name__ == "__main__":
    if sys.platform == 'win32':
        ctypes.windll.user32.SetProcessDPIAware()
    root = tk.Tk()
    root.title("翔安校区健身房 · 厦门大学统一认证")
    root.config(bg="white", padx=30, pady=20)
    root.option_add("*Font", "{Microsoft YaHei UI} 11")
    root.option_add("*Label.Background", "white")
    tk.Label(root, text="厦门大学统一身份认证", font=("Microsoft YaHei UI", 16, "bold")).pack()
    tk.Label(root, text="ids.xmu.edu.cn", fg="#64748b").pack()
    box = tk.Frame(root, width=310, height=310, bg="white")
    box.pack()
    box.pack_propagate(False)
    qr = tk.Label(box)
    qr.pack(expand=True)
    status = tk.Label(root, fg="#00675b", wraplength=355)
    status.pack(pady=8)
    refresh = tk.Button(root, text="刷新二维码", command=start)
    refresh.pack()
    tk.Label(root, text="仅保存加密会话，扫码不会提交预约", fg="#64748b").pack(pady=8)
    start()
    tick()
    root.mainloop()
    sys.exit(0 if getattr(root, "authenticated", False) else 1)
