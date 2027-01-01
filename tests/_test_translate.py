# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wUwproject. Licensed under GNU AGPL v3 or later.
"""AI 翻译（选中文字：中文↔英文）服务端回归：
- 译向判定：英文 → 译成中文；中文（含夹英文术语）→ 译成英文
- 翻译模型解析：留空时 DeepSeek → deepseek-flash，其他后端沿用当前模型；显式填的优先
- LLMClient.translate：系统提示词带目标语言、只输出译文；用户原文原样送入
- POST /api/translate：空文本被拒；成功回译文 + target + model；模型报错 200 + ok:false
（不联网：urlopen 与 LLMClient 都在本文件里替换掉。）
"""
# --- 测试入口 shim ---
import os as _os
import sys as _sys

_HERE = _os.path.dirname(_os.path.abspath(__file__))      # tests/
_ROOT = _os.path.dirname(_HERE)                           # 仓库根
for _p in (_HERE, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)

import json
import sys
import threading
import time
import urllib.error
import urllib.request

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = _ROOT
sys.path.insert(0, HERE)
sys.argv = ["md_server.py"]
import md_server   # noqa: E402
import llm_client  # noqa: E402

PORT = 18777
fails = []


def check(name, cond, detail=""):
    print("%-46s %s %s" % (name, "PASS" if cond else "FAIL", detail if not cond else ""))
    if not cond:
        fails.append(name)


def post(path, obj):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (PORT, path),
                                 data=json.dumps(obj).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8"))
        except Exception:
            return e.code, {"ok": False, "error": "HTTP %d" % e.code}


class _FakeResp(object):
    def __init__(self, body):
        self._b = body

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def capture_urlopen(answer_text="译文"):
    seen = {}

    def fake(req, timeout=None):
        seen["url"] = req.full_url
        seen["body"] = json.loads((req.data or b"{}").decode("utf-8"))
        if "ollama" in (seen.get("url") or ""):
            return _FakeResp(json.dumps({"message": {"content": answer_text}}).encode())
        return _FakeResp(json.dumps(
            {"choices": [{"message": {"content": answer_text}}]}).encode())

    return fake, seen


