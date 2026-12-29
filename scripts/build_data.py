#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
合并与生成每日数据（FR-03 ~ FR-06 的组装部分）

输入：.build/raw-<date>.json（fetch_news.py 产出）
流程：标题翻译 → 主题分类（过滤非主题/非 AI）→ 同事件粗聚类 + 豆包判定 → 选主条目
     → 生成每日总结 → 写 data/YYYY-MM-DD.json 与 data/index.json

用法：
    python scripts/build_data.py                  # 处理北京时间当天
    python scripts/build_data.py --date 2026-12-29
    python scripts/build_data.py --no-ai          # 不调用豆包（降级自测：不翻译/启发式分类/不合并不总结）
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config  # noqa: E402
import doubao  # noqa: E402

# ---------------------------------------------------------------------------
# 文本切分（用于同事件粗聚类）
# ---------------------------------------------------------------------------

_WORD_RE = re.compile(r"[a-z0-9][a-z0-9\-\.]*")
_ENTITY_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9\-\.]*")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
STOP_EN = {
    "the", "a", "an", "of", "to", "in", "on", "for", "and", "or", "with", "at", "by",
    "from", "is", "are", "was", "were", "be", "as", "its", "it", "this", "that", "new",
    "how", "why", "what", "after", "over", "into", "than", "will", "can", "has", "have",
    "not", "but", "you", "your", "we", "our", "their", "they", "more", "most", "up",
    "out", "about", "vs", "via", "said", "says", "his", "her", "he", "she", "one", "two",
    "first", "best", "top", "get", "gets", "make", "making", "made", "use", "using",
}


def all_tokens(text: str) -> set[str]:
    """标题词集合：英文单词（含连字符/版本号拆片）+ 中文二元字组。"""
    low = (text or "").lower()
    toks: set[str] = set()
    for w in _WORD_RE.findall(low):
        w = w.strip(".-")
        if len(w) < 2 or w in STOP_EN:
            continue
        toks.add(w)
        for part in re.split(r"[-.]", w):
            if len(part) >= 2 and part not in STOP_EN:
                toks.add(part)
    for chunk in _CJK_RE.findall(low):
        if len(chunk) == 1:
            toks.add(chunk)
        else:
            for i in range(len(chunk) - 1):
                toks.add(chunk[i:i + 2])
    return toks


def entity_tokens(text: str) -> set[str]:
    """实体词：首字母大写的英文词、含数字的词（如 GPT-6、Gemini、OpenAI、5.6）。"""
    ents: set[str] = set()
    for m in _ENTITY_RE.finditer(text or ""):
        w = m.group(0).strip(".-")
        if len(w) < 2:
            continue
        if not (w[0].isupper() or any(ch.isdigit() for ch in w)):
            continue
        if w.lower() in STOP_EN:
            continue
        ents.add(w.lower())
        for part in re.split(r"[-.]", w.lower()):
            if len(part) >= 2 and part not in STOP_EN:
                ents.add(part)
    return ents


def is_candidate_pair(title_a: str, title_b: str) -> bool:
    """两条标题是否疑似同一事件（粗筛，召回优先，最终由豆包确认）。"""
    ta, tb = all_tokens(title_a), all_tokens(title_b)
    if not ta or not tb:
        return False
    jac = len(ta & tb) / len(ta | tb)
    if jac >= config.MERGE_JACCARD_THRESHOLD:
        return True
    ea, eb = entity_tokens(title_a), entity_tokens(title_b)
    shared = ea & eb
    if not shared:
        return False
    overlap = len(shared) / min(len(ea), len(eb))
    if len(shared) >= 2 and overlap >= config.MERGE_ENTITY_OVERLAP:
        return True
    if any(any(ch.isdigit() for ch in t) for t in shared) and overlap >= config.MERGE_ENTITY_OVERLAP and jac >= 0.10:
        return True
    return False


