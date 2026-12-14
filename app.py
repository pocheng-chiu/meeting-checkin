#!/usr/bin/env python3
"""會議簽到：上傳大合照 → 自動臉部辨識 → 產生出席紀錄。全程本機執行，照片不外傳。"""
import csv, io, json, os, re, sqlite3, uuid, datetime, html, secrets, socket, time
import cv2, numpy as np
from flask import Flask, request, redirect, send_from_directory, Response, session, g, abort
from werkzeug.security import generate_password_hash as _gph, check_password_hash
from PIL import Image, ImageOps, ImageDraw, ImageFont

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
for d in ("faces", "sessions"):
    os.makedirs(os.path.join(DATA, d), exist_ok=True)
ROSTER = os.path.join(DATA, "roster.json")      # {id: {name, emb:[[128 floats],...]}}
DB = os.path.join(DATA, "attendance.db")
THRESH = 0.363                                  # SFace 官方建議的 cosine 門檻；可調高減少誤認

detector = cv2.FaceDetectorYN.create(os.path.join(BASE, "models/yunet.onnx"), "", (320, 320), 0.6, 0.3, 5000)
recognizer = cv2.FaceRecognizerSF.create(os.path.join(BASE, "models/sface.onnx"), "")
app = Flask(__name__)

# ---------- 帳號 / 權限 ----------
LAN = os.environ.get("LAN") == "1"          # LAN=1：允許同一個 Wi-Fi 的手機連線（仍需登入）
ROLES = {"admin": ("管理員", 3), "recorder": ("簽到員", 2)}
KEY_FILE = os.path.join(DATA, "secret.key")
if not os.path.exists(KEY_FILE): open(KEY_FILE, "w").write(secrets.token_hex(32))
app.secret_key = open(KEY_FILE).read().strip()
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=os.environ.get("TUNNEL") == "1", PERMANENT_SESSION_LIFETIME=datetime.timedelta(days=14))
_fails = {}
def generate_password_hash(pw): return _gph(pw, method="pbkdf2:sha256:600000")
DUMMY_HASH = generate_password_hash("dummy")

def lan_ip():
    try:
        t = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); t.connect(("10.255.255.255", 1)); ip = t.getsockname()[0]; t.close(); return ip
    except Exception:
        return "127.0.0.1"

NAME_RE = r"[\w.\-·]{2,30}"          # 姓名＝登入帳號：中英文、數字、_ . - ·，2–30 字，不含空白與特殊符號
NAME_MSG = "姓名請用 2–30 個中英文字或數字，不要有空白與特殊符號"

def pw_err(pw):
    """密碼規則：須同時包含英文字母與數字。"""
    if not (re.search(r"[A-Za-z]", pw) and re.search(r"[0-9]", pw)): return "密碼須同時包含英文字母與數字"
    return ""

def is_local():
    # 經 Cloudflare Tunnel 進來的請求 remote_addr 也是 127.0.0.1，必須用 header 排除，避免外網冒充本機
    if request.headers.get("CF-Connecting-IP") or request.headers.get("X-Forwarded-For"): return False
    return request.remote_addr in ("127.0.0.1", "::1")
def client_ip(): return request.headers.get("CF-Connecting-IP") or request.remote_addr
def user_count(): return db().execute("SELECT COUNT(*) FROM users").fetchone()[0]
def rank_needed(p):
    if p == "/" or p.startswith(("/scan", "/save")): return 2
    if p.startswith(("/roster", "/enroll", "/delete", "/users", "/monthly")) or p.endswith("/delete"): return 3
    return 1

@app.before_request
def gate():
    p = request.path
    if p in ("/login", "/setup", "/logout"): return
    if user_count() == 0: return redirect("/setup")
    u = session.get("u")
    row = db().execute("SELECT * FROM users WHERE username=? AND active=1", (u,)).fetchone() if u else None
    if not row:
        session.clear(); return redirect("/login")
    g.user = row
    if request.method == "POST" and not secrets.compare_digest(request.form.get("_csrf", ""), session.get("csrf", "")): abort(400)
    if ROLES[row["role"]][1] < rank_needed(p):
        return page("沒有權限", "您的角色無法使用這個功能", '<div class="card empty"><h3>需要管理員權限</h3>請聯絡管理員。<br><br><a class=btn href=/>回到首頁</a></div>', ""), 403

def start_session(username):
    session.clear(); session["u"] = username; session["csrf"] = secrets.token_hex(16); session.permanent = True

def auth_page(title, sub, form):
    return f"""<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>{title}</title>{FAVICON}<style>{CSS}</style>
{FXBG}<main style="max-width:440px;padding-top:9vh"><div class=logo style="margin-bottom:26px;font-size:22px;text-align:center">影響策略中心<small>MEETING CHECK-IN</small></div>
<form class=card method=post><h3 style="font-size:20px">{title}</h3><div class=sub style="margin:-6px 0 18px;font-size:14px">{sub}</div>{form}</form></main><script>{JS}</script>"""

EYE = ('<button type=button class=eye aria-label="顯示或隱藏密碼"><svg viewBox="0 0 24 24" stroke-linecap=round stroke-linejoin=round>'
       '<g class=on_><path d="M2 12s3.6-6.5 10-6.5S22 12 22 12s-3.6 6.5-10 6.5S2 12 2 12z"/><circle cx=12 cy=12 r=3.2 /></g>'
       '<g class=off><path d="M3 3l18 18M10.6 5.7A10 10 0 0 1 12 5.5c6.4 0 10 6.5 10 6.5a17 17 0 0 1-3.2 3.9M6.4 6.9C3.7 8.7 2 12 2 12s3.6 6.5 10 6.5c1.6 0 3-.4 4.2-1M9.9 9.9a3.2 3.2 0 0 0 4.2 4.2"/></g></svg></button>')
def pwin(name, extra="", ph="", style=""):
    return f'<div class=pw style="{style}"><input type=password name={name} {extra} placeholder="{ph}" required>{EYE}</div>'

def err(m): return f'<div style="color:var(--no);font-weight:700;margin:10px 0;min-height:22px">{E(m)}</div>'
FIELD = lambda lab, name, typ="text", extra="": (f'<label class=f>{lab}</label>' + (pwin(name, extra, style="margin-bottom:14px") if typ == "password"
        else f'<input type={typ} name={name} {extra} style="margin-bottom:14px" required>'))

@app.route("/setup", methods=["GET", "POST"])
def setup():
    if user_count() > 0: return redirect("/login")
    if not is_local():
        return auth_page("尚未初始化", "請先在安裝系統的那台電腦上開啟本頁，建立第一個管理員帳號。", "")
    m = ""
    if request.method == "POST":
        f = request.form; dn = f["username"].strip(); un = dn.lower()
        if not re.fullmatch(NAME_RE, dn): m = NAME_MSG
        elif pw_err(f["password"]): m = pw_err(f["password"])
        elif f["password"] != f["password2"]: m = "兩次密碼不一致"
        else:
            db().execute("INSERT INTO users(username,display,pw_hash,role,active,created) VALUES(?,?,?,?,1,?)",
                         (un, dn, generate_password_hash(f["password"]), "admin", datetime.datetime.now().isoformat(timespec="minutes"))).connection.commit()
            start_session(un); return redirect("/")
    return auth_page("建立管理員帳號", "第一次使用，請先建立管理員。之後可在「帳號權限」新增其他人。",
        FIELD("姓名（同時也是登入帳號）", "username", extra='placeholder="例如：王小明" autocapitalize=off autocomplete=username')
        + FIELD("密碼（須含英文與數字）", "password", "password", "autocomplete=new-password") + FIELD("再輸入一次密碼", "password2", "password", "autocomplete=new-password")
        + err(m) + '<input class=go type=submit value="建立並進入" style="width:100%">')

@app.route("/login", methods=["GET", "POST"])
def login():
    if user_count() == 0: return redirect("/setup")
    m = ""
    if request.method == "POST":
        un = request.form.get("username", "").strip().lower(); key = f"{client_ip()}|{un}"; now = time.time()
        _fails[key] = [t for t in _fails.get(key, []) if now - t < 300]
        row = db().execute("SELECT * FROM users WHERE username=?", (un,)).fetchone()
        ok = check_password_hash(row["pw_hash"] if row else DUMMY_HASH, request.form.get("password", ""))
        if len(_fails[key]) >= 5: m = "嘗試次數過多，請 5 分鐘後再試。"
        elif ok and row and row["active"]:
            c = db(); c.execute("UPDATE users SET last_login=? WHERE username=?", (datetime.datetime.now().isoformat(timespec="minutes"), un)); c.commit()
            start_session(un); r = redirect("/")
            if request.form.get("remember"): r.set_cookie("remember_user", un, max_age=86400 * 90, httponly=True, samesite="Lax")
            else: r.delete_cookie("remember_user")
            return r
        else:
            _fails[key].append(now); m = "帳號或密碼錯誤，或帳號已停用"
    saved = request.form.get("username", "").strip() if request.method == "POST" else request.cookies.get("remember_user", "")
    remember = request.method == "GET" and bool(saved) or bool(request.form.get("remember"))
    return auth_page("登入", "僅限授權人員使用。",
        FIELD("姓名（登入帳號）", "username", extra=f'value="{E(saved)}" autocapitalize=off autocomplete=username ' + ("" if saved else "autofocus"))
        + FIELD("密碼", "password", "password", "autocomplete=current-password " + ("autofocus" if saved else ""))
        + f'<label class=chk><input type=checkbox name=remember value=1 {"checked" if remember else ""}>記住帳號</label>'
        + err(m) + '<input class=go type=submit value="登入" style="width:100%">')

@app.route("/logout")
def logout():
    session.clear(); return redirect("/login")

# ---------- 資料 ----------
def load_roster():
    return json.load(open(ROSTER)) if os.path.exists(ROSTER) else {}

def save_roster(r):
    json.dump(r, open(ROSTER, "w"), ensure_ascii=False)

def read_img(src):
    """讀圖；iPhone 的 HEIC 用 macOS 內建 sips 轉成 JPG（PIL 讀不了 HEIC）。"""
    try:
        im = Image.open(src); im.load()
    except Exception:
        import subprocess, tempfile
        if hasattr(src, "seek"): src.seek(0)
        with tempfile.TemporaryDirectory() as td:
            a, b = os.path.join(td, "in.heic"), os.path.join(td, "out.jpg")
            open(a, "wb").write(src.read() if hasattr(src, "read") else open(src, "rb").read())
            subprocess.run(["sips", "-s", "format", "jpeg", a, "--out", b], check=True, capture_output=True)
            im = Image.open(b); im.load()
    im = ImageOps.exif_transpose(im).convert("RGB")
    return cv2.cvtColor(np.array(im), cv2.COLOR_RGB2BGR)

# ---------- 偵測 / 特徵 ----------
def _detect(img):
    h, w = img.shape[:2]
    detector.setInputSize((w, h))
    _, f = detector.detect(img)
    return [] if f is None else list(f)

