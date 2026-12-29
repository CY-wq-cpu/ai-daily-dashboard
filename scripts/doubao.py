#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
豆包（火山方舟 OpenAI 兼容接口）封装

对外提供 4 个能力：
  - translate_titles  英文标题 → 中文标题（FR-04）
  - classify_items    判定三大主题之一，或 0 表示过滤（FR-03）
  - judge_same_event  对疑似同组条目判断是否同一事件（FR-05）
  - summarize         基于当日去重标题生成 3-5 条要点、约 200 字的每日总结（FR-06）

约定：
  - 接口地址：{ARK_BASE_URL}/chat/completions，默认 https://ark.cn-beijing.volces.com/api/v3
  - 密钥与模型：环境变量 ARK_API_KEY、ARK_MODEL（ARK_BASE_URL 可选）
  - 所有调用超时 60 秒，失败或异常重试 1 次；仍失败抛 DoubaoError，由上层降级
"""
from __future__ import annotations

import json
import os
import re
import time
import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config  # noqa: E402


class DoubaoError(RuntimeError):
    """豆包调用失败（网络、鉴权、格式等）。"""


# ---------------------------------------------------------------------------
# 基础调用
# ---------------------------------------------------------------------------

def _settings() -> tuple[str, str, str]:
    """返回 (api_key, model, base_url)。每次实时读取环境变量（支持 .env）。"""
    config.load_dotenv()
    api_key = os.environ.get("ARK_API_KEY", "").strip()
    model = os.environ.get("ARK_MODEL", "").strip()
    base_url = (os.environ.get("ARK_BASE_URL", "").strip() or config.DEFAULT_ARK_BASE_URL).rstrip("/")
    return api_key, model, base_url


def is_configured() -> bool:
    api_key, model, _ = _settings()
    return bool(api_key and model)


def chat(messages: list[dict], *, temperature: float = config.ARK_TEMPERATURE,
         max_tokens: int | None = None, timeout: int = config.ARK_TIMEOUT,
         retries: int = config.ARK_RETRIES) -> str:
    """调用 Chat Completions，返回助手文本。失败重试 retries 次后抛 DoubaoError。"""
    api_key, model, base_url = _settings()
    if not api_key:
        raise DoubaoError("ARK_API_KEY 未配置")
    if not model:
        raise DoubaoError("ARK_MODEL 未配置")

    url = f"{base_url}/chat/completions"
    payload: dict = {"model": model, "messages": messages, "temperature": temperature}
    if max_tokens:
        payload["max_tokens"] = max_tokens
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    last_err: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=timeout)
            if resp.status_code != 200:
                raise DoubaoError(f"HTTP {resp.status_code}: {resp.text[:300]}")
            data = resp.json()
            try:
                content = data["choices"][0]["message"]["content"]
            except (KeyError, IndexError, TypeError):
                raise DoubaoError(f"响应结构异常：{str(data)[:200]}")
            if isinstance(content, list):
                content = "".join(
                    (part.get("text") or "") for part in content if isinstance(part, dict)
                )
            content = (content or "").strip()
            if not content:
                raise DoubaoError("返回内容为空")
            return content
        except Exception as exc:  # noqa: BLE001 —— 统一重试后抛出
            last_err = exc
            if attempt < retries:
                time.sleep(2)
    raise DoubaoError(f"豆包调用失败（已重试 {retries} 次）：{last_err}")


def extract_json(text: str):
    """从模型输出中提取 JSON（容忍 ```json 代码块、<think> 段与前后说明文字）。"""
    t = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", t, flags=re.S)
    if fence:
        t = fence.group(1).strip()
    try:
        return json.loads(t)
    except Exception:  # noqa: BLE001
        pass
    starts = [i for i in (t.find("{"), t.find("[")) if i >= 0]
    if not starts:
        raise DoubaoError(f"模型输出不是 JSON：{t[:120]}")
    start = min(starts)
    end = max(t.rfind("}"), t.rfind("]"))
    if end <= start:
        raise DoubaoError(f"模型输出 JSON 不完整：{t[:120]}")
    try:
        return json.loads(t[start:end + 1])
    except Exception as exc:  # noqa: BLE001
        raise DoubaoError(f"模型输出 JSON 解析失败：{exc}; 原文 {t[:160]}")


# ---------------------------------------------------------------------------
# FR-04 标题翻译
# ---------------------------------------------------------------------------

TRANSLATE_SYSTEM = """你是科技媒体译者。请把下面每条英文标题翻译成简洁、准确、自然的中文新闻标题：
- 忠实原文，不添加原文没有的信息，不夸大、不猜测；
- 公司名、产品名、模型名保留通行英文写法（如 OpenAI、Claude、GPT-6、Gemini、Agent），不要强行音译；
- 每条控制在 42 个汉字以内，不加引号、句号或“标题：”前缀；
- 形如「owner/repo: 描述」的 GitHub 仓库标题，保留 owner/repo 原文，只翻译冒号后的描述。

只输出 JSON 数组，不要任何解释，格式：[{"i": 序号, "zh": "中文标题"}]，必须覆盖每一条输入。"""


def translate_titles(items: list[dict]) -> dict[int, str]:
    """items: [{"i": int, "t": 原标题}] → {i: 中文标题}。"""
    if not items:
        return {}
    user_content = json.dumps(items, ensure_ascii=False)
    raw = chat([
        {"role": "system", "content": TRANSLATE_SYSTEM},
        {"role": "user", "content": user_content},
    ])
    data = extract_json(raw)
    if not isinstance(data, list):
        raise DoubaoError(f"翻译结果应为数组：{raw[:120]}")
    out: dict[int, str] = {}
    for row in data:
        if not isinstance(row, dict):
            continue
        try:
            idx = int(row.get("i"))
        except (TypeError, ValueError):
            continue
        zh = str(row.get("zh") or "").strip().strip("“”\"'")
        if zh:
            out[idx] = zh
    return out


# ---------------------------------------------------------------------------
# FR-03 主题分类（同时完成 AI 相关性与非主题内容过滤）
# ---------------------------------------------------------------------------

CLASSIFY_SYSTEM = """你是严格的 AI 资讯编辑，负责把资讯归入三大主题，并过滤无关内容。

三个主题（返回对应数字）：
1 = 大模型与产品发布：新模型、新版本、新功能、定价与额度变化、API 能力更新、官方 AI 产品发布。
2 = 开源工具与 Agent：开源模型与权重、开源项目、Agent 框架、编程与办公工具、论文与榜单。
3 = AI+云计算/企业落地：云厂商 AI 服务更新、企业 AI 应用案例、行业落地实践、企业级工具与集成。

以下情况一律返回 0（不展示）：
- 与人工智能无关；
- 融资、IPO、人事变动、收购、财报、股价、估值、诉讼、政策监管、地缘政治、网络安全事件等不属于三大主题的动态；
- 广告、招聘、活动预告、会议议程、征文大赛、课程推广、营销软文；
- 无法判断与 AI 相关，或标题过于空泛。

只输出 JSON 数组，不要任何解释，格式：[{"i": 序号, "c": 0|1|2|3}]，必须覆盖每一条输入。"""


def classify_items(items: list[dict]) -> dict[int, int]:
    """items: [{"i": int, "t": 标题, "s": 来源}] → {i: 0|1|2|3}（0=过滤，1/2/3 对应三大主题）。"""
    if not items:
        return {}
    raw = chat([
        {"role": "system", "content": CLASSIFY_SYSTEM},
        {"role": "user", "content": json.dumps(items, ensure_ascii=False)},
    ])
    data = extract_json(raw)
    if not isinstance(data, list):
        raise DoubaoError(f"分类结果应为数组：{raw[:120]}")
    out: dict[int, int] = {}
    for row in data:
        if not isinstance(row, dict):
            continue
        try:
            idx = int(row.get("i"))
            cat = int(row.get("c"))
        except (TypeError, ValueError):
            continue
        if cat not in (0, 1, 2, 3):
            continue
        out[idx] = cat
    return out


# ---------------------------------------------------------------------------
# FR-05 同事件判定
# ---------------------------------------------------------------------------

MERGE_SYSTEM = """你是严谨的新闻编辑，需要判断不同来源的几条资讯是否为“同一事件”。
判定标准：
- 只有明确报道同一件具体事情（同一场发布、同一个模型或产品上线、同一篇论文、同一个开源项目）才算同一事件；
- 同一公司发布的多个不同产品或功能不合并；同一模型的不同评测、观点或教程文章不合并；
- 不能确认时一律不合并，宁缺毋滥。

输入是按标题相似度粗筛出的疑似组，每组内有若干条（i 为全局序号，t 为中文标题，s 为来源）。
请只输出确认可以合并的同一事件分组：{"merges": [[序号, 序号, ...], ...]}；没有可合并的返回 {"merges": []}。
只输出 JSON 对象，不要任何解释。"""


def judge_same_event(clusters: list[list[dict]]) -> list[list[int]]:
    """clusters: [[{"i": int, "t": 中文标题, "s": 来源}, ...], ...] → 确认合并的序号分组列表。"""
    if not clusters:
        return []
    payload = [{"g": gi, "items": c} for gi, c in enumerate(clusters)]
    raw = chat([
        {"role": "system", "content": MERGE_SYSTEM},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ])
    data = extract_json(raw)
    merges = []
    if isinstance(data, dict):
        merges = data.get("merges") or []
    elif isinstance(data, list):
        merges = data
    out: list[list[int]] = []
    for grp in merges:
        if isinstance(grp, list) and len(grp) >= 2:
            ids = []
            for x in grp:
                try:
                    ids.append(int(x))
                except (TypeError, ValueError):
                    pass
            if len(ids) >= 2:
                out.append(ids)
    return out


# ---------------------------------------------------------------------------
# FR-06 每日总结
# ---------------------------------------------------------------------------

SUMMARY_SYSTEM = """你是严谨的 AI 资讯编辑。请根据下面当日去重后的资讯标题清单，写一份“今日速览”。

要求：
1. 输出 3-5 条要点，每条一句话，全部要点合计约 200 个汉字；
2. 只能陈述清单标题中出现的事实，不得推测、不得补充标题之外的信息，不得编造数字或细节；
3. 抓大放小：优先模型/产品发布、重要开源项目、企业落地动向；同一件事只写一次，不要逐条罗列全部标题；
4. 不写空话套话（如“今日 AI 领域精彩纷呈”），直接陈述事实；
5. 使用中文，专有名词保留通用英文名。

只输出 JSON：{"points": ["要点1", "要点2", "要点3"]}"""


def summarize(items: list[dict]) -> list[str]:
    """items: [{"t": 中文标题, "s": 来源}] → 3-5 条要点。失败抛 DoubaoError。"""
    if not items:
        return []
    lines = [f"- {it['t']}（{it['s']}）" for it in items]
    raw = chat([
        {"role": "system", "content": SUMMARY_SYSTEM},
        {"role": "user", "content": "\n".join(lines)},
    ], timeout=config.ARK_TIMEOUT, retries=config.ARK_RETRIES)
    data = extract_json(raw)
    points = data.get("points") if isinstance(data, dict) else data
    if not isinstance(points, list):
        raise DoubaoError(f"总结结果缺少 points 数组：{raw[:120]}")
    cleaned = []
    for p in points:
        text = str(p or "").strip()
        text = re.sub(r"^\s*(?:[-*•]|\d+[.、)]|[一二三四五六七八九十]+[、.])\s*", "", text)
        if text:
            cleaned.append(text)
    if not cleaned:
        raise DoubaoError("总结要点为空")
    lo, hi = config.SUMMARY_POINTS_RANGE
    return cleaned[:hi]
