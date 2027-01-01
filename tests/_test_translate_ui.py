# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wUwproject. Licensed under GNU AGPL v3 or later.
"""标签栏「+」新建空白文档 + AI 翻译界面回归：
- 标签栏最后一个标签右侧有「+」按钮，点击新建空白标签并激活，编辑器为空
- AI 下拉菜单在「润色选中文字…」之后依次有「翻译选中文字…」「翻译全文（Ctrl+Shift+T）」
- 右键菜单有「翻译选中文字」一级项
- 选中翻译不弹窗，直接写入选区；只译文 / 双语对照（按服务端返回 mode 提示）
- 翻译全文（菜单按钮 / Ctrl+Shift+T）把整篇文档送去翻译并直接写回
- 未选中内容不发起请求并提示；文档过长不发请求并提示
- AI 设置面板有「翻译模型」下拉、「翻译方式」下拉（默认只译文）与「翻译系统提示词」输入框，
  保存时随配置提交
（翻译请求与配置保存用页面内 fetch stub 拦截，不依赖真实模型。）
"""
# --- 测试入口 shim ---
import os as _os
import sys as _sys

_HERE = _os.path.dirname(_os.path.abspath(__file__))
_ROOT = _os.path.dirname(_HERE)
for _p in (_HERE, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)

import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

sys.argv = ["md_server.py"]
from _test_browser import run_expr  # noqa: E402

fails = []


def check(name, ok, detail=""):
    print("%-44s %s %s" % (name, "PASS" if ok else "FAIL", detail if not ok else ""))
    if not ok:
        fails.append(name)