def detect_faces(img, tile=1280, overlap=320, max_side=4000, min_score=0.75):
    """多尺度偵測：
    ‧ 縮小圖（大臉特寫）＋原尺寸（一般）＋切塊（合照小臉）
    ‧ 圖塊內碰到「圖塊邊緣」的框是被切斷的臉，丟棄
    ‧ 全部候選依分數排序，用「包含比例」去重（分數高者優先）"""
    h, w = img.shape[:2]
    cands = []
    for side in (640, 1280):                       # 縮小版：大臉變中等大小才偵測得準
        sc = side / max(h, w)
        if sc < 1:
            for f in _detect(cv2.resize(img, None, fx=sc, fy=sc)):
                f = f.copy(); f[0:14] /= sc; cands.append(f)
    s = min(1.0, max_side / max(h, w))
    big = cv2.resize(img, None, fx=s, fy=s) if s < 1 else img
    H, W = big.shape[:2]
    for f in _detect(big):
        f = f.copy(); f[0:14] /= s; cands.append(f)
    if max(H, W) > tile * 1.2:
        step = tile - overlap
        for y in range(0, max(H - overlap, 1), step):
            for x in range(0, max(W - overlap, 1), step):
                crop = big[y:y + tile, x:x + tile]; ch, cw = crop.shape[:2]
                for f in _detect(crop):
                    fx, fy, fw, fh = f[:4]; m = 4
                    if (fx < m and x > 0) or (fy < m and y > 0) or (fx + fw > cw - m and x + cw < W) \
                            or (fy + fh > ch - m and y + ch < H):
                        continue
                    f = f.copy(); f[0:14:2] += x; f[1:14:2] += y; f[0:14] /= s; cands.append(f)
    cands = [f for f in cands if f[14] >= min_score]
    cands.sort(key=lambda f: -f[14])
    keep = []
    for f in cands:
        if all(_overlap(f, k) < 0.3 for k in keep):
            keep.append(f)
    return keep

def _overlap(a, b):
    """交集 / 較小框面積：小框被大框包住時也算重複。"""
    iw = max(0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
    ih = max(0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    return iw * ih / (min(a[2] * a[3], b[2] * b[3]) + 1e-9)

def _iou(a, b):
    ax2, ay2, bx2, by2 = a[0] + a[2], a[1] + a[3], b[0] + b[2], b[1] + b[3]
    iw = max(0, min(ax2, bx2) - max(a[0], b[0])); ih = max(0, min(ay2, by2) - max(a[1], b[1]))
    inter = iw * ih
    return inter / (a[2] * a[3] + b[2] * b[3] - inter + 1e-9)

def embed(img, f):
    return recognizer.feature(recognizer.alignCrop(img, f.reshape(1, -1)[0].astype(np.float32)))[0]

def cos(a, b):
    a, b = np.asarray(a), np.asarray(b)
    return float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9))

# ---------- 比對（一張臉只能對應一個人、一個人只能對應一張臉） ----------
def match(face_embs, roster, thresh):
    pairs = []
    for fi, e in enumerate(face_embs):
        for pid, p in roster.items():
            pairs.append((max(cos(e, x) for x in p["emb"]), fi, pid))
    pairs.sort(reverse=True)
    used_f, used_p, res = set(), set(), {}
    for sc, fi, pid in pairs:
        if sc < thresh: break
        if fi in used_f or pid in used_p: continue
        used_f.add(fi); used_p.add(pid); res[pid] = (fi, sc)
    return res

_font_cache = {}
def font(sz):
    if sz not in _font_cache:
        for p in ("/System/Library/Fonts/PingFang.ttc", "/System/Library/Fonts/STHeiti Medium.ttc",
                  "/Library/Fonts/Arial Unicode.ttf"):
            if os.path.exists(p):
                try: _font_cache[sz] = ImageFont.truetype(p, sz); break
                except Exception: pass
        else:
            _font_cache[sz] = ImageFont.load_default()
    return _font_cache[sz]

