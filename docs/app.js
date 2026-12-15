/* 影響策略中心 會議簽到（純瀏覽器版）：資料只存在這台裝置的瀏覽器（IndexedDB），照片與臉部資料不會上傳。 */
const $ = s => document.querySelector(s);
const E = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const TYPES = [['站立會議', '每天', 't1'], ['中心例會', '每週', 't2']];
const tchip = n => `<span class="chip ${(TYPES.find(t => t[0] === n) || [0, 0, 'mu'])[2]}">${E(n)}</span>`;
const WD = '日一二三四五六';
const pad = n => String(n).padStart(2, '0');
const today = () => { const d = new Date(); return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()) };
const dparts = s => s.split('-').map(Number);
const wday = s => { const [y, m, d] = dparts(s); return '星期' + WD[new Date(y, m - 1, d).getDay()] };
const shiftMonth = (ym, k) => { let [y, m] = ym.split('-').map(Number); m += k; while (m < 1) { m += 12; y-- } while (m > 12) { m -= 12; y++ } return y + '-' + pad(m) };
const uid = () => Date.now().toString(36) + Math.random().toString(36).slice(2, 7);

/* ---------- IndexedDB ---------- */
const DB = (() => {
  let p; const open = () => p || (p = new Promise((res, rej) => { const r = indexedDB.open('checkin', 1); r.onupgradeneeded = () => { r.result.createObjectStore('roster', { keyPath: 'id' }); r.result.createObjectStore('meetings', { keyPath: 'id' }) }; r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error) }));
  const tx = async (st, mode, fn) => { const d = await open(); return new Promise((res, rej) => { const t = d.transaction(st, mode), r = fn(t.objectStore(st)); t.oncomplete = () => res(r && r.result); t.onerror = () => rej(t.error) }) };
  return { all: st => tx(st, 'readonly', s => s.getAll()), get: (st, k) => tx(st, 'readonly', s => s.get(k)), put: (st, v) => tx(st, 'readwrite', s => s.put(v)), del: (st, k) => tx(st, 'readwrite', s => s.delete(k)), clear: st => tx(st, 'readwrite', s => s.clear()) };
})();

/* ---------- 小工具 ---------- */
let toastT; function toast(m) { const t = $('#toast'); t.textContent = m; t.classList.add('on'); clearTimeout(toastT); toastT = setTimeout(() => t.classList.remove('on'), 3200) }
function busy(title, sub = '') { $('#ldt').textContent = title; $('#lds').textContent = sub; $('#ldp').style.width = '0'; $('#ld').classList.add('on') }
const prog = (p, sub) => { $('#ldp').style.width = Math.round(p * 100) + '%'; if (sub) $('#lds').textContent = sub }
const unbusy = () => $('#ld').classList.remove('on');
function av(p, cls = '') {
  if (p && p.thumb) return `<img class="av ${cls}" src="${p.thumb}" alt="">`;
  const name = (p && p.name) || '?', hue = [...name].reduce((a, c) => a + c.charCodeAt(0), 0) * 47 % 360;
  return `<span class="av ${cls}" style="background:hsl(${hue} 24% 66%)">${E(name[0])}</span>`;
}
const stat = (label, val, col) => `<div class="card stat"><span>${label}</span><b${col ? ` style="color:${col}"` : ''}>${val}</b></div>`;
const rcol = r => r >= .8 ? 'var(--ok)' : r >= .6 ? '#d3b27a' : 'var(--no)';
const rbar = (a, b) => { if (!b) return '<span class="sub">–</span>'; const r = a / b; return `<span class="bar"><i style="width:${Math.round(r * 100)}%;background:${rcol(r)}"></i></span><b style="color:${rcol(r)}">${Math.round(r * 100)}%</b>` };
const head = (title, sub, actions = '') => `<div class="top"><div><h1>${title}</h1><div class="sub">${sub}</div></div><div>${actions}</div></div>`;

