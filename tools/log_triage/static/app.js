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
  incident: null,
  incidentQuery: '',
  incidentBusy: false,
  collectionKind: 'episode',
  collectionId: null,
  collectionDetail: null,
  collections: null,
  expandedGames: new Set(),
  expandedSeeds: new Set(),
  inlineSeeds: new Map(),
  inlineLoading: new Set(),
  focusSeedId: null,
  focusGameId: null,
  captureItems: [],
  captureRoots: null,
  captureBusy: false,
  last: { status: 0, recent: 0, seeds: 0, detail: 0, collections: 0 },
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
  if (hash === '#/incident' || hash.startsWith('#/incident?')) {
    const queryAt = hash.indexOf('?');
    const params = new URLSearchParams(queryAt >= 0 ? hash.slice(queryAt + 1) : '');
    return { view: 'incident', id: null, q: params.get('q') || '' };
  }
  if (hash === '#/collections' || hash.startsWith('#/collections?')) {
    const queryAt = hash.indexOf('?');
    const params = new URLSearchParams(queryAt >= 0 ? hash.slice(queryAt + 1) : '');
    return {
      view: 'collections',
      kind: params.get('kind') === 'issue' ? 'issue' : 'episode',
      id: params.get('id') || null,
    };
  }
  const seed = /^#\/seeds(?:\/(\d+))?$/.exec(hash);
  if (seed) return { view: 'seeds', id: seed[1] ? Number(seed[1]) : null };
  return { view: 'status', id: null };
}

function renderRoute() {
  const route = parseHash();
  state.view = route.view;
  state.seedId = route.view === 'seeds' ? route.id : null;
  $('#view-status').hidden = route.view !== 'status';
  $('#view-seeds').hidden = route.view !== 'seeds';
  $('#view-incident').hidden = route.view !== 'incident';
  $('#view-collections').hidden = route.view !== 'collections';
  $$('.tab').forEach((tab) => {
    if (tab.dataset.view === route.view) tab.setAttribute('aria-current', 'page');
    else tab.removeAttribute('aria-current');
  });
  document.title = route.view === 'incident'
    ? '事件排查 · ArkDPS 日志分诊'
    : route.view === 'collections'
      ? '事件集合 · ArkDPS 日志分诊'
      : route.view === 'seeds'
        ? (route.id ? `事件组 #${route.id} · ArkDPS 日志分诊` : '事件组 · ArkDPS 日志分诊')
        : '运行状态 · ArkDPS 日志分诊';

  if (route.view === 'status') {
    loadStatus();
    loadRecent();
  } else if (route.view === 'incident') {
    if (route.q) {
      $('#incident-q').value = route.q;
      if (route.q !== state.incidentQuery) loadIncident(route.q);
      else if (state.incident) renderIncident(state.incident);
    } else if (state.incident) {
      renderIncident(state.incident);
    }
    setConn('live', '实时');
  } else if (route.view === 'collections') {
    if (state.collectionKind !== route.kind || state.collectionId !== route.id) {
      state.expandedGames = new Set();
      state.expandedSeeds = new Set();
      state.inlineSeeds = new Map();
      state.inlineLoading = new Set();
    }
    state.collectionKind = route.kind;
    state.collectionId = route.id;
    loadCollections(route.kind, route.id);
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
    kpi('命中错误', num(c.errors_found), `留存 ${num(b.kept_records)} 条`, c.errors_found ? 'accent' : null),
    kpi('永久留存', num(b.kept_records), fmtBytes(b.kept_bytes), null),
    kpi('待分析', num(s.seeds.pending),
        s.seeds.excluded ? `另有 ${num(s.seeds.excluded)} 组未启用` : `共 ${num(s.seeds.total)} 组`,
        s.seeds.pending ? 'warn' : null, '#/seeds', 'pending'),
    kpi('已分析', num(c.analysed), `失败 ${num(c.analysis_failed)}`, c.analysed ? 'info' : null),
  );
}

function agentState(s) {
  const a = s.agent;
  if (!a) return { key: 'down', title: '未启用分析器', sub: '只读模式或 analysis.enabled=false；规则仍会留存证据' };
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
      '启动一次带分析的监视（默认行为）即可让模型判定事件组。只读模式下不会调用外部进程。'));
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
  const rawWindow = b.raw_seconds >= 365 * 86400
    ? '长期'
    : `${Math.round(b.raw_seconds / 60)} 分钟`;
  rawLeft.append('临时窗口 ',
    node('span', 'num', fmtBytes(b.raw_bytes)),
    node('span', 'sub', ` · ${rawWindow} · ${num(b.raw_records)} 条`));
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
  if (entry.fresh) return { key: 'fresh', label: '正在写入' };
  return { key: 'stale', label: entry.age_seconds == null ? '无分片' : ageText(entry.age_seconds) };
}

