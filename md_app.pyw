# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wUwproject. Licensed under GNU AGPL v3 (or later).
"""MDWright 内嵌窗口应用
- pywebview 开原生窗口指向本地服务（无浏览器 UI）
- 自带 WebView2 内核优先（runtime/WebView2），不存在则用系统内核
- 暴露 py API 供页面直接调用（原生目录/保存对话框选路径、常用目录、窗口控制；
  写盘一律由页面走服务端路由——桥不落盘，SSOT 单一实现）
用法：pythonw md_app.pyw [要打开的 .md 路径]
"""
import ctypes
from ctypes import wintypes
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = 18766
_T0 = time.time()          # 启动耗时基准（日志里的 +x.xxs）
sys.path.insert(0, HERE)

BUNDLED_RUNTIME = os.path.join(HERE, "runtime", "WebView2")
USER_DATA = os.path.join(HERE, "runtime", "userdata")
WIN_CONF = os.path.join(HERE, "runtime", "window.json")
SETTINGS = os.path.join(HERE, "runtime", "settings.json")
LOG = os.path.join(HERE, "runtime", "md_app.log")


def log(msg):
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with io.open(LOG, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%H:%M:%S"), msg))
    except Exception:
        pass


def load_settings():
    """可选设置：disable_gpu=true 时改用软件渲染（排障用）。"""
    try:
        d = json.loads(io.open(SETTINGS, encoding="utf-8").read())
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def ensure_default_settings():
    if os.path.exists(SETTINGS):
        return
    try:
        os.makedirs(os.path.dirname(SETTINGS), exist_ok=True)
        io.open(SETTINGS, "w", encoding="utf-8").write(json.dumps({
            "_comment": "内嵌窗口设置。disable_gpu=true 改用软件渲染（界面卡顿时可试）",
            "disable_gpu": False
        }, ensure_ascii=False, indent=2))
    except Exception:
        pass


def service_alive(min_ver=0):
    try:
        d = json.loads(urllib.request.urlopen(
            "http://127.0.0.1:%d/api/version" % PORT, timeout=0.1).read().decode())
        return int(d.get("version", 0)) >= min_ver if min_ver else True
    except Exception:
        return False


def ensure_service(start=True):
    """等服务就绪；start=False 时只等不拉起（启动器已经起过服务了）。

    start=False 是并行启动的关键：`md_launch` 会在 spawn 服务后立刻拉起本窗口，
    两件事同时跑。此时若这里再 spawn 一次，Windows 的 SO_REUSEADDR 会让两个
    服务同时绑定 18766（请求随机落到其中一个），所以必须区分「谁负责起服务」。
    """
    if service_alive():
        return True
    if start:
        try:
            exe = os.path.join(HERE, "python", "pythonw.exe")
            if not os.path.exists(exe):
                exe = sys.executable
            subprocess.Popen([exe, os.path.join(HERE, "_md_run.py")],
                             cwd=HERE, creationflags=0x08000000)
        except Exception as e:
            log("start service failed: %s" % e)
            return False
    end = time.time() + 15
    while time.time() < end:
        if service_alive():
            return True
        time.sleep(0.05)
    return False


# ── 单实例打开文件：隐藏 Win32 窗口接收 WM_COPYDATA ─────────────
# 双击 .md 时 md_launch 找到这个窗口，把路径发过来；收到后调用页面
# 的 mdwDropOpen 在当前窗口开新标签。窗口不存在（进程已退）则由启动器
# 自己开新窗口——不需要 HTTP 队列、轮询或会话数猜测。
MSG_WND_CLASS = "MDWrightOpenFileWnd1"
WM_COPYDATA = 0x004A
MD_COPY_OPEN = 0x4D44

if ctypes.sizeof(ctypes.c_void_p) == 8:
    _LRESULT, _WPARAM, _LPARAM = (ctypes.c_longlong, ctypes.c_ulonglong,
                                  ctypes.c_longlong)
else:
    _LRESULT, _WPARAM, _LPARAM = ctypes.c_long, ctypes.c_uint, ctypes.c_int


class COPYDATASTRUCT(ctypes.Structure):
    _fields_ = [("dwData", _WPARAM), ("cbData", wintypes.DWORD),
                ("lpData", ctypes.c_void_p)]


class _WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", ctypes.c_void_p),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR)]


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class _MSG(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("message", wintypes.UINT),
                ("wParam", _WPARAM), ("lParam", _LPARAM),
                ("time", wintypes.DWORD), ("pt", _POINT)]


_WNDPROC = ctypes.WINFUNCTYPE(_LRESULT, wintypes.HWND, wintypes.UINT,
                              _WPARAM, _LPARAM)
_msg_state = {}


def start_message_window(win):
    """独立线程建隐藏窗口并处理消息；返回 False 表示创建失败。"""
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    # 64 位下指针类返回值/参数必须显式声明，否则 HMODULE/HWND 被截成 int 后
    # CreateWindowExW 报 OverflowError，窗口根本建不出来。
    k.GetModuleHandleW.restype = wintypes.HINSTANCE
    u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, _WPARAM, _LPARAM]
    u.DefWindowProcW.restype = _LRESULT
    u.GetMessageW.argtypes = [ctypes.c_void_p, wintypes.HWND,
                              wintypes.UINT, wintypes.UINT]
    u.RegisterClassW.argtypes = [ctypes.c_void_p]
    u.RegisterClassW.restype = wintypes.ATOM
    u.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
    u.CreateWindowExW.restype = wintypes.HWND
    u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    ready = threading.Event()

    def proc(hwnd, msg, wp, lp):
        if msg == WM_COPYDATA:
            # 不在 WndProc 里调 pywebview.evaluate_js：它是同步 RPC，可能长时间
            # 等不到 JS 回执，发送方 SendMessageTimeout 会超时。投递给本地服务，
            # 页面轮询取走——不需要 WebView2 桥就绪。
            try:
                cds = ctypes.cast(lp, ctypes.POINTER(COPYDATASTRUCT)).contents
                if cds.dwData == MD_COPY_OPEN and cds.lpData and cds.cbData:
                    path = ctypes.string_at(cds.lpData, cds.cbData).decode(
                        "utf-16-le", "replace").rstrip("\x00")
                    if path:
                        req = urllib.request.Request(
                            "http://127.0.0.1:%d/api/queue-open" % PORT,
                            data=json.dumps({"path": path}).encode("utf-8"),
                            headers={"Content-Type": "application/json"})
                        urllib.request.urlopen(req, timeout=0.5).read()
                        log("queued via WM_COPYDATA: %s" % path)
            except Exception as e:
                log("WM_COPYDATA handler failed: %s" % e)
            return 1
        return u.DefWindowProcW(hwnd, msg, wp, lp)

    def thread_main():
        wndproc = _WNDPROC(proc)
        _msg_state["wndproc"] = wndproc          # 防 GC
        wc = _WNDCLASSW()
        wc.lpfnWndProc = ctypes.cast(wndproc, ctypes.c_void_p)
        wc.hInstance = k.GetModuleHandleW(None)
        wc.lpszClassName = MSG_WND_CLASS
        try:
            if not u.RegisterClassW(ctypes.byref(wc)) and k.GetLastError() != 1410:
                log("register message window class failed")
                ready.set()
                return
            hwnd = u.CreateWindowExW(0, MSG_WND_CLASS, "MDWrightOpenFile", 0,
                                     0, 0, 0, 0, None, None, wc.hInstance, None)
            if not hwnd:
                log("create message window failed")
                ready.set()
                return
            _msg_state["hwnd"] = hwnd
            u.ShowWindow(hwnd, 0)                # SW_HIDE：FindWindow 仍可找到
            ready.set()
            log("message window ready +%.2fs" % (time.time() - _T0))
            msg = _MSG()
            while True:
                got = u.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if got <= 0:
                    log("message window loop ended: got=%s" % got)
                    break
                u.TranslateMessage(ctypes.byref(msg))
                u.DispatchMessageW(ctypes.byref(msg))
        except Exception as e:
            log("message window loop failed: %s" % e)
            ready.set()

    threading.Thread(target=thread_main, daemon=True).start()
    return ready.wait(5)