/* ---------- 辨識模型載入 ---------- */
const MODEL = { p: 0, done: false, err: null };
function preload() {
  const chip = $('#mstat'); chip.textContent = '辨識模型載入中 0%';
  Engine.load(p => { MODEL.p = p; chip.textContent = '辨識模型載入中 ' + Math.round(p * 100) + '%' }).then(() => { MODEL.done = true; chip.textContent = '辨識模型就緒'; chip.className = 'chip ok' }).catch(e => { MODEL.err = e; chip.textContent = '模型載入失敗'; chip.className = 'chip no' });
}
async function ensureEngine() {
  if (MODEL.done) return; if (MODEL.err) throw MODEL.err;
  busy('載入辨識模型', '第一次使用需下載約 50MB，之後會快取在瀏覽器');
  while (!MODEL.done) { if (MODEL.err) { unbusy(); throw MODEL.err } prog(MODEL.p); await new Promise(r => setTimeout(r, 150)) }
}

/* ---------- 標註圖 ---------- */
function annotate(src, faces, labels) {
  const k = Math.min(1, 2200 / Math.max(src.width, src.height)), c = document.createElement('canvas'); c.width = Math.round(src.width * k); c.height = Math.round(src.height * k);
  const g = c.getContext('2d'); g.drawImage(src, 0, 0, c.width, c.height);
  const fs = Math.max(14, Math.round(Math.max(c.width, c.height) / 90)), lw = Math.max(2, Math.round(fs / 8)); g.font = `700 ${fs}px "PingFang TC","Noto Sans TC","Microsoft JhengHei",sans-serif`; g.textBaseline = 'top';
  faces.forEach((f, i) => { const [txt, ok] = labels[i], x = f.x * k, y = f.y * k, w = f.w * k, h = f.h * k, col = ok ? '#8fb896' : '#d47d78';
    g.strokeStyle = col; g.lineWidth = lw; g.strokeRect(x, y, w, h); const tw = g.measureText(txt).width + 12, th = fs + 8, ty = Math.max(0, y - th);
    g.fillStyle = col; g.fillRect(x, ty, tw, th); g.fillStyle = '#1e2023'; g.fillText(txt, x + 6, ty + 4) });
  return new Promise(r => c.toBlob(b => r(b), 'image/jpeg', 0.85));
}

/* ---------- 路由 ---------- */
const NAV = [['#/', '今日簽到'], ['#/roster', '人員名冊'], ['#/monthly', '月報表'], ['#/records', '歷史會議'], ['#/data', '資料備份']];
let RES = null; const urls = [];
async function render() {
  urls.splice(0).forEach(u => URL.revokeObjectURL(u));
  const h = location.hash || '#/', [path, ...rest] = h.slice(2).split('/'); const cur = '#/' + (path === 'meeting' ? 'records' : path === 'result' ? '' : path);
  $('#nav').innerHTML = NAV.map(([p, t]) => `<a class="${p === cur ? 'on' : ''}" href="${p}">${t}</a>`).join('');
  const roster = await DB.all('roster'); let html = '';
  try {
    if (path === 'roster') html = pageRoster(roster);
    else if (path === 'records') html = await pageRecords(roster, decodeURIComponent(rest[0] || ''));
    else if (path === 'meeting') html = await pageMeeting(roster, decodeURIComponent(rest[0] || ''));
    else if (path === 'monthly') html = await pageMonthly(roster, rest[0], decodeURIComponent(rest[1] || ''));
    else if (path === 'data') html = pageData();
    else if (path === 'result') html = RES ? pageResult(roster) : (location.hash = '#/', '');
    else html = pageHome(roster);
  } catch (e) { html = `<div class="card empty"><h3>發生錯誤</h3>${E(e.message)}</div>` }
  $('#app').innerHTML = html; scrollTo(0, 0); bind(path, roster); fxRender();
}
addEventListener('hashchange', render);

