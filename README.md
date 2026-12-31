# AI 资讯每日看板

每天北京时间 **08:13** 自动聚合国内外可信 AI 信息源（08:43、09:13 为兜底槽位），用豆包（火山方舟）做标题中译、主题分类、同事件合并与每日速览，生成一份纯静态的「AI 资讯每日看板」，通过 GitHub Pages 免费托管。

- 在线看板：<https://cy-wq-cpu.github.io/ai-daily-dashboard/>
- 技术栈：Python 3.12（requests + feedparser + beautifulsoup4 + PyYAML）+ 原生 HTML/CSS/JS 单页（无框架、无构建）+ GitHub Actions + GitHub Pages
- 数据：全部以 JSON 存在仓库 `data/` 目录，一天一个文件，不依赖数据库与后端

## 页面能做什么

- **今日速览**：豆包根据当日去重后的中文标题生成 3–5 条要点（约 200 字）；生成失败时自动降级显示「今日总结暂不可用」
- **三大主题分组**：大模型与产品发布 / 开源工具与 Agent / AI+云计算·企业落地；与 AI 无关或不属于三大主题的内容直接过滤不展示
- **同事件合并**：多家媒体报道同一事件时合并为一条，主条目下方可展开「N 家报道」查看其他来源
- **标题中译**：英文标题由豆包翻译为中文，下面保留英文原标题
- **筛选与搜索**：关键词搜索（中英文均可，默认跨全部日期）、分类标签、来源下拉、日期选择、隐藏已读
- **条目操作**：星标收藏、标已读 / 取消已读（存浏览器 `localStorage`：`ainews.read`、`ainews.fav`，换设备不同步）
- **归档 & 收藏页**：按日期回看历史日报；集中查看收藏条目
- **移动端**：手机浏览器基本可用

## 目录结构

```
ai-daily-dashboard/
├─ .github/workflows/daily.yml   # 定时抓取 → 构建 → 提交 data/ → 发布 Pages
├─ scripts/
│  ├─ config.py                  # 路径、分类、时间窗口、阈值、豆包参数
│  ├─ fetch_news.py              # 抓取 23 个启用源 → .build/raw-<date>.json（清洗、24h 窗口、URL 去重）
│  ├─ doubao.py                  # 火山方舟 OpenAI 兼容接口：翻译 / 分类 / 同事件判定 / 总结
│  └─ build_data.py              # 翻译 → 分类过滤 → 粗聚类+豆包确认合并 → 选主条目 → 总结 → 写 data/
├─ sources.yaml                  # 信息源清单（增删来源只改这里）
├─ web/                          # 前端单页：index.html / style.css / app.js
├─ data/                         # 每日数据：YYYY-MM-DD.json 与 index.json（由 Actions 自动提交）
├─ requirements.txt
└─ README.md
```

## 工作流程

```
定时 08:13 主跑（UTC 00:13；08:43 / 09:13 兜底槽位，当天 data/<date>.json 已存在则幂等跳过）
  └─ fetch_news.py    抓取各源最近 24h 条目 → 清洗（去广告/招聘/活动、去追踪参数、URL 去重）
       └─ build_data.py  ① 英文标题交豆包翻译
                         ② 豆包分入三大主题，0 = 不属于则不展示（仅按标题判断）
                         ③ 标题相似度粗聚类 → 豆包逐组判定是否同一事件（宁缺毋滥）
                            主条目按来源权重高→发布更早挑选，其余进 also_reported
                         ④ 豆包基于中文标题+来源生成每日总结 3–5 条（温度 0.3，超时 60s 重试 1 次）
                         ⑤ 写 data/<date>.json（校验 <300KB）与 data/index.json
       └─ Actions 提交 data/ → 组装 site/（web/ + data/）→ 发布 GitHub Pages
```

**降级策略**（任何一步豆包调用失败或未配置 Key 都不会让流程中断）：

| 环节 | 失败时行为 |
| --- | --- |
| 标题翻译 | 中文标题回退英文原文 |
| 主题分类 | 该批改用启发式规则（按来源分组 + 关键词） |
| 同事件合并 | 本次不合并 |
| 每日总结 | `summary.points` 为空，页面显示「今日总结暂不可用」 |

## 本地运行

要求 Python 3.11+（推荐 3.12）。

```bash
pip install -r requirements.txt

# 可选：在仓库根目录建 .env（不要提交），供本地调用豆包
# ARK_API_KEY=你的方舟 API Key
# ARK_MODEL=doubao-seed-1-6-250615   # 或控制台里的推理接入点 ID（ep-xxxxxxxx）
# ARK_BASE_URL=https://ark.cn-beijing.volces.com/api/v3   # 可选；Agent Plan / Coding Plan 专属 Key 填 https://ark.cn-beijing.volces.com/api/plan/v3

python scripts/fetch_news.py                      # 抓取北京时间当天最近 24h → .build/raw-YYYY-MM-DD.json
python scripts/build_data.py                      # 生成 data/YYYY-MM-DD.json 与 data/index.json
python scripts/fetch_news.py --date 2026-12-29    # 指定归档日期（窗口终点仍为当前时间）
python scripts/build_data.py --no-ai              # 不调用豆包：不翻译 / 启发式分类 / 不合并不总结（自测用）

# 本地预览（两种打开方式均可）
python -m http.server 8765 --directory .
# 浏览器打开 http://127.0.0.1:8765/web/   （app.js 会自动识别 /web/ 路径使用 ../data/）
```

