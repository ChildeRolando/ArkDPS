'use strict';

/* ArkDPS log triage console.
   Vanilla JS, no build step. Everything is rendered with createElement/textContent
   so log content (which contains arbitrary game strings) is never parsed as HTML. */

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

const TAG_META = {
  pending:      { label: '待分析', cls: 't-pending' },
  'root-cause': { label: '根因',   cls: 't-root-cause' },
  signal:       { label: '信号',   cls: 't-signal' },
  noise:        { label: '噪音',   cls: 't-noise' },
  unknown:      { label: '未知',   cls: 't-unknown' },
  failed:       { label: '失败',   cls: 't-failed' },
};
const TAG_ORDER = ['pending', 'root-cause', 'signal', 'noise', 'unknown'];
const FILTERS = [
  ['all', '全部'], ['pending', '待分析'], ['root-cause', '根因'],
  ['signal', '信号'], ['noise', '噪音'], ['unknown', '未知'],
];

const state = {
  view: null,
  seedId: null,
  filters: { tag: 'all', rule: '', q: '' },
  status: null,
  seeds: null,
  detail: null,
  detailSig: '',
  detailTab: 'context',
  ctx: { before: 40, after: 40, maxChars: 4000 },
  last: { status: 0, recent: 0, seeds: 0, detail: 0 },
  inflight: new Set(),
  conn: 'connecting',
  lastError: null,
  flashTimer: null,
};

/* ------------------------------------------------------------- formats */

const pad = (n) => String(n).padStart(2, '0');

function fmtBytes(n) {
  n = Number(n) || 0;
  if (n < 1024) return `${n} B`;
  const units = ['KB', 'MB', 'GB', 'TB'];
  let value = n;
  let unit = -1;
  do { value /= 1024; unit += 1; } while (value >= 1024 && unit < units.length - 1);
  return `${value.toFixed(value >= 100 ? 0 : 1)} ${units[unit]}`;
}

function fmtDate(epoch) {
  if (!epoch) return '—';
  const d = new Date(Number(epoch) * 1000);
  if (Number.isNaN(d.getTime())) return '—';
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} `
       + `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

function fmtClock(epoch) {
  if (!epoch) return '—';
  const d = new Date(Number(epoch) * 1000);
  return Number.isNaN(d.getTime()) ? '—' : `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

function ageText(seconds) {
  if (seconds == null || !Number.isFinite(seconds)) return '—';
  if (seconds < 5) return '刚刚';
  if (seconds < 60) return `${Math.round(seconds)} 秒前`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} 分钟前`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} 小时前`;
  return `${Math.floor(seconds / 86400)} 天前`;
}

function relTime(epoch) {
  if (!epoch) return '—';
  return ageText((Date.now() / 1000) - Number(epoch));
}

function fmtDuration(seconds) {
  seconds = Math.max(0, Number(seconds) || 0);
  if (seconds < 60) return `${seconds.toFixed(seconds < 10 ? 1 : 0)} 秒`;
  const mins = Math.floor(seconds / 60);
  if (mins < 60) return `${mins} 分 ${pad(Math.floor(seconds % 60))} 秒`;
  const hours = Math.floor(mins / 60);
  return `${hours} 时 ${pad(mins % 60)} 分`;
}

function fmtPct(value) {
  const n = Number(value) || 0;
  return `${n.toFixed(n > 0 && n < 1 ? 2 : 1)}%`;
}

function num(value) {
  return (Number(value) || 0).toLocaleString('zh-CN');
}

function text(value) {
  return value == null ? '' : String(value);
}

function squeeze(value, limit = 160) {
  const flat = text(value).replace(/\s+/g, ' ').trim();
  return flat.length > limit ? `${flat.slice(0, limit)}…` : flat;
}

function displayTag(seed) {
  if (!seed || !seed.agent_at) return 'pending';
  if (seed.agent_arm === 'failed') return 'failed';
  return TAG_META[seed.agent_tag] ? seed.agent_tag : 'unknown';
}

function badge(tag) {
  const meta = TAG_META[tag] || TAG_META.unknown;
  const node = document.createElement('span');
  node.className = `badge ${meta.cls}`;
  node.textContent = meta.label;
  return node;
}

function node(tagName, className, content) {
  const el = document.createElement(tagName);
  if (className) el.className = className;
  if (content != null) el.textContent = content;
  return el;
}

/* ----------------------------------------------------------------- api */

async function api(path, options = {}) {
  const init = { cache: 'no-store', headers: { Accept: 'application/json' }, ...options };
  if (init.body && typeof init.body !== 'string') {
    init.body = JSON.stringify(init.body);
    init.headers = { ...init.headers, 'Content-Type': 'application/json' };
  }
  const res = await fetch(path, init);
  let body = null;
  try { body = await res.json(); } catch (_) { body = null; }
  if (!res.ok) {
    throw new Error((body && body.error) || `HTTP ${res.status}`);
  }
  return body;
}

function setConn(stateName, label) {
  if (stateName === 'live') state.lastError = null;
  if (state.conn === stateName && $('#conn-text').textContent === label) return;
  state.conn = stateName;
  const el = $('#conn');
  el.dataset.state = stateName;
  $('#conn-text').textContent = label;
}

function flash(message, kind = 'error') {
  const el = $('#flash');
  el.textContent = message;
  el.dataset.kind = kind;
  el.hidden = false;
  clearTimeout(state.flashTimer);
  state.flashTimer = setTimeout(() => { el.hidden = true; }, kind === 'error' ? 8000 : 4000);
}

function noteError(label, err) {
  setConn('down', '连接中断');
  const message = `${label}失败：${err.message}。控制台会继续重试。`;
  if (state.lastError === message) return;
  state.lastError = message;
  flash(message);
}

/* --------------------------------------------------------------- route */

function parseHash() {
  const hash = location.hash || '#/status';
  const seed = /^#\/seeds(?:\/(\d+))?$/.exec(hash);
  if (seed) return { view: 'seeds', id: seed[1] ? Number(seed[1]) : null };
  return { view: 'status', id: null };
}

function renderRoute() {
  const route = parseHash();
  state.view = route.view;
  state.seedId = route.id;
  $('#view-status').hidden = route.view !== 'status';
  $('#view-seeds').hidden = route.view !== 'seeds';
  $$('.tab').forEach((tab) => {
    if (tab.dataset.view === route.view) tab.setAttribute('aria-current', 'page');
    else tab.removeAttribute('aria-current');
  });
  document.title = route.view === 'seeds'
    ? (route.id ? `事件组 #${route.id} · ArkDPS 日志分诊` : '事件组 · ArkDPS 日志分诊')
    : '运行状态 · ArkDPS 日志分诊';

  if (route.view === 'status') {
    loadStatus();
    loadRecent();
  } else {
    loadSeeds();
    if (route.id) loadDetail(route.id);
    else renderDetailEmpty();
  }
}