def annotate(img, faces, labels):
    im = Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB)); dr = ImageDraw.Draw(im)
    fs = max(14, int(max(img.shape[:2]) / 90)); lw = max(2, fs // 8)
    for f, (txt, ok) in zip(faces, labels):
        x, y, w, h = [int(v) for v in f[:4]]
        col = (143, 184, 150) if ok else (212, 125, 120)
        dr.rectangle([x, y, x + w, y + h], outline=col, width=lw)
        tw = dr.textlength(txt, font=font(fs))
        dr.rectangle([x, max(0, y - fs - 6), x + tw + 8, max(fs + 6, y)], fill=col)
        dr.text((x + 4, max(0, y - fs - 4)), txt, fill=(30, 32, 35), font=font(fs))
    return im

# ---------- 資料庫（出席紀錄） ----------
def db():
    c = sqlite3.connect(DB, timeout=10); c.row_factory = sqlite3.Row
    return c

def init_db():
    """建表與資料遷移：只在啟動時執行一次（避免每次連線都留下未提交的寫入而互相鎖住）。"""
    c = db()
    c.executescript("""CREATE TABLE IF NOT EXISTS meetings(id TEXT PRIMARY KEY, date TEXT, name TEXT, faces INT, created TEXT);
    CREATE TABLE IF NOT EXISTS attendance(meeting_id TEXT, pid TEXT, name TEXT, status TEXT, source TEXT,
        PRIMARY KEY(meeting_id, pid));
    CREATE TABLE IF NOT EXISTS users(username TEXT PRIMARY KEY, display TEXT, pw_hash TEXT, role TEXT, active INT DEFAULT 1, created TEXT, last_login TEXT);""")
    if "recorded_by" not in [r[1] for r in c.execute("PRAGMA table_info(meetings)")]:
        c.execute("ALTER TABLE meetings ADD COLUMN recorded_by TEXT")
    c.execute("UPDATE users SET active=0 WHERE role NOT IN ('admin','recorder')")
    c.commit(); c.close()

init_db()

def save_thumb(img, f, pid):
    x, y, w, h = [int(v) for v in f[:4]]; m = int(max(w, h) * 0.3)
    H, W = img.shape[:2]
    crop = img[max(0, y - m):min(H, y + h + m), max(0, x - m):min(W, x + w + m)]
    cv2.imwrite(os.path.join(DATA, "faces", pid + ".jpg"), cv2.resize(crop, (200, 200)))

# ---------- 外觀 ----------
CSS = """
:root{color-scheme:dark;--bg:#1e2023;--card:#282b2f;--card2:#30343a;--line:#3a3e44;--ink:#e9e4dc;--mut:#9c978e;
--brand:#d4a59a;--brand2:#c8ab86;--brandbg:#3a302f;
--ok:#a9c4aa;--okbg:#2c3731;--no:#dc9d99;--nobg:#3b2d2d;--sky:#9db3c6;--skybg:#2a3540;--vio:#bbaac8;--viobg:#342f3c;--amb:#d3b27a;
--sh:0 14px 34px -16px rgba(0,0,0,.65)}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}html{-webkit-font-smoothing:antialiased}
body{margin:0;font:16px/1.55 -apple-system,BlinkMacSystemFont,'SF Pro Text','PingFang TC','Noto Sans TC',sans-serif;background:var(--bg);color:var(--ink);
background-image:radial-gradient(900px 420px at 88% -140px,rgba(212,165,154,.13) 0,transparent 70%),radial-gradient(700px 380px at -10% -120px,rgba(200,171,134,.10) 0,transparent 70%);background-repeat:no-repeat}
a{color:var(--brand);text-decoration:none}
::placeholder{color:#767168}
header{position:sticky;top:0;z-index:20;background:rgba(30,32,35,.82);backdrop-filter:saturate(1.4) blur(14px);-webkit-backdrop-filter:saturate(1.4) blur(14px);border-bottom:1px solid var(--line)}
.hd{max-width:1160px;margin:0 auto;padding:12px 28px;display:flex;align-items:center;gap:28px}
.logo{font-weight:800;font-size:19px;letter-spacing:-.3px;line-height:1.1;white-space:nowrap}
.logo small{display:block;font-size:11px;font-weight:700;letter-spacing:2px;color:var(--brand);margin-top:3px}
nav.tabs{display:flex;gap:4px;margin-left:auto}.me{display:flex;align-items:center;gap:10px;font-size:13px;font-weight:700;white-space:nowrap}.me a{color:var(--ink)}
nav.tabs a{padding:9px 18px;border-radius:99px;color:var(--mut);font-weight:600;font-size:15px;transition:.15s}
nav.tabs a:hover{background:var(--card2);color:var(--ink)}nav.tabs a.on{background:var(--ink);color:var(--bg)}
main{max-width:1160px;margin:0 auto;padding:38px 28px 80px}
.top{display:flex;justify-content:space-between;align-items:flex-end;gap:16px;flex-wrap:wrap;margin-bottom:28px}
h1{margin:0;font-size:40px;line-height:1.1;letter-spacing:-1.5px;font-weight:800}
.sub{color:var(--mut);margin-top:8px;font-size:15px}h3{margin:0 0 14px;font-size:16px;font-weight:700}
.card{background:var(--card);border:1px solid var(--line);border-radius:24px;padding:26px;box-shadow:var(--sh)}
.grid{display:grid;gap:18px}.g2{grid-template-columns:1.5fr 1fr}.g4{grid-template-columns:repeat(4,1fr)}
.stat{padding:20px 24px;border:0;box-shadow:none}.stat span{display:block;font-size:13px;font-weight:600;margin-bottom:8px;opacity:.7}
.stat b{display:block;font-size:38px;line-height:1;letter-spacing:-1.5px;font-weight:800}
.g4>.stat:nth-child(4n+1){background:#3a302f}.g4>.stat:nth-child(4n+2){background:#2c3731}.g4>.stat:nth-child(4n+3){background:#342f3c}.g4>.stat:nth-child(4n){background:#3b372b}
.btn,button,input[type=submit]{display:inline-flex;align-items:center;justify-content:center;gap:8px;background:var(--ink);color:var(--bg);border:0;border-radius:99px;padding:13px 26px;min-height:46px;font:700 15px inherit;font-family:inherit;cursor:pointer;transition:.18s}
.btn:hover,button:hover,input[type=submit]:hover{background:var(--brand);color:var(--bg);transform:translateY(-1px);box-shadow:0 12px 24px -10px rgba(212,165,154,.45)}
.btn.sec,button.sec{background:transparent;color:var(--ink);border:1.5px solid #5a5e65}.btn.sec:hover{background:var(--ink);color:var(--bg)}
.go{background:linear-gradient(120deg,var(--brand),var(--brand2));color:#2a2321}
button.dng{background:var(--nobg);color:var(--no);padding:8px 16px;min-height:36px;font-size:13px}button.dng:hover{background:var(--no);color:var(--bg);box-shadow:none}
input[type=text],input[type=password],input[type=date],input[type=month]{width:100%;padding:12px 14px;min-height:48px;border:1.5px solid var(--line);border-radius:14px;background:var(--card2);color:var(--ink);font:inherit;font-size:16px}
input:focus{outline:0;border-color:var(--brand);box-shadow:0 0 0 4px rgba(212,165,154,.16)}
label.f{display:block;font-size:13px;font-weight:700;color:var(--mut);margin-bottom:7px}
.drop{display:block;border:2px dashed #5f4f4b;border-radius:22px;padding:42px 20px;text-align:center;cursor:pointer;transition:.2s;background:var(--card2)}
.drop:hover,.drop.dz{border-color:var(--brand);background:var(--brandbg)}
.drop b{display:block;font-size:19px;letter-spacing:-.3px}.drop span{display:block;color:var(--mut);font-size:14px;margin-top:4px}.drop img{max-height:220px;max-width:100%;border-radius:14px;margin-top:14px}
.drop input{display:none}
.chip{display:inline-flex;align-items:center;padding:4px 12px;border-radius:99px;font-size:12px;font-weight:700;white-space:nowrap}
.chip.ok{background:var(--okbg);color:var(--ok)}.chip.no{background:var(--nobg);color:var(--no)}.chip.mu{background:var(--card2);color:var(--mut)}
.chip.t1{background:var(--skybg);color:var(--sky)}.chip.t2{background:var(--viobg);color:var(--vio)}
.av{width:42px;height:42px;border-radius:50%;object-fit:cover;display:inline-grid;place-items:center;color:#1e2023;font-weight:700;flex:none;box-shadow:0 0 0 2px var(--card),0 0 0 3.5px var(--line)}
.av.lg{width:68px;height:68px;font-size:24px}.av.sm{width:30px;height:30px;font-size:12px;box-shadow:0 0 0 2px var(--card)}
.stack{display:flex}.stack .av{margin-left:-10px}.stack .av:first-child{margin-left:0}
.people{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:14px}
.pcard{display:flex;align-items:center;gap:14px;padding:16px;border:1px solid var(--line);border-radius:22px;background:var(--card);box-shadow:var(--sh)}
.pcard .n{font-weight:700;font-size:17px}.pcard .s{font-size:12px;color:var(--mut)}.pcard form{margin-left:auto}
label.pc{display:flex;align-items:center;gap:14px;padding:12px 16px;min-height:64px;border:2px solid var(--line);border-radius:18px;cursor:pointer;margin-bottom:10px;transition:.15s;background:var(--card)}
label.pc input{display:none}label.pc .t{margin-left:auto;font-size:13px;font-weight:800;color:var(--no);background:var(--nobg);padding:5px 13px;border-radius:99px}
label.pc:has(input:checked){border-color:var(--ok);background:var(--okbg)}label.pc:has(input:checked) .t{color:var(--ok);background:rgba(169,196,170,.16)}
label.pc .t:after{content:"缺席"}label.pc:has(input:checked) .t:after{content:"出席"}
label.pc .a{font-size:12px;color:var(--mut);display:block}
.photo{width:100%;border-radius:18px;display:block}
table{border-collapse:separate;border-spacing:0;width:100%;font-size:14px}
th{font-size:12px;font-weight:700;color:var(--mut);text-align:center;padding:12px 8px;border-bottom:1.5px solid var(--line);white-space:nowrap;background:var(--card)}
td{padding:10px 8px;border-bottom:1px solid var(--line);text-align:center}tr:last-child td{border-bottom:0}
th.l,td.l{text-align:left;position:sticky;left:0;background:var(--card);z-index:1;padding-left:14px;box-shadow:8px 0 8px -8px rgba(0,0,0,.5)}
.chk{display:flex;align-items:center;gap:9px;font-size:14px;font-weight:600;color:var(--mut);margin:-2px 0 6px;cursor:pointer;min-height:36px}.chk input{width:19px;height:19px;accent-color:var(--brand);margin:0}
.hero{text-align:center;margin:6px 0 34px}
.bigtitle{margin:0 0 16px;font-size:clamp(32px,5vw,48px);line-height:1.1;font-weight:800;letter-spacing:-1.5px}
.pills{display:flex;gap:10px;justify-content:center;flex-wrap:wrap}
.pill{display:inline-block;padding:9px 22px;border-radius:99px;font-weight:700;font-size:16px;background:var(--card2);border:1.5px solid var(--line)}
.pill.dark{background:var(--ink);border-color:var(--ink);color:var(--bg)}
.pw{position:relative}.pw input{padding-right:54px}
.eye,.eye:hover{position:absolute;right:5px;top:4px;width:40px;height:40px;min-height:0;padding:0;border-radius:50%;background:none;color:var(--mut);box-shadow:none;transform:none}
.eye:hover{background:var(--brandbg);color:var(--brand)}.eye svg{width:21px;height:21px;fill:none;stroke:currentColor;stroke-width:1.8}
.eye .off{display:none}.eye.on .off{display:block}.eye.on .on_{display:none}.eye.on{color:var(--brand)}
.sc{overflow-x:auto;-webkit-overflow-scrolling:touch;border-radius:16px}
td.l .row{flex-wrap:nowrap}td.l b{white-space:nowrap}th.l,td.l{min-width:112px}
.dot{display:inline-grid;place-items:center;width:30px;height:30px;border-radius:10px;font-weight:700;font-size:12px}
.dot.p{background:var(--okbg);color:var(--ok)}.dot.a{background:var(--nobg);color:var(--no)}.dot.n{color:var(--mut);opacity:.5}
.bar{display:inline-block;width:70px;height:8px;border-radius:9px;background:var(--card2);vertical-align:middle;margin-right:8px;overflow:hidden}.bar i{display:block;height:100%;border-radius:9px}
.bars{display:flex;align-items:flex-end;gap:10px;height:130px;padding-top:6px;overflow-x:auto}.bars div{flex:1;min-width:30px;text-align:center;font-size:11px;color:var(--mut);display:flex;flex-direction:column;justify-content:flex-end;height:100%}
.bars i{display:block;border-radius:10px 10px 4px 4px;background:linear-gradient(180deg,var(--brand2),var(--brand));margin:4px 0;min-height:5px;opacity:.9}.bars b{color:var(--ink);font-size:13px}
.mn{display:flex;align-items:center;gap:8px}.mn a{width:44px;height:44px;border-radius:50%;border:1.5px solid #5a5e65;display:grid;place-items:center;background:var(--card);color:var(--ink);font-size:20px}
.mn a:hover{background:var(--ink);color:var(--bg)}
.mn span{font-weight:800;font-size:19px;min-width:118px;text-align:center;letter-spacing:-.3px}
.empty{text-align:center;padding:54px 20px;color:var(--mut)}.empty h3{color:var(--ink);font-size:20px}
details summary{cursor:pointer;color:var(--mut);font-size:14px;margin-top:16px;padding:6px 0}
.row{display:flex;align-items:center;gap:12px}.sp{flex:1}
.list a.it{display:flex;align-items:center;gap:14px;padding:14px 6px;border-bottom:1px solid var(--line);color:inherit;flex-wrap:wrap}.list a.it:last-child{border:0}
.list a.it:hover{background:var(--card2)}.dt{width:56px;text-align:center;line-height:1.05;border-radius:16px;background:var(--brandbg);color:var(--brand);padding:8px 0;font-weight:800;font-size:22px;flex:none}.dt small{display:block;font-size:11px;font-weight:700}
.seg{display:flex;background:var(--card2);border-radius:99px;padding:4px;gap:2px}
.seg label,.seg a{flex:1;text-align:center;padding:10px 16px;border-radius:99px;cursor:pointer;font-size:14px;font-weight:700;color:var(--mut);white-space:nowrap;min-height:42px;display:grid;place-items:center}
.seg input{display:none}.seg label:has(input:checked),.seg a.on{background:var(--ink);color:var(--bg)}
.notice{background:#3b372b;color:#dccb9f;border-radius:16px;padding:14px 18px;margin-bottom:18px;font-size:14px;font-weight:600}
.pin{background:#151618;color:var(--ink);border:1px solid var(--line);border-radius:22px;padding:20px 24px}.pin b{font-size:26px;color:var(--brand2)}.pin small{opacity:.7}
#ld{position:fixed;inset:0;background:rgba(30,32,35,.86);backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px);display:none;place-items:center;z-index:99;text-align:center}
#ld.on{display:grid}#ld .sp2{width:48px;height:48px;border:5px solid var(--line);border-top-color:var(--brand);border-radius:50%;animation:r .9s linear infinite;margin:0 auto 14px}
@keyframes r{to{transform:rotate(360deg)}}
@media(max-width:860px){
.me{margin-left:auto}.me .chip{display:none} header{backdrop-filter:none;-webkit-backdrop-filter:none;background:var(--bg);position:static}.hd{padding:14px 18px}nav.tabs{position:fixed;left:0;right:0;bottom:0;margin:0;padding:8px 10px calc(8px + env(safe-area-inset-bottom));background:rgba(36,38,42,.94);backdrop-filter:blur(14px);-webkit-backdrop-filter:blur(14px);border-top:1px solid var(--line);justify-content:space-around;z-index:30;gap:0}
 nav.tabs a{flex:1;text-align:center;padding:11px 2px;font-size:13px;border-radius:14px}
 main{padding:22px 16px calc(100px + env(safe-area-inset-bottom))}h1{font-size:32px}.card{padding:20px;border-radius:20px}
 .g2{grid-template-columns:1fr}.g4{grid-template-columns:1fr 1fr;gap:12px}.stat b{font-size:32px}.stat{padding:16px 18px}
 .people{grid-template-columns:1fr}.top{margin-bottom:20px}.mn span{min-width:96px;font-size:17px}
 .enr{grid-template-columns:1fr!important}.two{grid-template-columns:1fr!important}
 .drop{padding:34px 14px}.seg label,.seg a{padding:10px 6px;font-size:13px}.mn{flex-wrap:wrap}.top>div:last-child{width:100%}.top .row{justify-content:space-between}}
"""
NAV = [("/", "今日簽到", 2), ("/roster", "人員名冊", 3), ("/monthly", "月報表", 3), ("/records", "歷史會議", 1), ("/users", "帳號權限", 3)]
JS = """
document.addEventListener('click',e=>{const b=e.target.closest('.eye');if(!b)return;const i=b.parentElement.querySelector('input');
 const show=i.type==='password';i.type=show?'text':'password';b.classList.toggle('on',show);i.focus()});
const dx=document.getElementById('dtx');
if(dx){const wx=document.getElementById('wdx');
 const tick=()=>{const d=new Date();dx.textContent=d.getFullYear()+' 年 '+(d.getMonth()+1)+' 月 '+d.getDate()+' 日';wx.textContent='星期'+'日一二三四五六'[d.getDay()]};tick();setInterval(tick,60000)}
const ld=document.getElementById('ld');
document.querySelectorAll('form[data-load]').forEach(f=>f.addEventListener('submit',()=>{ld.querySelector('b').textContent=f.dataset.load;ld.classList.add('on')}));
document.querySelectorAll('.drop').forEach(d=>{const i=d.querySelector('input');
 const show=()=>{const fs=[...i.files];if(!fs.length)return;const t=d.querySelector('b');t.textContent=fs.length>1?fs.length+' 張照片已選擇':fs[0].name;
  d.querySelectorAll('img').forEach(x=>x.remove());if(fs.length==1&&/^image\\/(jpe?g|png|webp)/.test(fs[0].type)){const im=new Image();im.src=URL.createObjectURL(fs[0]);d.appendChild(im)}};
 i.addEventListener('change',show);
 ['dragenter','dragover'].forEach(e=>d.addEventListener(e,ev=>{ev.preventDefault();d.classList.add('dz')}));
 ['dragleave','drop'].forEach(e=>d.addEventListener(e,ev=>{ev.preventDefault();d.classList.remove('dz')}));
 d.addEventListener('drop',ev=>{i.files=ev.dataTransfer.files;show()})});
const cnt=document.getElementById('cnt');if(cnt){const u=()=>{cnt.textContent=document.querySelectorAll('label.pc input:checked').length};
 document.querySelectorAll('label.pc input').forEach(x=>x.addEventListener('change',u));u()}
"""
FXBG = '<div class=fxbg aria-hidden=true><i class=b1></i><i class=b2></i><i class=b3></i><div class=fxgrid></div><canvas id=fxc></canvas></div><div id=glow></div>'
FXCSS = r"""
/* ===== FX: aurora / spotlight / tilt / reveal ===== */
body{background-image:none;position:relative}
.fxbg{position:fixed;inset:0;z-index:-1;overflow:hidden;pointer-events:none;background:radial-gradient(1200px 700px at 50% -10%,#262a30 0,#1a1c1f 70%)}
.fxbg i{position:absolute;border-radius:50%;filter:blur(90px);opacity:.55;will-change:transform}
.fxbg .b1{width:620px;height:620px;left:-140px;top:-160px;background:radial-gradient(circle,#d4a59a 0,transparent 68%);animation:fl1 19s ease-in-out infinite alternate}
.fxbg .b2{width:560px;height:560px;right:-120px;top:12%;background:radial-gradient(circle,#9db3c6 0,transparent 68%);opacity:.38;animation:fl2 23s ease-in-out infinite alternate}
.fxbg .b3{width:700px;height:700px;left:28%;bottom:-340px;background:radial-gradient(circle,#bbaac8 0,transparent 68%);opacity:.36;animation:fl3 27s ease-in-out infinite alternate}
@keyframes fl1{to{transform:translate(260px,180px) scale(1.25)}}@keyframes fl2{to{transform:translate(-300px,140px) scale(.85)}}@keyframes fl3{to{transform:translate(-240px,-120px) scale(1.2)}}
.fxgrid{position:absolute;inset:0;background-image:linear-gradient(rgba(233,228,220,.045) 1px,transparent 1px),linear-gradient(90deg,rgba(233,228,220,.045) 1px,transparent 1px);background-size:56px 56px;
-webkit-mask-image:radial-gradient(ellipse 70% 60% at 50% 30%,#000 0,transparent 78%);mask-image:radial-gradient(ellipse 70% 60% at 50% 30%,#000 0,transparent 78%)}
#fxc{position:absolute;inset:0;width:100%;height:100%}
#glow{position:fixed;left:0;top:0;width:520px;height:520px;margin:-260px 0 0 -260px;border-radius:50%;pointer-events:none;z-index:0;opacity:0;transition:opacity .4s;
background:radial-gradient(circle,rgba(212,165,154,.13) 0,transparent 62%);will-change:transform}
header{background:rgba(26,28,31,.6)}
main,header{position:relative;z-index:1}
/* logo + title shimmer */
.logo{background:linear-gradient(100deg,#e9e4dc 20%,#d4a59a 45%,#c8ab86 55%,#e9e4dc 80%);background-size:250% 100%;-webkit-background-clip:text;background-clip:text;color:transparent;animation:shine 6s linear infinite}
.logo small{-webkit-text-fill-color:var(--brand)}
.logo:before{content:"";display:inline-block;width:9px;height:9px;border-radius:50%;background:var(--ok);margin-right:9px;vertical-align:2px;-webkit-text-fill-color:initial;box-shadow:0 0 0 0 rgba(169,196,170,.6);animation:ping 2.2s infinite}
@keyframes ping{70%{box-shadow:0 0 0 10px rgba(169,196,170,0)}100%{box-shadow:0 0 0 0 rgba(169,196,170,0)}}
@keyframes shine{to{background-position:-250% 0}}
.bigtitle,h1{background:linear-gradient(100deg,#e9e4dc 0,#e9e4dc 30%,#d4a59a 48%,#c8ab86 55%,#e9e4dc 72%,#e9e4dc 100%);background-size:260% 100%;-webkit-background-clip:text;background-clip:text;color:transparent;animation:shine 7s linear infinite}
.bigtitle:has(.ch),h1:has(.ch){background:none;animation:none;color:var(--ink)}
.bigtitle .ch,h1 .ch{display:inline-block;background:linear-gradient(100deg,#e9e4dc 0,#e9e4dc 30%,#d4a59a 48%,#c8ab86 55%,#e9e4dc 72%,#e9e4dc 100%);background-size:260% 100%;-webkit-background-clip:text;background-clip:text;color:transparent;animation:chup .7s cubic-bezier(.2,.8,.2,1) both,shine 7s linear infinite}
@keyframes chup{from{opacity:0;transform:translateY(.55em) rotateX(70deg);filter:blur(6px)}}
/* nav */
nav.tabs{position:relative}
nav.tabs a{position:relative;overflow:hidden}
nav.tabs a.on{background:linear-gradient(120deg,var(--ink),#d9cfc2);box-shadow:0 8px 22px -8px rgba(212,165,154,.6)}
/* cards: spotlight + glowing edge */
.card,.pcard{position:relative;background:linear-gradient(160deg,rgba(44,47,52,.82),rgba(36,39,43,.82));-webkit-backdrop-filter:blur(10px);backdrop-filter:blur(10px);transform-style:preserve-3d;transition:transform .25s ease,border-color .3s,box-shadow .3s}
.card:before,.pcard:before{content:"";position:absolute;inset:0;border-radius:inherit;pointer-events:none;opacity:0;transition:opacity .3s;
background:radial-gradient(380px circle at var(--mx,50%) var(--my,50%),rgba(212,165,154,.16),transparent 60%)}
.card:after,.pcard:after{content:"";position:absolute;inset:-1px;border-radius:inherit;padding:1px;pointer-events:none;opacity:0;transition:opacity .3s;
background:radial-gradient(260px circle at var(--mx,50%) var(--my,50%),rgba(233,200,180,.95),transparent 65%);-webkit-mask:linear-gradient(#000 0 0) content-box,linear-gradient(#000 0 0);-webkit-mask-composite:xor;mask-composite:exclude}
.card:hover:before,.card:hover:after,.pcard:hover:before,.pcard:hover:after{opacity:1}
.card:hover,.pcard:hover{box-shadow:0 30px 60px -28px rgba(0,0,0,.8),0 0 40px -14px rgba(212,165,154,.35)}
.stat{background-blend-mode:screen}
.stat b{background:linear-gradient(180deg,#fff,rgba(255,255,255,.65));-webkit-background-clip:text;background-clip:text;color:transparent}
/* reveal */
.rv{opacity:0;transform:translateY(26px) scale(.985);filter:blur(6px);transition:opacity .8s cubic-bezier(.2,.8,.2,1),transform .8s cubic-bezier(.2,.8,.2,1),filter .8s}
.rv.in{opacity:1;transform:none;filter:none}
body.go-out main{opacity:0;transform:translateY(-10px);transition:.25s}
/* buttons */
.btn,button,input[type=submit]{position:relative;overflow:hidden}
.go{background:linear-gradient(110deg,#d4a59a,#e0c09a,#c8ab86,#d4a59a);background-size:250% 100%;animation:shine 5s linear infinite;box-shadow:0 10px 30px -10px rgba(212,165,154,.7)}
.go:before,.btn:before,button:not(.eye):not(.dng):before{content:"";position:absolute;top:0;left:-70%;width:45%;height:100%;background:linear-gradient(100deg,transparent,rgba(255,255,255,.45),transparent);transform:skewX(-20deg);transition:left .7s}
.go:hover:before,.btn:hover:before,button:not(.eye):not(.dng):hover:before{left:130%}
.go:hover{background-size:250% 100%;color:#2a2321;box-shadow:0 18px 40px -10px rgba(224,192,154,.75);transform:translateY(-2px) scale(1.02)}
.rip{position:absolute;border-radius:50%;background:rgba(255,255,255,.5);transform:scale(0);animation:rp .6s ease-out forwards;pointer-events:none}
@keyframes rp{to{transform:scale(4);opacity:0}}
/* drop zone: radar */
.drop{position:relative;overflow:hidden;background:linear-gradient(160deg,rgba(48,52,58,.8),rgba(40,43,47,.8));border-color:rgba(212,165,154,.45);animation:dpulse 3.2s ease-in-out infinite}
@keyframes dpulse{50%{border-color:rgba(212,165,154,.95);box-shadow:0 0 36px -10px rgba(212,165,154,.5) inset}}
.drop:before{content:"";position:absolute;left:0;right:0;top:-30%;height:30%;background:linear-gradient(180deg,transparent,rgba(212,165,154,.16),transparent);animation:sweep 3.6s linear infinite;pointer-events:none}
@keyframes sweep{to{top:110%}}
.drop b{position:relative;font-size:21px}
.drop:hover{transform:scale(1.01)}
.drop.has:after,.scanwrap:after{content:"";position:absolute;left:0;right:0;height:3px;background:linear-gradient(90deg,transparent,#a9c4aa,transparent);box-shadow:0 0 18px 4px rgba(169,196,170,.7);animation:laser 2.2s ease-in-out infinite;pointer-events:none}
@keyframes laser{0%,100%{top:0}50%{top:100%}}
.scanwrap{position:relative;overflow:hidden;border-radius:18px}
.scanwrap img{animation:unveil 1.4s cubic-bezier(.2,.8,.2,1) both}
@keyframes unveil{from{clip-path:inset(0 0 100% 0);filter:brightness(2) saturate(0)}to{clip-path:inset(0);filter:none}}
.scanwrap:after{animation:laser1 1.4s ease-out 1 forwards}
@keyframes laser1{0%{top:0;opacity:1}95%{top:calc(100% - 3px);opacity:1}100%{top:100%;opacity:0}}
/* list items / chips / dots */
label.pc{animation:slidein .55s cubic-bezier(.2,.8,.2,1) both}
@keyframes slidein{from{opacity:0;transform:translateX(-24px)}}
label.pc:hover{transform:translateX(5px);border-color:#6b6f77}
label.pc:has(input:checked){box-shadow:0 0 26px -10px rgba(169,196,170,.65)}
.chip.ok{box-shadow:0 0 14px -4px rgba(169,196,170,.55)}
.dot{transition:transform .18s}.dot:hover{transform:scale(1.35) rotate(-6deg)}.dot.p{box-shadow:0 0 12px -3px rgba(169,196,170,.5)}.dot.a{box-shadow:0 0 12px -3px rgba(220,157,153,.45)}
.bars i{transform-origin:bottom;animation:grow 1s cubic-bezier(.2,.8,.2,1) both;box-shadow:0 0 18px -4px rgba(212,165,154,.6)}
@keyframes grow{from{transform:scaleY(0)}}
.bar i{animation:growx 1.1s cubic-bezier(.2,.8,.2,1) both;transform-origin:left}
@keyframes growx{from{transform:scaleX(0)}}
tr:hover td{background:rgba(212,165,154,.06)}tr:hover td.l{background:#2f3236}
.list a.it{transition:.2s}.list a.it:hover{padding-left:16px;background:linear-gradient(90deg,rgba(212,165,154,.12),transparent)}
.av{transition:transform .25s}.av:hover{transform:scale(1.18) rotate(-4deg)}
.pill.dark{background:linear-gradient(120deg,var(--ink),#d9cfc2);box-shadow:0 8px 24px -8px rgba(233,228,220,.4)}
.pill{backdrop-filter:blur(8px)}
/* loader: face scanner */
#ld{background:rgba(18,19,21,.88)}
#ld .sp2{display:none}
.scan{position:relative;width:150px;height:150px;margin:0 auto 22px}
.scan i{position:absolute;width:34px;height:34px;border:3px solid var(--brand);filter:drop-shadow(0 0 8px rgba(212,165,154,.8))}
.scan i:nth-child(1){left:0;top:0;border-right:0;border-bottom:0;border-radius:12px 0 0 0}.scan i:nth-child(2){right:0;top:0;border-left:0;border-bottom:0;border-radius:0 12px 0 0}
.scan i:nth-child(3){left:0;bottom:0;border-right:0;border-top:0;border-radius:0 0 0 12px}.scan i:nth-child(4){right:0;bottom:0;border-left:0;border-top:0;border-radius:0 0 12px 0}
.scan u{position:absolute;left:8px;right:8px;height:3px;background:linear-gradient(90deg,transparent,var(--ok),transparent);box-shadow:0 0 20px 5px rgba(169,196,170,.7);animation:laser 1.5s ease-in-out infinite;border-radius:3px}
.scan s{position:absolute;inset:34px 38px;border:2px dashed rgba(233,228,220,.3);border-radius:50% 50% 46% 46%;animation:breathe 2s ease-in-out infinite}
@keyframes breathe{50%{transform:scale(1.08);border-color:rgba(212,165,154,.7)}}
#ld b{font-size:19px;letter-spacing:.5px}
#ld .st{color:var(--brand);font-size:13px;margin-top:6px;min-height:20px;letter-spacing:1px}
/* confetti */
#cf{position:fixed;inset:0;pointer-events:none;z-index:120}
@media(max-width:860px){header{background:rgba(26,28,31,.9);position:static}nav.tabs{position:fixed}.fxbg i{filter:blur(60px)}.fxbg .b1,.fxbg .b2{width:360px;height:360px}.card,.pcard{backdrop-filter:none;-webkit-backdrop-filter:none}#glow{display:none}}
@media(prefers-reduced-motion:reduce){*,*:before,*:after{animation-duration:.01ms!important;animation-iteration-count:1!important;transition-duration:.01ms!important}.rv{opacity:1;transform:none;filter:none}}
"""
FXJS = r"""
(()=>{
const RM=matchMedia('(prefers-reduced-motion:reduce)').matches,FINE=matchMedia('(hover:hover) and (pointer:fine)').matches;
/* split big titles into letters */
document.querySelectorAll('.bigtitle,main h1').forEach(h=>{if(h.children.length)return;const t=h.textContent;h.textContent='';
 [...t].forEach((c,i)=>{const s=document.createElement('span');s.className='ch';s.textContent=c;s.style.animationDelay=(.15+i*.07)+'s';h.appendChild(s)})});
/* scroll reveal */
const all=[...document.querySelectorAll('main .card,main .pcard,main .stat,main .hero,main .list,main .notice,main .pin,main table')];const rvEls=all.filter(e=>!all.some(o=>o!==e&&o.contains(e)));
rvEls.forEach((e,i)=>{e.classList.add('rv');e.style.transitionDelay=Math.min(i,8)*70+'ms'});
const io=new IntersectionObserver(es=>es.forEach(x=>{if(x.isIntersecting){x.target.classList.add('in');io.unobserve(x.target);setTimeout(()=>x.target.style.transitionDelay='',1100)}}),{threshold:.08});
rvEls.forEach(e=>io.observe(e));
/* stagger grids */
document.querySelectorAll('label.pc').forEach((l,i)=>l.style.animationDelay=Math.min(i,24)*45+'ms');
document.querySelectorAll('.bars i').forEach((l,i)=>l.style.animationDelay=i*60+'ms');
document.querySelectorAll('.bar i').forEach((l,i)=>l.style.animationDelay=(i%12)*50+'ms');
/* count up */
const cu=el=>{const m=el.textContent.trim().match(/^(\d+(?:\.\d+)?)(\D*)$/);if(!m||RM)return;const end=parseFloat(m[1]),dec=(m[1].split('.')[1]||'').length,suf=m[2];
 const t0=performance.now(),D=1300;const f=t=>{const p=Math.min(1,(t-t0)/D),e=1-Math.pow(1-p,4);el.textContent=(end*e).toFixed(dec)+suf;if(p<1)requestAnimationFrame(f)};requestAnimationFrame(f)};
document.querySelectorAll('.stat b').forEach(cu);
/* spotlight + tilt */
if(FINE){
 const glow=document.getElementById('glow');let gx=0,gy=0,tx=0,ty=0;
 addEventListener('mousemove',e=>{tx=e.clientX;ty=e.clientY;glow.style.opacity=1},{passive:true});
 (function lp(){gx+=(tx-gx)*.14;gy+=(ty-gy)*.14;glow.style.transform='translate('+gx+'px,'+gy+'px)';requestAnimationFrame(lp)})();
 document.addEventListener('mousemove',e=>{const c=e.target.closest('.card,.pcard');if(!c)return;const r=c.getBoundingClientRect();
  c.style.setProperty('--mx',(e.clientX-r.left)+'px');c.style.setProperty('--my',(e.clientY-r.top)+'px');
  if(c.classList.contains('stat')||c.classList.contains('pcard')||c.classList.contains('hero')){const px=(e.clientX-r.left)/r.width-.5,py=(e.clientY-r.top)/r.height-.5;
   c.style.transform='perspective(800px) rotateX('+(-py*9)+'deg) rotateY('+(px*11)+'deg) translateZ(6px)'}},{passive:true});
 document.addEventListener('mouseout',e=>{const c=e.target.closest&&e.target.closest('.stat,.pcard');if(c&&!c.contains(e.relatedTarget))c.style.transform=''},{passive:true});
 /* magnetic buttons */
 document.querySelectorAll('.go,.btn').forEach(b=>{b.addEventListener('mousemove',e=>{const r=b.getBoundingClientRect();b.style.transform='translate('+((e.clientX-r.left-r.width/2)*.18)+'px,'+((e.clientY-r.top-r.height/2)*.3-2)+'px)'});b.addEventListener('mouseleave',()=>b.style.transform='')})}
/* ripple */
document.addEventListener('click',e=>{const b=e.target.closest('.btn,button:not(.eye)');if(!b)return;const r=b.getBoundingClientRect(),s=Math.max(r.width,r.height)/2,d=document.createElement('span');
 d.className='rip';d.style.cssText='width:'+s+'px;height:'+s+'px;left:'+(e.clientX-r.left-s/2)+'px;top:'+(e.clientY-r.top-s/2)+'px';b.appendChild(d);setTimeout(()=>d.remove(),650)});
/* upload preview: laser scan */
document.querySelectorAll('.drop input').forEach(i=>i.addEventListener('change',()=>{const d=i.closest('.drop');if(i.files.length)d.classList.add('has')}));
document.querySelectorAll('img.photo').forEach(im=>{const w=document.createElement('div');w.className='scanwrap';im.parentNode.insertBefore(w,im);w.appendChild(im);setTimeout(()=>w.classList.remove('scanwrap'),1700)});
/* loader scanner */
const ld0=document.getElementById('ld');if(ld0){const c=ld0.firstElementChild,sp=c.querySelector('.sp2');
 const sc=document.createElement('div');sc.className='scan';sc.innerHTML='<i></i><i></i><i></i><i></i><s></s><u></u>';c.insertBefore(sc,sp);
 const st=document.createElement('div');st.className='st';c.appendChild(st);const msg=['DETECTING FACES','EXTRACTING FEATURES','MATCHING ROSTER','ALMOST THERE'];let k=0;
 new MutationObserver(()=>{if(ld0.classList.contains('on')&&!ld0._t){st.textContent=msg[0];ld0._t=setInterval(()=>{k=(k+1)%msg.length;st.textContent=msg[k]},1400)}}).observe(ld0,{attributes:true,attributeFilter:['class']})}
/* page transition */
document.addEventListener('click',e=>{const a=e.target.closest('a[href^="/"]');if(!a||e.metaKey||e.ctrlKey||a.target||a.hasAttribute('download')||/\.xlsx|\/img\/|\/face\//.test(a.getAttribute('href')))return;e.preventDefault();document.body.classList.add('go-out');setTimeout(()=>location.href=a.href,230)});
addEventListener('pageshow',e=>{if(e.persisted)document.body.classList.remove('go-out')});
/* particles constellation */
const cv=document.getElementById('fxc');if(cv&&!RM){const x=cv.getContext('2d');let W,H,P=[],mx=-999,my=-999;
 const rs=()=>{const r=devicePixelRatio||1;W=cv.width=innerWidth*r;H=cv.height=innerHeight*r;x.setTransform(r,0,0,r,0,0);W/=r;H/=r;
  const n=Math.round(Math.min(70,W*H/20000));P=Array.from({length:n},()=>({x:Math.random()*W,y:Math.random()*H,vx:(Math.random()-.5)*.35,vy:(Math.random()-.5)*.35,r:Math.random()*1.6+.6}))};
 rs();addEventListener('resize',rs);addEventListener('mousemove',e=>{mx=e.clientX;my=e.clientY},{passive:true});
 (function dr(){x.clearRect(0,0,W,H);for(const p of P){p.x+=p.vx;p.y+=p.vy;if(p.x<0||p.x>W)p.vx*=-1;if(p.y<0||p.y>H)p.vy*=-1;
  const dx=p.x-mx,dy=p.y-my,d=Math.hypot(dx,dy);if(d<140){p.x+=dx/d*1.2;p.y+=dy/d*1.2}
  x.beginPath();x.arc(p.x,p.y,p.r,0,6.3);x.fillStyle='rgba(233,200,180,.65)';x.fill()}
  for(let i=0;i<P.length;i++)for(let j=i+1;j<P.length;j++){const a=P[i],b=P[j],d=Math.hypot(a.x-b.x,a.y-b.y);if(d<130){x.strokeStyle='rgba(212,165,154,'+(.2*(1-d/130))+')';x.lineWidth=1;x.beginPath();x.moveTo(a.x,a.y);x.lineTo(b.x,b.y);x.stroke()}
   }
  for(const p of P){const d=Math.hypot(p.x-mx,p.y-my);if(d<180){x.strokeStyle='rgba(169,196,170,'+(.5*(1-d/180))+')';x.beginPath();x.moveTo(p.x,p.y);x.lineTo(mx,my);x.stroke()}}
  requestAnimationFrame(dr)})()}
/* confetti when all present on result page */
const cn=document.getElementById('cnt');if(cn&&!RM){const tot=document.querySelectorAll('label.pc input').length;
 if(tot&&document.querySelectorAll('label.pc input:checked').length===tot)setTimeout(()=>{const c=document.createElement('canvas');c.id='cf';document.body.appendChild(c);c.width=innerWidth;c.height=innerHeight;const g=c.getContext('2d');
  const cols=['#d4a59a','#c8ab86','#a9c4aa','#9db3c6','#bbaac8','#e9e4dc'];const ps=Array.from({length:130},()=>({x:innerWidth/2,y:innerHeight*.35,vx:(Math.random()-.5)*16,vy:-Math.random()*15-4,w:Math.random()*8+4,h:Math.random()*5+3,a:Math.random()*6,va:(Math.random()-.5)*.4,c:cols[Math.random()*6|0]}));
  let f=0;(function an(){g.clearRect(0,0,c.width,c.height);ps.forEach(p=>{p.vy+=.32;p.vx*=.99;p.x+=p.vx;p.y+=p.vy;p.a+=p.va;g.save();g.translate(p.x,p.y);g.rotate(p.a);g.fillStyle=p.c;g.globalAlpha=Math.max(0,1-f/150);g.fillRect(-p.w/2,-p.h/2,p.w,p.h);g.restore()});
   if(++f<160)requestAnimationFrame(an);else c.remove()})()},600)}
})();
"""
CSS = CSS + FXCSS
JS = JS + FXJS
FAVICON = ('<link rel=icon type="image/svg+xml" href="data:image/svg+xml,%3Csvg xmlns=%27http://www.w3.org/2000/svg%27 viewBox=%270 0 64 64%27%3E'
 '%3Cdefs%3E%3ClinearGradient id=%27g%27 x1=%270%27 y1=%270%27 x2=%271%27 y2=%271%27%3E%3Cstop offset=%270%27 stop-color=%27%23d4a59a%27/%3E%3Cstop offset=%271%27 stop-color=%27%23c8ab86%27/%3E%3C/linearGradient%3E%3C/defs%3E'
 '%3Crect width=%2764%27 height=%2764%27 rx=%2716%27 fill=%27%231e2023%27/%3E'
 '%3Cpath d=%27M14 24V14h10M40 14h10v10M50 40v10H40M24 50H14V40%27 fill=%27none%27 stroke=%27url(%23g)%27 stroke-width=%275%27 stroke-linecap=%27round%27 stroke-linejoin=%27round%27/%3E'
 '%3Cpath d=%27M23 33l7 7 12-14%27 fill=%27none%27 stroke=%27%23a9c4aa%27 stroke-width=%275.5%27 stroke-linecap=%27round%27 stroke-linejoin=%27round%27/%3E%3C/svg%3E">')
E = html.escape
WD = "一二三四五六日"
TYPES = [("站立會議", "每天", "", "t1"), ("中心例會", "每週", "", "t2")]
TCLS = {t[0]: t[3] for t in TYPES}
def tchip(n): return f'<span class="chip {TCLS.get(n, "mu")}">{E(n)}</span>'

def av(pid, name, cls=""):
    if pid and os.path.exists(os.path.join(DATA, "faces", pid + ".jpg")):
        return f'<img class="av {cls}" src="/face/{pid}.jpg" alt="">'
    hue = sum(ord(ch) for ch in name) * 47 % 360
    return f'<span class="av {cls}" style="background:hsl({hue} 24% 66%)">{E(name[:1])}</span>'

def page(title, sub, body, cur="/", actions="", center=False):
    u = getattr(g, "user", None); rk = ROLES[u["role"]][1] if u else 0
    nav = "".join(f'<a class="{"on" if p == cur else ""}" href="{p}">{t}</a>' for p, t, need in NAV if rk >= need)
    me = (f'<div class=me><a href=/account>{E(u["display"])}</a><span class="chip mu">{ROLES[u["role"]][0]}</span><a href=/logout style="color:var(--mut)">登出</a></div>') if u else ""
    out = f"""<!doctype html><html lang=zh-Hant><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1,viewport-fit=cover"><meta name=theme-color content="#1e2023">
<title>{E(title)}｜影響策略中心</title>{FAVICON}<style>{CSS}</style>
{FXBG}<header><div class=hd><a class=logo href="/" title="回今日簽到" style="cursor:pointer">影響策略中心<small>MEETING CHECK-IN</small></a><nav class=tabs>{nav}</nav>{me}</div></header>
<main>{sub if center else f'<div class=top><div><h1>{title}</h1><div class=sub>{sub}</div></div><div>{actions}</div></div>'}{body}</main>
<div id=ld><div><div class=sp2></div><b>處理中…</b><div class=sub style="font-size:13px">請稍候，大張照片需要幾秒鐘</div></div></div>
<script>{JS}</script></html>"""
    tok = session.get("csrf", "")
    return re.sub(r"(<form[^>]*method=post[^>]*>)", lambda m: m.group(1) + f'<input type=hidden name=_csrf value="{tok}">', out)

def stat(ic, num, lab, color=""):
    return f'<div class="card stat"><span>{lab}</span><b style="color:{color}">{num}</b></div>'

def dparts(d):
    dt = datetime.date.fromisoformat(d); return dt.month, dt.day, WD[dt.weekday()]

# ---------- 頁面 ----------
@app.route("/face/<fn>")
def face(fn):
    return send_from_directory(os.path.join(DATA, "faces"), os.path.basename(fn))

@app.route("/")
def index():
    r = load_roster()
    if not r:
        return page("今日簽到", "上傳大合照，自動統計誰到、誰沒到",
                    '<div class="card empty"><h3>名冊還是空的</h3>先建立每個人的臉部資料，才能開始簽到。<br><br><a class=btn href=/roster>前往建立名冊</a></div>')
    pincard = (f'<div class=pin><small>手機連線（同一個 Wi-Fi）</small><div style="font-weight:700;margin:6px 0;word-break:break-all;font-size:18px">http://{lan_ip()}:5050</div>'
               f'<small>用各自的帳號密碼登入</small></div>') if LAN and g.user["role"] == "admin" else ""
    body = f"""<div style="max-width:820px;margin:0 auto">{pincard}<form class=card method=post action=/scan enctype=multipart/form-data data-load="正在辨識合照中的人臉…">
<label class=drop>
<b>點擊拍照或選擇大合照</b><span>電腦可直接把照片拖曳進來　·　支援 JPG / PNG / iPhone HEIC</span><input type=file name=file accept="image/*,.heic" required></label>
<div class="grid two" style="grid-template-columns:1fr 1.3fr;margin-top:18px"><div><label class=f>會議日期</label><input type=date name=date value="{datetime.date.today()}" required></div>
<div><label class=f>會議類型</label><div class=seg>{"".join(f'<label><input type=radio name=meeting value="{n}" {"checked" if i == 0 else ""}>{n}<small style="font-weight:400;opacity:.7">（{fq}）</small></label>' for i, (n, fq, ic, _) in enumerate(TYPES))}</div></div></div>
<details><summary>進階設定</summary><div style="margin-top:10px;max-width:240px"><label class=f>相似度門檻（預設 {THRESH}）</label>
<input type=text name=thresh value="{THRESH}"><div class=sub style="font-size:12px">誤認多就調高、漏認多就調低</div></div></details>
<div style="margin-top:20px"><input class=go type=submit value="開始辨識" style="width:100%;font-size:17px;min-height:54px"></div></form>
</div>"""
    return page("今日簽到", f'''<div class=hero><h1 class=bigtitle>今日簽到</h1>
<div class=pills><span class=pill id=dtx>{datetime.date.today().strftime("%Y 年 %m 月 %d 日")}</span><span class="pill dark" id=wdx>星期{WD[datetime.date.today().weekday()]}</span></div></div>''', body, "/", center=True)

@app.route("/roster")
def roster():
    r = load_roster()
    cards = "".join(f"""<div class=pcard>{av(pid, p['name'], 'lg')}<div><div class=n>{E(p['name'])}</div><div class=s>{len(p['emb'])} 張臉部樣本</div></div>
<form method=post action=/delete/{pid} onsubmit="return confirm('刪除 {E(p['name'])} 及其臉部資料？（歷史出席紀錄會保留）')"><button class=dng title=刪除>刪除</button></form></div>"""
                    for pid, p in r.items()) or '<div class="card empty" style="grid-column:1/-1">還沒有人，從上方新增第一位吧</div>'
    body = f"""<form class=card method=post action=/enroll enctype=multipart/form-data data-load="正在建立臉部資料…" style="margin-bottom:22px">
<div class="grid enr" style="grid-template-columns:1fr 1.6fr auto;align-items:end;gap:14px"><div><label class=f>姓名</label><input type=text name=name placeholder="例如：王小明" required></div>
<div><label class=f>臉部照片（1–3 張單人照，不同角度更準）</label><label class=drop style="padding:12px"><b style="margin:0;font-size:14px">選擇照片</b><input type=file name=files accept="image/*,.heic" multiple required></label></div>
<input type=submit value="＋ 加入名冊"></div><div class=sub style="margin-top:10px;font-size:13px">同名再上傳＝為此人補充樣本。臉部特徵屬敏感個資，請確保當事人同意。</div></form>
<div class=people>{cards}</div>"""
    return page("人員名冊", f"目前共 {len(r)} 人", body, "/roster")

@app.route("/enroll", methods=["POST"])
def enroll():
    name = request.form["name"].strip(); r = load_roster()
    pid = next((k for k, v in r.items() if v["name"] == name), uuid.uuid4().hex[:8])
    r.setdefault(pid, {"name": name, "emb": []}); bad = 0
    for fl in request.files.getlist("files"):
        try:
            img = read_img(fl); fs = detect_faces(img)
        except Exception:
            bad += 1; continue
        if not fs: bad += 1; continue
        f = max(fs, key=lambda f: f[2] * f[3])
        r[pid]["emb"].append(embed(img, f).tolist())
        if not os.path.exists(os.path.join(DATA, "faces", pid + ".jpg")): save_thumb(img, f, pid)
    if not r[pid]["emb"]: del r[pid]
    save_roster(r)
    if bad: return page("人員名冊", "部分照片未使用", f'<div class="card empty">{bad} 張照片讀不到或偵測不到人臉，已略過。<br><br><a class=btn href=/roster>返回名冊</a></div>', "/roster")
    return redirect("/roster")

@app.route("/delete/<pid>", methods=["POST"])
def delete(pid):
    r = load_roster(); r.pop(pid, None); save_roster(r)
    t = os.path.join(DATA, "faces", os.path.basename(pid) + ".jpg")
    if os.path.exists(t): os.remove(t)
    return redirect("/roster")

@app.route("/scan", methods=["POST"])
def scan():
    r = load_roster()
    if not r: return redirect("/roster")
    thresh = float(request.form.get("thresh") or THRESH)
    img = read_img(request.files["file"]); faces = detect_faces(img)
    embs = [embed(img, f) for f in faces]
    m = match(embs, r, thresh)
    face2pid = {fi: pid for pid, (fi, _) in m.items()}
    labels = [(f"{r[face2pid[i]]['name']} {m[face2pid[i]][1]:.2f}", True) if i in face2pid else ("?", False)
              for i in range(len(faces))]
    sid = uuid.uuid4().hex[:10]
    annotate(img, faces, labels).save(os.path.join(DATA, "sessions", sid + ".jpg"), quality=88)
    json.dump({"date": request.form["date"], "meeting": request.form["meeting"], "faces": len(faces),
               "auto": {pid: round(v[1], 3) for pid, v in m.items()}},
              open(os.path.join(DATA, "sessions", sid + ".json"), "w"), ensure_ascii=False)
    rows = "".join(
        f"""<label class=pc><input type=checkbox name=p value={pid} {'checked' if pid in m else ''}>{av(pid, p['name'])}
<div><b>{E(p['name'])}</b><span class=a>{f'自動辨識 · 相似度 {m[pid][1]:.2f}' if pid in m else '未辨識到'}</span></div><span class=t></span></label>"""
        for pid, p in r.items())
    unk = len(faces) - len(m)
    old = db().execute("SELECT COUNT(*) FROM meetings WHERE date=? AND name=?", (request.form["date"], request.form["meeting"])).fetchone()[0]
    dup = f'<div class=notice>{E(request.form["date"])} 已經有一筆「{E(request.form["meeting"])}」紀錄，存檔後會<b>覆蓋</b>舊的紀錄。</div>' if old else ""
    body = dup + f"""<div class="grid g4" style="margin-bottom:18px">{stat('', len(faces), '偵測到的人臉')}{stat('', len(m), '自動辨識', 'var(--ok)')}
{stat('', unk, '未辨識的臉', 'var(--no)' if unk else '')}{stat('', len(r), '名冊人數')}</div>
<form method=post action=/save/{sid}><div class="grid g2"><div class=card><h3>辨識標記圖 <span class=sub style="font-weight:400">（綠框＝已認出，紅框 ? ＝未知）</span></h3>
<a href=/img/{sid} target=_blank><img class=photo src=/img/{sid}></a></div>
<div class=card><h3>確認出席名單　<span class="chip ok">出席 <span id=cnt>0</span> / {len(r)}</span></h3>
<div class=sub style="font-size:13px;margin-bottom:12px">點選卡片可手動切換：戴口罩、側臉的人補勾；認錯的取消勾選。</div>{rows}
<div class=row style="margin-top:16px"><input type=submit value="確認並存入紀錄"><a class="btn sec" href="/">放棄</a></div></div></div></form>"""
    return page("辨識結果", f"{E(request.form['date'])}　{E(request.form['meeting'])}", body, "/")

@app.route("/img/<sid>")
def img(sid):
    return send_from_directory(os.path.join(DATA, "sessions"), os.path.basename(sid) + ".jpg")

@app.route("/save/<sid>", methods=["POST"])
def save(sid):
    sid = os.path.basename(sid)
    s = json.load(open(os.path.join(DATA, "sessions", sid + ".json")))
    r = load_roster(); chosen = set(request.form.getlist("p")); auto = set(s["auto"])
    c = db()
    for (oid,) in c.execute("SELECT id FROM meetings WHERE date=? AND name=? AND id!=?", (s["date"], s["meeting"], sid)).fetchall():
        c.execute("DELETE FROM attendance WHERE meeting_id=?", (oid,)); c.execute("DELETE FROM meetings WHERE id=?", (oid,))
    c.execute("INSERT OR REPLACE INTO meetings(id,date,name,faces,created,recorded_by) VALUES(?,?,?,?,?,?)",
              (sid, s["date"], s["meeting"], s["faces"], datetime.datetime.now().isoformat(timespec="minutes"), g.user["display"]))
    c.execute("DELETE FROM attendance WHERE meeting_id=?", (sid,))
    for pid, p in r.items():
        ok = pid in chosen
        src = ("自動" if pid in auto else "手動補登") if ok else ("手動取消" if pid in auto else "")
        c.execute("INSERT INTO attendance VALUES(?,?,?,?,?)", (sid, pid, p["name"], "P" if ok else "A", src))
    c.commit()
    return redirect(f"/meeting/{sid}")

@app.route("/meeting/<sid>")
def meeting(sid):
    c = db(); m = c.execute("SELECT * FROM meetings WHERE id=?", (sid,)).fetchone()
    if not m: return redirect("/records")
    a = c.execute("SELECT * FROM attendance WHERE meeting_id=? ORDER BY status, name", (sid,)).fetchall()
    pres = [x for x in a if x["status"] == "P"]; ab = [x for x in a if x["status"] == "A"]
    li = lambda xs: "".join(f'<div class=row style="padding:7px 0">{av(x["pid"], x["name"], "sm")}<span>{E(x["name"])}</span><span class=sp></span>'
                            f'<span class="chip mu">{E(x["source"]) or "—"}</span></div>' for x in xs) or '<div class=sub>無</div>'
    rate = f"{len(pres) / len(a):.0%}" if a else "–"
    body = f"""<div class="grid g4" style="margin-bottom:18px">{stat('', len(pres), '出席', 'var(--ok)')}{stat('', len(ab), '缺席', 'var(--no)' if ab else '')}
{stat('', len(a), '應到')}{stat('', rate, '出席率')}</div>
<div class="grid g2"><div class=card><h3>辨識標記圖</h3><img class=photo src=/img/{sid}></div>
<div class=grid style="align-content:start"><div class=card><h3 style="color:var(--ok)">出席（{len(pres)}）</h3>{li(pres)}</div>
<div class=card><h3 style="color:var(--no)">缺席（{len(ab)}）</h3>{li(ab)}</div></div></div>"""
    act = "" if g.user["role"] != "admin" else f'<form method=post action=/meeting/{sid}/delete onsubmit="return confirm(\'刪除此場會議紀錄？\')"><button class=dng>刪除此場</button></form>'
    return page(E(m["name"]), f"{E(m['date'])}　星期{dparts(m['date'])[2]}" + (f"　·　記錄者 {E(m['recorded_by'])}" if m["recorded_by"] else ""), body, "/records", act)

@app.route("/meeting/<sid>/delete", methods=["POST"])
def meeting_delete(sid):
    c = db(); c.execute("DELETE FROM attendance WHERE meeting_id=?", (sid,)); c.execute("DELETE FROM meetings WHERE id=?", (sid,)); c.commit()
    return redirect("/records")

@app.route("/records")
def records():
    t = request.args.get("t", "")
    q = "SELECT m.*, SUM(a.status='P') p, COUNT(a.pid) n FROM meetings m LEFT JOIN attendance a ON a.meeting_id=m.id "
    rows = db().execute(q + ("WHERE m.name=? " if t else "") + "GROUP BY m.id ORDER BY m.date DESC, m.created DESC", (t,) if t else ()).fetchall()
    items = "".join(f"""<a class=it href=/meeting/{x['id']}><div class=dt><small>{dparts(x['date'])[0]}月</small>{dparts(x['date'])[1]}</div>
<div><b>{E(x['name'])}</b><div class=sub>{x['date']}　星期{dparts(x['date'])[2]}</div></div><span class=sp></span>{tchip(x['name'])}
<span class="chip {'ok' if x['n'] and x['p'] == x['n'] else 'mu'}">{x['p']} / {x['n']} 出席</span></a>""" for x in rows)
    body = f'<div class="card list">{items}</div>' if rows else '<div class="card empty">還沒有任何會議紀錄</div>'
    tabs = '<div class=seg style="min-width:300px">' + "".join(
        f'<a class="{"on" if t == v else ""}" href="/records?t={v}">{n}</a>' for v, n in [("", "全部")] + [(x[0], x[0]) for x in TYPES]) + "</div>"
    return page("歷史會議", f"共 {len(rows)} 場", body, "/records", tabs)

# ---------- 月報表 ----------
def month_data(ym, t=""):
    c = db()
    ms = c.execute("SELECT * FROM meetings WHERE substr(date,1,7)=?" + (" AND name=?" if t else "") + " ORDER BY date, created",
                   (ym, t) if t else (ym,)).fetchall()
    ids = {x["id"] for x in ms}; st = {}
    for x in c.execute("SELECT a.* FROM attendance a JOIN meetings m ON m.id=a.meeting_id WHERE substr(m.date,1,7)=?", (ym,)):
        if x["meeting_id"] in ids:
            st.setdefault(x["pid"], {"pid": x["pid"], "name": x["name"], "s": {}})["s"][x["meeting_id"]] = x["status"]
    return ms, sorted(st.values(), key=lambda p: p["name"])

def shift(ym, d):
    y, m = map(int, ym.split("-")); m += d
    y += (m - 1) // 12; m = (m - 1) % 12 + 1
    return f"{y}-{m:02d}"

def rcol(rt): return "var(--ok)" if rt >= .8 else ("#d3b27a" if rt >= .6 else "var(--no)")
def rbar(ok, tot):
    if not tot: return '<span class=sub>–</span>'
    rt = ok / tot
    return f'<span class=bar><i style="width:{rt:.0%};background:{rcol(rt)}"></i></span><b style="color:{rcol(rt)}">{rt:.0%}</b>'
def counts(p, ms):
    v = [p["s"].get(x["id"]) for x in ms]; return v.count("P"), v.count("P") + v.count("A")

@app.route("/monthly")
def monthly():
    ym = request.args.get("m") or datetime.date.today().strftime("%Y-%m"); t = request.args.get("t", "")
    y, mo = ym.split("-")
    nav = f'<div class=mn><a href="/monthly?m={shift(ym, -1)}&t={t}">‹</a><span>{y} 年 {int(mo)} 月</span><a href="/monthly?m={shift(ym, 1)}&t={t}">›</a></div>'
    tabs = '<div class=seg style="margin-bottom:18px;max-width:460px">' + "".join(
        f'<a class="{"on" if t == v else ""}" href="/monthly?m={ym}&t={v}">{n}</a>' for v, n in [("", "總覽")] + [(x[0], x[0]) for x in TYPES]) + "</div>"
    dl = f'<a class=btn href="/monthly.xlsx?m={ym}">下載 Excel</a>'
    acts = f'<div class=row>{nav}{dl}</div>'
    ms, people = month_data(ym)
    if not ms:
        return page("月報表", "影響策略中心　每月出席統計", tabs + '<div class="card empty">這個月還沒有會議紀錄</div>', "/monthly", acts)
    if not t:                                           # ===== 總覽：兩種會議並列 =====
        by = {n: [x for x in ms if x["name"] == n] for n, *_ in TYPES}
        cards, rows = "", ""
        for n, fq, ic, _ in TYPES:
            ok = tot = 0
            for p in people:
                a, b = counts(p, by[n]); ok += a; tot += b
            cards += stat('', f"{len(by[n])} 場", n) + stat("", f"{ok / tot:.0%}" if tot else "–", f"{n}出席率", rcol(ok / tot) if tot else "")
        for p in people:
            cells, ao, at = "", 0, 0
            for n, *_ in TYPES:
                a, b = counts(p, by[n]); ao += a; at += b
                cells += f"<td>{a} / {b}</td><td style='white-space:nowrap;text-align:left'>{rbar(a, b)}</td>"
            rows += f'<tr><td class=l><div class=row>{av(p["pid"], p["name"], "sm")}<b>{E(p["name"])}</b></div></td>{cells}<td style="white-space:nowrap">{rbar(ao, at)}</td></tr>'
        th = "".join(f"<th colspan=2>{n}</th>" for n, _, ic, _ in TYPES)
        body = f"""{tabs}<div class="grid g4" style="margin-bottom:18px">{cards}</div>
<div class=card style="padding:10px"><div class=sc><table><tr><th class=l rowspan=2>姓名</th>{th}<th rowspan=2>整體出席率</th></tr>
<tr>{"<th>出席/應到</th><th>出席率</th>" * len(TYPES)}</tr>{rows}</table></div></div>
<p class=sub style="font-size:13px">出席率 ＝ 出席次數 ÷ 應到次數。點上方「站立會議」或「中心例會」可看逐日明細。</p>"""
        return page("月報表", "影響策略中心　每月出席統計", body, "/monthly", acts)
    # ===== 單一類型：逐日明細 =====
    ms, people = month_data(ym, t)
    if not ms:
        return page("月報表", f"{t}", tabs + f'<div class="card empty">這個月沒有「{E(t)}」紀錄</div>', "/monthly", acts)
    head = "".join(f"<th>{dparts(x['date'])[0]}/{dparts(x['date'])[1]}<br><span style='font-weight:400'>{dparts(x['date'])[2]}</span></th>" for x in ms)
    body = ""
    for p in people:
        cells = ""
        for x in ms:
            v = p["s"].get(x["id"])
            cells += {"P": '<td><span class="dot p">出</span></td>', "A": '<td><span class="dot a">缺</span></td>'}.get(v, '<td><span class="dot n">–</span></td>')
        ok, tot = counts(p, ms)
        body += (f'<tr><td class=l><div class=row>{av(p["pid"], p["name"], "sm")}<b>{E(p["name"])}</b></div></td>{cells}<td>{ok}</td><td>{tot}</td>'
                 f'<td style="white-space:nowrap">{rbar(ok, tot)}</td></tr>')
    pc = [sum(1 for p in people if p["s"].get(x["id"]) == "P") for x in ms]
    tot_p = sum(pc); tot_a = sum(len(p["s"]) for p in people); mx = max(max(pc), 1)
    bars = "".join(f'<div><b>{n}</b><i style="height:{n / mx * 80:.0f}px"></i>{dparts(x["date"])[0]}/{dparts(x["date"])[1]}</div>' for n, x in zip(pc, ms))
    body = f"""{tabs}<div class="grid g4" style="margin-bottom:18px">{stat('', len(ms), t + ' 場次')}{stat('', len(people), '位人員')}
{stat('', f'{tot_p / tot_a:.0%}' if tot_a else '–', '整體出席率', 'var(--brand)')}{stat('', f'{tot_p / len(ms):.1f}', '平均每場出席')}</div>
<div class="card" style="margin-bottom:18px"><h3>每場出席人數</h3><div class=bars>{bars}</div></div>
<div class=card style="padding:10px"><div class=sc><table><tr><th class=l>姓名</th>{head}<th>出席</th><th>應到</th><th>出席率</th></tr>{body}</table></div></div>
<p class=sub style="font-size:13px"><span class="dot p" style="width:22px;height:22px;font-size:11px">出</span> 出席　<span class="dot a" style="width:22px;height:22px;font-size:11px">缺</span> 缺席　<span class="dot n">–</span> 當時尚未列入名冊</p>"""
    return page("月報表", f"影響策略中心　{t}", body, "/monthly", acts)

@app.route("/monthly.xlsx")
def monthly_xlsx():
    from openpyxl import Workbook
    from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
    from openpyxl.utils import get_column_letter as L
    ym = request.args.get("m") or datetime.date.today().strftime("%Y-%m")
    thin = Side(style="thin", color="CCCCCC"); bd = Border(left=thin, right=thin, top=thin, bottom=thin)
    green, red, hdr = PatternFill("solid", fgColor="E6F6EA"), PatternFill("solid", fgColor="FDECEC"), PatternFill("solid", fgColor="EDF2F7")
    def finish(ws, hrow, widths):
        for row in ws.iter_rows(min_row=hrow, max_row=ws.max_row):
            for c in row: c.border = bd; c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        for c in ws[hrow]: c.font = Font(bold=True); c.fill = hdr
        for i, w in enumerate(widths): ws.column_dimensions[L(i + 1)].width = w
    wb = Workbook(); ws = wb.active; ws.title = "總覽"
    allm, allp = month_data(ym)
    ws.append([f"影響策略中心　{ym} 會議出席統計"]); ws["A1"].font = Font(bold=True, size=14)
    ws.append(["姓名"] + [f"{n}{k}" for n, *_ in TYPES for k in ("出席", "應到", "出席率")] + ["整體出席率"])
    for p in allp:
        row, ao, at = [p["name"]], 0, 0
        for n, *_ in TYPES:
            a, b = counts(p, [x for x in allm if x["name"] == n]); ao += a; at += b
            row += [a, b, a / b if b else None]
        ws.append(row + [ao / at if at else None])
        for j in range(2, len(row) + 2):
            if (j - 1) % 3 == 0 or j == len(row) + 1: ws.cell(ws.max_row, j).number_format = "0%"
    finish(ws, 2, [14] + [11] * (3 * len(TYPES)) + [12]); ws.row_dimensions[2].height = 30
    for n, *_ in TYPES:
        ms, people = month_data(ym, n); w = wb.create_sheet(n)
        w.append([f"{ym}　{n}"]); w["A1"].font = Font(bold=True, size=14)
        w.append(["姓名"] + [f"{x['date'][5:].replace('-', '/')}\n週{dparts(x['date'])[2]}" for x in ms] + ["出席次數", "應到次數", "出席率"])
        for p in people:
            vals = [p["s"].get(x["id"]) for x in ms]; ok, tot = counts(p, ms)
            w.append([p["name"]] + [{"P": "出", "A": "缺"}.get(v, "–") for v in vals] + [ok, tot, ok / tot if tot else None])
            w.cell(w.max_row, len(ms) + 4).number_format = "0%"
            for i, v in enumerate(vals):
                if v: w.cell(w.max_row, i + 2).fill = green if v == "P" else red
        w.append(["當日出席人數"] + [sum(1 for p in people if p["s"].get(x["id"]) == "P") for x in ms])
        finish(w, 2, [14] + [7] * len(ms) + [11, 11, 10]); w.row_dimensions[2].height = 32
        for c in w[w.max_row]: c.font = Font(bold=True)
        w.freeze_panes = "B3"
    buf = io.BytesIO(); wb.save(buf)
    return Response(buf.getvalue(), mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename=attendance_{ym}.xlsx"})

# ---------- 帳號管理 ----------
def admins_left(excl=None):
    return db().execute("SELECT COUNT(*) FROM users WHERE role='admin' AND active=1 AND username!=?", (excl or "",)).fetchone()[0]

def notice_page(msg, back="/users"):
    return page("帳號權限", "", f'<div class="card empty"><h3>{E(msg)}</h3><a class=btn href="{back}">返回</a></div>', "/users")

@app.route("/users")
def users():
    rows = db().execute("SELECT * FROM users ORDER BY CASE role WHEN 'admin' THEN 0 WHEN 'recorder' THEN 1 ELSE 2 END, display").fetchall()
    cards = ""
    for x in rows:
        me = x["username"] == g.user["username"]; rn = ROLES[x["role"]][0]
        opts = "".join(f'<label><input type=radio name=role value={k} {"checked" if k == x["role"] else ""}>{v[0]}</label>' for k, v in ROLES.items())
        st = '<span class="chip no">已停用</span>' if not x["active"] else ""
        cf = "return confirm('刪除這個帳號？')"
        acts = "" if me else (f'<form method=post action="/users/{x["username"]}/toggle"><button class=sec type=submit>{"停用帳號" if x["active"] else "重新啟用"}</button></form>'
                              f'<form method=post action="/users/{x["username"]}/delete" onsubmit="{cf}"><button class=dng type=submit>刪除</button></form>')
        cards += f"""<div class=card style="padding:18px"><div class=row style="flex-wrap:wrap">{av(None, x['display'])}
<div><b style="font-size:17px">{E(x['display'])}</b> {'<span class="chip mu">你</span>' if me else ''} {st}<div class=sub style="margin:0;font-size:13px">最後登入 {E((x['last_login'] or '尚未登入').replace('T', ' '))}</div></div>
<span class=sp></span><span class="chip {'t2' if x['role'] == 'admin' else ('t1' if x['role'] == 'recorder' else 'mu')}">{rn}</span></div>
<details><summary>編輯此帳號</summary><div class=grid style="gap:14px;margin-top:12px">
<form method=post action="/users/{x['username']}/role" class=row style="flex-wrap:wrap"><div class=seg style="flex:1;min-width:260px">{opts}</div><input type=submit value="更改角色"></form>
<form method=post action="/users/{x['username']}/password" class=row style="flex-wrap:wrap">{pwin("password", "autocomplete=new-password", "新密碼（須含英文與數字）", "flex:1;min-width:200px")}<input type=submit value="重設密碼"></form>
<div class=row>{acts}</div>
</div></details></div>"""
    roles = "".join(f'<label><input type=radio name=role value={k} {"checked" if k == "recorder" else ""}>{v[0]}</label>' for k, v in ROLES.items())
    body = f"""<div class="grid g2" style="align-items:start"><div class=grid>
<form class=card method=post action=/users/add><h3>新增使用者</h3><div class="grid two" style="grid-template-columns:1fr 1fr;gap:14px">
<div style="grid-column:1/-1"><label class=f>姓名（同時也是登入帳號）</label><input type=text name=username placeholder="例如：陳主任" autocapitalize=off autocomplete=off required></div>
<div><label class=f>初始密碼（須含英文與數字）</label>{pwin("password", "autocomplete=new-password")}</div>
<div><label class=f>角色</label><div class=seg>{roles}</div></div></div>
<div style="margin-top:18px"><input type=submit value="新增使用者"></div></form>
<div class=grid>{cards}</div></div>
<div class=card><h3>角色權限對照</h3><table style="font-size:13px"><tr><th class=l>功能</th><th>管理員</th><th>簽到員</th></tr>
<tr><td class=l>上傳合照簽到</td><td>●</td><td>●</td></tr><tr><td class=l>看歷史會議與合照</td><td>●</td><td>●</td></tr>
<tr><td class=l>看月報表、下載 Excel</td><td>●</td><td>–</td></tr><tr><td class=l>管理人員名冊與臉部資料</td><td>●</td><td>–</td></tr>
<tr><td class=l>刪除會議紀錄</td><td>●</td><td>–</td></tr><tr><td class=l>管理帳號權限</td><td>●</td><td>–</td></tr></table>
<p class=sub style="font-size:13px">月報表只有管理員能看。負責拍照上傳的同事設為「簽到員」即可。</p></div></div>"""
    return page("帳號權限", "設定誰可以使用這個系統，以及能做什麼", body, "/users")

@app.route("/users/add", methods=["POST"])
def users_add():
    f = request.form; dn = f["username"].strip(); un = dn.lower(); role = f.get("role", "recorder")
    if role not in ROLES or not re.fullmatch(NAME_RE, dn): return notice_page(NAME_MSG)
    if pw_err(f["password"]): return notice_page(pw_err(f["password"]))
    c = db()
    if c.execute("SELECT 1 FROM users WHERE username=?", (un,)).fetchone(): return notice_page("這個帳號已經存在")
    c.execute("INSERT INTO users(username,display,pw_hash,role,active,created) VALUES(?,?,?,?,1,?)",
              (un, dn, generate_password_hash(f["password"]), role, datetime.datetime.now().isoformat(timespec="minutes"))); c.commit()
    return redirect("/users")

@app.route("/users/<un>/<act>", methods=["POST"])
def users_act(un, act):
    c = db(); row = c.execute("SELECT * FROM users WHERE username=?", (un,)).fetchone()
    if not row: return redirect("/users")
    me = un == g.user["username"]
    if act == "role":
        role = request.form.get("role")
        if role not in ROLES: return redirect("/users")
        if row["role"] == "admin" and role != "admin" and admins_left(un) == 0: return notice_page("至少要保留一位管理員")
        c.execute("UPDATE users SET role=? WHERE username=?", (role, un))
    elif act == "password":
        if pw_err(request.form["password"]): return notice_page(pw_err(request.form["password"]))
        c.execute("UPDATE users SET pw_hash=? WHERE username=?", (generate_password_hash(request.form["password"]), un))
    elif act == "toggle":
        if me: return notice_page("不能停用自己的帳號")
        if row["role"] == "admin" and row["active"] and admins_left(un) == 0: return notice_page("至少要保留一位啟用中的管理員")
        c.execute("UPDATE users SET active=1-active WHERE username=?", (un,))
    elif act == "delete":
        if me: return notice_page("不能刪除自己的帳號")
        if row["role"] == "admin" and admins_left(un) == 0: return notice_page("至少要保留一位管理員")
        c.execute("DELETE FROM users WHERE username=?", (un,))
    c.commit(); return redirect("/users")

@app.route("/account", methods=["GET", "POST"])
def account():
    m = ""
    if request.method == "POST":
        f = request.form
        if not check_password_hash(g.user["pw_hash"], f["old"]): m = "目前密碼不正確"
        elif pw_err(f["new"]): m = pw_err(f["new"])
        elif f["new"] != f["new2"]: m = "兩次新密碼不一致"
        else:
            c = db(); c.execute("UPDATE users SET pw_hash=? WHERE username=?", (generate_password_hash(f["new"]), g.user["username"])); c.commit()
            m = "密碼已更新"
    f = lambda lab, n: f'<div><label class=f>{lab}</label>{pwin(n, "autocomplete=" + ("current-password" if n == "old" else "new-password"))}</div>'
    body = f"""<form class=card method=post style="max-width:460px"><h3>變更密碼</h3><div class=grid style="gap:14px">{f('目前密碼', 'old')}{f('新密碼（須含英文與數字）', 'new')}{f('再輸入一次新密碼', 'new2')}</div>
<div style="margin:14px 0;font-weight:700;color:{'var(--ok)' if m == '密碼已更新' else 'var(--no)'}">{E(m)}</div><input type=submit value="更新密碼"></form>"""
    return page("我的帳號", f"{E(g.user['display'])}　·　{ROLES[g.user['role']][0]}", body, "")

if __name__ == "__main__":
    if LAN:
        print(f"\n電腦：http://127.0.0.1:5050\n手機（同一個 Wi-Fi）：http://{lan_ip()}:5050\n（需用帳號密碼登入）\n")
    else:
        print("開啟 http://127.0.0.1:5050")
    app.run(host="0.0.0.0" if LAN else "127.0.0.1", port=5050)