def main():
    # ---- 译向判定 ----
    check("英文 → 译成中文", md_server._translate_target("Hello world, this is a test.") == "zh")
    check("中文 → 译成英文", md_server._translate_target("这是一个测试。") == "en")
    check("中文夹英文术语仍按中文 → 英文",
          md_server._translate_target("使用 DeepSeek 模型进行翻译") == "en")
    check("中文夹较多英文仍保持中文判定",
          md_server._translate_target("这是 Markdown 文档的解析逻辑") == "en")
    check("纯符号 / 数字不误判成英文",
          md_server._translate_target("12345 !!!") == "zh")

    # ---- 翻译模型解析 + 归一 ----
    check("DeepSeek 留空 → deepseek-flash",
          md_server._translate_model_for(
              {"backend": "deepseek", "model": "deepseek-chat"}) == "deepseek-flash")
    check("显式填的翻译模型优先",
          md_server._translate_model_for(
              {"backend": "deepseek", "translate_model": "glm-4-flash",
               "model": "deepseek-chat"}) == "glm-4-flash")
    check("非 DeepSeek 留空 → 当前模型",
          md_server._translate_model_for(
              {"backend": "lmstudio", "model": "qwen3"}) == "qwen3")
    check("回归：translate_model 会被归一保存",
          md_server._norm_llm_config({"translate_model": "  deepseek-flash  "})["translate_model"]
          == "deepseek-flash")
    check("translate_mode 默认 only",
          md_server._norm_llm_config({})["translate_mode"] == "only")
    check("translate_mode 接受 bilingual",
          md_server._norm_llm_config({"translate_mode": "BILINGUAL"})["translate_mode"]
          == "bilingual")
    check("translate_mode 脏值回落 only",
          md_server._norm_llm_config({"translate_mode": "xxx"})["translate_mode"] == "only")
    check("translate_prompt 默认是资深技术译者提示词",
          md_server._norm_llm_config({})["translate_prompt"]
          == md_server.TRANSLATE_DEFAULT_PROMPT
          and md_server.TRANSLATE_DEFAULT_PROMPT.startswith("你是资深技术译者")
          and "只出译文，不增补。" in md_server.TRANSLATE_DEFAULT_PROMPT)
    check("translate_prompt 留空恢复默认",
          md_server._norm_llm_config({"translate_prompt": "   "})["translate_prompt"]
          == md_server.TRANSLATE_DEFAULT_PROMPT)
    check("translate_prompt 自定义值保存并去首尾空白",
          md_server._norm_llm_config({"translate_prompt": "  自定义翻译要求  "})["translate_prompt"]
          == "自定义翻译要求")

    # ---- LLMClient.translate 请求体 ----
    orig = llm_client.urllib.request.urlopen
    try:
        fake, seen = capture_urlopen("Hello world")
        llm_client.urllib.request.urlopen = fake
        out = llm_client.LLMClient({"backend": "deepseek", "model": "deepseek-flash",
                                    "api_key": "sk-test", "temperature": 0.9}).translate(
            "你好，世界", "en")
        body = seen.get("body") or {}
        msgs = body.get("messages") or []
        sysp = (msgs[0] or {}).get("content", "") if msgs else ""
        usr = (msgs[1] or {}).get("content", "") if len(msgs) > 1 else ""
        check("返回模型译文", out == "Hello world", out)
        check("请求用翻译模型", body.get("model") == "deepseek-flash", str(body.get("model")))
        check("提示词指定目标语言为英文", "英文" in sysp or "English" in sysp, sysp[:80])
        check("提示词要求只输出译文", "只输出译文" in sysp, sysp[:120])
        check("用户原文原样送入", usr == "你好，世界", usr)
        check("DeepSeek 翻译请求关闭思考模式",
              body.get("thinking") == {"type": "disabled"}, str(body.get("thinking")))

        # 非 DeepSeek 后端不带 thinking 字段（避免 OpenAI 兼容端点因未知字段报错）
        llm_client.urllib.request.urlopen = fake
        seen.clear()
        llm_client.LLMClient({"backend": "openai", "base_url": "https://example.invalid/v1",
                              "model": "custom", "api_key": "sk-test"}).translate(
            "Hello world", "zh")
        check("非 DeepSeek 翻译请求不带 thinking",
              "thinking" not in (seen.get("body") or {}), str((seen.get("body") or {}).get("thinking")))

        fake2, seen2 = capture_urlopen("你好世界")
        llm_client.urllib.request.urlopen = fake2
        llm_client.LLMClient({"backend": "deepseek", "model": "deepseek-flash",
                              "api_key": "sk-test"}).translate("Hello world", "zh")
        sysp2 = (((seen2.get("body") or {}).get("messages") or [{}])[0] or {}).get("content", "")
        check("译成中文时提示词指向简体中文", "简体中文" in sysp2, sysp2[:80])
        check("只译文提示词不要求双语对照", "双语对照" not in sysp2, sysp2[:120])

        fake3, seen3 = capture_urlopen("Para one.\n\n第一段。")
        llm_client.urllib.request.urlopen = fake3
        llm_client.LLMClient({"backend": "deepseek", "model": "deepseek-flash",
                              "api_key": "sk-test"}).translate("Para one.", "zh", True)
        msgs3 = (seen3.get("body") or {}).get("messages") or []
        sysp3 = (msgs3[0] or {}).get("content", "") if msgs3 else ""
        check("双语对照提示词要求逐段与原文保留",
              "双语对照" in sysp3 and "逐段" in sysp3 and "原样保留原文" in sysp3, sysp3[:160])
        check("双语对照用户原文原样送入",
              len(msgs3) > 1 and (msgs3[1] or {}).get("content") == "Para one.", str(msgs3)[:120])

        # 自定义翻译系统提示词：作为主体，后面补本次目标语言（覆盖提示词里的方向）
        fake4, seen4 = capture_urlopen("Hello")
        llm_client.urllib.request.urlopen = fake4
        custom = "你是我的自定义译者。只译成中文，不要改写。"
        llm_client.LLMClient({"backend": "deepseek", "model": "deepseek-flash",
                              "api_key": "sk-test"}).translate(
            "你好", "en", False, system_prompt=custom)
        sysp4 = (((seen4.get("body") or {}).get("messages") or [{}])[0] or {}).get("content", "")
        check("自定义系统提示词作为主体送入",
              sysp4.startswith(custom), sysp4[:120])
        check("自定义提示词后补本次目标语言",
              "以本条为准" in sysp4 and "英文" in sysp4, sysp4[-160:])
        check("自定义提示词 + 只译文带 Markdown 保留要求",
              "Markdown" in sysp4 and "只输出译文本身" in sysp4, sysp4[-160:])

        # 推理模型预算不足（finish_reason=length）：自动加倍 max_tokens 重试
        reqs = []

        def fake_trunc_then_ok(req, timeout=None):
            body = json.loads((req.data or b"{}").decode("utf-8"))
            reqs.append(body)
            if len(reqs) == 1:
                return _FakeResp(json.dumps({"choices": [{
                    "finish_reason": "length",
                    "message": {"content": "", "reasoning_content": "thinking..."}}]}).encode())
            return _FakeResp(json.dumps({"choices": [{
                "finish_reason": "stop", "message": {"content": "Hello"}}]}).encode())

        llm_client.urllib.request.urlopen = fake_trunc_then_ok
        out_tr = llm_client.LLMClient({
            "backend": "deepseek", "model": "deepseek-flash", "api_key": "sk-test",
            "max_tokens": 2048}).translate("你好世界", "zh", False, system_prompt="自定义")
        check("截断后加倍预算重试成功", out_tr == "Hello" and len(reqs) == 2,
              "calls=%d out=%r" % (len(reqs), out_tr))
        check("重试时 max_tokens 更大",
              len(reqs) == 2 and reqs[1].get("max_tokens", 0) > reqs[0].get("max_tokens", 0),
              str([r.get("max_tokens") for r in reqs]))
        check("翻译请求自带足够 max_tokens（不受 2048 小预算限制）",
              len(reqs) >= 1 and reqs[0].get("max_tokens", 0) >= 2048,
              str([r.get("max_tokens") for r in reqs]))
    finally:
        llm_client.urllib.request.urlopen = orig

    # ---- 路由：方向判定 / 模型替换 / 错误回传 ----
    calls = []

    class FakeClient(object):
        def __init__(self, cfg):
            calls.append(dict(cfg))

        def translate(self, text, target="zh", bilingual=False, system_prompt=None):
            if FakeClient.raise_error:
                raise llm_client.LLMError("HTTP 401: invalid api key")
            FakeClient.last_args = (text, target, bilingual)
            FakeClient.last_prompt = system_prompt
            FakeClient.calls_list.append((text, target, bilingual, system_prompt))
            return FakeClient.reply

    FakeClient.raise_error = False
    FakeClient.reply = "你好，世界"
    FakeClient.last_args = None
    FakeClient.last_prompt = None
    FakeClient.calls_list = []
    real_client = md_server._llm.LLMClient
    md_server._llm.LLMClient = FakeClient
    try:
        httpd = md_server.ReuseTCPServer(("127.0.0.1", PORT), md_server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        time.sleep(0.4)
        try:
            calls[:] = []
            st, j = post("/api/translate", {"text": ""})
            check("空文本被拒（ok:false）",
                  st == 200 and j.get("ok") is False and "空" in (j.get("error") or ""),
                  str(j)[:120])

            calls[:] = []
            st, j = post("/api/translate", {"text": "Hello world",
                                            "config": {"backend": "deepseek",
                                                       "api_key": "sk-test",
                                                       "model": "deepseek-chat"}})
            check("英文 → 中文（target=zh）",
                  st == 200 and j.get("ok") is True and j.get("target") == "zh"
                  and j.get("text") == "你好，世界", str(j)[:160])
            check("路由把翻译模型替换成 deepseek-flash",
                  j.get("model") == "deepseek-flash" and calls
                  and calls[-1].get("model") == "deepseek-flash",
                  str(calls[-1:])[:160])
            check("模型收到文本、目标语言与只译文模式",
                  FakeClient.last_args == ("Hello world", "zh", False) and j.get("mode") == "only",
                  str(FakeClient.last_args) + " mode=" + str(j.get("mode")))
            check("路由把默认翻译系统提示词传给模型",
                  (FakeClient.last_prompt or "").startswith("你是资深技术译者"),
                  str(FakeClient.last_prompt)[:80])

            st, j = post("/api/translate", {"text": "Hello",
                                            "config": {"backend": "deepseek",
                                                       "api_key": "sk-test",
                                                       "translate_prompt": "自定义译者提示词"}})
            check("路由把自定义翻译系统提示词传给模型",
                  st == 200 and FakeClient.last_prompt == "自定义译者提示词",
                  str(FakeClient.last_prompt)[:80])

            calls[:] = []
            st, j = post("/api/translate", {"text": "今天天气很好",
                                            "config": {"backend": "deepseek",
                                                       "api_key": "sk-test",
                                                       "model": "deepseek-chat"}})
            check("中文 → 英文（target=en）",
                  st == 200 and j.get("ok") is True and j.get("target") == "en",
                  str(j)[:160])
            check("中文时模型收到 target=en", FakeClient.last_args == ("今天天气很好", "en", False),
                  str(FakeClient.last_args))

            calls[:] = []
            st, j = post("/api/translate", {"text": "Para one.\n\nPara two.",
                                            "config": {"backend": "deepseek",
                                                       "api_key": "sk-test",
                                                       "model": "deepseek-chat",
                                                       "translate_mode": "bilingual"}})
            check("翻译方式设成双语对照 → 模型收到 bilingual",
                  st == 200 and j.get("ok") is True and j.get("mode") == "bilingual"
                  and FakeClient.last_args == ("Para one.\n\nPara two.", "zh", True),
                  str(j)[:160] + " args=" + str(FakeClient.last_args))

            st, j = post("/api/translate", {"text": "x" * 30001,
                                            "config": {"backend": "deepseek",
                                                       "api_key": "sk-test"}})
            check("超长文本被拒（不静默截断）",
                  st == 200 and j.get("ok") is False and "过长" in (j.get("error") or ""),
                  str(j)[:160])

            # ---- 全文分块：非 DeepSeek 本地模型长文按块边界切分，逐块翻译后按原顺序拼接 ----
            long_text = "\n\n".join("Paragraph %d: " % i + ("alpha beta gamma delta " * 25)
                                    for i in range(8))
            check("分块前文本确实超过单块上限",
                  len(long_text) > md_server.TRANSLATE_CHUNK_CHARS, str(len(long_text)))
            pre = "P" * 1000 + "\n\n"
            fence = "```python\n" + ("x = 1\n" * 300) + "```\n\n"
            fence_text = pre + fence + "S" * 1000
            fchunks = md_server._split_translate_chunks(fence_text)
            check("分块不拆开代码围栏",
                  len(fchunks) > 1 and any("```python" in c for c in fchunks)
                  and all(c.count("```") % 2 == 0 for c in fchunks),
                  str([c.count("```") for c in fchunks]))

            FakeClient.calls_list = []
            st, j = post("/api/translate", {"text": long_text,
                                            "config": {"backend": "lmstudio",
                                                       "model": "qwen3"}})
            n_calls = len(FakeClient.calls_list)
            check("非 DeepSeek 长文被分块多次调用",
                  st == 200 and j.get("ok") is True and n_calls > 1,
                  "calls=%d ok=%r err=%r" % (n_calls, j.get("ok"), j.get("error")))
            check("每次分块都不超过上限",
                  n_calls > 0 and all(len(c[0]) <= md_server.TRANSLATE_CHUNK_CHARS
                                      for c in FakeClient.calls_list),
                  str([len(c[0]) for c in FakeClient.calls_list]))
            check("分块译文按顺序拼接",
                  (j.get("text") or "").count("你好，世界") == n_calls,
                  "%r vs %d" % ((j.get("text") or "")[:100], n_calls))

            FakeClient.calls_list = []
            st, j = post("/api/translate", {"text": long_text,
                                            "config": {"backend": "deepseek",
                                                       "api_key": "sk-test",
                                                       "model": "deepseek-chat"}})
            check("DeepSeek 关闭思考后长文单次请求不再分块",
                  st == 200 and j.get("ok") is True and len(FakeClient.calls_list) == 1
                  and FakeClient.calls_list[0][0] == long_text,
                  "calls=%d lens=%s" % (len(FakeClient.calls_list),
                                        [len(c[0]) for c in FakeClient.calls_list]))

            calls[:] = []
            st, j = post("/api/translate", {"text": "Hello",
                                            "config": {"backend": "deepseek",
                                                       "api_key": "sk-test",
                                                       "model": "deepseek-chat",
                                                       "translate_model": "custom-flash"}})
            check("显式翻译模型优先",
                  j.get("ok") is True and calls and calls[-1].get("model") == "custom-flash",
                  str(calls[-1:])[:160])

            calls[:] = []
            st, j = post("/api/translate", {"text": "Hello",
                                            "config": {"backend": "lmstudio",
                                                       "model": "qwen3"}})
            check("其他后端沿用当前模型",
                  j.get("ok") is True and calls and calls[-1].get("model") == "qwen3",
                  str(calls[-1:])[:160])

            st, j = post("/api/translate", {"text": "Hello",
                                            "config": {"backend": "openai",
                                                       "api_key": "sk-test",
                                                       "model": ""}})
            check("openai 无模型 → ok:false 并提示",
                  st == 200 and j.get("ok") is False and "模型" in (j.get("error") or ""),
                  str(j)[:160])

            FakeClient.raise_error = True
            st, j = post("/api/translate", {"text": "Hello",
                                            "config": {"backend": "deepseek",
                                                       "api_key": "sk-test"}})
            check("模型报错 → 200 + ok:false",
                  st == 200 and j.get("ok") is False and "401" in (j.get("error") or ""),
                  str(j)[:160])
        finally:
            FakeClient.raise_error = False
            httpd.shutdown()
            httpd.server_close()
    finally:
        md_server._llm.LLMClient = real_client

    print("\n%s" % ("ALL PASS" if not fails else "FAILED: %s" % fails))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