> 网络说明：国内直连部分海外官方源（Anthropic、DeepMind、Hugging Face、Mistral）可能超时，本地可自备代理；GitHub Actions 的 ubuntu runner 在海外可直连。

## GitHub 部署配置（一次性）

仓库 **Settings** 中完成以下设置（仓库需为 public，Pages 才免费）：

1. **Secrets and variables → Actions → Secrets**：新增 `ARK_API_KEY`（火山方舟 API Key）
2. **Secrets and variables → Actions → Variables**：
   - `ARK_MODEL`：模型名或推理接入点 ID（必填，否则脚本按未配置 Key 降级运行）
   - `ARK_BASE_URL`：可选，默认 `https://ark.cn-beijing.volces.com/api/v3`。**如果 Key 是火山方舟 Coding / Agent Plan 的专属 API Key（`ark-` 开头）且模型是 `deepseek-v4.1-flash-economy` 这类套餐模型，普通 `/api/v3` 会返回 401，必须填 `https://ark.cn-beijing.volces.com/api/plan/v3`**
3. **Pages → Build and deployment → Source**：选 `GitHub Actions`（工作流里的 `configure-pages` 也会尝试自动开启）
4. **Actions** 页手动点一次 `Run workflow`（`workflow_dispatch`）验证；之后每天北京时间 08:13 自动运行（08:43 / 09:13 兜底槽位）
5. 首次运行成功后访问 `https://<用户名>.github.io/ai-daily-dashboard/`

> 定时可靠性：GitHub Actions 的 `schedule` 是"尽力而为"的调度（高负载时会延迟甚至漏跑），所以配置了 3 个错峰槽位（北京 08:13 / 08:43 / 09:13）。定时触发时，工作流开头会检查 `data/<北京今天>.json` 是否已有有效条目，已有则直接跳过抓取、豆包调用、提交与部署；若三个槽位都漏跑，到 Actions 手动 `Run workflow` 即可补跑（手动触发总是强制执行，不跳过）。

工作流 `daily.yml` 的权限：`contents: write`（提交 `data/`）、`pages: write`、`id-token: write`（发布 Pages）。若仓库启用了分支保护导致 bot 无法 push，需要允许 GitHub Actions 推送或关闭保护。

> 补跑历史：Actions 的 `workflow_dispatch` 可填 `date` 参数，但抓取窗口永远是「当前时间往前 24h」，补跑过去某天没有意义；本项目按需求**不回填历史**，从首次成功运行起按日归档。

## 信息源（sources.yaml）

当前启用 **23** 个源；另有 4 个停用源保留在清单中作记录。增删来源只改 `sources.yaml`，不改代码。

| 分组 | 启用来源 |
| --- | --- |
| 海外官方（8） | OpenAI News、Anthropic News（网页解析）、Google DeepMind Blog、Google AI（The Keyword）、Microsoft Azure Blog、NVIDIA Blog（AI）、Hugging Face Blog、Mistral AI News |
| 海外科技媒体（5） | TechCrunch AI、The Verge AI、Wired AI、MIT Technology Review（AI）、Ars Technica AI |
| 开源与论文（3） | GitHub Trending（网页解析）、Hugging Face Daily Papers（接口）、arXiv cs.AI/cs.CL/cs.LG（接口） |
| 中文科技媒体（5） | 爱范儿（ifanr）、量子位、36氪、InfoQ 中文、新智元 |
| 国内云厂商（2） | 阿里云开发者社区（AI，网页解析）、腾讯云开发者社区（网页解析） |

**与原清单的 4 处替换**（原地址实测失效，清单中已置 `enabled: false` 留档）：

| 原来源 | 实测问题 | 替换为 |
| --- | --- | --- |
| VentureBeat AI | 分类 feed 已停更（最新条目停留在 2026-08） | Wired AI（RSS） |
| 机器之心 | 官网变为「数据服务」占位页，RSS 返回 HTML | 爱范儿（RSS） |
| 雷峰网 AI | 本机可抓，但 GitHub Actions 海外 runner 访问返回 403（IP 限制），日报里会天天缺这个源 | 爱范儿（RSS，Actions 实测可达） |
| 火山引擎开发者社区 | 纯前端渲染，无 RSS 也无公开列表接口 | 腾讯云开发者社区（网页解析） |

**字段说明**（`sources.yaml`）：