/* -------------------------------------------------------------- status */

function kpi(label, value, sub, tone, href, filter) {
  const card = document.createElement('dl');
  card.className = 'kpi';
  if (tone) card.dataset.tone = tone;
  const dt = node('dt', null, label);
  const dd = node('dd', null, value);
  card.append(dt, dd);
  if (sub) {
    let subNode;
    if (href) {
      subNode = Object.assign(document.createElement('a'), {
        className: 'kpi-sub', href, textContent: sub,
      });
      if (filter) subNode.dataset.filter = filter;
    } else {
      subNode = node('span', 'kpi-sub', sub);
    }
    dd.append(subNode);
  }
  return card;
}

function renderKpis(s) {
  const c = s.counters;
  const b = s.budget;
  const host = $('#kpis');
  host.replaceChildren(
    kpi('已扫描', num(c.lines_scanned), '行', null),
    kpi('已入库', num(c.records_ingested), '条记录', null),
    kpi('规则命中', num(c.errors_found), `留存 ${num(b.kept_records)} 条`, c.errors_found ? 'accent' : null),
    kpi('长期留存', num(b.kept_records), fmtBytes(b.kept_bytes), null),
    kpi('待分析', num(s.seeds.pending),
        s.seeds.excluded ? `另有 ${num(s.seeds.excluded)} 组未启用` : `共 ${num(s.seeds.total)} 组`,
        s.seeds.pending ? 'warn' : null, '#/seeds', 'pending'),
    kpi('已分析', num(c.analysed), `失败 ${num(c.analysis_failed)}`, c.analysed ? 'info' : null),
  );
}

function agentState(s) {
  const a = s.agent;
  if (!a) return { key: 'down', title: '未启用分析器', sub: s.watching ? '本地规则正在留存证据' : '当前仅查看已有记录' };
  if (!a.available) return { key: 'down', title: '分析器未启用', sub: a.error || '手臂关闭' };
  if (a.busy) return { key: 'busy', title: `正在分析事件组 #${a.busy.seed}`, sub: `${a.arm} · ${a.model} · 已用 ${fmtDuration(a.busy.elapsed_seconds)}` };
  if (a.running) return { key: 'idle', title: '空闲', sub: '等待新的待分析事件组' };
  return { key: 'down', title: '分析器已停止', sub: '监视仍在进行，只是不再补标签' };
}

function renderAgent(s) {
  const a = s.agent;
  const st = agentState(s);
  const pill = $('#agent-pill');
  pill.textContent = a ? `${a.arm || '—'} · ${a.model || '—'}` : '未配置';
  pill.dataset.tone = a && a.available ? 'accent' : 'danger';

  const body = $('#agent-body');
  body.replaceChildren();

  const hero = node('div', 'agent-hero');
  hero.dataset.state = st.key;
  const mark = node('span', 'agent-state');
  mark.innerHTML = '<svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12h4l3-8 4 16 3-10 4 5h2"/></svg>';
  const heroText = node('div', 'agent-hero-text');
  heroText.append(node('strong', null, st.title), node('span', null, st.sub));
  hero.append(mark, heroText);
  if (a && a.available) {
    const statusPill = node('span', 'pill', st.key === 'busy' ? '占用中' : st.key === 'idle' ? '在线' : '停用');
    statusPill.dataset.tone = st.key === 'busy' ? 'info' : st.key === 'idle' ? 'accent' : 'danger';
    hero.append(statusPill);
  }
  body.append(hero);

  if (a && a.busy) {
    const busy = node('div', 'agent-busy');
    const link = Object.assign(document.createElement('a'), {
      href: `#/seeds/${a.busy.seed}`, textContent: `#${a.busy.seed}`,
    });
    busy.append('正在读取上下文并检索项目：', link, ' · ',
                node('span', 'busy-time', fmtDuration(a.busy.elapsed_seconds)));
    if (a.timeout_seconds) {
      const pct = Math.min(100, 100 * a.busy.elapsed_seconds / a.timeout_seconds);
      const meter = node('div', 'meter');
      meter.dataset.level = pct > 85 ? 'limit' : pct > 60 ? 'alert' : 'raw';
      meter.setAttribute('role', 'progressbar');
      meter.setAttribute('aria-valuemin', '0');
      meter.setAttribute('aria-valuemax', '100');
      meter.setAttribute('aria-valuenow', String(Math.round(pct)));
      meter.setAttribute('aria-label', '本次分析耗时占超时上限的比例');
      const fill = document.createElement('i');
      fill.style.width = `${pct}%`;
      meter.append(fill);
      busy.append(meter);
    }
    body.append(busy);
  }

  if (a) {
    const counts = node('div', 'agent-counts');
    for (const [label, value] of [['本次判定', a.counts.judged], ['失败', a.counts.failed], ['跳过', a.counts.skipped]]) {
      const cell = node('div', 'agent-count');
      cell.append(node('b', null, num(value)), node('span', null, label));
      counts.append(cell);
    }
    body.append(counts);

    const rows = node('div', 'agent-rows');
    const config = [
      ['轮询间隔', `${a.interval_seconds} s`],
      ['批量', `${a.batch} 条 / 轮`],
      ['超时上限', a.timeout_seconds ? `${a.timeout_seconds} s` : '—'],
      ['规则过滤', a.only_rules.length ? `${a.only_rules.length} 条` : '全部规则'],
    ];
    for (const [label, value] of config) {
      const row = node('div', 'agent-row');
      row.append(node('span', null, label), node('span', 'v', value));
      rows.append(row);
    }
    body.append(rows);
    if (a.error) body.append(node('p', 'notice', a.error));
  } else {
    body.append(node('p', 'pending-note',
      '默认离线运行。需要模型分析时，请先确认允许发送的字段，再单独启用。'));
  }
}

