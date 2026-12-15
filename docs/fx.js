/* 特效：背景光點、滑鼠光暈、卡片傾斜、按鈕水波、進場動畫、數字跳動、彩帶 */
const RM = matchMedia('(prefers-reduced-motion:reduce)').matches, FINE = matchMedia('(hover:hover) and (pointer:fine)').matches;
let _io;
function fxRender(root = document) {
  const app = document.getElementById('app');
  app.querySelectorAll('.bigtitle,main h1').forEach(h => { if (h.children.length) return; const t = h.textContent; h.textContent = ''; [...t].forEach((c, i) => { const s = document.createElement('span'); s.className = 'ch'; s.textContent = c; s.style.animationDelay = (.15 + i * .07) + 's'; h.appendChild(s) }) });
  const all = [...app.querySelectorAll('.card,.pcard,.stat,.hero,.list,.notice,.priv,.pin,table')]; const els = all.filter(e => !all.some(o => o !== e && o.contains(e)));
  _io = _io || new IntersectionObserver(es => es.forEach(x => { if (x.isIntersecting) { x.target.classList.add('in'); _io.unobserve(x.target); setTimeout(() => x.target.style.transitionDelay = '', 1100) } }), { threshold: .05 });
  els.forEach((e, i) => { e.classList.add('rv'); e.style.transitionDelay = Math.min(i, 8) * 70 + 'ms'; _io.observe(e) });
  app.querySelectorAll('label.pc').forEach((l, i) => l.style.animationDelay = Math.min(i, 24) * 45 + 'ms');
  app.querySelectorAll('.bars i').forEach((l, i) => l.style.animationDelay = i * 60 + 'ms');
  app.querySelectorAll('.bar i').forEach((l, i) => l.style.animationDelay = (i % 12) * 50 + 'ms');
  app.querySelectorAll('.stat b').forEach(el => { const m = el.textContent.trim().match(/^(\d+(?:\.\d+)?)(\D*)$/); if (!m || RM) return; const end = parseFloat(m[1]), dec = (m[1].split('.')[1] || '').length, suf = m[2], t0 = performance.now(); const f = t => { const p = Math.min(1, (t - t0) / 1300), e = 1 - Math.pow(1 - p, 4); el.textContent = (end * e).toFixed(dec) + suf; if (p < 1) requestAnimationFrame(f) }; requestAnimationFrame(f) });
  app.querySelectorAll('img.photo').forEach(im => { if (im.parentNode.classList.contains('scanwrap')) return; const w = document.createElement('div'); w.className = 'scanwrap'; im.parentNode.insertBefore(w, im); w.appendChild(im); setTimeout(() => w.classList.remove('scanwrap'), 1700) });
}
function confetti() {
  if (RM) return; const c = document.createElement('canvas'); c.id = 'cf'; document.body.appendChild(c); c.width = innerWidth; c.height = innerHeight; const g = c.getContext('2d');
  const cols = ['#d4a59a', '#c8ab86', '#a9c4aa', '#9db3c6', '#bbaac8', '#e9e4dc']; const ps = Array.from({ length: 130 }, () => ({ x: innerWidth / 2, y: innerHeight * .35, vx: (Math.random() - .5) * 16, vy: -Math.random() * 15 - 4, w: Math.random() * 8 + 4, h: Math.random() * 5 + 3, a: Math.random() * 6, va: (Math.random() - .5) * .4, c: cols[Math.random() * 6 | 0] }));
  let f = 0; (function an() { g.clearRect(0, 0, c.width, c.height); ps.forEach(p => { p.vy += .32; p.vx *= .99; p.x += p.vx; p.y += p.vy; p.a += p.va; g.save(); g.translate(p.x, p.y); g.rotate(p.a); g.fillStyle = p.c; g.globalAlpha = Math.max(0, 1 - f / 150); g.fillRect(-p.w / 2, -p.h / 2, p.w, p.h); g.restore() }); if (++f < 160) requestAnimationFrame(an); else c.remove() })();
}
(() => {
  if (FINE) {
    const glow = document.getElementById('glow'); let gx = 0, gy = 0, tx = 0, ty = 0;
    addEventListener('mousemove', e => { tx = e.clientX; ty = e.clientY; glow.style.opacity = 1 }, { passive: true });
    (function lp() { gx += (tx - gx) * .14; gy += (ty - gy) * .14; glow.style.transform = 'translate(' + gx + 'px,' + gy + 'px)'; requestAnimationFrame(lp) })();
    document.addEventListener('mousemove', e => { const c = e.target.closest('.card,.pcard'); if (!c) return; const r = c.getBoundingClientRect(); c.style.setProperty('--mx', (e.clientX - r.left) + 'px'); c.style.setProperty('--my', (e.clientY - r.top) + 'px');
      if (c.classList.contains('stat') || c.classList.contains('pcard')) { const px = (e.clientX - r.left) / r.width - .5, py = (e.clientY - r.top) / r.height - .5; c.style.transform = 'perspective(800px) rotateX(' + (-py * 9) + 'deg) rotateY(' + (px * 11) + 'deg) translateZ(6px)' } }, { passive: true });
    document.addEventListener('mouseout', e => { const c = e.target.closest && e.target.closest('.stat,.pcard'); if (c && !c.contains(e.relatedTarget)) c.style.transform = '' }, { passive: true });
    document.addEventListener('mousemove', e => { const b = e.target.closest('.go'); if (!b) return; const r = b.getBoundingClientRect(); b.style.transform = 'translate(' + ((e.clientX - r.left - r.width / 2) * .18) + 'px,' + ((e.clientY - r.top - r.height / 2) * .3 - 2) + 'px)' }, { passive: true });
    document.addEventListener('mouseout', e => { const b = e.target.closest && e.target.closest('.go'); if (b && !b.contains(e.relatedTarget)) b.style.transform = '' }, { passive: true });
  }
  document.addEventListener('click', e => { const b = e.target.closest('.btn,button:not(.eye):not(.link)'); if (!b) return; const r = b.getBoundingClientRect(), s = Math.max(r.width, r.height) / 2, d = document.createElement('span'); d.className = 'rip'; d.style.cssText = 'width:' + s + 'px;height:' + s + 'px;left:' + (e.clientX - r.left - s / 2) + 'px;top:' + (e.clientY - r.top - s / 2) + 'px'; b.appendChild(d); setTimeout(() => d.remove(), 650) });
  const cv = document.getElementById('fxc'); if (cv && !RM) {
    const x = cv.getContext('2d'); let W, H, P = [], mx = -999, my = -999;
    const rs = () => { const r = devicePixelRatio || 1; W = cv.width = innerWidth * r; H = cv.height = innerHeight * r; x.setTransform(r, 0, 0, r, 0, 0); W /= r; H /= r; const n = Math.round(Math.min(70, W * H / 20000)); P = Array.from({ length: n }, () => ({ x: Math.random() * W, y: Math.random() * H, vx: (Math.random() - .5) * .35, vy: (Math.random() - .5) * .35, r: Math.random() * 1.6 + .6 })) };
    rs(); addEventListener('resize', rs); addEventListener('mousemove', e => { mx = e.clientX; my = e.clientY }, { passive: true });
    (function dr() { x.clearRect(0, 0, W, H); for (const p of P) { p.x += p.vx; p.y += p.vy; if (p.x < 0 || p.x > W) p.vx *= -1; if (p.y < 0 || p.y > H) p.vy *= -1; const dx = p.x - mx, dy = p.y - my, d = Math.hypot(dx, dy); if (d < 140) { p.x += dx / d * 1.2; p.y += dy / d * 1.2 } x.beginPath(); x.arc(p.x, p.y, p.r, 0, 6.3); x.fillStyle = 'rgba(233,200,180,.65)'; x.fill() }
      for (let i = 0; i < P.length; i++) for (let j = i + 1; j < P.length; j++) { const a = P[i], b = P[j], d = Math.hypot(a.x - b.x, a.y - b.y); if (d < 130) { x.strokeStyle = 'rgba(212,165,154,' + (.2 * (1 - d / 130)) + ')'; x.lineWidth = 1; x.beginPath(); x.moveTo(a.x, a.y); x.lineTo(b.x, b.y); x.stroke() } }
      for (const p of P) { const d = Math.hypot(p.x - mx, p.y - my); if (d < 180) { x.strokeStyle = 'rgba(169,196,170,' + (.5 * (1 - d / 180)) + ')'; x.beginPath(); x.moveTo(p.x, p.y); x.lineTo(mx, my); x.stroke() } }
      requestAnimationFrame(dr) })();
  }
})();
