#!/usr/bin/env bash
cd "$(dirname "$0")"
if [ ! -d "node_modules" ] && [ -f "package.json" ]; then
    echo "[提示] 若需钱包地址派生可运行 npm install 安装 ethers"
fi
node index.js