function renderStorage(s) {
  const b = s.budget;
  const pill = $('#storage-pill');
  pill.textContent = s.level === 'limit' ? '已达上限' : s.level === 'alert' ? '已达报警线' : '正常';
  pill.dataset.tone = s.level === 'limit' ? 'danger' : s.level === 'alert' ? 'warn' : 'accent';

  const host = $('#storage-body');
  host.replaceChildren();

  const permanent = node('div', 'storage-row');
  const line = node('div', 'storage-line');
  const left = node('span');
  left.append('永久留存 ',
    node('span', 'num', `${fmtBytes(b.kept_bytes)} / ${fmtBytes(b.kept_limit_bytes)}`),
    node('span', 'sub', ` · 报警线 ${fmtBytes(b.kept_alert_bytes)}`));
  line.append(left, node('span', 'num', fmtPct(s.percent)));
  const meter = node('div', 'meter');
  meter.dataset.level = s.level;
  meter.setAttribute('role', 'progressbar');
  meter.setAttribute('aria-valuemin', '0');
  meter.setAttribute('aria-valuemax', '100');
  meter.setAttribute('aria-valuenow', String(Math.round(s.percent)));
  meter.setAttribute('aria-label', '永久留存占上限的比例');
  const fill = document.createElement('i');
  fill.style.width = `${Math.min(100, Math.max(0, s.percent))}%`;
  meter.append(fill);
  permanent.append(line, meter);

  const raw = node('div', 'storage-row');
  const rawLine = node('div', 'storage-line');
  const rawLeft = node('span');
  rawLeft.append('临时窗口 ',
    node('span', 'num', fmtBytes(b.raw_bytes)),
    node('span', 'sub', ` · ${Math.round(b.raw_seconds / 60)} 分钟 · ${num(b.raw_records)} 条`));
  rawLine.append(rawLeft, node('span', 'sub', '按时间滚动'));
  raw.append(rawLine);

  const db = node('div', 'agent-row');
  db.append(node('span', null, '数据库文件'), node('span', 'v', fmtBytes(s.database.size_bytes)));
  const uptime = node('div', 'agent-row');
  uptime.append(node('span', null, '控制台已运行'), node('span', 'v', s.uptime_seconds == null ? '—' : fmtDuration(s.uptime_seconds)));

  host.append(permanent, raw, db, uptime);
}

function tagCounts(tags) {
  const counts = { pending: 0, 'root-cause': 0, signal: 0, noise: 0, unknown: 0, failed: 0 };
  for (const [key, value] of Object.entries(tags || {})) {
    if (key === 'unjudged' || key === 'null') counts.pending += value;
    else if (counts[key] != null) counts[key] += value;
    else counts.unknown += value;
  }
  return counts;
}

function renderTags(s) {
  const counts = tagCounts(s.tags);
  const total = TAG_ORDER.reduce((sum, key) => sum + counts[key], 0);
  $('#tags-pill').textContent = `${num(total)} 组事件组`;

  const host = $('#tags-body');
  host.replaceChildren();
  const dist = node('div', 'dist');
  dist.setAttribute('role', 'img');
  dist.setAttribute('aria-label', TAG_ORDER
    .map((key) => `${TAG_META[key].label} ${counts[key]}`).join('，'));
  for (const key of TAG_ORDER) {
    if (!counts[key]) continue;
    const seg = node('span', `seg-${key}`);
    seg.style.width = `${(100 * counts[key]) / Math.max(total, 1)}%`;
    seg.title = `${TAG_META[key].label} ${counts[key]}`;
    dist.append(seg);
  }
  host.append(dist);

  const legend = node('div', 'legend');
  for (const key of TAG_ORDER) {
    const row = node('div', 'legend-row');
    row.dataset.tag = key;
    row.append(node('span', 'swatch'), node('span', null, TAG_META[key].label), node('b', null, num(counts[key])));
    legend.append(row);
  }
  host.append(legend);
  if (counts.pending) {
    host.append(node('p', 'pending-note',
      `${num(counts.pending)} 组等待 Agent 判定；判定失败也计入“未知”。`));
  }
}

function captureState(entry) {
  if (!entry.exists) return { key: 'missing', label: '目录不存在' };
  if (entry.fresh) return { key: 'fresh', label: '近期写入' };
  return { key: 'stale', label: entry.age_seconds == null ? '无分片' : ageText(entry.age_seconds) };
}

