// 两个工作台共用：点击"涨停 / 炸板 / 跌停"数字，弹出完整名单；点某只股票看详情（基本情况、所属概念、涨停原因、相关消息）
(function () {
  const css = `
  .dr-mask{position:fixed;inset:0;background:rgba(2,6,14,.72);backdrop-filter:blur(4px);z-index:50;display:flex;align-items:flex-start;justify-content:center;padding:4vh 2vw}
  .dr-box{width:min(1180px,100%);max-height:92vh;display:flex;flex-direction:column;background:#081226;border:1px solid rgba(0,229,255,.38);border-radius:16px;box-shadow:0 0 40px rgba(0,229,255,.18)}
  .dr-head{display:flex;gap:12px;align-items:center;padding:14px 18px;border-bottom:1px solid rgba(0,229,255,.18);flex-wrap:wrap}
  .dr-head b{font-size:16px;letter-spacing:.05em}.dr-head .sp{flex:1}
  .dr-head input{background:#0a1324;border:1px solid rgba(0,229,255,.38);color:#d8e6ff;border-radius:8px;padding:5px 10px;font:inherit;width:200px}
  .dr-head label{font-size:12px;color:#7f93b5;display:flex;gap:6px;align-items:center}
  .dr-x{cursor:pointer;font-size:20px;color:#7f93b5;padding:0 6px}.dr-x:hover{color:#00e5ff}
  .dr-body{overflow:auto;padding:6px 18px 18px}
  .dr-body table{border-collapse:collapse;width:100%;font-size:12.5px}
  .dr-body th{position:sticky;top:0;background:#0b1730;color:#7f93b5;font-weight:500;text-align:left;padding:7px 8px;border-bottom:1px solid rgba(0,229,255,.38);white-space:nowrap;cursor:pointer}
  .dr-body td{padding:6px 8px;border-bottom:1px solid rgba(0,229,255,.07);vertical-align:top}
  .dr-body tr.r:hover td{background:rgba(0,229,255,.05);cursor:pointer}
  .dr-body td.n{font-family:"SF Mono",Menlo,monospace;text-align:right;white-space:nowrap}
  .dr-grp td{background:rgba(124,77,255,.12)!important;color:#c9b8ff;font-weight:600}
  .dr-det td{background:rgba(10,19,36,.9)!important;cursor:default}
  .dr-det .g{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:12px;padding:6px 2px}
  .dr-det h4{margin:0 0 6px;font-size:12px;color:#00e5ff;font-weight:500}
  .dr-chip{display:inline-block;margin:0 6px 6px 0;padding:2px 8px;border-radius:7px;border:1px solid rgba(0,229,255,.2);font-size:12px}
  .dr-chip.hot{border-color:#ff3d71;color:#ff8aa5;box-shadow:0 0 8px rgba(255,61,113,.35)}
  .dr-muted{color:#7f93b5;font-size:12px}`;
  const st = document.createElement('style'); st.textContent = css; document.head.append(st);
  const el = (tag, attrs = {}, ...kids) => { const e = document.createElement(tag); for (const [k, v] of Object.entries(attrs)) { if (k === 'class') e.className = v; else if (k === 'style') e.style.cssText = v; else e.setAttribute(k, v); } for (const c of kids) if (c != null) e.append(c instanceof Node ? c : String(c)); return e; };
  const num = (v, d = 2) => (v === null || v === undefined || v === '') ? '—' : (typeof v === 'number' ? v.toFixed(d) : String(v));
  const pct = (v) => typeof v === 'number' ? (v > 0 ? '+' : '') + v.toFixed(2) + '%' : '—';
  const color = (v) => typeof v === 'number' ? (v > 0 ? '#ff4d6d' : v < 0 ? '#00e3a0' : '') : '';
  const safeUrl = (u) => /^https?:\/\//.test(u || '') ? u : null;

  async function detail(code, tr, ncol) {
    const next = tr.nextSibling;
    if (next && next.classList && next.classList.contains('dr-det')) { next.remove(); return; }
    const row = el('tr', {class: 'dr-det'}), td = el('td', {colspan: ncol}, el('div', {class: 'dr-muted'}, '正在查询……'));
    row.append(td); tr.after(row);
    try {
      const r = await fetch('/api/stock?code=' + encodeURIComponent(code), {cache: 'no-store'}); const d = await r.json();
      const g = el('div', {class: 'g'});
      const b = el('div', {}, el('h4', {}, '基本情况'),
        el('div', {}, `${d.name || ''} ${d.code}　行业：${d.industry || '—'}　地区：${[d.area, d.city].filter(Boolean).join(' ') || '—'}　上市：${d.list_date || '—'}`),
        el('div', {style: 'margin-top:6px;line-height:1.6'}, '主营：' + (d.main || '—')));
      const u = safeUrl(d.url); if (u) b.append(el('div', {style: 'margin-top:6px'}, el('a', {href: u, target: '_blank', rel: 'noopener'}, '打开东方财富个股页 →')));
      const k = d.kpl || {};
      const reason = el('div', {}, el('h4', {}, '为什么涨'),
        k.reason ? el('div', {}, `开盘啦（${k.date}）：`, el('b', {}, k.reason), k.theme ? `｜${k.theme}` : '', k.status ? `（${k.status}）` : '') : el('div', {class: 'dr-muted'}, '开盘啦涨停原因：收盘后才有'),
        (d.maybe || []).length ? el('div', {style: 'margin-top:6px'}, '可能相关（所属概念里今天领涨的）：', el('b', {style: 'color:#ff8aa5'}, d.maybe.join('、'))) : null);
      const cons = el('div', {}, el('h4', {}, '所属概念（今日涨幅）'), ...(d.concepts || []).slice(0, 18).map((c) => el('span', {class: 'dr-chip' + (c.hot ? ' hot' : '')}, `${c.name} ${pct(c.pct)}`)));
      const nw = el('div', {}, el('h4', {}, '群里 / X 相关消息（近 48 小时）'), ...((d.news || []).length ? d.news.map((m) => el('div', {style: 'margin-bottom:6px'}, el('span', {class: 'dr-muted'}, `${m.time} ${m.level} ${m.source}${m.channel ? '·' + m.channel : ''}　`), m.text)) : [el('div', {class: 'dr-muted'}, '烽火台没有采到提到它的消息')]));
      g.append(b, reason, cons, nw); td.replaceChildren(g);
    } catch (e) { td.replaceChildren(el('div', {class: 'dr-muted'}, '查询失败：' + e.message)); }
  }

  // cols: [[field, label, type]] type: 'pct' | 'n' | 'text'
  window.openDrill = function (title, rows, cols, opt = {}) {
    rows = rows || [];
    const mask = el('div', {class: 'dr-mask'}), box = el('div', {class: 'dr-box'});
    const q = el('input', {placeholder: '搜名称 / 代码 / 题材'}), grp = el('input', {type: 'checkbox'});
    if (opt.group !== false) grp.checked = true;
    const head = el('div', {class: 'dr-head'}, el('b', {}, `${title}（${rows.length} 只）`), el('span', {class: 'dr-muted'}, '点某一行看详情'), el('span', {class: 'sp'}), q, el('label', {}, grp, '按板块分组'), el('span', {class: 'dr-x', title: '关闭'}, '✕'));
    const body = el('div', {class: 'dr-body'});
    box.append(head, body); mask.append(box); document.body.append(mask);
    const close = () => { mask.remove(); document.removeEventListener('keydown', esc); };
    const esc = (e) => { if (e.key === 'Escape') close(); };
    document.addEventListener('keydown', esc);
    mask.addEventListener('click', (e) => { if (e.target === mask) close(); });
    head.querySelector('.dr-x').addEventListener('click', close);
    let sortF = null, sortDir = -1;
    const gkey = opt.groupBy || 'sector';
    function draw() {
      const kw = q.value.trim();
      let rs = rows.filter((r) => !kw || cols.some(([f]) => String(r[f] ?? '').includes(kw)) || String(r.reason || '').includes(kw));
      if (sortF) rs = rs.slice().sort((a, b) => ((a[sortF] ?? -1e9) > (b[sortF] ?? -1e9) ? 1 : -1) * sortDir);
      const t = el('table'), hr = el('tr');
      cols.forEach(([f, l]) => { const th = el('th', {}, l + (sortF === f ? (sortDir > 0 ? ' ↑' : ' ↓') : '')); th.addEventListener('click', () => { sortDir = sortF === f ? -sortDir : -1; sortF = f; draw(); }); hr.append(th); });
      t.append(el('thead', {}, hr));
      const tb = el('tbody');
      const put = (r) => { const tr = el('tr', {class: 'r'}); cols.forEach(([f, , ty]) => { const v = r[f]; const td = el('td', {class: ty === 'pct' || ty === 'n' ? 'n' : ''}, ty === 'pct' ? pct(v) : ty === 'n' ? num(v, opt.digits?.[f] ?? 2) : (v ?? '—')); if (ty === 'pct') td.style.color = color(v); tr.append(td); }); tr.addEventListener('click', () => detail(r.code, tr, cols.length)); tb.append(tr); };
      if (grp.checked && !sortF) {
        const m = new Map(); rs.forEach((r) => { const k = r[gkey] || '其他'; if (!m.has(k)) m.set(k, []); m.get(k).push(r); });
        [...m.entries()].sort((a, b) => b[1].length - a[1].length).forEach(([k, arr]) => { tb.append(el('tr', {class: 'dr-grp'}, el('td', {colspan: cols.length}, `${k}　${arr.length} 只`))); arr.forEach(put); });
      } else rs.forEach(put);
      if (!rs.length) tb.append(el('tr', {}, el('td', {colspan: cols.length, class: 'dr-muted'}, '没有')));
      t.append(tb); body.replaceChildren(t);
    }
    q.addEventListener('input', draw); grp.addEventListener('change', () => { sortF = null; draw(); });
    draw(); q.focus();
  };
})();
