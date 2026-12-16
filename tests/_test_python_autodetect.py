# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wUwproject. Licensed under GNU AGPL v3 or later.
"""本机 Python 自动探测与首次采纳：
- PATH 优先；跳 Microsoft Store 别名与随包运行时目录
- PATH 没有时按常见安装目录找；只认能跑 --version 的真解释器
- 首次无 python_path 键时写进 settings.json；显式保存过空值不再覆盖
"""
# --- 测试入口 shim ---
import os as _os
import sys as _sys

_HERE = _os.path.dirname(_os.path.abspath(__file__))
_ROOT = _os.path.dirname(_HERE)
for _p in (_HERE, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)

import json
import os
import sys
import tempfile

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = _ROOT
sys.path.insert(0, HERE)
import md_tools  # noqa: E402

fails = []


def check(name, cond, detail=""):
    print("%-46s %s %s" % (name, "PASS" if cond else "FAIL", detail if not cond else ""))
    if not cond:
        fails.append(name)


def main():
    tmp = tempfile.mkdtemp(prefix="mdpyauto-")
    path_py = os.path.join(tmp, "bin", "python.exe")
    store = os.path.join(tmp, "WindowsApps", "python.exe")
    common = os.path.join(tmp, "Programs", "Python", "Python312", "python.exe")
    bundled = os.path.join(HERE, "python", "python.exe")
    for p in (path_py, store, common, bundled):
        if os.path.exists(p):       # bundled 是真实文件，不能覆写
            continue
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(b"")

    good = {path_py, bundled}
    orig_which, orig_ver, orig_env = md_tools._which, md_tools.version_of, dict(os.environ)
    which_calls = []

    def fake_which(name):
        which_calls.append(name)
        if name == "python.exe":
            return store
        return path_py if name == "python" else None

    def fake_ver(p):
        return "Python 3.12.0 fake" if os.path.normcase(os.path.abspath(p)) in {
            os.path.normcase(x) for x in good} else ""

    md_tools._which = fake_which
    md_tools.version_of = fake_ver
    os.environ["LOCALAPPDATA"] = tmp
    try:
        got = md_tools.find_local_python()
        check("PATH 里的 Store 别名被跳过",
              os.path.normcase(got or "") != os.path.normcase(store), str(got))
        check("继续取 PATH 中下一个真解释器",
              os.path.normcase(got or "") == os.path.normcase(path_py), str(got))

        good.add(common)
        md_tools._which = lambda name: None
        got2 = md_tools.find_local_python()
        check("PATH 无结果时回落到常见安装目录",
              os.path.normcase(got2 or "") == os.path.normcase(common), str(got2))

        good.clear()
        good.add(bundled)
        md_tools._which = lambda name: bundled if name == "python.exe" else None
        check("随包内置目录不算本机 Python",
              md_tools.find_local_python() is None)
        # 用户实测布局：盘符根下 <项目>\.venv\Scripts\python.exe
        venv_root = "D:" + os.sep
        venv_py = os.path.join(venv_root, "py_base_env", ".venv", "Scripts", "python.exe")
        good.clear()
        good.add(venv_py)
        md_tools._which = lambda name: None
        orig_isdir, orig_listdir, orig_isfile = os.path.isdir, os.listdir, os.path.isfile
        norm = lambda p: os.path.normcase(os.path.abspath(p))

        def fake_isdir(p):
            return True if norm(p) in {norm(venv_root), norm(os.path.join(venv_root, "py_base_env"))} else orig_isdir(p)

        def fake_listdir(p):
            if norm(p) == norm(venv_root):
                return ["py_base_env"]
            if norm(p) == norm(os.path.join(venv_root, "py_base_env")):
                return [".venv"]
            return orig_listdir(p)

        def fake_isfile(p):
            return True if norm(p) == norm(venv_py) else orig_isfile(p)

        os.path.isdir, os.listdir, os.path.isfile = fake_isdir, fake_listdir, fake_isfile
        try:
            got_venv = md_tools.find_local_python()
            check("盘符根下的项目 venv 能被探测",
                  norm(got_venv or "") == norm(venv_py), str(got_venv))
        finally:
            os.path.isdir, os.listdir, os.path.isfile = orig_isdir, orig_listdir, orig_isfile

    finally:
        md_tools._which, md_tools.version_of = orig_which, orig_ver
        os.environ.clear()
        os.environ.update(orig_env)

    # ---- 首次采纳 + 显式空值不再覆盖 ----
    sys.argv = ["md_server.py"]
    import md_server  # noqa: E402
    orig_path, orig_find = md_server.SETTINGS_PATH, md_tools.find_local_python
    cfg_path = os.path.join(tmp, "settings.json")
    md_server.SETTINGS_PATH = cfg_path
    md_tools.find_local_python = lambda: path_py
    try:
        got3 = md_server._auto_adopt_local_python()
        saved = json.loads(open(cfg_path, encoding="utf-8").read())
        check("首次探测结果写入 python_path",
              got3 == path_py and saved.get("tools", {}).get("python_path") == path_py,
              str(saved))
        md_tools.find_local_python = lambda: common
        check("第二次不再覆盖已写配置", md_server._auto_adopt_local_python() == "")
        check("配置值保持首次探测结果",
              json.loads(open(cfg_path, encoding="utf-8").read())["tools"]["python_path"] == path_py)

        md_tools.find_local_python = lambda: None
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump({"tools": {"python_path": "", "pandoc_path": "/x"}}, f)
        check("探测不到时不动配置", md_server._auto_adopt_local_python() == "")
        check("原有其它键保留",
              json.loads(open(cfg_path, encoding="utf-8").read())["tools"]["pandoc_path"] == "/x")

        md_tools.find_local_python = lambda: common
        check("显式保存过空值不再自动覆盖", md_server._auto_adopt_local_python() == "")
        check("空值仍是空值",
              json.loads(open(cfg_path, encoding="utf-8").read())["tools"]["python_path"] == "")
    finally:
        md_server.SETTINGS_PATH, md_tools.find_local_python = orig_path, orig_find

    with open(os.path.join(HERE, "mdwright.html"), encoding="utf-8") as f:
        html = f.read()
    check("UI 提示找不到时可手动添加",
          "未检测到本机 Python（用随包内置，可手动填路径）" in html)

    print("\n%s" % ("ALL PASS" if not fails else "FAILED: %s" % fails))
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
