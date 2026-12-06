#!/usr/bin/env bash
cd "$(dirname "$0")"
echo "============================================================"
echo "  正在检查 Python3 运行环境 (macOS)..."
echo "============================================================"
python3 -c "import httpx, eth_account" 2>/dev/null || {
    echo "[提示] 正在安装依赖..."
    python3 -m pip install -r requirements.txt -q
}
python3 main.py