function renderCaptures(s) {
  const host = $('#captures-body');
  const pill = $('#captures-pill');
  if (!s.captures.length) {
    pill.textContent = '未监视';
    host.replaceChildren(node('p', 'empty', '没有可监视的采集目录。'));
    return;
  }
  const streams = s.captures.flatMap(entry => Object.entries(entry.streams || { captures: entry }));
  const fresh = streams.filter(([, entry]) => entry.fresh).length;
  pill.textContent = s.watching ? `${fresh} / ${streams.length} 路活跃` : '未监视';
  pill.dataset.tone = fresh ? 'accent' : 'warn';

  const table = node('table', 'table');
  const thead = document.createElement('thead');
  const headRow = document.createElement('tr');
  for (const label of ['目录', '分片', '大小', '最近写入', '状态']) headRow.append(node('th', null, label));
  thead.append(headRow);
  const tbody = document.createElement('tbody');
  for (const [name, entry] of streams) {
    const st = captureState(entry);
    const tr = document.createElement('tr');
    const pathCell = node('td');
    const pathText = node('span', 'cap-path', `${name === 'fps' ? 'FPS' : '采集'} · ${entry.path}`);
    pathText.title = entry.path;
    pathCell.append(pathText);
    const parts = node('td', 'num', num(entry.parts));
    const size = node('td', 'num', fmtBytes(entry.bytes));
    const newest = node('td', 'num', entry.newest_epoch ? fmtClock(entry.newest_epoch) : '—');
    const statusCell = node('td');
    const dot = node('span', 'status-dot', st.label);
    dot.dataset.state = st.key;
    statusCell.append(dot);
    tr.append(pathCell, parts, size, newest, statusCell);
    tbody.append(tr);
  }
  table.append(thead, tbody);
  host.replaceChildren(table);
}

function renderRecent(payload) {
  const host = $('#recent-list');
  if (document.activeElement && document.activeElement.closest('#recent-list')) return;
  host.replaceChildren();
  if (!payload.items.length) {
    host.append(node('li', 'empty', '还没有事件组。'));
    return;
  }
  for (const seed of payload.items) {
    const li = document.createElement('li');
    const a = Object.assign(document.createElement('a'), { className: 'recent-row', href: `#/seeds/${seed.id}` });
    a.append(
      badge(displayTag(seed)),
      node('span', 'recent-id', `#${seed.id}`),
      node('span', 'recent-rule', seed.rule || '—'),
      node('span', 'recent-time', relTime(seed.kept_at)),
    );
    li.append(a);
    host.append(li);
  }
}

function renderStatusMeta(s) {
  const bits = [s.watching ? '监视中' : '未监视', `更新于 ${fmtClock(s.generated_at)}`];
  if (s.uptime_seconds != null) bits.push(`控制台 ${fmtDuration(s.uptime_seconds)}`);
  bits.push(`数据库 ${fmtBytes(s.database.size_bytes)}`);
  $('#status-meta').textContent = bits.join(' · ');
  $('#foot-db').textContent = s.database.path;
}

async function loadStatus() {
  if (state.inflight.has('status')) return;
  state.inflight.add('status');
  try {
    const payload = await api('/api/status');
    state.status = payload;
    state.last.status = Date.now();
    renderKpis(payload);
    renderAgent(payload);
    renderStorage(payload);
    renderTags(payload);
    renderCaptures(payload);
    renderStatusMeta(payload);
    setConn('live', '实时');
  } catch (err) {
    noteError('读取状态', err);
  } finally {
    state.inflight.delete('status');
  }
}

async function loadRecent() {
  if (state.inflight.has('recent')) return;
  state.inflight.add('recent');
  try {
    const payload = await api('/api/seeds?limit=8');
    state.last.recent = Date.now();
    renderRecent(payload);
  } catch (err) {
    noteError('读取最新事件组', err);
  } finally {
    state.inflight.delete('recent');
  }
}

/* --------------------------------------------------------------- seeds */

function countsForChips(payload) {
  const counts = tagCounts(payload.tags);
  return {
    all: payload.total,
    pending: counts.pending,
    'root-cause': counts['root-cause'],
    signal: counts.signal,
    noise: counts.noise,
    unknown: counts.unknown,
  };
}

function renderFilters(payload) {
  const counts = countsForChips(payload);
  const host = $('#tag-filters');
  host.replaceChildren();
  for (const [key, label] of FILTERS) {
    const btn = Object.assign(document.createElement('button'), {
      type: 'button', className: 'chip', textContent: label,
    });
    btn.dataset.tag = key;
    btn.setAttribute('aria-pressed', String(state.filters.tag === key));
    const count = node('span', 'n', num(key === 'all' ? payload.total : counts[key] || 0));
    btn.append(count);
    host.append(btn);
  }

  const select = $('#rule-filter');
  select.replaceChildren();
  const all = Object.assign(document.createElement('option'), { value: '', textContent: '全部规则' });
  select.append(all);
  for (const rule of payload.rules) {
    const option = Object.assign(document.createElement('option'), { value: rule.rule, textContent: `${rule.rule} (${rule.n})` });
    select.append(option);
  }
  select.value = state.filters.rule || '';
}

function renderSeedsMeta(payload) {
  const loaded = payload.items.length;
  const bits = [`共 ${num(payload.total)} 组`, `已载入 ${num(loaded)}`];
  if (state.filters.q) bits.push(`搜索“${state.filters.q}”`);
  $('#seed-count').textContent = bits.join(' · ');
  $('#seeds-meta').textContent = `更新于 ${fmtClock(Date.now() / 1000)} · 待分析 ${num(tagCounts(payload.tags).pending)}`;
}

