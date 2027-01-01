# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 wUwproject. Licensed under GNU AGPL v3 (or later).
"""LLM 统一客户端 — LM Studio / Ollama / OpenAI 兼容 / DeepSeek（纯标准库 urllib 零依赖）。

  - LM Studio:  http://<host>:1234/v1/chat/completions
  - Ollama:     http://<host>:11434/api/chat
  - OpenAI 兼容: https://api.openai.com/v1/chat/completions 等（硅基流动、OpenRouter 同构端点通吃）
  - DeepSeek:   https://api.deepseek.com/v1/chat/completions（一等支持：默认地址与模型预设；
                deepseek-reasoner 不支持采样参数，请求体不带 temperature，否则可能 400）

识图（chat_vision）：把截图转成 Markdown。OpenAI 兼容族用 image_url 内容块，
Ollama 用 messages[].images。DeepSeek 侧只有 deepseek-flash 收图，其余模型会 400。

base_url 填到根或 /v1 均可，自动补全。模型列表、配置校验、调用超时与错误归一互相独立，
供 md_server.py 注解/润色/测试共用。
"""
import json
import time
import urllib.request
import urllib.error


class LLMError(Exception):
    pass


class LLMClient:
    """LLM 统一客户端。config 形如:
    {"backend": "lmstudio"|"ollama"|"openai"|"deepseek", "base_url": "...", "model": "",
     "api_key": "", "timeout": 180, "max_tokens": 2048, "temperature": 0.7,
     "web_search": {...联网查询配置，本类不消费，见 web_search.py...}}
    """

    # OpenAI 兼容协议族的后端（同一套端点/鉴权/载荷）
    OPENAI_LIKE = ("openai", "deepseek")

    def __init__(self, config=None):
        cfg = config or {}
        self.backend = (cfg.get("backend") or "lmstudio").lower()
        self.base_url = (cfg.get("base_url") or "").rstrip("/")
        self.model = cfg.get("model") or ""
        self.api_key = cfg.get("api_key") or ""
        try:
            self.timeout = int(cfg.get("timeout", 180))
        except Exception:
            self.timeout = 180
        try:
            self.max_tokens = int(cfg.get("max_tokens", 2048))
        except Exception:
            self.max_tokens = 2048
        try:
            self.temperature = float(cfg.get("temperature", 0.7))
        except Exception:
            self.temperature = 0.7
        if not self.base_url:
            if self.backend == "ollama":
                self.base_url = "http://localhost:11434"
            elif self.backend == "deepseek":
                self.base_url = "https://api.deepseek.com/v1"
            elif self.backend == "openai":
                self.base_url = "https://api.openai.com/v1"
            else:
                self.base_url = "http://localhost:1234"
        # OpenAI 兼容惯例 base_url 含 /v1；填根地址时自动补，两种填法都通
        if self.backend in self.OPENAI_LIKE and not self.base_url.endswith("/v1"):
            self.base_url = self.base_url + "/v1"

    def _is_reasoner(self):
        """DeepSeek 推理模型：不支持采样参数（temperature/top_p），传了可能 400。"""
        return self.backend == "deepseek" and "reasoner" in (self.model or "").lower()

    # ---- 端点与载荷 ----
    def _chat_url(self):
        if self.backend == "ollama":
            return self.base_url + "/api/chat"
        if self.backend in self.OPENAI_LIKE:
            return self.base_url + "/chat/completions"
        return self.base_url + "/v1/chat/completions"

    def _models_url(self):
        if self.backend == "ollama":
            return self.base_url + "/api/tags"
        if self.backend in self.OPENAI_LIKE:
            return self.base_url + "/models"
        return self.base_url + "/v1/models"

    def _headers(self):
        h = {"Content-Type": "application/json"}
        if self.backend in self.OPENAI_LIKE:
            if not self.api_key:
                label = "DeepSeek" if self.backend == "deepseek" else "OpenAI 兼容"
                raise LLMError("%s 后端需先在 LLM 设置中填写 API Key" % label)
            h["Authorization"] = "Bearer " + self.api_key
        return h

    def list_models(self):
        """取当前后端可用模型名列表。LM Studio/OpenAI: data[].id；Ollama: models[].name。"""
        req = urllib.request.Request(self._models_url(), method="GET",
                                     headers=self._headers())
        try:
            with urllib.request.urlopen(req, timeout=min(self.timeout, 15)) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except Exception as e:
            raise LLMError(str(e))
        if self.backend == "ollama":
            names = [m.get("name", "") for m in data.get("models", [])]
        else:
            names = [m.get("id", "") for m in data.get("data", [])]
        return [n for n in names if n]

    def test_connection(self):
        """返回 (ok, message)。模型列表可为空但连接通 —— 也算成功（提示可刷新）。"""
        try:
            models = self.list_models()
            if models:
                return True, "连接成功，可用模型 %d 个：%s" % (
                    len(models), "、".join(models[:6]) + ("…" if len(models) > 6 else ""))
            return True, "连接成功，但后端未返回模型列表。"
        except Exception as e:
            return False, "连接失败：%s" % e

    def chat(self, messages, max_tokens=None, temperature=None, no_thinking=False):
        """一次对话，返回回复文本。messages 为 [{"role","content"}, ...]。

        no_thinking=True 时对 DeepSeek 后端发送 ``thinking: {"type": "disabled"}``
        （DeepSeek 文档的 OpenAI 格式开关），关闭思考模式、不产生 reasoning_content。
        """
        mt = max_tokens or self.max_tokens
        tp = temperature if temperature is not None else self.temperature
        if self.backend == "ollama":
            payload = json.dumps({
                "model": self.model,
                "messages": messages,
                "stream": False,
                "options": {"num_predict": mt, "temperature": tp},
            }).encode("utf-8")
        elif self.backend in self.OPENAI_LIKE:
            if not self.model:
                label = "DeepSeek" if self.backend == "deepseek" else "OpenAI 兼容"
                raise LLMError("%s 后端需先在 LLM 设置中选择模型" % label)
            p = {
                "model": self.model,
                "messages": messages,
                "max_tokens": mt,
            }
            # deepseek-reasoner 不支持采样参数：带上 temperature 可能直接 400
            if not self._is_reasoner():
                p["temperature"] = tp
            if no_thinking and self.backend == "deepseek":
                p["thinking"] = {"type": "disabled"}
            payload = json.dumps(p).encode("utf-8")
        else:
            p = {"messages": messages, "max_tokens": mt, "temperature": tp}
            if self.model:
                p["model"] = self.model
            payload = json.dumps(p).encode("utf-8")
        return self._post(payload)

    # ---- 截图转文字（图片 → Markdown，固定提示词）----
    VISION_PROMPT = (
        "你是文档转写助手。用户给一张截图（可能来自网页、PDF、课件或拍照），"
        "请把它原样转写成 Markdown：\n"
        "1. 按原文顺序输出全部文字，不要概括、不要解释、不要写「以下是」这类引导语，"
        "只输出转写结果本身。\n"
        "2. 公式一律用 LaTeX：行内公式写 $...$，独立成行的公式写 $$...$$；"
        "不要用 \\(...\\) 或 \\[...\\] 这两种定界符。\n"
        "3. 表格用 Markdown 表格；列表保留层级与序号；能判断标题级别就用 # / ##，"
        "拿不准就不要加标题标记。\n"
        "4. 只有原文本身是代码才用围栏代码块（并在围栏后标语言），正文不要包进代码围栏。\n"
        "5. 手写旁注、编号、页眉页脚按出现顺序保留；确实认不出的字用 □ 占位，不要臆造。")

    def chat_vision(self, data_url, prompt=None, max_tokens=None):
        """把一张图（data URL 或纯 base64）转成文字，返回模型原文。

        转写要稳定，温度固定 0.1（不跟随用户给对话设的 temperature）。
        Ollama 用 messages[].images，OpenAI 兼容族用 image_url 内容块。
        """
        mt = max_tokens or self.max_tokens
        sysp = prompt or self.VISION_PROMPT
        ask = "请转写这张图。"
        if self.backend == "ollama":
            b64 = data_url.split(",", 1)[1] if "," in data_url else data_url
            payload = json.dumps({
                "model": self.model,
                "messages": [{"role": "system", "content": sysp},
                             {"role": "user", "content": ask, "images": [b64]}],
                "stream": False,
                "options": {"num_predict": mt, "temperature": 0.1},
            }).encode("utf-8")
        elif self.backend in self.OPENAI_LIKE:
            if not self.model:
                label = "DeepSeek" if self.backend == "deepseek" else "OpenAI 兼容"
                raise LLMError("%s 后端需先在 LLM 设置中选择识图模型" % label)
            p = {"model": self.model,
                 "messages": [{"role": "system", "content": sysp},
                              {"role": "user", "content": [
                                  {"type": "text", "text": ask},
                                  {"type": "image_url", "image_url": {"url": data_url}}]}],
                 "max_tokens": mt}
            if not self._is_reasoner():
                p["temperature"] = 0.1
            payload = json.dumps(p).encode("utf-8")
        else:                                  # LM Studio 等 /v1 兼容端点
            p = {"messages": [{"role": "system", "content": sysp},
                              {"role": "user", "content": [
                                  {"type": "text", "text": ask},
                                  {"type": "image_url", "image_url": {"url": data_url}}]}],
                 "max_tokens": mt, "temperature": 0.1}
            if self.model:
                p["model"] = self.model
            payload = json.dumps(p).encode("utf-8")
        return self._post(payload)

    def _post(self, payload):
        """发一次 chat 请求并取回正文（OpenAI 与 Ollama 的响应形状在这里收敛）。"""
        req = urllib.request.Request(self._chat_url(), data=payload,
                                     headers=self._headers(), method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = resp.read()
        except urllib.error.HTTPError as e:
            err = e.read().decode("utf-8", errors="replace")
            raise LLMError("HTTP %d: %s" % (e.code, err[:300]))
        except urllib.error.URLError as e:
            raise LLMError("连接失败: %s" % getattr(e, "reason", e))
        except Exception as e:
            raise LLMError("LLM 调用异常: %s" % e)
        try:
            data = json.loads(body.decode("utf-8", errors="replace"))
            if self.backend == "ollama":
                out = (data.get("message", {}).get("content") or "").strip()
                if data.get("done_reason") == "length":
                    raise LLMError("模型输出被截断（max_tokens 不足），请调大「最大输出 tokens」后重试")
                return out
            choice = data["choices"][0]
            msg = choice.get("message") or {}
            content = (msg.get("content") or "").strip()
            if choice.get("finish_reason") == "length":
                # 推理模型（如 deepseek-flash）的 reasoning_content 与正文共用 max_tokens；
                # 预算不够时正文可能为空，绝不能当成功返回。
                raise LLMError("模型输出被截断（max_tokens 不足），请调大「最大输出 tokens」后重试")
            return content
        except LLMError:
            raise
        except Exception as e:
            raise LLMError("响应解析失败: %s" % e)

    # ---- 本工具业务封装：润色 / 注解 ----
    def polish(self, text):
        """对话式润色（保持语义与长度，优化表达）。保留 markdown 标记不动。"""
        import html as _h
        sysp = ("你是一个中文写作润色助手。用户给你一段文本，请润色优化："
                "保持原意、结构、篇幅和 Markdown 标记（#、*、`、链接等）完全不变，"
                "仅优化表达的通顺、准确与书面化。只输出润色后的文本，不要解释。")
        return self.chat([{"role": "system", "content": sysp},
                          {"role": "user", "content": text}])

    def explain(self, text):
        """注解式解释：对选中片段给出简要的注释/解释，供用户作为备注模板确认后使用。"""
        sysp = ("你是一个 Markdown 文档注释助手。用户给出一段文本，请你为它写一条"
                "简洁的备注/批注：解释它的含义或补充要点，2-4 句，第一人称可省略。"
                "直接输出备注内容，不要引号、不要'备注：'前缀。")
        return self.chat([{"role": "system", "content": sysp},
                          {"role": "user", "content": text}])

    def translate(self, text, target="zh", bilingual=False, system_prompt=None):
        """翻译：target='zh' 译成简体中文、'en' 译成英文。

        system_prompt 为 AI 设置里的翻译系统提示词（缺省用通用提示词）；其后追加本次
        目标语言与输出形态要求（只译文 / 逐段双语对照），如有方向冲突以本次要求为准。
        """
        lang = "英文（English）" if target == "en" else "简体中文"
        base = (system_prompt or "").strip()
        if base:
            sysp = (base + "\n\n（本次输出目标语言：%s；若上文写有其他目标语言或方向，以本条为准。）"
                    % lang)
        else:
            sysp = "你是一个专业翻译助手。请把用户给出的文本翻译成%s。" % lang
        if bilingual:
            sysp += ("\n\n将译文按原文段落一一对应，融合写成逐段双语对照：每一段先原样保留原文"
                     "（不改字、不改 Markdown 标记），紧接着另起一段输出该段译文；段落顺序与数量"
                     "与原文一一对应；代码、公式、链接、数字与专有名词保持原样。"
                     "只输出双语对照结果本身，不要解释，不要加引号或「译文：」前缀。")
        else:
            sysp += ("\n\n保持 Markdown 结构、代码、公式、链接、数字与专有名词原样，"
                     "译文自然准确；只输出译文本身，不要解释，不要加引号或「译文：」前缀。")
        msgs = [{"role": "system", "content": sysp},
                {"role": "user", "content": text}]
        mt = self._translate_max_tokens(text, bilingual)
        try:
            # 翻译不需要思考模式：DeepSeek 后端显式关闭 thinking，避免预算被推理吃掉也更快
            out = self.chat(msgs, max_tokens=mt, no_thinking=True)
        except LLMError as e:
            # 推理模型把预算耗在 reasoning 上导致截断/空正文：加倍预算重试一次
            if "截断" in str(e) and mt < self._translate_budget_cap():
                out = self.chat(msgs, max_tokens=min(self._translate_budget_cap(), mt * 2),
                                no_thinking=True)
            else:
                raise
        if not out.strip():
            if mt < self._translate_budget_cap():
                out = self.chat(msgs, max_tokens=min(self._translate_budget_cap(), mt * 2),
                                no_thinking=True)
            if not out.strip():
                raise LLMError("模型没有返回内容（若使用推理模型，请调大「最大输出 tokens」后重试）")
        return out

    def _translate_budget_cap(self):
        """翻译单次调用的输出上限：DeepSeek 模型输出窗口大（可整篇单次翻译），给到 131072。"""
        return 131072 if (self.backend == "deepseek" or self._is_reasoner()) else 8192

    def _translate_max_tokens(self, text, bilingual):
        n = len(text or "")
        need = int(n * (2.4 if bilingual else 1.4)) + 1024
        return min(self._translate_budget_cap(), max(self.max_tokens, need))