def _open_browser(target):
    """内嵌窗口起不来时至少把页面开出来（浏览器模式仍然完整可用）。"""
    q = ("?file=" + urllib.parse.quote(target)) if target else ""
    try:
        webbrowser.open("http://127.0.0.1:%d/%s" % (PORT, q))
        log("fallback: opened in default browser")
    except Exception as e:
        log("fallback browser open failed: %s" % e)


def load_window_size():
    try:
        d = json.loads(io.open(WIN_CONF, encoding="utf-8").read())
        return int(d.get("w", 1360)), int(d.get("h", 880))
    except Exception:
        return 1360, 880


def save_window_size(w, h):
    try:
        os.makedirs(os.path.dirname(WIN_CONF), exist_ok=True)
        io.open(WIN_CONF, "w", encoding="utf-8").write(
            json.dumps({"w": int(w), "h": int(h)}))
    except Exception:
        pass


class Api:
    """供前端通过 window.pywebview.api.* 直接调用。"""

    def __init__(self):
        self.window = None

    # ---- 文件/目录对话框（原生，返回完整路径）----
    def pick_folder(self, last_dir=""):
        try:
            import webview
            res = self.window.create_file_dialog(
                webview.FOLDER_DIALOG,
                directory=last_dir if last_dir and os.path.isdir(last_dir) else "")
            if res:
                return res[0] if isinstance(res, (list, tuple)) else res
        except Exception as e:
            log("pick_folder err: %s" % e)
        return ""

    def pick_save_path(self, default_name="", last_dir=""):
        """另存为：只弹原生保存对话框选路径，写盘由页面统一走服务端
        /api/save-as（SSOT——物化/契约改写/回传只在服务端一份实现）。
        返回完整路径；取消返回空串。缺后缀补 .md，已带 .md/.smd 尊重用户。

        起始目录不能留空：留空时系统会退到**进程工作目录**（安装目录），
        用户一路回车就把稿子存进了 Program Files。优先上次目录 → 文档 → 主目录。
        """
        start = last_dir if last_dir and os.path.isdir(last_dir) else ""
        if not start:
            for cand in (os.path.join(os.path.expanduser("~"), "Documents"),
                         os.path.expanduser("~")):
                if cand and os.path.isdir(cand):
                    start = cand
                    break
        try:
            import webview
            kwargs = dict(
                directory=start,
                save_filename=default_name or "未命名.md")
            # 文件类型限定为 .md/.smd（pywebview 6.x：每个元素须为完整 '描述 (通配)' 格式）
            try:
                dlg = self.window.create_file_dialog(
                    webview.SAVE_DIALOG,
                    file_types=("Markdown (*.md;*.smd)",), **kwargs)
            except Exception as e2:
                # 过滤参数任何形态的失败（版本差异/格式差异）都回退无过滤调用，保证可用性
                log("pick_save_path file_types fallback: %s" % e2)
                dlg = self.window.create_file_dialog(webview.SAVE_DIALOG, **kwargs)
            res = dlg
            if not res:
                return ""
            path = res if isinstance(res, str) else (res[0] if res else "")
            if not path:
                return ""
            low = path.lower()
            if not (low.endswith(".md") or low.endswith(".smd")):
                path += ".md"
            return path
        except Exception as e:
            log("pick_save_path err: %s" % e)
            return ""

    def common_dirs(self):
        home = os.path.expanduser("~")
        cand = {"docs": os.path.join(home, "Documents"),
                "desktop": os.path.join(home, "Desktop"),
                "downloads": os.path.join(home, "Downloads"),
                "home": home}
        return {k: v for k, v in cand.items() if os.path.isdir(v)}

    def api_version(self):
        log("api_version() called BY PAGE -> bridge OK")
        return {"port": PORT, "embedded": True}

    def restart_backend(self):
        """页面发现后端断了会调这里：重新把本地服务拉起来。

        内嵌模式下页面自己没法起进程，而后端可能因为空闲回收、崩溃、或端口被
        别的实例抢走后释放而消失。没有这条通路，窗口只能一直显示「后端已断开」。
        """
        try:
            ok = ensure_service()
            log("restart_backend -> %s" % ok)
            return {"ok": bool(ok)}
        except Exception as e:
            log("restart_backend failed: %s" % e)
            return {"ok": False, "error": str(e)}

    # ---- 窗口控制（托盘/页面可调用）----
    def minimize(self):
        try:
            self.window.minimize()
        except Exception:
            pass
        return True

    def toggle(self):
        """最小化 <-> 恢复"""
        try:
            if self.window.events:  # 占位
                pass
        except Exception:
            pass
        return True

    def close_app(self):
        threading.Thread(target=self._shutdown, daemon=True).start()
        return True

    def _shutdown(self):
        time.sleep(0.15)
        try:
            self.window.destroy()
        except Exception:
            pass