| 字段 | 说明 |
| --- | --- |
| `name` | 来源名称（看板徽标与来源筛选项） |
| `group` | 海外官方 / 海外科技媒体 / 开源与论文 / 中文科技媒体 / 国内云厂商 |
| `type` | `rss`（RSS/Atom）、`api`（JSON/Atom 接口）、`web`（网页解析） |
| `url` | 订阅地址 / 接口 / 页面地址 |
| `lang` | `en`（标题交豆包翻译）或 `zh` |
| `enabled` | `false` 跳过抓取 |
| `weight` | 权重（默认 1.0）：决定同事件主条目与列表排序 |

**加源注意**：`api` / `web` 类型的解析器按 URL 域名自动匹配，目前内置支持：

| 类型 | 匹配域名 | 解析方式 |
| --- | --- | --- |
| `web` | `anthropic.com` | 解析 `<article>` 内 `<time>` + 标题链接 |
| `web` | `github.com/trending` | 解析 Trending 仓库列表（owner/repo + 描述） |
| `web` | `developer.aliyun.com` | 解析阿里云开发者社区文章卡片 |
| `web` | `cloud.tencent.com` | 解析腾讯云开发者社区文章卡片（必须用 `Accept: */*`，带自定义 Accept 会返回人机校验页） |
| `api` | `huggingface.co/api/daily_papers` | JSON 列表，取论文 id 与 upvotes |
| `api` | `export.arxiv.org/api/query` | Atom XML |

其它新站若为 `rss` 直接可用；新的 `web` / `api` 站点需要在 `scripts/fetch_news.py` 的 `WEB_PARSERS` / `API_PARSERS` 中加一个解析函数。

补充规则：

- **时间窗口**：抓取时刻往前 24 小时；来源未提供发布时间的条目按抓取时间近似，并标记 `published_estimated: true`（页面显示「约 HH:MM」并悬停提示）
- **日期型来源**：Anthropic / 阿里云 / 腾讯云只给日期，按北京时间当天比较窗口，标记 `date_only: true`
- **综合源初筛**：36氪、InfoQ、爱范儿、阿里云、腾讯云、GitHub Trending 这类综合/泛技术源会先用 AI 关键词初筛（仅看标题），官方 AI 源与 arXiv / HF 不过滤
- **条数上限**：GitHub Trending 10、HF Daily Papers 6、arXiv 6（`config.PER_SOURCE_LIMIT`），避免刷屏
- **URL 去重**：同一规范化 URL（去 `utm_*`、`spm`、`f`、`from` 等追踪参数）只保留一条

## 数据格式

`data/YYYY-MM-DD.json`（单日，约 45–80KB，远小于 300KB 上限）：

```json
{
  "date": "2026-12-29",
  "generated_at": "2026-12-29T07:32:10+08:00",
  "summary": { "points": ["要点 1", "要点 2", "要点 3"] },
  "stats": { "total": 74, "by_category": { "大模型与产品发布": 55, "开源工具与 Agent": 8, "AI+云计算/企业落地": 11 } },
  "items": [
    {
      "id": "20261229-001",
      "title_zh": "中文标题（中文源即原标题）",
      "title_original": "Original English Title",
      "url": "https://...",
      "source": "TechCrunch AI",
      "source_group": "海外科技媒体",
      "category": "大模型与产品发布",
      "published_at": "2026-12-28T16:00:00Z",
      "also_reported": [
        { "source": "The Verge AI", "title_zh": "另一家的中文标题", "url": "https://..." }
      ]
    }
  ]
}
```

- `id`：`YYYYMMDD-序号`，每日从 001 重新编号（**重新生成同一天数据时 id 可能变化**，旧收藏若找不到会提示重新收藏）
- `published_estimated`：仅在来源未给发布时间时出现（true 表示按抓取时间近似）
- `date_only`：仅在来源只给日期时出现
- `also_reported`：同一事件的其他来源报道；无合并时为空数组。页面计数 = 1 + also_reported 数

`data/index.json`：

```json
{ "dates": ["2026-12-29", "..."], "stats": { "2026-12-29": { "total": 74 } } }
```

## 常见问题

**Q：Actions 日志显示「豆包 关闭（降级）」？**
A：没有读到 `ARK_API_KEY` 或 `ARK_MODEL`。检查 Secrets 名称拼写、Variable `ARK_MODEL` 是否为空（模型名如 `doubao-seed-1-6-250615`，或控制台推理接入点 ID 如 `ep-2026...`）。

**Q：某天数据条数很少或为空？**
A：抓取窗口是固定 24 小时。周末/节假日海外官方源更新少属正常；中文源一般每天都有。arXiv 批次是 UTC 凌晨发布，北京时间早 7:30 运行正好能覆盖上一批；手动在下午触发可能窗口内 0 条。

**Q：改了 `sources.yaml` 后多久生效？**
A：下一次工作流运行即生效；本地可运行 `python scripts/fetch_news.py --only 来源名子串` 单独验证。

**Q：页面上的收藏/已读同步吗？**
A：不同步。存在浏览器 `localStorage`（`ainews.fav`、`ainews.read` 为 id 数组），换设备/清缓存会丢失。

## 版权说明

看板仅聚合**标题、来源与原文链接**，不抓取正文；点击标题跳转至原媒体站点阅读。