function renderCaptures(s) {
  const host = $('#captures-body');
  const pill = $('#captures-pill');
  const canChoose = !s.read_only;
  $('#capture-select').hidden = !canChoose;
  if (!s.captures.length) {
    pill.textContent = canChoose ? '未选择' : '未监视';
    host.replaceChildren(node('p', 'empty', canChoose
      ? '还没有选择采集目录。点右上角「选择目录」扫描本机 ArkDPS 构建。'
      : '只读模式：不监视采集目录。'));
    return;
  }
  const fresh = s.captures.filter((entry) => entry.fresh).length;
  pill.textContent = `${fresh} / ${s.captures.length} 活跃`;
  pill.dataset.tone = fresh ? 'accent' : 'warn';

  const table = node('table', 'table');
  const thead = document.createElement('thead');
  const headRow = document.createElement('tr');
  for (const label of ['目录', '分片', '大小', '最近写入', '状态']) headRow.append(node('th', null, label));
  thead.append(headRow);
  const tbody = document.createElement('tbody');
  for (const entry of s.captures) {
    const st = captureState(entry);
    const tr = document.createElement('tr');
    const pathCell = node('td');
    const pathText = node('span', 'cap-path', entry.path);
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

function renderCaptureCount() {
  const checked = state.captureItems.filter((item) => item.checked && item.exists).length;
  $('#capture-count').textContent = `${checked} / ${state.captureItems.length} 已选择`;
}

function renderCaptureList() {
  const host = $('#capture-list');
  host.replaceChildren();
  if (!state.captureItems.length) {
    host.append(node('p', 'empty', '没有发现采集目录。可以在下方手动添加路径。'));
    renderCaptureCount();
    return;
  }
  state.captureItems.forEach((item, index) => {
    const row = node('label', 'capture-row');
    if (item.exists === false) row.dataset.missing = 'true';
    const box = document.createElement('input');
    box.type = 'checkbox';
    box.className = 'capture-check';
    box.checked = Boolean(item.checked);
    box.dataset.index = String(index);
    box.setAttribute('aria-label', `监视 ${item.path}`);
    const info = node('span', 'capture-info');
    info.append(node('b', 'capture-build', item.build || item.path),
                node('code', 'capture-path', item.path));
    const stats = node('span', 'capture-stats');
    const bits = [];
    if (item.bytes) bits.push(fmtBytes(item.bytes));
    if (item.parts) bits.push(`${num(item.parts)} 分片`);
    if (item.runs) bits.push(`${num(item.runs)} 个 run`);
    if (item.last_write) bits.push(`${relTime(item.last_write)}写入`);
    stats.textContent = bits.join(' · ') || '未发现分片';
    const badgeNode = node('span', 'capture-badge',
      item.exists === false ? '目录不存在' : item.manual ? '手动' : item.discovered ? '已发现' : '配置内');
    if (item.exists === false) badgeNode.dataset.tone = 'danger';
    row.append(box, info, stats, badgeNode);
    host.append(row);
  });
  const roots = state.captureRoots;
  if (roots) {
    const note = roots.truncated
      ? `扫描超时：${(roots.truncated_roots || []).join('、') || '部分起点'} 未扫完，列表可能不全。`
      : `发现起点：${(roots.roots || []).join('、')}`;
    $('#capture-roots').textContent = note;
  }
  renderCaptureCount();
}

async function loadDiscovery() {
  if (state.captureBusy) return;
  state.captureBusy = true;
  $('#capture-hint').textContent = '正在扫描本机 ArkDPS 构建（最多约 10 秒）…';
  $('#capture-error').hidden = true;
  $('#capture-apply').disabled = true;
  $('#capture-refresh').disabled = true;
  try {
    const data = await api('/api/discovery');
    state.captureRoots = data;
    state.captureItems = (data.items || []).map((item) => ({
      ...item, checked: Boolean(item.configured),
    }));
    renderCaptureList();
    const found = state.captureItems.filter((item) => item.discovered).length;
    $('#capture-hint').textContent = `扫描到 ${found} 个采集目录；勾选后保存并应用。`
      + '保存会写入配置文件，并立即切换当前监视。';
  } catch (err) {
    state.captureItems = [];
    renderCaptureList();
    $('#capture-hint').textContent = '扫描失败。';
    $('#capture-error').textContent = err.message;
    $('#capture-error').hidden = false;
  } finally {
    state.captureBusy = false;
    $('#capture-apply').disabled = false;
    $('#capture-refresh').disabled = false;
  }
}

function openCaptureDialog() {
  const dialog = $('#capture-dialog');
  if (!dialog.open) dialog.showModal();
  loadDiscovery();
}

function addManualCapture() {
  const input = $('#capture-path');
  const value = input.value.trim();
  if (!value) return;
  const normalized = value.replace(/[\\/]+$/, '');
  let item = state.captureItems.find((row) =>
    row.path.replace(/[\\/]+$/, '') === normalized);
  if (item) {
    item.checked = true;
    item.exists = true;
  } else {
    item = {
      path: value, build: value.split(/[\\/]/).filter(Boolean).pop() || value,
      bytes: 0, parts: 0, runs: 0, last_write: null, age_seconds: null,
      configured: false, exists: true, discovered: false, manual: true,
      checked: true,
    };
    state.captureItems.push(item);
  }
  input.value = '';
  renderCaptureList();
}

async function applyCaptures() {
  if (state.captureBusy) return;
  const error = $('#capture-error');
  error.hidden = true;
  const chosen = state.captureItems.filter((item) => item.checked);
  const missing = chosen.filter((item) => item.exists === false);
  if (missing.length) {
    error.textContent = `这些目录不存在，请取消勾选：${missing.map((item) => item.path).join('、')}`;
    error.hidden = false;
    return;
  }
  state.captureBusy = true;
  $('#capture-apply').disabled = true;
  try {
    const payload = await api('/api/captures', {
      method: 'POST', body: { captures: chosen.map((item) => item.path) },
    });
    if (payload.status) {
      state.status = payload.status;
      renderLive(payload.status);
      renderKpis(payload.status);
      renderAgent(payload.status);
      renderStorage(payload.status);
      renderTags(payload.status);
      renderCaptures(payload.status);
      renderStatusMeta(payload.status);
    }
    $('#capture-dialog').close();
    loadStatus();
    loadRecent();
  } catch (err) {
    error.textContent = `保存失败：${err.message}`;
    error.hidden = false;
  } finally {
    state.captureBusy = false;
    $('#capture-apply').disabled = false;
  }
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
  const mode = s.read_only ? '只读模式' : s.watching ? '监视中' : '未选择目录';
  const bits = [mode, `更新于 ${fmtClock(s.generated_at)}`];
  if (s.uptime_seconds != null) bits.push(`控制台 ${fmtDuration(s.uptime_seconds)}`);
  bits.push(`数据库 ${fmtBytes(s.database.size_bytes)}`);
  $('#status-meta').textContent = bits.join(' · ');
  $('#foot-db').textContent = s.database.path;
}

function fmtIso(value, withDate = false) {
  const ms = Date.parse(value);
  if (!Number.isFinite(ms)) return '—';
  return withDate ? fmtDate(ms / 1000) : fmtClock(ms / 1000);
}

function shortRun(run) {
  if (!run) return '—';
  const parts = String(run).split('-');
  if (parts.length >= 4) {
    const date = parts[1] || '';
    const time = parts[2] || '';
    const tail = parts[parts.length - 1] || '';
    return `${date.slice(4, 6)}-${date.slice(6, 8)} ${time.slice(0, 2)}:${time.slice(2, 4)}`
         + ` · ${tail.slice(0, 8)}`;
  }
  return squeeze(run, 28);
}

function liveItem(label, value, sub) {
  const row = node('div', 'live-item');
  row.append(node('span', 'live-label', label), node('b', 'live-value', value));
  if (sub) row.append(node('span', 'live-sub', sub));
  return row;
}

function liveSignal(label, value, tone, sub) {
  const row = node('span', 'live-signal');
  if (tone) row.dataset.tone = tone;
  row.append(node('span', 'live-label', label), node('b', null, value));
  if (sub) row.append(node('span', 'live-sub', sub));
  return row;
}

function renderLive(s) {
  const host = $('#live-card');
  host.replaceChildren();
  const live = s.live;
  if (!live) {
    host.append(node('p', 'empty', '没有当前会话信息。'));
    return;
  }
  const card = node('section', 'card live-card');
  const head = node('header', 'card-head');
  const active = live.sessions.some((row) => row.active);
  let stateLabel = '历史 / 只读';
  let stateTone = 'info';
  if (!s.read_only && !s.watching) {
    stateLabel = '未选择目录';
    stateTone = 'warn';
  } else if (active) {
    stateLabel = '运行中';
    stateTone = 'accent';
  } else if (!s.read_only) {
    stateLabel = '无新数据';
    stateTone = 'warn';
  }
  const pill = node('span', 'pill', stateLabel);
  pill.dataset.tone = stateTone;
  head.append(node('h2', null, '当前会话'), pill);
  card.append(head);

  if (live.warning) {
    const warn = node('div', 'live-warning', live.warning.message);
    warn.dataset.code = live.warning.code;
    warn.setAttribute('role', 'status');
    card.append(warn);
  }

  const build = live.build;
  const grid = node('div', 'live-grid');
  grid.append(
    liveItem('包版本', build ? (build.version || '—') : '未找到 log_header',
      build ? `commit ${build.head ? build.head.slice(0, 12) : '—'} · 构建 ${fmtIso(build.utc, true)}`
            : '导入包含 log_header 的采集后可见'),
    liveItem('运行', shortRun(live.run), live.run || '—'),
    liveItem('进程', live.process ? `PID ${live.process.pid ?? '—'}` : '—',
      live.process ? `${live.process.kind} · ${fmtIso(live.process.utc)}`
                   : '最近记录未带进程身份'),
    liveItem('最近事件', live.last_event ? relTime(live.last_event) : '—',
      live.last_event_utc ? fmtIso(live.last_event_utc, true) : '还没有事件'),
  );
  if (s.shell_desktop) {
    grid.append(liveItem('桌面（Shell）', s.shell_desktop, '重定向桌面已参与采集发现'));
  }
  card.append(grid);

  const sig = node('div', 'live-signals');
  if (live.latest_fps) {
    const fps = Number(live.latest_fps.fps);
    sig.append(liveSignal('最新 FPS', `${fps} FPS`,
      fps < 45 ? 'warn' : 'ok', fmtIso(live.latest_fps.at_utc)));
  }
  if (live.latest_health) {
    const age = live.latest_health.age_ms;
    const gap = live.latest_health.gap_ms;
    sig.append(liveSignal('采集年龄',
      age == null ? '—' : `${age} ms`,
      age != null && age >= 1500 ? 'warn' : 'ok',
      gap == null ? '' : `恢复 gap ${gap} ms`));
  }
  if (live.latest_backlog) {
    const backlog = Number(live.latest_backlog.backlog);
    sig.append(liveSignal('采集积压', num(backlog),
      backlog >= 10000 ? 'warn' : 'ok', fmtIso(live.latest_backlog.at_utc)));
  }
  sig.append(liveSignal('入库记录', num(live.records), null,
    `最后入库 ${live.last_ingest ? relTime(live.last_ingest) : '—'}`));
  card.append(sig);
  host.append(card);
}

async function loadStatus() {
  if (state.inflight.has('status')) return;
  state.inflight.add('status');
  try {
    const payload = await api('/api/status');
    state.status = payload;
    state.last.status = Date.now();
    renderLive(payload);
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
  top.append(badge(tag), node('span', 'row-id', `#${seed.id}`), node('span', 'row-time', relTime(seed.kept_at)));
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

function collectionHref(kind, id) {
  return `#/collections?kind=${kind}${id ? `&id=${encodeURIComponent(id)}` : ''}`;
}

function collectionRange(item) {
  const first = item.first_log_time ? fmtDate(item.first_log_time) : '—';
  const last = item.last_log_time ? fmtDate(item.last_log_time) : '—';
  return `${first} → ${last}`;
}

function collectionTagList(tags) {
  const host = node('span', 'collection-tags');
  for (const [key, count] of Object.entries(tags || {})) {
    if (!count) continue;
    const tag = key === 'unjudged' ? 'pending' : key;
    host.append(badge(tag), node('span', 'collection-count', num(count)));
  }
  return host;
}

function renderCollectionList(payload, kind) {
  const host = $('#collections-list');
  host.replaceChildren();
  const items = payload.items || [];
  if (!items.length) {
    host.append(node('p', 'empty', kind === 'issue'
      ? '还没有可归并的 issue。先让 Agent 判定一些 seed。'
      : '还没有 episode。等监视目录里出现卫戍大局。'));
    return;
  }
  for (const item of items) {
    const a = Object.assign(document.createElement('a'), {
      className: 'collection-row',
      href: collectionHref(kind, item.id),
    });
    if (state.collectionId === item.id) a.setAttribute('aria-current', 'true');
    const top = node('span', 'collection-top');
    if (kind === 'issue') {
      top.append(badge(item.severity || 'pending'),
                 node('span', 'collection-title', item.label || item.rule || '未命名 issue'));
    } else {
      top.append(node('span', 'collection-title', item.label || item.session_key),
                 node('span', 'pill subtle', item.feed ? `feed ${item.feed.slice(0, 8)}` : '未定位 feed'));
    }
    a.append(top);
    if (kind === 'issue' && item.rule) {
      a.append(node('span', 'collection-rule', item.rule));
    }
    const meta = node('span', 'collection-meta');
    if (kind === 'issue') {
      meta.textContent = `${num(item.seed_count)} seed · ${num(item.episode_count)} episode`
        + ` · 待判 ${num(item.pending_count)} · ${collectionRange(item)}`;
    } else {
      meta.textContent = `${num(item.seed_count)} seed · ${num(item.game_count)} game`
        + ` · ${num(item.issue_count)} issue · ${collectionRange(item)}`;
    }
    a.append(meta);
    if (item.tags && typeof item.tags === 'object') {
      a.append(collectionTagList(item.tags));
    }
    host.append(a);
  }
}

function renderCollectionDetail(payload, kind) {
  const host = $('#collections-detail');
  host.replaceChildren();
  if (!payload) {
    host.append(node('p', 'detail-empty', '选择左侧的一项查看成员 seed。'));
    return;
  }
  const item = kind === 'issue' ? payload.issue : payload.episode;
  if (!item) {
    host.append(node('p', 'detail-empty', '这一项已不存在。'));
    return;
  }

  const head = node('header', 'detail-head');
  const titleBox = node('div');
  titleBox.append(node('p', 'eyebrow', kind === 'issue' ? 'Issue · 按 Agent 机理归并' : 'Episode · 卫戍大局'));
  const title = node('h2', 'detail-title');
  const fullLabel = item.label || item.rule || item.session_key || '—';
  title.append(squeeze(fullLabel, 140));
  if (kind === 'issue') title.append(badge(item.severity || 'pending'));
  titleBox.append(title);
  if (fullLabel.length > 140) titleBox.append(node('p', 'detail-note', fullLabel));
  if (kind === 'issue' && item.signature) {
    const signature = typeof item.signature === 'string'
      ? item.signature : JSON.stringify(item.signature);
    titleBox.append(node('p', 'detail-sub', signature));
  } else if (kind === 'episode') {
    titleBox.append(node('p', 'detail-sub', `${item.session_key} · ${item.feed || '未定位 feed'}`));
  }
  head.append(titleBox);
  host.append(head);

  const meta = node('div', 'meta-grid');
  if (kind === 'issue') {
    meta.append(
      metaItem('规则', item.rule || '—'),
      metaItem('seed 数', num(item.seed_count), true),
      metaItem('已判 / 待判', `${num(item.judged_count)} / ${num(item.pending_count)}`, true),
      metaItem('跨 episode', num(item.episode_count), true),
      metaItem('时间范围', collectionRange(item)),
    );
  } else {
    meta.append(
      metaItem('会话', item.session_key || '—'),
      metaItem('feed', item.feed || '未定位'),
      metaItem('seed 数', num(item.seed_count), true),
      metaItem('game 数', num((payload.games || []).length), true),
      metaItem('issue 数', num(item.issue_count), true),
      metaItem('generation', Array.isArray(item.generations) ? item.generations.slice(-8).join(', ') : '—'),
      metaItem('时间范围', collectionRange(item)),
    );
  }
  host.append(meta);

  const relatedKey = kind === 'issue' ? 'episodes' : 'issues';
  const related = payload[relatedKey] || [];
  if (related.length) {
    const card = node('section', 'collection-related');
    card.append(node('h3', null, kind === 'issue' ? '成员 Episode' : '同 Episode 的 Issue'));
    const list = node('div', 'collection-related-list');
    for (const other of related) {
      const targetKind = kind === 'issue' ? 'episode' : 'issue';
      const a = Object.assign(document.createElement('a'), {
        className: 'collection-related-row',
        href: collectionHref(targetKind, other.id),
      });
      if (targetKind === 'issue') {
        a.append(badge(other.severity || 'pending'),
                 node('span', null, other.label || other.rule || '未命名 issue'));
      } else {
        a.append(node('span', null, other.label || other.session_key),
                 node('span', 'collection-count', `${num(other.seed_count)} seed`));
      }
      list.append(a);
    }
    card.append(list);
    host.append(card);
  }

  if (kind === 'episode' && Array.isArray(payload.games) && payload.games.length) {
    const byId = new Map((payload.seeds || []).map((seed) => [seed.id, seed]));
    const games = node('section', 'collection-games');
    games.append(node('h3', null, `Game · 小局（${num(payload.games.length)}）`));
    for (const game of payload.games) {
      const open = state.expandedGames.has(game.id);
      const card = node('section', 'collection-game');
      if (open) card.dataset.open = 'true';
      const toggle = Object.assign(document.createElement('button'), {
        type: 'button', className: 'collection-game-toggle',
      });
      toggle.setAttribute('aria-expanded', String(open));
      toggle.dataset.gameId = String(game.id);
      toggle.append(
        node('span', 'game-chevron', open ? '▾' : '▸'),
        node('span', 'collection-game-title', game.label || 'game 未定位'),
        node('span', 'collection-count', `${num(game.seed_count)} seed`),
        node('span', 'collection-count', `${num(game.issue_count)} issue`),
        node('span', 'collection-game-range', collectionRange(game)),
      );
      const body = node('div', 'collection-game-body');
      body.hidden = !open;
      if (game.tags && typeof game.tags === 'object') body.append(collectionTagList(game.tags));
      const seedList = node('div', 'collection-seed-list');
      for (const seedId of game.seeds || []) {
        const seed = byId.get(seedId);
        if (seed) appendCollectionSeed(seedList, seed);
      }
      body.append(seedList);
      toggle.addEventListener('click', () => {
        if (state.expandedGames.has(game.id)) state.expandedGames.delete(game.id);
        else state.expandedGames.add(game.id);
        state.focusGameId = game.id;
        rerenderCollectionDetail(kind);
      });
      card.append(toggle, body);
      games.append(card);
    }
    host.append(games);
    focusCollectionTarget(host);
    return;
  }

  const members = node('section', 'collection-members');
  members.append(node('h3', null, `成员 Seed（${num((payload.seeds || []).length)}）`));
  const seedList = node('div', 'collection-seed-list');
  for (const seed of payload.seeds || []) appendCollectionSeed(seedList, seed);
  members.append(seedList);
  host.append(members);
  focusCollectionTarget(host);
}

function rerenderCollectionDetail(kind = state.collectionKind) {
  if (!state.collectionDetail) return;
  const host = $('#collections-detail');
  const scrollTop = host.scrollTop;
  renderCollectionDetail(state.collectionDetail, kind);
  host.scrollTop = scrollTop;
}

function focusCollectionTarget(host) {
  if (state.focusSeedId) {
    const row = host.querySelector(`.collection-seed-row[data-seed-id="${state.focusSeedId}"]`);
    state.focusSeedId = null;
    if (row) row.focus();
  } else if (state.focusGameId) {
    const game = host.querySelector(`.collection-game-toggle[data-game-id="${state.focusGameId}"]`);
    state.focusGameId = null;
    if (game) game.focus();
  }
}

function collectionSeedRow(seed) {
  const tag = displayTag(seed);
  const open = state.expandedSeeds.has(seed.id);
  const row = node('div', 'seed-row collection-seed-row');
  row.tabIndex = 0;
  row.setAttribute('role', 'button');
  row.setAttribute('aria-expanded', String(open));
  row.dataset.seedId = String(seed.id);
  if (state.seedId === seed.id || open) row.setAttribute('aria-current', 'true');
  const top = node('span', 'row-top');
  top.append(badge(tag), node('span', 'row-id', `#${seed.id}`),
             node('span', 'row-time', relTime(seed.kept_at)));
  row.append(top, node('span', 'row-rule', seed.rule || '（手动留存）'));
  if (seed.signal) row.append(node('span', 'row-snippet', squeeze(seed.signal, 180)));
  const toggle = () => {
    if (state.expandedSeeds.has(seed.id)) state.expandedSeeds.delete(seed.id);
    else state.expandedSeeds.add(seed.id);
    state.focusSeedId = seed.id;
    rerenderCollectionDetail();
  };
  row.addEventListener('click', toggle);
  row.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      toggle();
    }
  });
  return row;
}

function appendCollectionSeed(seedList, seed) {
  seedList.append(collectionSeedRow(seed));
  if (!state.expandedSeeds.has(seed.id)) return;
  const payload = state.inlineSeeds.get(seed.id) || null;
  seedList.append(inlineSeedCard(seed, payload));
  if (!state.inlineSeeds.has(seed.id)) loadInlineSeed(seed.id);
}

function inlineSeedCard(seed, payload) {
  const card = node('section', 'inline-seed-card');
  card.dataset.seedId = String(seed.id);
  if (payload && payload.error) {
    card.append(node('p', 'inline-loading', `#${seed.id} 读取失败：${payload.error}`));
    return card;
  }
  if (!payload) {
    card.append(node('p', 'inline-loading', `正在读取 #${seed.id} …`));
    return card;
  }
  const detail = payload.seed || seed;
  const head = node('header', 'inline-seed-head');
  const title = node('div', 'inline-seed-title');
  title.append(node('span', 'row-id', `#${detail.id}`), badge(displayTag(detail)),
               node('span', 'collection-count', `${detail.rule || '（手动留存）'} · ${detail.kind || '—'}`));
  const close = Object.assign(document.createElement('button'), {
    type: 'button', className: 'btn subtle', textContent: '收起',
  });
  close.addEventListener('click', (event) => {
    event.stopPropagation();
    state.expandedSeeds.delete(seed.id);
    state.focusSeedId = seed.id;
    rerenderCollectionDetail();
  });
  head.append(title, close);
  card.append(head);

  const meta = node('div', 'inline-seed-meta');
  const partName = detail.part ? String(detail.part).split('/').pop() : '—';
  const partSpan = node('span', null,
    `分片 ${squeeze(partName, 56)} · 行 ${detail.line_no == null ? '—' : detail.line_no}`);
  partSpan.title = partName;
  meta.append(
    partSpan,
    node('span', null, detail.utc || '无事件时间'),
    node('span', null, `留存 ${fmtDate(detail.kept_at)}`),
    node('span', null, fmtBytes(detail.raw_bytes)),
  );
  card.append(meta);
  if (detail.note) card.append(node('p', 'detail-note', detail.note));
  card.append(renderVerdict(payload));

  const groups = payload.groups || {};
  const links = node('div', 'inline-seed-groups');
  if (groups.episode) links.append(inlineGroupLink('episode', groups.episode));
  if (groups.game) links.append(inlineGroupLink('game', groups.game));
  if (groups.issue) links.append(inlineGroupLink('issue', groups.issue));
  if (links.children.length) card.append(links);

  card.append(Object.assign(document.createElement('a'), {
    className: 'inline-seed-open',
    href: `#/seeds/${seed.id}`,
    textContent: '在事件排查中打开完整上下文 →',
  }));
  return card;
}

function inlineGroupLink(kind, item) {
  let href = collectionHref(kind, item.id);
  let label = '';
  if (kind === 'episode') {
    label = `EP · ${item.session_key || item.id}`;
  } else if (kind === 'game') {
    href = collectionHref('episode', item.episode_id);
    label = `GAME · ${item.label || '未定位'}`;
  } else {
    label = `ISSUE · ${item.label || item.rule || '未命名'}`;
  }
  return Object.assign(document.createElement('a'), {
    className: 'inline-group-link', href, textContent: squeeze(label, 48),
  });
}

async function loadInlineSeed(seedId) {
  if (state.inlineLoading.has(seedId)) return;
  state.inlineLoading.add(seedId);
  try {
    const payload = await api(`/api/seeds/${seedId}?before=2&after=2&max_chars=800`);
    state.inlineSeeds.set(seedId, payload);
  } catch (err) {
    state.inlineSeeds.set(seedId, { error: err.message });
  } finally {
    state.inlineLoading.delete(seedId);
  }
  if (state.expandedSeeds.has(seedId) && state.view === 'collections') {
    rerenderCollectionDetail();
  }
}

async function loadCollections(kind, id, { quiet = false } = {}) {
  if (state.inflight.has('collections')) return;
  state.inflight.add('collections');
  try {
    const endpoint = kind === 'issue' ? '/api/issues' : '/api/episodes';
    const list = await api(`${endpoint}?limit=500`);
    state.collections = list;
    state.last.collections = Date.now();
    $('#collections-meta').textContent = `Episode ${num(list.total)} · 更新于 ${fmtClock(Date.now() / 1000)}`;
    $$('#collection-kind button').forEach((button) => {
      button.setAttribute('aria-pressed', String(button.dataset.kind === kind));
    });
    renderCollectionList(list, kind);
    if (id) {
      const detail = await api(`${endpoint}/${encodeURIComponent(id)}`);
      if (state.view === 'collections' && state.collectionKind === kind
          && state.collectionId === id) {
        state.collectionDetail = detail;
        rerenderCollectionDetail(kind);
      }
    } else if (!quiet || !$('#collections-detail').children.length) {
      state.collectionDetail = null;
      renderCollectionDetail(null, kind);
    }
    setConn('live', '实时');
  } catch (err) {
    noteError('读取事件集合', err);
  } finally {
    state.inflight.delete('collections');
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
    head.append(node('span', 'pill subtle', '排队中'));
    section.append(head, node('p', 'pending-note',
      '尚未判定。分析器会按轮询间隔自动取走这一组；长期停留请检查 analysis 配置或 Agent 状态。'));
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
  const idLabel = record.line_no != null && record.line_no !== record.id
    ? `#${record.id} · 行 ${record.line_no}` : `#${record.id}`;
  summary.append(
    node('span', 'rec-head-id', idLabel),
    node('span', 'rec-head-kind', record.kind || '—'),
    Object.assign(node('span', `rec-head-meta${record.verified ? '' : ' rec-bad'}`), {
      textContent: `${record.utc || '无时间'} · ${record.verified ? 'SHA ✓' : 'SHA ✗'}`,
    }),
  );
  const body = node('pre', 'rec-body', record.text);
  rec.append(summary, body);
  return rec;
}

function renderContextTab(d, host) {
  const context = d.context;
  if (!context || !context.records.length) {
    host.append(node('p', 'empty', '没有可用的上下文记录（raw 已过期且没有 kept 副本）。'));
    return;
  }

  if (context.source === 'kept') {
    host.append(node('p', 'notice',
      '原始分片已过期，以下是 kept 中留存的副本：窗口按留存 id 选取，记录仍带原始分片和行号。'));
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
    state.ctx.before = Math.max(0, Math.min(500, Number(before.value) || 40));
    state.ctx.after = Math.max(0, Math.min(500, Number(after.value) || 40));
    state.ctx.maxChars = Number(maxChars.value) || 0;
    loadDetail(state.seedId, { force: true });
  });
  expand.addEventListener('click', () => $$('details.rec', host).forEach((item) => { item.open = true; }));
  collapse.addEventListener('click', () => $$('details.rec', host).forEach((item) => { item.open = false; }));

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
  return [s.id, s.agent_at, s.agent_tag, s.agent_arm, s.resolved, s.agent_keep,
          s.agent_before, s.agent_after, s.agent_confidence,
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
    metaItem('分片 / 行号', seed.part == null ? '—' : `${partName} · 行 ${seed.line_no}`, false, seed.part),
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

  const incidentForm = $('#incident-form');
  incidentForm.addEventListener('submit', (event) => {
    event.preventDefault();
    loadIncident($('#incident-q').value.trim());
  });
  $$('#incident-form [data-query]').forEach((button) => {
    button.addEventListener('click', () => {
      $('#incident-q').value = button.dataset.query;
      loadIncident(button.dataset.query);
    });
  });
  $('#incident-result').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-record]');
    if (!button) return;
    openRecord(button.dataset.record, button.dataset.table || 'raw');
  });

  $('#collection-kind').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-kind]');
    if (!button) return;
    location.hash = `#/collections?kind=${button.dataset.kind}`;
  });

  const captureDialog = $('#capture-dialog');
  $('#capture-select').addEventListener('click', openCaptureDialog);
  $('#capture-close').addEventListener('click', () => captureDialog.close());
  captureDialog.addEventListener('click', (event) => {
    if (event.target === captureDialog) captureDialog.close();
  });
  $('#capture-refresh').addEventListener('click', loadDiscovery);
  $('#capture-add').addEventListener('click', addManualCapture);
  $('#capture-path').addEventListener('keydown', (event) => {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    addManualCapture();
  });
  $('#capture-apply').addEventListener('click', applyCaptures);
  $('#capture-list').addEventListener('change', (event) => {
    const box = event.target.closest('input[data-index]');
    if (!box) return;
    const item = state.captureItems[Number(box.dataset.index)];
    if (item) {
      item.checked = box.checked;
      renderCaptureCount();
    }
  });

  const dialog = $('#record-dialog');
  $('#record-close').addEventListener('click', () => dialog.close());
  dialog.addEventListener('click', (event) => {
    if (event.target === dialog) dialog.close();
  });

  document.addEventListener('visibilitychange', () => {
    if (document.hidden) setConn('paused', '已暂停');
    else {
      setConn('live', '实时');
      renderRoute();
    }
  });
}

