# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wUwproject. Licensed under GNU AGPL v3 or later.
"""导出后「打开文件」回归：
- `GET /api/open-path`：空路径 / 不存在 / 指向目录一律 400，已存在的文件才放行
- 放行时确实把规范化路径交给系统打开器（`os.startfile`，非 Windows 是 open / xdg-open）；
  这里替换成记录器，**不真启动 Word / 阅读器**
- 前端：导出提示的两个动作按钮指向 `/api/open-path`（「打开文件」在「打开所在目录」之前）
"""
# --- 测试入口 shim：见 _test_outpath.py 同名说明 ---
import os as _os
import sys as _sys

_HERE = _os.path.dirname(_os.path.abspath(__file__))      # tests/
_ROOT = _os.path.dirname(_HERE)                           # 仓库根
for _p in (_HERE, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)

import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = _ROOT          # 仓库根（本文件在 tests/ 下）
sys.path.insert(0, HERE)
sys.argv = ["md_server.py"]
import md_server  # noqa: E402

PORT = 18777
fails = []


def check(name, cond, detail=""):
    print("%-46s %s %s" % (name, "PASS" if cond else "FAIL", detail))
    if not cond:
        fails.append(name)


def get(path):
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d%s" % (PORT, path),
                                    timeout=20) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8"))
        except Exception:
            return e.code, {"ok": False, "error": "HTTP %d" % e.code}


class _Opened(object):
    """把系统打开器换成记录器：只记路径，不真启动程序。"""

    def __init__(self):
        self.paths = []
        self._saved = []

    def __enter__(self):
        if hasattr(os, "startfile"):          # Windows
            self._saved.append((os, "startfile", os.startfile))
            os.startfile = lambda p, *a, **k: self.paths.append(p)
        self._saved.append((md_server.subprocess, "Popen", md_server.subprocess.Popen))
        md_server.subprocess.Popen = lambda argv, *a, **k: self.paths.append(
            argv[-1] if isinstance(argv, (list, tuple)) else argv)
        return self

    def __exit__(self, *exc):
        for obj, name, old in self._saved:
            setattr(obj, name, old)
        return False


def main():
    tmp = tempfile.mkdtemp(prefix="mdopen-")
    doc = os.path.join(tmp, "导出 结果#1.docx")
    with io.open(doc, "w", encoding="utf-8") as f:
        f.write("x")
    try:
        httpd = md_server.ReuseTCPServer(("127.0.0.1", PORT), md_server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        time.sleep(0.4)
        try:
            st, j = get("/api/open-path?path=")
            check("空路径被拒", st == 400 and j.get("ok") is False, str(j)[:120])

            st, j = get("/api/open-path?path=" + urllib.parse.quote(
                os.path.join(tmp, "不存在.docx")))
            check("不存在的文件被拒", st == 400 and j.get("ok") is False, str(j)[:120])

            st, j = get("/api/open-path?path=" + urllib.parse.quote(tmp))
            check("指向目录被拒", st == 400 and j.get("ok") is False, str(j)[:120])

            with _Opened() as op:
                st, j = get("/api/open-path?path=" + urllib.parse.quote(doc))
                check("已存在的文件被交给系统打开器",
                      st == 200 and j.get("ok") is True and len(op.paths) == 1
                      and os.path.normcase(os.path.abspath(op.paths[0])) ==
                      os.path.normcase(os.path.abspath(doc)), str(j)[:160])
        finally:
            httpd.shutdown()
            httpd.server_close()

        # ---- 前端接线：提示里的「打开文件」必须指向新端点 ----
        with io.open(os.path.join(HERE, "mdwright.html"), "r", encoding="utf-8") as f:
            html = f.read()
        check("前端调用 /api/open-path",
              "'/api/open-path?path='+encodeURIComponent" in html)
        i_open = html.find("{label:'打开文件'")
        i_dir = html.find("{label:'打开所在目录'")
        check("「打开文件」排在「打开所在目录」之前",
              i_open >= 0 and i_dir > i_open, "%d/%d" % (i_open, i_dir))
        check("Word 与 PDF 两处提示都接了",
              html.count("{label:'打开文件'") == 2,
              "count=%d" % html.count("{label:'打开文件'"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if fails:
        print("FAIL: %d 项未通过：%s" % (len(fails), "、".join(fails)))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
