# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wUwproject. Licensed under GNU AGPL v3 (or later).
"""图表语法错只在光标离开后提示：

空 ```mermaid ``` 围栏本身就会被 mermaid 判为语法错；旧行为在编辑区每次 input
都重渲一次，光标还在图里改源码时红字跟着每次敲键弹。现在按源行判定：
- 光标在图表的 ``` 起止行内：压下错误，显示「图表源码编辑中…」
- 光标离开：统一重渲，错误只弹一次
- 图源合法：正常出图

浏览器级，用 _test_browser 的 CDP 通道；端口 18777，与正式实例隔离。
"""
# --- 测试入口 shim ---
import os as _os
import sys
import sys as _sys

_HERE = _os.path.dirname(_os.path.abspath(__file__))
_ROOT = _os.path.dirname(_HERE)
for _p in (_HERE, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

sys.argv = ["md_server.py"]
from _test_browser import run_expr  # noqa: E402

fails = []


def check(name, ok, detail=""):
    print("%-44s %s %s" % (name, "PASS" if ok else "FAIL",
                           detail if not ok else ""))
    if not ok:
        fails.append(name)


EXPR = r"""
(new Promise(function(resolve){
  var ed=document.getElementById('editor'), pv=document.getElementById('preview');
  function caret(pos){
    var n=ed.firstChild, r=document.createRange();
    r.setStart(n,pos); r.setEnd(n,pos);
    var s=window.getSelection(); s.removeAllRanges(); s.addRange(r);
  }
  function set(src,pos){
    ed.textContent=src; ed.focus(); caret(pos);
    ed.dispatchEvent(new Event('input',{bubbles:true}));
  }
  function snap(label){
    return {label:label,
      errs:pv.querySelectorAll('.diagram-err').length,
      pending:pv.querySelectorAll('.diagram[data-caret-pending]').length,
      ok:pv.querySelectorAll('.diagram-ok').length,
      bodyErr:document.querySelectorAll('body > div[id^="dmmd-"]').length,
      marked:pv.querySelectorAll('.diagram[data-line-start]').length};
  }
  var out=[];
  var empty='```mermaid\n```\n\n尾部文字';
  set(empty,0);                       // 光标在空 mermaid 图里
  setTimeout(function(){
    out.push(snap('inside'));
    /* 光标仍在图里连续敲键：不该跟着每次输入弹错 */
    for(var k=0;k<3;k++){ caret(0); ed.dispatchEvent(new Event('input',{bubbles:true})); }
    setTimeout(function(){
      out.push(snap('editing'));
      caret(empty.length);            // 移到图外的尾部段落
      setTimeout(function(){
        out.push(snap('left'));
        var good='```mermaid\ngraph TD\nA-->B\n```\n\n尾部文字';
        set(good,1);
        setTimeout(function(){ out.push(snap('valid')); resolve(out); }, 1600);
      }, 900);
    }, 500);
  }, 900);
}))
"""


def main():
    r = run_expr(EXPR)
    by = {x.get("label"): x for x in r}
    inside = by.get("inside") or {}
    editing = by.get("editing") or {}
    left = by.get("left") or {}
    valid = by.get("valid") or {}
    check("空 mermaid 光标在内不弹错", inside.get("errs") == 0, str(inside))
    check("空 mermaid 压下待离开重渲", inside.get("pending") == 1, str(inside))
    check("空 mermaid 不往 body 留错误图", inside.get("bodyErr") == 0, str(inside))
    check("图里连续输入不追加错误", editing.get("errs") == 0, str(editing))
    check("连续输入不堆积 body 错误图", editing.get("bodyErr") == 0, str(editing))
    check("行号打标已落", inside.get("marked") == 1, str(inside))
    check("光标离开后错误只弹一次", left.get("errs") == 1
          and left.get("pending") == 0, str(left))
    check("离开后 body 也不留错误图", left.get("bodyErr") == 0, str(left))
    check("合法图源正常出图", valid.get("ok") == 1 and valid.get("errs") == 0
          and valid.get("bodyErr") == 0, str(valid))

    print("\n%s" % ("ALL PASS" if not fails else "FAILED: %s" % fails))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