/* ------------------------------------------------------------ incident */

const VERDICT_META = {
  freeze:        { label: '游戏停帧已证实', tone: 'danger' },
  'low-fps':     { label: '持续低帧已证实', tone: 'warn' },
  'capture-stale': { label: '采集过期已证实', tone: 'info' },
  insufficient:  { label: '证据不足', tone: null },
};
const SOURCE_LABEL = {
  round: '按回合定位', anomaly: '按异常定位', explicit: '指定时间范围',
  recent: '最近 5 分钟', empty: '空库',
};

function statChip(label, value) {
  const chip = node('span', 'stat-chip');
  chip.append(node('span', null, label), node('b', null, value));
  return chip;
}

function rawLinks(ids, table = 'raw', limit = 4) {
  const wrap = node('span', 'raw-links');
  const list = ids || [];
  for (const id of list.slice(0, limit)) {
    const button = Object.assign(document.createElement('button'), {
      type: 'button', className: 'raw-link', textContent: `#${id}`,
      title: '查看这条原始记录',
    });
    button.dataset.record = id;
    button.dataset.table = table;
    wrap.append(button);
  }
  if (list.length > limit) wrap.append(node('span', 'raw-more', `+${list.length - limit}`));
  return wrap;
}

function dataTable(headers, rows) {
  const table = node('table', 'table');
  const thead = document.createElement('thead');
  const headRow = document.createElement('tr');
  for (const label of headers) headRow.append(node('th', null, label));
  thead.append(headRow);
  const tbody = document.createElement('tbody');
  for (const cells of rows) {
    const tr = document.createElement('tr');
    for (const cell of cells) {
      const td = document.createElement('td');
      if (cell instanceof Node) td.append(cell);
      else td.textContent = cell == null ? '—' : String(cell);
      tr.append(td);
    }
    tbody.append(tr);
  }
  table.append(thead, tbody);
  return table;
}