function seedRow(seed) {
  const tag = displayTag(seed);
  const a = Object.assign(document.createElement('a'), {
    className: 'seed-row', href: `#/seeds/${seed.id}`,
  });
  if (state.seedId === seed.id) a.setAttribute('aria-current', 'true');
  const top = node('span', 'row-top');
  const observed = Date.parse(seed.utc);
  const when = Number.isFinite(observed) ? fmtDate(observed / 1000).slice(5) : relTime(seed.kept_at);
  top.append(badge(tag), node('span', 'row-id', `#${seed.id}`), node('span', 'row-time', when));
  a.append(top, node('span', 'row-rule', seed.rule || '（手动留存）'));
  if (seed.signal) a.append(node('span', 'row-snippet', squeeze(seed.signal, 180)));
  return a;
}

function renderSeedList(payload) {
  const host = $('#seed-list');
  const scrollTop = host.scrollTop;
  host.replaceChildren();
  if (!payload.items.length) {
    host.append(node('li', 'empty', state.filters.q || state.filters.tag !== 'all'
      ? '没有符合筛选条件的事件组。' : '还没有留存任何事件组。'));
  }
  for (const seed of payload.items) host.append(seedRow(seed));
  host.scrollTop = scrollTop;

  const loaded = payload.items.length;
  const foot = $('#list-foot');
  foot.replaceChildren();
  const remaining = payload.total - loaded;
  if (remaining > 0) {
    const more = Object.assign(document.createElement('button'), {
      type: 'button', className: 'more-btn', textContent: `加载更多（还有 ${num(remaining)} 组）`,
    });
    more.addEventListener('click', () => loadSeeds({ append: true }));
    foot.append(more);
  } else if (payload.total > 0) {
    foot.append(node('p', 'list-meta', '已全部载入。'));
  }
}

async function loadSeeds({ append = false, quiet = false } = {}) {
  if (state.inflight.has('seeds')) return;
  if (quiet && document.activeElement && document.activeElement.closest('#seed-list')) return;
  state.inflight.add('seeds');
  try {
    const canAppend = Boolean(append && state.seeds
      && state.seeds.filters.tag === state.filters.tag
      && state.seeds.filters.rule === (state.filters.rule || '')
      && state.seeds.filters.q === (state.filters.q || ''));
    const offset = canAppend ? state.seeds.items.length : 0;
    const params = new URLSearchParams({ tag: state.filters.tag, limit: '100', offset: String(offset) });
    if (state.filters.rule) params.set('rule', state.filters.rule);
    if (state.filters.q) params.set('q', state.filters.q);
    const payload = await api(`/api/seeds?${params}`);
    if (canAppend) payload.items = [...state.seeds.items, ...payload.items];
    state.seeds = payload;
    state.last.seeds = Date.now();
    renderFilters(payload);
    renderSeedsMeta(payload);
    renderSeedList(payload);
    setConn('live', '实时');
  } catch (err) {
    noteError('读取事件组', err);
  } finally {
    state.inflight.delete('seeds');
  }
}

function renderDetailEmpty() {
  state.detail = null;
  state.detailSig = '';
  const host = $('#seed-detail');
  host.replaceChildren();
  const box = node('div', 'detail-empty');
  box.append(
    node('p', null, '从左侧选择一个事件组。'),
    node('p', null, '也可以用 ↑ ↓ 在列表中移动，Enter 打开。'),
  );
  host.append(box);
}

/* -------------------------------------------------------------- detail */

function metaItem(label, value, muted = false, title = null) {
  const item = node('div', 'meta-item');
  const dt = node('dt', null, label);
  const dd = node('dd', muted ? 'muted' : null, value == null || value === '' ? '—' : String(value));
  if (title) dd.title = String(title);
  item.append(dt, dd);
  return item;
}

function renderVerdict(d) {
  const seed = d.seed;
  const tag = displayTag(seed);
  const section = node('section', 'verdict');
  section.dataset.tag = tag;
  const head = node('div', 'verdict-head');
  head.append(node('h3', null, 'Agent 判定'), badge(tag));

  if (seed.agent_at == null) {
    section.append(head, node('p', 'pending-note',
      '尚无模型判定。可直接核对下方的本地日志和来源。'));
    return section;
  }
  if (seed.agent_arm === 'failed') {
    head.append(node('span', 'pill', '调用失败'));
    section.append(head, node('p', 'reason', seed.agent_reason || 'Agent 未能给出判定。'));
    return section;
  }

  if (typeof seed.agent_confidence === 'number') {
    const pct = Math.round(Math.max(0, Math.min(1, seed.agent_confidence)) * 100);
    const conf = node('span', 'conf');
    conf.append(node('span', null, '置信度'), node('b', null, `${pct}%`));
    const meter = node('div', 'meter');
    meter.setAttribute('role', 'progressbar');
    meter.setAttribute('aria-valuemin', '0');
    meter.setAttribute('aria-valuemax', '100');
    meter.setAttribute('aria-valuenow', String(pct));
    meter.setAttribute('aria-label', 'Agent 置信度');
    const fill = document.createElement('i');
    fill.style.width = `${pct}%`;
    meter.append(fill);
    conf.append(meter);
    head.append(conf);
  }
  const keepPill = node('span', 'pill', seed.agent_keep ? '建议留存' : '建议放弃');
  keepPill.dataset.tone = seed.agent_keep ? 'accent' : 'violet';
  head.append(keepPill);
  section.append(head);

  const evidence = d.evidence || {};
  if (evidence.cause) section.append(node('p', 'cause', evidence.cause));
  if (seed.agent_reason) section.append(node('p', 'reason', seed.agent_reason));

  const rows = node('div', 'verdict-rows');
  const parts = [
    ['窗口', `-${seed.agent_before} / +${seed.agent_after}`],
    ['模型', evidence.model || `${seed.agent_arm || '—'}`],
  ];
  if (evidence.elapsed_seconds != null) parts.push(['耗时', fmtDuration(evidence.elapsed_seconds)]);
  parts.push(['判定于', fmtDate(seed.agent_at)]);
  for (const [label, value] of parts) {
    const span = node('span');
    span.append(`${label} `, node('b', null, String(value)));
    rows.append(span);
  }
  section.append(rows);

  const sources = Array.isArray(evidence.evidence) ? evidence.evidence : [];
  if (sources.length) {
    const box = node('div', 'evidence');
    box.append(node('h4', null, `证据来源（${sources.length}）`));
    const list = document.createElement('ol');
    for (const item of sources) {
      const li = document.createElement('li');
      if (item && typeof item === 'object') {
        const where = item.source || item.path || item.file || '';
        const what = item.note || item.detail || '';
        if (where) li.append(node('code', null, String(where)));
        if (what) {
          if (where) li.append(' — ');
          li.append(String(what));
        }
        if (!where && !what) li.textContent = JSON.stringify(item);
      } else {
        li.textContent = squeeze(item, 300);
      }
      list.append(li);
    }
    box.append(list);
    section.append(box);
  }

  const related = Array.isArray(evidence.related_ids) ? evidence.related_ids : [];
  if (related.length) {
    const line = node('p', 'related');
    line.append('关联事件组：');
    related.forEach((id, index) => {
      if (index) line.append(' · ');
      line.append(Object.assign(document.createElement('a'), {
        href: `#/seeds/${id}`, textContent: `#${id}`,
      }));
    });
    section.append(line);
  }
  return section;
}