def on_closing():
    try:
        w = webview.windows[0] if webview.windows else None
        if w is not None:
            save_window_size(w.width, w.height)
    except Exception:
        pass


def _install_hang_watchdog():
    """卡死自动取证（心跳式）：后台线程每 2 秒醒一次，
    若实际醒来延迟明显超出预期，说明主线程/GIL 被长时间占用（=卡死），
    此时把【所有线程的调用栈】写入 runtime/hang.log。
    只在检测到异常时写文件，不做无条件 dump。"""
    def _worker():
        import sys
        import traceback
        import time as _t
        path = os.path.join(HERE, "runtime", "hang.log")
        while True:
            try:
                t0 = _t.time()
                _t.sleep(2.0)
                delay = (_t.time() - t0) - 2.0
                if delay > 1.5:           # 睡 2 秒却晚了 1.5 秒以上
                    with io.open(path, "a", encoding="utf-8",
                                 errors="replace") as f:
                        f.write("\n===== 检测到阻塞 %.1fs  %s =====\n"
                                % (delay, _t.strftime("%H:%M:%S")))
                        for tid, frame in sys._current_frames().items():
                            f.write("--- thread %s ---\n" % tid)
                            traceback.print_stack(frame, file=f)
            except Exception:
                pass
    try:
        t = threading.Thread(target=_worker, daemon=True)
        t.start()
        log("hang watchdog armed (heartbeat) -> runtime/hang.log")
    except Exception as e:
        log("hang watchdog failed: %s" % e)