function incidentCard(title, count, body) {
  const card = node('section', 'card incident-block');
  const head = node('header', 'card-head');
  const h = node('h2', null, title);
  head.append(h);
  if (count != null) head.append(node('span', 'pill subtle', String(count)));
  card.append(head, body);
  return card;
}

function renderIncident(data) {
  state.incident = data;
  const host = $('#incident-result');
  host.replaceChildren();
  const summary = data.summary;
  const meta = $('#incident-meta');
  if (!summary) {
    $('#incident-meta').textContent = '';
    const card = node('section', 'card incident-block');
    card.append(node('h2', null, '无法定位'));
    const list = node('ul', 'gap-list');
    for (const gap of data.gaps || ['没有可用的排查结果。']) {
      list.append(node('li', null, gap));
    }
    card.append(list);
    host.append(card);
    return;
  }

  const win = data.window || {};
  meta.textContent = `更新于 ${fmtClock(Date.now() / 1000)} · ${num(summary.records)} 条记录`
    + (summary.table === 'kept' ? ' · raw 已过期，使用留存副本' : '');

  const metaInfo = VERDICT_META[summary.verdict] || VERDICT_META.insufficient;
  const verdict = node('section', 'card incident-verdict');
  verdict.dataset.verdict = summary.verdict;
  const row = node('div', 'verdict-row');
  const badgeNode = node('span', 'verdict-badge', metaInfo.label);
  if (metaInfo.tone) badgeNode.dataset.tone = metaInfo.tone;
  row.append(badgeNode, node('h2', null, summary.headline || ''));
  verdict.append(row);
  verdict.append(node('p', 'verdict-meta',
    `事件窗口 ${fmtIso(win.since_utc, true)} – ${fmtIso(win.until_utc, true)}`
    + ` · ${SOURCE_LABEL[win.source] || win.source || '—'}`
    + ` · ${num(summary.records)} 条记录`));
  const chips = node('div', 'verdict-chips');
  chips.append(
    statChip('持续低帧', `${num(summary.low_fps_windows)} 段`),
    statChip('低于 30 FPS', `${num(summary.low_fps_below_30_seconds)} 秒`),
    statChip('单秒回落', `${num(summary.transient_dips)} 段`),
    statChip('帧停', `${num(summary.frame_stalls)}`),
    statChip('采集过期', `${num(summary.stale_pairs)} 对`),
    statChip('最大 gap', summary.max_gap_ms ? `${num(summary.max_gap_ms)} ms` : '—'),
    statChip('最大积压', summary.max_backlog == null ? '—' : num(summary.max_backlog)),
  );
  verdict.append(chips);
  host.append(verdict);

  const sustained = (data.fps_windows || []).filter((item) => item.sustained);
  if (sustained.length) {
    const rows = sustained.map((item) => [
      `${fmtIso(item.start_utc)} – ${fmtIso(item.end_utc)}`,
      `${item.seconds} 秒`,
      `${item.min_fps}`,
      `${item.median_fps}`,
      `${item.below_30 || 0} 秒`,
      rawLinks(item.raw_ids),
    ]);
    host.append(incidentCard('持续低帧窗口', `${sustained.length} 段`,
      dataTable(['时间', '时长', '最低 FPS', '中位 FPS', '低于 30', '原始记录'], rows)));
  }

  const transient = (data.fps_windows || []).filter((item) => !item.sustained);
  if (transient.length) {
    const fold = document.createElement('details');
    fold.className = 'card incident-block';
    const summaryNode = document.createElement('summary');
    summaryNode.textContent = `普通回落 ${transient.length} 段（单秒或接近正常，未升级为异常窗口）`;
    fold.append(summaryNode);
    const rows = transient.map((item) => [
      `${fmtIso(item.start_utc)} – ${fmtIso(item.end_utc)}`,
      `${item.seconds} 秒`,
      `${item.min_fps}`,
      rawLinks(item.raw_ids, 'raw', 3),
    ]);
    fold.append(dataTable(['时间', '时长', '最低 FPS', '原始记录'], rows));
    host.append(fold);
  }

  if ((data.frame_stalls || []).length) {
    const rows = data.frame_stalls.map((item) => [
      `${fmtIso(item.start_utc)} – ${fmtIso(item.end_utc)}`,
      `frame ${item.frame}`,
      `${item.duration_seconds} 秒`,
      `${item.samples}`,
      item.fps_overlap ? '是' : '否',
      rawLinks(item.raw_ids),
    ]);
    host.append(incidentCard('采样帧停住', `${data.frame_stalls.length} 段`,
      dataTable(['时间', '帧号', '时长', '样本', '与低帧同窗', '原始记录'], rows)));
  }

  if ((data.health_pairs || []).length) {
    const rows = data.health_pairs.map((item) => [
      `${fmtIso(item.start_utc)} → ${item.end_utc ? fmtIso(item.end_utc) : '未恢复'}`,
      `${item.max_age_ms} ms`,
      item.gap_ms == null ? '—' : `${item.gap_ms} ms`,
      item.retry_count == null ? '—' : String(item.retry_count),
      rawLinks([item.stale_id, item.recovered_id].filter((id) => id != null)),
    ]);
    host.append(incidentCard('采集样本过期', `${data.health_pairs.length} 对`,
      dataTable(['过期 → 恢复', '最大 age', '恢复 gap', '重试', '原始记录'], rows)));
  }

  if ((data.pressure || []).length) {
    const spikes = data.pressure;
    const rows = spikes.slice(0, 20).map((item) => [
      fmtIso(item.at_utc),
      num(item.backlog),
      item.failure_code == null ? '—' : String(item.failure_code),
      rawLinks([item.id]),
    ]);
    const body = dataTable(['时间', '积压边界', 'failure_code', '原始记录'], rows);
    if (spikes.length > 20) body.append(node('p', 'list-meta', `另有 ${spikes.length - 20} 条，用 CLI --json 查看。`));
    host.append(incidentCard('采集积压', `${spikes.length} 条`, body));
  }

  if ((data.timeline || []).length) {
    const list = node('div', 'timeline');
    for (const item of data.timeline.slice(0, 300)) {
      const row = node('div', 'timeline-row');
      row.dataset.kind = item.kind || '';
      row.append(
        node('time', 'timeline-time', fmtIso(item.at_utc)),
        node('span', 'timeline-kind', item.kind || '—'),
        node('span', 'timeline-summary', item.summary || ''),
      );
      if (item.id != null) row.append(rawLinks([item.id], item.table || 'raw', 1));
      list.append(row);
    }
    if (data.timeline.length > 300) {
      list.append(node('p', 'list-meta', `另有 ${data.timeline.length - 300} 条，用 CLI --json 查看完整时间线。`));
    }
    host.append(incidentCard('事件时间线', `${data.timeline.length} 条`, list));
  }

  if ((data.gaps || []).length) {
    const list = node('ul', 'gap-list');
    for (const gap of data.gaps) list.append(node('li', null, gap));
    host.append(incidentCard('证据缺口', null, list));
  }
}