def coarse_clusters(items: list[dict]) -> list[list[int]]:
    """并查集聚类 → 只保留 size>=2 的疑似组，切块并限量。"""
    n = len(items)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    # 用 中文标题 + 原文标题 提高中英互译后的召回
    texts = [f"{it['title_zh']} {it['title_original']}" for it in items]
    for i in range(n):
        for j in range(i + 1, n):
            if is_candidate_pair(texts[i], texts[j]):
                union(i, j)

    groups: dict[int, list[int]] = defaultdict(list)
    for i in range(n):
        groups[find(i)].append(i)
    raw_clusters = [g for g in groups.values() if len(g) >= 2]

    chunks: list[list[int]] = []
    for g in raw_clusters:
        g.sort(key=lambda i: (-items[i]["weight"], items[i]["_ts"]))
        for k in range(0, len(g), config.MAX_CLUSTER_SIZE):
            part = g[k:k + config.MAX_CLUSTER_SIZE]
            if len(part) >= 2:
                chunks.append(part)
    # 优先送权重高、规模大的疑似组；控制单次送审总量
    chunks.sort(key=lambda c: (-max(items[i]["weight"] for i in c), -len(c)))
    picked: list[list[int]] = []
    total = 0
    for c in chunks:
        if total + len(c) > config.MAX_JUDGE_ITEMS:
            continue
        picked.append(c)
        total += len(c)
    return picked


# ---------------------------------------------------------------------------
# 各处理步骤
# ---------------------------------------------------------------------------

def _chunks(seq: list, size: int):
    for i in range(0, len(seq), size):
        yield seq[i:i + size]


def heuristic_category(it: dict) -> int:
    """豆包不可用时的兜底分类：按来源分组与关键词粗分。"""
    src = it.get("source", "")
    grp = it.get("source_group", "")
    text = it.get("title_zh") or it.get("title_original") or ""
    if grp == "开源与论文":
        return 2
    if grp == "国内云厂商" or "Azure" in src:
        return 3
    if grp == "海外官方":
        return 1
    if any(k in text for k in ("开源", "论文", "GitHub", "模型权重", "框架", "榜单")):
        return 2
    if any(k in text for k in ("云", "企业", "落地", "部署", "客户", "案例", "Agent", "智能体")):
        return 3
    return 1


def step_translate(items: list[dict], ai_on: bool, logs: list[str]) -> None:
    """为所有条目生成 title_zh；英文标题交豆包翻译，失败时回退原文。"""
    for it in items:
        it["title_zh"] = it["title_original"] if it.get("lang") == "zh" else ""
    todo = [{"i": idx, "t": it["title_original"]}
            for idx, it in enumerate(items) if it.get("lang") != "zh"]
    ok = 0
    if todo and ai_on:
        for batch in _chunks(todo, config.TRANSLATE_BATCH_SIZE):
            try:
                res = doubao.translate_titles(batch)
                for row in batch:
                    zh = res.get(row["i"])
                    if zh:
                        items[row["i"]]["title_zh"] = zh
                        ok += 1
            except Exception as exc:  # noqa: BLE001
                logs.append(f"标题翻译批次失败，回退原文：{exc}")
    for it in items:
        if not it["title_zh"]:
            it["title_zh"] = it["title_original"]
    print(f"[1/5] 标题翻译：英文 {len(todo)} 条，翻译成功 {ok} 条"
          f"{'（未启用 AI / 降级回退原文）' if not ai_on else ''}", flush=True)


def step_classify(items: list[dict], ai_on: bool, logs: list[str]) -> list[dict]:
    """豆包判定三大主题；0/缺省视为过滤。返回保留下来的条目（写入 cat=1/2/3）。"""
    cats: dict[int, int] = {}
    if ai_on:
        todo = [{"i": idx, "t": it["title_zh"] or it["title_original"], "s": it["source"]}
                for idx, it in enumerate(items)]
        for batch in _chunks(todo, config.CLASSIFY_BATCH_SIZE):
            try:
                res = doubao.classify_items(batch)
                cats.update(res)
            except Exception as exc:  # noqa: BLE001
                logs.append(f"主题分类批次失败，该批改用启发式：{exc}")
        for idx, it in enumerate(items):
            if idx not in cats:
                cats[idx] = heuristic_category(it)
    else:
        for idx, it in enumerate(items):
            cats[idx] = heuristic_category(it)

    kept: list[dict] = []
    drop = 0
    for idx, it in enumerate(items):
        it["cat"] = cats.get(idx, 0)
        if it["cat"] in (1, 2, 3):
            kept.append(it)
        else:
            drop += 1
    by_cat = {c: sum(1 for it in kept if it["cat"] == i + 1) for i, c in enumerate(config.CATEGORIES)}
    print(f"[2/5] 主题分类：保留 {len(kept)} 条，过滤 {drop} 条 | {by_cat}", flush=True)
    return kept


