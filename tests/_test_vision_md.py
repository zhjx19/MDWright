# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wUwproject. Licensed under GNU AGPL v3 or later.
"""截图转 Markdown 的服务端回归：
- 识图模型解析：留空时 DeepSeek → deepseek-flash，其他后端沿用当前模型；显式填的优先
- LLMClient.chat_vision：请求体里是 image_url 内容块（Ollama 是 images 字段）、
  温度固定 0.1、系统提示词固定（转写 / $公式$ / 表格 / 不概括）
- POST /api/image-to-md：缺图 / 非图片 / 超大图被拒；成功回 markdown + 用的模型；
  模型报错以 200 + ok:false 回传（前端统一读 error）
（不联网：urlopen 与 LLMClient 都在本文件里替换掉。）
"""
# --- 测试入口 shim：见 _test_outpath.py 同名说明 ---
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

HERE = _ROOT          # 仓库根（本文件在 tests/ 下）
sys.path.insert(0, HERE)
sys.argv = ["md_server.py"]
import md_server   # noqa: E402
import llm_client  # noqa: E402

PORT = 18777
fails = []


def check(name, cond, detail=""):
    print("%-46s %s %s" % (name, "PASS" if cond else "FAIL", detail))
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


def capture_urlopen(answer_text="ok"):
    """替换 urlopen：记下请求体，回一个 OpenAI 形状的响应。"""
    seen = {}

    def fake(req, timeout=None):
        try:
            seen["url"] = req.full_url
            seen["body"] = json.loads((req.data or b"{}").decode("utf-8"))
        except Exception:
            seen["body"] = None
        if "ollama" in (seen.get("url") or ""):
            return _FakeResp(json.dumps({"message": {"content": answer_text}}).encode())
        return _FakeResp(json.dumps(
            {"choices": [{"message": {"content": answer_text}}]}).encode())

    return fake, seen


