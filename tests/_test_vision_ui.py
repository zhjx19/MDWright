# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wUwproject. Licensed under GNU AGPL v3 or later.
"""截图转文字的界面级回归（Ctrl+Shift+V）：
- 剪贴板里是图片 → 走 /api/image-to-md（不发配置，用已存 AI 设置），
  请求体是 data:image/png 的 data URL，返回的 Markdown 原样插进正文
- 普通粘贴行为不受影响：同一条路径仍由 /api/paste-image 落盘（本文件不覆盖它，
  只断言转换路径没有碰它）
- 识别失败 → toast 带「改为插入图片」退路按钮
剪贴板读取用桩替换（headless 里没有真实剪贴板），图片是真的 canvas PNG。
"""
# --- 测试入口 shim：同 _test_docx_font_ui.py ---
import os as _os
import sys as _sys

_HERE = _os.path.dirname(_os.path.abspath(__file__))
_ROOT = _os.path.dirname(_HERE)
for _p in (_HERE, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)

import os
import shutil
import sys
import tempfile
import urllib.parse

HERE = _ROOT
from _test_browser import PORT, run_expr  # noqa: E402

fails = []


def check(name, cond, detail=""):
    print("%-46s %s %s" % (name, "PASS" if cond else "FAIL", detail))
    if not cond:
        fails.append(name)


EXPR = r"""
(function(){
  var captured=null, pasteCalls=0, failMode=false;
  var orig=window.fetch;
  window.fetch=function(url,opt){
    var u=String(url||'');
    if(u.indexOf('/api/image-to-md')===0){
      try{captured=JSON.parse(opt.body);}catch(e){}
      var body = failMode
        ? {ok:false,error:'HTTP 400: model does not support image input'}
        : {ok:true,markdown:'转写文字 $x^2$'};
      return Promise.resolve({json:function(){return Promise.resolve(body);}});
    }
    if(u.indexOf('/api/paste-image')===0){ pasteCalls++; }
    return orig.apply(window,arguments);
  };
  function makePng(){
    return new Promise(function(res){
      var cv=document.createElement('canvas'); cv.width=40; cv.height=20;
      var cx=cv.getContext('2d');
      cx.fillStyle='#fff'; cx.fillRect(0,0,40,20);
      cx.fillStyle='#000'; cx.font='12px sans-serif'; cx.fillText('x',5,15);
      cv.toBlob(function(b){res(b);},'image/png');
    });
  }
  function waitFor(fn,ms){
    return new Promise(function(resolve){
      var t0=Date.now();
      (function tick(){
        if(fn()||Date.now()-t0>ms){ resolve(); return; }
        setTimeout(tick,60);
      })();
    });
  }
  function lastToast(){
    var ts=document.querySelectorAll('#mdToast .md-toast');
    return ts.length?ts[ts.length-1]:null;
  }
  function fire(){
    var ed=document.getElementById('editor');
    ed.focus();
    var r=document.createRange(); r.selectNodeContents(ed); r.collapse(false);
    var s=window.getSelection(); s.removeAllRanges(); s.addRange(r);
    document.dispatchEvent(new KeyboardEvent('keydown',
      {key:'v',ctrlKey:true,shiftKey:true,bubbles:true}));
  }
  /* 普通 Ctrl+V（真的 paste 事件）：图片应当仍走 /api/paste-image 并插 ![](路径)，
     用来证明拆出 saveAndInsertImage 之后老路径没坏 */
  function plainPaste(blob){
    var ed=document.getElementById('editor');
    ed.focus();
    var r=document.createRange(); r.selectNodeContents(ed); r.collapse(false);
    var s=window.getSelection(); s.removeAllRanges(); s.addRange(r);
    var dt=new DataTransfer();
    dt.items.add(new File([blob],'shot.png',{type:'image/png'}));
    ed.dispatchEvent(new ClipboardEvent('paste',{clipboardData:dt,bubbles:true,cancelable:true}));
  }
  return makePng().then(function(blob){
    var okClip=true;
    try{
      Object.defineProperty(navigator.clipboard,'read',{configurable:true,
        value:function(){
          return Promise.resolve([{types:['image/png'],
            getType:function(){ return Promise.resolve(blob); }}]);
        }});
    }catch(e){ okClip=false; }
    var ed=document.getElementById('editor');
    var out={clipStub:okClip};
    plainPaste(blob);
    return waitFor(function(){ return ed.textContent.indexOf('![](')>=0; },5000)
      .then(function(){
        out.pasteText=ed.textContent;
        out.plainPasteCalls=pasteCalls;
        pasteCalls=0;
        fire();
        return waitFor(function(){ return ed.textContent.indexOf('转写文字')>=0; },4000);
      })
      .then(function(){
        out.text=ed.textContent;
        out.body=captured;
        var t=lastToast();
        out.toast=t?t.textContent:'';
        out.toastActs=t?t.querySelectorAll('.md-toast-act').length:0;
        failMode=true; captured=null;
        fire();
        return waitFor(function(){
          var x=lastToast();
          return x && x.textContent.indexOf('识别失败')>=0;
        },4000);
      })
      .then(function(){
        var t=lastToast();
        out.failToast=t?t.textContent:'';
        out.retryAct=(t&&t.querySelector('.md-toast-act'))
          ?t.querySelector('.md-toast-act').textContent:'';
        out.pasteCalls=pasteCalls;
        out.textAfter=ed.textContent;
        return out;
      });
  });
})()
"""


def main():
    tmp = tempfile.mkdtemp(prefix="mdvisui-")
    try:
        doc = os.path.join(tmp, "截图转文字.md")
        with open(doc, "w", encoding="utf-8") as f:
            f.write("# 原文档\n\n原有正文。\n")
        url = "http://127.0.0.1:%d/?file=%s" % (PORT, urllib.parse.quote(doc))
        res = run_expr(EXPR, url=url)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    check("剪贴板桩可用（headless 能跑）", res.get("clipStub") is True, str(res.get("clipStub")))
    check("普通 Ctrl+V 仍是插图片（走 /api/paste-image）",
          res.get("plainPasteCalls") == 1 and "![](" in (res.get("pasteText") or ""),
          str(res.get("plainPasteCalls")) + " " + str(res.get("pasteText"))[:80])
    check("Ctrl+Shift+V 把转写结果插进正文",
          "转写文字 $x^2$" in (res.get("text") or ""), str(res.get("text"))[:120])
    body = res.get("body") or {}
    check("请求体是 PNG data URL",
          str(body.get("dataUrl") or "").startswith("data:image/png;base64,"),
          str(body.get("dataUrl"))[:60])
    check("请求不带配置（用已存 AI 设置）", body.get("config", "absent") == "absent",
          str(list(body.keys())))
    check("成功提示显示已转为文字", "已转为文字" in (res.get("toast") or ""),
          str(res.get("toast")))
    check("成功提示不带多余按钮", res.get("toastActs") == 0, str(res.get("toastActs")))
    check("失败提示带「改为插入图片」退路",
          res.get("retryAct") == "改为插入图片", str(res.get("failToast")))
    check("失败时不落图片文件（没走 /api/paste-image）",
          res.get("pasteCalls") == 0, str(res.get("pasteCalls")))
    check("失败时正文不再追加内容",
          (res.get("textAfter") or "").count("转写文字") == 1, str(res.get("textAfter"))[:120])

    print("\n%s" % ("ALL PASS" if not fails else "FAILED: %s" % fails))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