function contextRecord(record) {
  const rec = document.createElement('details');
  rec.className = `rec${record.is_seed ? ' is-seed' : ''}`;
  rec.open = Boolean(record.is_seed);
  const summary = document.createElement('summary');
  const idLabel = [record.id == null ? null : `#${record.id}`,
                   record.line_no == null ? null : `行 ${record.line_no + 1}`].filter(Boolean).join(' · ');
  const locatorOnly = record.raw_retained === false;
  const integrity = locatorOnly ? '仅留存定位' : (record.verified ? 'SHA ✓' : 'SHA ✗');
  summary.append(
    node('span', 'rec-head-id', idLabel),
    node('span', 'rec-head-kind', record.kind || '—'),
    Object.assign(node('span', `rec-head-meta${record.verified || locatorOnly ? '' : ' rec-bad'}`), {
      textContent: `${record.utc || '无时间'} · ${integrity}`,
    }),
  );
  rec.append(summary);
  if (record.part) {
    const source = node('div', 'rec-provenance');
    source.append(node('div', null, record.part));
    if (record.sha256) source.append(node('div', null, `SHA-256 ${record.sha256}`));
    if (record.locator) {
      const fields = [['round', '回合'], ['phase', '阶段'], ['generation', '代次'], ['frame', '帧'],
                      ['paused', '暂停'], ['health_phase', '采集状态'], ['pid', '游戏 PID'],
                      ['observed_at', '观测时刻']];
      const values = fields.filter(([key]) => record.locator[key] != null)
        .map(([key, label]) => `${label} ${record.locator[key]}`);
      if (values.length) source.append(node('div', null, values.join(' · ')));
    }
    rec.append(source);
  }
  if (!locatorOnly) rec.append(node('pre', 'rec-body', record.text));
  return rec;
}

function renderRelatedCapture(related, host) {
  if (!related) return;
  const section = node('section', 'related-capture');
  section.append(node('h4', null, '同一会话的采集证据'));
  if (related.window_start_utc && related.window_end_utc && related.status !== 'missing_event_time') {
    section.append(node('p', 'list-meta',
      `帧率秒窗（UTC）${related.window_start_utc} 至 ${related.window_end_utc}`));
  }
  if (related.records.length) {
    section.append(node('p', 'list-meta',
      `帧率窗口前后各 ${related.margin_seconds} 秒，抽样留存 ${related.records.length} 条。同期记录可能跨回合，请核对阶段和进程。`));
    const samples = document.createElement('details');
    samples.append(node('summary', null, '查看采集原文和战局定位'));
    for (const record of related.records) samples.append(contextRecord(record));
    section.append(samples);
  } else {
    const reason = {
      missing_session: 'FPS 分片缺少桌面会话标识，无法匹配采集日志。',
      missing_event_time: 'FPS 样本缺少可与采集日志对齐的秒窗起止时间。',
      no_capture_evidence: '这个帧率窗口附近没有同一会话的采集性能记录。',
    };
    section.append(node('p', 'list-meta', reason[related.status] || '尚无关联采集记录。'));
  }
  host.append(section);
}

