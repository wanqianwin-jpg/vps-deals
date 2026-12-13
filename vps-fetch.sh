#!/bin/bash
# 在 VPS 上运行：从 GitHub 拉取 Actions 生成的 deals.json
# 由 cron 每 6 小时调用一次（比 Actions 稍晚，等它 commit 完）
set -e

RAW="https://raw.githubusercontent.com/wanqianwin-jpg/vps-deals/main/data/deals.json"
DEST_DIR="/var/www/deals"
DEST="$DEST_DIR/deals.json"
TMP="/tmp/_deals_fetch.json"

echo "[$(date)] fetching deals from GitHub ..."
if curl -fsS --max-time 30 "$RAW" -o "$TMP"; then
    # 基本校验：必须是合法 JSON 且 count > 0
    if python3 -c "import json,sys; d=json.load(open('$TMP')); sys.exit(0 if d.get('count',0)>0 else 1)" 2>/dev/null; then
        mkdir -p "$DEST_DIR"
        mv "$TMP" "$DEST"
        echo "[$(date)] OK: $(python3 -c "import json; print(json.load(open('$DEST'))['count'])") deals"
    else
        echo "[$(date)] WARN: invalid/empty data, keeping old"
        rm -f "$TMP"
    fi
else
    echo "[$(date)] WARN: fetch failed, keeping old"
    rm -f "$TMP"
fi
