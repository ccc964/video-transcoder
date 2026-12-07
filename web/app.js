/* ==========================================================================
   前端逻辑：每秒拉一次全量快照渲染。无框架，纯 DOM。
   ========================================================================== */

const S = {
  data: null,          // 最近一次 state()
  selected: null,      // 当前选中的主播 id
  view: 'channel',     // channel（主播面板） | transcode（视频处理） | library（视频管理）
  logOpen: false,
  busy: false,
  env: null,           // 最近一次 env()
  engines: null,       // 最近一次引擎探测结果
  installing: false,   // 一键搭建进行中
  lib: {               // 视频管理（独立文件库）
    root: '',          // 管理的目录，空 = 用录制保存目录
    files: [],
    sel: new Set(),    // 勾选的文件路径
    query: '',
    sort: 'new',
    loaded: false,
  },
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
        ${c.avatar
          ? `<img class="avatar-img" src="${c.avatar}" alt="">`
          : `<div class="avatar" style="${avatarStyle(c.name)}">${esc(c.name.slice(0, 1))}</div>`}
        <div class="ch-meta">
          <div class="ch-name">${esc(c.name)}</div>
          <div class="ch-state"><i class="dot ${DOT_CLASS[c.state] || 'dot-off'}"></i>${esc(st)}</div>
        </div>
      </div>`;
  }).join('');
  box.querySelectorAll('.channel').forEach((el) => {
    el.onclick = () => { S.selected = el.dataset.id; S.view = 'channel'; render(S.data); };
    // 右键：弹菜单。不走整树重渲染，只改高亮，避免菜单打开时列表闪一下
    el.oncontextmenu = (e) => {
      e.preventDefault();
      e.stopPropagation();
      const id = el.dataset.id;
      const nameEl = el.querySelector('.ch-name');
      box.querySelectorAll('.channel').forEach((x) => {
        x.classList.toggle('is-active', x.dataset.id === id);
      });
      S.selected = id;
      openCtxMenu(id, nameEl ? nameEl.textContent : '', e.clientX, e.clientY);
    };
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

function renderTopbar(ch, view) {
  const bar = $('topbar');
  // 设置用「滑杆」而不是齿轮：手写的齿轮 8 条放射线，缩到 16px 就是一朵雪花
  const setBtn = `
      <button class="icon-btn" id="btnSet" title="设置">
        <svg width="16" height="16" viewBox="0 0 16 16" fill="none"
             stroke="currentColor" stroke-width="1.5" stroke-linecap="round">
          <path d="M2.6 5h3.1M9.2 5h4.2"/>
          <circle cx="7.4" cy="5" r="1.7" fill="currentColor" stroke="none"/>
          <path d="M2.6 11h5.7M11.8 11h1.6"/>
          <circle cx="10" cy="11" r="1.7" fill="currentColor" stroke="none"/>
        </svg>
      </button>`;
  if (view === 'transcode' || view === 'library') {
    const title = view === 'library' ? '视频管理' : '视频处理';
    bar.innerHTML = `
      <div class="topbar-left"><h1>${title}</h1></div>
      <div class="topbar-right">
        ${view === 'library' ? `
        <button class="icon-btn" id="btnLibDir" title="打开当前目录">
          <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
            <path d="M1.8 4.2h4.1l1.3 1.6h7v6.4a1 1 0 0 1-1 1H1.8a1 1 0 0 1-1-1V4.2Z"
                  stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/></svg>
        </button>` : ''}
        ${setBtn}
      </div>`;
    const elDir = $('btnLibDir');
    if (elDir) elDir.onclick = () => api('reveal', S.lib.root || '');
    $('btnSet').onclick = openSettings;
    return;
  }
  if (!ch) {
    bar.innerHTML = `
      <div class="topbar-left"><h1>直播录制台</h1></div>
      <div class="topbar-right">${setBtn}</div>`;
    $('btnSet').onclick = openSettings;
    return;
  }
  const live = ['recording', 'live'].includes(ch.state);
  bar.innerHTML = `
    <div class="topbar-left">
      <h1>${esc(ch.name)}</h1>
      ${live ? '<span class="tag tag-live">抖音直播</span>' : ''}
    </div>
    <div class="topbar-right">
      <button class="icon-btn" id="btnStream" title="复制推流地址（转播用）">
        <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
          <path d="M6.2 9.8a2.8 2.8 0 0 0 4 0l2-2a2.8 2.8 0 0 0-4-4l-1 1"
                stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/>
          <path d="M9.8 6.2a2.8 2.8 0 0 0-4 0l-2 2a2.8 2.8 0 0 0 4 4l1-1"
                stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/></svg>
      </button>
      <button class="icon-btn" id="btnDir" title="打开保存目录">
        <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
          <path d="M1.8 4.2h4.1l1.3 1.6h7v6.4a1 1 0 0 1-1 1H1.8a1 1 0 0 1-1-1V4.2Z"
                stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/></svg>
      </button>
      ${setBtn}
    </div>`;
  $('btnDir').onclick = () => api('open_outdir');
  $('btnStream').onclick = () => openStreams(ch.id);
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
  // 引擎标签跟实际用的走 —— 以前这里写死「Whisper large-v3 · 走显卡」，
  // 可用户明明选的是 Qwen3，标签是错的
  const eng = data.tr_engine || {};
  const engTxt = [eng.label, eng.device].filter(Boolean).join(' · ');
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
        <span class="panel-hint">${st === 'ready' ? esc(engTxt) : ''}</span>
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
        <div class="welcome-icon">
          <svg viewBox="0 0 64 64" width="64" height="64" fill="none">
            <rect width="64" height="64" rx="18" fill="#1a1a1d"/>
            <circle cx="27" cy="25" r="8.4" fill="#ffffff"/>
            <path d="M12.5 49.5c0-8.4 6.5-13.2 14.5-13.2s14.5 4.8 14.5 13.2"
                  fill="#ffffff"/>
            <circle cx="46" cy="45.5" r="7.4" fill="#ff3b30"
                    stroke="#1a1a1d" stroke-width="3.2"/>
          </svg>
        </div>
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
  // 换视图时必须把内容区清空、各视图的签名守卫也要重置。
  // 否则 renderMain 覆盖掉 #scroll 之后，renderTranscode 会因为签名没变
  // 而跳过重建 —— 结果标题写着「视频处理」，内容却还是主播面板。
  const box = $('scroll');
  if (S.lastView !== S.view) {
    S.lastView = S.view;
    box.innerHTML = '';
    box.dataset.vpSig = '';
    box.dataset.libSig = '';
  }
  renderSidebar(list);
  renderSideFoot(data.disk || {});
  syncNav();
  if (S.view === 'transcode') {
    renderTopbar(null, 'transcode');
    renderTranscode(data.transcode || {});
  } else if (S.view === 'library') {
    renderTopbar(null, 'library');
    renderLibrary();
  } else {
    renderTopbar(ch);
    renderMain(ch);
  }
  renderLogs(data.logs || []);
  updateInstallUI(data.install || {});
}

/* 侧栏高亮跟着当前视图走 */
function syncNav() {
  $('navTranscode').classList.toggle('is-on', S.view === 'transcode');
  $('navLibrary').classList.toggle('is-on', S.view === 'library');
}

async function poll() {
  try {
    const data = await window.pywebview.api.state();
    render(data);
  } catch (e) { /* 窗口还没就绪 */ }
}

/* ---------------- 视频处理视图（转码 + 转写） ---------------- */

const MODES = [
  ['copy', '无损转封装', '只换容器，不重编码，最快'],
  ['h264', 'H.264 重编码', '兼容性最好'],
  ['h265', 'H.265 重编码', '体积更小，老设备可能不支持'],
];

function renderTranscode(tc) {
  const box = $('scroll');
  // 轮询每秒都会调 render()。若每次都重建 DOM，用户点开下拉菜单的瞬间
  // 节点就被换掉了，菜单立刻收起 —— 看起来就是「点击自动跳没」。
  // 内容没变就跳过重建，交互控件（尤其 select）才留得住。
  //
  // 签名里刻意不含 prog：处理任务时进度每秒都在变，带上它就会每秒重建，
  // 下拉框照样会被打断。进度条单独更新（见 updateTcProg）。
  const sig = JSON.stringify([tc.mode, tc.running, tc.files, tc.opts]);
  if (box.dataset.vpSig === sig) {
    updateTcProg(tc);
    return;
  }
  box.dataset.vpSig = sig;
  const files = tc.files || [];
  const prog = tc.prog || { pct: 0, done: 0, total: 0, current: '' };
  const opts = tc.opts || {};
  const running = !!tc.running;
  const mode = tc.mode || 'transcode';

  const seg = `
    <div class="seg-switch">
      <button class="seg${mode === 'transcode' ? ' is-on' : ''}" data-m="transcode"
              ${running ? 'disabled' : ''}>转码</button>
      <button class="seg${mode === 'transcribe' ? ' is-on' : ''}" data-m="transcribe"
              ${running ? 'disabled' : ''}>转写</button>
    </div>`;

  const settings = mode === 'transcode' ? `
    <section class="panel">
      <div class="panel-head"><h2>转码方式</h2></div>
      <div class="mode-grid">${MODES.map(([k, name, hint]) => `
        <button class="mode-card${k === opts.mode ? ' is-on' : ''}" data-mode="${k}"
                ${running ? 'disabled' : ''}>
          <span class="mode-name">${name}</span>
          <span class="mode-hint">${hint}</span>
        </button>`).join('')}</div>
      <div class="tc-opts">
        <label class="tc-opt">
          <span>输出格式</span>
          <select id="tcFmt" ${running ? 'disabled' : ''}>
            ${['mp4', 'mkv', 'mov'].map((f) =>
              `<option value="${f}"${f === opts.format ? ' selected' : ''}>${f}</option>`).join('')}
          </select>
        </label>
        <label class="tc-opt tc-slider">
          <span>画质 <b id="cqVal">${opts.cq || 23}</b>
            <i>${(opts.cq || 23) <= 20 ? '高质量' : (opts.cq || 23) >= 28 ? '体积小' : '均衡'}</i></span>
          <input type="range" id="tcCq" min="16" max="32" step="1"
                 value="${opts.cq || 23}"
                 ${running || opts.mode === 'copy' ? 'disabled' : ''}>
          <i class="tc-ends"><em>16 更清晰</em><em>32 更省空间</em></i>
        </label>
      </div>
    </section>` : `
    <section class="panel">
      <div class="panel-head"><h2>转写设置</h2></div>
      <div class="tc-opts">
        <label class="tc-opt">
          <span>输出格式</span>
          <select id="asrFmt" ${running ? 'disabled' : ''}>
            ${[['both', '文稿 + 字幕'], ['txt', '仅文稿 .txt'], ['srt', '仅字幕 .srt']]
              .map(([v, n]) => `<option value="${v}"${v === (opts.asr_format || 'both') ? ' selected' : ''}>${n}</option>`).join('')}
          </select>
        </label>
        <div class="tc-opt tc-opt-wide">
          <span>输出目录</span>
          <div class="set-line">
            <input class="modal-input" id="trOutdir" readonly
                   value="${esc(opts.outdir || '')}" placeholder="留空 = 与源文件同目录">
            <button class="btn btn-ghost" id="trPick" ${running ? 'disabled' : ''}>选择…</button>
          </div>
        </div>
      </div>
      <div class="tc-note">用设置里选定的识别引擎转写视频里的语音，
        在源文件旁生成同名 <b>.txt</b> 文稿和 <b>.srt</b> 字幕。</div>
    </section>`;

  const fileRows = files.length ? files.map((f, i) => `
    <div class="file-row">
      <div class="file-icon">${esc((f.name.split('.').pop() || '?').toUpperCase().slice(0, 4))}</div>
      <div class="file-main">
        <div class="file-name">${esc(f.name)}</div>
        <div class="file-sub">${fmtSize(f.size)}</div>
      </div>
      ${running ? '' : `<button class="row-btn tc-del" data-i="${i}">移除</button>`}
    </div>`).join('')
    : `<div class="empty-block">还没有文件，点下面「添加文件」</div>`;

  const progLine = running || prog.total
    ? `<div class="tc-prog">
         <div class="tc-prog-bar"><span style="width:${prog.pct || 0}%"></span></div>
         <div class="tc-prog-text">
           ${running
             ? `正在处理：${esc(prog.current || '')} · ${prog.done}/${prog.total} · ${prog.pct || 0}%`
             : `上次完成 ${prog.done}/${prog.total}（成功 ${prog.ok || 0}，失败 ${prog.fail || 0}）`}
         </div>
       </div>`
    : '';

  box.innerHTML = `
    ${seg}
    ${settings}
    <section class="panel">
      <div class="panel-head">
        <h2>文件队列${files.length ? ` · ${files.length} 个` : ''}</h2>
        ${running ? '' : '<button class="link-btn" id="tcClear">清空</button>'}
      </div>
      <div class="file-list">${fileRows}</div>
      ${running ? '' : `<div class="panel-foot">
        <button class="link-btn" id="tcAdd">+ 添加文件</button>
        <span></span>
      </div>`}
    </section>
    <div id="tcProgBox">${progLine}</div>
    <div class="tc-actions">
      ${running
        ? '<button class="btn btn-danger" id="tcStop">停止</button>'
        : `<button class="btn btn-primary" id="tcStart" ${files.length ? '' : 'disabled'}>
             ${mode === 'transcode' ? '开始转码' : '开始转写'}</button>`}
    </div>`;

  // ---- 绑定 ----
  box.querySelectorAll('.seg').forEach((b) => {
    b.onclick = async () => { await api('set_vp_mode', b.dataset.m); await poll(); };
  });
  box.querySelectorAll('.mode-card').forEach((b) => {
    b.onclick = async () => { await api('tc_set', 'mode', b.dataset.mode); await poll(); };
  });
  const elFmt = $('tcFmt');
  if (elFmt) elFmt.onchange = () => api('tc_set', 'format', elFmt.value);
  const elAsr = $('asrFmt');
  if (elAsr) elAsr.onchange = () => api('tc_set', 'asr_format', elAsr.value);
  const elCq = $('tcCq');
  if (elCq) {
    const upd = () => {
      const v = parseInt(elCq.value, 10);
      $('cqVal').textContent = v;
      const tag = elCq.closest('.tc-slider').querySelector('span i');
      if (tag) tag.textContent = v <= 20 ? '高质量' : v >= 28 ? '体积小' : '均衡';
    };
    elCq.oninput = upd;
    elCq.onchange = () => api('tc_set', 'cq', parseInt(elCq.value, 10));
    upd();
  }
  const elPick = $('tcPick');
  if (elPick) elPick.onclick = async () => {
    const r = await api('tc_pick_outdir');
    if (r && r.ok) await poll();
  };
  const elTrPick = $('trPick');
  if (elTrPick) elTrPick.onclick = async () => {
    const r = await api('tc_pick_outdir');
    if (r && r.ok) await poll();
  };
  const elAdd = $('tcAdd');
  if (elAdd) elAdd.onclick = async () => { await api('tc_pick'); await poll(); };
  const elClear = $('tcClear');
  if (elClear) elClear.onclick = async () => { await api('tc_clear'); await poll(); };
  box.querySelectorAll('.tc-del').forEach((b) => {
    b.onclick = async () => { await api('tc_remove', b.dataset.i); await poll(); };
  });
  const elStart = $('tcStart');
  if (elStart) elStart.onclick = async () => {
    const r = await api('tc_start');
    if (r && !r.ok && r.error) alert(r.error);
    await poll();
  };
  const elStop = $('tcStop');
  if (elStop) elStop.onclick = async () => { await api('tc_stop'); await poll(); };
}

/* 进度条单独更新 —— 不进签名守卫，避免每秒重建打断下拉菜单 */
function updateTcProg(tc) {
  const holder = $('tcProgBox');
  if (!holder) return;
  const prog = tc.prog || {};
  const running = !!tc.running;
  if (!running && !prog.total) {
    if (holder.innerHTML) holder.innerHTML = '';
    return;
  }
  holder.innerHTML = running || prog.total
    ? `<div class="tc-prog">
         <div class="tc-prog-bar"><span style="width:${prog.pct || 0}%"></span></div>
         <div class="tc-prog-text">
           ${running
             ? `正在处理：${esc(prog.current || '')} · ${prog.done}/${prog.total} · ${prog.pct || 0}%`
             : `上次完成 ${prog.done}/${prog.total}（成功 ${prog.ok || 0}，失败 ${prog.fail || 0}）`}
         </div>
       </div>`
    : '';
}

/* ---------------- 视频管理（独立文件库） ----------------
   和「视频处理」是两件独立的事：
     视频处理 = 参数配置台（画质/格式/输出目录）→ 手动往队列里塞文件
     视频管理 = 已录好文件的清单 → 勾选后一键转写/一键转码
   两边不共用视图结构，也不互相跳转，操作完留在原地看进度。
   ------------------------------------------------- */

const LIB_SORTS = [
  ['new', '最新在前'],
  ['old', '最旧在前'],
  ['big', '体积从大'],
  ['small', '体积从小'],
  ['name', '按文件名'],
];

const fmtDur = (s) => {
  s = Math.max(0, Math.round(s || 0));
  if (!s) return '';
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const ss = s % 60;
  const p = (n) => String(n).padStart(2, '0');
  return h ? `${h}:${p(m)}:${p(ss)}` : `${m}:${p(ss)}`;
};

const fmtStamp = (ts) => {
  const d = new Date((ts || 0) * 1000);
  const p = (n) => String(n).padStart(2, '0');
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
};

function libVisible() {
  let list = S.lib.files.slice();
  const q = S.lib.query.trim().toLowerCase();
  if (q) {
    list = list.filter((f) =>
      f.name.toLowerCase().includes(q) ||
      (f.folder || '').toLowerCase().includes(q));
  }
  const by = S.lib.sort;
  list.sort((a, b) => {
    if (by === 'old') return a.mtime - b.mtime;
    if (by === 'big') return b.size - a.size;
    if (by === 'small') return a.size - b.size;
    if (by === 'name') return a.name.localeCompare(b.name, 'zh-CN');
    return b.mtime - a.mtime;
  });
  return list;
}

async function loadLibrary() {
  try {
    const r = await window.pywebview.api.library(S.lib.root);
    if (r && r.ok) {
      S.lib.root = r.root;
      S.lib.files = r.files || [];
      S.lib.loaded = true;
      // 清掉已经不存在的勾选
      const alive = new Set(S.lib.files.map((f) => f.path));
      for (const p of Array.from(S.lib.sel)) {
        if (!alive.has(p)) S.lib.sel.delete(p);
      }
    }
  } catch (e) { /* 窗口还没就绪 */ }
  renderLibrary();
}

function renderLibrary() {
  const box = $('scroll');
  // 外壳只在第一次建好，之后不重建 —— 否则每秒轮询会把搜索框整个换掉，
  // 用户正在打字就丢焦点了。
  if (!box.querySelector('#libBar')) {
    box.innerHTML = `
      <section class="lib-bar" id="libBar"></section>
      <section class="panel lib-panel">
        <div class="panel-head"><h2>文件</h2></div>
        <div id="libList"></div>
      </section>`;
  }
  const bar = $('libBar');
  const listBox = $('libList');

  // 工具条：目录/排序变了才重建（搜索框输入时不重建，否则焦点会丢）
  const barSig = JSON.stringify([S.lib.files, S.lib.sort, S.lib.root]);
  if (bar.dataset.sig !== barSig) {
    bar.dataset.sig = barSig;
    bar.innerHTML = `
      <div class="lib-bar-top">
        <div class="lib-search-wrap">
          <svg width="13" height="13" viewBox="0 0 13 13" fill="none">
            <circle cx="5.6" cy="5.6" r="3.6" stroke="currentColor" stroke-width="1.3"/>
            <path d="m8.4 8.4 2.6 2.6" stroke="currentColor" stroke-width="1.3"
                  stroke-linecap="round"/></svg>
          <input class="lib-search" id="libSearch" placeholder="搜索文件名或目录…"
                 value="${esc(S.lib.query)}">
        </div>
        <select class="lib-sort" id="libSort">
          ${LIB_SORTS.map(([v, n]) =>
            `<option value="${v}"${v === S.lib.sort ? ' selected' : ''}>${n}</option>`).join('')}
        </select>
        <button class="btn btn-ghost" id="libPick">切换目录</button>
        <button class="btn btn-ghost" id="libReload">刷新</button>
        <span class="lib-root" title="${esc(S.lib.root)}">${esc(S.lib.root || '录制保存目录')}</span>
      </div>
      <div class="lib-bar-bot">
        <span class="lib-count" id="libCount"></span>
        <span class="lib-sel" id="libSelInfo"></span>
        <span class="lib-spacer"></span>
        <button class="btn btn-ghost" id="libSelAll">全选</button>
        <button class="btn btn-primary" id="libBatchTr">批量转写</button>
        <button class="btn btn-primary" id="libBatchTc">批量转码</button>
      </div>
      <div class="lib-prog" id="libProg" hidden>
        <div class="tc-prog-bar"><span id="libProgBar"></span></div>
        <div class="tc-prog-text" id="libProgText"></div>
        <button class="btn btn-danger" id="libStop">停止</button>
      </div>`;
    bindLibBar();
  }

  // 列表：可见内容或勾选状态变了才重建
  const visible = libVisible();
  const listSig = JSON.stringify([
    visible.map((f) => [f.path, f.size, f.has_txt, f.has_srt]),
    Array.from(S.lib.sel).sort(),
  ]);
  if (listBox.dataset.sig !== listSig) {
    listBox.dataset.sig = listSig;
    listBox.innerHTML = libListHTML(visible);
    bindLibList();
  }
  syncLibCount();
  updateLibProg();
}

function libListHTML(list) {
  if (!list.length) {
    return `<div class="empty-block">${S.lib.loaded
      ? '这个目录下没有找到视频文件' : '正在读取目录…'}</div>`;
  }
  return `<div class="lib-list">${list.map((f) => {
    const on = S.lib.sel.has(f.path);
    const tags = [];
    if (f.folder) tags.push(`<em class="lib-tag">${esc(f.folder)}</em>`);
    tags.push(`<em class="lib-tag">${fmtSize(f.size)}</em>`);
    if (f.dur) tags.push(`<em class="lib-tag">${fmtDur(f.dur)}</em>`);
    tags.push(`<em class="lib-tag">${fmtStamp(f.mtime)}</em>`);
    if (f.has_srt) tags.push(`<em class="lib-tag is-ok">有字幕</em>`);
    else if (f.has_txt) tags.push(`<em class="lib-tag is-ok">有文稿</em>`);
    return `
      <div class="lib-row${on ? ' is-on' : ''}" data-p="${esc(f.path)}">
        <label class="lib-check">
          <input type="checkbox" ${on ? 'checked' : ''}>
        </label>
        <div class="lib-icon">${esc((f.name.split('.').pop() || '?').toUpperCase().slice(0, 4))}</div>
        <div class="lib-main">
          <div class="lib-name" title="${esc(f.path)}">${esc(f.name)}</div>
          <div class="lib-tags">${tags.join('')}</div>
        </div>
        <div class="lib-actions">
          <button class="row-btn lib-do" data-m="transcribe">转写</button>
          <button class="row-btn lib-do" data-m="transcode">转码</button>
          <button class="row-btn lib-open">定位</button>
        </div>
      </div>`;
  }).join('')}</div>`;
}

function syncLibCount() {
  const total = S.lib.files.reduce((s, f) => s + (f.size || 0), 0);
  const c = $('libCount');
  if (c) c.textContent = `${S.lib.files.length} 个视频 · ${fmtSize(total)}`;
  const s = $('libSelInfo');
  if (s) s.textContent = S.lib.sel.size
    ? `已选 ${S.lib.sel.size} 个` : '勾选后可批量处理';
  const list = libVisible();
  const all = $('libSelAll');
  if (all) {
    all.textContent = (S.lib.sel.size && S.lib.sel.size === list.length && list.length)
      ? '取消全选' : '全选';
  }
  const bt = $('libBatchTr');
  const bc = $('libBatchTc');
  if (bt) bt.disabled = !S.lib.sel.size;
  if (bc) bc.disabled = !S.lib.sel.size;
}

function updateLibProg() {
  const box = $('libProg');
  if (!box) return;
  const prog = (S.data && S.data.library && S.data.library.prog) || {};
  const running = !!prog.running;
  box.hidden = !running;
  if (running) {
    $('libProgBar').style.width = (prog.pct || 0) + '%';
    const word = prog.mode === 'transcode' ? '转码' : '转写';
    $('libProgText').textContent =
      `${word}中：${prog.current || ''} · ${prog.done}/${prog.total} · ${prog.pct || 0}%`;
  }
  // 任务刚结束 → 列表里可能多出文稿/字幕，刷新一次
  if (S.libWasRunning && !running) loadLibrary();
  S.libWasRunning = running;
}

function bindLibBar() {
  const search = $('libSearch');
  if (search) {
    search.oninput = () => {
      S.lib.query = search.value;
      const listBox = $('libList');
      if (listBox) listBox.dataset.sig = '';      // 强制重建列表
      renderLibrary();
    };
  }
  const sort = $('libSort');
  if (sort) sort.onchange = () => { S.lib.sort = sort.value; renderLibrary(); };
  const pick = $('libPick');
  if (pick) {
    pick.onclick = async () => {
      const r = await window.pywebview.api.lib_pick_dir();
      if (r && r.ok) { S.lib.root = r.path; S.lib.sel.clear(); await loadLibrary(); }
    };
  }
  const reload = $('libReload');
  if (reload) reload.onclick = () => loadLibrary();
  const selAll = $('libSelAll');
  if (selAll) {
    selAll.onclick = () => {
      const list = libVisible();
      if (S.lib.sel.size && S.lib.sel.size === list.length) S.lib.sel.clear();
      else list.forEach((f) => S.lib.sel.add(f.path));
      renderLibrary();
    };
  }
  const bt = $('libBatchTr');
  if (bt) bt.onclick = () => libProcess(Array.from(S.lib.sel), 'transcribe');
  const bc = $('libBatchTc');
  if (bc) bc.onclick = () => libProcess(Array.from(S.lib.sel), 'transcode');
  const stop = $('libStop');
  if (stop) stop.onclick = () => api('lib_stop');
}

function bindLibList() {
  document.querySelectorAll('#libList .lib-row').forEach((row) => {
    const path = row.dataset.p;
    const cb = row.querySelector('input[type=checkbox]');
    if (cb) {
      cb.onchange = () => {
        if (cb.checked) S.lib.sel.add(path);
        else S.lib.sel.delete(path);
        renderLibrary();
      };
    }
    row.querySelectorAll('.lib-do').forEach((b) => {
      b.onclick = (e) => { e.stopPropagation(); libProcess([path], b.dataset.m); };
    });
    const open = row.querySelector('.lib-open');
    if (open) open.onclick = (e) => { e.stopPropagation(); api('reveal', path); };
  });
}

async function libProcess(paths, mode) {
  const list = (paths || []).filter(Boolean);
  if (!list.length) return;
  const r = await api('lib_process', list, mode);
  if (r && !r.ok) alert(r.error || '操作失败');
}

/* ---------------- 主播右键菜单 ---------------- */

const CTX = { cid: null, name: '', x: 0, y: 0 };

function placeCtx() {
  const m = $('ctxMenu');
  if (!m || m.hidden) return;
  const r = m.getBoundingClientRect();
  let left = CTX.x;
  let top = CTX.y;
  if (left + r.width > window.innerWidth - 8) {
    left = Math.max(8, CTX.x - r.width);
  }
  if (top + r.height > window.innerHeight - 8) {
    top = Math.max(8, window.innerHeight - r.height - 8);
  }
  m.style.left = left + 'px';
  m.style.top = top + 'px';
}

function openCtxMenu(cid, name, x, y) {
  CTX.cid = cid;
  CTX.name = name;
  CTX.x = x;
  CTX.y = y;
  const m = $('ctxMenu');
  m.innerHTML = `
    <div class="ctx-head">${esc(name)}</div>
    <button class="ctx-item is-danger" data-a="remove">
      <svg width="13" height="13" viewBox="0 0 13 13" fill="none">
        <path d="M2.4 3.9h8.2M5.2 3.9V2.8h2.6v1.1M3.6 3.9l.5 6.4h4.8l.5-6.4"
              stroke="currentColor" stroke-width="1.2" stroke-linecap="round"
              stroke-linejoin="round"/></svg>
      移除主播
    </button>
    <div class="ctx-sep"></div>
    <button class="ctx-item" data-a="stream">复制推流地址</button>
    <button class="ctx-item" data-a="dir">打开录制目录</button>`;
  m.hidden = false;
  placeCtx();
  m.querySelectorAll('.ctx-item').forEach((b) => {
    b.onclick = () => ctxAction(b.dataset.a);
  });
}

/* 删主播要二次确认：直接把菜单切成确认态，不用另开弹窗 */
function ctxConfirmRemove() {
  const m = $('ctxMenu');
  m.innerHTML = `
    <div class="ctx-head">移除「${esc(CTX.name)}」？</div>
    <div class="ctx-note">会停止守播并从列表里移除，
      <b>已经录好的视频不会被删</b>。</div>
    <div class="ctx-actions">
      <button class="ctx-btn" data-a="cancel">取消</button>
      <button class="ctx-btn is-danger" data-a="confirm">移除</button>
    </div>`;
  placeCtx();
  m.querySelector('[data-a="cancel"]').onclick = closeCtxMenu;
  m.querySelector('[data-a="confirm"]').onclick = async () => {
    const cid = CTX.cid;
    closeCtxMenu();
    const r = await api('remove_channel', cid);
    if (r && !r.ok) {
      alert(r.error || '移除失败');
      return;
    }
    if (S.selected === cid) S.selected = null;
    await poll();
  };
}

async function ctxAction(a) {
  const cid = CTX.cid;
  if (a === 'remove') {
    ctxConfirmRemove();
    return;
  }
  closeCtxMenu();
  if (a === 'stream') {
    openStreams(cid);
  } else if (a === 'dir') {
    await api('open_outdir');
  }
}

function closeCtxMenu() {
  const m = $('ctxMenu');
  if (!m) return;
  m.hidden = true;
  m.innerHTML = '';
  CTX.cid = null;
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
  S.env = env;
  $('setOutdir').value = env.outdir || '';
  $('setQuality').innerHTML = (env.qualities || [])
    .map((q) => `<option${q === env.quality ? ' selected' : ''}>${esc(q)}</option>`).join('');
  $('setLimit').value = env.limit_min ?? 0;
  $('setInterval').value = env.interval || 30;
  $('setKeepTs').checked = !!env.keep_ts;
  $('setTr').checked = !!env.transcribe;
  $('setFfmpeg').value = env.ffmpeg || '未找到 ffmpeg';
  await loadEngines();
  $('setMask').classList.add('is-open');
  setTimeout(syncScrollNav, 60);
}

async function loadEngines() {
  let info;
  try {
    info = await window.pywebview.api.engines();
  } catch (e) { return; }
  S.engines = info;
  const sel = $('setEngine');
  const rows = info.engines || [];
  sel.innerHTML = rows.map((e) =>
    `<option value="${e.id}"${e.id === info.current ? ' selected' : ''}
      ${e.ok ? '' : ' disabled'}>${esc(e.label)}${e.ok ? '' : '（未安装）'}</option>`
  ).join('');

  // 每个引擎一行：状态点 + 说明；没装的给个「一键搭建」按钮
  $('engineList').innerHTML = rows.map((e) => `
    <div class="engine-row${e.ok ? '' : ' is-off'}${e.id === info.current ? ' is-on' : ''}">
      <i class="dot ${e.ok ? 'dot-ok' : 'dot-off'}"></i>
      <div class="engine-main">
        <div class="engine-name">${esc(e.label)}${e.id === info.current ? '<span class="engine-badge">正在用</span>' : ''}</div>
        <div class="engine-note">${esc(e.ok ? (e.note || '可用') : (e.reason || '未安装'))}</div>
      </div>
      ${e.ok ? '' : `<button class="engine-install" data-e="${esc(e.id)}">一键搭建</button>`}
    </div>`).join('');
  $('engineList').querySelectorAll('.engine-install').forEach((b) => {
    b.onclick = () => installEngine(b.dataset.e);
  });

  updateTrState();
}

async function installEngine(id) {
  const r = await api('install_engine', id);
  if (r && !r.ok) {
    $('installText').textContent = r.error || '无法开始搭建';
    $('installBox').classList.add('is-open');
    return;
  }
  $('installBox').classList.add('is-open');
  $('installText').textContent = '正在准备…';
  S.installing = true;
}

function updateInstallUI(inst) {
  const box = $('installBox');
  if (!box || !inst) return;
  if (inst.state === 'idle') {
    if (!S.installing) box.classList.remove('is-open');
    return;
  }
  box.classList.add('is-open');
  const pct = inst.pct || 0;
  $('installBar').style.width = pct + '%';
  $('installPct').textContent = pct + '%';
  if (inst.state === 'failed') {
    $('installText').textContent = '搭建失败：' + (inst.error || '未知原因');
    S.installing = false;
  } else if (inst.state === 'done') {
    $('installText').textContent = '搭建完成，可以直接使用';
    if (S.installing) {
      S.installing = false;
      loadEngines();
    }
  } else {
    $('installText').textContent = inst.step || '正在搭建…';
  }
}

function updateTrState() {
  const st = S.data?.tr_state || 'off';
  const el = $('setEngineHint');
  if (!el) return;
  const rows = S.engines?.engines || [];
  const cur = rows.find((e) => e.id === S.engines?.current);
  const name = cur ? cur.label : '';
  // 用户选过的引擎没装 → 自动降级了，把这件事说出来
  const wantId = S.engines?.prefer || '';
  const want = rows.find((e) => e.id === wantId);
  // 偏好的引擎可能压根不在列表里（写错了、或者版本里没有），那就显示原始 id
  const wantName = want ? want.label : wantId;
  const fallback = (wantId && cur && wantId !== cur.id)
    ? `（你选的「${wantName}」没装，已自动改用「${name}」）` : '';
  el.textContent = st === 'ready'
    ? `引擎已就绪：${name}${fallback}`
    : st === 'loading' ? `模型加载中，首次约 10 秒…${fallback}`
      : st === 'failed' ? '引擎不可用，详见执行日志'
        : '默认用 Qwen3（显卡 · 中文最准）；没装就自动改用 SenseVoice（纯 CPU）';
}

function closeSettings() { $('setMask').classList.remove('is-open'); }

/* 设置窗口的滚动：内容区可滚，右侧上下按钮翻页 */
function syncScrollNav() {
  const el = $('setScroll');
  if (!el) return;
  const up = $('setUp');
  const down = $('setDown');
  const nav = $('setScrollNav');
  if (!up || !down || !nav) return;
  const canUp = el.scrollTop > 4;
  const canDown = el.scrollTop < el.scrollHeight - el.clientHeight - 4;
  up.disabled = !canUp;
  down.disabled = !canDown;
  nav.classList.toggle('is-on', canUp || canDown);
}

function scrollSettings(dir) {
  const el = $('setScroll');
  if (!el) return;
  el.scrollBy({ top: dir * el.clientHeight * 0.82, behavior: 'smooth' });
}

async function applySettings() {
  const iv = parseInt($('setInterval').value, 10);
  if (iv >= 10 && iv <= 600) await api('set_option', 'interval', iv);
  const lim = parseInt($('setLimit').value, 10);
  if (!isNaN(lim) && lim >= 0) await api('set_option', 'limit_min', lim);
  await api('set_option', 'keep_ts', $('setKeepTs').checked);
  const q = $('setQuality').value;
  if (q) await api('set_option', 'quality', q);
  await api('set_option', 'transcribe', $('setTr').checked);
  await poll();
}

/* ---------------- 推流地址 ---------------- */

async function openStreams(cid) {
  const list = $('streamList');
  list.innerHTML = '<div class="empty-block">正在解析推流地址…</div>';
  $('streamMask').classList.add('is-open');
  const r = await api('get_streams', cid);
  if (!r || !r.ok) {
    list.innerHTML = `<div class="empty-block">${esc((r && r.error) || '获取失败')}</div>`;
    return;
  }
  $('streamHint').textContent =
    `${r.name}${r.title ? ' · ' + r.title : ''} —— 点任意一条复制`;
  list.innerHTML = r.streams.map((s) => `
    <div class="stream-row" data-url="${esc(s.url)}">
      <span class="stream-proto">${esc(s.proto)}</span>
      <div class="stream-main">
        <div class="stream-q">${esc(s.quality)}</div>
        <div class="stream-url">${esc(s.url)}</div>
      </div>
      <button class="row-btn">复制</button>
    </div>`).join('');
  list.querySelectorAll('.stream-row').forEach((row) => {
    row.onclick = async () => {
      const res = await window.pywebview.api.copy_text(row.dataset.url);
      const b = row.querySelector('.row-btn');
      if (res && res.ok) {
        b.textContent = '已复制';
        b.classList.add('is-copied');
        setTimeout(() => { b.textContent = '复制'; b.classList.remove('is-copied'); }, 1400);
      } else {
        b.textContent = '失败';
        setTimeout(() => { b.textContent = '复制'; }, 1400);
      }
    };
  });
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
  $('navTranscode').onclick = () => {
    S.view = S.view === 'transcode' ? 'channel' : 'transcode';
    render(S.data);
  };
  $('navLibrary').onclick = () => {
    S.view = S.view === 'library' ? 'channel' : 'library';
    render(S.data);
    if (S.view === 'library' && !S.lib.loaded) loadLibrary();
  };
  $('modalCancel').onclick = closeModal;
  $('modalOk').onclick = submitModal;
  $('modalInput').onkeydown = (e) => { if (e.key === 'Enter') submitModal(); };
  $('mask').onclick = (e) => { if (e.target === $('mask')) closeModal(); };
  $('setClose').onclick = async () => { await applySettings(); closeSettings(); };
  $('setPick').onclick = async () => {
    const r = await api('pick_outdir');
    if (r && r.ok) $('setOutdir').value = r.path;
  };
  $('setInstall').onclick = async () => {
    $('setInstall').textContent = '下载中…';
    $('setInstall').disabled = true;
    await window.pywebview.api.install_ffmpeg();
    $('setInstall').textContent = '一键下载';
    $('setInstall').disabled = false;
    const env = await window.pywebview.api.env();
    $('setFfmpeg').value = env.ffmpeg || '未找到 ffmpeg';
  };
  $('setMask').onclick = (e) => { if (e.target === $('setMask')) closeSettings(); };
  $('setScroll').addEventListener('scroll', syncScrollNav);
  $('setUp').onclick = () => scrollSettings(-1);
  $('setDown').onclick = () => scrollSettings(1);
  window.addEventListener('resize', syncScrollNav);
  $('setEngine').onchange = async () => {
    await api('set_engine', $('setEngine').value);
    await loadEngines();
  };
  $('setTr').onchange = () => {
    api('set_option', 'transcribe', $('setTr').checked);
  };
  $('streamClose').onclick = () => $('streamMask').classList.remove('is-open');
  $('streamMask').onclick = (e) => {
    if (e.target === $('streamMask')) $('streamMask').classList.remove('is-open');
  };
  $('logToggle').onclick = () => {
    S.logOpen = !S.logOpen;
    $('logPanel').classList.toggle('is-open', S.logOpen);
    $('logCaret').style.transform = S.logOpen ? 'rotate(180deg)' : '';
    renderLogs(S.data?.logs || []);
  };

  // ---- 右键菜单的关闭条件 ----
  document.addEventListener('mousedown', (e) => {
    const m = $('ctxMenu');
    if (m && !m.hidden && !m.contains(e.target)) closeCtxMenu();
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closeCtxMenu();
  });
  window.addEventListener('resize', closeCtxMenu);
  window.addEventListener('blur', closeCtxMenu);
  $('channels').addEventListener('scroll', closeCtxMenu);
}

window.addEventListener('pywebviewready', async () => {
  bind();
  const env = await window.pywebview.api.env();
  S.envOk = env.ok;
  S.envVer = env.version;
  await poll();
  setInterval(poll, 1000);
});
