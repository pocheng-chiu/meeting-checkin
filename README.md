# 影響策略中心 會議簽到系統

用大合照臉部辨識，自動產出出缺席與月報表。支援「站立會議」與「中心例會」，管理員／簽到員兩種權限。

- 辨識：OpenCV YuNet（偵測）＋ SFace（特徵），餘弦相似度 ≥ 0.363
- 後端：Python 3.9+ / Flask，資料存本機 SQLite 與 JSON
- 臉部資料只存在本機 `data/`（已被 .gitignore 排除，請勿上傳）

## 安裝與執行
```bash
pip3 install flask opencv-python numpy pillow openpyxl
python3 app.py            # 本機：http://127.0.0.1:5050
LAN=1 python3 app.py      # 區網（手機可用，僅限可信任 Wi-Fi）
```
首次開啟會要求建立第一位管理員（只能在本機建立）。

詳細規格見 `docs/規格說明.pdf`。

## 讓同仁在外面也能用（免費）
雙擊「啟動簽到系統（外網可用）.command」，會用 Cloudflare 免費 Tunnel 產生 `https://xxxx.trycloudflare.com` 網址（每次啟動會變），同仁需帳號密碼登入。電腦要保持開機，關閉視窗即停止對外。

## 固定網址（ngrok 免費版）
1. 到 https://ngrok.com 註冊免費帳號。
2. Dashboard →「Your Authtoken」複製授權碼，在終端機執行：`~/.cache/ngrok config add-authtoken 你的授權碼`（授權碼等於密碼，勿外流）。
3. Dashboard →「Domains」建立免費網域（如 `xxx.ngrok-free.app`），把網域（不含 https://）存成 `data/ngrok_domain.txt`。
4. 之後雙擊「啟動簽到系統（固定網址）.command」，同仁固定用 `https://你的網域` 登入。

## 純瀏覽器版（GitHub Pages，免伺服器）
`docs/` 是不需要伺服器的版本：臉部辨識（YuNet＋SFace，onnxruntime-web）直接在瀏覽器裡跑，
名冊與會議紀錄存在使用者自己裝置的瀏覽器（IndexedDB），照片與臉部資料不會上傳；可匯出／匯入 JSON 備份與下載月報表 CSV。
限制：資料不會在不同裝置之間同步，也沒有帳號與權限。
