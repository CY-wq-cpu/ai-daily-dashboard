#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
抓取与清洗（FR-01 / FR-02 的抓取部分）

流程：读取 sources.yaml → 逐个来源抓取（rss / api / web）→ 时间窗口过滤（默认最近 24 小时）
     → 剔除广告/招聘/活动推广/纯营销 → URL 去重（去追踪参数）→ 写出待处理原始条目。

用法：
    python scripts/fetch_news.py                     # 抓取全部启用来源
    python scripts/fetch_news.py --only 量子位        # 只抓指定来源（调试）
    python scripts/fetch_news.py --hours 48          # 调整时间窗口（默认 24 小时）
    python scripts/fetch_news.py --date 2026-12-29   # 指定归档日期（默认北京时间当天）

输出：.build/raw-<date>.json
单个来源失败只记录日志，不中断其他来源。
"""
from __future__ import annotations

import argparse
import calendar
import json
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import requests
import feedparser
from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config  # noqa: E402

# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

_ZERO_WIDTH = re.compile(r"[\u200b-\u200f\u2028-\u202f\ufeff\xa0]")
_SPACE = re.compile(r"\s+")


def clean_text(text: str) -> str:
    if not text:
        return ""
    text = _ZERO_WIDTH.sub(" ", text)
    return _SPACE.sub(" ", text).strip()


# 常见追踪参数（去掉后再做 URL 去重）
TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "utm_id",
    "fbclid", "gclid", "dclid", "msclkid", "yclid", "twclid", "igshid",
    "mc_cid", "mc_eid", "_hsenc", "_hsmi", "mkt_tok", "spm", "scm",
    "from", "ref", "source", "share", "smid", "trk", "trkcampaign", "cmpid", "ncid",
    "sr_share", "s_cid", "wickedid", "oly_anon_id", "oly_enc_id", "vero_id",
    "__twitter_impression", "guccounter", "guce_referrer", "guce_referrer_sig",
}


def normalize_url(url: str) -> str:
    """去掉追踪参数与锚点，统一大小写与末尾斜杠，用于 URL 去重与展示。"""
    url = (url or "").strip()
    if not url:
        return ""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    scheme = (parts.scheme or "https").lower()
    netloc = parts.netloc.lower()
    if netloc.endswith(":80") and scheme == "http":
        netloc = netloc[:-3]
    if netloc.endswith(":443") and scheme == "https":
        netloc = netloc[:-4]
    path = parts.path or "/"
    if len(path) > 1:
        path = path.rstrip("/")
    query_pairs = parse_qsl(parts.query, keep_blank_values=False)
    kept = []
    for k, v in query_pairs:
        kl = k.lower()
        if kl in TRACKING_PARAMS or kl.startswith("utm_"):
            continue
        # 36氪 RSS 的 ?f=rss 属于来源标记
        if kl == "f" and "36kr.com" in netloc:
            continue
        kept.append((k, v))
    query = urlencode(kept, doseq=True)
    return urlunsplit((scheme, netloc, path, query, ""))


# ---------------------------------------------------------------------------
# AI 相关初筛 & 广告推广剔除（仅对综合类来源启用，AI 垂类来源交给豆包判定）
# ---------------------------------------------------------------------------

_EN_AI_WORDS = [
    "ai", "artificial intelligence", "machine learning", "deep learning", "llm",
    "large language model", "gpt", "chatgpt", "openai", "anthropic", "claude",
    "gemini", "deepmind", "llama", "mistral", "qwen", "deepseek", "kimi", "doubao",
    "agent", "agentic", "rag", "mcp", "transformer", "diffusion", "multimodal",
    "generative", "neural", "nlp", "fine-tuning", "embedding", "copilot", "cursor",
    "codex", "openclaw", "aigc", "claude code",
    "hugging face", "inference", "chatbot", "reasoning model", "world model",
    "text-to-", "image generation", "voice clone", "aigc", "gpu", "nvidia",
]
_EN_AI_RE = re.compile(
    r"(?<![a-z0-9])(" + "|".join(re.escape(w) for w in _EN_AI_WORDS) + r")(?![a-z0-9])",
    re.IGNORECASE,
)
_ZH_AI_WORDS = [
    "人工智能", "大模型", "大语言模型", "语言模型", "机器学习", "深度学习", "智能体",
    "AIGC", "生成式", "多模态", "算力", "具身智能", "自动驾驶", "智驾", "神经网络",
    "语音识别", "计算机视觉", "通义", "文心", "豆包", "混元", "盘古大模型", "Kimi",
    "DeepSeek", "OpenAI", "Anthropic", "Claude", "GPT", "Gemini", "Llama", "Qwen",
    "RAG", "MCP", "Agent", "Copilot", "Cursor", "AI编程", "AI应用", "AI眼镜",
    "AI手机", "AI搜索", "AI客服", "AI教育", "AI医疗", "AI芯片", "GPU", "智能驾驶",
    "机器人", "数字人", "提示词", "微调", "推理模型", "开源模型", "模型发布",
    "智谱", "月之暗面", "MiniMax", "阶跃星辰", "百川智能", "零一万物",
]
_ZH_AI_RE = re.compile("|".join(re.escape(w) for w in _ZH_AI_WORDS), re.IGNORECASE)

_AD_PROMO_WORDS = [
    "招聘", "诚聘", "内推", "校招", "社招", "扫码报名", "立即报名", "活动报名", "报名开启",
    "活动预告", "直播预告", "议程", "嘉宾阵容", "嘉宾公布", "限时优惠", "满减", "代金券",
    "优惠券", "促销", "抽奖", "免费领取", "免费下载", "白皮书下载", "有奖", "征文", "大赛",
    "峰会报名", "大会报名", "课程推荐", "训练营", "限时特惠", "早鸟票", "展位", "招商",
    "hiring", "we are hiring", "job opening", "join our team", "register now",
    "sign up now", "sponsored", "advertisement", "giveaway", "coupon", "promo code",
    "black friday", "cyber monday", "webinar", "book a demo", "free trial",
    "request a demo", "sales outreach", "press release", "partnership announcement",
]
_AD_PROMO_RE = re.compile(
    r"(?<![a-z])(" + "|".join(re.escape(w) for w in _AD_PROMO_WORDS) + r")(?![a-z])",
    re.IGNORECASE,
)

# 综合类来源：先用 AI 关键词初筛，再交给豆包分类
KEYWORD_FILTERED_HOSTS = (
    "36kr.com", "infoq.cn", "leiphone.com", "ifanr.com", "developer.aliyun.com",
    "cloud.tencent.com", "github.com/trending",
)


def needs_keyword_filter(url: str) -> bool:
    return any(h in url for h in KEYWORD_FILTERED_HOSTS)


def is_ai_related(text: str) -> bool:
    return bool(_EN_AI_RE.search(text) or _ZH_AI_RE.search(text))


def is_ad_or_promo(text: str) -> bool:
    return bool(_AD_PROMO_RE.search(text))


# ---------------------------------------------------------------------------
# 条目构造
# ---------------------------------------------------------------------------

def make_item(src: dict, title: str, url: str, published: datetime | None,
              *, date_only: bool = False, rank: float = 0.0) -> dict:
    """构造内部条目（下划线开头字段仅内部使用，写出前会去掉）。"""
    return {
        "source": src["name"],
        "source_group": src.get("group", ""),
        "weight": float(src.get("weight", 1.0)),
        "lang": src.get("lang", "zh"),
        "title_original": clean_text(title),
        "url": normalize_url(url),
        "_dt": published,          # datetime (UTC) 或 None
        "_date_only": date_only,   # 来源只给到日期（无时分）
        "_rank": float(rank or 0.0),
    }


def _to_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _dt_from_struct(st) -> datetime | None:
    if not st:
        return None
    try:
        return datetime.fromtimestamp(calendar.timegm(st), tz=timezone.utc)
    except (ValueError, OverflowError, TypeError):
        return None


# ---------------------------------------------------------------------------
# 各类来源解析
# ---------------------------------------------------------------------------

def parse_rss_feed(content: bytes, src: dict) -> list[dict]:
    """解析 RSS / Atom（feedparser 同时支持两者）。"""
    feed = feedparser.parse(content)
    items = []
    for e in feed.entries:
        title = clean_text(e.get("title") or "")
        link = (e.get("link") or "").strip()
        if not title or not link:
            continue
        dt = None
        for key in ("published_parsed", "updated_parsed", "created_parsed"):
            dt = _dt_from_struct(e.get(key))
            if dt:
                break
        items.append(make_item(src, title, link, dt))
    return items


def parse_anthropic(html: bytes, src: dict) -> list[dict]:
    """Anthropic News 网页：<article> 卡片内 <h2>/<h3> 标题 + <time> 日期 + 文章链接。"""
    soup = BeautifulSoup(html, "html.parser")
    items = []
    for art in soup.find_all("article"):
        t = art.find("time")
        title_el = art.find(["h2", "h3"])
        if not t or not title_el:
            continue
        title = clean_text(title_el.get_text(" ", strip=True))
        link = None
        for a in art.find_all("a", href=True):
            h = a["href"].strip()
            if h.startswith("/") and not h.startswith("//") and not h.startswith("/news/"):
                link = "https://www.anthropic.com" + h
                break
        if not title or not link:
            continue
        date_txt = t.get_text(strip=True)
        dt = None
        for fmt in ("%b %d, %Y", "%B %d, %Y"):
            try:
                d = datetime.strptime(date_txt, fmt)
                dt = d.replace(tzinfo=config.BEIJING)
                break
            except ValueError:
                continue
        items.append(make_item(src, title, link, dt, date_only=True))
    return items


def parse_github_trending(html: bytes, src: dict) -> list[dict]:
    """GitHub Trending 页面：article.Box-row → 仓库名 + 描述。"""
    soup = BeautifulSoup(html, "html.parser")
    items = []
    for art in soup.select("article.Box-row"):
        a = art.select_one("h2 a[href]")
        if not a:
            continue
        href = a["href"].strip().strip("/")
        segs = [s for s in href.split("/") if s]
        if len(segs) < 2:
            continue
        repo = f"{segs[0]}/{segs[1]}"
        desc_el = art.find("p")
        desc = clean_text(desc_el.get_text(" ", strip=True)) if desc_el else ""
        title = f"{repo}: {desc}" if desc else repo
        items.append(make_item(src, title, f"https://github.com/{repo}", None))
    return items


def parse_aliyun(html: bytes, src: dict) -> list[dict]:
    """阿里云开发者社区（AI 领域）列表页：li.all-list-box → 标题链接 + span.time。"""
    soup = BeautifulSoup(html, "html.parser")
    items = []
    for li in soup.select("li.all-list-box"):
        a = li.select_one('a[href^="/article/"]')
        if not a:
            continue
        url = "https://developer.aliyun.com" + a["href"].split("?")[0]
        title = clean_text(a.get("title") or a.get_text(" ", strip=True))
        if not title:
            continue
        date_el = li.select_one("span.time")
        dt = None
        if date_el:
            try:
                d = datetime.strptime(date_el.get_text(strip=True)[:10], "%Y-%m-%d")
                dt = d.replace(tzinfo=config.BEIJING)
            except ValueError:
                dt = None
        items.append(make_item(src, title, url, dt, date_only=bool(dt)))
    return items


def parse_tencent(html: bytes, src: dict) -> list[dict]:
    """腾讯云开发者社区首页文章卡片。"""
    soup = BeautifulSoup(html, "html.parser")
    items = []
    for card in soup.select(".cdc-article-panel-response2"):
        title_el = card.select_one(".cdc-article-panel-response2__title-text")
        link_el = card.select_one("a.cdc-article-panel-response2__title[href]")
        if not title_el or not link_el:
            continue
        title = clean_text(title_el.get_text(" ", strip=True))
        url = link_el["href"].split("?")[0]
        date_el = card.select_one(".cdc-article-panel-response2__date")
        dt = None
        if date_el:
            try:
                d = datetime.strptime(date_el.get_text(strip=True)[:10], "%Y-%m-%d")
                dt = d.replace(tzinfo=config.BEIJING)
            except ValueError:
                dt = None
        items.append(make_item(src, title, url, dt, date_only=bool(dt)))
    return items


def parse_hf_papers(payload: object, src: dict) -> list[dict]:
    """Hugging Face Daily Papers 接口 JSON。"""
    if not isinstance(payload, list):
        return []
    items = []
    for it in payload:
        if not isinstance(it, dict):
            continue
        paper = it.get("paper") if isinstance(it.get("paper"), dict) else {}
        title = clean_text(it.get("title") or paper.get("title") or "")
        pid = paper.get("id") or ""
        if not title or not pid:
            continue
        url = f"https://huggingface.co/papers/{pid}"
        raw_dt = it.get("publishedAt") or paper.get("publishedAt") or ""
        dt = None
        try:
            dt = datetime.fromisoformat(raw_dt.replace("Z", "+00:00")).astimezone(timezone.utc)
        except ValueError:
            dt = None
        upvotes = paper.get("upvotes") or 0
        items.append(make_item(src, title, url, dt, rank=upvotes))
    return items


def parse_arxiv(content: bytes, src: dict) -> list[dict]:
    """arXiv API 返回 Atom feed，按发布时间倒序取最近条目。"""
    return parse_rss_feed(content, src)


# ---------------------------------------------------------------------------
# 抓取调度
# ---------------------------------------------------------------------------

WEB_PARSERS = {
    "anthropic.com": parse_anthropic,
    "github.com/trending": parse_github_trending,
    "developer.aliyun.com": parse_aliyun,
    "cloud.tencent.com": parse_tencent,
}

API_PARSERS = {
    "huggingface.co/api/daily_papers": ("json", parse_hf_papers),
    "export.arxiv.org/api/query": ("bytes", parse_arxiv),
}


def http_get(session: requests.Session, url: str, retries: int = 2, headers: dict | None = None):
    """带一次重试的 GET（网络抖动 / TLS 瞬断时重试）。"""
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = session.get(url, timeout=config.FETCH_TIMEOUT, headers=headers)
            resp.raise_for_status()
            return resp
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if attempt < retries:
                time.sleep(1.5)
    assert last_exc is not None
    raise last_exc


def fetch_source(session: requests.Session, src: dict, now_local: datetime, hours: int) -> tuple[list[dict], dict]:
    """抓取单个来源并返回（窗口内条目, 统计信息）。异常向上抛出，由调用方隔离。"""
    url = src["url"]
    stype = (src.get("type") or "rss").lower()
    stat = {"fetched": 0, "kept": 0, "error": ""}

    if stype == "rss":
        resp = http_get(session, url)
        ctype = resp.headers.get("content-type") or ""
        head = resp.content[:600]
        if "xml" not in ctype and b"<rss" not in head and b"<feed" not in head and b"<?xml" not in head:
            raise ValueError(f"返回内容不是 RSS/Atom（content-type={ctype}）")
        items = parse_rss_feed(resp.content, src)
    elif stype == "api":
        parser = None
        for key, (mode, fn) in API_PARSERS.items():
            if key in url:
                parser = (mode, fn)
                break
        if not parser:
            raise ValueError(f"未适配的 api 来源地址：{url}")
        resp = http_get(session, url)
        mode, fn = parser
        payload = resp.json() if mode == "json" else resp.content
        items = fn(payload, src)
    elif stype == "web":
        parser = None
        for key, fn in WEB_PARSERS.items():
            if key in url:
                parser = fn
                break
        if not parser:
            raise ValueError(f"未适配的 web 来源地址：{url}")
        # 部分站点（如腾讯云开发者社区）对自定义 Accept 头会返回人机校验页，网页抓取统一用 */*
        resp = http_get(session, url, headers={"Accept": "*/*"})
        items = parser(resp.content, src)
    else:
        raise ValueError(f"未知来源类型：{stype}")

    stat["fetched"] = len(items)

    # 1) 时间窗口
    now_utc = now_local.astimezone(timezone.utc)
    start_utc = now_utc - timedelta(hours=hours)
    start_date = (now_local - timedelta(hours=hours)).date()
    in_window = []
    for it in items:
        dt = _to_utc(it.get("_dt"))
        it["_dt"] = dt
        if dt is None:
            in_window.append(it)          # 缺发布时间：以抓取时间近似（后续标记）
            continue
        if it.get("_date_only"):
            d = dt.astimezone(config.BEIJING).date()
            if start_date <= d <= now_local.date():
                in_window.append(it)
            continue
        if start_utc - timedelta(minutes=5) <= dt <= now_utc + timedelta(minutes=15):
            in_window.append(it)

    # 2) 广告 / 招聘 / 活动推广剔除
    in_window = [it for it in in_window if not is_ad_or_promo(it["title_original"])]

    # 3) 综合类来源做 AI 关键词初筛（AI 垂类来源交给豆包分类判定）
    if needs_keyword_filter(url):
        before = len(in_window)
        in_window = [it for it in in_window if is_ai_related(it["title_original"])]
        stat["keyword_dropped"] = before - len(in_window)

    # 4) 单来源条数上限：优先 rank 高、时间新的
    limit = config.PER_SOURCE_LIMIT.get(src["name"])
    if limit and len(in_window) > limit:
        in_window.sort(key=lambda it: (-(it.get("_rank") or 0), -(it["_dt"].timestamp() if it["_dt"] else 0)))
        in_window = in_window[:limit]

    stat["kept"] = len(in_window)
    return in_window, stat


def dedupe_by_url(items: list[dict], fetched_at: datetime) -> list[dict]:
    """URL 去重：同一 URL 只保留一条（优先权重高、有精确发布时间、时间较早者）。"""
    best: dict[str, dict] = {}
    for it in items:
        key = it["url"]
        if not key:
            continue
        cand_key = (
            -it["weight"],
            it.get("_date_only", False),
            it["_dt"] or datetime.max.replace(tzinfo=timezone.utc),
        )
        if key not in best:
            best[key] = it
            best[key]["_sort_key"] = cand_key
        elif cand_key < best[key]["_sort_key"]:
            best[key] = it
            best[key]["_sort_key"] = cand_key
    return list(best.values())


def finalize(items: list[dict], fetched_at: datetime) -> list[dict]:
    """去掉内部字段，缺发布时间用抓取时间近似并记录。"""
    out = []
    for it in items:
        dt = it["_dt"]
        estimated = dt is None
        if estimated:
            dt = fetched_at
        rec = {
            "source": it["source"],
            "source_group": it["source_group"],
            "weight": round(float(it["weight"]), 2),
            "lang": it["lang"],
            "title_original": it["title_original"],
            "url": it["url"],
            "published_at": dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "published_estimated": estimated,
        }
        if it.get("_date_only"):
            rec["date_only"] = True
        out.append(rec)
    out.sort(key=lambda r: (r["source"], r["published_at"]))
    return out


def load_sources() -> list[dict]:
    import yaml
    with open(config.SOURCES_FILE, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if not isinstance(data, list):
        raise SystemExit("sources.yaml 格式错误：顶层应为列表")
    sources = []
    for i, s in enumerate(data):
        if not isinstance(s, dict):
            continue
        for field in ("name", "type", "url"):
            if not s.get(field):
                raise SystemExit(f"sources.yaml 第 {i + 1} 项缺少字段 {field}")
        s.setdefault("group", "")
        s.setdefault("lang", "zh")
        s.setdefault("enabled", True)
        s.setdefault("weight", 1.0)
        sources.append(s)
    return sources


def main() -> int:
    parser = argparse.ArgumentParser(description="抓取 AI 资讯原始条目")
    parser.add_argument("--date", default="", help="归档日期 YYYY-MM-DD（默认北京时间当天）")
    parser.add_argument("--hours", type=int, default=config.DEFAULT_WINDOW_HOURS, help="时间窗口小时数（默认 24）")
    parser.add_argument("--only", default="", help="只抓名称包含该子串的来源（调试用）")
    parser.add_argument("--out", default="", help="输出文件路径（默认 .build/raw-<date>.json）")
    args = parser.parse_args()

    now_local = config.beijing_now()
    date_str = args.date or now_local.strftime("%Y-%m-%d")
    fetched_at = now_local.astimezone(timezone.utc)

    sources = [s for s in load_sources() if s.get("enabled", True)]
    if args.only:
        sources = [s for s in sources if args.only in s["name"]]
    # 权重高的先抓，URL 去重时优先保留
    sources.sort(key=lambda s: (-float(s.get("weight", 1.0)), s["name"]))

    session = requests.Session()
    session.headers.update({
        "User-Agent": config.USER_AGENT,
        "Accept": "application/rss+xml, application/atom+xml, application/xml, application/json, text/html;q=0.9, */*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    })

    all_items: list[dict] = []
    report = []
    print(f"== 抓取开始 {now_local.strftime('%Y-%m-%d %H:%M:%S %z')} | 窗口 {args.hours}h | 启用来源 {len(sources)} 个 ==", flush=True)
    for src in sources:
        try:
            items, stat = fetch_source(session, src, now_local, args.hours)
            all_items.extend(items)
            extra = f" | 关键词初筛剔除 {stat.get('keyword_dropped', 0)}" if stat.get("keyword_dropped") else ""
            print(f"[OK]   {src['name']}: 抓取 {stat['fetched']} 条 → 窗口内保留 {stat['kept']} 条{extra}", flush=True)
            report.append({"name": src["name"], "ok": True, **stat})
        except Exception as exc:  # noqa: BLE001 —— 单个来源失败隔离，不中断整体流程
            msg = f"{type(exc).__name__}: {str(exc)[:200]}"
            print(f"[FAIL] {src['name']}: {msg}", flush=True)
            report.append({"name": src["name"], "ok": False, "error": msg})

    before = len(all_items)
    deduped = dedupe_by_url(all_items, fetched_at)
    print(f"== URL 去重: {before} → {len(deduped)} 条 ==", flush=True)

    if args.only and not args.date:
        # 调试单源时不落盘覆盖全量，仅打印
        print(json.dumps(finalize(deduped, fetched_at)[:5], ensure_ascii=False, indent=2))
        return 0

    output = {
        "date": date_str,
        "fetched_at": now_local.isoformat(timespec="seconds"),
        "window_hours": args.hours,
        "sources": report,
        "items": finalize(deduped, fetched_at),
    }
    out_path = Path(args.out) if args.out else (config.BUILD_DIR / f"raw-{date_str}.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    fails = [r["name"] for r in report if not r["ok"]]
    print(f"== 写出 {out_path} | 共 {len(output['items'])} 条 | 失败来源 {len(fails)} 个 {fails if fails else ''} ==", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())