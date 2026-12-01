"""Windows desktop entry point for the existing single-worker application."""
import argparse
import ctypes
import msvcrt
import os
import secrets
import socket
import tempfile
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import messagebox, ttk

import uvicorn
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.bootstrap import initialize_config
from app.core.desktop_access import DesktopAccess


TITLE = "PUBG 账号工作台"


def setup_fields(parent):
    frame = ttk.Frame(parent, padding=24)
    frame.grid(sticky="nsew")
    return frame


def validate_keys(text):
    lines = [line.strip() for line in text.splitlines()]
    keys = list(dict.fromkeys(line for line in lines if line and not line.startswith("#")))
    if len(keys) > 100 or any(len(key) > 8192 or any(c.isspace() for c in key) for key in keys):
        raise ValueError("每行填写一个 Key，最多100个，Key 内不能包含空格。")
    return keys


def apply_theme(window):
    window.configure(background="#151d29")
    window.option_add("*Font", ("Microsoft YaHei UI", 10))
    theme = ttk.Style(window)
    theme.theme_use("clam")
    theme.configure("TFrame", background="#151d29")
    theme.configure("TLabel", background="#151d29", foreground="#b8c6d8")
    theme.configure("Title.TLabel", foreground="#f1f5fb", font=("Microsoft YaHei UI", 17, "bold"))
    theme.configure("TButton", background="#233044", foreground="#edf3fa", padding=(12, 8), borderwidth=0)
    theme.map("TButton", background=[("active", "#304158")])
    theme.configure("Primary.TButton", background="#f5ab55", foreground="#171c26", padding=(12, 8))
    theme.map("Primary.TButton", background=[("disabled", "#536274"), ("active", "#ffc478")])


def edit_keys(window, root):
    dialog = tk.Toplevel(window)
    dialog.title("配置 PUBG API Key")
    dialog.transient(window)
    frame = setup_fields(dialog)
    ttk.Label(frame, text="下方每行填写一个 Key，保存后替换原列表。",
              wraplength=430).grid(sticky="w")
    field = tk.Text(frame, height=5, width=48, wrap="none", undo=False,
                    background="#111822", foreground="#f0f3f8", insertbackground="#f0f3f8", relief="flat", padx=8, pady=8)
    field.grid(sticky="ew", pady=8)

    def save():
        try:
            keys = validate_keys(field.get("1.0", "end"))
            if not keys and not messagebox.askyesno(TITLE, "清除全部 Key 并切换为离线台账模式？", parent=dialog):
                return
            folder = root / "config"
            with tempfile.NamedTemporaryFile(dir=folder, mode="w", encoding="utf-8", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write("\n".join(keys) + "\n")
            try:
                os.replace(temporary, folder / "api_keys.txt")
            finally:
                temporary.unlink(missing_ok=True)
        except ValueError as error:
            messagebox.showerror(TITLE, str(error), parent=dialog)
            return
        except OSError:
            messagebox.showerror(TITLE, "无法保存 API Key，请检查数据目录权限。", parent=dialog)
            return
        dialog.destroy()
        messagebox.showinfo(TITLE, "设置已保存。退出桌面窗口后重新打开程序即可生效。", parent=window)

    ttk.Button(frame, text="保存 Key", command=save).grid(sticky="e")
    dialog.grab_set()
    field.focus_set()


def serve(window, root, auto_open):
    from app.main import app
    from app.utils.logger import logger
    from app.config import API_KEYS

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1"])
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        access = DesktopAccess(url)
        app.state.desktop_access = access
        server = uvicorn.Server(uvicorn.Config(
            app, host="127.0.0.1", port=port, workers=1, proxy_headers=False,
            lifespan="on", access_log=False, log_config=None, timeout_graceful_shutdown=5))
        worker = threading.Thread(target=server.run, kwargs={"sockets": [listener]})
        state = tk.StringVar(value="正在启动本地服务…")
        frame = setup_fields(window)
        ttk.Label(frame, text="PUBG   账号工作台", style="Title.TLabel").grid(row=0, columnspan=3, sticky="w")
        ttk.Label(frame, textvariable=state, wraplength=410).grid(row=1, columnspan=3, sticky="w", pady=12)

        def open_page():
            if not webbrowser.open(access.launch_url()):
                messagebox.showinfo(TITLE, "请设置 Windows 默认浏览器，再点击打开账号台账。", parent=window)

        open_button = ttk.Button(frame, text="打开账号台账", style="Primary.TButton", command=open_page, state="disabled")
        open_button.grid(row=2, column=0, padx=(0, 8), sticky="w")
        ttk.Button(frame, text="配置 API Key", command=lambda: edit_keys(window, root)).grid(row=2, column=1, padx=(0, 8))
        ttk.Button(frame, text="打开数据目录", command=lambda: os.startfile(root)).grid(row=2, column=2)
        ttk.Label(frame, text="关闭此窗口会停止检测和同步。").grid(row=3, columnspan=3, sticky="w", pady=(12, 0))

        def ready():
            if server.started:
                logger.info("桌面本地地址 %s", url)
                state.set("本机工作台已就绪" if API_KEYS else "离线台账已就绪，官网查询需配置 API Key")
                open_button.state(["!disabled"])
                if auto_open:
                    open_page()
            elif worker.is_alive():
                window.after(100, ready)
            else:
                state.set("服务启动失败。请检查数据目录中的 logs 和数据库密钥。")

        def shutdown():
            server.should_exit = True
            open_button.state(["disabled"])
            state.set("正在关闭本地服务…")
            if worker.is_alive():
                window.after(100, shutdown)
            else:
                window.destroy()

        worker.start()
        try:
            window.protocol("WM_DELETE_WINDOW", shutdown)
            window.after(100, ready)
            window.mainloop()
        finally:
            server.should_exit = True
            worker.join()


def run():
    parser = argparse.ArgumentParser(description=TITLE)
    parser.add_argument("--data-dir", type=Path, default=Path(os.environ["LOCALAPPDATA"]) / "PubgQuery")
    parser.add_argument("--no-browser", action="store_true")
    options = parser.parse_args()
    root = options.data_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)
    os.environ["PUBG_QUERY_DESKTOP_ROOT"] = str(root)
    for name in ("LEDGER_DB_PATH", "LEDGER_KEY_PATH", "LEDGER_SUPERADMIN_USERNAME",
                 "LEDGER_SUPERADMIN_PASSWORD", "PUBG_ADMIN_PASSWORD"):
        os.environ.pop(name, None)

    with (root / ".desktop.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            ctypes.windll.user32.MessageBoxW(None, "该数据目录已有工作台正在运行。", TITLE, 0x40)
            return
        window = tk.Tk()
        window.title(TITLE)
        window.resizable(False, False)
        apply_theme(window)
        initialize_config(root, secrets.token_urlsafe(32), allow_empty_keys=True)
        serve(window, root, not options.no_browser)


if __name__ == "__main__":
    try:
        run()
    except Exception:
        ctypes.windll.user32.MessageBoxW(None, "无法启动工作台，请检查本地数据目录、配置和 Windows 版本。", TITLE, 0x10)
