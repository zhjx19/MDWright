# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wUwproject. Licensed under GNU AGPL v3 or later.
"""内嵌窗口：本机页面的剪贴板读取权限直接放行，不弹确认框。

页面「截图转文字」用 navigator.clipboard.read()，WebView2 首次会弹
「想要查看你的剪贴板」确认框。md_app 在 loaded 时挂 PermissionRequested：
- 来源是本服务（127.0.0.1 / localhost:PORT）且类型为 ClipboardRead → Allow；
- 其它来源、其它权限类型不动（保持默认，不越权）。
"""
# --- 测试入口 shim ---
import os as _os
import sys as _sys

_HERE = _os.path.dirname(_os.path.abspath(__file__))
_ROOT = _os.path.dirname(_HERE)
for _p in (_HERE, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)

import importlib.machinery
import importlib.util
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = _ROOT
fails = []


def check(name, cond, detail=""):
    print("%-46s %s %s" % (name, "PASS" if cond else "FAIL", detail if not cond else ""))
    if not cond:
        fails.append(name)


def main():
    try:
        import webview.platforms.edgechromium  # noqa: F401  加载 WebView2 程序集
        from Microsoft.Web.WebView2.Core import (CoreWebView2PermissionKind as K,
                                                 CoreWebView2PermissionState as S)
    except Exception as e:
        print("SKIP: 无 pywebview / WebView2 程序集：%s" % e)
        return 77

    loader = importlib.machinery.SourceFileLoader(
        "md_app_mod", os.path.join(HERE, "md_app.pyw"))
    spec = importlib.util.spec_from_loader("md_app_mod", loader)
    m = importlib.util.module_from_spec(spec)
    loader.exec_module(m)

    with open(os.path.join(HERE, "md_app.pyw"), encoding="utf-8") as f:
        src = f.read()
    check("md_app 挂了 PermissionRequested", "PermissionRequested +=" in src
          and "_allow_clipboard_read(core)" in src)

    class Ev(object):
        def __init__(self, kind, uri):
            self.PermissionKind = kind
            self.Uri = uri
            self.State = S.Default
            self.Handled = False

    e = Ev(K.ClipboardRead, "http://127.0.0.1:%d/" % m.PORT)
    check("本机 127.0.0.1 剪贴板读取直接放行",
          m._allow_clipboard_request(e) and e.State == S.Allow and e.Handled is True,
          "state=%s handled=%s" % (e.State, e.Handled))

    e2 = Ev(K.ClipboardRead, "http://localhost:%d/x" % m.PORT)
    check("本机 localhost 同样放行",
          m._allow_clipboard_request(e2) and e2.State == S.Allow)

    e3 = Ev(K.ClipboardRead, "https://evil.example/")
    check("外部来源不放行", not m._allow_clipboard_request(e3)
          and e3.State == S.Default and not e3.Handled)

    e4 = Ev(K.Camera, "http://127.0.0.1:%d/" % m.PORT)
    check("其它权限类型不动", not m._allow_clipboard_request(e4)
          and e4.State == S.Default)

    print("\n%s" % ("ALL PASS" if not fails else "FAILED: %s" % fails))
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
