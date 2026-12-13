# vps-deals

VPS 优惠信息聚合。GitHub Actions 每 6 小时抓取 LET / LEB / NodeSeek 等-source，生成 `data/deals.json`。

## 架构

- **抓取**：GitHub Actions 云 IP 抓取（LET 用 VPS 固定 IP 会被 Cloudflare 403）
- **数据**：`data/deals.json`，由 Actions commit 回本仓库
- **展示**：VPS 定时从本站 `raw.githubusercontent.com` 拉取 `deals.json`，生成静态页经 Cloudflare Tunnel 发布

## 源

| 源 | 地址 | 状态 |
|---|---|---|
| LowEndTalk Offers | lowendtalk.com/categories/offers/feed.rss | GitHub Actions 抓（云 IP） |
| LowEndBox | lowendbox.com/feed/ | ✅ |
| NodeSeek | rss.nodeseek.com | ✅ |
| NodeLoc | nodeloc.com/n/trade | ✅ |
| SB.SB | sb.sb/go/trade/atom.xml | ✅ |
| DeepFlood | feed.deepflood.com/topic.rss.xml | ✅ |

## 本地运行

```bash
python scrape.py
# 输出 data/deals.json
```

## 配置

- `RECENT_DAYS`：保留近几天条目（默认 14）
- 抓取失败（0 条）时保留上一份数据，不写空