def _open_dropped(win, path):
    try:
        win.evaluate_js("window.mdwDropOpen && window.mdwDropOpen(%s)"
                        % json.dumps(path))
    except Exception as e:
        log("drop open failed: %s" % e)


def _drop_path_from_uri(uri):
    """file:///C:/x.md → C:\\x.md；非 .md/.smd 返回空串。"""
    try:
        u = urllib.parse.urlparse(uri or "")
        if u.scheme.lower() != "file":
            return ""
        p = urllib.parse.unquote(u.path or "")
        if u.netloc and u.netloc.lower() not in ("", "localhost"):
            p = "//" + u.netloc + p
        elif len(p) > 2 and p[0] == "/" and p[2] == ":":
            p = p[1:]
        p = os.path.normpath(p)
        return p if os.path.splitext(p)[1].lower() in (".md", ".smd") else ""
    except Exception:
        return ""


_CLIP_HOOK = {"core": None, "handler": None}


def _allow_clipboard_request(e):
    """WebView2 默认对剪贴板读取弹权限确认；本机页面（本服务的 127.0.0.1 /
    localhost）直接放行，别处来源交回默认流程。返回是否已放行。"""
    try:
        from Microsoft.Web.WebView2.Core import (CoreWebView2PermissionKind,
                                                 CoreWebView2PermissionState)
        if e.PermissionKind != CoreWebView2PermissionKind.ClipboardRead:
            return False
        uri = (e.Uri or "").lower()
        local = ("http://127.0.0.1:%d" % PORT, "http://localhost:%d" % PORT)
        if not any(uri == b or uri.startswith(b + "/") for b in local):
            return False
        e.State = CoreWebView2PermissionState.Allow
        e.Handled = True
        return True
    except Exception as ex:
        log("clipboard permission allow failed: %s" % ex)
        return False


