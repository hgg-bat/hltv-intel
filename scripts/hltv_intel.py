"""CS2 / HLTV 情报聚合脚本 (合规公开数据源 + 本地论坛文本降噪).

说明:
    - HLTV 官网直连受 Cloudflare 校验保护，本脚本不绕过任何反爬/验证门。
    - 实时公开数据源:
        1) Polymarket Gamma API: 拉取活跃 CS2 对局/转会/退役盘口
        2) Liquipedia CS2 MediaWiki API: 搜索战队/选手/赛事、抓取最近变动(转会/赛果/阵容)与页面摘要
    - 论坛/评论区降噪:
        可通过 --forum-file 传入从浏览器可见页面复制/导出的 HLTV 评论或帖子文本，自动过滤 bait/meme 噪音并提取高权重线索。

用法示例:
    python scripts/hltv_intel.py --query "s1mple"
    python scripts/hltv_intel.py --query "Team Spirit" --save
    python scripts/hltv_intel.py --recent 15
    python scripts/hltv_intel.py --query "FaZe" --forum-file comments.txt
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import re
from typing import Any

import httpx

LIQUIPEDIA_API = "https://liquipedia.net/counterstrike/api.php"
GAMMA_BASE = "https://gamma-api.polymarket.com"
ROOT_DIR = pathlib.Path(__file__).resolve().parent.parent
OUT_DIR = ROOT_DIR / "data" / "intel"

USER_AGENT = "plm-cs2-intel/1.0 (personal-research)"

NOISE_PATTERNS = re.compile(
    r"\b(bait|copium|hopium|ratio|cry is free|nt|washed|fraud|bot|meme|ez|skill issue|who\?|dead game|fluke)\b",
    re.IGNORECASE,
)
SIGNAL_PATTERNS = re.compile(
    r"\b(stand[- ]?in|sub|visa|sick|illness|benched|bench|retired|retire|signed|joined|leaving|left|transfer|roster|"
    r"rumor|rumour|source|overdrive|nel|confirmed|official|announcement|coach|delay|postpone|forfeit|dq|disqualif|"
    r"disband|contract|free agent|loan|inactive|faceit|scrim|bootcamp|lan|online)\b",
    re.IGNORECASE,
)


def lp_search(client: httpx.Client, query: str, limit: int = 8) -> list[dict[str, Any]]:
    r = client.get(
        LIQUIPEDIA_API,
        params={
            "action": "query",
            "list": "search",
            "srsearch": query,
            "srlimit": limit,
            "format": "json",
        },
    )
    r.raise_for_status()
    items = r.json().get("query", {}).get("search", [])
    return [
        {
            "title": it.get("title"),
            "timestamp": it.get("timestamp"),
            "snippet": re.sub(r"<[^>]+>", "", it.get("snippet") or "").strip(),
            "url": f"https://liquipedia.net/counterstrike/{(it.get('title') or '').replace(' ', '_')}",
        }
        for it in items
    ]


def lp_recent_changes(client: httpx.Client, limit: int = 15) -> list[dict[str, Any]]:
    r = client.get(
        LIQUIPEDIA_API,
        params={
            "action": "query",
            "list": "recentchanges",
            "rcnamespace": 0,
            "rclimit": limit,
            "rcprop": "title|timestamp|comment|user",
            "format": "json",
        },
    )
    r.raise_for_status()
    items = r.json().get("query", {}).get("recentchanges", [])
    return [
        {
            "title": it.get("title"),
            "timestamp": it.get("timestamp"),
            "comment": it.get("comment") or "",
            "url": f"https://liquipedia.net/counterstrike/{(it.get('title') or '').replace(' ', '_')}",
        }
        for it in items
    ]


def pm_search_cs2_markets(client: httpx.Client, query: str, limit: int = 10) -> list[dict[str, Any]]:
    """从 Polymarket Gamma API 按关键词检索活跃 CS2 盘口."""
    matched: list[dict[str, Any]] = []
    q_low = query.lower()
    seen: set[str] = set()
    for tag in ("counter-strike-2", "cs2"):
        r = client.get(
            f"{GAMMA_BASE}/events",
            params={
                "active": "true",
                "closed": "false",
                "tag_slug": tag,
                "limit": 50,
                "order": "volume24hr",
                "ascending": "false",
            },
        )
        if r.status_code != 200:
            continue
        for e in r.json():
            slug = e.get("slug") or ""
            if slug in seen:
                continue
            title = e.get("title") or ""
            if not q_low or q_low in title.lower() or q_low in slug.lower():
                seen.add(slug)
                m0 = (e.get("markets") or [{}])[0]
                matched.append({
                    "title": title,
                    "slug": slug,
                    "url": f"https://polymarket.com/event/{slug}",
                    "volume_24h": e.get("volume24hr"),
                    "liquidity": e.get("liquidity"),
                    "outcomes": m0.get("outcomes"),
                    "outcome_prices": m0.get("outcomePrices"),
                    "fee_type": m0.get("feeType"),
                    "end_date": e.get("endDate"),
                })
                if len(matched) >= limit:
                    return matched
    return matched


def analyze_forum_text(raw_text: str) -> dict[str, Any]:
    """对用户提供的 HLTV 论坛/评论文本做关键词降噪与线索分层."""
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    signals: list[dict[str, Any]] = []
    filtered_noise: list[str] = []

    for ln in lines:
        noise_hits = NOISE_PATTERNS.findall(ln)
        sig_hits = SIGNAL_PATTERNS.findall(ln)
        if noise_hits and not sig_hits:
            filtered_noise.append(ln)
            continue
        if sig_hits:
            tier = "Tier 2" if re.search(r"\b(official|confirmed|announced|hltv|overdrive|nel)\b", ln, re.I) else "Tier 3"
            signals.append({
                "tier": tier,
                "keywords": sorted({h.lower() for h in sig_hits}),
                "text": ln[:280],
            })
    return {
        "total_lines": len(lines),
        "signal_count": len(signals),
        "filtered_noise_count": len(filtered_noise),
        "signals": signals[:30],
        "filtered_noise_samples": filtered_noise[:10],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="CS2 / HLTV 全维度情报聚合脚本")
    parser.add_argument("--query", type=str, default="", help="搜索战队/选手/事件关键词")
    parser.add_argument("--recent", type=int, default=0, help="拉取 Liquipedia CS2 最近 N 条变更")
    parser.add_argument("--forum-file", type=str, default="", help="可选: 本地 HLTV 论坛/评论文本文件")
    parser.add_argument("--save", action="store_true", help="保存结果到 data/intel/")
    args = parser.parse_args()

    now_iso = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat()
    result: dict[str, Any] = {"fetched_at": now_iso, "query": args.query}

    with httpx.Client(timeout=15.0, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as client:
        if args.query:
            result["polymarket_cs2_matches"] = pm_search_cs2_markets(client, args.query)
            result["liquipedia_search"] = lp_search(client, args.query)
            result["hltv_search_hints"] = [
                f"site:hltv.org/news {args.query}",
                f"site:hltv.org/forums {args.query}",
                f"site:hltv.org/matches {args.query}",
            ]
        if args.recent > 0 or not args.query:
            n = args.recent if args.recent > 0 else 10
            result["liquipedia_recent_changes"] = lp_recent_changes(client, limit=n)

    if args.forum_file:
        p = pathlib.Path(args.forum_file)
        if p.exists():
            result["forum_analysis"] = analyze_forum_text(p.read_text(encoding="utf-8", errors="replace"))
        else:
            result["forum_analysis"] = {"error": f"文件不存在: {p}"}

    # 简洁控制台输出
    if "polymarket_cs2_matches" in result:
        print(f"\n=== Polymarket CS2 相关盘口 ({len(result['polymarket_cs2_matches'])}) ===")
        for m in result["polymarket_cs2_matches"][:8]:
            print(f"  - {m['title']} | vol24h=${float(m.get('volume_24h') or 0):,.0f} | prices={m.get('outcome_prices')}")

    if "liquipedia_search" in result:
        print(f"\n=== Liquipedia 检索 ({len(result['liquipedia_search'])}) ===")
        for it in result["liquipedia_search"][:6]:
            print(f"  - {it['title']} ({(it.get('timestamp') or '')[:10]}) -> {it['url']}")

    if "liquipedia_recent_changes" in result:
        print(f"\n=== Liquipedia CS2 最近变更 ({len(result['liquipedia_recent_changes'])}) ===")
        for it in result["liquipedia_recent_changes"][:10]:
            cmt = f" | {it['comment']}" if it["comment"] else ""
            print(f"  - [{(it.get('timestamp') or '')[:16]}] {it['title']}{cmt}")

    if "forum_analysis" in result:
        fa = result["forum_analysis"]
        print(f"\n=== 论坛文本降噪 ===")
        print(f"  总行数={fa.get('total_lines')} | 有效线索={fa.get('signal_count')} | 过滤噪音={fa.get('filtered_noise_count')}")
        for s in (fa.get("signals") or [])[:5]:
            print(f"  [{s['tier']}] ({','.join(s['keywords'])}) {s['text']}")

    if "hltv_search_hints" in result:
        print("\n=== HLTV 补充检索词 (直连受 CF 保护) ===")
        for h in result["hltv_search_hints"]:
            print(f"  - {h}")

    if args.save:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        ts = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y%m%d_%H%M%S")
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", args.query or "recent").strip("_")[:30]
        out_path = OUT_DIR / f"cs2_intel_{slug}_{ts}.json"
        out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n已保存: {out_path}")


if __name__ == "__main__":
    main()
