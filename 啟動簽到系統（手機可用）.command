#!/bin/bash
# 手機可用模式：同一個 Wi-Fi 的手機可連線，需輸入 PIN 碼
cd "$(dirname "$0")"
(sleep 1; open http://127.0.0.1:5050) &
LAN=1 python3 app.py
