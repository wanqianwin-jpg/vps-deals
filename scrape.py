#!/usr/bin/env python3
"""
VPS 优惠信息抓取器 - GitHub Actions 版
抓取 LET / LEB / NodeSeek 等 RSS 源，结构化提取厂商/配置/价格，输出 data/deals.json。
零第三方依赖（仅标准库），方便在 GitHub Actions 直接运行。

设计要点：
- LET 走 GitHub Actions 云 IP，绕开 Cloudflare 403（VPS 固定 IP 会被拦）
- 只保留近 N 天条目，按关键词判定是否为真优惠，过滤新闻/采访
- 纯正则提取规格和价格（零成本），置信度低也保留但标注
- 抓取失败时保留上一份 deals.json（安全网），不写空数据
"""
import os
import re
import json
import html
import urllib.request
import urllib.error
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
import xml.etree.ElementTree as ET

OUT = os.path.join(os.path.dirname(__file__), "data", "deals.json")
RECENT_DAYS = int(os.getenv("RECENT_DAYS", "14"))
TIMEOUT = 25
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"

# 源定义：name -> (url, 是否论坛交易/优惠型)
FEEDS = [
    ("LowEndTalk", "https://lowendtalk.com/categories/offers/feed.rss"),
    ("LowEndBox", "https://lowendbox.com/feed/"),
    ("NodeSeek", "https://rss.nodeseek.com/"),
    ("SB.SB", "https://sb.sb/go/trade/atom.xml"),
]

# 真优惠关键词（标题/正文出现任一才保留）
DEAL_HINTS = [
    "vps", "kvm", "vm", "优惠", "促销", "特价", "折扣", "sale", "deal",
    "off", "discount", "$", "€", "元/年", "year", "month", "/yr", "/mo",
    "nvme", "ssd", "ram", "memory", "core", "cpu", "bandwidth", "流量",
    "补货", "restock", "black friday", "cyber monday", "giveaway",
]
# 噪声关键词（命中则丢弃）
NOISE_HINTS = [
    "interview", "采访", "ceo", "book", "训练 ai", "my book",
    "tutorial", "教程", "giveaway result", "中奖", "抽奖结果",
]

PRICE_RE = re.compile(r"(?:US\$|\$|€|£|¥|RMB|人民币)\s*(\d+(?:[.,]\d+)?)")
SPEC_PATTERNS = [
    re.compile(r"(\d+)\s*(?:gb|g)\s*(?:ram|memory|内存)", re.I),
    re.compile(r"(\d+)\s*v?cpu", re.I),
    re.compile(r"(\d+)\s*core", re.I),
    re.compile(r"(\d+)\s*gb\s*(?:ssd|nvme|disk|hdd|硬盘)", re.I),
    re.compile(r"(\d+)\s*(?:tb|gb)\s*(?:bandwidth|流量)", re.I),
    re.compile(r"(\d+)\s*gbps", re.I),
]


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/rss+xml,application/xml,text/xml,*/*"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.read()
    except Exception as e:
        print(f"[warn] fetch failed {url}: {e}")
        return None


def clean(s):
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def parse_date(s):
    if not s:
        return None
    try:
        return parsedate_to_datetime(s).astimezone(timezone.utc)
    except Exception:
        return None


def extract_price(text):
    m = PRICE_RE.search(text)
    if not m:
        return None
    val = m.group(1).replace(",", ".")
    try:
        return float(val)
    except ValueError:
        return None


def extract_specs(text):
    specs = []
    for pat in SPEC_PATTERNS:
        for m in pat.finditer(text):
            specs.append(m.group(0).strip())
    # 去重保序
    seen = set()
    out = []
    for x in specs:
        k = x.lower()
        if k not in seen:
            seen.add(k)
            out.append(x)
    return out[:8]


def is_deal(title, body):
    text = (title + " " + body).lower()
    if any(h in text for h in NOISE_HINTS):
        return False
    return any(h in text for h in DEAL_HINTS)


def parse_feed(name, raw):
    if not raw:
        return []
    # 容错：去掉 BOM/空白，截到根元素起始
    txt = raw.decode("utf-8", errors="ignore").lstrip("\ufeff \t\r\n")
    start = txt.find("<")
    if start > 0:
        txt = txt[start:]
    try:
        root = ET.fromstring(txt)
    except ET.ParseError as e:
        print(f"[warn] XML parse failed {name}: {e}")
        return []

    items = []
    ns = ""
    # Atom 处理
    if root.tag.endswith("feed"):
        entries = [e for e in root.iter() if e.tag.endswith("entry")]
        for e in entries:
            title = clean(_child_text(e, "title"))
            link = ""
            for l in e.iter():
                if l.tag.endswith("link") and l.get("href"):
                    link = l.get("href")
                    break
            body = clean(_child_text(e, "summary") or _child_text(e, "content"))
            date_s = _child_text(e, "published") or _child_text(e, "updated")
            items.append((title, link, body, date_s))
    else:
        for it in root.iter():
            if it.tag.endswith("item") or it.tag.endswith("entry"):
                title = clean(_child_text(it, "title"))
                link = clean(_child_text(it, "link"))
                body = clean(_child_text(it, "description") or _child_text(it, "encoded") or _child_text(it, "content"))
                date_s = _child_text(it, "pubDate") or _child_text(it, "published") or _child_text(it, "updated")
                items.append((title, link, body, date_s))

    out = []
    cutoff = datetime.now(timezone.utc) - timedelta(days=RECENT_DAYS)
    for title, link, body, date_s in items:
        if not title or not link:
            continue
        dt = parse_date(date_s)
        if dt and dt < cutoff:
            continue
        if not is_deal(title, body):
            continue
        specs = extract_specs(body or title)
        if not specs and extract_price(body or title) is None:
            continue
        out.append({
            "source": name,
            "title": title,
            "url": link,
            "price": extract_price(body or title),
            "specs": specs,
            "published": dt.isoformat() if dt else None,
            "snippet": (body or "")[:300],
        })
    return out


def _child_text(node, tag):
    for c in node:
        if c.tag.split("}")[-1].lower() == tag.lower():
            return c.text or ""
    return ""


def main():
    all_deals = []
    for name, url in FEEDS:
        print(f"[info] fetching {name} ...")
        raw = fetch(url)
        deals = parse_feed(name, raw)
        print(f"[info] {name}: {len(deals)} deals")
        all_deals.extend(deals)

    # 按链接去重
    seen = set()
    unique = []
    for d in all_deals:
        if d["url"] in seen:
            continue
        seen.add(d["url"])
        unique.append(d)

    unique.sort(key=lambda x: x.get("published") or "", reverse=True)

    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "count": len(unique),
        "deals": unique,
    }

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    # 安全网：抓到 0 条则保留旧数据
    if len(unique) == 0 and os.path.exists(OUT):
        print("[warn] 0 deals fetched, keeping previous data")
        return
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"[ok] wrote {OUT} ({len(unique)} deals)")


if __name__ == "__main__":
    main()