def _allow_clipboard_read(core):
    """挂上 PermissionRequested：页面「截图转文字」首次读剪贴板不再弹窗。"""
    if core is None or _CLIP_HOOK["core"] is not None:
        return
    try:
        def on_perm(sender, e):
            _allow_clipboard_request(e)
        core.PermissionRequested += on_perm
        _CLIP_HOOK["core"] = core
        _CLIP_HOOK["handler"] = on_perm      # 防 GC
        log("clipboard permission auto-allow enabled")
    except Exception as e:
        log("clipboard permission hook failed: %s" % e)


class _NoFileBrowser:
    """pywebview 的 external-link 代理：只拦 file://。

    文件拖放已经由 CoreWebView2 钩子处理，pywebview 默认还会把同一个
    file:/// 丢给系统浏览器。这里不替换全局 webbrowser，只替换 pywebview
    edgechromium 模块引用的对象，http(s) 等外部链接行为不变。
    """
    def __init__(self, real):
        self._real = real

    def __getattr__(self, name):
        return getattr(self._real, name)

    def open(self, url, *args, **kwargs):
        if str(url).lower().startswith("file:"):
            return False
        return self._real.open(url, *args, **kwargs)


def _enable_native_file_drop(win):
    """把 Windows 的「拖 .md 到窗口」接到页面。

    WebView2 的 File 对象不暴露本机路径，但**默认允许外部拖放**：把文件拖进
    窗口时它会尝试打开一个 file:// 新窗口/导航。我们不去关 AllowExternalDrop
    （关掉反而会显示禁止图标、宿主也收不到 DragDrop），而是拦下这两个动作，
    从 URI 里还原完整路径，交给页面的 window.mdwDropOpen。
    """
    state = {"installed": False, "handlers": None, "last": (0.0, "")}

    def open_once(p):
        now = time.time()
        last_t, last_p = state["last"]
        if p == last_p and now - last_t < 1.0:
            return
        state["last"] = (now, p)
        threading.Thread(target=_open_dropped, args=(win, p), daemon=True).start()

    def install(core):
        if state["installed"] or core is None:
            return
        try:
            from webview.platforms import edgechromium
            if not isinstance(edgechromium.webbrowser, _NoFileBrowser):
                edgechromium.webbrowser = _NoFileBrowser(edgechromium.webbrowser)
                log("file:// external open suppressed")
        except Exception as e:
            log("file:// suppress failed: %s" % e)

        def on_new_window(sender, e):
            p = _drop_path_from_uri(e.Uri)
            if p:
                try:
                    e.Handled = True
                except Exception:
                    pass
                open_once(p)

        def on_nav(sender, e):
            p = _drop_path_from_uri(e.Uri)
            if p:
                try:
                    e.Cancel = True
                except Exception:
                    pass
                open_once(p)
            elif e.Uri and e.Uri.lower().startswith("file:"):
                # 拖进来的不是 .md/.smd：别让窗口变成一段纯文本
                try:
                    e.Cancel = True
                except Exception:
                    pass

        core.NewWindowRequested += on_new_window
        core.NavigationStarting += on_nav
        state["handlers"] = (on_new_window, on_nav)   # 防 GC
        state["installed"] = True
        log("native file drop enabled (corewebview2) +%.2fs" % (time.time() - _T0))

    def poke(window):
        try:
            from System import Action
            from webview.platforms import winforms as wf
            form = wf.BrowserView.instances.get(win.uid)
            if form is None:
                return

            def work():
                try:
                    view = getattr(form, "webview", None)
                    core = view.CoreWebView2 if view is not None else None
                    install(core)
                    _allow_clipboard_read(core)
                except Exception as e:
                    log("drop hook ui failed: %s" % e)

            form.Invoke(Action(work))
        except Exception as e:
            log("drop hook poke failed: %s" % e)

    try:
        win.events.loaded += poke
    except Exception as e:
        log("drop hook register failed: %s" % e)