/* ---------- 今日簽到 ---------- */
function pageHome(roster) {
  const t = today();
  return `<div class="hero"><h1 class="bigtitle">今日簽到</h1><div class="pills"><span class="pill" id="dtx">${dparts(t)[0]} 年 ${dparts(t)[1]} 月 ${dparts(t)[2]} 日</span><span class="pill dark" id="wdx">${wday(t)}</span></div></div>
<div style="max-width:820px;margin:0 auto">
${roster.length ? '' : '<div class="notice">名冊還是空的，請先到「<a href="#/roster">人員名冊</a>」替每位同仁建立臉部資料。</div>'}
<form class="card" id="scanform"><label class="drop"><input type="file" id="photo" accept="image/*" multiple><b>點擊拍照或選擇大合照</b><span>電腦可直接把照片拖曳進來　·　支援 JPG / PNG</span></label>
<div class="two" style="margin-top:20px"><div><label class="f">會議日期</label><input type="date" id="mdate" value="${t}"></div>
<div><label class="f">會議類型</label><div class="seg">${TYPES.map((x, i) => `<label><input type="radio" name="mtype" value="${x[0]}" ${i ? '' : 'checked'}><span>${x[0]}</span><small style="opacity:.6;font-weight:500">（${x[1]}）</small></label>`).join('')}</div></div></div>
<button class="go" style="width:100%;margin-top:22px">開始辨識</button></form></div>`;
}
async function scan(files, date, type) {
  const roster = await DB.all('roster'); if (!roster.length) return toast('名冊還是空的，請先建立人員名冊');
  await ensureEngine(); busy('正在辨識合照中的人臉…', 'DETECTING FACES');
  try {
    const best = {}, imgs = []; let nfaces = 0, nunk = 0;
    for (let i = 0; i < files.length; i++) {
      const src = await Engine.readImage(files[i]), base = i / files.length, span = 1 / files.length;
      const faces = await Engine.detectFaces(src, p => prog(base + p * span * .7, `照片 ${i + 1} / ${files.length}　偵測人臉`));
      const embs = []; for (let j = 0; j < faces.length; j++) { embs.push(await Engine.embed(src, faces[j])); prog(base + span * (.7 + .3 * (j + 1) / faces.length), `照片 ${i + 1} / ${files.length}　比對名冊`); if (j % 3 === 0) await new Promise(r => setTimeout(r)) }
      const m = Engine.match(embs, roster), byFace = {}; for (const [pid, v] of Object.entries(m)) { byFace[v.fi] = roster.find(p => p.id === pid).name; if (!best[pid] || best[pid] < v.sc) best[pid] = v.sc }
      nfaces += faces.length; nunk += faces.length - Object.keys(m).length;
      imgs.push(await annotate(src, faces, faces.map((_, j) => byFace[j] ? [byFace[j], true] : ['?', false])));
    }
    const dup = await DB.get('meetings', date + '_' + type);
    RES = { date, type, nfaces, nunk, best, imgs, dup: !!dup }; unbusy(); location.hash = '#/result';
  } catch (e) { unbusy(); toast(e.message || '辨識失敗') }
}
function pageResult(roster) {
  const r = RES, matched = Object.keys(r.best).length, u = URL.createObjectURL.bind(URL);
  const imgs = r.imgs.map(b => { const x = u(b); urls.push(x); return `<img class="photo" src="${x}">` }).join('');
  const rows = roster.map(p => { const ok = p.id in r.best; return `<label class="pc"><input type="checkbox" name="p" value="${p.id}" ${ok ? 'checked' : ''}>${av(p)}<div><b>${E(p.name)}</b><span class="a">${ok ? '辨識相似度 ' + r.best[p.id].toFixed(2) : '未辨識到'}</span></div><span class="t"></span></label>` }).join('');
  return `${head('辨識結果', `${r.date}　${wday(r.date)}　${tchip(r.type)}`, '<a class="btn sec" href="#/">重新上傳</a>')}
${r.dup ? '<div class="notice">這一天已經有「' + E(r.type) + '」的紀錄，儲存後會覆蓋舊紀錄。</div>' : ''}
<div class="grid g4" style="margin-bottom:18px">${stat('辨識到人臉', r.nfaces)}${stat('名冊人數', roster.length)}${stat('認出', matched)}${stat('未知', r.nunk)}</div>
<form id="saveform"><div class="grid g2"><div class="card"><h3>辨識標記圖 <span class="sub" style="font-weight:400">（綠框＝已認出，紅框 ? ＝未知）</span></h3><div class="imgs">${imgs}</div></div>
<div class="card"><h3>確認出席名單　<span class="chip ok">出席 <span id="cnt">0</span> / ${roster.length}</span></h3><p class="sub" style="margin:-6px 0 14px;font-size:13px">辨識錯了可以直接點選修正（例如側臉、被擋住的人）。</p>${rows}
<button class="go" style="width:100%;margin-top:14px">儲存這場會議</button></div></div></form>`;
}
async function saveResult(form) {
  const r = RES, roster = await DB.all('roster'), on = new Set([...form.querySelectorAll('input[name=p]:checked')].map(x => x.value));
  const att = roster.map(p => ({ pid: p.id, name: p.name, status: on.has(p.id) ? 'P' : 'A', source: (p.id in r.best) === on.has(p.id) ? 'auto' : 'manual', score: r.best[p.id] || 0 }));
  const id = r.date + '_' + r.type; await DB.put('meetings', { id, date: r.date, name: r.type, faces: r.nfaces, created: new Date().toISOString(), att, imgs: r.imgs });
  RES = null; toast('已儲存'); location.hash = '#/meeting/' + encodeURIComponent(id);
}

