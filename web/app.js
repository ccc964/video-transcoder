/* ==========================================================================
   前端逻辑：每秒拉一次全量快照渲染。无框架，纯 DOM。
   ========================================================================== */

const S = {
  data: null,          // 最近一次 state()
  selected: null,      // 当前选中的主播 id
  logOpen: false,
  busy: false,
};

const $ = (id) => document.getElementById(id);

/* ---------------- 工具 ---------------- */

const fmtSize = (b) => {
  if (!b || b < 1) return '0 B';
  const u = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0, n = b;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return (n >= 100 ? n.toFixed(0) : n.toFixed(n >= 10 ? 1 : 2)) + ' ' + u[i];
};

const fmtDisk = (b) => (b / 1024 / 1024 / 1024).toFixed(0) + ' GB';

const fmtDate = (ts) => {
  const d = new Date(ts * 1000);
  const hh = String(d.getHours()).padStart(2, '0');
  const mm = String(d.getMinutes()).padStart(2, '0');
  return `${hh}:${mm}`;
};

const esc = (s) => String(s ?? '').replace(/[&<>"']/g,
  (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

const STATE_TEXT = {
  watching: '等待开播',
  live: '刚开播',
  recording: '录制中',
  stopping: '正在收尾',
  error: '出错',
  idle: '未开始',
  off: '已停止',
};

const DOT_CLASS = {
  recording: 'dot-rec',
  live: 'dot-rec',
  stopping: 'dot-wait',
  watching: 'dot-wait',
  error: 'dot-err',
  idle: 'dot-off',
  off: 'dot-off',
};

/* ---------------- 渲染 ---------------- */

function renderSidebar(list) {
  const box = $('channels');
  if (!list.length) {
    box.innerHTML = `<div class="empty-hint">还没有主播<br><span>点下面「添加主播」开始</span></div>`;
    return;
  }
  box.innerHTML = list.map((c) => {
    const active = c.id === S.selected ? ' is-active' : '';
    const rec = c.state === 'recording' ? ' is-recording' : '';
    const st = c.state === 'recording'
      ? `录制中 ${c.elapsed || '00:00:00'}`
      : (c.state === 'stopping' ? '正在收尾封装'
        : (c.state === 'off' && c.today_count ? `已下播 · 今天 ${c.today_count} 场`
          : (c.error && c.state === 'error' ? '出错' : STATE_TEXT[c.state] || '')));
    return `
      <div class="channel${active}${rec}" data-id="${c.id}">
        <div class="avatar" style="${avatarStyle(c.name)}">${esc(c.name.slice(0, 1))}</div>
        <div class="ch-meta">
          <div class="ch-name">${esc(c.name)}</div>
          <div class="ch-state"><i class="dot ${DOT_CLASS[c.state] || 'dot-off'}"></i>${esc(st)}</div>
        </div>
      </div>`;
  }).join('');
  box.querySelectorAll('.channel').forEach((el) => {
    el.onclick = () => { S.selected = el.dataset.id; render(S.data); };
  });
}

const AV_COLORS = [
  ['#4a8fd4', '#2f6fbe'], ['#b0885a', '#8d6741'], ['#6f8f6a', '#4f6b4b'],
  ['#a06b8e', '#7d4d6c'], ['#5f7fa8', '#3f5d84'], ['#b5763f', '#8e5828'],
];
function avatarStyle(name) {
  let h = 0;
  for (const ch of name) h = (h * 31 + ch.charCodeAt(0)) % 997;
  const [a, b] = AV_COLORS[h % AV_COLORS.length];
  return `background:linear-gradient(140deg,${a},${b})`;
}

function renderSideFoot(disk) {
  const total = disk.total || 1;
  const usedPct = Math.min(100, Math.round(((total - disk.free) / total) * 100));
  $('sidefoot').innerHTML = `
    <div class="env"><i class="dot ${S.envOk ? 'dot-ok' : 'dot-off'}"></i>
      <span>${S.envOk ? 'ffmpeg ' + esc(S.envVer || '就绪') : 'ffmpeg 未找到'}</span></div>
    <div class="disk">
      <div class="disk-bar"><span style="width:${usedPct}%"></span></div>
      <span>剩余 ${fmtDisk(disk.free || 0)} / 共 ${fmtDisk(total)}</span>
    </div>`;
}

function renderTopbar(ch) {
  const bar = $('topbar');
  if (!ch) {
    bar.innerHTML = `<div class="topbar-left"><h1>直播录制台</h1></div>`;
    return;
  }
  const live = ['recording', 'live'].includes(ch.state);
  bar.innerHTML = `
    <div class="topbar-left">
      <h1>${esc(ch.name)}</h1>
      ${live ? '<span class="tag tag-live">抖音直播</span>' : ''}
    </div>
    <div class="topbar-right">
      <button class="icon-btn" id="btnDir" title="打开保存目录">
        <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
          <path d="M1.8 4.2h4.1l1.3 1.6h7v6.4a1 1 0 0 1-1 1H1.8a1 1 0 0 1-1-1V4.2Z"
                stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/></svg>
      </button>
      <button class="icon-btn" id="btnSet" title="设置">
        <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
          <circle cx="8" cy="8" r="2.4" stroke="currentColor" stroke-width="1.4"/>
          <path d="M8 1.6v1.8M8 12.6v1.8M14.4 8h-1.8M3.4 8H1.6M12.5 3.5l-1.3 1.3M4.8 11.2l-1.3 1.3M12.5 12.5l-1.3-1.3M4.8 4.8 3.5 3.5"
                stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/></svg>
      </button>
    </div>`;
  $('btnDir').onclick = () => api('open_outdir');
  $('btnSet').onclick = openSettings;
}

function heroHTML(ch) {
  const rec = ch.state === 'recording';
  const stopping = ch.state === 'stopping';
  const live = rec || ch.state === 'live' || stopping;
  const title = ch.title
    || (live ? '正在直播' : (ch.state === 'idle' ? '还没有开始守播' : '未开播'));
  const btn = stopping
    ? `<button class="btn btn-ghost" disabled>正在收尾封装…</button>`
    : (live
      ? `<button class="btn btn-danger" onclick="stopCh('${ch.id}')">
           <svg width="12" height="12" viewBox="0 0 12 12"><rect x="1.5" y="1.5" width="9" height="9" rx="2" fill="currentColor"/></svg>
           停止守播</button>`
      : `<button class="btn btn-primary" onclick="startCh('${ch.id}')">
           <svg width="11" height="11" viewBox="0 0 11 11"><path d="M2.5 1.4 9 5.5 2.5 9.6V1.4Z" fill="currentColor"/></svg>
           开始守播</button>`);
  const badge = rec
    ? `<span class="rec-badge"><i></i>录制中</span><span class="hero-time">${esc(ch.elapsed || '00:00:00')}</span>`
    : (stopping
      ? `<span class="wait-badge"><i></i>正在收尾封装</span><span class="hero-time">${esc(ch.elapsed || '')}</span>`
      : (ch.state === 'watching'
        ? `<span class="wait-badge"><i></i>等待开播</span>`
        : (ch.state === 'error'
          ? `<span class="err-badge">${esc(ch.error || '出错')}</span>`
          : `<span class="wait-badge is-off"><i></i>${esc(STATE_TEXT[ch.state] || '未开始')}</span>`)));
  return `
    <section class="hero-card${rec ? ' is-recording' : ''}">
      <div class="hero-glow"></div>
      <div class="hero-body">
        <div class="hero-status">${badge}</div>
        <div class="hero-title">${esc(title)}</div>
        <div class="hero-meta">
          ${ch.quality ? `<span>${esc(ch.quality)}</span>` : ''}
          ${ch.quality && ch.note ? '<span class="sep">·</span>' : ''}
          ${ch.note ? `<span>${esc(ch.note)}</span>` : ''}
          ${!ch.quality && !ch.note ? '<span>开播后自动开录，下播自动收尾</span>' : ''}
        </div>
      </div>
      <div class="hero-actions">${btn}</div>
    </section>`;
}

function statsHTML(ch) {
  return `
    <section class="stats">
      <div class="stat">
        <div class="stat-label">今天场次</div>
        <div class="stat-value">${ch.today_count}<span class="unit">场</span></div>
      </div>
      <div class="stat">
        <div class="stat-label">今日占用</div>
        <div class="stat-value">${fmtSize(ch.today_size).split(' ')[0]}<span class="unit">${fmtSize(ch.today_size).split(' ')[1] || ''}</span></div>
      </div>
      <div class="stat">
        <div class="stat-label">累计占用</div>
        <div class="stat-value">${fmtSize(ch.total_size).split(' ')[0]}<span class="unit">${fmtSize(ch.total_size).split(' ')[1] || ''}</span></div>
      </div>
    </section>`;
}

function filesHTML(files) {
  if (!files.length) {
    return `<section class="panel"><div class="panel-head"><h2>录制文件</h2></div>
      <div class="empty-block">还没有录制文件</div></section>`;
  }
  return `
    <section class="panel">
      <div class="panel-head">
        <h2>录制文件</h2>
        <button class="link-btn" onclick="api('open_outdir')">打开目录</button>
      </div>
      <div class="file-list">
        ${files.map((f) => `
          <div class="file-row">
            <div class="file-icon">MP4</div>
            <div class="file-main">
              <div class="file-name">${esc(f.name)}</div>
              <div class="file-sub">${fmtDate(f.mtime)} 录制</div>
            </div>
            <div class="file-size">${fmtSize(f.size)}</div>
            <button class="row-btn" data-path="${esc(f.path)}">定位</button>
          </div>`).join('')}
      </div>
    </section>`;
}

function transcriptHTML(data) {
  const st = data.tr_state || 'off';
  if (st === 'off') return '';
  const lines = data.transcript || [];
  let body;
  if (st === 'loading') {
    body = `<div class="tr-hint">模型加载中…（首次约 10 秒）</div>`;
  } else if (st === 'failed') {
    body = `<div class="tr-hint is-err">转写引擎不可用，见日志</div>`;
  } else if (lines.length) {
    const last = lines.length - 1;
    body = lines.slice(-6).map((l, i) => {
      const cls = i === Math.min(5, last) ? ' is-now' : '';
      return `<div class="tr-line${cls}"><span class="tr-time">${fmtClock(l.t)}</span>${esc(l.text)}</div>`;
    }).join('');
  } else {
    body = `<div class="tr-hint">开始录制后，这里会边录边出文字</div>`;
  }
  return `
    <section class="panel">
      <div class="panel-head">
        <h2>实时转写</h2>
        <span class="panel-hint">${st === 'ready' ? 'Whisper large-v3 · 走显卡' : ''}</span>
      </div>
      <div class="transcript">${body}</div>
    </section>`;
}

const fmtClock = (s) => {
  s = Math.max(0, Math.floor(s || 0));
  return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
};

function renderMain(ch) {
  const box = $('scroll');
  if (!ch) {
    box.innerHTML = `
      <div class="welcome">
        <div class="welcome-icon">茶</div>
        <h2>先添加一个主播</h2>
        <p>粘贴直播间链接或抖音号，工具会自动盯着——开播就录，下播自动收尾。</p>
        <button class="btn btn-primary" onclick="openModal()">添加主播</button>
      </div>`;
    return;
  }
  const files = (S.data?.files || []).filter((f) => f.id === ch.id);
  box.innerHTML = heroHTML(ch) + statsHTML(ch)
    + transcriptHTML(S.data || {}) + filesHTML(files);
  box.querySelectorAll('.row-btn').forEach((b) => {
    b.onclick = () => api('reveal', b.dataset.path);
  });
}

function renderLogs(logs) {
  const last = logs[logs.length - 1];
  $('logLast').textContent = last ? `${last.t} ${last.text}` : '就绪';
  if (!S.logOpen) return;
  const panel = $('logPanel');
  panel.innerHTML = logs.slice(-120).map((l) =>
    `<div class="log-line lv-${l.level}"><span class="log-t">${l.t}</span>${
      l.who ? `<span class="log-who">${esc(l.who)}</span>` : ''}${esc(l.text)}</div>`).join('');
  panel.scrollTop = panel.scrollHeight;
}

/* ---------------- 数据 ---------------- */

function render(data) {
  if (!data) return;
  S.data = data;
  const list = data.channels || [];
  if (!S.selected || !list.find((c) => c.id === S.selected)) {
    S.selected = list.length ? list[0].id : null;
  }
  const ch = list.find((c) => c.id === S.selected);
  renderSidebar(list);
  renderSideFoot(data.disk || {});
  renderTopbar(ch);
  renderMain(ch);
  renderLogs(data.logs || []);
}

async function poll() {
  try {
    const data = await window.pywebview.api.state();
    render(data);
  } catch (e) { /* 窗口还没就绪 */ }
}

/* ---------------- 动作 ---------------- */

async function api(fn, ...args) {
  try {
    const r = await window.pywebview.api[fn](...args);
    await poll();
    return r;
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

async function startCh(id) { await api('start', id); }
async function stopCh(id) { await api('stop', id); }

/* ---------------- 弹窗 ---------------- */

function openModal() {
  $('mask').classList.add('is-open');
  $('modalInput').value = '';
  $('modalErr').textContent = '';
  setTimeout(() => $('modalInput').focus(), 50);
}

function closeModal() { $('mask').classList.remove('is-open'); }

/* ---------------- 设置 ---------------- */

async function openSettings() {
  const env = await window.pywebview.api.env();
  $('setOutdir').value = env.outdir || '';
  $('setInterval').value = env.interval || 30;
  $('setTr').checked = !!env.transcribe;
  $('setMask').classList.add('is-open');
}

function closeSettings() { $('setMask').classList.remove('is-open'); }

async function applySettings() {
  const iv = parseInt($('setInterval').value, 10);
  if (iv >= 10 && iv <= 600) await api('set_option', 'interval', iv);
  await api('set_option', 'transcribe', $('setTr').checked);
  await poll();
}

async function submitModal() {
  const v = $('modalInput').value.trim();
  if (!v) { $('modalErr').textContent = '请先填内容'; return; }
  const ok = $('modalOk');
  ok.textContent = '解析中…';
  ok.disabled = true;
  const r = await api('add_channel', v);
  ok.textContent = '添加';
  ok.disabled = false;
  if (r && r.ok) {
    S.selected = r.id;
    closeModal();
  } else {
    $('modalErr').textContent = (r && r.error) || '添加失败';
  }
}

/* ---------------- 启动 ---------------- */

function bind() {
  $('btnAdd').onclick = openModal;
  $('modalCancel').onclick = closeModal;
  $('modalOk').onclick = submitModal;
  $('modalInput').onkeydown = (e) => { if (e.key === 'Enter') submitModal(); };
  $('mask').onclick = (e) => { if (e.target === $('mask')) closeModal(); };
  $('setClose').onclick = async () => { await applySettings(); closeSettings(); };
  $('setPick').onclick = async () => {
    const r = await api('pick_outdir');
    if (r && r.ok) $('setOutdir').value = r.path;
  };
  $('setMask').onclick = (e) => { if (e.target === $('setMask')) closeSettings(); };
  $('setTr').onchange = () => api('set_option', 'transcribe', $('setTr').checked);
  $('logToggle').onclick = () => {
    S.logOpen = !S.logOpen;
    $('logPanel').classList.toggle('is-open', S.logOpen);
    $('logCaret').style.transform = S.logOpen ? 'rotate(180deg)' : '';
    renderLogs(S.data?.logs || []);
  };
}

window.addEventListener('pywebviewready', async () => {
  bind();
  const env = await window.pywebview.api.env();
  S.envOk = env.ok;
  S.envVer = env.version;
  await poll();
  setInterval(poll, 1000);
});