def main():
    target = sys.argv[1] if len(sys.argv) > 1 else ""
    q = ("?file=" + urllib.parse.quote(target)) if target else ""
    log("start, target=%s" % target)
    _install_hang_watchdog()

    # 自带内核优先（必须在 webview 初始化前设好环境变量）
    if os.path.isdir(BUNDLED_RUNTIME) and os.path.exists(
            os.path.join(BUNDLED_RUNTIME, "msedgewebview2.exe")):
        os.environ["WEBVIEW2_BROWSER_EXECUTABLE_FOLDER"] = BUNDLED_RUNTIME
        log("using bundled runtime")
    else:
        log("bundled runtime missing, fallback to system")
    os.environ.setdefault("WEBVIEW2_USER_DATA_FOLDER", USER_DATA)

    # 预导入 pywebview（pythonnet 约 0.7s）与等服务并行：这段开销正好藏在
    # 服务启动后面，不占关键路径。
    _wv = {}

    def _preload():
        try:
            import webview as _w
            _wv["m"] = _w
            log("webview imported +%.2fs" % (time.time() - _T0))
        except Exception as e:
            _wv["err"] = e

    _loader = threading.Thread(target=_preload, daemon=True)
    _loader.start()

    # 启动器刚 spawn 过服务时不要重复起（见 ensure_service 注释）
    launcher_spawned = os.environ.get("MDW_LAUNCH_SPAWNED") == "1"
    if not ensure_service(start=not launcher_spawned):
        log("service unavailable, abort")
        return 1
    log("service ready +%.2fs" % (time.time() - _T0))
    _loader.join(timeout=20)
    log("preload joined +%.2fs" % (time.time() - _T0))

    webview = _wv.get("m")
    if webview is None:
        log("pywebview import failed: %s" % _wv.get("err"))
        _open_browser(target)
        return 1
    api = Api()
    w, h = load_window_size()
    try:
        win = webview.create_window("墨匠 MDWright", "http://127.0.0.1:%d/%s" % (PORT, q),
                                    width=w, height=h, min_size=(900, 600),
                                    js_api=api,
                                    # 预览区要能选中复制：pywebview 默认 text_select=False
                                    # 会往页面注入 body{user-select:none; cursor:default}，
                                    # 编辑器是 contenteditable 不受影响，预览就整块选不中。
                                    text_select=True)
        log("window created +%.2fs" % (time.time() - _T0))
        api.window = win
        win._serializable = False  # 打断 js_api 序列化循环引用（api.window ↔ win.js_api），否则 get_functions 无限递归卡死
        start_message_window(win)  # 同实例双击的文件从这里投递给服务队列
        win.events.closing += on_closing
        _enable_native_file_drop(win)
        ensure_default_settings()
        st = load_settings()
        start_args = ["--disable-gpu"] if st.get("disable_gpu") else None
        if start_args:
            log("disable_gpu settings -> software rendering")
        webview.start(icon=os.path.join(HERE, "mdwright.ico"), args=start_args)
    except Exception as e:
        # 常见于 WebView2 运行时缺失 / pythonnet 被安全策略挡住：至少开浏览器，
        # 而不是像以前那样写一行 fatal 就没了下文（用户看不到任何窗口）。
        log("embedded window failed: %s" % e)
        _open_browser(target)
        return 1
    log("window closed")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        log("fatal: %s" % e)
        sys.exit(1)