function setIncidentHash(query) {
  const next = '#/incident' + (query ? `?q=${encodeURIComponent(query)}` : '');
  if (location.hash !== next) history.replaceState(null, '', next);
}

async function loadIncident(query) {
  if (state.incidentBusy) return;
  state.incidentBusy = true;
  state.incidentQuery = query;
  setIncidentHash(query);
  $('#incident-meta').textContent = '正在按事件时间排查…';
  try {
    const params = new URLSearchParams();
    if (query) params.set('q', query);
    const data = await api(`/api/incident?${params}`);
    renderIncident(data);
    setConn('live', '实时');
  } catch (err) {
    noteError('事件排查', err);
  } finally {
    state.incidentBusy = false;
  }
}

async function openRecord(id, table = 'raw') {
  const dialog = $('#record-dialog');
  $('#record-title').textContent = `原始记录 #${id}`;
  $('#record-meta').textContent = '加载中…';
  $('#record-text').textContent = '';
  if (!dialog.open) dialog.showModal();
  try {
    const rec = await api(`/api/records/${id}?table=${encodeURIComponent(table)}`);
    $('#record-title').textContent = `原始记录 #${id} · ${rec.kind || '—'}`;
    const where = `${rec.part_name || rec.part || '—'}:${rec.line_no ?? '—'}`;
    $('#record-meta').textContent = `${where} · SHA ${rec.sha ? rec.sha.slice(0, 12) : '—'}`
      + ` · ${rec.verified ? '校验通过' : '校验失败'}`;
    $('#record-text').textContent = rec.text || '';
  } catch (err) {
    $('#record-meta').textContent = `读取失败：${err.message}`;
  }
}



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
  } else if (state.view === 'collections') {
    if (now - state.last.collections >= 6000) {
      loadCollections(state.collectionKind, state.collectionId, { quiet: true });
    }
  }
}

window.addEventListener('hashchange', renderRoute);
window.addEventListener('DOMContentLoaded', () => {
  bindInputs();
  renderRoute();
  setInterval(tick, 1000);
});
