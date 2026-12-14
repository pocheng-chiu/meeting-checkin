#!/bin/bash
# 外網模式：用 Cloudflare 免費 Tunnel 產生 https 網址，同仁在外面也能開（仍需帳號密碼登入）
# 臉部資料仍只存在這台電腦。關閉此視窗＝停止對外服務。每次啟動網址會變，請把新網址傳給同仁。
cd "$(dirname "$0")"
BIN="$HOME/.cache/cloudflared"
if [ ! -x "$BIN" ]; then
  echo "第一次使用，下載 cloudflared（免費）…"
  mkdir -p "$HOME/.cache"; T=$(mktemp -d)
  A=arm64; [ "$(uname -m)" = "x86_64" ] && A=amd64
  curl -sL "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-darwin-$A.tgz" -o "$T/c.tgz" && tar -xzf "$T/c.tgz" -C "$T" && mv "$T/cloudflared" "$BIN" && chmod +x "$BIN"
fi
TUNNEL=1 python3 app.py &
sleep 2
echo; echo "=== 稍等幾秒，下面會出現 https://xxxx.trycloudflare.com 網址，把它傳給同仁 ==="
"$BIN" tunnel --url http://127.0.0.1:5050 2>&1 | grep --line-buffered -E "trycloudflare|ERR"
wait