/* ---------- 人員名冊 ---------- */
function pageRoster(roster) {
  return `${head('人員名冊', `目前共 ${roster.length} 人`)}
<div class="priv">臉部資料只存在這台裝置的瀏覽器，不會上傳到任何伺服器。建檔前請取得當事人同意。</div>
<form class="card" id="enrform" style="margin-bottom:22px"><div class="enr"><div><label class="f">姓名</label><input type="text" id="ename" placeholder="例如：王小明" required></div>
<div><label class="f">臉部照片（1–3 張單人照，不同角度更準）</label><label class="fileb"><input type="file" id="efiles" accept="image/*" multiple required><span id="efn">選擇照片</span></label></div><button class="go">＋ 加入名冊</button></div>
<p class="sub" style="font-size:13px;margin:14px 0 0">同名再上傳＝為此人補充樣本。每張照片只取最大的一張臉。</p></form>
${roster.length ? `<div class="people">${roster.map(p => `<div class="pcard">${av(p, 'lg')}<div><div class="n">${E(p.name)}</div><div class="s">${p.embs.length} 張臉部樣本</div></div><button class="dng" data-del="${p.id}">刪除</button></div>`).join('')}</div>` : '<div class="card empty"><h3>名冊是空的</h3>從上面加入第一位同仁吧。</div>'}`;
}
async function enroll(name, files) {
  await ensureEngine(); busy('正在建立臉部資料…', 'EXTRACTING FEATURES'); const embs = []; let thumb = null, skipped = 0;
  try {
    for (let i = 0; i < files.length; i++) {
      const src = await Engine.readImage(files[i]), fs = await Engine.detectFaces(src, p => prog((i + p * .8) / files.length)); if (!fs.length) { skipped++; continue }
      fs.sort((a, b) => b.w * b.h - a.w * a.h); embs.push(await Engine.embed(src, fs[0])); if (!thumb) thumb = Engine.thumb(src, fs[0]);
    }
    if (!embs.length) { unbusy(); return toast('這些照片都沒偵測到人臉，請換清楚的正面照') }
    const roster = await DB.all('roster'), ex = roster.find(p => p.name === name);
    if (ex) { ex.embs = ex.embs.concat(embs).slice(-8); if (!ex.thumb) ex.thumb = thumb; await DB.put('roster', ex) } else await DB.put('roster', { id: uid(), name, embs, thumb, created: new Date().toISOString() });
    unbusy(); toast(`已${ex ? '補充' : '加入'}「${name}」${embs.length} 張樣本${skipped ? `（${skipped} 張沒偵測到臉）` : ''}`); render();
  } catch (e) { unbusy(); toast(e.message || '建檔失敗') }
}

