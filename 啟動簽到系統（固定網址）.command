#!/bin/bash
# 固定網址模式（ngrok 免費版）：網址固定不變，同仁在外面也能開（仍需帳號密碼登入）。
# 第一次使用請先完成設定：見 README「固定網址」。電腦要保持開機，關閉此視窗＝停止對外服務。
cd "$(dirname "$0")"
NG="$HOME/.cache/ngrok"
DOM_FILE="data/ngrok_domain.txt"
if [ ! -x "$NG" ]; then
  echo "第一次使用，下載 ngrok（免費）…"; mkdir -p "$HOME/.cache"; T=$(mktemp -d)
  A=arm64; [ "$(uname -m)" = "x86_64" ] && A=amd64
  curl -sL "https://bin.equinox.io/c/bNyj1mQVY4c/ngrok-v3-stable-darwin-$A.zip" -o "$T/n.zip" && unzip -qo "$T/n.zip" -d "$T" && mv "$T/ngrok" "$NG" && chmod +x "$NG"
fi
if [ ! -s "$DOM_FILE" ]; then
  echo "還沒設定固定網址。請依 README 的「固定網址」步驟，取得 ngrok 授權碼與網域。"; read -p "按 Enter 結束"; exit 1
fi
DOM=$(tr -d ' \r\n' < "$DOM_FILE")
TUNNEL=1 python3 app.py &
sleep 2
echo; echo "=== 同仁請用這個網址：https://$DOM ==="; echo
"$NG" http --url="$DOM" 5050
