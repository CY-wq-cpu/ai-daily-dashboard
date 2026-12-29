/* ==========================================================================
   AI 资讯每日看板 · 前端逻辑
   原生 JS，无框架、无构建；数据来自同源静态 JSON（data/index.json 与 data/YYYY-MM-DD.json）
   localStorage：ainews.read（已读 id 数组）、ainews.fav（收藏 id 数组）
   ========================================================================== */
(() => {
  'use strict';

  // 部署形态（站点根目录下 web/ 与 data/ 平级 → 'data/'）；本地从仓库根目录起 http.server 打开 /web/ → '../data/'
  const DATA_BASE = /\/web(\/|$)/.test(location.pathname) ? '../data/' : 'data/';
  const CATEGORIES = ['大模型与产品发布', '开源工具与 Agent', 'AI+云计算/企业落地'];
  const READ_KEY = 'ainews.read';
  const FAV_KEY = 'ainews.fav';
  const TZ = 'Asia/Shanghai';

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  // ---------- 转义与格式化 ----------

  function esc(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, (ch) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[ch]));
  }

  function safeUrl(url) {
    return /^https?:\/\//i.test(url || '') ? url : '#';
  }

  function partsOf(date, opts) {
    const parts = new Intl.DateTimeFormat('zh-CN', Object.assign({ timeZone: TZ }, opts)).formatToParts(date);
    const out = {};
    parts.forEach((p) => { out[p.type] = p.value; });
    return out;
  }

  const TIME_OPTS = { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' };
  const FULL_OPTS = { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' };

  function fmtTime(iso, item) {
    const d = new Date(iso);
    if (isNaN(d.getTime())) return '';
    const p = partsOf(d, TIME_OPTS);
    const md = `${p.month}-${p.day}`;
    if (item && item.date_only) return md;
    return `${md} ${p.hour}:${p.minute}`;
  }

  function fmtFull(iso) {
    const d = new Date(iso);
    if (isNaN(d.getTime())) return '';
    const p = partsOf(d, FULL_OPTS);
    return `${p.year}-${p.month}-${p.day} ${p.hour}:${p.minute}`;
  }

  function weekdayCN(dateStr) {
    const d = new Date(`${dateStr}T12:00:00+08:00`);
    if (isNaN(d.getTime())) return '';
    return new Intl.DateTimeFormat('zh-CN', { timeZone: TZ, weekday: 'short' }).format(d);
  }

  function todayCN() {
    const p = partsOf(new Date(), { year: 'numeric', month: '2-digit', day: '2-digit' });
    const s = `${p.year}-${p.month}-${p.day}`;
    return `${s} ${weekdayCN(s)}`;
  }

  // ---------- 本地存储（收藏 / 已读） ----------

  function loadSet(key) {
    try {
      const arr = JSON.parse(localStorage.getItem(key) || '[]');
      return new Set(Array.isArray(arr) ? arr.filter((x) => typeof x === 'string') : []);
    } catch (e) {
      return new Set();
    }
  }

  function saveSet(key, set) {
    try {
      localStorage.setItem(key, JSON.stringify(Array.from(set)));
    } catch (e) { /* 隐私模式下可能不可写：忽略，本次会话内仍生效 */ }
  }

  const readSet = loadSet(READ_KEY);
  const favSet = loadSet(FAV_KEY);

  // ---------- 状态 ----------

  const state = {
    route: 'today',       // today | archive | fav
    date: null,           // YYYY-MM-DD | 'all'
    dateTouched: false,   // 用户是否手动选定过日期（选定后搜索只在其范围内）
    category: 'all',
    source: 'all',
    query: '',
    hideRead: false,
  };

  let index = { dates: [], stats: {} };
  const dayCache = new Map();   // date -> day 对象 | null（加载失败）
  let allLoaded = false;
  let loadAllPromise = null;
  let dailySeq = 0;
  let favSeq = 0;

  // ---------- 数据加载 ----------

  async function fetchJSON(url) {
    const res = await fetch(url, { cache: 'no-store' });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
  }

  function loadIndex() {
    return fetchJSON(`${DATA_BASE}index.json`).then((data) => {
      if (!data || !Array.isArray(data.dates)) throw new Error('index.json 格式异常');
      data.dates = data.dates.filter((d) => /^\d{4}-\d{2}-\d{2}$/.test(d)).sort().reverse();
      index = data;
      return data;
    });
  }

  function loadDay(date) {
    if (dayCache.has(date)) return Promise.resolve(dayCache.get(date));
    return fetchJSON(`${DATA_BASE}${date}.json`)
      .then((d) => { dayCache.set(date, d); return d; })
      .catch(() => { dayCache.set(date, null); return null; });
  }

  // 加载全部历史日期（全局搜索、收藏页、来源筛选需要）
  function loadAllDays() {
    if (allLoaded) return Promise.resolve();
    if (loadAllPromise) return loadAllPromise;
    const queue = index.dates.filter((d) => !dayCache.has(d));
    loadAllPromise = (async () => {
      const worker = async () => {
        while (queue.length) {
          const d = queue.shift();
          await loadDay(d);
        }
      };
      await Promise.all(Array.from({ length: Math.min(4, queue.length || 1) }, worker));
      allLoaded = true;
    })().finally(() => { loadAllPromise = null; });
    return loadAllPromise;
  }

  // 当前日期范围内的全部条目：[{ item, date }]
  function getPool(date) {
    if (date === 'all') {
      const out = [];
      index.dates.forEach((d) => {
        const day = dayCache.get(d);
        if (day && Array.isArray(day.items)) day.items.forEach((item) => out.push({ item, date: d }));
      });
      return out;
    }
    const day = dayCache.get(date);
    if (!day || !Array.isArray(day.items)) return [];
    return day.items.map((item) => ({ item, date }));
  }

  // ---------- 筛选与渲染 ----------

  function matchesFilters(item) {
    if (state.category !== 'all' && item.category !== state.category) return false;
    if (state.source !== 'all' && item.source !== state.source) return false;
    if (state.hideRead && readSet.has(item.id)) return false;
    if (state.query) {
      const terms = state.query.toLowerCase().split(/\s+/).filter(Boolean);
      if (terms.length) {
        const parts = [item.title_zh, item.title_original, item.source];
        (item.also_reported || []).forEach((a) => parts.push(a.title_zh, a.title_original, a.source));
        const hay = parts.filter(Boolean).join('\n').toLowerCase();
        if (!terms.every((t) => hay.includes(t))) return false;
      }
    }
    return true;
  }

  function stateBox(title, desc, withClear) {
    return '<div class="state-box">' +
      `<p class="state-title">${esc(title)}</p>` +
      (desc ? `<p class="state-desc">${esc(desc)}</p>` : '') +
      (withClear ? '<button type="button" class="btn-link" data-action="clear-filters">清除筛选条件</button>' : '') +
      '</div>';
  }

  function itemHTML(item, opts = {}) {
    const isRead = readSet.has(item.id);
    const isFav = favSet.has(item.id);
    const others = Array.isArray(item.also_reported) ? item.also_reported : [];
    const count = 1 + others.length;
    const origDiff = item.title_original && item.title_original !== item.title_zh;
    const timeText = `${item.published_estimated ? '约 ' : ''}${fmtTime(item.published_at, item)}`;
    const timeTitle = item.published_estimated ? ' title="来源未提供发布时间，按抓取时间近似"' : '';

    const alsoList = count > 1 ? `
      <div class="also-list" hidden>
        <div class="also-label">其他来源报道</div>
        <ul>${others.map((a) => `
          <li><span class="also-source">${esc(a.source)}</span><a href="${esc(safeUrl(a.url))}" target="_blank" rel="noopener noreferrer" data-action="open">${esc(a.title_zh || a.title_original || a.url)}</a></li>`).join('')}
        </ul>
      </div>` : '';

    return `
    <article class="item${isRead ? ' is-read' : ''}" data-id="${esc(item.id)}">
      <div class="item-body">
        <h4 class="item-title"><a href="${esc(safeUrl(item.url))}" target="_blank" rel="noopener noreferrer" data-action="open">${esc(item.title_zh)}</a></h4>
        ${origDiff ? `<p class="item-original" lang="en">${esc(item.title_original)}</p>` : ''}
        <div class="item-meta">
          <span class="badge">${esc(item.source)}</span>
          <time class="item-time" datetime="${esc(item.published_at || '')}"${timeTitle}>${esc(timeText)}</time>
          ${opts.showDate && opts.dateLabel ? `<span class="item-date-tag">${esc(opts.dateLabel)}</span>` : ''}
          ${count > 1 ? `<button type="button" class="also-btn" data-action="toggle-also" aria-expanded="false">${count} 家报道 <span class="caret" aria-hidden="true">▾</span></button>` : ''}
        </div>
        ${alsoList}
      </div>
      <div class="item-actions">
        <button type="button" class="icon-btn fav-btn${isFav ? ' is-active' : ''}" data-action="fav" aria-pressed="${isFav}" aria-label="${isFav ? '取消收藏' : '收藏'}" title="${isFav ? '取消收藏' : '收藏'}">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3.6l2.6 5.3 5.8.8-4.2 4.1 1 5.8L12 16.9l-5.2 2.7 1-5.8-4.2-4.1 5.8-.8L12 3.6z"/></svg>
        </button>
        <button type="button" class="read-btn${isRead ? ' is-read' : ''}" data-action="read" aria-pressed="${isRead}" title="${isRead ? '点击标为未读' : '点击标为已读'}">${isRead ? '已读 ✓' : '标已读'}</button>
      </div>
    </article>`;
  }

  function renderCategoryGroups(entries) {
    let html = '';
    CATEGORIES.forEach((cat) => {
      const list = entries.filter((e) => e.item.category === cat);
      if (!list.length) return;
      html += `<section class="cat-section" aria-label="${esc(cat)}">` +
        `<h3 class="cat-heading"><span>${esc(cat)}</span><span class="cat-count">${list.length} 条</span></h3>` +
        list.map((e) => itemHTML(e.item)).join('') +
        '</section>';
    });
    // 兜底：出现未知分类时也展示，避免条目丢失
    const rest = entries.filter((e) => !CATEGORIES.includes(e.item.category));
    if (rest.length) {
      html += '<section class="cat-section"><h3 class="cat-heading"><span>其他</span><span class="cat-count">' +
        `${rest.length} 条</span></h3>${rest.map((e) => itemHTML(e.item)).join('')}</section>`;
    }
    return html;
  }

  function renderSummary(date) {
    const card = $('#summaryCard');
    if (!date || date === 'all') { card.hidden = true; return; }
    card.hidden = false;
    $('#summaryDate').textContent = `${date} ${weekdayCN(date)}`;
    const day = dayCache.get(date);
    const points = (day && day.summary && Array.isArray(day.summary.points))
      ? day.summary.points.filter((p) => typeof p === 'string' && p.trim()) : [];
    const ol = $('#summaryPoints');
    const empty = $('#summaryEmpty');
    ol.innerHTML = points.map((p) => `<li>${esc(p)}</li>`).join('');
    ol.hidden = points.length === 0;
    empty.hidden = points.length > 0;

    const meta = [];
    if (day) {
      if (day.generated_at) meta.push(`生成于 ${fmtFull(day.generated_at)}`);
      const total = (day.stats && typeof day.stats.total === 'number') ? day.stats.total : (day.items || []).length;
      meta.push(`今日共 ${total} 条`);
    } else {
      meta.push('当日数据加载失败或尚未生成');
    }
    $('#summaryMeta').textContent = meta.join(' · ');
  }

  function renderFilterUI(pool) {
    // 分类标签 + 计数
    const counts = { all: pool.length };
    CATEGORIES.forEach((c) => { counts[c] = 0; });
    pool.forEach((e) => { if (counts[e.item.category] !== undefined) counts[e.item.category] += 1; });
    const tabs = [{ key: 'all', label: '全部' }].concat(CATEGORIES.map((c) => ({ key: c, label: c })));
    $('#categoryTabs').innerHTML = tabs.map((t) => {
      const active = state.category === t.key;
      return `<button type="button" role="tab" class="cat-tab${active ? ' is-active' : ''}" aria-selected="${active}" data-cat="${esc(t.key)}">${esc(t.label)} <span class="cnt">${counts[t.key] || 0}</span></button>`;
    }).join('');

    // 来源下拉（取自当前日期范围）
    const sources = [];
    pool.forEach((e) => { if (!sources.includes(e.item.source)) sources.push(e.item.source); });
    if (state.source !== 'all' && !sources.includes(state.source)) sources.push(state.source);
    sources.sort((a, b) => a.localeCompare(b, 'zh-CN'));
    const sourceSel = $('#sourceSelect');
    sourceSel.innerHTML = '<option value="all">全部来源</option>' +
      sources.map((s) => `<option value="${esc(s)}">${esc(s)}</option>`).join('');
    sourceSel.value = state.source;

    // 日期下拉
    const dateSel = $('#dateSelect');
    dateSel.innerHTML = '<option value="all">全部日期</option>' +
      index.dates.map((d) => `<option value="${esc(d)}">${esc(d)}</option>`).join('');
    dateSel.value = (state.date && state.date !== 'all') ? state.date : 'all';

    $('#hideRead').checked = state.hideRead;
  }

  function renderResultInfo(date, total, shown) {
    const active = Boolean(state.query) || state.category !== 'all' || state.source !== 'all' || state.hideRead;
    let text;
    if (date === 'all') {
      text = active
        ? `全部历史：筛选后 ${shown} 条（共 ${index.dates.length} 天）`
        : `全部历史 · 共 ${shown} 条（${index.dates.length} 天）`;
    } else if (active) {
      text = `筛选后 ${shown} 条（当日共 ${total} 条）`;
    } else {
      text = `共 ${total} 条`;
    }
    if (state.query && date !== 'all' && state.dateTouched) {
      text += ' · 当前仅在所选日期内搜索，日期切换为“全部日期”可检索历史';
    }
    $('#resultInfo').textContent = text;
  }

  function renderEntries(date, entries, poolSize) {
    const listEl = $('#newsList');
    if (!entries.length) {
      if (poolSize === 0) {
        if (date === 'all') {
          listEl.innerHTML = stateBox('暂无历史数据', '还没有可以检索的日报。');
        } else if (dayCache.get(date) == null) {
          listEl.innerHTML = stateBox('数据加载失败', `未能读取 ${date} 的数据文件，请稍后刷新重试。`);
        } else {
          listEl.innerHTML = stateBox('该日期暂无资讯', '当日没有符合三大主题的条目。');
        }
      } else {
        listEl.innerHTML = stateBox('没有符合条件的条目', '试试更换关键词，或清除搜索与筛选条件。', true);
      }
      return;
    }

    if (date === 'all') {
      const byDate = new Map();
      entries.forEach((e) => {
        if (!byDate.has(e.date)) byDate.set(e.date, []);
        byDate.get(e.date).push(e);
      });
      const html = Array.from(byDate.keys()).sort().reverse().map((d) => {
        const list = byDate.get(d);
        return '<section class="date-block">' +
          `<h2 class="date-heading">${esc(d)} <span class="wd">${esc(weekdayCN(d))}</span><span class="date-count">${list.length} 条</span></h2>` +
          renderCategoryGroups(list) + '</section>';
      }).join('');
      listEl.innerHTML = html;
    } else {
      listEl.innerHTML = renderCategoryGroups(entries);
    }
  }

  async function renderDaily() {
    const seq = ++dailySeq;
    const listEl = $('#newsList');

    if (!index.dates.length) {
      $('#summaryCard').hidden = true;
      $('#resultInfo').textContent = '';
      listEl.innerHTML = stateBox('暂无数据', '还没有生成任何日报。请等待 GitHub Actions 首次运行完成，或按 README 手动触发。');
      return;
    }

    let date = state.date;
    if (!date || (date !== 'all' && !index.dates.includes(date))) {
      date = index.dates[0];
      state.date = date;
    }

    if (date === 'all') {
      if (!allLoaded) {
        listEl.innerHTML = stateBox('正在加载全部历史数据…', '首次检索需要读取各日数据文件。');
        await loadAllDays();
        if (seq !== dailySeq) return;
      }
    } else {
      await loadDay(date);
      if (seq !== dailySeq) return;
    }

    renderSummary(date);
    const pool = getPool(date);
    renderFilterUI(pool);
    const filtered = pool.filter((e) => matchesFilters(e.item));
    renderResultInfo(date, pool.length, filtered.length);
    renderEntries(date, filtered, pool.length);
  }

  function renderArchive() {
    const ol = $('#archiveList');
    const empty = $('#archiveEmpty');
    if (!index.dates.length) {
      ol.innerHTML = '';
      empty.hidden = false;
      return;
    }
    empty.hidden = true;
    ol.innerHTML = index.dates.map((d, i) => {
      const total = (index.stats && index.stats[d] && index.stats[d].total) || 0;
      return '<li class="archive-row"><a href="#/date/' + esc(d) + '">' +
        `<span class="archive-date">${esc(d)}</span>` +
        `<span class="archive-wd">${esc(weekdayCN(d))}</span>` +
        (i === 0 ? '<span class="archive-latest">最新</span>' : '') +
        `<span class="archive-total">${total} 条</span>` +
        '<span class="archive-arrow" aria-hidden="true">→</span></a></li>';
    }).join('');
  }

  async function renderFav() {
    const seq = ++favSeq;
    const listEl = $('#favList');
    if (favSet.size === 0) {
      listEl.innerHTML = stateBox('还没有收藏', '在列表里点击条目右侧的星标，即可把感兴趣的内容收藏到这里。');
      return;
    }
    if (index.dates.length && !allLoaded) {
      listEl.innerHTML = stateBox('正在加载收藏内容…', '');
      await loadAllDays();
      if (seq !== favSeq) return;
    }
    const entries = [];
    index.dates.forEach((d) => {
      const day = dayCache.get(d);
      if (!day || !Array.isArray(day.items)) return;
      day.items.forEach((it) => { if (favSet.has(it.id)) entries.push({ item: it, date: d }); });
    });
    entries.sort((a, b) => String(b.item.published_at || '').localeCompare(String(a.item.published_at || '')));
    if (!entries.length) {
      listEl.innerHTML = stateBox('未找到收藏的条目', '收藏的 id 在当前数据中不存在（数据重新生成后 id 可能变化），可取消旧收藏后重新收藏。');
      return;
    }
    listEl.innerHTML = entries.map((e) => itemHTML(e.item, { showDate: true, dateLabel: e.date })).join('');
  }

  function render() {
    $$('.nav-link').forEach((a) => {
      const key = a.getAttribute('data-nav');
      const isActive = (state.route === 'today' && key === 'today') || state.route === key;
      a.classList.toggle('is-active', isActive);
      if (isActive) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
    });
    $('#view-daily').hidden = state.route !== 'today';
    $('#view-archive').hidden = state.route !== 'archive';
    $('#view-fav').hidden = state.route !== 'fav';
    if (state.route === 'today') renderDaily();
    else if (state.route === 'archive') renderArchive();
    else renderFav();
  }

  // ---------- 条目操作：收藏 / 已读 ----------

  let toastTimer = null;
  function toast(msg) {
    const el = $('#toast');
    el.textContent = msg;
    el.classList.add('is-show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove('is-show'), 1400);
  }

  function syncFavDOM(id) {
    const isFav = favSet.has(id);
    $$(`.item[data-id="${id}"]`).forEach((el) => {
      const b = el.querySelector('.fav-btn');
      if (!b) return;
      b.classList.toggle('is-active', isFav);
      b.setAttribute('aria-pressed', String(isFav));
      b.setAttribute('aria-label', isFav ? '取消收藏' : '收藏');
      b.title = isFav ? '取消收藏' : '收藏';
    });
  }

  function toggleFav(id) {
    if (!id) return;
    const added = !favSet.has(id);
    if (added) favSet.add(id); else favSet.delete(id);
    saveSet(FAV_KEY, favSet);
    toast(added ? '已收藏' : '已取消收藏');
    if (state.route === 'fav') { renderFav(); return; }
    syncFavDOM(id);
  }

  function syncReadDOM(id) {
    const isRead = readSet.has(id);
    $$(`.item[data-id="${id}"]`).forEach((el) => {
      el.classList.toggle('is-read', isRead);
      const b = el.querySelector('.read-btn');
      if (!b) return;
      b.classList.toggle('is-read', isRead);
      b.setAttribute('aria-pressed', String(isRead));
      b.textContent = isRead ? '已读 ✓' : '标已读';
      b.title = isRead ? '点击标为未读' : '点击标为已读';
    });
  }

  function setRead(id, isRead) {
    if (!id) return;
    if (isRead) readSet.add(id); else readSet.delete(id);
    saveSet(READ_KEY, readSet);
    if (state.hideRead && state.route === 'today') { renderDaily(); return; }
    syncReadDOM(id);
  }

  function toggleRead(id) {
    if (!id) return;
    setRead(id, !readSet.has(id));
  }

  function markRead(id) {
    if (id && !readSet.has(id)) setRead(id, true);
  }

  function clearFilters() {
    state.category = 'all';
    state.source = 'all';
    state.query = '';
    state.hideRead = false;
    $('#searchInput').value = '';
    $('#searchClear').hidden = true;
    $('#hideRead').checked = false;
    renderDaily();
  }

  // ---------- 路由 ----------

  function parseHash() {
    const h = (location.hash || '').replace(/^#/, '') || '/';
    if (h === '/archive') return { route: 'archive' };
    if (h === '/fav') return { route: 'fav' };
    if (h === '/all') return { route: 'today', date: 'all', touched: true };
    const m = h.match(/^\/date\/(\d{4}-\d{2}-\d{2})$/);
    if (m) return { route: 'today', date: m[1], touched: true };
    return { route: 'today', date: null, touched: false };
  }

  function applyRoute() {
    const r = parseHash();
    state.route = r.route;
    if (r.route === 'today') {
      if (r.date === 'all') { state.date = 'all'; state.dateTouched = true; }
      else if (r.date) { state.date = r.date; state.dateTouched = true; }
      else { state.date = index.dates[0] || null; state.dateTouched = false; }
    }
    render();
    window.scrollTo(0, 0);
  }

  // ---------- 事件绑定 ----------

  function bindEvents() {
    $('#categoryTabs').addEventListener('click', (e) => {
      const btn = e.target.closest('.cat-tab');
      if (!btn) return;
      state.category = btn.getAttribute('data-cat');
      renderDaily();
    });

    $('#sourceSelect').addEventListener('change', (e) => {
      state.source = e.target.value;
      renderDaily();
    });

    $('#dateSelect').addEventListener('change', (e) => {
      const v = e.target.value;
      location.hash = v === 'all' ? '#/all' : `#/date/${v}`;
    });

    $('#hideRead').addEventListener('change', (e) => {
      state.hideRead = e.target.checked;
      renderDaily();
    });

    let searchTimer = null;
    $('#searchInput').addEventListener('input', (e) => {
      const value = e.target.value;
      $('#searchClear').hidden = !value;
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => {
        state.query = value.trim();
        // 默认（未手动选日期）输入关键词时，自动切到“全部日期”检索历史
        if (state.query && !state.dateTouched) {
          state.date = 'all';
          state.dateTouched = true;
          history.replaceState(null, '', '#/all');
        }
        renderDaily();
      }, 160);
    });

    $('#searchClear').addEventListener('click', () => {
      $('#searchInput').value = '';
      $('#searchClear').hidden = true;
      state.query = '';
      renderDaily();
      $('#searchInput').focus();
    });

    document.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-action]');
      if (!btn) return;
      const action = btn.getAttribute('data-action');
      const itemEl = btn.closest('.item');
      if (action === 'toggle-also' && itemEl) {
        const box = itemEl.querySelector('.also-list');
        if (!box) return;
        const willOpen = box.hidden;
        box.hidden = !willOpen;
        btn.setAttribute('aria-expanded', String(willOpen));
      } else if (action === 'fav' && itemEl) {
        toggleFav(itemEl.getAttribute('data-id'));
      } else if (action === 'read' && itemEl) {
        toggleRead(itemEl.getAttribute('data-id'));
      } else if (action === 'open' && itemEl) {
        markRead(itemEl.getAttribute('data-id'));
      } else if (action === 'clear-filters') {
        clearFilters();
      }
    });

    window.addEventListener('hashchange', applyRoute);
  }

  // ---------- 启动 ----------

  async function init() {
    $('#headerDate').textContent = todayCN();
    bindEvents();
    try {
      await loadIndex();
    } catch (e) {
      index = { dates: [], stats: {} };
    }
    applyRoute();
    // 首屏渲染后空闲时预取其余日期，供全局搜索与收藏页即时使用
    setTimeout(() => {
      if (!allLoaded && index.dates.length > 1) loadAllDays();
    }, 700);
  }

  init();
})();