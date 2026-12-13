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

# 核心产品词：标题/正文必须命中其一，才算 VPS/主机类优惠（防止 NAS 评测、API 额度等混入）
CORE_PRODUCT = [
    "vps", "kvm", "vds", "openvz", "lxc", "docker app",
    "cloud server", "cloud vps", "云服务器", "云主机", "云服",
    "dedicated", "dedi", "独服", "独立服务器", "xeon", "epyc",
    "ryzen server", "bare metal",
]
# 优惠信号词（辅助判定，不单独作为保留依据）
DEAL_HINTS = [
    "优惠", "促销", "特价", "折扣", "sale", "deal", "discount", "off",
    "from $", "from €", "/yr", "/mo", "year", "month", "元/年", "元/月",
    "nvme", "ssd", "ram", "memory", "core", "cpu", "bandwidth", "流量",
    "补货", "restock", "black friday", "cyber monday", "flash", "special",
]
# 噪声关键词（命中则丢弃，标题优先判定）
NOISE_HINTS = [
    "interview", "采访", "ceo", "review", "评测", "测评", "my book", "book",
    "tutorial", "教程", "nas", "ddos", "mitigation", "api key", "api 额度",
    "win an", "win a ", "giveaway has started", "抽奖结果", "中奖",
    "域名交易", "域名出售", "contest",
]
# 中文交易源的个人转让特征（命中则丢弃，避开"出账号/期货/50出"这类转卖诈骗）
RESALE_RE = re.compile(r"^\s*(?:【?\d+[^】]*出|出|收|转|求购|收购|wts|wtt|打包出)|\d+\s*出", re.I)

# 价格提取：优先"起始价"句式，再周期价，最后兜底；币种保留在原文里供展示
PRICE_PATTERNS = [
    re.compile(r"(?:from|starting(?:\s+at)?|starts?\s+at|低至|起)\s*(?:US\$|\$|€|£|¥|RMB|人民币)\s*(\d+(?:[.,]\d+)?)", re.I),
    re.compile(r"(?:US\$|\$|€|£|¥|RMB|人民币)\s*(\d+(?:[.,]\d+)?)\s*(?:/|-)?\s*(?:yr|year|mo|month|年|月)\b", re.I),
    re.compile(r"(?:US\$|\$|€|£|¥|RMB|人民币)\s*(\d+(?:[.,]\d+)?)"),
]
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


def _strip_prize(text):
    """剔除 giveaway/win/prize 相关的句子，避免把奖品金额当成售价。"""
    return re.sub(r"(?i)(win|giveaway|prize|抽奖|中奖|winner)[^.!。！]{0,120}[.!。！]?", " ", text)


def extract_price(title, body):
    """返回 (数值, 原文带币种)。优先起始价 → 周期价 → 兜底。"""
    text = _strip_prize(f"{title} {body}")
    for pat in PRICE_PATTERNS:
        m = pat.search(text)
        if not m:
            continue
        try:
            val = float(m.group(1).replace(",", "."))
        except ValueError:
            continue
        return val, m.group(0).strip()
    return None, None


def classify_kind(text):
    t = text.lower()
    if any(k in t for k in ["vps", "kvm", "vds", "openvz", "lxc", "云服务器", "云主机", "docker"]):
        return "vps"
    if any(k in t for k in ["dedicated", "xeon", "epyc", "独服", "独立服务器", "bare metal"]):
        return "dedicated"
    return "other"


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


RESALE_SOURCES = {"SB.SB", "NodeSeek"}  # 只对中文交易源套用转卖过滤


def is_deal(name, title, body):
    text = f"{title} {body}".lower()
    # 1. 必须有核心产品词（VPS/云服务器/独服等）
    has_product = any(k in text for k in CORE_PRODUCT)
    # 中文交易源里"云"单字基本即指云主机，放宽这一条
    if name in RESALE_SOURCES and "云" in text:
        has_product = True
    if not has_product:
        return False
    # 2. 噪声词命中则丢弃
    if any(n in text for n in NOISE_HINTS):
        return False
    # 3. 中文交易源：排除个人转让/期货（标题命中转卖特征）
    if name in RESALE_SOURCES and RESALE_RE.search(title):
        return False
    return True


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
        if not is_deal(name, title, body):
            continue
        specs = extract_specs(body or title)
        price, price_text = extract_price(title, body)
        if not specs and price is None:
            continue
        out.append({
            "source": name,
            "title": title,
            "url": link,
            "price": price,
            "price_text": price_text,
            "kind": classify_kind(title),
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