/* ---------- 歷史會議 ---------- */
async function pageRecords(roster, t) {
  const ms = (await DB.all('meetings')).filter(m => !t || m.name === t).sort((a, b) => b.date.localeCompare(a.date) || b.created.localeCompare(a.created)), byId = Object.fromEntries(roster.map(p => [p.id, p]));
  const seg = `<div class="seg" style="margin-bottom:18px;max-width:460px">${[['', '全部']].concat(TYPES.map(x => [x[0], x[0]])).map(([v, n]) => `<a class="${t === v ? 'on' : ''}" href="#/records/${encodeURIComponent(v)}">${n}</a>`).join('')}</div>`;
  if (!ms.length) return head('歷史會議', '所有簽到紀錄') + seg + '<div class="card empty"><h3>還沒有會議紀錄</h3>到「今日簽到」上傳第一張合照吧。</div>';
  return head('歷史會議', `共 ${ms.length} 場`) + seg + `<div class="card list" style="padding:8px 18px">${ms.map(m => { const pr = m.att.filter(a => a.status === 'P'), [y, mo, d] = dparts(m.date);
    return `<a class="it" href="#/meeting/${encodeURIComponent(m.id)}"><div class="dt">${d}<small>${mo}月</small></div><div><div class="row"><b>${m.date}　${wday(m.date)}</b>${tchip(m.name)}</div><div class="sub" style="margin:0;font-size:13px">出席 ${pr.length} / ${m.att.length}　·　辨識到 ${m.faces} 張臉</div></div><span class="sp"></span><div class="stack">${pr.slice(0, 5).map(a => av(byId[a.pid] || { name: a.name }, 'sm')).join('')}</div></a>` }).join('')}</div>`;
}
async function pageMeeting(roster, id) {
  const m = await DB.get('meetings', id); if (!m) return '<div class="card empty"><h3>找不到這場會議</h3><a href="#/records">回歷史會議</a></div>';
  const byId = Object.fromEntries(roster.map(p => [p.id, p])), pr = m.att.filter(a => a.status === 'P'), ab = m.att.filter(a => a.status !== 'P');
  const imgs = (m.imgs || []).map(b => { const x = URL.createObjectURL(b); urls.push(x); return `<img class="photo" src="${x}">` }).join('');
  const li = l => l.length ? l.map(a => `<div class="row" style="padding:7px 0">${av(byId[a.pid] || { name: a.name }, 'sm')}<b>${E(a.name)}</b>${a.source === 'manual' ? '<span class="chip mu">手動</span>' : ''}</div>`).join('') : '<div class="sub">無</div>';
  return `${head(m.date + '　' + wday(m.date), tchip(m.name) + '　出席 ' + pr.length + ' / ' + m.att.length, `<button class="dng" id="delm" data-id="${E(m.id)}">刪除這場會議</button>`)}
<div class="grid g2"><div class="card"><h3>辨識標記圖</h3><div class="imgs">${imgs || '<div class="sub">（無照片）</div>'}</div></div>
<div class="grid" style="align-content:start"><div class="card"><h3 style="color:var(--ok)">出席（${pr.length}）</h3>${li(pr)}</div><div class="card"><h3 style="color:var(--no)">缺席（${ab.length}）</h3>${li(ab)}</div></div></div>`;
}

