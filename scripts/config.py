# -*- coding: utf-8 -*-
"""公共配置与常量：路径、分类、时间窗口、同事件阈值、豆包接口参数。"""
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
BUILD_DIR = ROOT / ".build"
SOURCES_FILE = ROOT / "sources.yaml"
ENV_FILE = ROOT / ".env"

# 北京时间固定 UTC+8（无夏令时）
BEIJING = timezone(timedelta(hours=8))

# 三大主题（顺序即页面分组与列表展示顺序）
CATEGORIES = ["大模型与产品发布", "开源工具与 Agent", "AI+云计算/企业落地"]

# ---------------- 抓取 ----------------
DEFAULT_WINDOW_HOURS = 24            # 抓取最近 24 小时
FETCH_TIMEOUT = (10, 25)             # (连接, 读取) 超时秒数
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# 单个来源单日最多保留条数（避免榜单、论文类来源刷屏；不影响其他来源）
PER_SOURCE_LIMIT = {
    "GitHub Trending": 10,
    "Hugging Face Daily Papers": 6,
    "arXiv（cs.AI / cs.CL / cs.LG）": 6,
}

# ---------------- 同事件粗聚类 ----------------
MERGE_JACCARD_THRESHOLD = 0.30       # 标题词集合 Jaccard 系数达到阈值进入疑似组
MERGE_ENTITY_OVERLAP = 0.60          # 实体词（英文词/数字）重合率达到阈值也进入疑似组
MAX_CLUSTER_SIZE = 6                 # 单个疑似组最多条目数
MAX_JUDGE_ITEMS = 90                 # 单次送豆包判定的最大条目数

# ---------------- 豆包（火山方舟 OpenAI 兼容接口） ----------------
DEFAULT_ARK_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
ARK_TEMPERATURE = 0.3
ARK_TIMEOUT = 60                     # 单次调用超时（秒）
ARK_RETRIES = 1                      # 失败后重试次数
TRANSLATE_BATCH_SIZE = 20            # 标题翻译每批条数
CLASSIFY_BATCH_SIZE = 25             # 分类每批条数
SUMMARY_POINTS_RANGE = (3, 5)


def load_dotenv() -> None:
    """读取仓库根目录 .env（若存在）写入环境变量；已存在的环境变量优先。"""
    if not ENV_FILE.exists():
        return
    try:
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value
    except OSError:
        pass


def beijing_now() -> datetime:
    return datetime.now(BEIJING)


def today_str() -> str:
    """北京时间当天，YYYY-MM-DD。"""
    return beijing_now().strftime("%Y-%m-%d")