def step_merge(items: list[dict], ai_on: bool, logs: list[str]) -> list[list[int]]:
    """同事件合并：粗聚类 → 豆包确认 → 返回事件分组（组内为 items 下标）。"""
    clusters = coarse_clusters(items)
    merges: list[list[int]] = []
    if clusters and ai_on:
        payload = [
            [{"i": i, "t": items[i]["title_zh"][:90], "s": items[i]["source"]} for i in c]
            for c in clusters
        ]
        try:
            raw_merges = doubao.judge_same_event(payload)
            cluster_of = {i: ci for ci, c in enumerate(clusters) for i in c}
            valid = []
            for m in raw_merges:
                if len(set(m)) < 2:
                    continue
                if not all(i in cluster_of for i in m):
                    continue
                if len({cluster_of[i] for i in m}) != 1:
                    continue
                valid.append(m)
            merges = valid
        except Exception as exc:  # noqa: BLE001
            logs.append(f"同事件判定失败，本次不合并：{exc}")
    print(f"[3/5] 同事件合并：疑似组 {len(clusters)} 组（{sum(len(c) for c in clusters)} 条），"
          f"豆包确认合并 {len(merges)} 组", flush=True)

    # 合并为事件分组
    n = len(items)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for m in merges:
        r0 = find(m[0])
        for x in m[1:]:
            rx = find(x)
            if rx != r0:
                parent[rx] = r0
    groups: dict[int, list[int]] = defaultdict(list)
    for i in range(n):
        groups[find(i)].append(i)
    return list(groups.values())