function renderContextTab(d, host) {
  const context = d.context;
  if (!context || !context.records.length) {
    host.append(node('p', 'empty', '没有可用的上下文记录（raw 已过期且没有 kept 副本）。'));
    return;
  }

  if (context.source === 'kept') {
    host.append(node('p', 'notice',
      '该命中的原始记录已过期。下列记录按分片和行号排列，未留存的位置可能存在间隔。'));
  }

  const toolbar = node('div', 'ctx-toolbar');
  const before = Object.assign(document.createElement('input'), {
    type: 'number', min: '0', max: '500', value: String(state.ctx.before), 'aria-label': '向前记录数',
  });
  const after = Object.assign(document.createElement('input'), {
    type: 'number', min: '0', max: '500', value: String(state.ctx.after), 'aria-label': '向后记录数',
  });
  const maxChars = document.createElement('select');
  maxChars.setAttribute('aria-label', '单条记录最大字符数');
  for (const [value, label] of [['2000', '2000 字符'], ['4000', '4000 字符'],
                                ['20000', '20000 字符'], ['0', '全文']]) {
    maxChars.append(Object.assign(document.createElement('option'), {
      value, textContent: label, selected: String(state.ctx.maxChars) === value,
    }));
  }
  const reload = Object.assign(document.createElement('button'), {
    type: 'button', className: 'btn', textContent: '重新加载',
  });
  const expand = Object.assign(document.createElement('button'), {
    type: 'button', className: 'btn', textContent: '全部展开',
  });
  const collapse = Object.assign(document.createElement('button'), {
    type: 'button', className: 'btn', textContent: '全部收起',
  });
  reload.addEventListener('click', () => {
    state.ctx.before = Math.max(0, Math.min(500, Number(before.value || 40)));
    state.ctx.after = Math.max(0, Math.min(500, Number(after.value || 40)));
    state.ctx.maxChars = Number(maxChars.value) || 0;
    loadDetail(state.seedId, { force: true });
  });
  expand.addEventListener('click', () => $$('details', host).forEach((item) => { item.open = true; }));
  collapse.addEventListener('click', () => $$('details', host).forEach((item) => { item.open = false; }));

  const source = node('span', `ctx-source`, context.source === 'raw' ? '来源 raw · 原始行窗口' : '来源 kept · 留存副本');
  source.dataset.source = context.source;
  const beforeLabel = node('label');
  beforeLabel.append('前 ', before);
  const afterLabel = node('label');
  afterLabel.append('后 ', after);
  const maxLabel = node('label');
  maxLabel.append('单条上限 ', maxChars);
  toolbar.append(beforeLabel, afterLabel, maxLabel, reload, expand, collapse,
                 node('span', 'spacer'), source);
  host.append(toolbar);

  renderRelatedCapture(context.related_capture, host);
  for (const record of context.records) host.append(contextRecord(record));
}

function renderRawTab(d, host) {
  const context = d.context;
  if (!context || !context.records.length) {
    host.append(node('p', 'empty', '没有可用的原始记录。'));
    return;
  }
  let parsed = 0;
  for (const record of context.records) {
    const rec = document.createElement('details');
    rec.className = 'json-rec';
    const summary = document.createElement('summary');
    summary.textContent = `#${record.id} · ${record.kind || '—'} · ${record.utc || '无时间'}`;
    let bodyText = record.text;
    try {
      bodyText = JSON.stringify(JSON.parse(record.text), null, 2);
      parsed += 1;
    } catch (_) { /* keep the raw text when a line is truncated */ }
    rec.append(summary, node('pre', 'rec-body', bodyText));
    host.append(rec);
  }
  host.insertBefore(node('p', 'list-meta',
    `原始 JSON 已格式化 ${parsed} / ${context.records.length} 条；无法解析的记录按原文显示。`),
    host.firstChild);
}

function renderTabPanel(d, host) {
  host.replaceChildren();
  if (state.detailTab === 'raw') renderRawTab(d, host);
  else renderContextTab(d, host);
}

function detailSignature(d) {
  const s = d.seed;
  const linked = d.context && d.context.related_capture;
  return [s.id, s.agent_at, s.agent_tag, s.agent_arm, s.resolved, s.agent_keep,
          s.agent_before, s.agent_after, s.agent_confidence,
          d.context && d.context.source, d.context && d.context.records.map(record => record.sha256).join(','),
          linked && linked.status, linked && linked.records.map(record => record.sha256).join(','),
          state.ctx.before, state.ctx.after, state.ctx.maxChars].join('|');
}

function renderDetail(d, { force = false } = {}) {
  const signature = detailSignature(d);
  if (!force && signature === state.detailSig && $('#seed-detail').dataset.seed === String(d.seed.id)) return;
  state.detailSig = signature;
  state.detail = d;
  const host = $('#seed-detail');
  host.dataset.seed = String(d.seed.id);
  host.replaceChildren();

  const seed = d.seed;
  const tag = displayTag(seed);

  const head = node('header', 'detail-head');
  const titleBox = node('div');
  titleBox.append(node('p', 'eyebrow', `事件组 · 留存于 ${fmtDate(seed.kept_at)}`));
  const title = node('h2', 'detail-title');
  title.append(`#${seed.id}`, badge(tag));
  titleBox.append(title, node('p', 'detail-sub', `${seed.rule || '（手动留存）'} · ${seed.kind || '—'}`));
  if (seed.note) titleBox.append(node('p', 'detail-note', seed.note));

  const actions = node('div', 'detail-actions');
  const toggle = Object.assign(document.createElement('button'), {
    type: 'button',
    className: 'btn',
    textContent: seed.resolved ? '已解决 · 撤销' : '标记已解决',
  });
  if (seed.resolved) toggle.dataset.tone = 'accent';
  toggle.addEventListener('click', () => toggleResolved(seed, toggle));
  actions.append(toggle);
  head.append(titleBox, actions);
  host.append(head);

  const meta = node('div', 'meta-grid');
  const partName = seed.part ? String(seed.part).split('/').pop() : '';
  meta.append(
    metaItem('运行 ID', seed.run || '—'),
    metaItem('分片 / 行号', seed.part == null ? '—' : `${partName} · 行 ${seed.line_no + 1}`, false, seed.part),
    metaItem('日志时间（UTC）', seed.utc || '—'),
    metaItem('留存时间', fmtDate(seed.kept_at)),
    metaItem('原始大小', fmtBytes(seed.raw_bytes)),
    metaItem('解决状态', seed.resolved ? '已解决' : '未解决', true),
  );
  host.append(meta);

  host.append(renderVerdict(d));

  const tabs = node('div', 'tabs-inline');
  tabs.setAttribute('role', 'tablist');
  tabs.setAttribute('aria-label', '详情视图');
  const panel = node('div');
  panel.id = 'detail-panel';
  panel.setAttribute('role', 'tabpanel');
  panel.setAttribute('aria-live', 'polite');

  const definitions = [
    ['context', '上下文窗口', d.context ? d.context.records.length : 0],
    ['raw', '原始记录', d.context ? d.context.records.length : 0],
  ];
  for (const [key, label, count] of definitions) {
    const btn = Object.assign(document.createElement('button'), {
      type: 'button', className: 'tab-btn',
    });
    btn.setAttribute('role', 'tab');
    btn.setAttribute('aria-selected', String(state.detailTab === key));
    btn.append(label, node('span', 'n', num(count)));
    if (state.detailTab === key) panel.setAttribute('aria-labelledby', `tab-${key}`);
    btn.id = `tab-${key}`;
    btn.addEventListener('click', () => {
      state.detailTab = key;
      $$('.tab-btn', tabs).forEach((other) => other.setAttribute('aria-selected', String(other.id === `tab-${key}`)));
      renderTabPanel(d, panel);
    });
    tabs.append(btn);
  }
  host.append(tabs, panel);
  renderTabPanel(d, panel);
}