def main():
    data_url = "data:image/png;base64," + "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
    orig = llm_client.urllib.request.urlopen
    try:
        # ---- 识图模型解析 ----
        check("DeepSeek 留空 → deepseek-flash",
              md_server._vision_model_for(
                  {"backend": "deepseek", "model": "deepseek-chat"}) == "deepseek-flash")
        check("显式填的识图模型优先",
              md_server._vision_model_for(
                  {"backend": "deepseek", "vision_model": "glm-4v", "model": "x"}) == "glm-4v")
        check("非 DeepSeek 留空 → 当前模型",
              md_server._vision_model_for(
                  {"backend": "lmstudio", "model": "qwen2-vl"}) == "qwen2-vl")
        check("回归：vision_model 会被归一保存",
              md_server._norm_llm_config({"vision_model": "  glm-4v  "})["vision_model"] == "glm-4v")

        # ---- 模型输出归一：\(..\) / \[..\] → $..$ / $$..$$ ----
        raw = ("文字里 \\(a^2+b^2\\) 与 \\(c^2\\)\n\n"
               "\\[E=mc^2\\]\n\n"
               "```r\nx <- \\(a\\)   # 围栏内不动\n```\n\n"
               "行内代码 `\\(b\\)` 也不动\n")
        norm = md_server._normalize_md_math(raw)
        check("行内 \\(..\\) → $..$",
              "$a^2+b^2$" in norm and "$c^2$" in norm and "\\(" not in norm.split("```")[0],
              norm[:80])
        check("行间 \\[..\\] → $$..$$", "$$E=mc^2$$" in norm, norm[:120])
        check("围栏内原样", "x <- \\(a\\)" in norm)
        check("行内代码原样", "`\\(b\\)`" in norm)
        check("归一幂等", md_server._normalize_md_math(norm) == norm)

        # ---- 请求体形状（DeepSeek / OpenAlex 兼容族）----
        fake, seen = capture_urlopen("已转写 $x^2$")
        llm_client.urllib.request.urlopen = fake
        out = llm_client.LLMClient({"backend": "deepseek", "model": "deepseek-flash",
                                    "api_key": "sk-test", "temperature": 0.9}).chat_vision(data_url)
        body = seen.get("body") or {}
        parts = (((body.get("messages") or [{}])[-1]) or {}).get("content") or []
        check("返回模型原文", out == "已转写 $x^2$", out)
        check("请求用识图模型", body.get("model") == "deepseek-flash", str(body.get("model")))
        check("内容块是 image_url",
              any(isinstance(c, dict) and c.get("type") == "image_url"
                  and (c.get("image_url") or {}).get("url") == data_url for c in parts),
              str(parts)[:200])
        check("提示词固定且要求 $公式$",
              "LaTeX" in (((body.get("messages") or [{}])[0]) or {}).get("content", "")
              and "$...$" in (((body.get("messages") or [{}])[0]) or {}).get("content", "")
              and "不要用" in (((body.get("messages") or [{}])[0]) or {}).get("content", ""))
        check("转写温度固定 0.1（不跟对话温度）", body.get("temperature") == 0.1,
              str(body.get("temperature")))

        # ---- Ollama 走 images 字段 ----
        fake2, seen2 = capture_urlopen("ollama ok")
        llm_client.urllib.request.urlopen = fake2
        llm_client.LLMClient({"backend": "ollama", "model": "qwen2-vl"}).chat_vision(data_url)
        m = ((seen2.get("body") or {}).get("messages") or [{}])[1]
        check("Ollama 用 messages[].images",
              isinstance(m.get("images"), list) and m["images"]
              and not m["images"][0].startswith("data:"), str(m)[:160])
    finally:
        llm_client.urllib.request.urlopen = orig

    # ---- 路由：模型选择 / 错误回传 ----
    calls = []

    class FakeClient(object):
        def __init__(self, cfg):
            calls.append(dict(cfg))

        def chat_vision(self, data_url, prompt=None, max_tokens=None):
            if FakeClient.raise_error:
                raise llm_client.LLMError("HTTP 400: model does not support image input")
            return FakeClient.reply

    FakeClient.raise_error = False
    FakeClient.reply = "# 标题\n\n行内公式 $a^2+b^2=c^2$\n"
    real_client = md_server._llm.LLMClient
    md_server._llm.LLMClient = FakeClient
    try:
        httpd = md_server.ReuseTCPServer(("127.0.0.1", PORT), md_server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        time.sleep(0.4)
        try:
            st, j = post("/api/image-to-md", {})
            check("缺图被拒（400）", st == 400 and j.get("ok") is False, str(j)[:120])

            st, j = post("/api/image-to-md", {"dataUrl": "http://x/y.png"})
            check("非 data URL 被拒（400）", st == 400 and j.get("ok") is False, str(j)[:120])

            saved_limit = md_server.MAX_IMAGE_DATA_URL
            md_server.MAX_IMAGE_DATA_URL = 64
            st, j = post("/api/image-to-md", {"dataUrl": data_url})
            md_server.MAX_IMAGE_DATA_URL = saved_limit
            check("超大图被拒（400）", st == 400 and "过大" in (j.get("error") or ""), str(j)[:120])

            calls[:] = []
            st, j = post("/api/image-to-md", {"dataUrl": data_url,
                                              "config": {"backend": "deepseek",
                                                         "api_key": "sk-test",
                                                         "model": "deepseek-chat"}})
            check("成功回 markdown", st == 200 and j.get("ok") is True
                  and "a^2+b^2=c^2" in (j.get("markdown") or ""), str(j)[:160])
            check("路由把识图模型替换成 deepseek-flash",
                  j.get("model") == "deepseek-flash" and calls
                  and calls[-1].get("model") == "deepseek-flash",
                  str(calls[-1:])[:160])

            calls[:] = []
            st, j = post("/api/image-to-md", {"dataUrl": data_url,
                                              "config": {"backend": "lmstudio",
                                                         "model": "qwen2-vl"}})
            check("其他后端沿用当前模型",
                  j.get("ok") is True and calls and calls[-1].get("model") == "qwen2-vl",
                  str(calls[-1:])[:160])

            # 模型回 \(..\)：路由回给前端的必须是 $..$（本次修的正是这条）
            FakeClient.reply = "行内 \\(a^2\\) 与 \\(b_1\\)\n\n\\[c^2\\]\n"
            st, j = post("/api/image-to-md", {"dataUrl": data_url,
                                              "config": {"backend": "deepseek",
                                                         "api_key": "sk-test"}})
            md = j.get("markdown") or ""
            check("路由把 \\(..\\) 归一成 $..$",
                  j.get("ok") is True and "$a^2$" in md and "$b_1$" in md
                  and "\\(" not in md, md[:120])
            check("路由把 \\[..\\] 归一成 $$..$$", "$$c^2$$" in md, md[:120])

            FakeClient.raise_error = True
            st, j = post("/api/image-to-md", {"dataUrl": data_url,
                                              "config": {"backend": "deepseek",
                                                         "api_key": "sk-test"}})
            check("模型报错 → 200 + ok:false",
                  st == 200 and j.get("ok") is False
                  and ("不支持" in (j.get("error") or "")
                       or "image input" in (j.get("error") or "")),
                  str(j)[:200])
        finally:
            FakeClient.raise_error = False
            httpd.shutdown()
            httpd.server_close()
    finally:
        md_server._llm.LLMClient = real_client

    print()
    if fails:
        print("FAIL: %d 项未通过：%s" % (len(fails), "、".join(fails)))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