def _ts_of(published_at: str) -> float:
    try:
        return datetime.strptime(published_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except Exception:  # noqa: BLE001
        return 0.0


def build_records(items: list[dict], groups: list[list[int]], date_str: str) -> list[dict]:
    """每个事件组选主条目（weight 高优先，其次发布更早），其余进 also_reported；排序并编 id。"""
    records: list[dict] = []
    for g in groups:
        ordered = sorted(g, key=lambda i: (-items[i]["weight"], items[i]["_ts"], i))
        main = items[ordered[0]]
        others = [items[i] for i in ordered[1:]]
        records.append({
            "_weight": main["weight"],
            "_ts": main["_ts"],
            "title_zh": main["title_zh"],
            "title_original": main["title_original"],
            "url": main["url"],
            "source": main["source"],
            "source_group": main["source_group"],
            "category": config.CATEGORIES[main["cat"] - 1],
            "published_at": main["published_at"],
            "also_reported": [
                {"source": o["source"], "title_zh": o["title_zh"], "url": o["url"]} for o in others
            ],
            **({"published_estimated": True} if main.get("published_estimated") else {}),
            **({"date_only": True} if main.get("date_only") else {}),
        })

    # 按分类分组顺序 → 来源权重高的在前 → 同权重新的在前
    records.sort(key=lambda r: (config.CATEGORIES.index(r["category"]), -r["_weight"], -r["_ts"]))

    prefix = date_str.replace("-", "")
    final: list[dict] = []
    for n, rec in enumerate(records, start=1):
        final.append({
            "id": f"{prefix}-{n:03d}",
            "title_zh": rec["title_zh"],
            "title_original": rec["title_original"],
            "url": rec["url"],
            "source": rec["source"],
            "source_group": rec["source_group"],
            "category": rec["category"],
            "published_at": rec["published_at"],
            "also_reported": rec["also_reported"],
            **({"published_estimated": True} if rec.get("published_estimated") else {}),
            **({"date_only": True} if rec.get("date_only") else {}),
        })
    return final


def update_index(date_str: str, total: int, out_dir: Path | None = None) -> dict:
    index_path = (out_dir or config.DATA_DIR) / "index.json"
    try:
        idx = json.loads(index_path.read_text(encoding="utf-8"))
        if not isinstance(idx, dict):
            idx = {}
    except (OSError, ValueError):
        idx = {}
    dates = set(idx.get("dates") or [])
    dates.add(date_str)
    stats = dict(idx.get("stats") or {})
    stats[date_str] = {"total": total}
    ordered = sorted(dates, reverse=True)
    index = {"dates": ordered, "stats": {d: stats.get(d, {"total": 0}) for d in ordered}}
    index_path.parent.mkdir(parents=True, exist_ok=True)
    index_path.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return index


def main() -> int:
    parser = argparse.ArgumentParser(description="合并并生成每日 AI 资讯数据")
    parser.add_argument("--date", default="", help="归档日期 YYYY-MM-DD（默认北京时间当天）")
    parser.add_argument("--input", default="", help="原始条目文件（默认 .build/raw-<date>.json）")
    parser.add_argument("--no-ai", action="store_true", help="不调用豆包（降级自测）")
    parser.add_argument("--out-dir", default="", help="输出目录（默认 data/，测试时可指向临时目录）")
    args = parser.parse_args()

    date_str = args.date or config.today_str()
    in_path = Path(args.input) if args.input else (config.BUILD_DIR / f"raw-{date_str}.json")
    if not in_path.exists():
        print(f"找不到原始条目文件 {in_path}，请先运行 scripts/fetch_news.py", file=sys.stderr)
        return 1

    raw = json.loads(in_path.read_text(encoding="utf-8"))
    items: list[dict] = raw.get("items") or []
    logs: list[str] = []
    ai_on = (not args.no_ai) and doubao.is_configured()
    if not args.no_ai and not ai_on:
        logs.append("未配置 ARK_API_KEY / ARK_MODEL，本次以降级模式运行（不翻译、不调用豆包）")
    print(f"== 构建 {date_str} | 原始条目 {len(items)} 条 | 豆包 {'开启' if ai_on else '关闭（降级）'} ==", flush=True)

    for it in items:
        it.setdefault("weight", 1.0)
        it["weight"] = float(it["weight"])
        it["_ts"] = _ts_of(it.get("published_at", ""))

    # 1) 翻译
    step_translate(items, ai_on, logs)
    # 2) 分类 + 过滤
    kept = step_classify(items, ai_on, logs)
    for it in kept:
        it["_ts"] = _ts_of(it.get("published_at", ""))
    # 3) 同事件合并
    groups = step_merge(kept, ai_on, logs) if kept else []
    records = build_records(kept, groups, date_str)

    # 4) 每日总结
    points: list[str] = []
    if ai_on and records:
        try:
            points = doubao.summarize([{"t": r["title_zh"], "s": r["source"]} for r in records])
        except Exception as exc:  # noqa: BLE001
            logs.append(f"每日总结生成失败，summary 留空并降级展示：{exc}")
            points = []
    merged_count = sum(1 for r in records if r["also_reported"])
    print(f"[4/5] 每日总结：{len(points)} 条要点，共 {sum(len(p) for p in points)} 字"
          f"{'（降级为空）' if not points else ''} | 合并事件 {merged_count} 个", flush=True)

    by_category = {c: sum(1 for r in records if r["category"] == c) for c in config.CATEGORIES}
    day = {
        "date": date_str,
        "generated_at": config.beijing_now().isoformat(timespec="seconds"),
        "summary": {"points": points},
        "stats": {"total": len(records), "by_category": by_category},
        "items": records,
    }
    out_dir = Path(args.out_dir) if args.out_dir else config.DATA_DIR
    out_path = out_dir / f"{date_str}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(day, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    index = update_index(date_str, len(records), out_dir)
    size_kb = out_path.stat().st_size / 1024
    print(f"[5/5] 写出 {out_path}（{size_kb:.1f} KB，{len(records)} 条）与 data/index.json（{len(index['dates'])} 天）", flush=True)
    for msg in logs:
        print(f"[WARN] {msg}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())