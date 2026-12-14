#!/bin/bash
# 在 VPS 上运行：从 GitHub 拉取 deals.json + index.html
# 由 cron 每 6 小时调用一次（比 Actions 稍晚，等它 commit 完）
set -e

BASE="https://raw.githubusercontent.com/wanqianwin-jpg/vps-deals/main"
DEST_DIR="/var/www/deals"

echo "[$(date)] fetching deals + index ..."
if curl -fsS --max-time 30 "$BASE/data/deals.json" -o /tmp/_deals_fetch.json; then
    if python3 -c "import json,sys; d=json.load(open('/tmp/_deals_fetch.json')); sys.exit(0 if d.get('count',0)>0 else 1)" 2>/dev/null; then
        mkdir -p "$DEST_DIR"
        mv /tmp/_deals_fetch.json "$DEST_DIR/deals.json"
        echo "[$(date)] OK: $(python3 -c "import json; print(json.load(open('$DEST_DIR/deals.json'))['count'])") deals"
    else
        echo "[$(date)] WARN: invalid/empty data, keeping old"
        rm -f /tmp/_deals_fetch.json
    fi
else
    echo "[$(date)] WARN: deals fetch failed, keeping old"
    rm -f /tmp/_deals_fetch.json
fi

# 页面文件（失败不影响数据）
if curl -fsS --max-time 20 "$BASE/index.html" -o /tmp/_index_fetch.html; then
    mkdir -p "$DEST_DIR"
    mv /tmp/_index_fetch.html "$DEST_DIR/index.html"
    echo "[$(date)] index.html updated"
else
    echo "[$(date)] WARN: index fetch failed, keeping old"
    rm -f /tmp/_index_fetch.html
fi
