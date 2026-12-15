/* 臉部辨識引擎（純瀏覽器）：YuNet 偵測 + SFace 特徵，與 Python 版相同的演算法。照片不會離開這台裝置。 */
const THRESH = 0.363;
const Engine = (() => {
  let det, rec, ready = null;
  const TPL = [[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366], [41.5493, 92.3655], [70.7299, 92.2041]];

  async function fetchBuf(url, onp) {
    const r = await fetch(url); const total = +r.headers.get('content-length') || 0;
    if (!r.body || !onp) return new Uint8Array(await r.arrayBuffer());
    const rd = r.body.getReader(), chunks = []; let got = 0;
    for (;;) { const { done, value } = await rd.read(); if (done) break; chunks.push(value); got += value.length; onp(total ? got / total : 0); }
    const out = new Uint8Array(got); let o = 0; for (const c of chunks) { out.set(c, o); o += c.length } return out;
  }
  function load(onp) {
    if (ready) return ready;
    ready = (async () => {
      const ort = window.ort; ort.env.wasm.wasmPaths = new URL('vendor/', document.baseURI).href; ort.env.wasm.numThreads = 1; ort.env.logLevel = 'error';
      let p1 = 0, p2 = 0, p3 = 0; const rep = () => onp && onp((p1 * .3 + p2 * .05 + p3 * .65));
      const [yb, sb] = await Promise.all([fetchBuf('models/yunet.onnx', p => { p2 = p; rep() }), fetchBuf('models/sface.onnx', p => { p3 = p; rep() })]);
      const opt = { executionProviders: ['wasm'], graphOptimizationLevel: 'all', logSeverityLevel: 3 };
      det = await ort.InferenceSession.create(yb, opt); rec = await ort.InferenceSession.create(sb, opt); onp && onp(1);
    })();
    return ready;
  }

  /* ---- 偵測（單一尺寸）：輸入 canvas，回傳 [{x,y,w,h,kps[10],score}] ---- */
  async function detectCanvas(cv) {
    const w = cv.width, h = cv.height, W = 640, H = 640;
    const d = cv.getContext('2d', { willReadFrequently: true }).getImageData(0, 0, w, h).data;
    const t = new Float32Array(3 * W * H), pl = W * H;
    for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) { const i = (y * w + x) * 4, o = y * W + x; t[o] = d[i + 2]; t[pl + o] = d[i + 1]; t[2 * pl + o] = d[i] }   // BGR 0-255
    const out = await det.run({ input: new window.ort.Tensor('float32', t, [1, 3, H, W]) });
    const res = [];
    for (const s of [8, 16, 32]) {
      const cls = out['cls_' + s].data, obj = out['obj_' + s].data, bb = out['bbox_' + s].data, kp = out['kps_' + s].data, cols = W / s, rows = H / s;
      for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) {
        const i = r * cols + c; let cs = Math.min(1, Math.max(0, cls[i])), os = Math.min(1, Math.max(0, obj[i])); const sc = Math.sqrt(cs * os);
        if (sc < 0.6) continue;
        const cx = (c + bb[i * 4]) * s, cy = (r + bb[i * 4 + 1]) * s, bw = Math.exp(bb[i * 4 + 2]) * s, bh = Math.exp(bb[i * 4 + 3]) * s;
        const k = []; for (let n = 0; n < 5; n++) { k.push((kp[i * 10 + 2 * n] + c) * s, (kp[i * 10 + 2 * n + 1] + r) * s) }
        res.push({ x: cx - bw / 2, y: cy - bh / 2, w: bw, h: bh, kps: k, score: sc });
      }
    }
    res.sort((a, b) => b.score - a.score); const keep = [];       // NMS (IoU 0.3)
    for (const f of res) if (keep.every(k => iou(f, k) < 0.3)) keep.push(f);
    return keep;
  }
  const iou = (a, b) => { const iw = Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x)), ih = Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y)), i = iw * ih; return i / (a.w * a.h + b.w * b.h - i + 1e-9) };
  const overlap = (a, b) => { const iw = Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x)), ih = Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y)); return iw * ih / (Math.min(a.w * a.h, b.w * b.h) + 1e-9) };
  const scaleFace = (f, k) => ({ x: f.x * k, y: f.y * k, w: f.w * k, h: f.h * k, kps: f.kps.map(v => v * k), score: f.score });
  const shift = (f, dx, dy) => ({ ...f, x: f.x + dx, y: f.y + dy, kps: f.kps.map((v, i) => v + (i % 2 ? dy : dx)) });
  function sub(src, sx, sy, sw, sh, dw, dh) { const c = document.createElement('canvas'); c.width = Math.max(1, Math.round(dw)); c.height = Math.max(1, Math.round(dh)); const g = c.getContext('2d', { willReadFrequently: true }); g.imageSmoothingQuality = 'high'; g.drawImage(src, sx, sy, sw, sh, 0, 0, c.width, c.height); return c }

  /* ---- 多尺度偵測（模型輸入固定 640x640）：整張縮放 + 切塊（多種縮放），邊緣被切斷的框丟棄 ---- */
  async function detectFaces(src, onp, o = {}) {
    const T = 640, OV = 160, maxSide = o.maxSide || 3000, minScore = o.minScore || 0.75, w = src.width, h = src.height, cands = [];
    const scales = []; scales.push(Math.min(1, T / Math.max(w, h)));                      // 整張塞進 640（大臉）
    for (const side of [1280, Math.min(maxSide, Math.max(w, h))]) { const k = side / Math.max(w, h); if (k < 1 || side === Math.min(maxSide, Math.max(w, h))) scales.push(Math.min(1, k)) }
    const uniq = [...new Set(scales.map(v => +v.toFixed(4)))];
    const plans = uniq.map(k => { const W = Math.round(w * k), H = Math.round(h * k), xs = [], ys = []; const step = T - OV;
      for (let x = 0; ; x += step) { xs.push(Math.max(0, Math.min(x, W - T))); if (x + T >= W) break } for (let y = 0; ; y += step) { ys.push(Math.max(0, Math.min(y, H - T))); if (y + T >= H) break }
      return { k, W, H, xs: [...new Set(xs)], ys: [...new Set(ys)] } });
    const total = plans.reduce((n, p) => n + p.xs.length * p.ys.length, 0); let done = 0;
    for (const p of plans) {
      const full = p.k < 1 ? sub(src, 0, 0, w, h, p.W, p.H) : src;
      for (const y of p.ys) for (const x of p.xs) {
        const tc = document.createElement('canvas'); tc.width = tc.height = T; const g = tc.getContext('2d', { willReadFrequently: true }); g.fillStyle = '#000'; g.fillRect(0, 0, T, T);
        const cw = Math.min(T, p.W - x), ch = Math.min(T, p.H - y); g.drawImage(full, x, y, cw, ch, 0, 0, cw, ch);
        for (const f of await detectCanvas(tc)) {
          const m = 4; if ((f.x < m && x > 0) || (f.y < m && y > 0) || (f.x + f.w > cw - m && x + cw < p.W) || (f.y + f.h > ch - m && y + ch < p.H)) continue;
          cands.push(scaleFace(shift(f, x, y), 1 / p.k));
        }
        onp && onp(++done / total); if (done % 4 === 0) await new Promise(r => setTimeout(r));
      }
    }
    const good = cands.filter(f => f.score >= minScore).sort((a, b) => b.score - a.score), keep = [];
    for (const f of good) if (keep.every(k => overlap(f, k) < 0.3)) keep.push(f);
    return keep.sort((a, b) => a.x - b.x);
  }

  /* ---- 對齊 + 特徵 ---- */
  function simil(kp) {                     // 複數相似變換：kp -> TPL
    let mx = 0, my = 0, tx = 0, ty = 0; for (let i = 0; i < 5; i++) { mx += kp[2 * i] / 5; my += kp[2 * i + 1] / 5; tx += TPL[i][0] / 5; ty += TPL[i][1] / 5 }
    let nr = 0, ni = 0, dn = 0;
    for (let i = 0; i < 5; i++) { const sx = kp[2 * i] - mx, sy = kp[2 * i + 1] - my, dx = TPL[i][0] - tx, dy = TPL[i][1] - ty; nr += sx * dx + sy * dy; ni += sx * dy - sy * dx; dn += sx * sx + sy * sy }
    const a = nr / dn, b = ni / dn;       // dst = [[a,-b],[b,a]] * src + t
    return [a, b, tx - (a * mx - b * my), ty - (b * mx + a * my)];
  }
  async function embed(src, f) {
    const [a, b, e, g] = simil(f.kps), c = document.createElement('canvas'); c.width = c.height = 112;
    const x = c.getContext('2d', { willReadFrequently: true }); x.imageSmoothingQuality = 'high'; x.setTransform(a, b, -b, a, e, g); x.drawImage(src, 0, 0);
    const d = x.getImageData(0, 0, 112, 112).data, t = new Float32Array(3 * 112 * 112), pl = 112 * 112;
    for (let i = 0; i < pl; i++) { t[i] = d[i * 4]; t[pl + i] = d[i * 4 + 1]; t[2 * pl + i] = d[i * 4 + 2] }   // RGB 0-255
    const out = await rec.run({ data: new window.ort.Tensor('float32', t, [1, 3, 112, 112]) });
    return Array.from(out.fc1.data);
  }
  const cos = (a, b) => { let d = 0, na = 0, nb = 0; for (let i = 0; i < a.length; i++) { d += a[i] * b[i]; na += a[i] * a[i]; nb += b[i] * b[i] } return d / (Math.sqrt(na) * Math.sqrt(nb) + 1e-9) };
  function match(faceEmbs, roster, th = THRESH) {     // 一張臉只對一個人、一個人只對一張臉
    const pairs = []; faceEmbs.forEach((e, fi) => roster.forEach(p => pairs.push([Math.max(...p.embs.map(x => cos(e, x))), fi, p.id])));
    pairs.sort((a, b) => b[0] - a[0]); const uf = new Set(), up = new Set(), res = {};
    for (const [sc, fi, pid] of pairs) { if (sc < th) break; if (uf.has(fi) || up.has(pid)) continue; uf.add(fi); up.add(pid); res[pid] = { fi, sc } }
    return res;
  }
  /* 讀照片（含 EXIF 轉正）→ canvas */
  async function readImage(file) {
    let bmp; try { bmp = await createImageBitmap(file, { imageOrientation: 'from-image' }) } catch (e) { throw new Error('這張照片格式瀏覽器讀不了（iPhone HEIC 請用 Safari，或先轉成 JPG）') }
    const c = document.createElement('canvas'); c.width = bmp.width; c.height = bmp.height; c.getContext('2d').drawImage(bmp, 0, 0); bmp.close && bmp.close(); return c;
  }
  function thumb(src, f, size = 200) {
    const m = Math.max(f.w, f.h) * 0.35, x = f.x - m, y = f.y - m, s = Math.max(f.w, f.h) + 2 * m, c = document.createElement('canvas'); c.width = c.height = size;
    c.getContext('2d').drawImage(src, x, y, s, s, 0, 0, size, size); return c.toDataURL('image/jpeg', 0.82);
  }
  return { load, detectFaces, embed, match, cos, readImage, thumb, THRESH };
})();