EXPR = r"""
(new Promise(function(resolve){
  var ed=document.getElementById('editor');
  function selectAll(){
    var r=document.createRange(); r.selectNodeContents(ed);
    var s=window.getSelection(); s.removeAllRanges(); s.addRange(r);
    ed.focus();
  }
  function wait(ms,fn){ setTimeout(fn,ms); }
  var out={};
  /* ---- 1. 标签栏「+」 ---- */
  if(document.querySelectorAll('#tabbar .tab').length===0){
    document.getElementById('btnNew').click();
  }
  var add=document.getElementById('tabAdd');
  out.hasAdd=!!add;
  var kids=[].slice.call(document.getElementById('tabbar').children);
  var lastTabIdx=-1, addIdx=kids.indexOf(add);
  for(var i=0;i<kids.length;i++){ if(kids[i].classList.contains('tab')) lastTabIdx=i; }
  out.addAfterTabs=addIdx>lastTabIdx&&lastTabIdx>=0;
  var tabsBefore=document.querySelectorAll('#tabbar .tab').length;
  if(add) add.click();
  var tabsAfter=document.querySelectorAll('#tabbar .tab').length;
  var act=document.querySelector('#tabbar .tab.active');
  out.tabAdded=tabsAfter===tabsBefore+1;
  out.newActiveName=act?act.querySelector('.tab-name').textContent:'';
  out.newEditorEmpty=ed.textContent==='';
  document.getElementById('tabAdd').click();
  out.newActiveName2=(document.querySelector('#tabbar .tab.active .tab-name')||{}).textContent||'';
  out.tabAddedAgain=document.querySelectorAll('#tabbar .tab').length===tabsBefore+2;

  /* ---- 2. 菜单入口 ---- */
  out.aiBtn=!!document.getElementById('btnTranslateSel');
  out.aiBtnText=(document.getElementById('btnTranslateSel')||{}).textContent||'';
  out.docBtn=!!document.getElementById('btnTranslateDoc');
  out.docBtnText=(document.getElementById('btnTranslateDoc')||{}).textContent||'';
  var aiMenu=document.querySelector('#menuBar [data-menu="ai"]');
  out.aiOrder=aiMenu?[].slice.call(aiMenu.parentNode.querySelectorAll('.menu-item'))
      .map(function(b){return b.id;}):[];
  out.ctxItem=document.querySelectorAll('#ctxMenu [data-ctx="translateSel"]').length===1;
  out.ctxText=(document.querySelector('#ctxMenu [data-ctx="translateSel"]')||{}).textContent||'';

  /* ---- 3. 翻译流程（stub fetch） ---- */
  var calls=[];
  var savedCfg=null;
  window.__trReply={ok:true,text:'你好世界',target:'zh',mode:'only'};
  var origFetch=window.fetch;
  window.fetch=function(u,o){
    var url=String(u);
    var method=((o&&o.method)||'GET').toUpperCase();
    if(url.indexOf('/api/translate')>=0){
      var body={};
      try{ body=JSON.parse(o&&o.body||'{}'); }catch(e){}
      calls.push(body);
      var rep=window.__trReply;
      return Promise.resolve({json:function(){return Promise.resolve(rep);}});
    }
    if(url.indexOf('/api/llm-config')>=0 && method==='POST'){
      try{ savedCfg=JSON.parse(o.body||'{}').config||null; }catch(e){ savedCfg={}; }
      return Promise.resolve({json:function(){return Promise.resolve({ok:true});}});
    }
    return origFetch.apply(window, arguments);
  };
  function selectSrc(src){
    ed.textContent=src;
    ed.focus();
    selectAll();
  }
  function clickTranslate(viaCtx){
    if(viaCtx) document.querySelector('#ctxMenu [data-ctx="translateSel"]').click();
    else document.getElementById('btnTranslateSel').click();
  }
  /* 选中翻译（只译文）：直接写入，不弹窗 */
  selectSrc('Hello world');
  clickTranslate(false);
  wait(250,function(){
    out.onlyText=ed.textContent;
    out.onlyOverlayHidden=document.getElementById('rwOverlay').hidden;
    out.onlyToast=(document.getElementById('mdToast')||{}).textContent||'';
    out.onlyBodies=calls.slice();

    /* 选中翻译（双语对照）：经右键入口，直接写入模型输出的逐段双语 */
    calls.length=0;
    window.__trReply={ok:true,text:'Hello world\n\n你好世界',target:'zh',mode:'bilingual'};
    selectSrc('Hello world');
    clickTranslate(true);
    wait(250,function(){
      out.biText=ed.textContent;
      out.biToast=(document.getElementById('mdToast')||{}).textContent||'';

      /* 翻译全文（AI 菜单按钮） */
      calls.length=0;
      window.__trReply={ok:true,
        text:'Para one.\n\n第一段。\n\nPara two.\n\n第二段。',target:'zh',mode:'bilingual'};
      ed.textContent='Para one.\n\nPara two.';
      ed.focus();
      document.getElementById('btnTranslateDoc').click();
      wait(250,function(){
        out.docText=ed.textContent;
        out.docToast=(document.getElementById('mdToast')||{}).textContent||'';
        out.docBodies=calls.slice();

        /* 翻译全文（Ctrl+Shift+T 快捷键） */
        calls.length=0;
        window.__trReply={ok:true,text:'Shortcut translated',target:'zh',mode:'only'};
        ed.textContent='Shortcut test';
        ed.focus();
        document.dispatchEvent(new KeyboardEvent('keydown',
          {key:'T', ctrlKey:true, shiftKey:true, bubbles:true, cancelable:true}));
        wait(250,function(){
          out.shortcutText=ed.textContent;
          out.shortcutCalls=calls.length;

          /* 未选中内容：不请求，给提示 */
          calls.length=0;
          ed.textContent='abc';
          var cols=window.getSelection();
          var rr=document.createRange(); rr.setStart(ed.firstChild,0); rr.collapse(true);
          cols.removeAllRanges(); cols.addRange(rr);
          document.dispatchEvent(new Event('selectionchange'));
          document.getElementById('btnTranslateSel').click();
          out.emptyCalls=calls.length;
          out.emptyToast=(document.getElementById('mdToast')||{}).textContent||'';

          /* 文档过长：不发请求并提示 */
          calls.length=0;
          ed.textContent=new Array(30002).join('a');
          document.getElementById('btnTranslateDoc').click();
          out.longCalls=calls.length;
          out.longToast=(document.getElementById('mdToast')||{}).textContent||'';

          /* ---- 4. AI 设置里的翻译模型 / 翻译方式下拉 ---- */
          document.getElementById('btnLLM').click();
          wait(800,function(){
            var sel=document.getElementById('llmTranslateModel');
            var mode=document.getElementById('llmTranslateMode');
            var pr=document.getElementById('llmTranslatePrompt');
            out.translateSel=!!sel;
            out.translateOpt0=sel&&sel.options.length?sel.options[0].textContent:'';
            out.modeSel=!!mode;
            out.modeOpts=mode?[].slice.call(mode.options).map(function(o){return o.value;}).join(','):'';
            out.modeDefault=mode?mode.value:'';
            out.promptSel=!!pr;
            out.promptDefault=pr?pr.value:'';
            if(mode){
              mode.value='bilingual';
              mode.dispatchEvent(new Event('change',{bubbles:true}));
            }
            if(pr) pr.value='自定义翻译系统提示词';
            document.getElementById('llmSave').click();
            wait(400,function(){
              out.savedMode=savedCfg?savedCfg.translate_mode:null;
              out.savedPrompt=savedCfg?savedCfg.translate_prompt:null;
              window.fetch=origFetch;
              resolve(out);
            });
          });
        });
      });
    });
  });
}))
"""