function renderDetailError(id, message) {
  const host = $('#seed-detail');
  host.dataset.seed = String(id);
  host.replaceChildren();
  const box = node('div', 'detail-empty');
  box.append(node('p', null, `事件组 #${id} 无法显示：${message}`));
  host.append(box);
}

async function loadDetail(id, { force = false } = {}) {
  if (state.inflight.has('detail')) return;
  state.inflight.add('detail');
  try {
    const params = new URLSearchParams({
      before: String(state.ctx.before),
      after: String(state.ctx.after),
      max_chars: String(state.ctx.maxChars),
    });
    const payload = await api(`/api/seeds/${id}?${params}`);
    state.last.detail = Date.now();
    if (state.seedId !== id) return;
    renderDetail(payload, { force });
    setConn('live', '实时');
  } catch (err) {
    if (state.seedId === id) renderDetailError(id, err.message);
    noteError('读取事件组详情', err);
  } finally {
    state.inflight.delete('detail');
  }
}

async function toggleResolved(seed, button) {
  const target = !seed.resolved;
  button.disabled = true;
  button.textContent = '保存中…';
  try {
    await api(`/api/seeds/${seed.id}/resolved`, {
      method: 'POST', body: { resolved: target },
    });
    flash(`事件组 #${seed.id} 已标记为${target ? '已解决' : '未解决'}。`, 'info');
    await loadDetail(seed.id, { force: true });
    await loadSeeds({ quiet: true });
    if (state.view === 'status') loadStatus();
  } catch (err) {
    noteError('更新解决状态', err);
    button.disabled = false;
    button.textContent = seed.resolved ? '已解决 · 撤销' : '标记已解决';
  }
}

/* --------------------------------------------------------------- input */

function bindInputs() {
  $('#kpis').addEventListener('click', (event) => {
    const link = event.target.closest('a[data-filter]');
    if (!link) return;
    state.filters.tag = link.dataset.filter || 'all';
    if (state.view === 'seeds') {
      event.preventDefault();
      loadSeeds();
    }
  });

  $('#tag-filters').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-tag]');
    if (!button) return;
    state.filters.tag = button.dataset.tag;
    $$('#tag-filters .chip').forEach((chip) => chip.setAttribute('aria-pressed', String(chip === button)));
    loadSeeds();
  });

  $('#rule-filter').addEventListener('change', (event) => {
    state.filters.rule = event.target.value;
    loadSeeds();
  });

  const search = $('#seed-search');
  let searchTimer = null;
  search.addEventListener('input', () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      state.filters.q = search.value.trim();
      loadSeeds();
    }, 260);
  });

  $('#seed-list').addEventListener('keydown', (event) => {
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
    const rows = $$('#seed-list a.seed-row');
    const index = rows.indexOf(document.activeElement);
    if (index === -1) return;
    event.preventDefault();
    const next = rows[index + (event.key === 'ArrowDown' ? 1 : -1)];
    if (next) {
      next.focus();
      next.scrollIntoView({ block: 'nearest' });
    }
  });

  document.addEventListener('keydown', (event) => {
    if (event.key !== '/' || event.ctrlKey || event.metaKey || event.altKey) return;
    const active = document.activeElement;
    if (active && /^(INPUT|TEXTAREA|SELECT)$/.test(active.tagName)) return;
    if (state.view !== 'seeds') return;
    event.preventDefault();
    search.focus();
    search.select();
  });

  document.addEventListener('visibilitychange', () => {
    if (document.hidden) setConn('paused', '已暂停');
    else {
      setConn('live', '实时');
      renderRoute();
    }
  });
}

/* --------------------------------------------------------------- clock */

function tick() {
  if (document.hidden) return;
  const now = Date.now();
  if (state.view === 'status') {
    if (now - state.last.status >= 2500) loadStatus();
    if (now - state.last.recent >= 5000) loadRecent();
  } else if (state.view === 'seeds') {
    if (now - state.last.seeds >= 6000) loadSeeds({ quiet: true });
    if (state.seedId) {
      const pending = !state.detail || !state.detail.seed.agent_at;
      const interval = pending ? 4000 : 12000;
      if (now - state.last.detail >= interval) loadDetail(state.seedId);
    }
  }
}

window.addEventListener('hashchange', renderRoute);
window.addEventListener('DOMContentLoaded', () => {
  bindInputs();
  renderRoute();
  setInterval(tick, 1000);
});