/* ---------- 月報表 ---------- */
async function monthData(ym, t) {
  const ms = (await DB.all('meetings')).filter(m => m.date.startsWith(ym) && (!t || m.name === t)).sort((a, b) => a.date.localeCompare(b.date)), P = {};
  ms.forEach(m => m.att.forEach(a => { (P[a.pid] = P[a.pid] || { pid: a.pid, name: a.name, s: {} }).s[m.id] = a.status; P[a.pid].name = a.name }));
  return { ms, people: Object.values(P).sort((a, b) => a.name.localeCompare(b.name, 'zh-Hant')) };
}
const counts = (p, ms) => { let ok = 0, tot = 0; ms.forEach(m => { const v = p.s[m.id]; if (v) { tot++; if (v === 'P') ok++ } }); return [ok, tot] };
async function pageMonthly(roster, ym, t) {
  ym = ym || today().slice(0, 7); const [y, mo] = ym.split('-'), byId = Object.fromEntries(roster.map(p => [p.id, p]));
  const nav = `<div class="mn"><a href="#/monthly/${shiftMonth(ym, -1)}/${encodeURIComponent(t)}">‹</a><span>${y} 年 ${+mo} 月</span><a href="#/monthly/${shiftMonth(ym, 1)}/${encodeURIComponent(t)}">›</a></div>`;
  const tabs = `<div class="seg" style="margin-bottom:18px;max-width:460px">${[['', '總覽']].concat(TYPES.map(x => [x[0], x[0]])).map(([v, n]) => `<a class="${t === v ? 'on' : ''}" href="#/monthly/${ym}/${encodeURIComponent(v)}">${n}</a>`).join('')}</div>`;
  const acts = `<div class="row" style="flex-wrap:wrap">${nav}<button class="btn" id="csvbtn" data-m="${ym}">下載 CSV</button></div>`, sub = '影響策略中心　每月出席統計';
  const { ms, people } = await monthData(ym, t);
  if (!ms.length) return head('月報表', sub, acts) + tabs + `<div class="card empty">這個月${t ? '沒有「' + E(t) + '」' : '還沒有會議'}紀錄</div>`;
  const avp = p => av(byId[p.pid] || { name: p.name }, 'sm');
  if (!t) {
    const by = Object.fromEntries(TYPES.map(x => [x[0], ms.filter(m => m.name === x[0])])); let cards = '';
    for (const [n] of TYPES) { let ok = 0, tot = 0; people.forEach(p => { const [a, b] = counts(p, by[n]); ok += a; tot += b }); cards += stat(n, by[n].length + ' 場') + stat(n + '出席率', tot ? Math.round(ok / tot * 100) + '%' : '–', tot ? rcol(ok / tot) : '') }
    const rows = people.map(p => { let cells = '', ao = 0, at = 0; for (const [n] of TYPES) { const [a, b] = counts(p, by[n]); ao += a; at += b; cells += `<td>${a} / ${b}</td><td style="white-space:nowrap;text-align:left">${rbar(a, b)}</td>` } return `<tr><td class="l"><div class="row">${avp(p)}<b>${E(p.name)}</b></div></td>${cells}<td style="white-space:nowrap">${rbar(ao, at)}</td></tr>` }).join('');
    return head('月報表', sub, acts) + `${tabs}<div class="grid g4" style="margin-bottom:18px">${cards}</div><div class="card" style="padding:10px"><div class="sc"><table><tr><th class="l" rowspan="2">姓名</th>${TYPES.map(x => `<th colspan="2">${x[0]}</th>`).join('')}<th rowspan="2">整體出席率</th></tr><tr>${TYPES.map(() => '<th>出席/應到</th><th>出席率</th>').join('')}</tr>${rows}</table></div></div>
<p class="sub" style="font-size:13px">出席率 ＝ 出席次數 ÷ 應到次數。點上方「站立會議」或「中心例會」可看逐日明細。</p>`;
  }
  const hdr = ms.map(x => { const [, m, d] = dparts(x.date); return `<th>${m}/${d}<br><span style="font-weight:400">${wday(x.date).slice(2)}</span></th>` }).join('');
  const body = people.map(p => { const cells = ms.map(x => { const v = p.s[x.id]; return v === 'P' ? '<td><span class="dot p">出</span></td>' : v === 'A' ? '<td><span class="dot a">缺</span></td>' : '<td><span class="dot n">–</span></td>' }).join(''), [ok, tot] = counts(p, ms);
    return `<tr><td class="l"><div class="row">${avp(p)}<b>${E(p.name)}</b></div></td>${cells}<td>${ok}</td><td>${tot}</td><td style="white-space:nowrap">${rbar(ok, tot)}</td></tr>` }).join('');
  const pc = ms.map(x => people.filter(p => p.s[x.id] === 'P').length), totP = pc.reduce((a, b) => a + b, 0), totA = people.reduce((n, p) => n + Object.keys(p.s).length, 0), mx = Math.max(...pc, 1);
  const bars = ms.map((x, i) => { const [, m, d] = dparts(x.date); return `<div><b>${pc[i]}</b><i style="height:${Math.round(pc[i] / mx * 80)}px"></i>${m}/${d}</div>` }).join('');
  return head('月報表', '影響策略中心　' + t, acts) + `${tabs}<div class="grid g4" style="margin-bottom:18px">${stat(t + ' 場次', ms.length)}${stat('位人員', people.length)}${stat('整體出席率', totA ? Math.round(totP / totA * 100) + '%' : '–', 'var(--brand)')}${stat('平均每場出席', (totP / ms.length).toFixed(1))}</div>
<div class="card" style="margin-bottom:18px"><h3>每場出席人數</h3><div class="bars">${bars}</div></div><div class="card" style="padding:10px"><div class="sc"><table><tr><th class="l">姓名</th>${hdr}<th>出席</th><th>應到</th><th>出席率</th></tr>${body}</table></div></div>
<p class="sub" style="font-size:13px"><span class="dot p" style="width:22px;height:22px;font-size:11px">出</span> 出席　<span class="dot a" style="width:22px;height:22px;font-size:11px">缺</span> 缺席　<span class="dot n">–</span> 當時尚未列入名冊</p>`;
}
async function csvMonth(ym) {
  const q = s => '"' + String(s).replace(/"/g, '""') + '"', lines = [[`影響策略中心 ${ym} 會議出席統計`]];
  const all = await monthData(ym, ''); lines.push(['姓名'].concat(TYPES.flatMap(x => [x[0] + '出席', x[0] + '應到', x[0] + '出席率'])).concat(['整體出席率']));
  all.people.forEach(p => { const row = [p.name]; let ao = 0, at = 0; TYPES.forEach(([n]) => { const [a, b] = counts(p, all.ms.filter(m => m.name === n)); ao += a; at += b; row.push(a, b, b ? Math.round(a / b * 100) + '%' : '') }); row.push(at ? Math.round(ao / at * 100) + '%' : ''); lines.push(row) });
  for (const [n] of TYPES) { const d = await monthData(ym, n); if (!d.ms.length) continue; lines.push([], [n + ' 逐日明細'], ['姓名'].concat(d.ms.map(m => m.date)).concat(['出席', '應到', '出席率']));
    d.people.forEach(p => { const [a, b] = counts(p, d.ms); lines.push([p.name].concat(d.ms.map(m => ({ P: '出', A: '缺' }[p.s[m.id]] || '–'))).concat([a, b, b ? Math.round(a / b * 100) + '%' : ''])) }) }
  const blob = new Blob(['﻿' + lines.map(r => r.map(q).join(',')).join('\r\n')], { type: 'text/csv;charset=utf-8' }), a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = `月報表_${ym}.csv`; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}

/* ---------- 資料備份 ---------- */
function pageData() {
  return `${head('資料備份', '資料只存在這台裝置的瀏覽器')}<div class="priv">名冊、臉部特徵與會議紀錄都儲存在這個瀏覽器裡，不會上傳。清除瀏覽器資料或換手機／電腦會讓資料消失，請定期匯出備份。</div>
<div class="grid" style="grid-template-columns:1fr 1fr"><div class="card"><h3>匯出備份</h3><p class="sub">把名冊與所有會議（含標註照片）存成一個檔案。檔案含臉部特徵，屬敏感個資，請妥善保管。</p><button class="go" id="bexp" style="margin-top:14px">匯出備份檔</button></div>
<div class="card"><h3>匯入備份</h3><p class="sub">從備份檔還原；同名同日的會議會被覆蓋，名冊以合併方式加入。</p><label class="btn sec" style="margin-top:14px;cursor:pointer">選擇備份檔<input type="file" id="bimp" accept=".json,application/json" hidden></label></div></div>
<div class="card" style="margin-top:18px"><h3 style="color:var(--no)">清除全部資料</h3><p class="sub">刪除名冊與所有會議紀錄，無法復原。</p><button class="dng" id="bclr" style="margin-top:12px">清除全部資料</button></div>`;
}
const b2d = b => new Promise(r => { const f = new FileReader(); f.onload = () => r(f.result); f.readAsDataURL(b) });
async function exportAll() {
  const ms = await DB.all('meetings'); for (const m of ms) m.imgs = await Promise.all((m.imgs || []).map(b2d));
  const blob = new Blob([JSON.stringify({ v: 1, roster: await DB.all('roster'), meetings: ms })], { type: 'application/json' }), a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = `會議簽到備份_${today()}.json`; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}
async function importAll(file) {
  const d = JSON.parse(await file.text()); if (!d || !Array.isArray(d.roster)) throw new Error('這不是有效的備份檔');
  for (const p of d.roster) await DB.put('roster', p); for (const m of d.meetings || []) { m.imgs = await Promise.all((m.imgs || []).map(u => fetch(u).then(r => r.blob()))); await DB.put('meetings', m) }
}

/* ---------- 事件綁定 ---------- */
function bind(path, roster) {
  const app = $('#app');
  if (path === '' || path === undefined || path === 'home') {
    const drop = app.querySelector('.drop'), inp = $('#photo');
    if (drop) {
      const show = () => { const fs = [...inp.files]; if (!fs.length) return; drop.querySelector('b').textContent = fs.length > 1 ? fs.length + ' 張照片已選擇' : fs[0].name; drop.classList.add('has'); drop.querySelectorAll('img').forEach(x => x.remove()); if (fs.length === 1 && /^image\/(jpe?g|png|webp)/.test(fs[0].type)) { const im = new Image(); im.src = URL.createObjectURL(fs[0]); drop.appendChild(im) } };
      inp.addEventListener('change', show);
      ['dragenter', 'dragover'].forEach(e => drop.addEventListener(e, ev => { ev.preventDefault(); drop.classList.add('dz') })); ['dragleave', 'drop'].forEach(e => drop.addEventListener(e, ev => { ev.preventDefault(); drop.classList.remove('dz') }));
      drop.addEventListener('drop', ev => { inp.files = ev.dataTransfer.files; show() });
    }
    const f = $('#scanform'); f && f.addEventListener('submit', e => { e.preventDefault(); const fs = [...$('#photo').files]; if (!fs.length) return toast('請先選擇合照'); scan(fs, $('#mdate').value || today(), f.querySelector('input[name=mtype]:checked').value) });
  }
  if (path === 'result') { const f = $('#saveform'), cnt = $('#cnt'), u = () => cnt.textContent = f.querySelectorAll('input[name=p]:checked').length; f.querySelectorAll('input[name=p]').forEach(x => x.addEventListener('change', u)); u(); f.addEventListener('submit', e => { e.preventDefault(); saveResult(f) }); if (roster.length && f.querySelectorAll('input[name=p]:checked').length === roster.length) setTimeout(confetti, 600) }
  if (path === 'roster') {
    const ef = $('#efiles'); ef && ef.addEventListener('change', () => $('#efn').textContent = ef.files.length ? ef.files.length + ' 張照片已選擇' : '選擇照片');
    const f = $('#enrform'); f && f.addEventListener('submit', e => { e.preventDefault(); enroll($('#ename').value.trim(), [...ef.files].slice(0, 6)) });
    app.querySelectorAll('[data-del]').forEach(b => b.addEventListener('click', async () => { const p = roster.find(x => x.id === b.dataset.del); if (confirm(`確定要從名冊刪除「${p.name}」？\n過去的簽到紀錄會保留。`)) { await DB.del('roster', p.id); render() } }));
  }
  if (path === 'meeting') { const b = $('#delm'); b && b.addEventListener('click', async () => { if (confirm('確定刪除這場會議紀錄？無法復原。')) { await DB.del('meetings', b.dataset.id); location.hash = '#/records' } }) }
  if (path === 'monthly') { const b = $('#csvbtn'); b && b.addEventListener('click', () => csvMonth(b.dataset.m)) }
  if (path === 'data') {
    $('#bexp').addEventListener('click', async () => { await exportAll(); toast('已匯出備份檔') });
    $('#bimp').addEventListener('change', async e => { try { await importAll(e.target.files[0]); toast('已匯入'); render() } catch (er) { toast(er.message) } });
    $('#bclr').addEventListener('click', async () => { if (confirm('真的要清除全部資料嗎？名冊與所有會議紀錄都會消失。') && confirm('最後確認：此操作無法復原。')) { await DB.clear('roster'); await DB.clear('meetings'); toast('已清除'); render() } });
  }
}
if (navigator.storage && navigator.storage.persist) navigator.storage.persist();
preload(); render();