def main():
    r = run_expr(EXPR)
    check("标签栏有「+」按钮", r.get("hasAdd") is True, str(r))
    check("「+」位于最后标签之后", r.get("addAfterTabs") is True, str(r))
    check("点击「+」新增一个标签", r.get("tabAdded") is True, str(r))
    check("新标签被激活且编辑器为空",
          r.get("newEditorEmpty") is True and r.get("newActiveName") == "未命名 2.md",
          str(r))
    check("再点一次得未命名 3.md 且标签 +1",
          r.get("newActiveName2") == "未命名 3.md" and r.get("tabAddedAgain") is True,
          str(r))
    check("AI 菜单含翻译项且文案为「翻译选中文字…」",
          r.get("aiBtn") is True and r.get("aiBtnText") == "翻译选中文字…",
          str(r.get("aiBtnText")))
    order = r.get("aiOrder") or []
    if "btnPolishSel" in order and "btnTranslateSel" in order:
        check("AI 菜单翻译项紧跟润色项",
              order.index("btnTranslateSel") == order.index("btnPolishSel") + 1,
              str(order))
    else:
        check("AI 菜单翻译项紧跟润色项", False, str(order))
    check("AI 菜单含「翻译全文（Ctrl+Shift+T）」",
          r.get("docBtn") is True and r.get("docBtnText") == "翻译全文（Ctrl+Shift+T）",
          str(r.get("docBtnText")))
    if "btnTranslateSel" in order and "btnTranslateDoc" in order:
        check("翻译全文紧跟翻译选中文字",
              order.index("btnTranslateDoc") == order.index("btnTranslateSel") + 1,
              str(order))
    else:
        check("翻译全文紧跟翻译选中文字", False, str(order))
    check("右键菜单含翻译选中文字",
          r.get("ctxItem") is True and r.get("ctxText") == "翻译选中文字",
          str(r.get("ctxText")))
    check("选中翻译直接写入选区（只译文）",
          r.get("onlyText") == "你好世界" and r.get("onlyOverlayHidden") is True,
          "%r hidden=%r" % (r.get("onlyText"), r.get("onlyOverlayHidden")))
    check("只译文后提示已写入译文",
          "已写入译文" in (r.get("onlyToast") or ""), str(r.get("onlyToast")))
    check("只译文请求携带选中文本",
          r.get("onlyBodies") == [{"text": "Hello world"}], str(r.get("onlyBodies")))
    check("右键翻译（双语对照）直接写入逐段双语",
          r.get("biText") == "Hello world\n\n你好世界"
          and "双语对照" in (r.get("biToast") or ""),
          "%r / %r" % (r.get("biText"), r.get("biToast")))
    check("翻译全文按钮写回整篇文档",
          r.get("docText") == "Para one.\n\n第一段。\n\nPara two.\n\n第二段。"
          and "全文双语对照" in (r.get("docToast") or ""),
          "%r / %r" % (r.get("docText"), r.get("docToast")))
    check("翻译全文请求携带整篇文本",
          r.get("docBodies") == [{"text": "Para one.\n\nPara two."}],
          str(r.get("docBodies")))
    check("Ctrl+Shift+T 触发翻译全文",
          r.get("shortcutCalls") == 1 and r.get("shortcutText") == "Shortcut translated",
          "%r / %r" % (r.get("shortcutCalls"), r.get("shortcutText")))
    check("未选中内容不发请求并提示",
          r.get("emptyCalls") == 0 and "选中" in (r.get("emptyToast") or ""),
          "%r / %r" % (r.get("emptyCalls"), r.get("emptyToast")))
    check("文档过长不发请求并提示",
          r.get("longCalls") == 0 and "过长" in (r.get("longToast") or ""),
          "%r / %r" % (r.get("longCalls"), r.get("longToast")))
    check("AI 设置含翻译模型下拉且首项为自动",
          r.get("translateSel") is True and "deepseek-flash" in (r.get("translateOpt0") or ""),
          str(r.get("translateOpt0")))
    check("AI 设置含翻译方式下拉（只译文 / 双语对照，默认只译文）",
          r.get("modeSel") is True and r.get("modeOpts") == "only,bilingual"
          and r.get("modeDefault") == "only",
          "%r / %r" % (r.get("modeOpts"), r.get("modeDefault")))
    check("保存 AI 配置时提交 translate_mode",
          r.get("savedMode") == "bilingual", str(r.get("savedMode")))
    check("AI 设置含翻译系统提示词输入框且默认填入内置提示词",
          r.get("promptSel") is True
          and "你是资深技术译者" in (r.get("promptDefault") or "")
          and "只出译文，不增补。" in (r.get("promptDefault") or ""),
          str(r.get("promptDefault"))[:80])
    check("保存 AI 配置时提交 translate_prompt",
          r.get("savedPrompt") == "自定义翻译系统提示词", str(r.get("savedPrompt")))

    print("\n%s" % ("ALL PASS" if not fails else "FAILED: %s" % fails))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
